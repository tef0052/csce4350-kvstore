"""Unit tests for the key-value store. Run with: python3 -m unittest"""

import io
import os
import tempfile
import unittest

from kvstore.cli import run
from kvstore.db import Database
from kvstore.index import SortedIndex


class FakeClock:
    """A controllable clock so expiration tests don't need to sleep."""

    def __init__(self, now=1000.0):
        self.now = now

    def __call__(self):
        return self.now


class DBTestCase(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.path = os.path.join(self.tmp.name, "data.db")
        self.clock = FakeClock()
        self.db = self.open()

    def tearDown(self):
        self.tmp.cleanup()

    def open(self):
        return Database(self.path, clock=self.clock)

    def run_cmd(self, line, db=None):
        return (db or self.db).execute(line.split())


class TestIndex(unittest.TestCase):
    def test_set_get_delete_and_order(self):
        index = SortedIndex()
        for key in ["c", "a", "b"]:
            index.set(key, key.upper())
        self.assertEqual(index.get("a"), "A")
        self.assertFalse(index.set("a", "new"))  # last write wins
        self.assertEqual(index.get("a"), "new")
        self.assertEqual(index.range_keys("a", "b"), ["a", "b"])
        self.assertTrue(index.delete("b"))
        self.assertFalse(index.contains("b"))


class TestBasic(DBTestCase):
    def test_set_get(self):
        self.assertEqual(self.run_cmd("SET name tyler"), ["OK"])
        self.assertEqual(self.run_cmd("GET name"), ["tyler"])
        self.assertEqual(self.run_cmd("GET missing"), [""])

    def test_last_write_wins(self):
        self.run_cmd("SET k 1")
        self.run_cmd("SET k 2")
        self.assertEqual(self.run_cmd("GET k"), ["2"])

    def test_case_insensitive_commands(self):
        self.run_cmd("set k v")
        self.assertEqual(self.run_cmd("get k"), ["v"])

    def test_del_exists(self):
        self.run_cmd("SET k v")
        self.assertEqual(self.run_cmd("EXISTS k"), ["1"])
        self.assertEqual(self.run_cmd("DEL k"), ["1"])
        self.assertEqual(self.run_cmd("DEL k"), ["0"])
        self.assertEqual(self.run_cmd("EXISTS k"), ["0"])

    def test_mset_mget(self):
        self.assertEqual(self.run_cmd("MSET a 1 b 2"), ["OK"])
        self.assertEqual(self.run_cmd("MGET a b c"), ["1", "2", ""])

    def test_unknown_and_bad_args(self):
        self.assertTrue(self.run_cmd("FOO")[0].startswith("ERR"))
        self.assertTrue(self.run_cmd("SET onlykey")[0].startswith("ERR"))


class TestPersistence(DBTestCase):
    def test_survives_restart(self):
        self.run_cmd("SET a 1")
        self.run_cmd("SET a 2")
        self.run_cmd("HSET h f v")
        self.run_cmd("RPUSH l x")
        self.run_cmd("INCR n")
        self.run_cmd("SET gone 1")
        self.run_cmd("DEL gone")
        db = self.open()
        self.assertEqual(self.run_cmd("GET a", db), ["2"])
        self.assertEqual(self.run_cmd("HGET h f", db), ["v"])
        self.assertEqual(self.run_cmd("LRANGE l 0 -1", db), ["x"])
        self.assertEqual(self.run_cmd("GET n", db), ["1"])
        self.assertEqual(self.run_cmd("GET gone", db), [""])

    def test_log_is_append_only(self):
        self.run_cmd("SET a 1")
        size = os.path.getsize(self.path)
        self.run_cmd("SET a 2")
        with open(self.path, encoding="utf-8") as handle:
            content = handle.read()
        self.assertGreater(len(content), size)
        self.assertEqual(content.count("\n"), 2)

    def test_partial_last_line_is_ignored(self):
        self.run_cmd("SET a 1")
        with open(self.path, "a", encoding="utf-8") as handle:
            handle.write('["SET", "b"')  # simulated crash mid-write
        db = self.open()
        self.assertEqual(self.run_cmd("GET a", db), ["1"])

    def test_flushdb(self):
        self.run_cmd("SET a 1")
        self.assertEqual(self.run_cmd("FLUSHDB"), ["OK"])
        self.assertEqual(self.run_cmd("GET a"), [""])
        self.assertEqual(self.run_cmd("GET a", self.open()), [""])


class TestExpiration(DBTestCase):
    def test_expire_and_ttl(self):
        self.run_cmd("SET k v")
        self.assertEqual(self.run_cmd("TTL k"), ["-1"])
        self.assertEqual(self.run_cmd("TTL nope"), ["-2"])
        self.assertEqual(self.run_cmd("EXPIRE k 10"), ["1"])
        self.assertEqual(self.run_cmd("TTL k"), ["10"])
        self.clock.now += 4
        self.assertEqual(self.run_cmd("TTL k"), ["6"])
        self.clock.now += 6
        self.assertEqual(self.run_cmd("GET k"), [""])
        self.assertEqual(self.run_cmd("TTL k"), ["-2"])

    def test_expiry_persists(self):
        self.run_cmd("SET k v")
        self.run_cmd("EXPIRE k 5")
        self.clock.now += 6
        self.assertEqual(self.run_cmd("GET k", self.open()), [""])

    def test_set_clears_ttl(self):
        self.run_cmd("SET k v")
        self.run_cmd("EXPIRE k 5")
        self.run_cmd("SET k w")
        self.assertEqual(self.run_cmd("TTL k"), ["-1"])

    def test_expire_missing_key(self):
        self.assertEqual(self.run_cmd("EXPIRE nope 5"), ["0"])


class TestRange(DBTestCase):
    def test_range(self):
        self.run_cmd("MSET apple 1 banana 2 cherry 3 date 4")
        self.assertEqual(self.run_cmd("RANGE b d"), ["banana", "cherry", "END"])
        self.assertEqual(self.run_cmd("RANGE x z"), ["END"])

    def test_range_open_bounds(self):
        self.db.execute(["MSET", "a", "1", "b", "2", "c", "3", "d", "4", "e", "5"])
        self.assertEqual(self.db.execute(["RANGE", "", "c"]), ["a", "b", "c", "END"])
        self.assertEqual(self.db.execute(["RANGE", "d", ""]), ["d", "e", "END"])


class TestTransactions(DBTestCase):
    def test_commit(self):
        self.run_cmd("BEGIN")
        self.run_cmd("SET a 1")
        self.assertEqual(self.run_cmd("GET a"), ["1"])
        self.assertEqual(self.run_cmd("GET a", self.open()), [""])  # not on disk yet
        self.assertEqual(self.run_cmd("COMMIT"), ["OK"])
        self.assertEqual(self.run_cmd("GET a", self.open()), ["1"])

    def test_abort(self):
        self.run_cmd("SET a 1")
        self.run_cmd("BEGIN")
        self.run_cmd("SET a 2")
        self.run_cmd("DEL a")
        self.assertEqual(self.run_cmd("ABORT"), ["OK"])
        self.assertEqual(self.run_cmd("GET a"), ["1"])
        self.assertEqual(self.run_cmd("GET a", self.open()), ["1"])

    def test_commit_without_begin(self):
        self.assertTrue(self.run_cmd("COMMIT")[0].startswith("ERR"))
        self.assertTrue(self.run_cmd("ABORT")[0].startswith("ERR"))


class TestHashes(DBTestCase):
    def test_hash_ops(self):
        self.assertEqual(self.run_cmd("HSET user name tyler"), ["1"])
        self.assertEqual(self.run_cmd("HSET user name sky"), ["0"])
        self.run_cmd("HSET user age 22")
        self.assertEqual(self.run_cmd("HGET user name"), ["sky"])
        self.assertEqual(self.run_cmd("HGET user nope"), [""])
        self.assertEqual(self.run_cmd("HGETALL user"), ["age", "22", "name", "sky"])

    def test_wrong_type(self):
        self.run_cmd("SET s v")
        self.assertTrue(self.run_cmd("HSET s f v")[0].startswith("ERR"))
        self.run_cmd("HSET h f v")
        self.assertTrue(self.run_cmd("GET h")[0].startswith("ERR"))


class TestLists(DBTestCase):
    def test_push_and_range(self):
        self.assertEqual(self.run_cmd("RPUSH l b"), ["1"])
        self.assertEqual(self.run_cmd("RPUSH l c"), ["2"])
        self.assertEqual(self.run_cmd("LPUSH l a"), ["3"])
        self.assertEqual(self.run_cmd("LRANGE l 0 -1"), ["a", "b", "c"])
        self.assertEqual(self.run_cmd("LRANGE l 1 1"), ["b"])
        self.assertEqual(self.run_cmd("LRANGE l -2 -1"), ["b", "c"])
        self.assertEqual(self.run_cmd("LRANGE l 5 9"), [""])

    def test_lpop(self):
        self.run_cmd("RPUSH l a")
        self.run_cmd("RPUSH l b")
        self.assertEqual(self.run_cmd("LPOP l"), ["a"])
        self.assertEqual(self.run_cmd("LRANGE l 0 -1", self.open()), ["b"])  # persisted
        self.assertEqual(self.run_cmd("LPOP l"), ["b"])
        self.assertEqual(self.run_cmd("LPOP l"), [""])
        self.assertEqual(self.run_cmd("EXISTS l"), ["0"])


class TestCounters(DBTestCase):
    def test_incr_decr(self):
        self.assertEqual(self.run_cmd("INCR c"), ["1"])
        self.assertEqual(self.run_cmd("INCR c"), ["2"])
        self.assertEqual(self.run_cmd("DECR c"), ["1"])
        self.run_cmd("SET s abc")
        self.assertTrue(self.run_cmd("INCR s")[0].startswith("ERR"))


class TestCLI(unittest.TestCase):
    def test_piped_session_and_exit(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = os.path.join(tmp, "data.db")
            stdin = io.StringIO('SET a 1\nSET msg "hello world"\nGET msg\nEXIT\nGET a\n')
            stdout = io.StringIO()
            run(stdin, stdout, path)
            self.assertEqual(stdout.getvalue(), "OK\nOK\nhello world\n")


if __name__ == "__main__":
    unittest.main()
