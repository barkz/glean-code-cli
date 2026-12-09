# Command Reference

Detailed reference for every slash command in Glean Code. Looking for a quick overview? See the [command index](COMMAND_INDEX.md).

## Output, exit status and scripting

These apply to every command.

- **`--json`** prints the command's raw API response and nothing else, ready for `jq`. A
  command that makes no API call (`/status`, `/help`) prints its usual text instead. With
  `--json`, `--stream` is ignored and the whole response is printed at once. `/ask`,
  `/login`, `/auth`, `/insights`, `/flow` and `/personal` ignore `--json`, because they ask
  for input or print their own steps. `/config set output json` makes JSON the default.
- **Errors go to stderr.** With `--json`, an error is also printed to stdout as
  `{"error": "<message>"}`, so a program reading stdout still sees the failure.
- **Exit status.** When commands are piped in, Glean Code runs every line, then exits `1`
  if any of them failed and `0` otherwise. It prints no banner, so stdout holds only
  command output.
- **Switch flags** (`--new`, `--stream`, `--json`, `--dry-run`, ...) never take a value, so
  `/chat --new what changed?` sends the whole question.
- **Numeric flags** are checked: `--limit abc` or a bare `--limit` is a usage error.

```bash
echo '/search "q2 plan" --json' | python3 -m glean_code | jq '.results[].title'
printf '/search incident\n/bogus\n' | python3 -m glean_code; echo "exit $?"   # exit 1
```

Commands marked **Mock mode** below read from the built-in fake corpus when no credentials are configured — seventy interlinked documents spread evenly across five faux datasources (`gdrive`, `confluence`, `jira`, `github`, `slack` — 14 each). Full inventory and the people roster: [Mock Corpus](MOCK_CORPUS.md).


#### /help

Show help for a specific command, or list every available command grouped by category.

```text
/help [command]
```

| Parameter | Description |
| --- | --- |
| `command` | Optional. Command name without the leading `/`. Omit to list all commands. |

```text
/help
/help search
/help agents.run
```

**Output** — Without an argument: a grouped list of all commands with one-line summaries. With a command name: usage signature, parameter table, examples, and the underlying REST endpoint.

**Endpoint** — `(local)`

---

#### /status

Show the current connection state, active mode, configured instance, and any impersonation in effect.

```text
/status
```

```text
/status
```

**Output** — A summary box showing: mode (`live` / `mock` / `auto`), instance host, token presence, `act-as` email if set, and the active chat thread id.

**Endpoint** — `(local)`

---

#### /doctor

Run a full health check: validates config, tests DNS resolution, TCP connectivity, and performs a live auth probe against the search endpoint.

```text
/doctor
```

```text
/doctor
```

**Output** — A line per check (`config`, `url shape`, `dns`, `tcp`, `auth probe`) with a pass/fail status and detail message. Useful for diagnosing connectivity or token problems.

**Endpoint** — `(local checks + POST /rest/api/v1/search probe)`

---

#### /login

Sign in to Glean with browser OAuth, or store an API token. OAuth uses Authorization Code + PKCE and Dynamic Client Registration when no static client ID is configured.

```text
/login <hostname-or-instance-id> [--client-id <id>] [--port <n>] [--no-browser] [--act-as <email>]
```

| Parameter | Description |
| --- | --- |
| `hostname-or-instance-id` | A backend hostname such as `acme-be.glean.com`, or an instance ID such as `acme`. IDs map to `<id>-be.glean.com`. |
| `--instance` | Alternative named form of the hostname or instance ID. |
| `--client-id` | Optional static OAuth client ID. DCR is used when omitted. |
| `--port` | Optional fixed localhost callback port for redirect-URI allowlisting. |
| `--no-browser` | Print the OAuth authorize URL instead of opening a browser. |
| `--token` | Legacy API-token login. Supplying it skips OAuth. |
| `--act-as` | Optional. Email address to impersonate via `X-Glean-ActAs`. |

```text
/login acme
/login acme-be.glean.com
/login --instance acme-be.glean.com --no-browser
/login --instance acme-be.glean.com --token glean_tok_xxx
```

**Output** — OAuth opens the browser and waits for the localhost callback, then stores OAuth tokens in `~/.gleancode/auth.json`. Token login stores the API token in `~/.gleancode/config.json`.

**Endpoint** — `(local, OAuth Authorization Code + PKCE or Authorization header)`

---

#### /logout

Clear stored credentials and revert to mock mode.

```text
/logout
```

```text
/logout
```

**Output** — Confirms credentials removed.

**Mock mode** — This is what `/logout` reverts *to*: with no token, searches answer from the [mock corpus](MOCK_CORPUS.md). It clears both API-token and OAuth credentials.

**Endpoint** — `(local)`

---

#### /open

Open the configured Glean instance in the default web browser. Strips the `-be` suffix from the instance host, so `acme-be.glean.com` opens `https://acme.glean.com`.

```text
/open [path] [--path <path>] [--print]
```

| Parameter | Description |
| --- | --- |
| `path` | Optional path to append, positionally. e.g. `search` or `/docs/123`. A leading `/` is added if missing. |
| `--path` | Same as the positional path. Either form works. |
| `--print` | Print the URL instead of launching a browser. Useful over SSH. `--dry-run` does the same. |

```text
/open
/open search
/open /docs/123
/open --print
```

**Output** — The URL being opened, then the browser launch. With `--print`: just the URL. Errors if no `instance` is configured.

**Endpoint** — `(local)`

---

#### /config

View or update individual configuration keys. Changes are persisted to `~/.gleancode/config.json`.

```text
/config [get <key> | set <key> <value> | list]
```

| Subcommand | Description |
| --- | --- |
| `list` | Print the full config as key/value pairs. Literal tokens are masked, including inside saved profiles. |
| `get <key>` | Print the value of a single key. Literal tokens are masked. |
| `set <key> <value>` | Update a key. See the Config keys section for valid keys and values. |

```text
/config list
/config get mode
/config set mode live
/config set default_page_size 20
/config set indexing_token glean_idx_xxx
/config set mock_corpus_path ~/demo-corpus.json
/config set output json
/config set timeout 120
/config set max_retries 5
```

