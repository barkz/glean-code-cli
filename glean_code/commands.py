"""Slash command parser and handlers.

The parser supports positional args, --flags with values and bare --flags.
Quoted strings are preserved. JSON arguments can be passed as a single token.
"""
from __future__ import annotations

import contextlib
import csv
import functools
import io
import json
import os
import re
import shlex
import socket
import sys
import time
import urllib.error
import urllib.parse
import urllib.request
import webbrowser
from pathlib import Path
from typing import Any, Callable, Dict, List, Optional, Tuple  # noqa: F401

from . import __version__
from . import ui
from . import history as _history
from . import mock_generate as _mockgen
from . import _indexing_walk as _walk
from . import flow as _flow
from . import graph as _graph
from . import mcp_control as _mcp
from . import personal as _personal
from .client import GleanClient, GleanError, agent_output_text, stream_citations, stream_text
from .config import (
    Config,
    MODES,
    OUTPUTS,
    PROFILE_KEYS,
    SECURE_REFS,
    TOKEN_KEYS,
    is_secure_ref,
    mask_token,
    normalize_instance_host,
    resolve_secure,
)
from .help_docs import DOCS, COMMAND_GROUPS
from .scaffold import TEMPLATES, write_scaffold, default_dir as _scaffold_default_dir


# -------------------- token display + sanitization --------------------

def _display_token(value: Optional[str]) -> str:
    """Render a stored token for display.

    - Secure refs are shown verbatim with an env-var-set indicator.
    - Literal tokens are masked to last 4 chars.
    - None / empty renders as a dim placeholder.
    """
    if not value:
        return ui.style("(unset)", ui.C.YELLOW)
    if is_secure_ref(value):
        env_var = SECURE_REFS[value]
        if resolve_secure(value):
            return f"{value} {ui.style(f'(${env_var} set)', ui.C.GREEN)}"
        return f"{value} {ui.style(f'(${env_var} not set)', ui.C.RED)}"
    return ui.style("***" + str(value)[-4:], ui.C.GREEN)


def _sanitize_for_history(line: str) -> str:
    """Strip secret-looking values from a command line before storing it.

    Masks:
      - the value after --token / --indexing-token / --indexing_token
      - the value after `/config set api_token` and `/config set indexing_token`
    Secure-ref pointers (e.g. `token.secure.client`) are kept verbatim — they
    are not secrets.
    """
    try:
        toks = shlex.split(line)
    except ValueError:
        # An unbalanced quote defeats shlex. This line is about to be written
        # to ~/.gleancode/history, so mask by pattern instead of passing it on.
        return _mask_unparseable(line)
    out: List[str] = []
    i = 0
    sensitive_flags = {"--token", "--indexing-token", "--indexing_token"}
    sensitive_keys  = {"api_token", "indexing_token"}
    while i < len(toks):
        cur = toks[i]
        out.append(cur)
        # `--token <value>` style
        if cur in sensitive_flags and i + 1 < len(toks):
            nxt = toks[i + 1]
            out.append(nxt if is_secure_ref(nxt) else "***")
            i += 2
            continue
        # `/config set <key> <value>` style
        if (cur == "set"
                and i >= 1 and toks[i - 1].lstrip("/") == "config"
                and i + 2 < len(toks)
                and toks[i + 1] in sensitive_keys):
            out.append(toks[i + 1])
            val = toks[i + 2]
            out.append(val if is_secure_ref(val) else "***")
            i += 3
            continue
        i += 1
    return " ".join(shlex.quote(t) for t in out)


_SECRET_AFTER_FLAG = re.compile(
    r"(--(?:token|indexing-token|indexing_token)\s+)(\S+)")
_SECRET_AFTER_CONFIG = re.compile(
    r"(config\s+set\s+(?:api_token|indexing_token)\s+)(\S+)")


def _mask_unparseable(line: str) -> str:
    """Regex fallback for _sanitize_for_history when shlex cannot split a line."""
    def mask(m: "re.Match") -> str:
        value = m.group(2).strip("'\"")
        return m.group(1) + (value if is_secure_ref(value) else "***")
    return _SECRET_AFTER_CONFIG.sub(mask, _SECRET_AFTER_FLAG.sub(mask, line))


# -------------------- arg parsing --------------------

# Flags that are switches, never followed by a value. Without this list
# `/chat --new what changed?` parsed "what" as the value of --new and sent only
# "changed?". `--url` is absent on purpose: /mcp uses it bare, but most commands
# give it a value.
BOOLEAN_FLAGS = frozenset({
    "json", "new", "stream", "explain", "no-terms", "no-browser", "reindex",
    "with-counts", "with-status", "dry-run", "no-per-user", "unlisted", "public",
    "all", "print", "no-open", "stdio", "mock", "meta", "assistant", "agents",
    "use", "clear",
})


class FlagError(Exception):
    """A flag value that cannot be used; dispatch reports it as a usage error."""


def _num_flag(flags: Dict[str, Any], *names: str, default: Any = None,
              kind: Callable[[Any], Any] = int, minimum: Optional[float] = None) -> Any:
    """Read a numeric flag, trying each spelling in `names` in turn.

    A bad value raises FlagError, which dispatch turns into a usage message,
    instead of a ValueError the REPL can only report as "Unhandled error". A
    bare `--limit` with no value is an error too, rather than int(True) == 1.
    """
    for name in names:
        if name not in flags:
            continue
        raw = flags[name]
        if raw is True:
            raise FlagError(f"--{name} needs a value.")
        try:
            value = kind(raw)
        except (TypeError, ValueError):
            noun = "an integer" if kind is int else "a number"
            raise FlagError(f"--{name} must be {noun}, not {raw!r}.") from None
        if minimum is not None and value < minimum:
            raise FlagError(f"--{name} must be at least {minimum:g}.")
        return value
    return default


def parse_args(tokens: List[str]) -> Tuple[List[str], Dict[str, Any]]:
    positional: List[str] = []
    flags: Dict[str, Any] = {}
    i = 0
    while i < len(tokens):
        t = tokens[i]
        if t.startswith("--"):
            key = t[2:]
            if key in BOOLEAN_FLAGS:
                flags[key] = True
                i += 1
            elif i + 1 < len(tokens) and not tokens[i + 1].startswith("--"):
                flags[key] = tokens[i + 1]
                i += 2
            else:
                flags[key] = True
                i += 1
        else:
            positional.append(t)
            i += 1
    return positional, flags


# -------------------- rendering helpers --------------------

def _render_chat_response(resp: Dict[str, Any]) -> str:
    msgs = resp.get("messages", [])
    out = []
    for m in msgs:
        frags = m.get("fragments", [])
        text = "".join(f.get("text", "") for f in frags)
        out.append(text)
        cites = m.get("citations") or []
        if cites:
            lines = []
            for c in cites:
                d = c.get("sourceDocument", {})
                lines.append(f"{d.get('title','(untitled)')}  {ui.style(d.get('url',''), ui.C.GREY, ui.C.UNDER)}")
            out.append("\n" + ui.style("Citations", ui.C.CYAN, ui.C.BOLD) + "\n" + ui.bullet_list(lines))
    return "\n\n".join(out).strip() or "(no content)"


def _result_byline(r: Dict[str, Any]) -> str:
    """'Priya Raman · Document · updated 4 days ago', from whatever the API gave us."""
    md = r.get("metadata") or (r.get("document") or {}).get("metadata") or {}
    author = md.get("author")
    if isinstance(author, dict):
        author = author.get("name") or author.get("email")
    parts = [author, md.get("documentType"), md.get("container"), md.get("updatedAgo")]
    return "  ·  ".join(p for p in parts if p)


_BAR_WIDTH = 8


def _score_bar(ratio: float, width: int = _BAR_WIDTH) -> str:
    """A bar relative to the top hit. Deliberately not labelled as a percentage.

    bm25 scores are corpus-relative and carry no absolute meaning, so a figure
    like "98% relevant" would manufacture a confidence the algorithm never
    computed. A bar shows the same spacing without claiming to be a probability.
    """
    filled = max(1, min(width, round(width * max(0.0, ratio))))
    return "\u2588" * filled + "\u00b7" * (width - filled)


def _render_explain(ex: Dict[str, Any]) -> List[str]:
    """The `--explain` block for one result: where it matched and how well."""
    lines: List[str] = []

    where: List[str] = []
    if ex.get("heading"):
        where.append(str(ex["heading"]))
    matched_chunks, total_chunks = ex.get("matched_chunks"), ex.get("total_chunks")
    if matched_chunks and total_chunks:
        where.append(f"{matched_chunks} of {total_chunks} passage"
                     f"{'s' if total_chunks != 1 else ''} matched")
    if where:
        lines.append(ui.style("   \u203a " + "  \u00b7  ".join(where), ui.C.TEAL))

    matched, missed = ex.get("matched_terms") or [], ex.get("missed_terms") or []
    if matched or missed:
        text = "matched: " + (", ".join(matched) if matched else "(none)")
        line = ui.style(f"   \u203a {text}", ui.C.TEAL)
        if missed:
            # The whole point of the flag: a hit that matched one term out of
            # four is here because the query is ORed, not because it is on topic.
            line += ui.style(f"   missed: {', '.join(missed)}", ui.C.YELLOW)
        lines.append(line)

    score = ex.get("score")
    if score is not None:
        bar = _score_bar(ex.get("score_ratio") or 0.0)
        tail = f" bm25 {score:g}  {bar}"
        tied = ex.get("tied_with") or []
        if tied:
            joined = ", ".join(f"#{n}" for n in tied)
            tail += f"   (tied with {joined} \u2014 ordering between them is arbitrary)"
        lines.append(ui.style(f"   \u203a{tail}", ui.C.GREY))
    return lines


def _render_search(resp: Dict[str, Any], start: int = 1) -> str:
    results = resp.get("results", [])
    # The banner belongs to the response, not to one command, so a plain
    # /search in local mode carries it just as /personal search does.
    banner = ([ui.style(_personal.LOCAL_BANNER, ui.C.YELLOW)]
              if resp.get("localIndex") else [])
    if not results:
        return "\n\n".join(banner + [ui.style("No results.", ui.C.GREY)])
    lines = list(banner)
    for i, r in enumerate(results, start):
        title = r.get("title", "(untitled)")
        url   = r.get("url", "")
        ds    = r.get("datasource", "")
        snip  = ""
        snips = r.get("snippets") or []
        if snips:
            snip = snips[0].get("text", "")
        header = f"{ui.style(str(i)+'.', ui.C.BLUE, ui.C.BOLD)} {ui.style(title, ui.C.WHITE, ui.C.BOLD)}"
        meta = ui.style(f"   {ds}  {url}", ui.C.GREY)
        byline = _result_byline(r)
        byline_line = ui.style(f"   {byline}", ui.C.GREY) if byline else ""
        body = ui.style(f"   {snip}", ui.C.WHITE) if snip else ""
        explain = _render_explain(r["explain"]) if r.get("explain") else []
        lines.append("\n".join(
            x for x in [header, meta, byline_line, *explain, body] if x))
    return "\n\n".join(lines)


def _render_json(data: Any) -> str:
    return json.dumps(data, indent=2, ensure_ascii=False)


# -------------------- registry --------------------

Handler = Callable[["Session", List[str], Dict[str, Any]], None]


class Session:
    """Per-run state shared across commands."""
    def __init__(self, config: Config):
        self.config = config
        self.client = GleanClient(config)
        self.current_chat_id: Optional[str] = None
        self.command_history: List[str] = []
        self.running = True
        # Set by the REPL to persist history; None keeps it in memory only, so
        # tests and embedders never write to the user's home directory.
        self.history_file: Optional[Path] = None
        # The last /search, so /more can fetch its next page.
        self.last_search: Optional[Dict[str, Any]] = None

    def refresh_client(self) -> None:
        self.client = GleanClient(self.config)


HANDLERS: Dict[str, Handler] = {}


def register(name: str):
    """Add a handler to HANDLERS.

    The stored and returned function reports a FlagError as a usage message,
    so a bad numeric flag fails cleanly however the handler is reached:
    through dispatch, the planner, or a direct call.
    """
    def deco(fn: Handler) -> Handler:
        @functools.wraps(fn)
        def handler(s: "Session", pos, flags):
            try:
                return fn(s, pos, flags)
            except FlagError as e:
                ui.print_err(str(e))
        HANDLERS[name] = handler
        return handler
    return deco


# -------------------- shell commands --------------------

@register("help")
def cmd_help(s: Session, pos, flags):
    if pos:
        name = pos[0].lstrip("/")
        doc = DOCS.get(name)
        if not doc:
            ui.print_err(f"Unknown command: {name}")
            return
        print(ui.rule(f"/{name}"))
        print("  " + ui.style(doc["summary"], ui.C.WHITE))
        print()
        print("  " + ui.style("Usage", ui.C.CYAN, ui.C.BOLD))
        print("    " + ui.style(doc["usage"], ui.C.YELLOW))
        if doc["params"]:
            print()
            print("  " + ui.style("Parameters", ui.C.CYAN, ui.C.BOLD))
            print(ui.kv_table([(n, d) for n, d in doc["params"]]))
        if doc["examples"]:
            print()
            print("  " + ui.style("Examples", ui.C.CYAN, ui.C.BOLD))
            for ex in doc["examples"]:
                print("    " + ui.style(ex, ui.C.GREEN))
        print()
        print("  " + ui.style("Endpoint", ui.C.CYAN, ui.C.BOLD) + "  " +
              ui.style(str(doc["endpoint"]), ui.C.PURPLE))
        print(ui.rule())
        return

    print(ui.rule("Glean Code commands"))
    for group, names in COMMAND_GROUPS:
        print("\n  " + ui.style(group, ui.C.CYAN, ui.C.BOLD))
        rows = [("/" + n, DOCS[n]["summary"]) for n in names if n in DOCS]
        print(ui.kv_table(rows, colour=ui.C.BLUE))
    print()
    print("  " + ui.style("Tip:", ui.C.YELLOW, ui.C.BOLD) +
          " type /help <command> for details and examples.")
    print(ui.rule())


@register("exit")
def cmd_exit(s: Session, pos, flags):
    s.running = False
    discussions_url = "https://github.com/barkz/glean-code-cli/discussions"
    discussions_link = ui.hyperlink(discussions_url, ui.style("Discussions", ui.C.CYAN, ui.C.UNDER))
    print()
    print(ui.style(
        "Thank you for using Glean Code. Ideas, questions, comments join ",
        ui.C.CYAN,
    ) + discussions_link + ui.style(".", ui.C.CYAN))


@register("quit")
def cmd_quit(s: Session, pos, flags):
    cmd_exit(s, pos, flags)


@register("clear")
def cmd_clear(s: Session, pos, flags):
    print("\033[2J\033[H", end="")


@register("status")
def cmd_status(s: Session, pos, flags):
    cfg = s.config
    rows = [
        ("profile",       cfg.profile or ui.style("(none — /profile save <name>)", ui.C.GREY)),
        ("instance",      cfg.instance or ui.style("(unset)", ui.C.GREY)),
        ("base_url",      cfg.effective_base_url or ui.style("(computed from instance)", ui.C.GREY)),
        ("api_token",     _display_token(cfg.api_token)),
        ("indexing_token", _display_token(cfg.indexing_token)),
        ("act_as",        cfg.act_as or ui.style("(none)", ui.C.GREY)),
        ("mode",          ui.style(cfg.effective_mode, ui.C.GREEN if cfg.effective_mode == "live" else ui.C.YELLOW)),
        ("mode setting",  cfg.mode),
        ("default_page_size", str(cfg.default_page_size)),
        ("output",        cfg.output),
        ("timeout",       f"{cfg.timeout}s, {cfg.max_retries} retries"),
        ("mock_corpus",   cfg.mock_corpus_path or ui.style("(built-in Acme corpus)", ui.C.GREY)),
        ("local index",   _personal_status_line()),
        ("current_chat_id",   s.current_chat_id or ui.style("(none)", ui.C.GREY)),
        ("config file",   "~/.gleancode/config.json"),
    ]
    print(ui.rule("status"))
    print(ui.kv_table(rows))
    print(ui.rule())


def _personal_status_line() -> str:
    docs = _personal_doc_count()
    if docs is None:
        return ui.style("(not built — /personal index <folder>)", ui.C.GREY)
    return ui.style(f"{docs} document(s)  ~/.gleancode/personal.db",
                    ui.C.GREEN if docs else ui.C.GREY)


def _frontend_host(instance: str) -> str:
    """Map a Glean backend host to its user-facing frontend host.

    `acme-be.glean.com` -> `acme.glean.com`. If the host has no `-be` suffix
    on its first label, it's returned unchanged. Strips any scheme/path the
    user may have stored.
    """
    host = instance.strip().rstrip("/")
    if "://" in host:
        host = host.split("://", 1)[1]
    host = host.split("/", 1)[0]
    parts = host.split(".", 1)
    if len(parts) == 2 and parts[0].endswith("-be"):
        parts[0] = parts[0][:-3]
        host = ".".join(parts)
    return host


