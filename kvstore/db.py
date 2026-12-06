"""Core database logic: commands, types, expiration and transactions.

Every stored key maps to an ``Entry`` holding its type and value:
  * "string" -> a Python str
  * "hash"   -> a SortedIndex of field -> value
  * "list"   -> a Python list used as an array

All changes go through ``_write``, which applies a record to memory and then
persists it to the append-only log (or holds it until COMMIT inside a
transaction). Replaying the same records on startup rebuilds the same state.
"""

import math
import time

from kvstore.index import SortedIndex
from kvstore.storage import AppendOnlyLog

STRING, HASH, LIST = "string", "hash", "list"

OK = "OK"
NIL = ""  # missing values print an empty line (what the Gradebot tester expects)
EMPTY = ""  # empty list/hash results also print an empty line
END = "END"  # marks the end of RANGE output
ERR_TYPE = "ERR wrong type for this operation"
ERR_INT = "ERR value is not an integer"
ERR_ARGS = "ERR wrong number of arguments"


class Entry:
    """A stored value together with its type tag."""

    __slots__ = ("kind", "value")

    def __init__(self, kind, value):
        self.kind = kind
        self.value = value


def parse_int(text):
    """Return ``text`` as an int, or None if it is not a whole number."""
    try:
        return int(text)
    except (TypeError, ValueError):
        return None