`timeout` is the number of seconds to wait for each HTTP request (default `60`).
`max_retries` is how many times to retry a `429`, `502`, `503` or `504` (default `3`; `0`
turns retries off). See [Configuration](CONFIGURATION.md#network-timeouts-and-retries).
Profiles are managed with [`/profile`](#profile), not `/config set`.

**Output** — For `list` and `get`: the value(s). For `set`: a confirmation message.

**Mock mode** — `mock_corpus_path` points offline mode at your own JSON corpus instead of the built-in Acme one; see [Bring your own corpus](MOCK_CORPUS.md#bring-your-own-corpus). Unset it with `/config set mock_corpus_path ""`.

**Endpoint** — `(local, ~/.gleancode/config.json)`

---

#### /profile

Save named connections (instance, tokens, `act_as`, mode and OAuth settings) and switch
between them. Useful for moving between a production and a sandbox tenant, or between
customers, without signing in again.

```text
/profile [list | save <name> | use <name> | delete <name>]
```

| Subcommand | Description |
| --- | --- |
| `list` | Saved profiles, the active one marked. The default. |
| `save <name>` | Store the current connection under `name` and make it the active profile. |
| `use <name>` | Switch to a saved profile. Any changes to the outgoing profile are saved first. |
| `delete <name>` | Forget a saved profile. The active connection is left as it is. |

```text
/profile save prod
/config set instance acme-sandbox
/config set api_token token.secure.client
/profile save sandbox
/profile use prod
```

**Output** — Confirmation with the host, a masked token and the mode. The status bar and
window title show the active profile.

Display settings (`theme`, `default_page_size`, `output`, ...) are not part of a profile and
don't change when you switch. Switching also clears the current chat id and the `/more`
cursor, because both belong to the previous tenant. An OAuth token from `/auth login` is
only sent to the instance that issued it, so switching to another tenant's profile never
sends it there.

**Endpoint** — `(local, ~/.gleancode/config.json)`

---

#### /mode

Quickly switch the API mode without editing config.

```text
/mode <live|mock|local|auto>
```

| Value | Description |
| --- | --- |
| `live` | Force all API calls to the real Glean backend. |
| `mock` | Force all calls to return local fake data (no network). |
| `local` | Answer `/search` and `/chat` from your own indexed folders. See [/personal](#personal) and [docs/PERSONAL.md](PERSONAL.md). |
| `auto` | Use live if credentials are present, otherwise fall back to mock. |

```text
/mode auto
/mode mock
/mode local
/mode live
```

Only `auto` is resolved from credentials. `local` is taken at its word, so a local index keeps answering even once a live token is configured — switch back with `/mode auto` when you want the tenant again.

**Output** — Confirms the new mode.

**Endpoint** — `(local)`

---

#### /mcp

Inspect, configure, and run the bundled MCP server without leaving the REPL.

```text
/mcp <status|config|start|stop> [client] [--url] [--stdio] [--name <key>] [--port <n>] [--host <addr>] [--transport <t>] [--mock]
```

| Subcommand | Description |
| --- | --- |
| `status` | Installed `mcp` version and whether it can run the server, plus the running server's pid, URL, uptime, and mode. The default when no subcommand is given. |
| `config` | Print the JSON block to paste into a client. Optional client name: `claude-code`, `claude-desktop`, `cursor`. |
| `start` | Run the server detached over HTTP and record where it landed. |
| `stop` | Terminate the server `start` launched. |

| Flag | Description |
| --- | --- |
| `--url` | `config`: emit the URL form pointing at the running server. |
| `--stdio` | `config`: force the command form even while a server is running. |
| `--name` | `config`: key under `mcpServers`. Default `glean`. |
| `--port` | `start`: bind port. Default `8787`. |
| `--host` | `start`: bind address. Default `127.0.0.1`. |
| `--transport` | `start`: `streamable-http` (default) or `sse`. |
| `--mock` | `start`: serve the built-in corpus. Implied when the REPL is in mock mode. |

```text
/mcp status
/mcp config claude-code
/mcp config --name glean-cli
/mcp start --port 9000
/mcp config --url
/mcp stop
```

**Output** — `status` prints a key/value table; `config` prints JSON; `start` and `stop` confirm with the pid and URL.

**`start` cannot use stdio, by design.** stdio is the transport an MCP client spawns for itself over a pipe pair — started from the REPL it would have no client on the other end. `/mcp start` therefore runs `streamable-http` (or `sse`), which a client attaches to by URL. For the ordinary setup, use `/mcp config` and let the client spawn the server. See [docs/MCP.md](MCP.md#starting-a-server-from-the-repl).

**Name collisions.** The emitted block keys the server as `glean` under `mcpServers`. Glean's own hosted MCP server would naturally be registered under that name too, and pasting over it silently swaps the toolset with no error. Use `--name glean-cli` to run both side by side.

**Endpoint** — `(local — spawns glean_mcp.py)`

---

#### /flow

Map what you have investigated: captured chats, the documents they cited, and the connections between them. Full guide: [docs/FLOW_MAPPER.md](FLOW_MAPPER.md).

```text
/flow <status|enrich|link|show|timeline|purge> [--docs <n>] [--links <n>] [--limit <n>] [--min-score <f>] [--output <file>] [--print] [--all] [--older-than <days>]
```

| Subcommand | Description |
| --- | --- |
| `status` | Capture setting, database path and size, and what has been recorded. The default when no subcommand is given. |
| `enrich` | Fetch document text for captured citations, via `/getdocuments` then `/summarize`. Required before linking. |
| `link` | Find document-to-document and cross-session links. |
| `show` | Draw the captured investigations as a vertical rail, with connections branching off it. |
| `timeline` | Write a self-contained HTML timeline and open it. |
| `purge` | Delete captured data, after confirming. |

| Flag | Description |
| --- | --- |
| `--docs` | `show`: documents listed per session before the rest are counted. Default `6`. |
| `--links` | `show`: connections drawn per session before the rest are counted. Default `3`. |
| `--limit` | `enrich`: documents to fetch in one run. Default `50`. |
| `--min-score` | `link`: phrase-link threshold, 0–1. Default `0.45`. Higher is stricter. |
| `--output` | `timeline`: where to write the HTML. Default a temp file. |
| `--print` | `timeline`: write without opening a browser. |
| `--all` | `purge`: every instance and mode, not just the current one. |
| `--older-than` | `purge`: only sessions older than this many days. |

```text
/flow status
/flow enrich
/flow link --min-score 0.6
/flow show
/flow show --docs 3
/flow timeline --output ~/flow.html
/flow purge --older-than 30
```

**Output** — `show` draws each session as a node on a vertical rail, with its questions, sources, and any connection branching off in yellow:

```text
── flow: acme-be.glean.com · mock ────────────────────────────────────────────

  ●─ 1  what happened in the checkout incident?
  │     Tue 18 Aug 2026, 22:05  ·  4 turns  ·  6 sources
  │     ↳ who owned the fix?
  │
  │     ▪ confluence Postmortem: Checkout Latency Incident (INC-1183)
  │     ▪ slack      War room thread: checkout 5xx spike
  │     ▪ jira       INC-1183 — Elevated 5xx on checkout API
  │     … 3 more documents
  │
  ├──◆ linked-document  0.60  →  2 ───────────────────────────────────────────
  │    Postmortem: Checkout Latency Incident (INC-1183)
  │      ↓  shares: incident, checkout
  │    Customer QBR — Northwind Retail
  │
  ●─ 2  what are the risks going into the Northwind renewal?
  │     Tue 18 Aug 2026, 22:05  ·  2 turns  ·  3 sources
  │
  │     ▪ gdrive     Customer QBR — Northwind Retail
  │     ▪ jira       SUP-882 — Northwind: search results missing Confluence…
  │     ▪ slack      Northwind attachment issue — need connector eyes
  │
──────────────────────────────────────────────────────────────────────────────
```

Documents a thread kept returning to lead the list; the rest hold the order they were cited in. Connections are ordered by how much they tell you — a `linked-document` link found something, while a `shared-citation` link between two runs of the same question is trivially certain and says little — so the discovery is never buried under a wall of `1.00` scores.

Each document is tagged with its datasource in a consistent colour, so a source is recognisable before you read its name. A connection names the session it reaches (`→ 2`), stacks the two documents that bridge around a `↓`, and prints the shared evidence — `shares: incident, checkout` — so every link can be read rather than taken on trust. Colour is decoration only: piped, redirected, or under `NO_COLOR`, the glyphs still carry the structure.

`status` prints a table; `timeline` reports the file written; `purge` confirms before deleting.

**Capture is opt-in for live data.** The `flow_capture` config key defaults to `mock`, so real tenant content is never recorded until you set it to `on`. A local database has no permission model — see [the retention section](FLOW_MAPPER.md#privacy-retention-and-the-parts-to-think-about) before enabling it against a tenant.

**Mock mode** — the built-in corpus is what this feature was tuned against: seven identifier clusters plus a QBR that references an incident in prose with no ticket number, which is the link worth finding.

**Endpoint** — `(local — ~/.gleancode/flow.db; enrich calls /getdocuments or /summarize)`

---

#### /personal

Glean Personal: index local folders into a portable SQLite database, then search and chat against them with no network, no token, and no server. Step-by-step guide: [docs/LOCAL_INDEXING.md](LOCAL_INDEXING.md). Reference and design notes: [docs/PERSONAL.md](PERSONAL.md).

```text
/personal <status|index|search|sources|show|related|link|purge> [folder|query|doc] [--label <name>] [--include <globs>] [--exclude <globs>] [--max-bytes <n>] [--reindex] [--source <label>] [--limit <n>] [--min-score <f>] [--meta]
```

| Subcommand | Description |
| --- | --- |
| `status` | Database size, document and chunk counts, and which text index is in use. The default when no subcommand is given. |
| `index` | Walk a folder and index its files. Incremental: unchanged files are skipped on a content hash. |
| `search` | Full-text search across everything indexed. |
| `sources` | List indexed folders with their counts and last-indexed time. |
| `show` | Print one document's metadata, sections, and extracted text. |
| `related` | Documents connected to this one in the content graph. |
| `link` | Build the content graph connecting related documents. Run after indexing. |
| `purge` | Delete indexed content. Confirms first. Files on disk are never touched. |

| Flag | Description |
| --- | --- |
| `--label` | `index`: name for this folder, used as the datasource in results. Defaults to the folder name. |
| `--include` | `index`: comma-separated globs to index. Defaults to every supported type. |
| `--exclude` | `index`: comma-separated globs to skip, on top of the built-in list. |
| `--max-bytes` | `index`: skip files larger than this. Default 5 MB. |
| `--reindex` | `index`: re-read every file, ignoring the content-hash shortcut. |
| `--source` | `search`: restrict to one folder's label. |
| `--explain` | `search`: show why each result ranked where it did — the matching section, how many passages matched, which query terms hit and which missed, the bm25 score, and whether results are tied. |
| `--limit` | `search`/`related`: how many results. Defaults to `default_page_size`. |
| `--min-score` | `link`: strength threshold, 0–1. Default 0.3. Higher is stricter. |
| `--top-k` | `link`: neighbours kept per document. Default 10. `0` keeps every link above the threshold, which on a large folder is a lot. |
| `--meta` | `show`: print metadata and sections only, not the document text. |

```text
/personal index ~/Documents
/personal index ~/notes --label notes --include '*.md,*.txt'
/personal search "salary bands"
/personal search "q3 roadmap" --source notes --limit 5
/personal search "salary bands" --explain
/personal show roadmap
/personal link --min-score 0.4
/personal link --top-k 5
/personal related roadmap
/personal purge notes
```

**Output** — `index` prints a report with added/updated/unchanged/removed counts and any skip reasons; `search` renders Glean-shaped results; `status` and `sources` print tables.

**Supported file types.** `.txt`, `.md`, `.markdown`, `.html`, `.htm`, `.json`, plus `.docx`, `.xlsx` and `.pptx` — those three are ZIP archives of XML, so the stdlib reads them at zero dependency cost. PDF and legacy binary `.doc`/`.xls`/`.ppt` are out of scope: neither is reachable from the stdlib, and shelling out to an external converter would make results depend on what happens to be installed. Unsupported files appear in the skip list with a reason.

**`--explain` answers "why is this here?"** Queries are ORed and ranked by bm25, so a
document can appear because it matched one term out of three. `--explain` names the terms
that hit and the ones that missed, which is usually the whole explanation:

```text
1. SCHEDULING
   › Scheduling the archive  ·  2 of 4 passages matched
   › matched: weekly   missed: descaling, espresso
   › bm25 11.96  ████████
```

Scores are shown as raw bm25 with a bar relative to the top hit, never as a percentage.
bm25 is corpus-relative and has no absolute meaning — the same code scores 25.41 on one
index and 3.5e-06 on another — so "98% relevant" would manufacture a confidence that was
never computed. Results within 1% of each other are reported as tied, because the ordering
between them is arbitrary and worth knowing about.

**Local results are labelled, always.** Every surface prefixes local answers with `[LOCAL INDEX]`. The content is real, but it is not organisation-wide Glean — its scope is whatever folders you indexed, and a consumer cannot otherwise tell which index answered.

**`/chat` in local mode is extractive.** It returns the matching passages verbatim with citations and generates no prose, because the REPL has no model in-process. An agent reading the same index over MCP has a model of its own — see [docs/MCP.md](MCP.md#glean-personal-tools).

**Endpoint** — `(local — ~/.gleancode/personal.db; no network calls at all)`

---

#### /ask

Translate a natural-language request into a sequence of Glean Code slash commands using Glean Assistant as the planner. Read [docs/NATURAL_LANGUAGE.md](NATURAL_LANGUAGE.md) for the full design.

```text
/ask "<natural-language-request>"
?<natural-language-request>
```

The `?` prefix is shorthand. Both forms are identical — `?login into acme-be.glean.com` is the same as `/ask "login into acme-be.glean.com"`.

| Parameter | Description |
| --- | --- |
| `<request>` | Plain English describing what you want to do. Multi-step requests work — "do X, then Y, and finish with Z". |

```text
/ask "login into acme-be.glean.com with the stored token"
?login into acme-be.glean.com, then search for "Q2 plan"
?show me datasource health and start a chat
?rotate my indexing token and show its status
```

**How it works** — The CLI sends your request to `/chat` with a system prompt asking Glean to emit a JSON array of `{cmd, args}` steps. The reply is parsed locally, validated against the registered command set, rendered as a numbered plan, and (if any step is destructive) gated behind a single `Run all? [y/N]` confirm. Reads run automatically. Mock mode emits a canned plan without calling Glean.

**Output** — A numbered plan with `[confirm]` or `[unknown — will be skipped]` markers, then the output of each executed step.

**Endpoint** — `POST /chat` against your Glean instance. Full architecture in [docs/NATURAL_LANGUAGE.md](NATURAL_LANGUAGE.md).

---

#### /history

Show recent commands. Interactive sessions save their history to `~/.gleancode/history`
(mode `0600`, last 1,000 commands), so `/history` and the up arrow remember earlier
sessions. Token values are masked before anything is written: `--token`,
`--indexing-token` and `/config set api_token|indexing_token`. Piped commands are not
saved.

```text
/history [--limit <n>] [--clear]
```

| Parameter | Description |
| --- | --- |
| `--limit` | Maximum number of entries to show. Default `20`. |
| `--clear` | Delete the saved history file and clear the up-arrow buffer. |

```text
/history
/history --limit 5
/history --clear
```

**Output** — A numbered list of recent commands, newest last.

**Endpoint** — `(local, ~/.gleancode/history)`

---

#### /generate-mock-data

Write a fictional corpus shaped like the sources you choose, then point mock mode at it.
Use it to demo Glean Code to an audience whose tools differ from the built-in Acme corpus,
for example Outlook and SharePoint, or GitHub and Jira.

```text
/generate-mock-data --type <source>[,<source>...] [--count <n>] [--company <name>] [--seed <n>] [--out <file>] [--use]
```

| Parameter | Description |
| --- | --- |
| `--type` | One or more of `gdrive`, `confluence`, `jira`, `github`, `slack`, `outlook`, `gmail`, `sharepoint`, `notion`, `salesforce`, or `all`. Tab completes, including after a comma. |
| `--count` | Documents per source. Default `12`, maximum `200`. |
| `--company` | Fictional company name used in titles, URLs and email addresses. Default `Northwind`. |
| `--seed` | The same seed and options always produce the same file. Change it for a different corpus. |
| `--out` | Output file. Default `~/.gleancode/mock-data/<types>.json`. |
| `--use` | Set `mock_corpus_path` to the new file so mock mode serves it straight away. |

```text
/generate-mock-data --type outlook,sharepoint --use
/generate-mock-data --type all --count 30 --company Globex
/generate-mock-data --type slack --seed 7 --out ~/demo/slack.json
```

**Output** — The number of documents written and where. Without `--use`, it also prints the `/config set` command that switches mock mode to the file.

Each source gets its own URL shapes, document types and containers (Jira keys, Slack
channels, SharePoint sites, ...). One set of storylines runs across all sources, so the same
project turns up as a Jira epic, a Slack thread and a planning doc, as it would in a real
index. Every person and company is made up, and email addresses use the reserved `.example`
domain. The file uses the [corpus format](MOCK_CORPUS.md#file-format), so you can edit it by
hand afterwards.

**Endpoint** — `(local, writes a JSON corpus file)`

---

#### /clear

Clear the terminal screen.

```text
/clear
```

```text
/clear
```

**Endpoint** — `(local)`

---

#### /exit

Quit Glean Code.

```text
/exit
```

```text
/exit
```

**Endpoint** — `(local)`

---

---

#### /chat

Send a message to the Glean Assistant. Continues the current thread by default; use `--new` to start a fresh conversation.

```text
/chat <message> [--new] [--chat-id <id>] [--agent <name>] [--stream]
```

| Parameter | Description |
| --- | --- |
| `message` | The user message. Quote it if it contains spaces. |
| `--new` | Start a new chat thread, discarding the current thread id. |
| `--chat-id` | Continue a specific chat thread by id. |
| `--agent` | Route the turn through a named agent configuration. |
| `--stream` | Print the answer as it is generated, then its citations. |

```text
/chat "what did engineering ship last week?"
/chat "summarise the Q2 plan" --new
/chat "draft an email to Alice" --agent sales
/chat "what changed in the release?" --stream
```

**Output** — The assistant's response in a styled box, with cited source documents listed below. With `--stream`, the answer appears as it arrives, between two rules, and progress messages ("Searching…") are not shown. The active chat thread id is saved for subsequent `/chat` calls. [`/chats`](#chats) lists earlier chats and resumes them.

**Mock mode** — Citations are ranked against the [mock corpus](MOCK_CORPUS.md), so every cited document is one `/docs.get` and `/summarize` can fetch.

**Endpoint** — `POST /rest/api/v1/chat`

---

#### /search

Search the Glean index and display ranked results with snippets.

```text
/search <query> [--page-size <n>] [--datasource <name>] [--cursor <cursor>]
```

| Parameter | Description |
| --- | --- |
| `query` | Free-text search query. |
| `--page-size` | Number of results to return. Defaults to `default_page_size` in config. |
| `--datasource` | Restrict results to one datasource, e.g. `gdrive`, `slack`, `jira`, `confluence`. |
| `--cursor` | Start from the `cursor` a previous response returned. [`/more`](#more) does this for you. |

```text
/search "quarterly planning"
/search "oncall runbook" --datasource confluence --page-size 5
/more
```

When there are more results, the list ends with `More results: /more`.

**Output** — Numbered result list, each showing title, datasource, URL, a byline (author, document type, container, freshness) when the API returns metadata, and a matching text snippet.

**Mock mode** — Results are ranked against the [mock corpus](MOCK_CORPUS.md): query terms score against title, tags, body, and container, `--datasource` genuinely filters (`gdrive`, `confluence`, `jira`, `github`, `slack`), and snippets come from the sentence that best matches the query. A query that matches nothing is padded with the freshest documents rather than returning empty. Page size is capped at 10.

**Endpoint** — `POST /rest/api/v1/search`

---

#### /more

Show the next page of the last `/search`. Numbering continues from the previous page.

```text
/more
```

```text
/search "incident" --page-size 5
/more
```

**Output** — The next page, in the same format as `/search`. Prints a note when there are no more results.

**Mock mode** — Pages through the full ranked mock corpus.

**Endpoint** — `POST /rest/api/v1/search` with the previous response's `cursor`

---

#### /chats

List your saved Glean Assistant chats, read one, or resume one so your next message continues it.

```text
/chats [list | show <id> | resume [<id>]] [--limit <n>] [--last <n>]
```

| Parameter | Description |
| --- | --- |
| `list` | Saved chats, most recently updated first. The current chat is marked `◉`. The default. |
| `show <id>` | Print the chat's most recent messages. |
| `resume [<id>]` | Print the chat and make it current. Without an id, resumes the most recent chat. |
| `--limit` | How many chats `list` shows. Default `20`. |
| `--last` | How many messages `show` and `resume` print. Default `6`. |

```text
/chats
/chats show chat_seed0001
/chats resume
```

**Mock mode** — Lists the chats you started in this session, plus two fictional ones when there are none.

**Local mode** — Not available: the personal index has no chat history.

**Endpoint** — `POST /rest/api/v1/listchats`, `POST /rest/api/v1/getchat`

---

#### /graph

Build a knowledge graph over the documents a query returns — how they relate to each other, who wrote them, and where they live. Glean's Client API has no graph endpoint, so the graph is synthesised locally from the search response, which means it works identically in mock, local and live mode.

```text
/graph <query> [--html <path>] [--page-size <n>] [--datasource <name>] [--min-shared <n>] [--no-terms]
```

| Parameter | Description |
| --- | --- |
| `query` | Free text query. The graph covers the documents it returns, not the whole index. |
| `--html` | Write a self-contained interactive page to this path. No CDN, no framework, no network. |
| `--page-size` | How many results to graph. Default 25. |
| `--datasource` | Restrict the result set to one datasource. |
| `--min-shared` | Shared terms needed before two documents are linked. Default 2. |
| `--no-terms` | Structural edges only: author, datasource, container. |

Four kinds of node, four kinds of edge, and every edge carries the evidence that produced it:

| Node | From |
| --- | --- |
| `doc` | A document in the result set |
| `person` | Its author, from `metadata.author` |
| `source` | The datasource it was indexed from |
| `container` | The folder, channel or space it lives in |

| Edge | Meaning |
| --- | --- |
| `authored_by` | `doc` → `person` |
| `in_source` | `doc` → `source` |
| `in_container` | `doc` → `container` |
| `shares_term` | `doc` ↔ `doc`, weighted by how rare the shared vocabulary is across the result set |

`shares_term` is the interesting one. Terms carried by most of the result set are dropped before scoring — those are usually the query itself — so what remains is what actually distinguishes one pair of documents from the rest. The edge's evidence names the shared words, so a link can be read rather than trusted.

```text
/graph "quarterly planning"
/graph "checkout incident" --html incident-graph.html
/graph "access review" --datasource confluence --min-shared 3
```

**Output** — A terminal summary: node and edge counts by kind, the hubs by degree, connected clusters with the node anchoring each, and the strongest content links with their shared terms.

```text
27 nodes   10 doc  ·  4 person  ·  5 source  ·  8 container
43 edges   10 authored_by  ·  10 in_source  ·  10 in_container  ·  13 shares_term

hubs
  ▪ doc       Quarterly Access Review Procedure   9 edges
  ▪ doc       SEC-241 — Enforce MFA on internal service dashboards   7 edges
  ◆ person    Nina Kowalski   6 edges

strongest content links
  Quarterly Access Review Procedure
    ↓ shares account, long-lived, access, service (5.1)
  SEC-233 — Rotate service account keys before audit window
```

With `--html`, also an interactive page — pan, zoom, drag, and click a node to see every edge and why it exists:

![The /graph HTML view with one document selected and its edges listed](../assets/graph_example.png)

Full detail on the model and the scoring: [Knowledge Graph](GRAPH.md).

**Mock mode** — Fully supported. The mock corpus carries an author, datasource and container on all seventy documents, so the graph is complete offline.

**Local mode** — `/search` resolves to the personal index, so the graph covers your own files. Local files have no author metadata, so the graph has no `person` nodes; the command says so rather than leaving you to notice.

**Endpoint** — `POST /rest/api/v1/search` (the graph itself is built locally)

---

#### /datasources.list

List all datasources visible to the current token, derived from a faceted search call.

```text
/datasources.list [--with-counts] [--with-status] [--sample <n>]
```

| Parameter | Description |
| --- | --- |
| `--with-counts` | Show document counts per datasource. |
| `--with-status` | Fetch full indexing status per datasource (requires `indexing_token`). |
| `--sample` | Sample size for the underlying search call. Default `100`. |

```text
/datasources.list
/datasources.list --with-counts
/datasources.list --with-status
/datasources.list --with-counts --sample 200
```

**Output** — A list of datasource names. With `--with-counts`: document counts alongside each name. With `--with-status`: uploaded/indexed counts and coverage % from the Indexing API.

**Mock mode** — Returns the five faux datasources with plausible index counts: `gdrive` 1840, `confluence` 920, `slack` 611, `jira` 430, `github` 268. See [Mock Corpus](MOCK_CORPUS.md#the-faux-datasources).

**Endpoint** — `POST /rest/api/v1/search` (facets) + `POST /api/index/v1/debug/{ds}/status`

---

#### /autocomplete

Get query suggestions for a partial search string.

```text
/autocomplete <partial>
```

| Parameter | Description |
| --- | --- |
| `partial` | The in-progress query string. |

```text
/autocomplete "quart"
/autocomplete "onboard"
```

**Output** — A list of suggested completions ranked by relevance.

**Mock mode** — Completions are built from the tags of documents matching what you typed, e.g. `/autocomplete "quart"` → `quart planning`, `quart tracker`, `quart capacity`.

**Endpoint** — `POST /rest/api/v1/autocomplete`

---

#### /recommendations

Get document recommendations for a user based on their activity and context.

```text
/recommendations [--user <email>]
```

| Parameter | Description |
| --- | --- |
| `--user` | Target user email. Defaults to the authenticated user. |

```text
/recommendations
/recommendations --user alice@acme.com
```

**Output** — A list of recommended document titles and URLs.

**Mock mode** — The five freshest [mock corpus](MOCK_CORPUS.md) documents, in full search-result shape.

**Endpoint** — `POST /rest/api/v1/recommendations`

---

#### /feedback

Send explicit feedback on a search result or chat turn using its tracking token.

```text
/feedback <tracking-token> <rating> [--comment <text>]
```

| Parameter | Description |
| --- | --- |
| `tracking-token` | The `trackingToken` field returned in a search result or chat response. |
| `rating` | `THUMBS_UP` or `THUMBS_DOWN`. |
| `--comment` | Optional free-text comment. |

```text
/feedback tok_1 THUMBS_UP
/feedback tok_1 THUMBS_DOWN --comment "wrong datasource"
```

**Output** — Confirmation that feedback was recorded.

**Endpoint** — `POST /rest/api/v1/feedback`

---

---

#### /datasources.status

Show full indexing status for a single datasource: visibility, document upload and index counts, coverage percentage, and the last five processing events.

Requires `indexing_token` — set it with `/config set indexing_token <token>`.

```text
/datasources.status <datasource>
```

| Parameter | Description |
| --- | --- |
| `datasource` | Datasource name, e.g. `slack`, `gdrive`, `confluence`. |

```text
/datasources.status slack
/datasources.status gdrive
```

**Output** — Datasource visibility, uploaded document count, indexed document count, coverage %, and a table of the last 5 processing history events with timestamps.

**Endpoint** — `POST /api/index/v1/debug/{datasource}/status`

---

#### /indexing.rotate-token

Rotate the indexing API token secret and print the new raw secret. Store it immediately — the old secret is invalidated.

```text
/indexing.rotate-token
```

```text
/indexing.rotate-token
```

**Output** — The new raw secret and a reminder to run `/config set indexing_token <new-secret>`.

**Endpoint** — `POST /api/index/v1/rotatetoken`

---

#### /datasources.config

Get the live configuration for a custom datasource — object definitions, ACL settings, trusted domains, icon URL.

```text
/datasources.config <datasource>
```

```text
/datasources.config gdrive
/datasources.config custom1
```

**Output** — Datasource config object (object types, isUserReferencedByEmail, trustedDomains, datasourceCategory, etc.).

**Endpoint** — `POST /api/index/v1/getdatasourceconfig`

---

#### /documents.status

Get upload + indexing status for a single document.

```text
/documents.status --datasource <ds> --object-type <type> --id <doc-id>
```

```text
/documents.status --datasource gdrive --object-type Article --id doc-1
```

**Output** — `uploadStatus`, `lastUploadedAt`, `lastIndexedAt`, any indexing errors.

**Endpoint** — `POST /api/index/v1/getdocumentstatus`

---

#### /documents.count

Count uploaded documents in a custom datasource.

```text
/documents.count --datasource <ds>
```

```text
/documents.count --datasource custom1
```

**Output** — Document count.

**Endpoint** — `POST /api/index/v1/getdocumentcount`

---

#### /users.count

Count users uploaded for a custom datasource.

```text
/users.count --datasource <ds>
```

```text
/users.count --datasource custom1
```

**Output** — User count.

**Endpoint** — `POST /api/index/v1/getusercount`

---

#### /documents.access

Check whether a specific user has access to a specific document — useful for debugging "why can't user X see doc Y?"

```text
/documents.access --datasource <ds> --object-type <type> --id <doc> --user <email>
```

```text
/documents.access --datasource gdrive --object-type Article --id doc-1 --user alice@example.com
```

**Output** — `YES` / `NO` access decision.

**Endpoint** — `POST /api/index/v1/checkdocumentaccess`

---

#### /debug.document

Get debug info (status + uploaded permissions) for a single document.

```text
/debug.document <datasource> <doc-id> [--object-type <type>]
```

```text
/debug.document gdrive doc-1 --object-type Article
```

**Output** — Document upload status, last-uploaded/indexed timestamps, ACL permissions.

**Endpoint** — `POST /api/index/v1/debug/{datasource}/document`

---

#### /debug.documents

Bulk debug for multiple documents in a datasource.

```text
/debug.documents <datasource> --from-file <items.json>
```

The JSON file should be an array of `{objectType, docId}` entries.

```text
/debug.documents gdrive --from-file ./batch.json
```

**Output** — Per-document debug results.

**Endpoint** — `POST /api/index/v1/debug/{datasource}/documents`

---

#### /debug.user

Get debug info for a user in a datasource — upload status + uploaded group memberships.

```text
/debug.user <datasource> <email>
```

```text
/debug.user gdrive alice@example.com
```

**Output** — User upload status and groups uploaded via the permissions API.

**Endpoint** — `POST /api/index/v1/debug/{datasource}/user`

---

#### /index.document

Index a single document. Supports two input modes — pass a fully-formed JSON body, or point at a local file and let the CLI synthesize the body for you.

```text
/index.document (--from-file <doc.json> | --path <file>) \
                [--datasource <ds>] [--object-type <type>] \
                [--public | --acl-from-file <perms.json>] \
                [--id-prefix <s>] [--view-url-prefix <url>] \
                [--version <n>] [--dry-run]
```

| Flag | Description |
| --- | --- |
| `--from-file` | JSON file containing a full `DocumentDefinition` body |
| `--path` | Local file path. Synthesizes a `DocumentDefinition` from the file. Errors if a directory is passed — use `/index.bulk-documents --path` for folders |
| `--datasource` | _(with `--path`)_ Datasource name |
| `--object-type` | _(with `--path`)_ Object type (e.g. `Article`) |
| `--public` | _(with `--path`)_ Make the doc world-readable. Mutually exclusive with `--acl-from-file` |
| `--acl-from-file` | _(with `--path`)_ JSON file containing a `DocumentPermissionsDefinition` applied to the doc |
| `--id-prefix` | _(with `--path`)_ String prepended to the path-derived id slug |
| `--view-url-prefix` | _(with `--path`)_ Base URL prepended to the relative path. Defaults to `file://<absolute>` |
| `--version` | Optional version int for optimistic concurrency |
| `--dry-run` | Print the assembled request body and exit without calling the API |

**Supported file types when using `--path`:** `.txt`, `.md`, `.markdown`, `.html`, `.htm`, `.json`. Binary formats (PDF, `.docx`) are out of scope.

```text
/index.document --from-file ./doc.json
/index.document --path ./README.md --datasource custom1 --object-type Article --public
/index.document --path ./team/onboarding.md --datasource custom1 --object-type Article \
                --acl-from-file ./perms.json --dry-run
```

**Output** — Acceptance status from the API. With `--dry-run`, the assembled JSON body.

**Endpoint** — `POST /api/index/v1/indexdocument`

---

#### /index.delete-document

Delete a single document by id.

```text
/index.delete-document --datasource <ds> --object-type <type> --id <doc-id> [--version <n>]
```

```text
/index.delete-document --datasource gdrive --object-type Article --id doc-1
```

**Output** — Acceptance status.

**Endpoint** — `POST /api/index/v1/deletedocument`

---

#### /index.permissions

Update document permissions (ACL).

```text
/index.permissions --from-file <perms.json>
```

```text
/index.permissions --from-file ./perms.json
```

**Output** — Acceptance status.

**Endpoint** — `POST /api/index/v1/updatepermissions`

---

#### /index.user

Index a single user record.

```text
/index.user --datasource <ds> --from-file <user.json> [--version <n>]
```

```text
/index.user --datasource custom1 --from-file ./user.json
```

**Output** — Acceptance status.

**Endpoint** — `POST /api/index/v1/indexuser`

---

#### /index.delete-user

Delete a user from a datasource.

```text
/index.delete-user --datasource <ds> --email <email> [--version <n>]
```

```text
/index.delete-user --datasource custom1 --email alice@example.com
```

**Output** — Acceptance status.

**Endpoint** — `POST /api/index/v1/deleteuser`

---

#### /index.group

Index a single group.

```text
/index.group --datasource <ds> --from-file <group.json> [--version <n>]
```

```text
/index.group --datasource custom1 --from-file ./group.json
```

**Output** — Acceptance status.

**Endpoint** — `POST /api/index/v1/indexgroup`

---

#### /index.delete-group

Delete a group from a datasource.

```text
/index.delete-group --datasource <ds> --name <group-name> [--version <n>]
```

```text
/index.delete-group --datasource custom1 --name engineering
```

**Output** — Acceptance status.

**Endpoint** — `POST /api/index/v1/deletegroup`

---

#### /index.membership

Index a single group membership.

```text
/index.membership --datasource <ds> --from-file <membership.json> [--version <n>]
```

```text
/index.membership --datasource custom1 --from-file ./membership.json
```

**Output** — Acceptance status.

**Endpoint** — `POST /api/index/v1/indexmembership`

---

#### /index.delete-membership

Delete a single group membership.

```text
/index.delete-membership --datasource <ds> --from-file <membership.json> [--version <n>]
```

```text
/index.delete-membership --datasource custom1 --from-file ./membership.json
```

**Output** — Acceptance status.

**Endpoint** — `POST /api/index/v1/deletemembership`

---

#### /index.documents

Index a batch of documents (paged).

```text
/index.documents --from-file <body.json>
```

The JSON file should contain the full `IndexDocumentsRequest` body (`uploadId`, `datasource`, `documents`).

**Output** — Upload id and accepted count.

**Endpoint** — `POST /api/index/v1/indexdocuments`

---

#### /index.bulk-documents

Bulk index documents — pass a hand-built JSON body (with `uploadId`, `isFirstPage`, `isLastPage`, etc.) or point at a local file/folder and let the CLI walk and assemble the request for you.

```text
/index.bulk-documents (--from-file <body.json> | --path <file-or-dir>) \
                      [--datasource <ds>] [--object-type <type>] \
                      [--public | --acl-from-file <perms.json>] \
                      [--include <globs>] [--exclude <globs>] [--max-bytes <n>] \
                      [--id-prefix <s>] [--view-url-prefix <url>] \
                      [--upload-id <id>] [--dry-run]
```

| Flag | Description |
| --- | --- |
| `--from-file` | JSON file containing a `BulkIndexDocumentsRequest` body |
| `--path` | Local file or directory. Recursively walks directories |
| `--datasource` | _(with `--path`)_ Datasource name |
| `--object-type` | _(with `--path`)_ Object type applied to every walked file |
| `--public` | _(with `--path`)_ Make all docs world-readable. Mutually exclusive with `--acl-from-file` |
| `--acl-from-file` | _(with `--path`)_ JSON file with a `DocumentPermissionsDefinition` applied to every doc |
| `--include` | _(with `--path`)_ Comma-separated globs to include. Default: `*.txt,*.md,*.markdown,*.html,*.htm,*.json` |
| `--exclude` | _(with `--path`)_ Comma-separated globs to exclude. Default skips `.git`, `node_modules`, `__pycache__`, `.DS_Store` |
| `--max-bytes` | _(with `--path`)_ Skip files larger than this many bytes. Default `5242880` (5 MB) |
| `--id-prefix` | _(with `--path`)_ Prefix added to each path-derived id slug |
| `--view-url-prefix` | _(with `--path`)_ Base URL prepended to each relative path. Defaults to `file://` per file |
| `--upload-id` | _(with `--path`)_ Override the auto-generated upload id |
| `--dry-run` | Print the assembled request body and exit without calling the API |

> **Heads-up:** large directories produce large payloads. The CLI warns when more than 500 documents are matched. v1 sends them in one POST; auto-paging across `isFirstPage`/`isLastPage` is planned for v2.

```text
/index.bulk-documents --from-file ./bulk.json
/index.bulk-documents --path ./docs/ --datasource custom1 --object-type Article --public
/index.bulk-documents --path ./content/ --datasource custom1 --object-type Article \
                      --public --include "*.md,*.txt" --exclude "**/draft/**" --dry-run
```

**Output** — Upload acknowledgement (or, with `--dry-run`, the assembled body).

**Endpoint** — `POST /api/index/v1/bulkindexdocuments`

---

#### /index.bulk-users

Bulk index users in pages.

```text
/index.bulk-users --from-file <body.json>
```

**Output** — Upload acknowledgement.

**Endpoint** — `POST /api/index/v1/bulkindexusers`

---

#### /index.bulk-groups

Bulk index groups in pages.

```text
/index.bulk-groups --from-file <body.json>
```

**Output** — Upload acknowledgement.

**Endpoint** — `POST /api/index/v1/bulkindexgroups`

---

#### /index.bulk-memberships

Bulk index group memberships in pages.

```text
/index.bulk-memberships --from-file <body.json>
```

**Output** — Upload acknowledgement.

**Endpoint** — `POST /api/index/v1/bulkindexmemberships`

---

#### /shortcuts.bulk-index

Bulk index shortcuts via the **Indexing API** (distinct from the Client API `/shortcuts.*` commands which target end-user Go Links).

```text
/shortcuts.bulk-index --from-file <body.json>
```

**Output** — Upload acknowledgement.

**Endpoint** — `POST /api/index/v1/bulkindexshortcuts`

---

#### /shortcuts.upload

Upload shortcuts via the Indexing API.

```text
/shortcuts.upload --from-file <body.json>
```

**Output** — Upload acknowledgement.

**Endpoint** — `POST /api/index/v1/uploadshortcuts`

---

#### /index.process-all-documents

Trigger processing of all uploaded documents — long-running.

```text
/index.process-all-documents [--datasource <ds>]
```

```text
/index.process-all-documents
/index.process-all-documents --datasource custom1
```

**Output** — Process status.

**Endpoint** — `POST /api/index/v1/processalldocuments`

---

#### /index.process-all-memberships

Trigger processing of all uploaded group memberships.

```text
/index.process-all-memberships [--datasource <ds>]
```

**Output** — Process status.

**Endpoint** — `POST /api/index/v1/processallmemberships`

---

#### /people.bulk-employees

Bulk index employee records (org chart side).

```text
/people.bulk-employees --from-file <body.json>
```

**Output** — Upload acknowledgement.

**Endpoint** — `POST /api/index/v1/bulkindexemployees`

---

#### /people.bulk-teams

Bulk index team records (org chart side).

```text
/people.bulk-teams --from-file <body.json>
```

**Output** — Upload acknowledgement.

**Endpoint** — `POST /api/index/v1/bulkindexteams`

---

#### /people.index-employee-list

Index a list of employees with optional per-employee versions.

```text
/people.index-employee-list --from-file <list.json>
```

The JSON file may be a plain array of employee objects or `{"employees": [...]}`.

**Output** — Accepted employee count.

**Endpoint** — `POST /api/index/v1/indexemployeelist`

---

#### /people.process-all-employees-teams

Trigger processing of all uploaded employees and teams.

```text
/people.process-all-employees-teams
```

**Output** — Process status.

**Endpoint** — `POST /api/index/v1/processallemployeesandteams`

---

---

#### /agents.list

List agents available to the authenticated user.

```text
/agents.list [--query <text>]
```

| Parameter | Description |
| --- | --- |
| `--query` | Filter agents by name or description. |

```text
/agents.list
/agents.list --query sales
```

**Output** — A table of agent ids, names, and descriptions.

**Endpoint** — `POST /rest/api/v1/agents/search`

---

#### /agents.run

Run an agent by id and wait for its final output.

```text
/agents.run <agent-id> <input> [--stream]
```

| Parameter | Description |
| --- | --- |
| `agent-id` | The agent id from `/agents.list`. |
| `input` | Free-text task description or prompt for the agent. |
| `--stream` | Print the agent's output as it is generated, instead of waiting for the end. |

```text
/agents.run agt_research "write a market brief on AI in banking"
/agents.run agt_sales "summarise account Acme Corp" --stream
```

**Output** — The agent's final response in a styled box. With `--stream`, the output appears as it arrives, between two rules.

**Endpoint** — `POST /rest/api/v1/agents/runs/wait` (or `/stream`)

---

#### /tools.list

List callable tools exposed to agents in the current workspace.

```text
/tools.list
```

```text
/tools.list
```

**Output** — Tool names and descriptions.

**Endpoint** — `GET /rest/api/v1/tools/list`

---

#### /tools.call

Invoke a tool directly with a JSON argument object.

```text
/tools.call <name> <json-args>
```

| Parameter | Description |
| --- | --- |
| `name` | Tool name from `/tools.list`. |
| `json-args` | JSON object of arguments. Wrap in single quotes to preserve double quotes. |

```text
/tools.call search '{"query":"pto policy"}'
/tools.call create_doc '{"title":"Draft","body":"Hello world"}'
```

**Output** — The tool's raw result object printed as formatted JSON.

**Endpoint** — `POST /rest/api/v1/tools/call`

---

---

#### /docs.get

Fetch one or more documents by Glean document id or URL.

```text
/docs.get [--id <id>]... [--url <url>]...
```

| Parameter | Description |
| --- | --- |
| `--id` | Glean document id. Repeatable. |
| `--url` | Document URL. Repeatable. |

```text
/docs.get --id doc_123 --id doc_456
/docs.get --url https://docs.acme.com/plan
```

**Output** — Document metadata and content for each requested id or URL.

**Mock mode** — Ids and URLs resolve against the [mock corpus](MOCK_CORPUS.md#document-inventory) — pass a URL straight from `/search` and you get the same title, author, and datasource back. An id or URL that isn't in the corpus is echoed back with a placeholder title.

**Endpoint** — `POST /rest/api/v1/getdocuments`

---

#### /docs.permissions

Fetch the permission list for a document.

```text
/docs.permissions <doc-id>
```

| Parameter | Description |
| --- | --- |
| `doc-id` | Glean document id. |

```text
/docs.permissions doc_123
```

**Output** — A list of email addresses and their roles (e.g. `owner`, `viewer`).

**Mock mode** — The document's author comes back as `owner` and the rest of the [people roster](MOCK_CORPUS.md#the-people-roster) as `viewer`, e.g. `/docs.permissions doc_plan_process` → `priya.raman@acme.com` as owner.

**Endpoint** — `POST /rest/api/v1/getdocpermissions`

---

#### /entities.list

List entities such as people, teams, or groups from the Glean directory.

```text
/entities.list [--kind PEOPLE|TEAM|GROUP] [--page-size <n>] [--query <text>]
```

| Parameter | Description |
| --- | --- |
| `--kind` | Entity type. Default `PEOPLE`. |
| `--page-size` | Number of results. Defaults to `default_page_size` in config. |
| `--query` | Optional filter string matched against name. |

```text
/entities.list
/entities.list --kind TEAM
/entities.list --kind PEOPLE --query alice
```

**Output** — A list of entity names, emails, and titles.

**Mock mode** — Returns the eight-person [Acme roster](MOCK_CORPUS.md#the-people-roster) with name, email, title, and department.

**Endpoint** — `POST /rest/api/v1/listentities`

---

#### /people.get

Look up a person's full profile by email address.

```text
/people.get <email>
```

| Parameter | Description |
| --- | --- |
| `email` | The person's email address. |

```text
/people.get alice@acme.com
```

**Output** — Name, email, title, department, and any other profile fields returned by the API.

**Mock mode** — Looks the email up in the [people roster](MOCK_CORPUS.md#the-people-roster), e.g. `/people.get priya.raman@acme.com` → Director of Engineering, Platform. An unknown email still returns a profile shape.

**Endpoint** — `POST /rest/api/v1/people`

---

### Announcements

---

#### /announcements.create

Create a new workspace announcement.

```text
/announcements.create --title <text> --body <text> [--audience <filter>]
```

| Parameter | Description |
| --- | --- |
| `--title` | Headline for the announcement. |
| `--body` | Main body text. |
| `--audience` | Optional audience filter string to target a subset of users. |

```text
/announcements.create --title "All hands Friday" --body "10am PT, Zoom link in calendar"
/announcements.create --title "System maintenance" --body "Sunday 2am–4am PT" --audience engineering
```

**Output** — The new announcement id and creation status.

**Endpoint** — `POST /rest/api/v1/createannouncement`

---

#### /announcements.delete

Delete an announcement by id.

```text
/announcements.delete <id>
```

| Parameter | Description |
| --- | --- |
| `id` | The announcement id (returned by `/announcements.create`). |

```text
/announcements.delete ann_123
```

**Output** — Confirms the announcement was deleted.

**Endpoint** — `POST /rest/api/v1/deleteannouncement`

---

### Collections

---

#### /collections.list

List all collections in the workspace.

```text
/collections.list
```

```text
/collections.list
```

**Output** — Collection ids, names, and descriptions.

**Mock mode** — Three collections named after the [mock corpus](MOCK_CORPUS.md#document-inventory) clusters: Quarterly Planning, On-Call and Incidents, New Engineer Onboarding.

**Endpoint** — `POST /rest/api/v1/listcollections`

---

#### /collections.create

Create a new collection for grouping related documents.

```text
/collections.create --name <text> [--description <text>]
```

| Parameter | Description |
| --- | --- |
| `--name` | Collection name. |
| `--description` | Optional description. |

```text
/collections.create --name Onboarding
/collections.create --name Onboarding --description "New hire docs and links"
```

**Output** — The new collection id and name.

**Endpoint** — `POST /rest/api/v1/createcollection`

---

### Pins

---

#### /pins.list

List all pinned results in the workspace.

```text
/pins.list
```

```text
/pins.list
```

**Output** — Pin ids, queries they are attached to, and target URLs.

**Endpoint** — `POST /rest/api/v1/listpins`

---

#### /pins.create

Pin a URL to a search query so it appears as the top result for that query.

```text
/pins.create --query <text> --url <url>
```

| Parameter | Description |
| --- | --- |
| `--query` | The search query to attach the pin to. |
| `--url` | The URL to surface as the pinned result. |

```text
/pins.create --query pto --url https://hr.acme.com/pto
/pins.create --query "expense policy" --url https://wiki.acme.com/expenses
```

**Output** — The new pin id and creation status.

**Endpoint** — `POST /rest/api/v1/createpin`

---

#### /pins.delete

Remove a pinned result by id.

```text
/pins.delete <id>
```

| Parameter | Description |
| --- | --- |
| `id` | Pin id from `/pins.list`. |

```text
/pins.delete pin_1
```

**Output** — Confirms the pin was removed.

**Endpoint** — `POST /rest/api/v1/unpin`

---

#### /collections.delete

Delete one or more collections by id.

```text
/collections.delete <id> [<id>...]
```

| Parameter | Description |
| --- | --- |
| `id` | Collection id(s) from `/collections.list`. Repeatable. |

```text
/collections.delete 1
/collections.delete 1 2 3
```

**Output** — Confirms the collection(s) were deleted.

**Endpoint** — `POST /rest/api/v1/deletecollection`

---

---

#### /shortcuts.list

List Go Links (shortcuts) owned by the current user.

```text
/shortcuts.list [--query <text>] [--page-size <n>]
```

| Parameter | Description |
| --- | --- |
| `--query` | Filter shortcuts by alias or description. |
| `--page-size` | Number of results. Default `20`. |

```text
/shortcuts.list
/shortcuts.list --query eng
```

**Output** — Table of shortcut ids, `go/<alias>`, destination URLs, and descriptions.

**Endpoint** — `POST /rest/api/v1/listshortcuts`

---

#### /shortcuts.get

Look up a single Go Link by alias.

```text
/shortcuts.get <alias>
```

| Parameter | Description |
| --- | --- |
| `alias` | The shortcut alias, e.g. `pto`. |

```text
/shortcuts.get pto
/shortcuts.get oncall
```

**Output** — Id, alias, destination URL, and description.

**Endpoint** — `POST /rest/api/v1/getshortcut`

---

#### /shortcuts.create

Create a new Go Link.

```text
/shortcuts.create --alias <alias> --url <url> [--description <text>] [--unlisted]
```

| Parameter | Description |
| --- | --- |
| `--alias` | Short alias for the link, e.g. `pto`. |
| `--url` | Destination URL. |
| `--description` | Optional description shown in search. |
| `--unlisted` | Hide from public listing. |

```text
/shortcuts.create --alias pto --url https://hr.acme.com/pto
/shortcuts.create --alias oncall --url https://wiki.acme.com/oncall --description "On-call runbook"
```

**Output** — Confirms creation with the new shortcut id.

**Endpoint** — `POST /rest/api/v1/createshortcut`

---

#### /shortcuts.update

Update an existing Go Link's alias, URL, or description.

```text
/shortcuts.update <id> [--alias <alias>] [--url <url>] [--description <text>]
```

| Parameter | Description |
| --- | --- |
| `id` | Shortcut id from `/shortcuts.list`. |
| `--alias` | New alias. |
| `--url` | New destination URL. |
| `--description` | New description. |

```text
/shortcuts.update 1 --url https://hr.acme.com/new-pto
/shortcuts.update 1 --alias vacay --description "Updated vacation policy"
```

**Output** — Confirms the update.

**Endpoint** — `POST /rest/api/v1/updateshortcut`

---

#### /shortcuts.delete

Delete a Go Link by id.

```text
/shortcuts.delete <id>
```

| Parameter | Description |
| --- | --- |
| `id` | Shortcut id from `/shortcuts.list`. |

```text
/shortcuts.delete 1
```

**Output** — Confirms deletion.

**Endpoint** — `POST /rest/api/v1/deleteshortcut`

---

---

#### /answers.list

List Q&A answers created by the current user.

```text
/answers.list
```

```text
/answers.list
```

**Output** — Each answer's id, question, and body text.

**Endpoint** — `POST /rest/api/v1/listanswers`

---

#### /answers.get

Fetch the full details of a single answer by id.

```text
/answers.get <id>
```

| Parameter | Description |
| --- | --- |
| `id` | Answer id from `/answers.list`. |

```text
/answers.get 1
```

**Output** — Question and answer body in a styled box.

**Endpoint** — `POST /rest/api/v1/getanswer`

---

#### /answers.create

Create a new Q&A answer in the knowledge base.

```text
/answers.create --question <text> --body <text> [--audience <filter>]
```

| Parameter | Description |
| --- | --- |
| `--question` | The question text. |
| `--body` | The answer body text. |
| `--audience` | Optional audience filter string. |

```text
/answers.create --question "What is our PTO policy?" --body "20 days per year."
```

**Output** — Confirms creation with the new answer id.

**Endpoint** — `POST /rest/api/v1/createanswer`

---

#### /answers.update

Edit an existing answer's question or body.

```text
/answers.update <id> [--question <text>] [--body <text>]
```

| Parameter | Description |
| --- | --- |
| `id` | Answer id from `/answers.list`. |
| `--question` | Updated question text. |
| `--body` | Updated answer body text. |

```text
/answers.update 1 --body "25 days per year effective Jan 1."
```

**Output** — Confirms the update.

**Endpoint** — `POST /rest/api/v1/editanswer`

---

#### /answers.delete

Delete an answer by id.

```text
/answers.delete <id>
```

| Parameter | Description |
| --- | --- |
| `id` | Answer id from `/answers.list`. |

```text
/answers.delete 1
```

**Output** — Confirms deletion.

**Endpoint** — `POST /rest/api/v1/deleteanswer`

---

---

#### /summarize

Ask Glean AI to summarize a document by URL or id. Optionally focus the summary with a question.

```text
/summarize [--url <url>] [--id <doc-id>] [--query <focus>]
```

| Parameter | Description |
| --- | --- |
| `--url` | Document URL to summarize. |
| `--id` | Glean document id to summarize. |
| `--query` | Optional focus question to guide the summary. |

```text
/summarize --url https://docs.acme.com/q2-plan
/summarize --id doc_123 --query "What are the key risks?"
```

**Output** — AI-generated summary in a styled box.

**Mock mode** — A URL or id from the [mock corpus](MOCK_CORPUS.md#document-inventory) summarizes to that document's own opening lines, owner, and freshness. Anything else falls back to a generic summary that echoes what you passed.

**Endpoint** — `POST /rest/api/v1/summarize`

---

---

#### /verification.list

List documents pending or due for verification.

```text
/verification.list [--count <n>]
```

| Parameter | Description |
| --- | --- |
| `--count` | Max number of items to return. Default `20`. |

```text
/verification.list
/verification.list --count 50
```

**Output** — Table of documents with their verification status (`VERIFIED` / `UNVERIFIED`), title, id, and last verified timestamp.

**Mock mode** — The six freshest [mock corpus](MOCK_CORPUS.md) documents, alternating `UNVERIFIED` and `VERIFIED`, so the queue has both states to act on.

**Endpoint** — `POST /rest/api/v1/listverifications`

---

#### /verification.verify

Mark a document as verified or unverify it.

```text
/verification.verify <doc-id> [--action VERIFY|UNVERIFY]
```

| Parameter | Description |
| --- | --- |
| `doc-id` | Glean document id. |
| `--action` | `VERIFY` (default) or `UNVERIFY`. |

```text
/verification.verify doc_123
/verification.verify doc_123 --action UNVERIFY
```

**Output** — Confirms the new verification status.

**Endpoint** — `POST /rest/api/v1/verify`

---

#### /verification.remind

Set a verification reminder for a document, optionally assigning it to someone.

```text
/verification.remind <doc-id> [--days <n>] [--assignee <email>] [--reason <text>]
```

| Parameter | Description |
| --- | --- |
| `doc-id` | Glean document id. |
| `--days` | Remind in this many days. Default `30`. |
| `--assignee` | Email of the person to assign the reminder to. |
| `--reason` | Optional reason for the reminder. |

```text
/verification.remind doc_123
/verification.remind doc_123 --days 7 --assignee alice@acme.com --reason "Quarterly review"
```

**Output** — Confirms the reminder was set.

**Endpoint** — `POST /rest/api/v1/addverificationreminder`

---

---

#### /messages.get

Retrieve a message thread from a connected datasource such as Slack or Microsoft Teams.

```text
/messages.get --id <id> --datasource <name> [--id-type <type>] [--direction BEFORE|AFTER]
```

| Parameter | Description |
| --- | --- |
| `--id` | Message id. |
| `--datasource` | Datasource name, e.g. `slack`, `msteams`. |
| `--id-type` | Id type. Default `MESSAGE_ID`. |
| `--direction` | `BEFORE` or `AFTER` — fetch surrounding thread context. |

```text
/messages.get --id 1234567890.123456 --datasource slack
/messages.get --id 1234567890.123456 --datasource slack --direction AFTER
```

**Output** — Author and text for each message in the thread.

**Mock mode** — Returns the corpus's three Slack threads (`#planning`, `#incident-checkout`, `#sales-eng`) with channel, author, and timestamp. See [the faux datasources](MOCK_CORPUS.md#the-faux-datasources).

**Endpoint** — `POST /rest/api/v1/messages`

---

---

#### /activity.report

Report a document view or edit event. Helps Glean improve search ranking and recommendations.

```text
/activity.report --url <url> [--action VIEW|EDIT]
```

| Parameter | Description |
| --- | --- |
| `--url` | URL of the document the activity occurred on. |
| `--action` | Activity type: `VIEW` (default) or `EDIT`. |

```text
/activity.report --url https://docs.acme.com/plan
/activity.report --url https://docs.acme.com/plan --action EDIT
```

**Output** — Confirms the number of events processed.

**Endpoint** — `POST /rest/api/v1/activity`

---

### Custom Metadata

The Custom Metadata API lets you attach independent structured metadata to any document already indexed in Glean — across native connectors, custom datasources, anything — without re-uploading the document. These commands hit `https://<host>/rest/api/index` and reuse the `indexing_token` configured via `/config set indexing_token`. The token must be scoped with `custommetadata:<group_name>` or `custommetadata:global_scope`.

---

#### /metadata.set-schema

Create or update the schema for a metadata group. The schema declares which keys are allowed and what type each one holds (`TEXT`, `PICKLIST`, `TEXTLIST`, or `MULTIPICKLIST`).

```text
/metadata.set-schema --group <name> (--from-file <schema.json> | --keys name:TYPE[,name2:TYPE2]) [--dry-run]
```

| Parameter | Description |
| --- | --- |
| `--group` | Metadata group name (alphanumeric). |
| `--from-file` | JSON file: a list of metadata-key dicts or `{"metadataKeys": [...]}`. |
| `--keys` | Inline keys: comma-separated `name:TYPE[:skip]` entries. |
| `--dry-run` | Print the assembled body and exit. |

```text
/metadata.set-schema --group hr --keys department:PICKLIST,region:TEXT
/metadata.set-schema --group hr --from-file ./hr-schema.json
```

**Endpoint** — `PUT /rest/api/index/custom-metadata/schema/{groupName}`

---

#### /metadata.get-schema

Fetch the current schema for a metadata group.

```text
/metadata.get-schema --group <name>
```

**Endpoint** — `GET /rest/api/index/custom-metadata/schema/{groupName}`

---

#### /metadata.delete-schema

Delete a group's schema.

```text
/metadata.delete-schema --group <name>
```

**Endpoint** — `DELETE /rest/api/index/custom-metadata/schema/{groupName}`

---

#### /metadata.attach

Attach (or replace) custom metadata on an indexed document. **Note:** this is a PUT — it replaces the full set of metadata for the `(docId, group)` pair, so include every key you want preserved.

```text
/metadata.attach --doc-id <id> --group <name> (--from-file <pairs.json> | --values name=value[,name=value]) [--dry-run]
```

| Parameter | Description |
| --- | --- |
| `--doc-id` | Glean document id (from `/docs.get` or search). |
| `--group` | Metadata group name. |
| `--from-file` | JSON file: a list of `{name, value}` entries or `{"customMetadata": [...]}`. Required for `TEXTLIST`/`MULTIPICKLIST` array values. |
| `--values` | Inline string values: `name=value,name2=value2`. `TEXT`/`PICKLIST` only. |
| `--dry-run` | Print the assembled body and exit. |

```text
/metadata.attach --doc-id ABC --group hr --values department=Engineering,region=US
/metadata.attach --doc-id ABC --group hr --from-file ./pairs.json
```

**Endpoint** — `PUT /rest/api/index/document/{docId}/custom-metadata/{groupName}`

---

#### /metadata.detach

Remove all custom metadata for a `(document, group)` pair.

```text
/metadata.detach --doc-id <id> --group <name>
```

**Endpoint** — `DELETE /rest/api/index/document/{docId}/custom-metadata/{groupName}`

---

### Scaffold

---

#### /scaffold

Generate a self-contained Python starter project for a Glean API surface. Credentials are read from `~/.gleancode/config.json` so the generated file works immediately. Generated files are stdlib-only.

```text
/scaffold <chat|search|agent> [--output <dir>]
```

| Parameter | Description |
| --- | --- |
| `template` | Which template to generate: `chat`, `search`, or `agent`. |
| `--output` | Output directory. Prompted interactively if omitted. You will be asked to confirm before a new directory is created. |

```text
/scaffold chat
/scaffold search --output ~/projects/glean-search
/scaffold agent --output ./my-agent-app
```

| Template | What it generates |
| --- | --- |
| `chat` | Interactive chat loop with single-turn CLI mode |
| `search` | Search script with `--datasource` and `--page-size` flags |
| `agent` | Lists available agents and runs one by id |

**Output** — Writes a single `.py` file to the output directory and prints the full path.

**Endpoint** — `(local, writes a standalone .py file)`

---

