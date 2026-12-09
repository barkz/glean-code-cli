# CLAUDE.md

This file provides guidance to Claude Code (claude.ai/code) when working with code in this repository.

## What this is

Glean Code is a terminal-first REPL client for the Glean REST API (chat, search, agents, tools, insights, and the Indexing API), inspired by Claude Code. It is **Python stdlib-only with zero runtime dependencies** — the REPL targets Python 3.9+. The only exception is `glean_mcp.py`, which needs Python 3.10+ and the `mcp` package.

## Commands

```bash
# Run the REPL
python3 -m glean_code

# Install it (builds a stdlib-only zipapp; adds a macOS Spotlight app bundle)
python3 install.py           # --cli-only, --dev, --prefix, --verify, --uninstall

# Pipe commands (non-interactive; cli.py detects a non-tty stdin). No banner; exits 1 if any
# line failed. Add --json for the raw API response on stdout.
echo '/search "q2 plan" --json' | python3 -m glean_code

# Run the full test suite (1,298 tests, stdlib unittest — works with or without pytest)
python3 -m pytest tests/
python3 -m unittest discover tests/

# Run one test file / class / method
python3 -m pytest tests/test_commands.py
python3 -m unittest tests.test_commands.TestParseArgs
python3 -m unittest tests.test_commands.TestParseArgs.test_flag_with_value
```

There is no build step, no `pip install`, no linter config, and no `pyproject.toml`/`setup.py`. Tests use only the stdlib (`unittest`, `unittest.mock`) and make no network calls.

`tools/refresh_spec_manifest.py` is the single exception: it fetches Glean's OpenAPI
specs and needs PyYAML. It is tooling only — never imported by the package or the
tests — so the zero-dependency guarantee still holds. The scheduled `spec-drift`
workflow runs it with `--check` weekly.

`install.py` is the only thing that produces an artifact: it stages the package in a temp
directory and emits a zipapp, so nothing is ever built inside the repo. On macOS set
`PYTHONPYCACHEPREFIX=~/.cache/python` to keep `__pycache__` out of the working tree —
Spotlight indexes stray `.pyc` files and they hijack Cmd+Space searches for "glean".

## Mock vs. live vs. local mode (central design idea)

Every command works **offline by default**. `Config.effective_mode` resolves `auto` to `live` only when a token + instance are present, otherwise `mock`; `live`, `mock` and `local` are taken at their word. The single chokepoint is in [glean_code/client.py](glean_code/client.py): `_post` / `_indexing_post` check `effective_mode` and return `_mock_response(path, body)` / `_mock_indexing_response(path, body)` / `_local_response(path, body)` instead of hitting the network. This means **mock and local responses are keyed by REST path**, and every new endpoint needs a matching mock shape or it won't work offline (and tests, which run in mock mode, will fail).

`local` mode is narrower on purpose: it answers only `/search`, `/chat`, `/autocomplete` and `/getdocuments` from the personal index, and raises a `GleanError` naming its coverage for anything else. Do **not** add a stub shape for an endpoint a folder of files cannot honestly answer — a plausible-looking stub is exactly what an agent cannot detect. The valid modes live in `config.MODES`.

Mock content is fictional and local content is real-but-narrow, and both carry a banner for the same reason: a consumer cannot tell which index answered. `mock_corpus` has `MOCK_BANNER`; `personal` has `LOCAL_BANNER`, surfaced from the `localIndex` marker on a response so `_render_search` shows it for every caller. Preserve both when touching those paths.

## Architecture

The flow is: `cli.py` (REPL loop) → `dispatch()` → a registered handler → a `GleanClient` method → `_post`/`_indexing_post` (live HTTP or mock).

