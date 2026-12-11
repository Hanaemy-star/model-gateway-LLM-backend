"""Fail CI when runtime databases, secrets or packaging leftovers are tracked."""

from __future__ import annotations

import subprocess
import sys
from pathlib import PurePosixPath


def is_forbidden(rel: str) -> bool:
    p = PurePosixPath(rel.replace("\\", "/"))
    n = p.name.lower()
    if n.startswith("packet_09_") or n.endswith(".bak"):
        return True
    if n == ".env" or (n.startswith(".env.") and n not in (".env.example", ".env.template")):
        return True
    if n.endswith((".pem", ".key", ".p12", ".pfx")):
        return True
    if n.endswith((".db", ".db3", ".sqlite", ".sqlite3", ".sqlite-wal", ".sqlite-shm", ".sqlite-journal", ".sqlite3-wal", ".sqlite3-shm", ".sqlite3-journal", ".db-wal", ".db-shm", ".db-journal")):
        return True
    if ".local" in p.parts or "data" in p.parts:
        return True
    return False


def main() -> int:
    result = subprocess.run(["git", "ls-files", "-z"], capture_output=True, check=True)
    paths = [b.decode("utf-8", errors="replace") for b in result.stdout.split(b"\0") if b]
    bad = [name for name in paths if is_forbidden(name)]
    if bad:
        print("Forbidden tracked files:")
        for path in bad:
            print("  " + path)
        return 1
    print(f"Submission hygiene OK: {len(paths)} tracked files, no databases or leftover packets.")
    return 0


if __name__ == "__main__":
    sys.exit(main())