@register("open")
def cmd_open(s: Session, pos, flags):
    """Open the configured instance in the default web browser.

    Optional positional or --path argument appends a path. Use --print to
    print the URL without launching the browser (handy for SSH sessions).
    """
    if not s.config.instance:
        ui.print_err("No instance set. Run /login --instance <host> first.")
        return
    path = flags.get("path") or (pos[0] if pos else "")
    if path and not path.startswith("/"):
        path = "/" + path
    url = f"https://{_frontend_host(s.config.instance)}{path}"
    if flags.get("print") or flags.get("dry-run"):
        print(url)
        return
    ui.print_info(f"Opening {url}")
    try:
        webbrowser.open(url, new=2)
    except Exception as e:
        ui.print_err(f"Could not open browser: {e}")
        ui.print_info(f"URL: {url}")


@register("login")
def cmd_login(s: Session, pos, flags):
    """Log in with OAuth, or preserve the legacy API-token login syntax."""
    instance = flags.get("instance") or (pos[0] if pos else None)
    token = flags.get("token")

    if token is None or token is True:
        if not instance:
            ui.print_err("Usage: /login <hostname-or-instance-id> [--no-browser]")
            ui.print_info("Example: /login acme or /login acme-be.glean.com")
            return
        # Import lazily so commands remain usable in tests and in deployments
        # that only need the token-based path.
        from .auth_commands import cmd_auth

        oauth_flags = dict(flags)
        oauth_flags["instance"] = instance
        cmd_auth(s, ["login"], oauth_flags)
        return

    act_as = flags.get("act-as") or flags.get("act_as")
    raw = str(instance).strip() if instance else ""
    host = normalize_instance_host(raw)
    if not host:
        ui.print_err(f"That does not look like a Glean hostname or instance ID: '{raw}'")
        ui.print_info("Expected something like acme, acme-be, or acme-be.glean.com")
        return

    parsed = urllib.parse.urlsplit(raw if "://" in raw else f"//{raw}")
    scheme = parsed.scheme or "https"
    path = parsed.path.lstrip("/")
    base_url = (
        f"{scheme}://{host}/{path}".rstrip("/")
        if "/rest/api/" in path
        else f"{scheme}://{host}/rest/api/v1"
    )

    s.config.instance = host
    s.config.base_url = base_url
    s.config.api_token = str(token)
    if act_as:
        s.config.act_as = str(act_as)
    s.config.save()
    s.refresh_client()
    ui.print_ok(f"Logged in to {host}.")
    ui.print_info(f"Base URL: {base_url}")
    ui.print_info(f"Mode is now {s.config.effective_mode}.")
    ui.print_info("Run /doctor to verify DNS and auth.")


@register("logout")
def cmd_logout(s: Session, pos, flags):
    from .auth import AuthManager

    AuthManager(s.config).logout()
    s.config.api_token = None
    s.config.act_as = None
    s.config.save()
    s.refresh_client()
    ui.print_ok("Credentials cleared. Back to mock mode.")


# Integer config keys and their minimum value.
_CONFIG_INT_KEYS = {"default_page_size": 1, "timeout": 1, "max_retries": 0,
                    "redirect_port": 1}
_CONFIG_CHOICES = {"output": OUTPUTS, "mode": MODES}


@register("config")
def cmd_config(s: Session, pos, flags):
    if not pos or pos[0] == "list":
        # Literal tokens are masked everywhere they appear, saved profiles
        # included; secure-ref names are not secrets and stay verbatim.
        print(ui.rule("config"))
        print(_render_json(s.config.to_display_dict()))
        print(ui.rule())
        return
    action = pos[0]
    if action == "get" and len(pos) >= 2:
        key = pos[1]
        if not hasattr(s.config, key):
            ui.print_err(f"Unknown config key: {key}")
            return
        if key == "profiles":
            print(_render_json(s.config.to_display_dict()["profiles"]))
            return
        value = getattr(s.config, key)
        print(mask_token(value) if key in TOKEN_KEYS else value)
        return
    if action == "set" and len(pos) >= 3:
        key, value = pos[1], pos[2]
        if key in ("profile", "profiles"):
            ui.print_err("Profiles are managed with /profile save|use|delete.")
            return
        if not hasattr(s.config, key):
            ui.print_err(f"Unknown config key: {key}")
            return
        if key in _CONFIG_INT_KEYS:
            low = _CONFIG_INT_KEYS[key]
            try:
                value = int(value)
            except ValueError:
                ui.print_err(f"{key} must be an integer.")
                return
            if value < low:
                ui.print_err(f"{key} must be at least {low}.")
                return
        if key in _CONFIG_CHOICES and value not in _CONFIG_CHOICES[key]:
            ui.print_err(f"{key} must be one of: {', '.join(_CONFIG_CHOICES[key])}.")
            return
        setattr(s.config, key, value)
        s.config.save()
        s.refresh_client()
        ui.print_ok(f"{key} updated.")
        return
    ui.print_err("Usage: /config [get <key> | set <key> <value> | list]")


def _mcp_status(s: Session) -> None:
    version, compatible = _mcp.mcp_package()
    if version is None:
        pkg = ui.style("not installed", ui.C.RED)
    elif compatible:
        pkg = ui.style(f"{version}  (v1 line, compatible)", ui.C.GREEN)
    else:
        pkg = ui.style(f"{version}  (v2 — no mcp.server.fastmcp)", ui.C.RED)

    state = _mcp.running()
    if state:
        server = ui.style(f"running  pid {state['pid']}, up {_mcp.uptime(state)}", ui.C.GREEN)
        where = state["url"]
        served = "mock  [MOCK MODE banner active]" if state.get("mock") else "live"
    else:
        server = ui.style("not running", ui.C.GREY)
        where = ui.style("(start one with /mcp start, or let your client spawn stdio)", ui.C.GREY)
        # Not running: report what a client-spawned stdio server would do.
        served = "live" if not os.environ.get("GLEAN_MOCK") else "mock"

    rows = [
        ("mcp package", pkg),
        ("server script", _mcp.SERVER_SCRIPT.name),
        ("server", server),
        ("endpoint", where),
        ("would serve", served),
        ("tools", ", ".join(_mcp.tool_names())),
    ]
    if state:
        rows.append(("log", state.get("log", str(_mcp.LOG_PATH))))
    print(ui.rule("mcp"))
    print(ui.kv_table(rows))
    print(ui.rule())

    if version is None or not compatible:
        ui.print_err(f'Install the supported line:  pip install "{_mcp.REQUIRED_MCP}"')


def _mcp_config(s: Session, pos, flags) -> None:
    state = _mcp.running()
    use_url = bool(flags.get("url")) or (state is not None and not flags.get("stdio"))
    url = state["url"] if (use_url and state) else None
    if flags.get("url") and not state:
        ui.print_err("No server is running, so there's no URL to point at. "
                     "Start one with /mcp start, or omit --url for the stdio form.")
        return

    client = (pos[0] if pos else "").lower()
    if client and client not in _mcp.CLIENTS:
        ui.print_err(f"Unknown client '{client}'. "
                     f"Choose one of: {', '.join(_mcp.CLIENTS)}")
        return

    name = str(flags.get("name") or _mcp.DEFAULT_SERVER_NAME)

    print(ui.rule(f"mcp config{' · ' + client if client else ''}"))
    if client:
        ui.print_info(f"Add to {_mcp.CLIENTS[client]}")
    print(_render_json(_mcp.client_config(url, name=name)))
    print(ui.rule())
    if url:
        ui.print_info("URL form — points at the server /mcp start is running. "
                      "It stops working when that server stops.")
    else:
        ui.print_info("Command form — the client spawns its own stdio server. "
                      "This is the durable setup.")
    if name == _mcp.DEFAULT_SERVER_NAME:
        ui.print_info(f"Pasting replaces any existing \"{name}\" entry — including "
                      "Glean's own hosted MCP server, if you have it registered under "
                      "that name. Use --name glean-cli to keep both.")


def _mcp_start(s: Session, flags) -> None:
    try:
        port = _num_flag(flags, "port", default=_mcp.DEFAULT_PORT, minimum=1)
    except (TypeError, ValueError):
        ui.print_err("--port must be an integer.")
        return
    transport = str(flags.get("transport") or _mcp.DEFAULT_TRANSPORT)
    host = str(flags.get("host") or _mcp.DEFAULT_HOST)
    mock = bool(flags.get("mock")) or s.config.effective_mode == "mock"

    try:
        state = _mcp.start(host=host, port=port, transport=transport, mock=mock)
    except RuntimeError as e:
        ui.print_err(str(e))
        return

    ui.print_ok(f"started  {state['url']}  (pid {state['pid']})")
    if state.get("mock"):
        ui.print_info("Serving the built-in corpus — every tool response carries "
                      "a [MOCK MODE] banner.")
    ui.print_info("Add it to a client as a URL server: /mcp config --url")
    ui.print_info(f"Logs: {state.get('log')}")


def _mcp_stop(s: Session) -> None:
    state = _mcp.stop()
    if not state:
        ui.print_info("No server was running.")
        return
    ui.print_ok(f"stopped pid {state['pid']}  ({state['url']})")


@register("mcp")
def cmd_mcp(s: Session, pos, flags):
    sub = (pos[0] if pos else "status").lower()
    rest = pos[1:]
    if sub == "status":
        _mcp_status(s)
    elif sub == "config":
        _mcp_config(s, rest, flags)
    elif sub == "start":
        _mcp_start(s, flags)
    elif sub == "stop":
        _mcp_stop(s)
    else:
        ui.print_err("Usage: /mcp <status|config|start|stop>")


@register("mode")
def cmd_mode(s: Session, pos, flags):
    if not pos or pos[0] not in MODES:
        ui.print_err(f"Usage: /mode <{'|'.join(MODES)}>")
        return
    s.config.mode = pos[0]
    s.config.save()
    s.refresh_client()
    ui.print_ok(f"Mode set to {pos[0]}. Effective: {s.config.effective_mode}.")
    if s.config.effective_mode == "local":
        docs = _personal_doc_count()
        if docs:
            ui.print_info(f"/search and /chat now answer from {docs} locally indexed "
                          f"document(s). Most other commands need /mode live.")
        else:
            ui.print_info("The personal index is empty — add a folder with "
                          "/personal index <folder>.")


@register("doctor")
def cmd_doctor(s: Session, pos, flags):
    """Run a health check across config, DNS, TCP and a tiny auth probe."""
    def line(label: str, status: str, detail: str = "", colour: str = ui.C.GREEN):
        tag = ui.style(status.ljust(6), colour, ui.C.BOLD)
        print(f"  {tag}  {ui.style(label, ui.C.WHITE, ui.C.BOLD)}  {ui.style(detail, ui.C.GREY)}")

    print(ui.rule("doctor"))

    # 1. config presence
    cfg = s.config
    if cfg.instance:
        line("instance", "OK", cfg.instance)
    else:
        line("instance", "WARN", "not set, will use mock mode", ui.C.YELLOW)

    if cfg.api_token:
        if is_secure_ref(cfg.api_token):
            env_var = SECURE_REFS[cfg.api_token]
            if resolve_secure(cfg.api_token):
                line("token", "OK", f"{cfg.api_token} (${env_var} set)")
            else:
                line("token", "FAIL", f"{cfg.api_token} but ${env_var} is not set", ui.C.RED)
        else:
            line("token", "OK", "***" + str(cfg.api_token)[-4:])
    else:
        line("token", "WARN", "not set, will use mock mode", ui.C.YELLOW)

    base = cfg.effective_base_url
    if not base:
        line("base url", "FAIL", "no base url; run /login", ui.C.RED)
        print(ui.rule())
        return
    line("base url", "OK", base)

    # 2. URL sanity check
    parsed = urllib.parse.urlparse(base)
    host = parsed.hostname or ""
    port = parsed.port or (443 if parsed.scheme == "https" else 80)
    if not host or "://" in host or " " in host:
        line("url shape", "FAIL", f"malformed host: '{host}'", ui.C.RED)
        print(ui.rule())
        return
    if "https" in host.lower():
        line("url shape", "FAIL", "host contains 'https'. base_url is "
                                    "likely double-prefixed. Run /logout "
                                    "then /login again.", ui.C.RED)
        print(ui.rule())
        return
    line("url shape", "OK", f"host={host} port={port}")

    # 3. DNS
    t0 = time.time()
    try:
        addrs = socket.getaddrinfo(host, port, type=socket.SOCK_STREAM)
        ip = addrs[0][4][0]
        line("dns", "OK", f"{host} -> {ip}  ({int((time.time()-t0)*1000)}ms)")
    except socket.gaierror as e:
        line("dns", "FAIL", f"{host} did not resolve ({e})", ui.C.RED)
        ui.print_info("Check you are on the right network and that the "
                      "hostname pattern matches your Glean tenant.")
        print(ui.rule())
        return

    # 4. TCP
    t0 = time.time()
    try:
        with socket.create_connection((host, port), timeout=5):
            line("tcp", "OK", f"connected in {int((time.time()-t0)*1000)}ms")
    except OSError as e:
        line("tcp", "FAIL", f"cannot connect to {host}:{port} ({e})", ui.C.RED)
        print(ui.rule())
        return

    # 5. Lightweight auth probe: tiny search
    if cfg.effective_mode != "live":
        line("auth probe", "SKIP", f"mode is {cfg.effective_mode}", ui.C.YELLOW)
        print(ui.rule())
        return
    probe_body = json.dumps({"query": "doctor", "pageSize": 1}).encode("utf-8")
    req = urllib.request.Request(
        f"{base}/search", data=probe_body, method="POST",
        headers={"Content-Type": "application/json",
                 "Authorization": f"Bearer {cfg.api_token}",
                 "User-Agent": f"glean-code/{__version__} (doctor)"},
    )
    t0 = time.time()
    try:
        with urllib.request.urlopen(req, timeout=10) as resp:
            ms = int((time.time() - t0) * 1000)
            line("auth probe", "OK", f"POST /search {resp.status} in {ms}ms")
    except urllib.error.HTTPError as e:
        detail = f"HTTP {e.code}"
        colour = ui.C.RED
        if e.code in (401, 403):
            detail += " (token rejected or missing scope)"
        elif e.code == 404:
            detail += " (endpoint not found, tenant path may differ)"
        line("auth probe", "FAIL", detail, colour)
    except urllib.error.URLError as e:
        line("auth probe", "FAIL", f"{e.reason}", ui.C.RED)
    except Exception as e:
        line("auth probe", "FAIL", str(e), ui.C.RED)

    print(ui.rule())


def _readline_clear_history() -> None:
    try:
        import readline
        readline.clear_history()
    except Exception:
        pass


@register("history")
def cmd_history(s: Session, pos, flags):
    limit = _num_flag(flags, "limit", default=20, minimum=1)
    items = s.command_history[-limit:]
    if flags.get("clear"):
        s.command_history.clear()
        if s.history_file is not None:
            try:
                s.history_file.unlink()
            except FileNotFoundError:
                pass
            except OSError as e:
                ui.print_err(f"Could not remove {s.history_file}: {e}")
                return
        _readline_clear_history()
        ui.print_ok("History cleared.")
        return
    if not items:
        print(ui.style("(no history yet)", ui.C.GREY))
        return
    for i, line in enumerate(items, 1):
        print(f"  {ui.style(str(i).rjust(3), ui.C.GREY)}  {line}")


# -------------------- chat & search --------------------

@register("chat")
def cmd_chat(s: Session, pos, flags):
    if not pos:
        ui.print_err("Usage: /chat <message>  (use quotes for spaces)")
        return
    message = " ".join(pos)
    chat_id = flags.get("chat-id") or flags.get("chat_id")
    if flags.get("new"):
        chat_id = None
        s.current_chat_id = None
    elif not chat_id:
        chat_id = s.current_chat_id
    agent = flags.get("agent")

    if flags.get("stream"):
        _chat_streamed(s, message, chat_id, agent)
        return
    try:
        resp = s.client.chat(message, chat_id=chat_id, agent=agent)
    except GleanError as e:
        ui.print_err(str(e))
        return
    if resp.get("chatId"):
        s.current_chat_id = resp["chatId"]
    print(ui.box("Glean Assistant", _render_chat_response(resp)))


def _print_stream(events, title: str, colour: str) -> List[Dict[str, Any]]:
    """Print each event's text the moment it arrives; return the events.

    A box needs its full contents before it can draw its right edge, so a
    stream gets a rule above and below instead.
    """
    seen: List[Dict[str, Any]] = []
    print(ui.rule(title))
    wrote = False
    try:
        for event in events:
            seen.append(event)
            piece = stream_text(event)
            if piece:
                sys.stdout.write(ui.style(piece, colour) if colour else piece)
                sys.stdout.flush()
                wrote = True
    finally:
        if wrote:
            print()
    if not wrote:
        print(ui.style("(no content)", ui.C.GREY))
    return seen


def _chat_streamed(s: Session, message: str, chat_id: Optional[str],
                   agent: Optional[str]) -> None:
    try:
        events = _print_stream(s.client.chat_stream(message, chat_id=chat_id, agent=agent),
                               "Glean Assistant", "")
    except GleanError as e:
        print()
        ui.print_err(str(e))
        return
    for event in events:
        if event.get("chatId"):
            s.current_chat_id = event["chatId"]
    cites, seen = [], set()
    for event in events:
        for c in stream_citations(event):
            d = c.get("sourceDocument", {})
            key = d.get("url") or d.get("title")
            if key and key not in seen:
                seen.add(key)
                cites.append(f"{d.get('title', '(untitled)')}  "
                             f"{ui.style(d.get('url', ''), ui.C.GREY, ui.C.UNDER)}")
    if cites:
        print("\n" + ui.style("Citations", ui.C.CYAN, ui.C.BOLD))
        print(ui.bullet_list(cites))
    print(ui.rule())