- **[glean_code/cli.py](glean_code/cli.py)** — REPL loop, banner, status bar, readline setup. Wraps `dispatch` so an exception never crashes the REPL.
- **[glean_code/commands.py](glean_code/commands.py)** — the bulk of the code (~3900 lines). Command parser, the `HANDLERS` registry, every `cmd_*` handler, the natural-language planner, and `dispatch`. See "Adding a command" below.
- **[glean_code/client.py](glean_code/client.py)** — `GleanClient` plus all mock responses. Each API method is a thin wrapper around `self._post(path, body)`, `self._post_stream(path, body)` (NDJSON for `/chat`, SSE for `/agents/runs/stream`; mock mode yields the same shapes in chunks via `_mock_stream`) or `self._indexing_post(path, body)`; to retarget a REST path for a different tenant, edit it here (one line per method). All live HTTP goes through `_open`, which applies `config.timeout` and retries 429/503 always and 502/504 only for idempotent requests (`_is_idempotent`).
- **[glean_code/config.py](glean_code/config.py)** — `Config` dataclass, persisted to `~/.gleancode/config.json` (chmod `0o600`). Computes `effective_base_url`, `effective_indexing_base_url`, `effective_*_token`, and `effective_mode`.
- **[glean_code/history.py](glean_code/history.py)** — persistent command history (`~/.gleancode/history`, `0600`). Only the REPL sets `Session.history_file`, so tests never write to `~`.
- **[glean_code/mock_generate.py](glean_code/mock_generate.py)** — `/generate-mock-data`: deterministic fictional corpora per source type, in the format `mock_corpus` loads.
- **[glean_code/help_docs.py](glean_code/help_docs.py)** — the `DOCS` dict. Drives `/help <command>`, the NL planner's command catalogue, and the generated [docs/COMMANDS.md](docs/COMMANDS.md). A command with no `DOCS` entry is invisible to `/help` and to the planner.
- **[glean_code/personal.py](glean_code/personal.py)** — Glean Personal: the local content index. SQLite schema + `connect`/`_migrate` (mirroring flow.py), chunking, incremental indexing, FTS5 search with a no-FTS5 fallback, the phrase graph, and the Client-API response adapters that `_local_response` calls. See [docs/PERSONAL.md](docs/PERSONAL.md).
- **[glean_code/extract.py](glean_code/extract.py)** — text extraction per file type. Office formats (`.docx`/`.xlsx`/`.pptx`) are ZIP+XML, read with `zipfile` + `xml.etree`; `INCLUDE_PATTERNS` is derived from `SUPPORTED_EXTS` so the walker's globs cannot drift from what the extractor handles. PDF and legacy binary formats are deliberately out of scope.
- **[glean_code/_indexing_walk.py](glean_code/_indexing_walk.py)** — the `--path` file-walking helpers (`path_to_id`, `walk_files`, `file_to_document`, ...) that synthesize Indexing API request bodies from local `.txt/.md/.html/.json` files.
- **[glean_code/completion.py](glean_code/completion.py)** — readline tab completion (Tab/Shift+Tab cycling).
- **[glean_code/ui.py](glean_code/ui.py)** — ANSI color/box/status-bar rendering. All terminal output goes through here.
- **[glean_code/scaffold.py](glean_code/scaffold.py)** — `/scaffold` templates that emit standalone stdlib-only starter scripts.
- **[glean_mcp.py](glean_mcp.py)** — standalone MCP server (search/chat/list_agents/run_agent). Reuses `~/.gleancode/config.json`. Separate from the REPL; the only file requiring the `mcp` package.

### Dispatch rules (`dispatch` in commands.py)

- `?<text>` → `/ask` (natural-language planner shorthand)
- bare text with no leading `/` → `/chat`
- `/<cmd> ...` → looked up in `HANDLERS`; args parsed by `parse_args` into `(positional, flags)` where `--flag value` → `{flag: value}` and a bare `--flag` → `{flag: True}`. Flags in `BOOLEAN_FLAGS` never consume a value; add a new switch there.
- `dispatch` returns `False` when the command reported an error. Handlers signal failure only by calling `ui.print_err` (which writes to stderr and is counted), so no handler returns a status. A piped run exits 1 if any line failed.
- `--json` (or `config.output == "json"`) is handled in `_run`: stdout is captured, `client.recorded` collects every response, and the last one is printed raw. Commands that prompt for input belong in `_JSON_EXEMPT`.
- Read numeric flags with `_num_flag(flags, "name", default=..., minimum=...)`, not `int(flags.get(...))`. It raises `FlagError`, which `register`'s wrapper reports as a usage error.

### Two API surfaces, two tokens

Client API (`/rest/api/v1`, `api_token`) and Indexing API (`/api/index/v1`, `indexing_token`) are distinct — a Client token cannot reach indexing endpoints. They have separate headers, base URLs, and mock dispatchers in the client. Indexing write commands take their request body via `--from-file <json>` (or `--path` for documents).

