"""Append-only log file storage.

Every change to the database is written as one line at the end of
``data.db``. Each line is a JSON array such as ``["SET", "name", "tyler"]``.
JSON keeps values with spaces or special characters intact.

On startup the log is read from top to bottom and each record is applied
again, which rebuilds the in-memory index ("replaying the log").
"""

import json
import os


class AppendOnlyLog:
    """Writes records to, and reads records from, an append-only file."""

    def __init__(self, path):
        self.path = path

    def append(self, records):
        """Append one or more records and force them to disk immediately."""
        if not records:
            return
        lines = "".join(json.dumps(record) + "\n" for record in records)
        # Mode "a" only ever adds to the end of the file; nothing is rewritten.
        with open(self.path, "a", encoding="utf-8") as handle:
            handle.write(lines)
            handle.flush()
            os.fsync(handle.fileno())

    def replay(self):
        """Yield every complete record in the log, oldest first.

        A crash can leave a half-written final line; such lines are skipped
        so the rest of the data still loads.
        """
        if not os.path.exists(self.path):
            return
        with open(self.path, encoding="utf-8") as handle:
            for line in handle:
                line = line.strip()
                if not line:
                    continue
                try:
                    record = json.loads(line)
                except json.JSONDecodeError:
                    continue
                if isinstance(record, list) and record:
                    yield record