@register("search")
def cmd_search(s: Session, pos, flags):
    if not pos:
        ui.print_err("Usage: /search <query>")
        return
    query = " ".join(pos)
    page_size = _num_flag(flags, "page-size", "page_size", default=s.config.default_page_size, minimum=1)
    datasource = flags.get("datasource")
    cursor = flags.get("cursor")
    if cursor is True:
        raise FlagError("--cursor needs a value (the cursor a previous search returned).")
    _search_page(s, query, page_size, datasource, cursor, start=1)


def _search_page(s: Session, query: str, page_size: int, datasource: Optional[str],
                 cursor: Optional[str], start: int) -> None:
    """Fetch and render one page, remembering where the next one starts."""
    try:
        resp = s.client.search(query, page_size=page_size, datasource=datasource,
                               cursor=cursor)
    except GleanError as e:
        ui.print_err(str(e))
        return
    results = resp.get("results") or []
    next_cursor = resp.get("cursor") if resp.get("hasMoreResults") else None
    s.last_search = {"query": query, "page_size": page_size, "datasource": datasource,
                     "cursor": next_cursor, "next_start": start + len(results)}
    print(ui.rule(f"search: {query}"))
    print(_render_search(resp, start=start))
    if next_cursor:
        print("\n  " + ui.style("More results: /more", ui.C.TEAL))
    print(ui.rule())


@register("more")
def cmd_more(s: Session, pos, flags):
    """Next page of the last /search."""
    last = s.last_search
    if not last:
        ui.print_err("Nothing to continue. Run /search <query> first.")
        return
    if not last.get("cursor"):
        ui.print_info(f"No more results for \"{last['query']}\".")
        return
    _search_page(s, last["query"], last["page_size"], last["datasource"],
                 last["cursor"], start=last["next_start"])


# -------------------- saved chats --------------------

def _chat_when(ts: Any) -> str:
    try:
        return time.strftime("%Y-%m-%d %H:%M", time.localtime(int(ts)))
    except (TypeError, ValueError, OverflowError, OSError):
        return ""


@register("chats")
def cmd_chats(s: Session, pos, flags):
    """List saved chats, show one, or resume one as the current conversation."""
    action = pos[0] if pos else "list"
    if action == "list":
        try:
            resp = s.client.list_chats()
        except GleanError as e:
            ui.print_err(str(e))
            return
        chats = [r.get("chat") or {} for r in resp.get("chatResults") or []]
        limit = _num_flag(flags, "limit", default=20, minimum=1)
        if not chats:
            print(ui.style("(no saved chats)", ui.C.GREY))
            return
        rows = []
        for c in chats[:limit]:
            marker = ui.style(" ◉", ui.C.PURPLE) if c.get("id") == s.current_chat_id else ""
            label = (c.get("name") or "(untitled)") + marker
            when = _chat_when(c.get("updateTime") or c.get("createTime"))
            rows.append((c.get("id", "?"), f"{label}  {ui.style(when, ui.C.GREY)}"))
        print(ui.rule("chats"))
        print(ui.kv_table(rows, colour=ui.C.BLUE))
        print("\n  " + ui.style("Resume one: /chats resume <id>", ui.C.TEAL))
        print(ui.rule())
        return

    if action in ("show", "resume"):
        chat_id = pos[1] if len(pos) > 1 else None
        if not chat_id and action == "resume":
            # No id: pick up the most recently updated chat.
            try:
                recent = s.client.list_chats().get("chatResults") or []
            except GleanError as e:
                ui.print_err(str(e))
                return
            chat_id = ((recent[0] if recent else {}).get("chat") or {}).get("id")
            if not chat_id:
                ui.print_err("No saved chats to resume.")
                return
        if not chat_id:
            ui.print_err(f"Usage: /chats {action} <chat-id>")
            return
        try:
            resp = s.client.get_chat(chat_id)
        except GleanError as e:
            ui.print_err(str(e))
            return
        chat = (resp.get("chatResult") or {}).get("chat") or {}
        messages = chat.get("messages") or []
        last = _num_flag(flags, "last", default=6, minimum=1)
        print(ui.rule(f"chat: {chat.get('name') or chat_id}"))
        if not messages:
            print(ui.style("  (no messages)", ui.C.GREY))
        for m in messages[-last:]:
            who = "You" if m.get("author") == "USER" else "Glean"
            colour = ui.C.CYAN if who == "You" else ui.C.BLUE
            text = "".join(f.get("text", "") for f in m.get("fragments") or [])
            if text.strip():
                print(ui.style(f"  {who}", colour, ui.C.BOLD))
                print("  " + text.strip().replace("\n", "\n  "))
                print()
        if len(messages) > last:
            print(ui.style(f"  ({len(messages) - last} earlier message(s) not shown; "
                           f"--last <n> shows more)", ui.C.GREY))
        if action == "resume":
            s.current_chat_id = chat.get("id") or chat_id
            ui.print_ok("Resumed. Your next message continues this chat; /chat --new starts fresh.")
        print(ui.rule())
        return

    ui.print_err("Usage: /chats [list | show <id> | resume [<id>]]")


# -------------------- profiles --------------------

def _profile_summary(prof: Dict[str, Any]) -> str:
    host = normalize_instance_host(prof.get("instance")) or "(no instance)"
    token = prof.get("api_token")
    auth = ("token " + mask_token(token)) if token else "no token"
    mode = prof.get("mode") or "auto"
    return f"{host}  ·  {auth}  ·  mode {mode}"


@register("profile")
def cmd_profile(s: Session, pos, flags):
    """Save, switch between, and delete named tenant connections."""
    cfg = s.config
    action = pos[0] if pos else "list"
    name = pos[1] if len(pos) > 1 else None

    if action == "list":
        if not cfg.profiles:
            print(ui.style("(no profiles — /profile save <name> stores the current "
                           "connection)", ui.C.GREY))
            return
        rows = []
        for pname in sorted(cfg.profiles):
            label = pname + (ui.style("  ● active", ui.C.GREEN) if pname == cfg.profile else "")
            rows.append((label, _profile_summary(cfg.profiles[pname])))
        print(ui.rule("profiles"))
        print(ui.kv_table(rows, colour=ui.C.BLUE))
        print(ui.rule())
        return

    if action not in ("save", "use", "delete"):
        ui.print_err("Usage: /profile [list | save <name> | use <name> | delete <name>]")
        return
    if not name:
        ui.print_err(f"Usage: /profile {action} <name>")
        return
    if not cfg.valid_profile_name(name):
        ui.print_err("Profile names are 1-40 letters, digits, '.', '_' or '-', "
                     "starting with a letter or digit.")
        return

    if action == "save":
        replaced = name in cfg.profiles
        cfg.save_profile(name)
        cfg.save()
        ui.print_ok(f"{'Updated' if replaced else 'Saved'} profile '{name}' "
                    f"({_profile_summary(cfg.profiles[name])}).")
        return

    if name not in cfg.profiles:
        known = ", ".join(sorted(cfg.profiles)) or "none saved yet"
        ui.print_err(f"No profile named '{name}' ({known}).")
        return

    if action == "use":
        cfg.use_profile(name)
        cfg.save()
        s.refresh_client()
        # A chat id belongs to one tenant; carrying it across would send it to another.
        s.current_chat_id = None
        s.last_search = None
        ui.print_ok(f"Switched to '{name}' — {_profile_summary(cfg.profiles[name])}. "
                    f"Mode is now {cfg.effective_mode}.")
        return

    cfg.delete_profile(name)
    cfg.save()
    ui.print_ok(f"Deleted profile '{name}'. The active connection is unchanged.")


# -------------------- mock data generation --------------------

@register("generate-mock-data")
def cmd_generate_mock_data(s: Session, pos, flags):
    """Write a fictional corpus for one or more source types, for mock mode."""
    raw_type = flags.get("type") or (pos[0] if pos else None)
    if not raw_type or raw_type is True:
        ui.print_err("Usage: /generate-mock-data --type <source>[,<source>...] "
                     f"[--count <n>] [--company <name>] [--out <file>] [--seed <n>] [--use]\n"
                     f"  sources: {', '.join(_mockgen.SOURCE_TYPES)}, all")
        return
    try:
        types = _mockgen.parse_types(str(raw_type))
    except ValueError as e:
        ui.print_err(str(e))
        return
    count = _num_flag(flags, "count", default=_mockgen.DEFAULT_COUNT, minimum=1)
    if count > _mockgen.MAX_COUNT:
        raise FlagError(f"--count is capped at {_mockgen.MAX_COUNT} documents per source.")
    seed = _num_flag(flags, "seed", default=None)
    company = flags.get("company")
    if company is True:
        raise FlagError("--company needs a value.")
    out = flags.get("out")
    if out is True:
        raise FlagError("--out needs a file path.")
    path = Path(out).expanduser() if out else _mockgen.default_path(types)

    corpus = _mockgen.generate(types, count=count, company=company or None, seed=seed)
    try:
        _mockgen.write(corpus, path)
    except OSError as e:
        ui.print_err(f"Could not write {path}: {e}")
        return
    # mock_corpus caches by path, and regenerating rewrites the same path, so
    # drop the cache or mock mode would keep serving the previous file.
    _mockgen.mock_corpus_reset()
    n_docs = len(corpus["documents"])
    ui.print_ok(f"Wrote {n_docs} {', '.join(types)} document(s) to {path}")
    if flags.get("use"):
        s.config.mock_corpus_path = str(path)
        s.config.save()
        s.refresh_client()
        ui.print_ok("Mock mode now serves this corpus (mock_corpus_path updated).")
    else:
        print("  " + ui.style(f"Use it: /config set mock_corpus_path {path}", ui.C.TEAL))


@register("graph")
def cmd_graph(s: Session, pos, flags):
    """Knowledge graph over a query's result set: documents, authors, sources."""
    if not pos:
        ui.print_err('Usage: /graph <query> [--html out.html]')
        return
    query = " ".join(pos)
    page_size = _num_flag(flags, "page-size", "page_size", default=25, minimum=1)
    datasource = flags.get("datasource")
    min_shared = _num_flag(flags, "min-shared", "min_shared",
                           default=_graph.DEFAULT_MIN_SHARED, minimum=1)
    with_terms = not (flags.get("no-terms") or flags.get("no_terms"))

    try:
        resp = s.client.search(query, page_size=page_size, datasource=datasource)
    except GleanError as e:
        ui.print_err(str(e))
        return

    results = resp.get("results", [])
    # The banner belongs to the response, exactly as in /search: a graph drawn
    # from the personal index must not read as one drawn from Glean.
    if resp.get("localIndex"):
        print(ui.style(_personal.LOCAL_BANNER, ui.C.YELLOW))
        print()
    if not results:
        ui.print_info("No results for that query, so there is nothing to graph.")
        return

    mode = s.config.effective_mode
    source = {"mock": "mock corpus", "local": "personal index"}.get(
        mode, s.config.instance or "live")
    built = _graph.build(results, query=query, source_label=source,
                         min_shared=min_shared, with_terms=with_terms)
    summary = _graph.summarize(built)

    print(ui.rule(f"graph: {query}"))
    print(ui.style(f"  {source}", ui.C.GREY))
    print()
    print(_graph.render_terminal(built, summary, ui.term_width()))
    print(ui.rule())

    if mode == "local":
        ui.print_info("Local files carry no author, so this graph has no people in it.")

    out = flags.get("html")
    if out:
        if out is True:
            ui.print_err("--html needs a path: /graph <query> --html graph.html")
            return
        try:
            written = _graph.write_html(Path(str(out)), built)
        except OSError as e:
            ui.print_err(f"Could not write {out}: {e}")
            return
        ui.print_ok(f"Wrote {written}  ({summary['nodes']} nodes, {summary['edges']} edges)")
    else:
        ui.print_info("Add --html graph.html for the interactive view.")


@register("datasources.list")
def cmd_datasources_list(s: Session, pos, flags):
    sample = _num_flag(flags, "sample", default=100, minimum=1)
    with_counts = bool(flags.get("with-counts") or flags.get("with_counts"))
    with_status = bool(flags.get("with-status") or flags.get("with_status"))
    try:
        resp = s.client.list_datasources(sample_size=sample)
    except GleanError as e:
        ui.print_err(str(e))
        return
    sources = resp.get("datasources", [])
    if not sources:
        print(ui.style("(no datasources visible to this token)", ui.C.GREY))
        return

    print(ui.rule("datasources"))
    if with_status:
        if not _require_indexing_token(s):
            return
        for d in sources:
            name = d["name"]
            count = d.get("count", 0)
            print(ui.style(f"  {name}", ui.C.CYAN, ui.C.BOLD) +
                  ui.style(f"  ({count} docs visible)", ui.C.GREY))
            try:
                st = s.client.datasource_status(name)
                _print_datasource_status(st, indent="    ")
            except GleanError as e:
                print(ui.style(f"    status unavailable: {e}", ui.C.GREY))
            print()
    elif with_counts:
        rows = [(d["name"], str(d.get("count", 0))) for d in sources]
        print(ui.kv_table(rows))
    else:
        print(ui.bullet_list([d["name"] for d in sources]))
    print(ui.rule())


def _print_datasource_status(st: dict, indent: str = "  ") -> None:
    visibility = st.get("datasourceVisibility", "")
    if visibility:
        colour = ui.C.GREEN if visibility == "ENABLED_FOR_ALL" else ui.C.YELLOW
        print(f"{indent}{ui.style('visibility', ui.C.CYAN)}  {ui.style(visibility, colour)}")

    docs = st.get("documents") or {}
    counts = docs.get("counts") or {}

    def _sum_counts(entries) -> int:
        return sum(e.get("count", 0) for e in (entries or []))

    uploaded = _sum_counts(counts.get("uploaded"))
    indexed  = _sum_counts(counts.get("indexed"))
    if uploaded or indexed:
        print(f"{indent}{ui.style('uploaded', ui.C.CYAN)}  {uploaded:,}")
        print(f"{indent}{ui.style('indexed ', ui.C.CYAN)}  {indexed:,}")
        if uploaded:
            pct = indexed / uploaded * 100
            bar_colour = ui.C.GREEN if pct >= 95 else ui.C.YELLOW if pct >= 80 else ui.C.RED
            print(f"{indent}{ui.style('coverage', ui.C.CYAN)}  {ui.style(f'{pct:.1f}%', bar_colour)}")

    history = docs.get("processing_history") or []
    if history:
        last = history[-1]
        event = last.get("eventType") or last.get("status") or ""
        ts    = last.get("timestamp") or last.get("time") or ""
        if event or ts:
            print(f"{indent}{ui.style('last event', ui.C.CYAN)}  {event}  {ui.style(str(ts), ui.C.GREY)}")


@register("datasources.status")
def cmd_datasources_status(s: Session, pos, flags):
    if not pos:
        ui.print_err("Usage: /datasources.status <datasource>")
        return
    if not _require_indexing_token(s):
        return
    datasource = pos[0]
    try:
        st = s.client.datasource_status(datasource)
    except GleanError as e:
        ui.print_err(str(e))
        return

    print(ui.rule(f"datasource: {datasource}"))
    _print_datasource_status(st, indent="  ")

    # Full processing history
    docs = st.get("documents") or {}
    history = docs.get("processing_history") or []
    if len(history) > 1:
        print()
        print(f"  {ui.style('Processing history', ui.C.CYAN, ui.C.BOLD)}")
        for ev in history[-5:]:
            event = ev.get("eventType") or ev.get("status") or "?"
            ts    = ev.get("timestamp") or ev.get("time") or ""
            print(f"    {ui.style(str(ts), ui.C.GREY)}  {event}")

    # Identity counts
    identity = st.get("identity") or {}
    for kind in ("users", "groups", "memberships"):
        section = identity.get(kind) or {}
        if section:
            print(f"  {ui.style(kind, ui.C.CYAN)}  {section}")

    print(ui.rule())


@register("indexing.rotate-token")
def cmd_indexing_rotate_token(s: Session, pos, flags):
    if not _require_indexing_token(s):
        return
    try:
        resp = s.client.rotate_indexing_token()
    except GleanError as e:
        ui.print_err(str(e))
        return
    new_secret = resp.get("rawSecret", "")
    created_at = resp.get("createdAt", "")
    rotation_period = resp.get("rotationPeriodMinutes", "")
    ui.print_ok("Indexing token rotated.")
    print(ui.kv_table([
        ("new secret",       new_secret),
        ("created_at",       str(created_at)),
        ("rotation_period",  f"{rotation_period} min" if rotation_period else ""),
    ]))
    ui.print_info("Update your stored token with: /config set indexing_token <new_secret>")


# -------------------- shared indexing helpers --------------------

def _require_indexing_token(s: "Session") -> bool:
    # Mode first. In local mode no token would help — the Indexing API pushes
    # content into a Glean tenant, which a folder of files has no equivalent of
    # — so "set a token" is actively misleading advice. This guard runs ahead of
    # the client for every indexing command, so without the check here the
    # client's own local-mode message would never be reached.
    if s.config.effective_mode == "local":
        ui.print_err(
            "The Indexing API pushes content into a Glean tenant, which local "
            "mode has no equivalent of. Use /personal index <folder> to add "
            "content to the local index, or /mode live to reach your tenant."
        )
        return False
    if not s.config.indexing_token:
        ui.print_err(
            "No indexing token configured. Set one with: "
            "/config set indexing_token <token-or-secure-ref>"
        )
        return False
    return True