### Natural-language planner (`/ask`, `?`)

`cmd_ask` builds a command catalogue from `HANDLERS` + `DOCS` (auto-syncs as commands are added), sends it to Glean's `/chat`, parses a JSON command array out of the reply, validates each step against `HANDLERS`, and dispatches them. Destructive steps trigger a single `Run all? [y/N]` gate — from `_NL_DESTRUCTIVE` by command name, or `_NL_DESTRUCTIVE_SUBS` for commands whose verb is positional (`/config set`, `/personal purge`, `/flow purge`). In **mock and local** modes it uses `_nl_mock_plan` (local pattern-matching) instead of calling Glean: local mode resolves `/chat` to the personal index, which has no model to plan with.

## Conventions when changing code

**Adding a command** touches several places in lockstep:
1. Write `cmd_<name>` in commands.py decorated with `@register("dotted.name")`.
2. Add a `GleanClient` method in client.py (a wrapper around `_post`/`_indexing_post`).
3. Add a mock response branch in `_mock_response` / `_mock_indexing_response` — required for offline use and tests.
4. Add a `DOCS` entry in help_docs.py (summary, usage, params, examples, endpoint) or the command is hidden from `/help` and the planner.
5. If it writes/deletes/changes auth, add the dotted name to `_NL_DESTRUCTIVE` in commands.py. A command that takes its verb positionally (`/config set`, `/personal purge`, `/flow purge`) goes in `_NL_DESTRUCTIVE_SUBS` instead, keyed by command name with the mutating sub-verbs.
6. Add tests (mock-mode handler test + client/mock test). Reuse the `_mock_session()` helper pattern in the test files.
7. Confirm the path exists in the spec. `tests/test_spec_conformance.py` asserts every REST path and method in `client.py` appears in `tests/spec_manifest.json`, which is generated from Glean's published OpenAPI specs by `tools/refresh_spec_manifest.py`. If the test fails, the endpoint is not in the spec — check the path before assuming the manifest is stale. Twelve calls once drifted precisely because mock responses are keyed on the same path strings the live client posts to, so a wrong path was wrong consistently and the suite stayed green.

**Token safety** — never let real secrets reach disk or the history buffer. Profiles (`config.profiles`) hold tokens too, so anything that displays config goes through `Config.to_display_dict()` / `mask_token`. OAuth tokens record their issuing `instance` and `AuthManager` withholds them from any other instance. Secure refs (`token.secure.client` / `token.secure.indexing`) are stored verbatim and resolved from `$GLEAN_CLIENT_TOKEN` / `$GLEAN_INDEXING_TOKEN` at request time via `resolve_secure`. `_sanitize_for_history` masks `--token`/`--indexing-token` values and `/config set <token-key>` values before they enter `command_history`. `_display_token` masks literals to `***1234`. Preserve all of this when adding any command that handles a token.

## Versioning

`__version__` in [glean_code/__init__.py](glean_code/__init__.py) is `0.2.<PR>` — the
patch component is the pull request number, so a build maps to exactly one PR. Bump it
inside the PR once the number exists:

```bash
python3 tools/set_version.py          # infers the number from the open PR via gh
python3 tools/set_version.py 41       # or set it explicitly
```

The `version` job in `release.yml` fails a PR whose `__version__` does not match its
number.

Tags are the release marker, separate from the per-PR build identity. Pushing
`v<version>` runs the `publish` job, which refuses a tag that disagrees with
`__version__`, builds the zipapp and creates a GitHub Release with it attached:

```bash
git tag -a v0.2.41 -m "Glean Code v0.2.41" && git push origin v0.2.41
``` `client.USER_AGENT` and the auth/doctor User-Agents all derive from
`__version__`, and a test asserts no string in `glean_code/` hardcodes a version —
they were `"glean-code/0.1"` for 38 PRs and went stale immediately.

## Docs

`docs/COMMANDS.md` (full per-command reference, mirrors `/help`), `docs/NATURAL_LANGUAGE.md` (planner design), `docs/PERSONAL.md` (the local index), and `docs/TESTING.md` (test-suite notes) supplement the README. Keep `docs/COMMANDS.md` and the `DOCS` dict consistent when changing command behavior.
