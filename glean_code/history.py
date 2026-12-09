"""Persistent command history, shared by `/history` and readline's up-arrow.

One sanitized command per line in ~/.gleancode/history (0600). Lines are
sanitized *before* they reach this module — see commands._sanitize_for_history
— so a literal token typed into `/login --token ...` never lands on disk.

Kept out of Session's constructor on purpose: the REPL opts in by setting
Session.history_file, so tests that build a Session never touch the home dir.
"""
from __future__ import annotations

import os
from pathlib import Path
from typing import List, Optional

from .config import CONFIG_DIR

HISTORY_PATH = CONFIG_DIR / "history"

# Enough to be useful, small enough that rewriting the file on trim is cheap.
MAX_LINES = 1000


def load(path: Optional[Path] = None, limit: int = MAX_LINES) -> List[str]:
    """The most recent `limit` entries, oldest first. Missing file -> []."""
    path = path or HISTORY_PATH
    try:
        lines = path.read_text(encoding="utf-8").splitlines()
    except (FileNotFoundError, OSError, UnicodeDecodeError):
        return []
    return [ln for ln in lines if ln.strip()][-limit:]


def append(line: str, path: Optional[Path] = None, limit: int = MAX_LINES) -> None:
    """Append one (already sanitized) entry, trimming the file past `limit`.

    Never raises: history is a convenience, and a read-only home directory
    must not stop a command from running.
    """
    path = path or HISTORY_PATH
    line = line.replace("\n", " ").strip()
    if not line:
        return
    try:
        path.parent.mkdir(parents=True, exist_ok=True)
        # O_CREAT with 0600 so the file is never world-readable, even briefly.
        fd = os.open(str(path), os.O_WRONLY | os.O_APPEND | os.O_CREAT, 0o600)
        with os.fdopen(fd, "a", encoding="utf-8") as fh:
            fh.write(line + "\n")
        lines = load(path, limit=limit * 2)
        if len(lines) > limit:
            path.write_text("\n".join(lines[-limit:]) + "\n", encoding="utf-8")
            os.chmod(path, 0o600)
    except OSError:
        pass
