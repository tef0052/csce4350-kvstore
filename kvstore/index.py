"""In-memory index used by the key-value store.

The assignment forbids using the language's built-in dictionary/map types
for the index, so this module implements its own structure: a sorted array
of keys with a parallel array of values, searched with binary search.

Keeping the keys sorted gives two benefits:
  * lookups, inserts and deletes find their position in O(log n) steps
  * RANGE queries are a simple slice of the already-sorted key array
"""


class SortedIndex:
    """An ordered key -> value index built on two parallel arrays."""

    def __init__(self):
        self._keys = []
        self._values = []

    def _position(self, key):
        """Return the index where ``key`` is, or where it would be inserted."""
        low, high = 0, len(self._keys)
        while low < high:
            mid = (low + high) // 2
            if self._keys[mid] < key:
                low = mid + 1
            else:
                high = mid
        return low

    def _find(self, key):
        """Return the position of ``key`` if present, otherwise -1."""
        pos = self._position(key)
        if pos < len(self._keys) and self._keys[pos] == key:
            return pos
        return -1

    def get(self, key, default=None):
        """Return the value stored for ``key`` or ``default``."""
        pos = self._find(key)
        return self._values[pos] if pos >= 0 else default

    def contains(self, key):
        """Return True if ``key`` is in the index."""
        return self._find(key) >= 0

    def set(self, key, value):
        """Insert or replace ``key``. Last write wins.

        Returns True if the key was new, False if it replaced a value.
        """
        pos = self._position(key)
        if pos < len(self._keys) and self._keys[pos] == key:
            self._values[pos] = value
            return False
        self._keys.insert(pos, key)
        self._values.insert(pos, value)
        return True

    def delete(self, key):
        """Remove ``key``. Returns True if it existed."""
        pos = self._find(key)
        if pos < 0:
            return False
        del self._keys[pos]
        del self._values[pos]
        return True

    def range_keys(self, start, end=None):
        """Return keys k with start <= k <= end, in lexicographic order.

        ``end=None`` means there is no upper limit.
        """
        low = self._position(start)
        result = []
        for i in range(low, len(self._keys)):
            if end is not None and self._keys[i] > end:
                break
            result.append(self._keys[i])
        return result

    def items(self):
        """Return (key, value) pairs in key order."""
        return list(zip(self._keys, self._values, strict=True))

    def clear(self):
        """Remove every entry."""
        self._keys = []
        self._values = []

    def __len__(self):
        return len(self._keys)