def _load_json_file(path: str) -> Optional[Any]:
    """Load and parse a JSON file. Prints an error and returns None on failure."""
    try:
        with open(path, "r", encoding="utf-8") as fh:
            return json.load(fh)
    except OSError as e:
        ui.print_err(f"Could not read {path}: {e}")
    except ValueError as e:
        ui.print_err(f"Invalid JSON in {path}: {e}")
    return None


def _print_kv_response(resp: Dict[str, Any], title: str = "") -> None:
    if title:
        print(ui.rule(title))
    rows = []
    for k, v in resp.items():
        if isinstance(v, (dict, list)):
            rows.append((k, json.dumps(v, indent=2)))
        else:
            rows.append((k, str(v)))
    print(ui.kv_table(rows))
    print(ui.rule())


# -------------------- Tier 1: read-only inspection --------------------

@register("datasources.config")
def cmd_datasources_config(s: Session, pos, flags):
    if not pos:
        ui.print_err("Usage: /datasources.config <datasource>")
        return
    if not _require_indexing_token(s):
        return
    try:
        resp = s.client.get_datasource_config(pos[0])
    except GleanError as e:
        ui.print_err(str(e))
        return
    _print_kv_response(resp, f"datasource config: {pos[0]}")


@register("documents.status")
def cmd_documents_status(s: Session, pos, flags):
    ds = flags.get("datasource") or flags.get("ds")
    obj = flags.get("object-type") or flags.get("object_type")
    doc = flags.get("id") or (pos[0] if pos else None)
    if not (ds and obj and doc):
        ui.print_err("Usage: /documents.status --datasource <ds> --object-type <type> --id <doc-id>")
        return
    if not _require_indexing_token(s):
        return
    try:
        resp = s.client.get_document_status(ds, obj, doc)
    except GleanError as e:
        ui.print_err(str(e))
        return
    _print_kv_response(resp, "document status")


@register("documents.count")
def cmd_documents_count(s: Session, pos, flags):
    ds = flags.get("datasource") or (pos[0] if pos else None)
    if not ds:
        ui.print_err("Usage: /documents.count --datasource <ds>")
        return
    if not _require_indexing_token(s):
        return
    try:
        resp = s.client.get_document_count(ds)
    except GleanError as e:
        ui.print_err(str(e))
        return
    n = resp.get("documentCount")
    print(ui.kv_table([("datasource", ds), ("documents", f"{n:,}" if isinstance(n, int) else str(n))]))


@register("users.count")
def cmd_users_count(s: Session, pos, flags):
    ds = flags.get("datasource") or (pos[0] if pos else None)
    if not ds:
        ui.print_err("Usage: /users.count --datasource <ds>")
        return
    if not _require_indexing_token(s):
        return
    try:
        resp = s.client.get_user_count(ds)
    except GleanError as e:
        ui.print_err(str(e))
        return
    n = resp.get("userCount")
    print(ui.kv_table([("datasource", ds), ("users", f"{n:,}" if isinstance(n, int) else str(n))]))


@register("documents.access")
def cmd_documents_access(s: Session, pos, flags):
    ds   = flags.get("datasource")
    obj  = flags.get("object-type") or flags.get("object_type")
    doc  = flags.get("id") or (pos[0] if pos else None)
    user = flags.get("user") or flags.get("email")
    if not (ds and obj and doc and user):
        ui.print_err("Usage: /documents.access --datasource <ds> --object-type <type> --id <doc> --user <email>")
        return
    if not _require_indexing_token(s):
        return
    try:
        resp = s.client.check_document_access(ds, obj, doc, user)
    except GleanError as e:
        ui.print_err(str(e))
        return
    has = resp.get("hasAccess")
    label = ui.style("YES", ui.C.GREEN) if has else ui.style("NO", ui.C.RED)
    print(ui.kv_table([
        ("user",  user),
        ("doc",   f"{ds}/{obj}/{doc}"),
        ("access", label),
    ]))


@register("debug.document")
def cmd_debug_document(s: Session, pos, flags):
    if len(pos) < 2:
        ui.print_err("Usage: /debug.document <datasource> <doc-id> [--object-type <type>]")
        return
    ds, doc = pos[0], pos[1]
    obj = flags.get("object-type") or flags.get("object_type") or "Article"
    if not _require_indexing_token(s):
        return
    try:
        resp = s.client.debug_document(ds, obj, doc)
    except GleanError as e:
        ui.print_err(str(e))
        return
    _print_kv_response(resp, f"debug: {ds}/{obj}/{doc}")


@register("debug.documents")
def cmd_debug_documents(s: Session, pos, flags):
    if not pos:
        ui.print_err("Usage: /debug.documents <datasource> --from-file <items.json>")
        return
    ds = pos[0]
    src = flags.get("from-file") or flags.get("from_file")
    if not src:
        ui.print_err("--from-file required (a JSON array of {objectType, docId} entries)")
        return
    items = _load_json_file(src)
    if items is None:
        return
    if not isinstance(items, list):
        ui.print_err("--from-file must contain a JSON array")
        return
    if not _require_indexing_token(s):
        return
    try:
        resp = s.client.debug_documents(ds, items)
    except GleanError as e:
        ui.print_err(str(e))
        return
    _print_kv_response(resp, f"debug documents: {ds}")


@register("debug.user")
def cmd_debug_user(s: Session, pos, flags):
    if len(pos) < 2:
        ui.print_err("Usage: /debug.user <datasource> <email>")
        return
    ds, email = pos[0], pos[1]
    if not _require_indexing_token(s):
        return
    try:
        resp = s.client.debug_user(ds, email)
    except GleanError as e:
        ui.print_err(str(e))
        return
    _print_kv_response(resp, f"debug user: {ds}/{email}")


# -------------------- Tier 3: single-record CRUD --------------------

def _read_body_from_flag(flags, default_key: str = "from-file") -> Optional[Any]:
    src = flags.get(default_key) or flags.get(default_key.replace("-", "_"))
    if not src:
        ui.print_err(f"--{default_key} <path> is required")
        return None
    return _load_json_file(src)


def _opt_version(flags) -> Optional[int]:
    v = flags.get("version")
    if v in (None, True):
        return None
    try:
        return int(v)
    except (TypeError, ValueError):
        ui.print_err("--version must be an integer")
        return None


def _split_csv(value) -> Optional[List[str]]:
    if not value or value is True:
        return None
    return [s.strip() for s in str(value).split(",") if s.strip()]


def _opt_int(value) -> Optional[int]:
    if value in (None, True):
        return None
    try:
        return int(value)
    except (TypeError, ValueError):
        return None


def _resolve_permissions(flags) -> Optional[Dict[str, Any]]:
    """Build a DocumentPermissionsDefinition from --public or --acl-from-file.

    Required when using --path. Returns None and prints an error if not specified
    or if both are given.
    """
    public = bool(flags.get("public"))
    acl_path = flags.get("acl-from-file") or flags.get("acl_from_file")
    if acl_path and public:
        ui.print_err("--public and --acl-from-file are mutually exclusive")
        return None
    if acl_path:
        acl = _load_json_file(acl_path)
        return acl  # _load_json_file already prints on failure
    if public:
        return _walk.public_permissions()
    ui.print_err("Provide either --public or --acl-from-file <perms.json>")
    return None


def _build_document_from_path(path_arg: str, flags) -> Optional[Dict[str, Any]]:
    """Read a single file at path_arg and return a DocumentDefinition body."""
    p = Path(path_arg).expanduser().resolve()
    if not p.exists():
        ui.print_err(f"path not found: {p}")
        return None
    if p.is_dir():
        ui.print_err("path is a directory; use /index.bulk-documents --path for folder uploads")
        return None
    ds = flags.get("datasource")
    obj = flags.get("object-type") or flags.get("object_type")
    if not (ds and obj):
        ui.print_err("--datasource and --object-type are required when using --path")
        return None
    perms = _resolve_permissions(flags)
    if perms is None:
        return None
    try:
        return _walk.file_to_document(
            abs_path=p, rel_path=Path(p.name),
            datasource=ds, object_type=obj,
            permissions=perms,
            view_url_prefix=flags.get("view-url-prefix") or flags.get("view_url_prefix") or "",
            id_prefix=flags.get("id-prefix") or flags.get("id_prefix") or "",
        )
    except (ValueError, OSError) as e:
        ui.print_err(str(e))
        return None


def _build_bulk_documents_from_path(path_arg: str, flags) -> Optional[Dict[str, Any]]:
    """Walk a path (file or dir) and return a BulkIndexDocumentsRequest body."""
    root = Path(path_arg).expanduser().resolve()
    if not root.exists():
        ui.print_err(f"path not found: {root}")
        return None
    ds = flags.get("datasource")
    obj = flags.get("object-type") or flags.get("object_type")
    if not (ds and obj):
        ui.print_err("--datasource and --object-type are required when using --path")
        return None
    perms = _resolve_permissions(flags)
    if perms is None:
        return None

    walk_kwargs: Dict[str, Any] = {}
    inc = _split_csv(flags.get("include"))
    exc = _split_csv(flags.get("exclude"))
    mb  = _opt_int(flags.get("max-bytes") or flags.get("max_bytes"))
    if inc is not None: walk_kwargs["include"] = inc
    if exc is not None: walk_kwargs["exclude"] = exc
    if mb  is not None: walk_kwargs["max_bytes"] = mb

    try:
        matched, skipped = _walk.walk_files(root, **walk_kwargs)
    except FileNotFoundError as e:
        ui.print_err(str(e))
        return None
    if not matched:
        ui.print_err("no matching files under the given path")
        return None
    if len(matched) > 500:
        ui.print_info(
            f"Building bulk request with {len(matched)} documents — large payloads may exceed "
            "request limits. Consider chunking via your own --from-file body for now (auto-paging is v2)."
        )

    documents: List[Dict[str, Any]] = []
    build_errors = 0
    for rel, abs_path in matched:
        try:
            documents.append(_walk.file_to_document(
                abs_path=abs_path, rel_path=rel,
                datasource=ds, object_type=obj,
                permissions=perms,
                view_url_prefix=flags.get("view-url-prefix") or flags.get("view_url_prefix") or "",
                id_prefix=flags.get("id-prefix") or flags.get("id_prefix") or "",
            ))
        except (ValueError, OSError) as e:
            ui.print_info(f"skipped {rel}: {e}")
            build_errors += 1

    if not documents:
        ui.print_err("no documents could be built from the matched files")
        return None
    if skipped:
        ui.print_info(f"{len(skipped)} file(s) skipped by size filter")
    if build_errors:
        ui.print_info(f"{build_errors} file(s) skipped due to read/build errors")

    return {
        "uploadId":    flags.get("upload-id") or flags.get("upload_id") or f"upload_{int(time.time())}",
        "isFirstPage": True,
        "isLastPage":  True,
        "datasource":  ds,
        "documents":   documents,
    }


@register("index.document")
def cmd_index_document(s: Session, pos, flags):
    path_arg  = flags.get("path")
    body_path = flags.get("from-file") or flags.get("from_file")
    if path_arg and body_path:
        ui.print_err("--path and --from-file are mutually exclusive")
        return
    if path_arg:
        body = _build_document_from_path(path_arg, flags)
    elif body_path:
        body = _load_json_file(body_path)
    else:
        ui.print_err("Provide --path <file> or --from-file <doc.json>")
        return
    if body is None:
        return

    if flags.get("dry-run") or flags.get("dry_run"):
        print(json.dumps({"document": body}, indent=2))
        return
    if not _require_indexing_token(s):
        return
    try:
        resp = s.client.index_document(body, version=_opt_version(flags))
    except GleanError as e:
        ui.print_err(str(e))
        return
    ui.print_ok("indexdocument accepted.")
    _print_kv_response(resp)


@register("index.delete-document")
def cmd_index_delete_document(s: Session, pos, flags):
    ds  = flags.get("datasource")
    obj = flags.get("object-type") or flags.get("object_type")
    doc = flags.get("id")
    if not (ds and obj and doc):
        ui.print_err("Usage: /index.delete-document --datasource <ds> --object-type <type> --id <doc-id>")
        return
    if not _require_indexing_token(s):
        return
    try:
        resp = s.client.delete_document(ds, obj, doc, version=_opt_version(flags))
    except GleanError as e:
        ui.print_err(str(e))
        return
    ui.print_ok(f"delete accepted for {ds}/{obj}/{doc}")
    _print_kv_response(resp)


@register("index.permissions")
def cmd_index_permissions(s: Session, pos, flags):
    body = _read_body_from_flag(flags)
    if body is None:
        return
    if not _require_indexing_token(s):
        return
    try:
        resp = s.client.update_permissions(body)
    except GleanError as e:
        ui.print_err(str(e))
        return
    ui.print_ok("updatepermissions accepted.")
    _print_kv_response(resp)


@register("index.user")
def cmd_index_user(s: Session, pos, flags):
    ds = flags.get("datasource")
    if not ds:
        ui.print_err("--datasource is required")
        return
    user = _read_body_from_flag(flags)
    if user is None:
        return
    if not _require_indexing_token(s):
        return
    try:
        resp = s.client.index_user(ds, user, version=_opt_version(flags))
    except GleanError as e:
        ui.print_err(str(e))
        return
    ui.print_ok("indexuser accepted.")
    _print_kv_response(resp)


@register("index.delete-user")
def cmd_index_delete_user(s: Session, pos, flags):
    ds    = flags.get("datasource")
    email = flags.get("email")
    if not (ds and email):
        ui.print_err("Usage: /index.delete-user --datasource <ds> --email <email>")
        return
    if not _require_indexing_token(s):
        return
    try:
        resp = s.client.delete_user(ds, email, version=_opt_version(flags))
    except GleanError as e:
        ui.print_err(str(e))
        return
    ui.print_ok(f"delete user accepted for {ds}/{email}")
    _print_kv_response(resp)


@register("index.group")
def cmd_index_group(s: Session, pos, flags):
    ds = flags.get("datasource")
    if not ds:
        ui.print_err("--datasource is required")
        return
    group = _read_body_from_flag(flags)
    if group is None:
        return
    if not _require_indexing_token(s):
        return
    try:
        resp = s.client.index_group(ds, group, version=_opt_version(flags))
    except GleanError as e:
        ui.print_err(str(e))
        return
    ui.print_ok("indexgroup accepted.")
    _print_kv_response(resp)


@register("index.delete-group")
def cmd_index_delete_group(s: Session, pos, flags):
    ds   = flags.get("datasource")
    name = flags.get("name") or flags.get("group")
    if not (ds and name):
        ui.print_err("Usage: /index.delete-group --datasource <ds> --name <group-name>")
        return
    if not _require_indexing_token(s):
        return
    try:
        resp = s.client.delete_group(ds, name, version=_opt_version(flags))
    except GleanError as e:
        ui.print_err(str(e))
        return
    ui.print_ok(f"delete group accepted for {ds}/{name}")
    _print_kv_response(resp)


@register("index.membership")
def cmd_index_membership(s: Session, pos, flags):
    ds = flags.get("datasource")
    if not ds:
        ui.print_err("--datasource is required")
        return
    membership = _read_body_from_flag(flags)
    if membership is None:
        return
    if not _require_indexing_token(s):
        return
    try:
        resp = s.client.index_membership(ds, membership, version=_opt_version(flags))
    except GleanError as e:
        ui.print_err(str(e))
        return
    ui.print_ok("indexmembership accepted.")
    _print_kv_response(resp)


@register("index.delete-membership")
def cmd_index_delete_membership(s: Session, pos, flags):
    ds = flags.get("datasource")
    if not ds:
        ui.print_err("--datasource is required")
        return
    membership = _read_body_from_flag(flags)
    if membership is None:
        return
    if not _require_indexing_token(s):
        return
    try:
        resp = s.client.delete_membership(ds, membership, version=_opt_version(flags))
    except GleanError as e:
        ui.print_err(str(e))
        return
    ui.print_ok("deletemembership accepted.")
    _print_kv_response(resp)


# -------------------- Tier 5: bulk + process-all --------------------

def _bulk_handler(method_name: str, label: str):
    """Build a generic bulk-index handler that loads a JSON request body."""
    def handler(s: Session, pos, flags):
        body = _read_body_from_flag(flags)
        if body is None:
            return
        if not isinstance(body, dict):
            ui.print_err("--from-file must contain a JSON object (the full request body)")
            return
        if not _require_indexing_token(s):
            return
        try:
            resp = getattr(s.client, method_name)(body)
        except GleanError as e:
            ui.print_err(str(e))
            return
        ui.print_ok(f"{label} accepted.")
        _print_kv_response(resp)
    handler.__name__ = f"cmd_{method_name}"
    return handler