class Database:
    """A persistent key-value store backed by an append-only log."""

    def __init__(self, path="data.db", clock=time.time):
        self.log = AppendOnlyLog(path)
        self.clock = clock
        self.data = SortedIndex()  # key -> Entry
        self.expiry = SortedIndex()  # key -> absolute expiry time (seconds)
        self.pending = None  # list of records while a transaction is open
        self._load()

    # ------------------------------------------------------------------
    # Persistence
    # ------------------------------------------------------------------
    def _load(self):
        """Rebuild the in-memory state by replaying the log from disk."""
        self.data.clear()
        self.expiry.clear()
        for record in self.log.replay():
            self._apply(record)

    def _write(self, *records):
        """Apply records in memory, then persist them (or queue them)."""
        for record in records:
            self._apply(record)
        if self.pending is not None:
            self.pending.extend(records)
        else:
            self.log.append(list(records))

    def _apply(self, record):
        """Apply a single log record to the in-memory state.

        This is used both for live commands and when replaying the log, so
        it must never write to disk itself.
        """
        op, args = record[0], record[1:]
        if op == "SET":
            key, value = args
            self.data.set(key, Entry(STRING, value))
            self.expiry.delete(key)  # a fresh SET clears any old TTL
        elif op == "DEL":
            self.data.delete(args[0])
            self.expiry.delete(args[0])
        elif op == "EXPIREAT":
            key, when = args
            if self.data.contains(key):
                self.expiry.set(key, float(when))
        elif op == "HSET":
            name, field, value = args
            entry = self.data.get(name)
            if entry is None:
                entry = Entry(HASH, SortedIndex())
                self.data.set(name, entry)
            entry.value.set(field, value)
        elif op in ("LPUSH", "RPUSH"):
            key, value = args
            entry = self.data.get(key)
            if entry is None:
                entry = Entry(LIST, [])
                self.data.set(key, entry)
            if op == "LPUSH":
                entry.value.insert(0, value)
            else:
                entry.value.append(value)
        elif op == "LPOP":
            entry = self.data.get(args[0])
            if entry is not None and entry.value:
                entry.value.pop(0)
                if not entry.value:
                    self.data.delete(args[0])  # an emptied list no longer exists
        elif op == "FLUSHDB":
            self.data.clear()
            self.expiry.clear()

    # ------------------------------------------------------------------
    # Helpers
    # ------------------------------------------------------------------
    def _is_expired(self, key):
        when = self.expiry.get(key)
        return when is not None and self.clock() >= when

    def _lookup(self, key):
        """Return the live Entry for ``key``, dropping it if it has expired.

        Expired keys are removed lazily, the first time they are touched.
        Nothing is logged: replaying the EXPIREAT record recreates the same
        "already expired" state.
        """
        if self._is_expired(key):
            self.data.delete(key)
            self.expiry.delete(key)
            return None
        return self.data.get(key)

    def _typed(self, key, kind):
        """Return (entry, error). ``error`` is set if the type is wrong."""
        entry = self._lookup(key)
        if entry is not None and entry.kind != kind:
            return None, ERR_TYPE
        return entry, None

    # ------------------------------------------------------------------
    # Command dispatch
    # ------------------------------------------------------------------
    def execute(self, tokens):
        """Run one command. Returns a list of output lines."""
        if not tokens:
            return []
        name = tokens[0].upper()
        handler = getattr(self, "cmd_" + name.lower(), None)
        if handler is None:
            return [f"ERR unknown command '{tokens[0]}'"]
        try:
            return handler(*tokens[1:])
        except TypeError:
            # Python raises TypeError when the argument count is wrong.
            return [ERR_ARGS]

    # ----- Basic ------------------------------------------------------
    def cmd_set(self, key, value):
        self._write(["SET", key, value])
        return [OK]

    def cmd_get(self, key):
        entry, err = self._typed(key, STRING)
        if err:
            return [err]
        return [entry.value if entry else NIL]

    # ----- Deletion & existence ----------------------------------------
    def cmd_del(self, *keys):
        if not keys:
            return [ERR_ARGS]
        removed = 0
        for key in keys:
            if self._lookup(key) is not None:
                self._write(["DEL", key])
                removed += 1
        return [str(removed)]

    def cmd_exists(self, *keys):
        if not keys:
            return [ERR_ARGS]
        return [str(sum(1 for key in keys if self._lookup(key) is not None))]

    # ----- Multi-ops --------------------------------------------------
    def cmd_mset(self, *pairs):
        if not pairs or len(pairs) % 2:
            return [ERR_ARGS]
        records = [["SET", pairs[i], pairs[i + 1]] for i in range(0, len(pairs), 2)]
        self._write(*records)  # written together in one append
        return [OK]

    def cmd_mget(self, *keys):
        if not keys:
            return [ERR_ARGS]
        out = []
        for key in keys:
            entry = self._lookup(key)
            out.append(entry.value if entry and entry.kind == STRING else NIL)
        return out

    # ----- Expiration -------------------------------------------------
    def cmd_expire(self, key, seconds):
        secs = parse_int(seconds)
        if secs is None:
            return [ERR_INT]
        if self._lookup(key) is None:
            return ["0"]
        if secs <= 0:
            self._write(["DEL", key])
        else:
            self._write(["EXPIREAT", key, self.clock() + secs])
        return ["1"]

    def cmd_ttl(self, key):
        if self._lookup(key) is None:
            return ["-2"]  # key does not exist
        when = self.expiry.get(key)
        if when is None:
            return ["-1"]  # key exists but never expires
        return [str(max(0, math.ceil(when - self.clock())))]

    # ----- Range queries ----------------------------------------------
    def cmd_range(self, start, end):
        """List keys from start to end (inclusive). An empty "" bound means no limit."""
        keys = [k for k in self.data.range_keys(start, end or None) if self._lookup(k)]
        return keys + [END]

    # ----- Transactions -----------------------------------------------
    def cmd_begin(self):
        if self.pending is not None:
            return ["ERR transaction already in progress"]
        self.pending = []
        return [OK]

    def cmd_commit(self):
        if self.pending is None:
            return ["ERR no transaction in progress"]
        records, self.pending = self.pending, None
        self.log.append(records)  # the whole block hits disk at once
        return [OK]

    def cmd_abort(self):
        if self.pending is None:
            return ["ERR no transaction in progress"]
        self.pending = None
        self._load()  # throw away uncommitted changes by reloading from disk
        return [OK]

    # ----- Hashes -----------------------------------------------------
    def cmd_hset(self, name, field, value):
        entry, err = self._typed(name, HASH)
        if err:
            return [err]
        is_new = entry is None or not entry.value.contains(field)
        self._write(["HSET", name, field, value])
        return ["1" if is_new else "0"]

    def cmd_hget(self, name, field):
        entry, err = self._typed(name, HASH)
        if err:
            return [err]
        value = entry.value.get(field) if entry else None
        return [NIL if value is None else value]

    def cmd_hgetall(self, name):
        entry, err = self._typed(name, HASH)
        if err:
            return [err]
        if entry is None or len(entry.value) == 0:
            return [EMPTY]
        out = []
        for field, value in entry.value.items():
            out.extend([field, value])
        return out

    # ----- Lists ------------------------------------------------------
    def _push(self, op, key, values):
        if not values:
            return [ERR_ARGS]
        entry, err = self._typed(key, LIST)
        if err:
            return [err]
        self._write(*[[op, key, value] for value in values])
        return [str(len(self.data.get(key).value))]

    def cmd_lpush(self, key, *values):
        return self._push("LPUSH", key, values)

    def cmd_rpush(self, key, *values):
        return self._push("RPUSH", key, values)

    def cmd_lpop(self, key):
        entry, err = self._typed(key, LIST)
        if err:
            return [err]
        if entry is None or not entry.value:
            return [NIL]
        value = entry.value[0]
        self._write(["LPOP", key])
        return [value]

    def cmd_lrange(self, key, start, stop):
        first, last = parse_int(start), parse_int(stop)
        if first is None or last is None:
            return [ERR_INT]
        entry, err = self._typed(key, LIST)
        if err:
            return [err]
        items = entry.value if entry else []
        size = len(items)
        # Negative indexes count from the end, like Redis (-1 = last item).
        if first < 0:
            first = max(0, size + first)
        if last < 0:
            last = size + last
        last = min(last, size - 1)
        if first > last:
            return [EMPTY]
        return items[first : last + 1]

    # ----- Counters ---------------------------------------------------
    def _add(self, key, amount):
        entry, err = self._typed(key, STRING)
        if err:
            return [err]
        current = parse_int(entry.value) if entry else 0
        if current is None:
            return [ERR_INT]
        new_value = str(current + amount)
        # Stored as a plain SET so the TTL is kept separately below.
        when = self.expiry.get(key)
        records = [["SET", key, new_value]]
        if when is not None:
            records.append(["EXPIREAT", key, when])
        self._write(*records)
        return [new_value]

    def cmd_incr(self, key):
        return self._add(key, 1)

    def cmd_decr(self, key):
        return self._add(key, -1)

    # ----- Management -------------------------------------------------
    def cmd_flushdb(self):
        self._write(["FLUSHDB"])
        return [OK]
