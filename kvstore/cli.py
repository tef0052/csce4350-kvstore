"""Command-line interface: read commands on STDIN, print results on STDOUT.

No prompt is printed, so the program works the same whether a person is
typing or a tester is piping commands in.
"""

import shlex
import sys

from kvstore.db import Database


def tokenize(line):
    """Split a command line into tokens, honouring "quoted values"."""
    try:
        return shlex.split(line)
    except ValueError:
        # Unbalanced quotes: fall back to plain whitespace splitting.
        return line.split()


def run(stdin=sys.stdin, stdout=sys.stdout, path="data.db"):
    """Main loop. Returns when EXIT is read or input ends."""
    db = Database(path)
    for line in stdin:
        tokens = tokenize(line)
        if not tokens:
            continue
        if tokens[0].upper() == "EXIT":
            break
        for output in db.execute(tokens):
            stdout.write(output + "\n")
        stdout.flush()  # make each answer visible right away
    return 0