HANDLERS["index.documents"]            = _bulk_handler("index_documents",        "indexdocuments")
HANDLERS["index.bulk-users"]           = _bulk_handler("bulk_index_users",       "bulkindexusers")
HANDLERS["index.bulk-groups"]          = _bulk_handler("bulk_index_groups",      "bulkindexgroups")
HANDLERS["index.bulk-memberships"]     = _bulk_handler("bulk_index_memberships", "bulkindexmemberships")
HANDLERS["people.bulk-employees"]      = _bulk_handler("bulk_index_employees",   "bulkindexemployees")
HANDLERS["people.bulk-teams"]          = _bulk_handler("bulk_index_teams",       "bulkindexteams")
HANDLERS["shortcuts.bulk-index"]       = _bulk_handler("bulk_index_shortcuts",   "bulkindexshortcuts")
HANDLERS["shortcuts.upload"]           = _bulk_handler("upload_shortcuts",       "uploadshortcuts")


@register("index.bulk-documents")
def cmd_index_bulk_documents(s: Session, pos, flags):
    """Bulk-index documents from a JSON body OR by walking a local path."""
    path_arg  = flags.get("path")
    body_path = flags.get("from-file") or flags.get("from_file")
    if path_arg and body_path:
        ui.print_err("--path and --from-file are mutually exclusive")
        return

    if path_arg:
        body = _build_bulk_documents_from_path(path_arg, flags)
    elif body_path:
        body = _load_json_file(body_path)
        if body is not None and not isinstance(body, dict):
            ui.print_err("--from-file must contain a JSON object (the full request body)")
            return
    else:
        ui.print_err("Provide --path <file-or-dir> or --from-file <body.json>")
        return
    if body is None:
        return

    if flags.get("dry-run") or flags.get("dry_run"):
        print(json.dumps(body, indent=2))
        return
    if not _require_indexing_token(s):
        return
    try:
        resp = s.client.bulk_index_documents(body)
    except GleanError as e:
        ui.print_err(str(e))
        return
    ui.print_ok("bulkindexdocuments accepted.")
    _print_kv_response(resp)


@register("people.index-employee-list")
def cmd_index_employee_list(s: Session, pos, flags):
    body = _read_body_from_flag(flags)
    if body is None:
        return
    employees = body if isinstance(body, list) else body.get("employees") if isinstance(body, dict) else None
    if not isinstance(employees, list):
        ui.print_err("--from-file must contain a JSON array of employee objects, or {'employees': [...]}")
        return
    if not _require_indexing_token(s):
        return
    try:
        resp = s.client.index_employee_list(employees)
    except GleanError as e:
        ui.print_err(str(e))
        return
    ui.print_ok("indexemployeelist accepted.")
    _print_kv_response(resp)


@register("index.process-all-documents")
def cmd_process_all_documents(s: Session, pos, flags):
    ds = flags.get("datasource") or (pos[0] if pos else None)
    if not _require_indexing_token(s):
        return
    try:
        resp = s.client.process_all_documents(ds)
    except GleanError as e:
        ui.print_err(str(e))
        return
    ui.print_ok("processalldocuments started.")
    _print_kv_response(resp)


@register("index.process-all-memberships")
def cmd_process_all_memberships(s: Session, pos, flags):
    ds = flags.get("datasource") or (pos[0] if pos else None)
    if not _require_indexing_token(s):
        return
    try:
        resp = s.client.process_all_memberships(ds)
    except GleanError as e:
        ui.print_err(str(e))
        return
    ui.print_ok("processallmemberships started.")
    _print_kv_response(resp)


@register("people.process-all-employees-teams")
def cmd_process_all_employees_teams(s: Session, pos, flags):
    if not _require_indexing_token(s):
        return
    try:
        resp = s.client.process_all_employees_teams()
    except GleanError as e:
        ui.print_err(str(e))
        return
    ui.print_ok("processallemployeesandteams started.")
    _print_kv_response(resp)


# -------------------- custom metadata helpers --------------------

_METADATA_PROPERTY_TYPES = {"TEXT", "PICKLIST", "TEXTLIST", "MULTIPICKLIST"}


def _parse_inline_keys(spec: str) -> Optional[List[Dict[str, Any]]]:
    """Parse `name:TYPE[:skip],name2:TYPE` into a list of metadata-key dicts."""
    out: List[Dict[str, Any]] = []
    for raw in spec.split(","):
        item = raw.strip()
        if not item:
            continue
        parts = item.split(":")
        if len(parts) < 2 or len(parts) > 3:
            ui.print_err(f"--keys entry not understood: {item!r} (want name:TYPE[:skip])")
            return None
        name, prop_type = parts[0].strip(), parts[1].strip().upper()
        if prop_type not in _METADATA_PROPERTY_TYPES:
            ui.print_err(
                f"--keys: propertyType must be one of "
                f"{sorted(_METADATA_PROPERTY_TYPES)}, got {parts[1]!r}"
            )
            return None
        entry: Dict[str, Any] = {"name": name, "propertyType": prop_type}
        if len(parts) == 3 and parts[2].strip().lower() in ("skip", "true", "1"):
            entry["skipIndexing"] = True
        out.append(entry)
    return out


def _parse_inline_values(spec: str) -> Optional[List[Dict[str, Any]]]:
    """Parse `name=value,name2=value2` into a list of customMetadata entries (TEXT-style)."""
    out: List[Dict[str, Any]] = []
    for raw in spec.split(","):
        item = raw.strip()
        if not item:
            continue
        if "=" not in item:
            ui.print_err(f"--values entry not understood: {item!r} (want name=value)")
            return None
        name, value = item.split("=", 1)
        out.append({"name": name.strip(), "value": value.strip()})
    return out


@register("metadata.set-schema")
def cmd_metadata_set_schema(s: Session, pos, flags):
    group = flags.get("group")
    if not group:
        ui.print_err("Usage: /metadata.set-schema --group <name> "
                     "(--from-file <schema.json> | --keys name:TYPE[,name2:TYPE2])")
        return
    body_path = flags.get("from-file") or flags.get("from_file")
    keys_inline = flags.get("keys")
    if body_path and keys_inline:
        ui.print_err("--from-file and --keys are mutually exclusive")
        return
    if body_path:
        loaded = _load_json_file(body_path)
        if loaded is None:
            return
        if isinstance(loaded, dict) and "metadataKeys" in loaded:
            metadata_keys = loaded["metadataKeys"]
        elif isinstance(loaded, list):
            metadata_keys = loaded
        else:
            ui.print_err("schema file must be a list or {\"metadataKeys\": [...]} object")
            return
    elif isinstance(keys_inline, str):
        metadata_keys = _parse_inline_keys(keys_inline)
        if metadata_keys is None:
            return
    else:
        ui.print_err("Provide --from-file <schema.json> or --keys name:TYPE[,name2:TYPE2]")
        return

    if flags.get("dry-run") or flags.get("dry_run"):
        print(json.dumps({"group": group, "metadataKeys": metadata_keys}, indent=2))
        return
    if not _require_indexing_token(s):
        return
    try:
        resp = s.client.set_metadata_schema(group, metadata_keys)
    except GleanError as e:
        ui.print_err(str(e))
        return
    ui.print_ok(f"schema accepted for group {group}")
    _print_kv_response(resp)


@register("metadata.get-schema")
def cmd_metadata_get_schema(s: Session, pos, flags):
    group = flags.get("group") or (pos[0] if pos else None)
    if not group:
        ui.print_err("Usage: /metadata.get-schema --group <name>")
        return
    if not _require_indexing_token(s):
        return
    try:
        resp = s.client.get_metadata_schema(group)
    except GleanError as e:
        ui.print_err(str(e))
        return
    print(json.dumps(resp, indent=2, ensure_ascii=False))


@register("metadata.delete-schema")
def cmd_metadata_delete_schema(s: Session, pos, flags):
    group = flags.get("group") or (pos[0] if pos else None)
    if not group:
        ui.print_err("Usage: /metadata.delete-schema --group <name>")
        return
    if not _require_indexing_token(s):
        return
    try:
        resp = s.client.delete_metadata_schema(group)
    except GleanError as e:
        ui.print_err(str(e))
        return
    ui.print_ok(f"schema deleted for group {group}")
    _print_kv_response(resp)


@register("metadata.attach")
def cmd_metadata_attach(s: Session, pos, flags):
    doc_id = flags.get("doc-id") or flags.get("doc_id")
    group  = flags.get("group")
    if not (doc_id and group):
        ui.print_err("Usage: /metadata.attach --doc-id <id> --group <name> "
                     "(--from-file <pairs.json> | --values name=value[,name=value])")
        return
    body_path = flags.get("from-file") or flags.get("from_file")
    values_inline = flags.get("values")
    if body_path and values_inline:
        ui.print_err("--from-file and --values are mutually exclusive")
        return
    if body_path:
        loaded = _load_json_file(body_path)
        if loaded is None:
            return
        if isinstance(loaded, dict) and "customMetadata" in loaded:
            custom_metadata = loaded["customMetadata"]
        elif isinstance(loaded, list):
            custom_metadata = loaded
        else:
            ui.print_err("attach file must be a list or {\"customMetadata\": [...]} object")
            return
    elif isinstance(values_inline, str):
        custom_metadata = _parse_inline_values(values_inline)
        if custom_metadata is None:
            return
    else:
        ui.print_err("Provide --from-file <pairs.json> or --values name=value[,name=value]")
        return

    if flags.get("dry-run") or flags.get("dry_run"):
        print(json.dumps({"docId": doc_id, "group": group,
                          "customMetadata": custom_metadata}, indent=2))
        return
    if not _require_indexing_token(s):
        return
    try:
        resp = s.client.attach_metadata(doc_id, group, custom_metadata)
    except GleanError as e:
        ui.print_err(str(e))
        return
    ui.print_ok(f"metadata attached to {doc_id} (group {group}) "
                f"— note: PUT replaces the full set for this pair")
    _print_kv_response(resp)


@register("metadata.detach")
def cmd_metadata_detach(s: Session, pos, flags):
    doc_id = flags.get("doc-id") or flags.get("doc_id")
    group  = flags.get("group")
    if not (doc_id and group):
        ui.print_err("Usage: /metadata.detach --doc-id <id> --group <name>")
        return
    if not _require_indexing_token(s):
        return
    try:
        resp = s.client.detach_metadata(doc_id, group)
    except GleanError as e:
        ui.print_err(str(e))
        return
    ui.print_ok(f"metadata detached from {doc_id} (group {group})")
    _print_kv_response(resp)


@register("autocomplete")
def cmd_autocomplete(s: Session, pos, flags):
    if not pos:
        ui.print_err("Usage: /autocomplete <partial>")
        return
    try:
        resp = s.client.autocomplete(" ".join(pos))
    except GleanError as e:
        ui.print_err(str(e))
        return
    suggestions = [r.get("suggestion", "") for r in resp.get("results", [])]
    if not suggestions:
        print(ui.style("(no suggestions)", ui.C.GREY))
        return
    print(ui.bullet_list(suggestions))


@register("recommendations")
def cmd_recs(s: Session, pos, flags):
    try:
        resp = s.client.recommendations(user=flags.get("user"))
    except GleanError as e:
        ui.print_err(str(e))
        return
    print(_render_search(resp))


@register("feedback")
def cmd_feedback(s: Session, pos, flags):
    if len(pos) < 2:
        ui.print_err("Usage: /feedback <tracking-token> <THUMBS_UP|THUMBS_DOWN> [--comment <text>]")
        return
    try:
        resp = s.client.feedback(pos[0], pos[1], comments=flags.get("comment"))
    except GleanError as e:
        ui.print_err(str(e))
        return
    print(_render_json(resp))


# -------------------- agents & tools --------------------

@register("agents.list")
def cmd_agents_list(s: Session, pos, flags):
    try:
        resp = s.client.agents_search(query=flags.get("query"))
    except GleanError as e:
        ui.print_err(str(e))
        return
    rows = [(a.get("id", ""), a.get("name", "") + " — " + a.get("description", ""))
            for a in resp.get("agents", [])]
    if not rows:
        print(ui.style("(no agents)", ui.C.GREY))
        return
    print(ui.kv_table(rows))


@register("agents.run")
def cmd_agents_run(s: Session, pos, flags):
    if len(pos) < 2:
        ui.print_err("Usage: /agents.run <agent-id> <input>")
        return
    agent_id = pos[0]
    input_text = " ".join(pos[1:])
    if flags.get("stream"):
        try:
            _print_stream(s.client.agent_run_stream(agent_id, input_text),
                          f"Agent {agent_id}", ui.C.PURPLE)
        except GleanError as e:
            print()
            ui.print_err(str(e))
            return
        print(ui.rule())
        return
    try:
        resp = s.client.agent_run(agent_id, input_text)
    except GleanError as e:
        ui.print_err(str(e))
        return
    output = agent_output_text(resp) or _render_json(resp)
    print(ui.box(f"Agent {agent_id}", output, colour=ui.C.PURPLE))


@register("tools.list")
def cmd_tools_list(s: Session, pos, flags):
    try:
        resp = s.client.tools_list()
    except GleanError as e:
        ui.print_err(str(e))
        return
    rows = [(t.get("name", ""), t.get("description", "")) for t in resp.get("tools", [])]
    print(ui.kv_table(rows) if rows else ui.style("(no tools)", ui.C.GREY))


@register("tools.call")
def cmd_tools_call(s: Session, pos, flags):
    if len(pos) < 2:
        ui.print_err("Usage: /tools.call <name> <json-args>")
        return
    name = pos[0]
    try:
        arguments = json.loads(" ".join(pos[1:]))
    except json.JSONDecodeError as e:
        ui.print_err(f"Invalid JSON args: {e}")
        return
    try:
        resp = s.client.tools_call(name, arguments)
    except GleanError as e:
        ui.print_err(str(e))
        return
    print(_render_json(resp))


# -------------------- documents & people --------------------

@register("docs.get")
def cmd_docs_get(s: Session, pos, flags):
    ids  = flags.get("id")
    urls = flags.get("url")
    id_list  = [ids]  if isinstance(ids, str)  else []
    url_list = [urls] if isinstance(urls, str) else []
    if not id_list and not url_list:
        ui.print_err("Usage: /docs.get --id <id> or --url <url>")
        return
    try:
        resp = s.client.get_documents(ids=id_list or None, urls=url_list or None)
    except GleanError as e:
        ui.print_err(str(e))
        return
    print(_render_json(resp))


@register("docs.permissions")
def cmd_docs_perms(s: Session, pos, flags):
    if not pos:
        ui.print_err("Usage: /docs.permissions <doc-id>")
        return
    try:
        resp = s.client.document_permissions(pos[0])
    except GleanError as e:
        ui.print_err(str(e))
        return
    print(_render_json(resp))


@register("entities.list")
def cmd_entities_list(s: Session, pos, flags):
    kind = flags.get("kind", "PEOPLE")
    page_size = _num_flag(flags, "page-size", "page_size", default=s.config.default_page_size, minimum=1)
    try:
        resp = s.client.list_entities(kind=kind, page_size=page_size, query=flags.get("query"))
    except GleanError as e:
        ui.print_err(str(e))
        return
    print(_render_json(resp))


@register("people.get")
def cmd_people_get(s: Session, pos, flags):
    if not pos:
        ui.print_err("Usage: /people.get <email>")
        return
    try:
        resp = s.client.person(pos[0])
    except GleanError as e:
        ui.print_err(str(e))
        return
    print(_render_json(resp))


# -------------------- announcements --------------------

@register("announcements.create")
def cmd_ann_create(s: Session, pos, flags):
    title = flags.get("title")
    body = flags.get("body")
    if not title or not body:
        ui.print_err("Usage: /announcements.create --title <text> --body <text>")
        return
    try:
        print(_render_json(s.client.announcement_create(str(title), str(body), audience=flags.get("audience"))))
    except GleanError as e:
        ui.print_err(str(e))


@register("announcements.delete")
def cmd_ann_delete(s: Session, pos, flags):
    if not pos:
        ui.print_err("Usage: /announcements.delete <id>")
        return
    try:
        print(_render_json(s.client.announcement_delete(pos[0])))
    except GleanError as e:
        ui.print_err(str(e))


# -------------------- collections --------------------

@register("collections.list")
def cmd_col_list(s: Session, pos, flags):
    try:
        print(_render_json(s.client.collections_list()))
    except GleanError as e:
        ui.print_err(str(e))


@register("collections.create")
def cmd_col_create(s: Session, pos, flags):
    name = flags.get("name")
    if not name:
        ui.print_err("Usage: /collections.create --name <text> [--description <text>]")
        return
    try:
        print(_render_json(s.client.collection_create(str(name), description=flags.get("description"))))
    except GleanError as e:
        ui.print_err(str(e))


# -------------------- pins --------------------

@register("pins.list")
def cmd_pins_list(s: Session, pos, flags):
    try:
        print(_render_json(s.client.pins_list()))
    except GleanError as e:
        ui.print_err(str(e))


@register("pins.create")
def cmd_pins_create(s: Session, pos, flags):
    url = flags.get("url")
    doc_id = flags.get("doc-id") or flags.get("doc_id")
    query = flags.get("query")
    if not query or not (url or doc_id):
        ui.print_err("Usage: /pins.create --query <text> (--url <url> | --doc-id <id>)")
        return
    try:
        print(_render_json(s.client.pin_create(
            url=str(url) if url else None,
            query=str(query),
            doc_id=str(doc_id) if doc_id else None,
        )))
    except GleanError as e:
        ui.print_err(str(e))


@register("pins.delete")
def cmd_pins_delete(s: Session, pos, flags):
    if not pos:
        ui.print_err("Usage: /pins.delete <id>")
        return
    try:
        print(_render_json(s.client.pin_delete(pos[0])))
    except GleanError as e:
        ui.print_err(str(e))


