"""
Generate a password hash for [auth] mode = local.

    python -m app.hashpw
    docker run --rm -it webvirt python -m app.hashpw

Paste the printed line into config.ini as:  password_hash = scrypt$...
"""
from __future__ import annotations

import getpass
import sys

from .passwords import hash_password


def main() -> int:
    pw = getpass.getpass("Password: ")
    if len(pw) < 12:
        print("Password must be at least 12 characters.", file=sys.stderr)
        return 1
    if getpass.getpass("Repeat password: ") != pw:
        print("Passwords do not match.", file=sys.stderr)
        return 1
    print(hash_password(pw))
    return 0


if __name__ == "__main__":
    sys.exit(main())
