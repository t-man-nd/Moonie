"""Secret references `accounts/<file>.json#<index>` (plan §4).

Standard library only: the Gateway config and the Wine worker share it.
The forbidden check runs on the reference string, before any file is opened.
"""

import json
from pathlib import Path, PurePosixPath

ALLOWED_SECRET_FILES = frozenset({"demo.json", "sandbox.json"})
FORBIDDEN_SECRET_FILES = frozenset({"live.json"})


class SecretRefError(ValueError):
    """Raised for a secret reference that must never be opened."""


def parse_secret_ref(ref: str) -> tuple[PurePosixPath, int]:
    path_part, sep, index_part = ref.partition("#")
    path = PurePosixPath(path_part.replace("\\", "/"))
    if path.name.lower() in FORBIDDEN_SECRET_FILES:
        raise SecretRefError(f"secret file '{path.name}' is forbidden in v0.0")
    if not sep or not index_part.isdigit():
        raise SecretRefError("secret_ref must look like 'accounts/<file>.json#<index>'")
    if path.parent != PurePosixPath("accounts") or path.name not in ALLOWED_SECRET_FILES:
        raise SecretRefError(f"secret_ref must point to accounts/{sorted(ALLOWED_SECRET_FILES)}")
    return path, int(index_part)


def load_secret(repo_root: Path, ref: str) -> dict[str, str]:
    """Read one account entry {id, server, mt_id, password}. Never logs values."""
    relative, index = parse_secret_ref(ref)
    path = repo_root.joinpath(*relative.parts)
    entries = json.loads(path.read_text(encoding="utf-8"))
    if not isinstance(entries, list) or not 0 <= index < len(entries):
        raise SecretRefError(f"{relative} has no entry #{index}")
    entry = entries[index]
    missing = {"server", "mt_id", "password"} - set(entry)
    if missing:
        raise SecretRefError(f"{relative}#{index} lacks {sorted(missing)}")
    return {k: str(v) for k, v in entry.items()}