# -------------------- collections delete --------------------

@register("collections.delete")
def cmd_col_delete(s: Session, pos, flags):
    if not pos:
        ui.print_err("Usage: /collections.delete <id> [<id>...]")
        return
    try:
        ids = [int(i) for i in pos]
    except ValueError:
        ui.print_err("Collection ids must be integers.")
        return
    try:
        print(_render_json(s.client.collection_delete(ids)))
    except GleanError as e:
        ui.print_err(str(e))


# -------------------- shortcuts --------------------

@register("shortcuts.list")
def cmd_shortcuts_list(s: Session, pos, flags):
    try:
        resp = s.client.shortcuts_list(
            query=flags.get("query"),
            page_size=_num_flag(flags, "page-size", "page_size", default=20, minimum=1),
        )
    except GleanError as e:
        ui.print_err(str(e))
        return
    shortcuts = resp.get("shortcuts") or []
    if not shortcuts:
        print(ui.style("(no shortcuts)", ui.C.GREY))
        return
    rows = [(f"[{sc.get('id')}] go/{sc.get('inputAlias', '')}",
             f"{sc.get('destinationUrl', '')}  {ui.style(sc.get('description',''), ui.C.GREY)}")
            for sc in shortcuts]
    print(ui.kv_table(rows))


@register("shortcuts.get")
def cmd_shortcuts_get(s: Session, pos, flags):
    if not pos:
        ui.print_err("Usage: /shortcuts.get <alias>")
        return
    try:
        resp = s.client.shortcut_get(pos[0])
    except GleanError as e:
        ui.print_err(str(e))
        return
    sc = resp.get("shortcut") or resp
    rows = [
        ("ID",          str(sc.get("id", "—"))),
        ("Alias",       f"go/{sc.get('inputAlias', '—')}"),
        ("Destination", sc.get("destinationUrl", "—")),
        ("Description", sc.get("description", "—")),
    ]
    print(ui.kv_table(rows))


@register("shortcuts.create")
def cmd_shortcuts_create(s: Session, pos, flags):
    alias = flags.get("alias")
    url   = flags.get("url")
    if not alias or not url:
        ui.print_err("Usage: /shortcuts.create --alias <alias> --url <url> [--description <text>] [--unlisted]")
        return
    try:
        resp = s.client.shortcut_create(
            alias=str(alias), url=str(url),
            description=flags.get("description"),
            unlisted=bool(flags.get("unlisted")),
        )
    except GleanError as e:
        ui.print_err(str(e))
        return
    print(ui.style(f"Created go/{alias}  (id {resp.get('id')})", ui.C.GREEN))


@register("shortcuts.update")
def cmd_shortcuts_update(s: Session, pos, flags):
    if not pos:
        ui.print_err("Usage: /shortcuts.update <id> [--alias <alias>] [--url <url>] [--description <text>]")
        return
    try:
        sc_id = int(pos[0])
    except ValueError:
        ui.print_err("Shortcut id must be an integer.")
        return
    try:
        print(_render_json(s.client.shortcut_update(
            shortcut_id=sc_id,
            alias=flags.get("alias"),
            url=flags.get("url"),
            description=flags.get("description"),
        )))
    except GleanError as e:
        ui.print_err(str(e))


@register("shortcuts.delete")
def cmd_shortcuts_delete(s: Session, pos, flags):
    if not pos:
        ui.print_err("Usage: /shortcuts.delete <id>")
        return
    try:
        sc_id = int(pos[0])
    except ValueError:
        ui.print_err("Shortcut id must be an integer.")
        return
    try:
        print(_render_json(s.client.shortcut_delete(sc_id)))
    except GleanError as e:
        ui.print_err(str(e))


# -------------------- answers --------------------

@register("answers.list")
def cmd_answers_list(s: Session, pos, flags):
    try:
        resp = s.client.answers_list()
    except GleanError as e:
        ui.print_err(str(e))
        return
    answers = resp.get("answers") or []
    if not answers:
        print(ui.style("(no answers)", ui.C.GREY))
        return
    for a in answers:
        print(ui.style(f"[{a.get('id')}] {a.get('question','')}", ui.C.WHITE, ui.C.BOLD))
        print(f"       {ui.style(a.get('bodyText',''), ui.C.GREY)}")
        print()


@register("answers.get")
def cmd_answers_get(s: Session, pos, flags):
    if not pos:
        ui.print_err("Usage: /answers.get <id>")
        return
    try:
        answer_id = int(pos[0])
    except ValueError:
        ui.print_err("Answer id must be an integer.")
        return
    try:
        resp = s.client.answer_get(answer_id)
    except GleanError as e:
        ui.print_err(str(e))
        return
    a = resp.get("answer") or resp
    print(ui.rule(f"Answer {a.get('id', '')}"))
    print(ui.style(a.get("question", ""), ui.C.WHITE, ui.C.BOLD))
    print(ui.style(a.get("bodyText", ""), ui.C.WHITE))
    print(ui.rule())


@register("answers.create")
def cmd_answers_create(s: Session, pos, flags):
    question = flags.get("question")
    body_text = flags.get("body")
    if not question or not body_text:
        ui.print_err("Usage: /answers.create --question <text> --body <text> [--audience <filter>]")
        return
    try:
        resp = s.client.answer_create(str(question), str(body_text),
                                      audience=flags.get("audience"))
    except GleanError as e:
        ui.print_err(str(e))
        return
    print(ui.style(f"Created answer id {resp.get('id')}", ui.C.GREEN))


@register("answers.update")
def cmd_answers_update(s: Session, pos, flags):
    if not pos:
        ui.print_err("Usage: /answers.update <id> [--question <text>] [--body <text>]")
        return
    try:
        answer_id = int(pos[0])
    except ValueError:
        ui.print_err("Answer id must be an integer.")
        return
    try:
        print(_render_json(s.client.answer_update(
            answer_id,
            question=flags.get("question"),
            body_text=flags.get("body"),
        )))
    except GleanError as e:
        ui.print_err(str(e))


@register("answers.delete")
def cmd_answers_delete(s: Session, pos, flags):
    if not pos:
        ui.print_err("Usage: /answers.delete <id>")
        return
    try:
        answer_id = int(pos[0])
    except ValueError:
        ui.print_err("Answer id must be an integer.")
        return
    try:
        print(_render_json(s.client.answer_delete(answer_id)))
    except GleanError as e:
        ui.print_err(str(e))


# -------------------- summarize --------------------

@register("summarize")
def cmd_summarize(s: Session, pos, flags):
    url    = flags.get("url")
    doc_id = flags.get("id")
    query  = flags.get("query") or (" ".join(pos) if pos else None)
    if not url and not doc_id:
        ui.print_err("Usage: /summarize [--url <url>] [--id <doc-id>] [--query <focus>]")
        return
    try:
        resp = s.client.summarize(url=url, doc_id=doc_id, query=query)
    except GleanError as e:
        ui.print_err(str(e))
        return
    summary = resp.get("summary") or resp.get("text") or _render_json(resp)
    label = url or doc_id or "document"
    print(ui.box(f"Summary: {label}", summary))


# -------------------- verification --------------------

@register("verification.list")
def cmd_verification_list(s: Session, pos, flags):
    count = _num_flag(flags, "count", "limit", default=20, minimum=1)
    try:
        resp = s.client.verification_list(count=count)
    except GleanError as e:
        ui.print_err(str(e))
        return
    items = resp.get("verifications") or []
    if not items:
        print(ui.style("(no documents pending verification)", ui.C.GREY))
        return
    print(ui.rule("Verification queue"))
    for v in items:
        status = v.get("status", "UNKNOWN")
        colour = ui.C.GREEN if status == "VERIFIED" else ui.C.YELLOW
        ts = _fmt_ts(v.get("lastVerifiedTs"))
        print(f"  {ui.style(status.ljust(12), colour)}  "
              f"{ui.style(v.get('title',''), ui.C.WHITE)}  "
              f"{ui.style(v.get('documentId',''), ui.C.GREY)}")
        if ts != "—":
            print(f"  {'':12}  last verified {ts}")
    print(ui.rule())


@register("verification.verify")
def cmd_verification_verify(s: Session, pos, flags):
    if not pos:
        ui.print_err("Usage: /verification.verify <doc-id> [--action VERIFY|UNVERIFY]")
        return
    try:
        resp = s.client.verification_verify(pos[0], action=flags.get("action"))
    except GleanError as e:
        ui.print_err(str(e))
        return
    print(ui.style(f"Marked {pos[0]} as {resp.get('status','verified')}", ui.C.GREEN))


@register("verification.remind")
def cmd_verification_remind(s: Session, pos, flags):
    if not pos:
        ui.print_err("Usage: /verification.remind <doc-id> [--days <n>] [--assignee <email>] [--reason <text>]")
        return
    days = _num_flag(flags, "days", default=30, minimum=1)
    try:
        resp = s.client.verification_remind(
            pos[0],
            remind_in_days=days,
            assignee=flags.get("assignee"),
            reason=flags.get("reason"),
        )
    except GleanError as e:
        ui.print_err(str(e))
        return
    print(ui.style(f"Reminder set for {pos[0]} in {days} day(s).", ui.C.GREEN))


# -------------------- messages --------------------

@register("messages.get")
def cmd_messages_get(s: Session, pos, flags):
    msg_id     = flags.get("id") or (pos[0] if pos else None)
    id_type    = flags.get("id-type") or flags.get("id_type") or "MESSAGE_ID"
    datasource = flags.get("datasource")
    if not msg_id or not datasource:
        ui.print_err("Usage: /messages.get --id <id> --datasource <name> [--id-type <type>] [--direction BEFORE|AFTER]")
        return
    try:
        resp = s.client.messages_get(
            msg_id=str(msg_id),
            id_type=str(id_type),
            datasource=str(datasource),
            direction=flags.get("direction"),
        )
    except GleanError as e:
        ui.print_err(str(e))
        return
    messages = resp.get("messages") or []
    if not messages:
        print(ui.style("(no messages found)", ui.C.GREY))
        return
    for m in messages:
        author = ui.style(m.get("author", ""), ui.C.CYAN, ui.C.BOLD)
        text   = m.get("text", "")
        print(f"  {author}  {text}")


# -------------------- activity --------------------

@register("activity.report")
def cmd_activity_report(s: Session, pos, flags):
    url    = flags.get("url") or (pos[0] if pos else None)
    action = (flags.get("action") or "VIEW").upper()
    if not url:
        ui.print_err("Usage: /activity.report --url <url> [--action VIEW|EDIT]")
        return
    try:
        resp = s.client.activity_report(str(url), action=action)
    except GleanError as e:
        ui.print_err(str(e))
        return
    processed = resp.get("processed", 1)
    print(ui.style(f"Reported {processed} activity event(s).", ui.C.GREEN))


# -------------------- insights --------------------

def _fmt_ts(ts: Optional[int]) -> str:
    if not ts:
        return "—"
    import datetime
    return datetime.datetime.fromtimestamp(ts).strftime("%Y-%m-%d %H:%M")


def _render_insights(resp: Dict[str, Any]) -> None:
    overview = resp.get("overviewResponse")
    assistant = resp.get("assistantResponse")
    agents = resp.get("agentsResponse")

    if overview:
        print(ui.rule("Overview"))
        mau = overview.get("monthlyActiveUsers", "—")
        wau = overview.get("weeklyActiveUsers", "—")
        emp = overview.get("employeeCount", "—")
        sigs = overview.get("totalSignups", "—")
        sat  = overview.get("searchSessionSatisfaction")
        sat_s = f"{sat*100:.1f}%" if sat is not None else "—"
        rows = [
            ("Monthly active users", str(mau)),
            ("Weekly active users",  str(wau)),
            ("Employee count",       str(emp)),
            ("Total sign-ups",       str(sigs)),
            ("Search satisfaction",  sat_s),
            ("Last updated",         _fmt_ts(overview.get("lastUpdatedTs"))),
        ]
        print(ui.kv_table(rows))
        ds_counts = overview.get("searchDatasourceCounts") or {}
        if ds_counts:
            print()
            print("  " + ui.style("Search clicks by datasource", ui.C.CYAN, ui.C.BOLD))
            ds_rows = sorted(ds_counts.items(), key=lambda x: -x[1])
            print(ui.kv_table([(k, f"{v:,}") for k, v in ds_rows]))

    if assistant:
        print(ui.rule("Assistant"))
        rows = [
            ("Monthly active users", str(assistant.get("monthlyActiveUsers", "—"))),
            ("Weekly active users",  str(assistant.get("weeklyActiveUsers", "—"))),
            ("Last updated",         _fmt_ts(assistant.get("lastUpdatedTs"))),
        ]
        print(ui.kv_table(rows))

    if agents:
        print(ui.rule("Agents"))
        rows = [
            ("Monthly active users", str(agents.get("monthlyActiveUsers", "—"))),
            ("Weekly active users",  str(agents.get("weeklyActiveUsers", "—"))),
            ("Last updated",         _fmt_ts(agents.get("lastUpdatedTs"))),
        ]
        print(ui.kv_table(rows))

    if not overview and not assistant and not agents:
        print(ui.style("(no insights data returned)", ui.C.GREY))

    print(ui.rule())


def _export_insights_csv(resp: Dict[str, Any], path: str) -> None:
    """Write insights data to a CSV file with columns: section, metric, value."""
    rows: List[Tuple[str, str, str]] = []

    overview = resp.get("overviewResponse")
    if overview:
        sat = overview.get("searchSessionSatisfaction")
        rows += [
            ("overview", "monthly_active_users",  str(overview.get("monthlyActiveUsers", ""))),
            ("overview", "weekly_active_users",   str(overview.get("weeklyActiveUsers", ""))),
            ("overview", "employee_count",        str(overview.get("employeeCount", ""))),
            ("overview", "total_signups",         str(overview.get("totalSignups", ""))),
            ("overview", "search_satisfaction",   f"{sat:.4f}" if sat is not None else ""),
            ("overview", "last_updated",          _fmt_ts(overview.get("lastUpdatedTs"))),
        ]
        for ds, count in sorted((overview.get("searchDatasourceCounts") or {}).items()):
            rows.append(("datasource_clicks", ds, str(count)))

    assistant = resp.get("assistantResponse")
    if assistant:
        rows += [
            ("assistant", "monthly_active_users", str(assistant.get("monthlyActiveUsers", ""))),
            ("assistant", "weekly_active_users",  str(assistant.get("weeklyActiveUsers", ""))),
            ("assistant", "last_updated",         _fmt_ts(assistant.get("lastUpdatedTs"))),
        ]

    agents = resp.get("agentsResponse")
    if agents:
        rows += [
            ("agents", "monthly_active_users", str(agents.get("monthlyActiveUsers", ""))),
            ("agents", "weekly_active_users",  str(agents.get("weeklyActiveUsers", ""))),
            ("agents", "last_updated",         _fmt_ts(agents.get("lastUpdatedTs"))),
        ]

    with open(path, "w", newline="", encoding="utf-8") as fh:
        writer = csv.writer(fh)
        writer.writerow(["section", "metric", "value"])
        writer.writerows(rows)


@register("insights")
def cmd_insights(s: Session, pos, flags):
    show_assistant = bool(flags.get("assistant"))
    show_agents    = bool(flags.get("agents"))
    show_all       = bool(flags.get("all"))
    no_per_user    = bool(flags.get("no-per-user") or flags.get("no_per_user"))
    export_path    = flags.get("export")
    # default: overview always on; --all enables assistant + agents too
    try:
        resp = s.client.insights(
            overview=True,
            assistant=show_assistant or show_all,
            agents=show_agents or show_all,
            disable_per_user=no_per_user,
        )
    except GleanError as e:
        ui.print_err(str(e))
        return
    _render_insights(resp)
    if export_path:
        try:
            _export_insights_csv(resp, export_path)
            ui.print_ok(f"Exported to {export_path}")
        except OSError as e:
            ui.print_err(f"Could not write CSV: {e}")



# -------------------- scaffold --------------------

@register("scaffold")
def cmd_scaffold(s: Session, pos, flags):
    valid = sorted(TEMPLATES)
    if not pos or pos[0] not in TEMPLATES:
        ui.print_err(f"Usage: /scaffold <template>  — templates: {', '.join(valid)}")
        return
    template = pos[0]

    output_dir = flags.get("output") or flags.get("o")
    if not output_dir:
        default = _scaffold_default_dir(template)
        try:
            output_dir = input(
                ui.style(f"Output directory [{default}]: ", ui.C.CYAN)
            ).strip() or default
        except (EOFError, KeyboardInterrupt):
            print()
            ui.print_info("Cancelled.")
            return

    from pathlib import Path
    dest = Path(output_dir).expanduser().resolve()
    if not dest.exists():
        try:
            confirm = input(
                ui.style(f"Directory '{dest}' does not exist. Create it? [Y/n]: ", ui.C.CYAN)
            ).strip().lower()
        except (EOFError, KeyboardInterrupt):
            print()
            ui.print_info("Cancelled.")
            return
        if confirm not in ("", "y", "yes"):
            ui.print_info("Cancelled.")
            return

    try:
        out_path = write_scaffold(template, output_dir)
    except Exception as e:
        ui.print_err(f"Could not write scaffold: {e}")
        return

    ui.print_ok(f"Created {out_path}")
    ui.print_info(f"Run with:  python3 {out_path}")


