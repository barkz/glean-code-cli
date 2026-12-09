# Changelog

All notable changes to Glean Code are documented here. The format follows
[Keep a Changelog](https://keepachangelog.com/en/1.1.0/), with entries grouped by date.

**Versioning.** `__version__` is `0.2.<PR>`, where the patch component is the number
of the pull request that introduced the change — so any build traces straight back to
one PR and its diff. The number only exists once a PR is open, so the bump happens
inside the PR (`python3 tools/set_version.py`) and the `version` job in
`release.yml` fails the PR if the two disagree. Every User-Agent string derives from
`__version__`; nothing else hardcodes it.

For what Glean Code is and how to run it, see the [README](README.md).

## Unreleased

### Added

- **`--json` on every command**, and `/config set output json` to make it the default. Prints
  the command's raw API response and nothing else. Errors go to stderr and also to stdout as
  `{"error": ...}`. Commands with no API call print their usual text.
- **Exit codes for piped runs.** Every line runs, then the process exits `1` if any line
  failed. Piped runs print no banner, and errors go to stderr, so stdout holds only
  results.
- **Streaming that works.** `/chat --stream` and `/agents.run --stream` print text as it
  arrives. Before this, `--stream` failed in live mode: `/chat` streams newline-delimited
  JSON and `/agents/runs/stream` streams server-sent events, and both were parsed as a
  single JSON document. Mock mode streams the same shapes in chunks.
- **Retries and a configurable timeout.** `timeout` (default 60s) and `max_retries`
  (default 3) config keys. `429` and `503` are retried with jittered exponential backoff
  and `Retry-After` is honoured; `502` and `504` are retried only for requests that are safe
  to repeat. A response that isn't JSON is now a clear error instead of a traceback.
- **`/more` and `/search --cursor`** page through results using the API's `cursor` and
  `hasMoreResults`. Mock mode pages through the whole ranked corpus.
- **`/chats`**: list saved chats (`/listchats`), read one, or `resume` it so the next
  message continues it (`/getchat`).
- **`/profile`**: save, switch between and delete named tenant connections. The status bar
  and window title show the active profile.
- **Persistent history.** Interactive commands are saved to `~/.gleancode/history` (`0600`,
  last 1,000, tokens masked) and loaded into `/history` and the up arrow. Readline's own
  copy of a line is replaced with the masked version. `/history --clear` deletes it.
- **`/generate-mock-data --type <source>[,...]`** writes a deterministic fictional corpus
  for any of ten source types (adding `outlook`, `gmail`, `sharepoint`, `notion` and
  `salesforce`). `--use` switches mock mode to it. `--type` tab-completes.
- **Four MCP tools:** `read_document`, `get_person`, `list_tools` and `call_tool`. Agents
  could find documents but not read them.

- **Glean Personal (`/personal`)** — a portable local content index. `/personal index
  <folder>` walks a directory and indexes it into `~/.gleancode/personal.db` (`0600`):
  `.txt`, `.md`, `.markdown`, `.html`, `.json`, plus `.docx`, `.xlsx` and `.pptx`, which are
  ZIP archives of XML and so are readable with `zipfile` + `xml.etree` at zero dependency
  cost. Text is chunked on headings and paragraph boundaries (overlapping only where a cut
  falls inside a paragraph), stored in SQLite FTS5, and ranked with `bm25()` weighted
  title > heading > body. Re-indexing is incremental on a SHA-256 content hash, and removes
  documents that have left the disk or fallen outside the filters. A phrase graph
  (`/personal link`, `/personal related`) connects documents that discuss the same things
  and stores the shared phrases as evidence, keeping each document's strongest `--top-k`
  neighbours (default 10) so a large folder yields a navigable graph rather than tens of
  thousands of near-threshold links. An FTS5 capability probe at connect time falls
  back to a plain table and a Python scorer, so an interpreter without FTS5 degrades in
  ranking quality rather than failing. No server, no daemon, no network, no credentials.
  How-to guide: [docs/LOCAL_INDEXING.md](docs/LOCAL_INDEXING.md); reference and design
  notes: [docs/PERSONAL.md](docs/PERSONAL.md).
- **`/personal search --explain`** — ranking evidence per result: the section that matched,
  how many of the document's passages matched, which query terms hit and which missed, the
  raw bm25 score with a bar relative to the top hit, and whether results are tied. Terms are
  ORed, so "matched one of three terms" is usually the whole explanation for a surprising
  hit. Scores are never shown as a percentage: bm25 is corpus-relative — the same code scores
  25.41 on one index and 3.5e-06 on another — so a "98% relevant" figure would manufacture a
  confidence that was never computed, and would render a genuine tie as "100%, 100%, 98%".
  The flag is `/personal search` only; plain `/search` in local mode stays byte-compatible
  with the Client API shape.
- **`local` mode** — a fourth value for `mode`, alongside `auto`, `live` and `mock`.
  `/mode local` routes `/search`, `/chat`, `/autocomplete` and `/getdocuments` through the
  personal index, using the Client API's own response shapes so every existing renderer
  draws them unchanged. Endpoints with no local counterpart raise an error naming what
  local mode does cover, rather than returning a plausible-looking stub. Unlike `auto`,
  `local` is never resolved away by the presence of credentials.
- **Four MCP tools for the local index** — `local_search`, `local_fetch`, `local_sources`
  and `local_related` in `glean_mcp.py`. They need no token, never touch the network, and
  are unaffected by `GLEAN_MOCK`. Every response carries a `[LOCAL INDEX]` banner: the
  content is real but its scope is only the folders the user indexed, and an agent cannot
  otherwise tell which index answered.
### Fixed

- `/agents.run` read an `output` key that the API does not return, so a live run printed
  raw JSON. It now reads the spec's `messages[].content[].text`, and the mock returns that
  shape too (`AgentRunWaitResponse`).
- Switch flags swallowed the next word: `/chat --new what changed?` sent only "changed?".
  Flags in `BOOLEAN_FLAGS` no longer take a value.
- A bad numeric flag (`--limit abc`) crashed with "Unhandled error", and a bare `--limit`
  was read as `1`. Both are now usage errors.
- `/config get api_token` printed a literal token in full. It is now masked like
  `/config list`.
- An OAuth access token was sent to whichever instance was configured. Tokens now record
  the instance that issued them and are never sent to another one, which matters once
  `/profile` makes switching tenants a single command.
- `Config.history` was saved to `config.json` but never read or written. Removed; old
  files that still have it load normally.

Eight defects found by reviewing the Glean Personal branch before merge, each
verified by running the code rather than reading it:

- `/autocomplete` in local mode printed "(no suggestions)" despite real matches:
  the response used a `text` key where the Client API, the mock and
  `cmd_autocomplete` all read `suggestion`. The test asserted the wrong key too.
- `/getdocuments` in local mode returned a map where the Client API returns a
  list, so `flow.enrich` iterated dict keys and silently enriched nothing.
- `fetch(..., max_chars=N)` returned an empty body whenever the first chunk alone
  exceeded `N` — the common case for a small budget. It now cuts inside the chunk.
- Query terms were matched with an ASCII-only pattern, so non-English content was
  indexed but unreachable: "München" tokenized to "nchen" and CJK text to nothing.
  Now Unicode-aware, matching FTS5's `unicode61` tokenizer.
- `doc_id` was unique only per source, yet it is the id handed to users and agents
  and resolved without one. Two folders defaulting to the same label both minted
  `docs-readme`, and every lookup returned whichever came first. Now unique across
  sources.
- Worksheet names were keyed by position in `workbook.xml`, which is unrelated to
  the `sheetN.xml` number — a reordered workbook paired every name with the wrong
  sheet, and those names carry bm25 weight. Sheet names and slide order now resolve
  through each part's relationships; `slideN.xml` is creation order, not display
  order, so a moved slide was cited under the wrong number.
- The no-FTS5 fallback lost recall three ways at once: a candidate window sized
  for FTS5 (200 rows) capped a path that cannot rank in SQL, the prefilter matched
  only the longest query term so documents matching any other term were excluded
  outright, and the scorer weighted every term equally so a word in 130 documents
  tied with the one rare word that distinguished a hit. All three fixed.

- **Visual Studio Code extension** — a native extension bringing the full REPL (slash
  commands, status bar, mock/live switching, secure-token storage) into the editor
  sidebar. In progress.

## 2026-08-18

### Added

- **Flow mapper (`/flow`)** — a local capture layer that records the investigations you run,
  enriches their citations with real document text, and finds the connections between them.
  Chat turns group by the `chatId` the API returns, so threading is exact rather than inferred.
  Linking runs in three tiers — shared ticket identifiers, shared phrases anchored on document
  titles, and cross-session links through a shared or linked document — and every link stores
  the evidence for it. `/flow timeline` renders a self-contained HTML timeline with no external
  references. Data lives in `~/.gleancode/flow.db` (`0600`), partitioned by instance, mode, and
  `act_as` so fictional corpus rows can never link to real tenant content. Capture defaults to
  **mock only**; recording live data is opt-in via `flow_capture`, because a local cache has no
  permission model. Full guide: [docs/FLOW_MAPPER.md](docs/FLOW_MAPPER.md).
- **`/flow show` draws a rail.** Sessions are nodes on a vertical spine in the order they
  happened; a connection branches off it on a yellow `├──◆`, stacking the two documents that
  bridge around a `↓` with the evidence that earned the link. Each cited document is tagged with
  its datasource in a consistent colour. Colour is decoration only — piped or under `NO_COLOR`
  the glyphs still carry the structure — and no line exceeds the terminal width at any size.
  `--docs <n>` sets how many documents are listed per session before the rest are counted.
- **`/flow show` orders by what tells you something.** Connections are ranked by kind before
  score, because a `shared-citation` link scores `1.00` and says only "you ran this twice"
  while the `linked-document` link that found something scores lower — re-running one
  investigation used to bury the discovery under a wall of `1.00`s. Documents a thread kept
  returning to lead; the rest hold citation order, since sorting by rank interleaves the turns
  (every turn's citations restart at rank 0). `--links <n>` caps connections per session.
- **Per-datasource colours** — `ui.DATASOURCE_COLOURS` and `ui.datasource_colour()`, so one
  source looks the same wherever it appears. Unknown datasources fall back to grey rather than
  being assigned a colour, which would let an unfamiliar source impersonate a familiar one.
- **`width` on `ui.rule()`** — so a block that caps its own columns can draw rules that match.
- **Three more MCP tools** — `get_flow`, `get_flow_summary`, and `get_flow_collapsed` expose the
  captured graph to an agent, with the same `[MOCK MODE]` banner and partition rules.
- **`flow_capture` config key** — `mock` (default), `on`, or `off`.
- **`/mcp`** — inspect, configure, and run the bundled MCP server without leaving the REPL.
  `/mcp status` reports the installed `mcp` version, whether it can actually run the server,
  and any running instance's pid, URL, uptime, and mode. `/mcp config [client]` prints the
  paste-ready JSON for Claude Code, Claude Desktop, or Cursor. `/mcp start` runs the server
  detached over HTTP and `/mcp stop` terminates it. Documented in
  [docs/COMMANDS.md](docs/COMMANDS.md) and [docs/MCP.md](docs/MCP.md).
- **`--name` on `/mcp config`** — the emitted block keys the server as `glean` by default,
  the same name Glean's own hosted MCP server would use. `--name glean-cli` keeps both
  registered; the default form warns that pasting replaces an existing entry.
- **Transport flags on `glean_mcp.py`** — `--transport stdio|sse|streamable-http`, `--host`,
  and `--port`. stdio remains the default and is what MCP clients spawn; the HTTP transports
  exist so the server can run detached, since a stdio server started from the REPL would have
  no client on the other end of its pipes.
- **`SUPPORT.md`** — best-effort support expectations, triage order, and what makes a bug
  report actionable. Surfaced by GitHub in the new-issue chooser.

### Changed

- **The macOS app bundle is now `Glean Code.app`**, not `Glean.app` — the latter is Glean's
  own desktop client (`com.glean.desktop`). The installer reads `CFBundleIdentifier` before
  writing and refuses a bundle it did not create; `--uninstall` skips one for the same reason.
  A pre-existing `Glean.app` that we own is replaced on the next install.
- **CI workflow renamed** from `tests.yml` to `release.yml`, and it now publishes the built
  zipapp as a downloadable workflow artifact.

### Changed

- **`session_links` records both ends of a link** (`to_doc`), and `get_flow_summary` returns the
  structured parts — document titles, the shared evidence, and each end's session id — instead
  of only a sentence built for a human. Schema version 2; `connect()` migrates an existing
  database by adding the column, since `CREATE TABLE IF NOT EXISTS` never reaches one.

### Fixed

- **Mock `/getdocuments` returned no document content.** Real `/getdocuments` returns a body; the mock returned metadata only, which left anything downstream of a citation with nothing to read. It now returns the corpus document's text.
- **`pip install "mcp[cli]"` broke fresh installs.** The MCP SDK's 2.0.0 release renamed
  `FastMCP` to `MCPServer` and removed the `mcp.server.fastmcp` module `glean_mcp.py` imports,
  so an unpinned install resolved to 2.x and failed on import. Install instructions now pin
  `mcp[cli]>=1,<2`, and the import guard distinguishes "not installed" from "installed but
  incompatible" instead of advising a reinstall of the version that just broke.
- **`--uninstall` could delete a user's Glean Desktop installation** — it called `rmtree` on
  the app path with no ownership check.

## 2026-08-14

### Added

- **Mock mode for the MCP server** — `GLEAN_MOCK=1` on the server entry serves the mock
  corpus instead of your tenant, so an agent's tool loop can be wired up and tested before
  a token exists. Accepted values: `1`, `true`, `yes`, `on`.
- **Mock corpus** — seventy interlinked documents belonging to one fictional company,
  spread evenly across five faux datasources (`gdrive`, `confluence`, `jira`, `github`,
  `slack` — fourteen each). Every mock endpoint reads from the same corpus, so a URL from
  `/search` resolves in `/docs.get`, `/summarize`, and `/chat` citations. Search is ranked
  against title, tags, body, and container rather than templated.
- **Bring-your-own corpus** — `mock_corpus_path` config key and `GLEAN_MOCK_CORPUS`
  environment variable point mock mode at a custom JSON file. Documented in
  [docs/MOCK_CORPUS.md](docs/MOCK_CORPUS.md).
- Quarter and fiscal-year placeholders (`{Q+1}`, `Q4 FY26`) computed at request time so the
  corpus never reads as stale.

### Changed

- MCP mock responses are prefixed with an explicit fabricated-data banner, repeated in each
  tool's description so it reaches the model before it calls anything.
- The MCP server ignores `mode` in `~/.gleancode/config.json` entirely, including `auto` —
  mock mode is opt-in and never inherited, so an expiring token cannot silently flip an
  agent onto fake data.

### Fixed

- `.gitignore` now covers common secret-file patterns and `__pycache__`.

## 2026-06-19

### Added

- **Browser SSO** — `/auth login` runs OAuth 2.1 authorization code + PKCE against your
  Glean instance, the same SSO path as the web app. Access tokens are stored in
  `~/.gleancode/auth.json` and used automatically by API calls via `effective_api_token`.
  Indexing continues to use a Glean-issued indexing token. See
  [docs/SSO_OAUTH.md](docs/SSO_OAUTH.md).
- `glean_code/auth/` package: `oauth`, `pkce`, `callback_server`, `token_store`, `manager`.

## 2026-06-04

### Added

- **Custom Metadata API** — `/metadata.set-schema`, `/metadata.get-schema`,
  `/metadata.delete-schema`, `/metadata.attach`, and `/metadata.detach` for enriching
  already-indexed documents without re-uploading them. Supports `TEXT`, `PICKLIST`,
  `TEXTLIST`, and `MULTIPICKLIST` key types, inline `--keys`/`--values` or `--from-file`,
  and `--dry-run`. All five work in mock mode. See [docs/METADATA.md](docs/METADATA.md).

## 2026-05-14

### Added

- **Natural-language planner** — `?<request>` and `/ask "..."` build a catalogue of every
  registered command, send it to Glean Assistant with your request, validate each returned
  step against the live command set, and dispatch the plan. Destructive steps are gated
  behind a single `Run all? [y/N]` confirm. Works offline via local pattern-matching.
  Tokens never leave the local process — the planner sees only the placeholder `<stored>`.
  See [docs/NATURAL_LANGUAGE.md](docs/NATURAL_LANGUAGE.md).

## 2026-05-11

### Added

- **Indexing from local files** — `--path <file-or-dir>` on `/index.document` and
  `/index.bulk-documents` walks a file or folder and synthesizes the request body.
  Supports `.txt`, `.md`, `.markdown`, `.html`, `.htm`, `.json`, with `--include`/`--exclude`
  globs, `--public`/`--acl-from-file` permissions, `--max-bytes`, `--id-prefix`,
  `--view-url-prefix`, and `--dry-run`. Path-derived ids are stable across re-runs
  (`team/onboarding.md` → `team-onboarding`).

## 2026-05-07

### Added

- **Indexing API coverage** — 32 of the 37 documented endpoints exposed as commands across
  four tiers: read/debug, single-record write, bulk/paged upload, and process-all.
- **Debug toolkit** — `/debug.document`, `/debug.documents`, `/debug.user`, and
  `/documents.access` answer "is this doc uploaded?", "why can't user X see doc Y?", and
  "what groups did we upload for this user?" without leaving the REPL.
- **Observability counters** — `/datasources.config`, `/documents.count`,
  `/documents.status`, and `/users.count` for health checks on any custom datasource.
- **Bulk and process-all commands** — `/index.bulk-documents|users|groups|memberships`,
  `/people.bulk-employees|teams`, `/shortcuts.bulk-index`, `/shortcuts.upload`,
  `/index.process-all-*`, and `/people.process-all-employees-teams`.
- **Secure token storage** — `token.secure.client` and `token.secure.indexing` references
  are stored in config verbatim and resolved from `$GLEAN_CLIENT_TOKEN` /
  `$GLEAN_INDEXING_TOKEN` at request time. Literal tokens are masked to `***1234` on
  display and stripped from the history buffer. See
  [docs/SECURE_TOKENS.md](docs/SECURE_TOKENS.md).
- MIT license.

### Changed

- All indexing write commands take their request body via `--from-file <json>` so payloads
  stay auditable.
- Every indexing command works in mock mode with any non-empty indexing token.

## 2026-05-06

### Added

- **Insights** — `/insights` with `--assistant`, `--agents`, `--all`, and `--no-per-user`
  flags, plus `--export <file>` to dump all returned metrics to a flat CSV. See
  [docs/INSIGHTS.md](docs/INSIGHTS.md).
- **Client API command surface** — shortcuts (Go Links), answers, summarize, verification,
  messages, activity, announcements, collections, and pins.
- **MCP server** (`glean_mcp.py`) exposing `search`, `chat`, `list_agents`, and `run_agent`
  as native tools for Claude Code, Claude Desktop, and Cursor. Requires Python 3.10+ and
  the `mcp` package; the REPL itself stays Python 3.9+ and stdlib-only. See
  [docs/MCP.md](docs/MCP.md).
- **Tab completion** that cycles through matches — Tab steps forward, Shift+Tab steps back.
- **Powerline-style status bar** showing mode, connected instance, auth state, and active
  chat thread.
- **Test suite** — stdlib `unittest` only, no mocking frameworks and no network calls.
- Per-command in-terminal documentation via `/help <command>`.

## 2026-05-04

### Added

- Initial release — terminal-first REPL client for the Glean Client REST API, Python
  stdlib-only with zero runtime dependencies.
- `/chat`, `/search`, agents, tools, docs, people, and datasource commands.
- `/scaffold chat|search|agent` to generate self-contained stdlib-only starter projects.
- Mock mode by default; live mode the moment credentials are configured.
- Config at `~/.gleancode/config.json`, written with `0o600` permissions.
