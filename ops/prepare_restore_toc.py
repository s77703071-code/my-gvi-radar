"""Keep the target's bootstrap public schema and retain archived object ACLs."""

import re
import sys


PUBLIC_NAMESPACE = re.compile(r"\d+;\s+\d+\s+\d+\s+SCHEMA\s+-\s+public\s+[^\s]+\s*")


def prepare_restore_toc(inventory):
    """Exclude only the public namespace itself from pg_restore's object list."""
    return "".join(line for line in inventory.splitlines(keepends=True) if not PUBLIC_NAMESPACE.fullmatch(line))


if __name__ == "__main__":
    sys.stdout.write(prepare_restore_toc(sys.stdin.read()))