# -------------------- flow mapper --------------------


def _flow_scope(s: Session):
    """Every query is scoped to one (instance, mode) partition.

    Fictional corpus rows and real tenant rows live in the same file and must
    never be linked to each other, so nothing here is ever queried globally.
    """
    return (s.config.instance or "local").strip(), s.config.effective_mode


def _flow_status(s: Session) -> None:
    st = _flow.stats()
    instance, mode = _flow_scope(s)
    setting = getattr(s.config, "flow_capture", _flow.DEFAULT_CAPTURE)
    on = _flow.capture_enabled(setting, mode)
    capture = ui.style(f"{setting}  →  {'recording' if on else 'not recording'} in {mode} mode",
                       ui.C.GREEN if on else ui.C.GREY)
    rows = [
        ("capture", capture),
        ("database", f"{st['path']}  ({st['size'] / 1024:.0f} KB)"),
        ("scope", f"{instance} · {mode}"),
        ("sessions", str(st["sessions"])),
        ("turns", str(st["turns"])),
        ("documents", f"{st['documents']}  ({st['enriched']} enriched)"),
        ("document links", str(st["doc_links"])),
        ("session links", str(st["session_links"])),
    ]
    print(ui.rule("flow"))
    print(ui.kv_table(rows))
    print(ui.rule())
    if st["documents"] and st["enriched"] < st["documents"]:
        ui.print_info(f"{st['documents'] - st['enriched']} documents have no text yet — "
                      "run /flow enrich to fetch it.")


def _flow_enrich(s: Session, flags) -> None:
    try:
        limit = _num_flag(flags, "limit", default=50, minimum=1)
    except (TypeError, ValueError):
        ui.print_err("--limit must be an integer.")
        return
    enriched, attempted = _flow.enrich(s.client, s.config, limit=limit)
    if not attempted:
        ui.print_info("Every captured document already has text.")
        return
    ui.print_ok(f"Enriched {enriched} of {attempted} documents.")
    if enriched < attempted:
        ui.print_info("The rest returned no content — they stay in the graph as metadata.")


def _flow_link(s: Session, flags) -> None:
    instance, mode = _flow_scope(s)
    try:
        min_score = float(flags.get("min-score") or flags.get("min_score") or 0.45)
    except (TypeError, ValueError):
        ui.print_err("--min-score must be a number.")
        return
    docs = _flow.link_documents(instance=instance, mode=mode, min_score=min_score)
    sess = _flow.link_sessions(instance=instance, mode=mode)
    ui.print_ok(f"{docs} document links, {sess} session links.")
    if sess:
        ui.print_info("See them with /flow show, or /flow timeline for the rendered view.")


def _flow_fit(text: str, width: int, collapse: bool = True) -> str:
    """One line, no wider than width. Long titles lose their tail, not the shape.

    Questions and titles arrive with newlines and runs of spaces in them, so
    they are collapsed first. Lines this module composed itself are already
    spaced deliberately — pass collapse=False to leave that spacing alone.
    """
    text = " ".join((text or "").split()) if collapse else (text or "")
    if width <= 1 or len(text) <= width:
        return text
    return text[: max(1, width - 1)].rstrip() + "…"


def _flow_bridge(c, order, width: int) -> None:
    """One connection, branching off the rail.

    The two documents stack around a downward arrow carrying the shared
    evidence, so which way the link runs and why are both visible without
    reading prose. Drawn in yellow — the rail stays grey, so the branch reads
    as a departure from the spine rather than part of it.
    """
    accent = lambda t: ui.style(t, ui.C.YELLOW)          # noqa: E731
    dim = lambda t: ui.style(t, ui.C.GREY)               # noqa: E731

    target = order.get(c["_to_session"], c["_to_session"])
    label = f"{c['kind']}  {float(c['score']):.2f}  →  {target}"
    # "  " + "├──◆" + " " + label + " "
    bar = "─" * max(0, width - 8 - len(label))
    print(f"  {accent('├──◆')} {accent(label)} {dim(bar)}")

    body_w = width - 9
    if c["kind"] == "shared-citation":
        print(f"  {accent('│')}    {dim('both cited:')} "
              f"{_flow_fit(c['to_title'] or c['to_doc'] or '?', body_w - 12)}")
    else:
        print(f"  {accent('│')}    {_flow_fit(c['from_title'] or c['from_doc'] or '?', body_w)}")
        shares = c.get("shares") or c.get("via_kind") or "related content"
        print(f"  {accent('│')}      {accent('↓')}  {dim('shares: ' + _flow_fit(shares, body_w - 12))}")
        print(f"  {accent('│')}    {_flow_fit(c['to_title'] or c['to_doc'] or '?', body_w)}")


def _flow_show(s: Session, flags) -> None:
    instance, mode = _flow_scope(s)
    summary = _flow.get_flow_summary(instance=instance, mode=mode)
    if not summary["sessions"]:
        ui.print_info("Nothing captured for this instance and mode yet.")
        return
    try:
        max_docs = _num_flag(flags, "docs", default=6, minimum=0)
    except (TypeError, ValueError):
        ui.print_err("--docs must be an integer.")
        return
    try:
        max_links = _num_flag(flags, "links", default=3, minimum=0)
    except (TypeError, ValueError):
        ui.print_err("--links must be an integer.")
        return

    width = max(40, min(ui.term_width(), 100))
    rail = lambda g: ui.style(g, ui.C.GREY)              # noqa: E731
    dim = lambda t: ui.style(t, ui.C.GREY)               # noqa: E731

    sessions = summary["sessions"]
    order = {sess["session_id"]: i + 1 for i, sess in enumerate(sessions)}

    # Hang each connection off the session it leaves from. A link may reach a
    # session outside this partition, or arrive from one — keep it either way
    # and point the arrow at whichever end we can actually name.
    outgoing = {}
    for c in summary["connections"]:
        a, b = c["a_session"], c["b_session"]
        if a in order:
            outgoing.setdefault(a, []).append(dict(c, _to_session=b))
        elif b in order:
            flipped = dict(c, _to_session=a,
                           from_title=c["to_title"], to_title=c["from_title"],
                           from_doc=c["to_doc"], to_doc=c["from_doc"])
            outgoing.setdefault(b, []).append(flipped)

    ds_w = min(12, max(6, max((len(d.get("datasource") or "") for sess in sessions
                              for d in sess["documents"]), default=6)))

    print(ui.rule(f"flow: {instance} · {mode}", width=width))
    print()
    for sess in sessions:
        n = order[sess["session_id"]]
        head = sess["questions"][0] if sess["questions"] else f"session {sess['session_id']}"
        print(f"  {ui.style('●', ui.C.BLUE)}{rail('─')} "
              f"{ui.style(str(n), ui.C.BLUE, ui.C.BOLD)}  "
              f"{ui.style(_flow_fit(head, width - 8), ui.C.WHITE, ui.C.BOLD)}")

        docs = sess["documents"]
        turns = sess.get("turn_count") or len(sess["questions"])
        meta = (f"{_flow.when(sess['started_at'])}  ·  "
                f"{turns} turn{'s' if turns != 1 else ''}  ·  "
                f"{len(docs)} source{'s' if len(docs) != 1 else ''}")
        print(f"  {rail('│')}     {dim(_flow_fit(meta, width - 8, collapse=False))}")
        for q in sess["questions"][1:4]:
            print(f"  {rail('│')}     {dim('↳ ' + _flow_fit(q, width - 12))}")
        more_q = len(sess["questions"]) - 4
        if more_q > 0:
            print(f"  {rail('│')}     {dim(f'↳ +{more_q} more')}")

        if docs:
            print(f"  {rail('│')}")
        for d in docs[:max_docs]:
            name = (d.get("datasource") or "—")[:ds_w]
            colour = ui.datasource_colour(d.get("datasource"))
            title = _flow_fit(d.get("title") or d["doc_id"], width - ds_w - 12)
            print(f"  {rail('│')}     {ui.style('▪', colour)} "
                  f"{ui.style(name.ljust(ds_w), colour)} {title}")
        if len(docs) > max_docs:
            rest = len(docs) - max_docs
            print(f"  {rail('│')}     "
                  f"{dim(f'… {rest} more document' + ('s' if rest != 1 else ''))}")

        print(f"  {rail('│')}")
        links = outgoing.get(sess["session_id"], [])
        for c in links[:max_links]:
            _flow_bridge(c, order, width)
            print(f"  {rail('│')}")
        if len(links) > max_links:
            hidden = len(links) - max_links
            plural = "s" if hidden != 1 else ""
            print(f"  {rail('│')}    "
                  f"{dim(f'… {hidden} weaker connection{plural} not shown')}")
            print(f"  {rail('│')}")

    if not summary["connections"]:
        print(dim("  no connections yet — run /flow enrich, then /flow link"))
        print()
    print(ui.rule(width=width))


def _flow_timeline(s: Session, flags) -> None:
    import tempfile
    instance, mode = _flow_scope(s)
    out = flags.get("output") or flags.get("o")
    if not out:
        out = Path(tempfile.gettempdir()) / "glean-flow.html"
    try:
        path = _flow.write_timeline(Path(out), instance=instance, mode=mode)
    except OSError as e:
        ui.print_err(f"Could not write the timeline: {e}")
        return
    ui.print_ok(f"Wrote {path}")
    if flags.get("print") or flags.get("no-open") or flags.get("no_open"):
        return
    try:
        webbrowser.open(path.as_uri(), new=2)
        ui.print_info("Opened in your browser.")
    except Exception as e:  # noqa: BLE001 - headless is normal over SSH
        ui.print_info(f"Open it manually: {path}  ({e})")


def _flow_purge(s: Session, pos, flags) -> None:
    instance, mode = _flow_scope(s)
    everything = bool(flags.get("all"))
    days = flags.get("older-than") or flags.get("older_than")
    try:
        days = float(days) if days is not None else None
    except (TypeError, ValueError):
        ui.print_err("--older-than must be a number of days.")
        return

    what = ("everything in the database" if everything
            else f"captured data for {instance} · {mode}"
                 + (f" older than {days:g} days" if days else ""))
    try:
        confirm = input(ui.style(f"Delete {what}? [y/N]: ", ui.C.YELLOW)).strip().lower()
    except (EOFError, KeyboardInterrupt):
        print()
        ui.print_info("Cancelled.")
        return
    if confirm not in ("y", "yes"):
        ui.print_info("Cancelled.")
        return

    removed = _flow.purge(instance=None if everything else instance,
                          mode=None if everything else mode,
                          older_than_days=days)
    ui.print_ok(f"Removed {removed} session{'s' if removed != 1 else ''}.")


@register("flow")
def cmd_flow(s: Session, pos, flags):
    sub = (pos[0] if pos else "status").lower()
    if sub == "status":
        _flow_status(s)
    elif sub == "enrich":
        _flow_enrich(s, flags)
    elif sub == "link":
        _flow_link(s, flags)
    elif sub == "show":
        _flow_show(s, flags)
    elif sub == "timeline":
        _flow_timeline(s, flags)
    elif sub == "purge":
        _flow_purge(s, pos[1:], flags)
    else:
        ui.print_err("Usage: /flow <status|enrich|link|show|timeline|purge>")


# -------------------- Glean Personal (local index) --------------------


def _fmt_bytes(n: Optional[float]) -> str:
    size = float(n or 0)
    for unit in ("B", "KB", "MB", "GB"):
        if size < 1024 or unit == "GB":
            return f"{size:.0f} {unit}" if unit == "B" else f"{size:.1f} {unit}"
        size /= 1024
    return f"{size:.1f} GB"


def _csv_list(value: Any) -> Optional[Tuple[str, ...]]:
    """Parse `--include "*.md,*.txt"` into a pattern tuple."""
    if not isinstance(value, str):
        return None
    parts = tuple(p.strip() for p in value.split(",") if p.strip())
    return parts or None


def _personal_doc_count() -> Optional[int]:
    """Indexed document count, or None when no index has been built yet.

    Deliberately does not call stats(): connect() creates the database, and
    merely asking /status about local mode should not leave a file behind.
    """
    if not _personal.DB_PATH.exists():
        return None
    try:
        return _personal.stats()["documents"]
    except Exception:  # a corrupt or busy database must not break /status
        return None


def _personal_banner() -> None:
    print(ui.style(_personal.LOCAL_BANNER, ui.C.YELLOW))


def _personal_index(s: Session, pos, flags) -> None:
    if not pos:
        ui.print_err("Usage: /personal index <folder> [--label <name>] [--reindex]")
        return
    folder = pos[0]
    try:
        max_bytes = _num_flag(flags, "max-bytes", default=None, minimum=1)
    except (TypeError, ValueError):
        ui.print_err("--max-bytes must be an integer number of bytes.")
        return

    seen = [0]
    # The counter redraws one line with \r, which only means anything on a
    # terminal. Piped, every redraw lands in the output as literal text.
    live = sys.stdout.isatty()

    def progress(rel: str) -> None:
        seen[0] += 1
        if live and seen[0] % 25 == 0:
            print(ui.style(f"  … {seen[0]} files", ui.C.GREY), end="\r", flush=True)

    try:
        report = _personal.index_source(
            folder,
            label=flags.get("label") if isinstance(flags.get("label"), str) else None,
            include=_csv_list(flags.get("include")),
            exclude=_csv_list(flags.get("exclude")),
            max_bytes=max_bytes,
            reindex=bool(flags.get("reindex")),
            progress=progress,
        )
    except _personal.PersonalError as e:
        ui.print_err(str(e))
        return
    if live and seen[0] >= 25:
        print(" " * 30, end="\r")

    print(ui.rule(f"indexed: {report['label']}"))
    print(ui.kv_table([
        ("folder", report["root"]),
        ("label", report["label"]),
        ("files matched", str(report["files"])),
        ("added", str(report["added"])),
        ("updated", str(report["updated"])),
        ("unchanged", str(report["unchanged"])),
        ("removed", str(report["removed"])),
        ("chunks written", str(report["chunks"])),
        ("text index", report["store"]),
        ("elapsed", f"{report['elapsed']:.1f}s"),
    ]))
    skipped = report["skipped"]
    if skipped:
        print()
        print(ui.style(f"  skipped {len(skipped)} file(s):", ui.C.YELLOW))
        for rel, reason in skipped[:10]:
            print(ui.style(f"    {rel} — {reason}", ui.C.GREY))
        if len(skipped) > 10:
            print(ui.style(f"    … and {len(skipped) - 10} more", ui.C.GREY))
    print(ui.rule())
    if report["added"] or report["updated"]:
        ui.print_info("Search it with /personal search \"...\", or switch the whole "
                      "REPL over with /mode local.")


def _personal_search(s: Session, pos, flags) -> None:
    if not pos:
        ui.print_err('Usage: /personal search "<query>" [--source <label>] [--limit <n>]')
        return
    query = " ".join(pos)
    try:
        limit = _num_flag(flags, "limit", default=s.config.default_page_size, minimum=1)
    except (TypeError, ValueError):
        ui.print_err("--limit must be an integer.")
        return
    source = flags.get("source") if isinstance(flags.get("source"), str) else None
    try:
        resp = _personal.search_response(query, page_size=limit, datasource=source,
                                         explain=bool(flags.get("explain")))
    except _personal.PersonalError as e:
        ui.print_err(str(e))
        return
    print(ui.rule(f"local search: {query}"))
    # The local response uses the Client API's result shape, so the same
    # renderer that draws Glean hits draws these \u2014 banner included.
    print(_render_search(resp))
    print(ui.rule())


def _personal_status(s: Session) -> None:
    st = _personal.stats()
    store = st["store"]
    store_note = (ui.style("FTS5 (SQLite full-text)", ui.C.GREEN) if store == _personal.STORE_FTS
                  else ui.style("plain + Python scorer (no FTS5 in this SQLite)", ui.C.YELLOW))
    rows = [
        ("database", f"{st['path']}  ({_fmt_bytes(st['size'])})"),
        ("text index", store_note),
        ("sources", str(st["sources"])),
        ("documents", str(st["documents"])),
        ("chunks", str(st["chunks"])),
        ("indexed text", _fmt_bytes(st["characters"])),
        ("graph links", str(st["links"])),
        ("last indexed", _personal._ago(st["last_indexed"]) or "never"),
    ]
    print(ui.rule("personal index"))
    print(ui.kv_table(rows))
    print(ui.rule())
    if not st["documents"]:
        ui.print_info("Nothing indexed yet. Try: /personal index ~/Documents")
    elif not st["links"]:
        ui.print_info("No content graph yet — run /personal link to connect related documents.")


def _personal_sources(s: Session) -> None:
    srcs = _personal.sources()
    if not srcs:
        ui.print_info("No folders indexed. Try: /personal index ~/Documents")
        return
    print(ui.rule("indexed folders"))
    for src in srcs:
        print(ui.style(f"  {src['label']}", ui.C.CYAN, ui.C.BOLD) +
              ui.style(f"   {src['documents']} docs, {src['chunks']} chunks", ui.C.GREY))
        print(ui.style(f"    {src['root']}", ui.C.WHITE))
        print(ui.style(f"    last indexed {_personal._ago(src['last_indexed']) or 'never'}",
                       ui.C.GREY))
    print(ui.rule())


