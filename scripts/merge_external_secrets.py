"""Merge third-party keys from the environment (GitHub secrets) into the external Secrets Manager secret.
Only non-empty values are written; keys set by hand in AWS stay. Prints key names, never values.
Usage: python scripts/merge_external_secrets.py <secret-name> KEY1 KEY2 ..."""

from __future__ import annotations

import json
import os
import subprocess
import sys


def main() -> None:
    name, keys = sys.argv[1], sys.argv[2:]
    current = json.loads(
        subprocess.run(  # noqa: S603
            [
                "aws",  # noqa: S607
                "secretsmanager",
                "get-secret-value",
                "--secret-id",
                name,
                "--query",
                "SecretString",
                "--output",
                "text",
            ],
            check=True,
            capture_output=True,
            text=True,
        ).stdout
    )
    changed = [k for k in keys if os.environ.get(k) and current.get(k) != os.environ[k]]
    for k in changed:
        current[k] = os.environ[k]
    if changed:
        subprocess.run(  # noqa: S603
            [
                "aws",  # noqa: S607
                "secretsmanager",
                "put-secret-value",
                "--secret-id",
                name,
                "--secret-string",
                "file:///dev/stdin",
            ],
            check=True,
            input=json.dumps(current),
            text=True,
            capture_output=True,
        )
    empty = [k for k in keys if not current.get(k)]
    print(f"updated: {', '.join(changed) or 'nothing'}; empty: {', '.join(empty) or 'none'}")


if __name__ == "__main__":
    main()
