"""Glean Code REPL entry point."""
from __future__ import annotations

import sys
from typing import List, Optional

from . import __version__, ui
from . import history as _history
from .commands import Session, dispatch
from .completion import setup_readline
from .config import Config
# Importing auth_commands registers the `/auth` command (browser/SSO login).
from . import auth_commands  # noqa: F401


def _run_line(session: Session, line: str) -> bool:
    """dispatch, with a guard so one bad command never ends the session."""
    try:
        return dispatch(session, line)
    except Exception as e:  # defensive: never crash the REPL
        ui.print_err(f"Unhandled error: {e}")
        return False


def run_piped(session: Session, lines) -> int:
    """Run each line of a non-interactive stdin. Returns the process exit code.

    Every line runs even after a failure — a script of independent commands
    should not stop at the first — but the exit code is 1 if any failed, so
    `echo '/search q' | glean-code && ...` behaves as a shell user expects.
    """
    ok = True
    for line in lines:
        if not _run_line(session, line):
            ok = False
        if not session.running:
            break
    return 0 if ok else 1


def _sync_readline(line: str, sanitized: Optional[str]) -> None:
    """Replace readline's copy of a line with its sanitized form.

    readline records exactly what was typed, so without this a token typed
    into `/login --token ...` would sit in the up-arrow buffer.
    """
    try:
        import readline
    except ImportError:
        return
    n = readline.get_current_history_length()
    if n <= 0:
        return
    try:
        if readline.get_history_item(n) != line:
            return
        if sanitized and sanitized != line:
            readline.replace_history_item(n - 1, sanitized)
    except Exception:
        pass


def _load_readline_history(entries: List[str]) -> None:
    try:
        import readline
    except ImportError:
        return
    for entry in entries:
        readline.add_history(entry)


def main(argv: Optional[List[str]] = None) -> None:
    config = Config.load()
    session = Session(config)

    # Non-interactive mode: pipe a command in and it runs once. No banner,
    # so stdout carries only the command's output, and an exit code a script
    # can test.
    if not sys.stdin.isatty():
        sys.exit(run_piped(session, sys.stdin))

    print(ui.render_getting_started(
        __version__,
        config.effective_mode,
        has_token=config.is_live_ready,
        instance=config.instance,
    ))

    session.history_file = _history.HISTORY_PATH
    session.command_history.extend(_history.load())
    setup_readline()
    _load_readline_history(session.command_history)

    # Terminal title tracks mode and instance, so several open windows stay
    # tellable apart. Only rewritten when the state actually changes.
    last_title = None
    try:
        while session.running:
            try:
                title = ui.title_text(
                    mode=config.effective_mode,
                    instance=config.instance,
                    has_token=config.is_live_ready,
                    style_name=config.window_title,
                    profile=config.profile,
                )
                if title and title != last_title:
                    ui.set_title(title)
                    last_title = title

                bar = ui.status_bar(
                    mode=config.effective_mode,
                    instance=config.instance,
                    has_token=config.is_live_ready,
                    act_as=config.act_as,
                    chat_id=session.current_chat_id,
                    profile=config.profile,
                )
                if bar:
                    print(bar)
                line = input(ui.prompt_str(config.effective_mode))
            except (EOFError, KeyboardInterrupt):
                print()
                break
            before = len(session.command_history)
            _run_line(session, line)
            if len(session.command_history) > before:
                _sync_readline(line, session.command_history[-1])
    finally:
        if last_title:
            ui.clear_title()


if __name__ == "__main__":
    main()