def _personal_show(s: Session, pos, flags) -> None:
    if not pos:
        ui.print_err("Usage: /personal show <doc-id|path|title-fragment>")
        return
    ref = " ".join(pos)
    doc = _personal.fetch(ref)
    if not doc:
        ui.print_err(f"No indexed document matching '{ref}'. See /personal sources.")
        return
    print(ui.rule(doc["title"]))
    print(ui.kv_table([
        ("id", doc["doc_id"]),
        ("source", doc["datasource"]),
        ("path", doc["abs_path"]),
        ("type", doc["mime"]),
        ("size", f"{_fmt_bytes(doc['bytes'])}  ({doc['nchars']} chars, "
                 f"{doc['chunk_count']} chunks)"),
        ("modified", _personal._ago(doc["mtime"])),
    ]))
    if doc["headings"]:
        print()
        print(ui.style("  Sections", ui.C.CYAN, ui.C.BOLD))
        print(ui.bullet_list(doc["headings"][:20]))
    if not flags.get("meta"):
        print()
        _personal_banner()
        print()
        body = doc["text"]
        if doc["truncated"]:
            body += ui.style("\n\n  … truncated; open the file for the rest.", ui.C.GREY)
        print(body)
    print(ui.rule())


def _personal_related(s: Session, pos, flags) -> None:
    if not pos:
        ui.print_err("Usage: /personal related <doc-id|path|title-fragment>")
        return
    ref = " ".join(pos)
    try:
        limit = _num_flag(flags, "limit", default=8, minimum=1)
    except (TypeError, ValueError):
        ui.print_err("--limit must be an integer.")
        return
    try:
        links = _personal.related(ref, limit=limit)
    except _personal.PersonalError as e:
        ui.print_err(str(e))
        return
    if not links:
        ui.print_info(f"Nothing linked to '{ref}' yet. Run /personal link first.")
        return
    print(ui.rule(f"related to {ref}"))
    for link in links:
        print(ui.style(f"  {link['title'] or link['doc_id']}", ui.C.WHITE, ui.C.BOLD) +
              ui.style(f"   score {link['score']}", ui.C.GREY))
        print(ui.style(f"    {link['rel_path']}  ({link['label']})", ui.C.GREY))
        if link["evidence"]:
            shared = ", ".join(link["evidence"][:5])
            print(ui.style(f"    shares: {shared}", ui.C.TEAL))
    print(ui.rule())


def _personal_link(s: Session, flags) -> None:
    try:
        min_score = float(flags.get("min-score") or flags.get("min_score")
                          or _personal.DEFAULT_LINK_MIN_SCORE)
    except (TypeError, ValueError):
        ui.print_err("--min-score must be a number.")
        return
    try:
        top_k = int(flags.get("top-k") or flags.get("top_k")
                    or _personal.DEFAULT_LINK_TOP_K)
    except (TypeError, ValueError):
        ui.print_err("--top-k must be an integer.")
        return

    # Linking a few thousand documents takes tens of seconds. Silence for that
    # long reads as a hang.
    live = sys.stdout.isatty()

    def progress(message: str) -> None:
        if live:
            print(ui.style(f"  {message}", ui.C.GREY))

    count = _personal.link_documents(min_score=min_score, top_k=top_k,
                                     progress=progress)
    ui.print_ok(f"{count} document link{'s' if count != 1 else ''} "
                f"at min-score {min_score:g}, top {top_k} per document.")
    if count:
        ui.print_info("Follow them with /personal related <doc>.")
    else:
        ui.print_info("Nothing connected at that threshold — try a lower --min-score.")


def _personal_purge(s: Session, pos, flags) -> None:
    target = pos[0] if pos else None
    what = (f"everything indexed from '{target}'" if target
            else "the entire personal index (every folder)")
    try:
        confirm = input(ui.style(f"Delete {what}? Files on disk are untouched. [y/N]: ",
                                 ui.C.YELLOW)).strip().lower()
    except (EOFError, KeyboardInterrupt):
        print()
        ui.print_info("Cancelled.")
        return
    if confirm not in ("y", "yes"):
        ui.print_info("Cancelled.")
        return
    try:
        removed = _personal.purge(source=target)
    except _personal.PersonalError as e:
        ui.print_err(str(e))
        return
    ui.print_ok(f"Removed {removed['documents']} document(s) and "
                f"{removed['chunks']} chunk(s) from {removed['root']}.")


@register("personal")
def cmd_personal(s: Session, pos, flags):
    sub = (pos[0] if pos else "status").lower()
    rest = pos[1:]
    if sub == "status":
        _personal_status(s)
    elif sub == "index":
        _personal_index(s, rest, flags)
    elif sub == "search":
        _personal_search(s, rest, flags)
    elif sub == "sources":
        _personal_sources(s)
    elif sub == "show":
        _personal_show(s, rest, flags)
    elif sub == "related":
        _personal_related(s, rest, flags)
    elif sub == "link":
        _personal_link(s, flags)
    elif sub == "purge":
        _personal_purge(s, rest, flags)
    else:
        ui.print_err("Usage: /personal "
                     "<status|index|search|sources|show|related|link|purge>")


# -------------------- natural-language planner --------------------

_PLANNER_SYSTEM_PROMPT = (
    "You are Glean Code's command planner. Translate the user's "
    "natural-language request into a sequence of Glean Code slash commands.\n\n"
    "OUTPUT FORMAT: a JSON array. Each element must be "
    '{"cmd": "<command-name-without-leading-slash>", '
    '"args": "<rest-of-the-line-as-a-single-string>"}. '
    "NO prose. NO markdown code fences. NO explanations.\n\n"
    "If the user references \"stored token\", \"saved token\", or similar, "
    "use the literal placeholder \"<stored>\" in args — the local CLI "
    "substitutes the real value at execute time.\n\n"
    "If the request is ambiguous, choose the most likely sensible "
    "interpretation and emit a plan rather than asking back.\n\n"
    "Available commands:\n{catalogue}\n"
)

_NL_DESTRUCTIVE = {
    # auth / config
    "login", "logout", "indexing.rotate-token",
    # writes a corpus file, and with --use repoints mock mode at it
    "generate-mock-data",
    # local-side writes
    "feedback", "scaffold",
    # client API writes
    "announcements.create", "announcements.delete",
    "collections.create", "collections.delete",
    "pins.create", "pins.delete",
    "shortcuts.create", "shortcuts.update", "shortcuts.delete",
    "answers.create", "answers.update", "answers.delete",
    "verification.verify", "verification.remind",
    # indexing single-record writes
    "index.document", "index.delete-document", "index.permissions",
    "index.user", "index.delete-user",
    "index.group", "index.delete-group",
    "index.membership", "index.delete-membership",
    # indexing bulk + process
    "index.documents", "index.bulk-documents", "index.bulk-users",
    "index.bulk-groups", "index.bulk-memberships",
    "shortcuts.bulk-index", "shortcuts.upload",
    "index.process-all-documents", "index.process-all-memberships",
    "people.bulk-employees", "people.bulk-teams",
    "people.index-employee-list", "people.process-all-employees-teams",
    # custom metadata API writes (get-schema is a pure read, not destructive)
    "metadata.set-schema", "metadata.delete-schema",
    "metadata.attach", "metadata.detach",
}


_NL_DESTRUCTIVE_SUBS = {
    # Sub-verbs that mutate, for commands that take their verb positionally.
    "config":   ("set",),
    # use switches which tenant and credentials every later command reaches
    "profile":  ("save", "use", "delete"),
    "personal": ("index", "purge", "link"),
    "flow":     ("purge", "enrich", "link"),
}


def _nl_is_destructive(cmd: str, args: str) -> bool:
    if cmd in _NL_DESTRUCTIVE:
        return True
    # /history --clear deletes the saved history; the switch can come anywhere.
    if cmd == "history":
        return "--clear" in args.split()
    # /config set, /personal purge and friends mutate; their read verbs do not.
    subs = _NL_DESTRUCTIVE_SUBS.get(cmd)
    if subs:
        first = args.strip().lower().split(" ", 1)[0].lstrip("-")
        return first in subs
    return False


def _nl_build_catalogue() -> str:
    """Compact list of commands for the planner system prompt — auto-derived
    from HANDLERS + DOCS so it stays in sync as commands are added.
    """
    lines: List[str] = []
    for name in sorted(HANDLERS.keys()):
        doc = DOCS.get(name)
        if not doc:
            continue
        summary = str(doc.get("summary", "")).split("\n")[0]
        lines.append(f"  /{name}: {summary}")
    return "\n".join(lines)


_PLAN_FENCE_RE = re.compile(r"```(?:json)?\s*(\[.*?\])\s*```", re.DOTALL)
_PLAN_BARE_RE  = re.compile(r"(\[.*\])", re.DOTALL)


def _nl_parse_plan(response_text: str) -> Optional[List[Dict[str, str]]]:
    """Extract the first JSON array from a (possibly fenced/prose-padded) reply."""
    candidate = None
    m = _PLAN_FENCE_RE.search(response_text)
    if m:
        candidate = m.group(1)
    if not candidate:
        m = _PLAN_BARE_RE.search(response_text)
        if m:
            candidate = m.group(1)
    if not candidate:
        return None
    try:
        parsed = json.loads(candidate)
    except ValueError:
        return None
    if not isinstance(parsed, list):
        return None
    out = []
    for item in parsed:
        if isinstance(item, dict) and "cmd" in item:
            out.append({
                "cmd": str(item["cmd"]).lstrip("/").strip(),
                "args": str(item.get("args", "")).strip(),
            })
    return out


def _nl_substitute_placeholders(args: str, session: "Session") -> str:
    """Replace planner placeholders like <stored> with session config values."""
    if "<stored>" in args:
        token = session.config.api_token or ""
        args = args.replace("<stored>", token)
    return args


def _nl_mock_plan(prompt: str) -> List[Dict[str, str]]:
    """Hardcoded mock plan so /ask works offline. Pattern-matches a few common
    intents — login, search, chat, datasources — and falls back to /help.
    """
    p = prompt.lower()
    plan: List[Dict[str, str]] = []
    m = re.search(r"([\w-]+\.glean\.com)", prompt)
    instance = m.group(1) if m else None
    if any(w in p for w in ("login", "log in", "sign in", "connect")):
        if instance:
            plan.append({"cmd": "login",
                         "args": f"--instance {instance} --token <stored>"})
    if "search" in p or "find " in p or "look up" in p:
        m = re.search(r'"([^"]+)"|\'([^\']+)\'', prompt)
        query = (m.group(1) or m.group(2)) if m else "quarterly planning"
        plan.append({"cmd": "search", "args": f'"{query}"'})
    if any(w in p for w in ("chat", "ask glean", "talk to")):
        # Extract a topic if the user said "chat about <X>" or similar
        m = re.search(r"chat (?:about|on|regarding) ([^,.]+)", prompt, re.IGNORECASE)
        topic = m.group(1).strip() if m else "the previous results"
        plan.append({"cmd": "chat", "args": f'"{topic}"'})
    if "datasource" in p:
        plan.append({"cmd": "datasources.list", "args": "--with-status"})
    if "status" in p and not plan:
        plan.append({"cmd": "status", "args": ""})
    if not plan:
        plan = [{"cmd": "help", "args": ""}]
    return plan


@register("ask")
def cmd_ask(s: Session, pos, flags):
    """Translate a natural-language request into Glean Code slash commands."""
    nl = " ".join(pos).strip()
    if not nl:
        ui.print_err('Usage: /ask "<natural-language-request>"  '
                     '(or just type ?<request>)')
        return

    # ---- get a plan ----
    # Both offline modes fall back to the local pattern-matcher. Local mode has
    # no model behind /chat — it resolves to the personal index — so asking
    # Glean to plan is not an option there any more than it is in mock mode.
    mode = s.config.effective_mode
    if mode in ("mock", "local"):
        plan = _nl_mock_plan(nl)
        ui.print_info(f"[{mode}] using canned plan; switch to live mode for the "
                      f"real Glean planner")
    else:
        if not s.config.is_live_ready:
            ui.print_err("Live mode requires an api_token and instance. Run /login first.")
            return
        catalogue = _nl_build_catalogue()
        prompt = (
            _PLANNER_SYSTEM_PROMPT.format(catalogue=catalogue)
            + "\nUser request: " + nl
        )
        print(ui.style("Asking Glean...", ui.C.GREY, ui.C.DIM))
        try:
            resp = s.client.chat(prompt, chat_id=None)
        except GleanError as e:
            ui.print_err(str(e))
            return
        response_text = "".join(
            f.get("text", "")
            for m in resp.get("messages", [])
            for f in m.get("fragments", [])
        )
        plan = _nl_parse_plan(response_text)
        if not plan:
            ui.print_err("Could not parse a command plan from Glean's reply.")
            print(ui.style("--- raw reply ---", ui.C.GREY))
            print(response_text)
            print(ui.style("-----------------", ui.C.GREY))
            return

    # ---- validate + render ----
    rendered = []
    has_destructive = False
    for i, step in enumerate(plan, 1):
        cmd = step["cmd"]
        args = _nl_substitute_placeholders(step["args"], s)
        valid = cmd in HANDLERS
        marker = ""
        if not valid:
            marker = ui.style(" [unknown — will be skipped]", ui.C.RED)
        elif _nl_is_destructive(cmd, args):
            has_destructive = True
            marker = ui.style(" [confirm]", ui.C.YELLOW)
        line = f"  {i}. /{cmd}" + (f" {args}" if args else "") + marker
        rendered.append((line, cmd, args, valid))

    print()
    print(ui.style("Plan:", ui.C.CYAN, ui.C.BOLD))
    for line, *_ in rendered:
        print(line)

    # ---- confirm only if any destructive step ----
    if has_destructive:
        try:
            confirm = input(ui.style("Run all? [y/N]: ", ui.C.YELLOW)).strip().lower()
        except (EOFError, KeyboardInterrupt):
            print()
            ui.print_info("Cancelled.")
            return
        if confirm not in ("y", "yes"):
            ui.print_info("Cancelled.")
            return

    # ---- execute ----
    for _, cmd, args, valid in rendered:
        if not valid:
            continue
        full = f"/{cmd}" + (f" {args}" if args else "")
        print()
        print(ui.style(f"› {full}", ui.C.GREY))
        dispatch(s, full)


# -------------------- dispatcher --------------------

# Commands --json leaves alone: they prompt for input (which redirected stdout
# would hide), drive a login, or are the planner, whose steps print their own.
_JSON_EXEMPT = frozenset({"ask", "login", "auth", "insights", "flow", "personal",
                          "scaffold", "exit", "quit", "clear"})


def dispatch(session: Session, line: str) -> bool:
    """Run one line. Returns False if the command reported an error.

    A handler signals failure by calling ui.print_err, so success is simply
    "no new errors" — which is what lets a piped run exit non-zero without
    every handler having to return a status.
    """
    line = line.strip()
    if not line:
        return True
    mark = ui.error_count()
    sanitized = _sanitize_for_history(line)
    session.command_history.append(sanitized)
    if session.history_file is not None:
        _history.append(sanitized, path=session.history_file)

    try:
        _dispatch(session, line)
    except FlagError as e:
        ui.print_err(str(e))
    return ui.error_count() == mark


def _dispatch(session: Session, line: str) -> None:
    # ?<text> = /ask shortcut
    if line.startswith("?"):
        rest = line[1:].strip()
        if not rest:
            ui.print_err('Usage: ?<natural-language-request>')
            return
        HANDLERS["ask"](session, [rest], {})
        return

    # bare text = /chat shortcut
    if not line.startswith("/"):
        _run(session, "chat", HANDLERS["chat"], [line], {})
        return

    try:
        tokens = shlex.split(line[1:])
    except ValueError as e:
        ui.print_err(f"Parse error: {e}")
        return
    if not tokens:
        return
    name, rest = tokens[0], tokens[1:]
    handler = HANDLERS.get(name)
    if not handler:
        ui.print_err(f"Unknown command: /{name}. Try /help.")
        return
    pos, flags = parse_args(rest)
    _run(session, name, handler, pos, flags)


def _run(session: Session, name: str, handler: Handler, pos, flags) -> None:
    """Call a handler, as rendered text or, with --json, as the raw response."""
    as_json = bool(flags.pop("json", False)) or session.config.output == "json"
    if not as_json or name in _JSON_EXEMPT:
        handler(session, pos, flags)
        return
    if name in ("chat", "agents.run"):
        # A stream renders as it arrives; JSON wants the merged whole instead.
        flags.pop("stream", None)

    client = session.client
    recorded: List[Any] = []
    previous = getattr(client, "recorded", None)
    client.recorded = recorded
    mark = ui.error_count()
    rendered = io.StringIO()
    try:
        with contextlib.redirect_stdout(rendered):
            handler(session, pos, flags)
    finally:
        client.recorded = previous

    errors = ui.errors_since(mark)
    if errors:
        # The message already went to stderr; stdout gets it as JSON too, so
        # a consumer parsing stdout sees the failure rather than nothing.
        print(json.dumps({"error": errors[-1]}, ensure_ascii=False))
    elif recorded:
        print(json.dumps(recorded[-1], indent=2, ensure_ascii=False))
    else:
        # No API call (/status, /help, ...): there is no response to print,
        # so the rendered output stands in for it.
        sys.stdout.write(rendered.getvalue())
