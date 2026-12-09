"""In-terminal documentation for every slash command.

Each entry has:
  summary:   one-line description
  usage:     command line signature
  params:    list of (name, description)
  examples:  sample invocations
  endpoint:  the underlying Glean REST path
"""
from __future__ import annotations

from typing import Dict, List, Tuple


CommandDoc = Dict[str, object]

DOCS: Dict[str, CommandDoc] = {

    # ---------------- core shell ----------------
    "graph": {
        "summary": ("Knowledge graph over a query's result set — documents, authors, "
                    "datasources and containers, with the evidence behind every edge."),
        "usage": ("/graph <query> [--html <path>] [--page-size <n>] "
                  "[--datasource <name>] [--min-shared <n>] [--no-terms]"),
        "params": [
            ["query", "Free text query. The graph covers the documents it returns."],
            ["--html", "Write a self-contained interactive page to this path."],
            ["--page-size", "How many results to graph. Default 25."],
            ["--datasource", "Restrict the result set to one datasource."],
            ["--min-shared", "Shared terms needed before two documents are linked. Default 2."],
            ["--no-terms", "Only structural edges: author, datasource, container."],
        ],
        "examples": [
            '/graph "quarterly planning"',
            '/graph "checkout incident" --html incident-graph.html',
            '/graph "access review" --datasource confluence --min-shared 3',
        ],
        "endpoint": ("POST /rest/api/v1/search — the graph is built locally from the "
                     "results; there is no graph endpoint in the Client API."),
    },
    "help": {
        "summary": "Show help for a command, or list all commands.",
        "usage": "/help [command]",
        "params": [("command", "Optional command name. Omit to list every command.")],
        "examples": ["/help", "/help search", "/help agents.run"],
        "endpoint": "(local)",
    },
    "exit": {
        "summary": "Quit Glean Code.",
        "usage": "/exit",
        "params": [],
        "examples": ["/exit"],
        "endpoint": "(local)",
    },
    "clear": {
        "summary": "Clear the terminal screen.",
        "usage": "/clear",
        "params": [],
        "examples": ["/clear"],
        "endpoint": "(local)",
    },
    "status": {
        "summary": "Show connection status, mode and current config.",
        "usage": "/status",
        "params": [],
        "examples": ["/status"],
        "endpoint": "(local)",
    },
    "open": {
        "summary": "Open the configured Glean instance in the default web browser.",
        "usage": "/open [path] [--path <path>] [--print]",
        "params": [
            ("path",     "Optional path to append (positional). e.g. 'search' or '/docs/123'."),
            ("--path",   "Same as the positional path. Either form works."),
            ("--print",  "Print the URL instead of launching a browser. Useful over SSH."),
        ],
        "examples": [
            "/open",
            "/open search",
            "/open /docs/123",
            "/open --print",
        ],
        "endpoint": "(local — strips '-be' from instance host and opens https://<host>{path})",
    },
    "ask": {
        "summary": "Translate a natural-language request into a sequence of Glean Code slash commands using Glean's chat as the planner.",
        "usage": '/ask "<natural-language-request>"   (or shorthand: ?<request>)',
        "params": [
            ("<request>", "Plain English describing what you want to do. Multi-step requests work."),
        ],
        "examples": [
            '/ask "login into acme-be.glean.com with the stored token"',
            '?login into acme-be.glean.com, then search for "Q2 plan"',
            '?show me datasource health and start a chat',
        ],
        "endpoint": "POST /chat (Glean Assistant is used as the planner; output is parsed locally)",
    },
    "login": {
        "summary": "Sign in to Glean with browser OAuth, or store an API token for live calls.",
        "usage": "/login <hostname-or-instance-id> [--client-id <id>] [--port <n>] [--no-browser] [--act-as <email>]",
        "params": [
            ("hostname-or-instance-id", "A Glean backend hostname such as acme-be.glean.com, or an instance ID such as acme. IDs map to <id>-be.glean.com."),
            ("--instance", "Alternative named form of the hostname or instance ID."),
            ("--client-id", "Optional static OAuth client ID. DCR is used when omitted."),
            ("--port", "Optional fixed localhost callback port for redirect-URI allowlisting."),
            ("--no-browser", "Print the OAuth authorize URL instead of opening a browser."),
            ("--token", "Legacy API-token login. When provided, OAuth is not started."),
            ("--act-as", "Optional user email to impersonate via X-Glean-ActAs."),
        ],
        "examples": [
            "/login acme",
            "/login acme-be.glean.com",
            "/login --instance acme-be.glean.com --no-browser",
            "/login --instance acme-be.glean.com --token glean_tok_xxx",
        ],
        "endpoint": "(local, OAuth Authorization Code + PKCE or Authorization header)",
    },
    "logout": {
        "summary": "Remove stored credentials. Falls back to mock mode.",
        "usage": "/logout",
        "params": [],
        "examples": ["/logout"],
        "endpoint": "(local)",
    },
    "config": {
        "summary": "View or update configuration keys.",
        "usage": "/config [get <key> | set <key> <value> | list]",
        "params": [
            ("get", "Print the value of a single key."),
            ("set", "Set a key. Valid keys include instance, api_token, act_as, base_url, oauth_client_id, oauth_client_instance, oauth_scopes, redirect_port, mode, theme, default_page_size, mock_corpus_path, output (text|json), timeout (seconds per request, default 60), max_retries (retries on 429/502/503/504, default 3)."),
            ("list", "Print the full config. Literal tokens are masked, including inside saved profiles."),
        ],
        "examples": [
            "/config list",
            "/config set mode live",
            "/config set default_page_size 20",
            "/config set mock_corpus_path ~/demo-corpus.json",
            "/config set output json",
            "/config set timeout 120",
        ],
        "endpoint": "(local, ~/.gleancode/config.json)",
    },
    "profile": {
        "summary": "Save and switch between named tenant connections (instance, tokens, mode).",
        "usage": "/profile [list | save <name> | use <name> | delete <name>]",
        "params": [
            ("list", "Saved profiles; the active one is marked. The default."),
            ("save", "Store the current connection under a name, and make it active."),
            ("use", "Switch to a saved profile. The outgoing one is saved first."),
            ("delete", "Forget a saved profile. The active connection is unchanged."),
        ],
        "examples": [
            "/profile save prod",
            "/config set instance acme-sandbox",
            "/profile save sandbox",
            "/profile use prod",
        ],
        "endpoint": "(local, ~/.gleancode/config.json)",
    },
    "mode": {
        "summary": "Switch between live, mock, local and auto mode.",
        "usage": "/mode <live|mock|local|auto>",
        "params": [("value", "live forces real API calls. mock serves the built-in Acme corpus "
                             "(gdrive, confluence, jira, github, slack) offline. local answers "
                             "/search and /chat from your own indexed folders (see /personal). "
                             "auto picks live or mock based on credentials.")],
        "examples": ["/mode auto", "/mode mock", "/mode local", "/mode live"],
        "endpoint": "(local)",
    },
    "personal": {
        "summary": "Glean Personal: index local folders and search or chat against them offline.",
        "usage": "/personal <status|index|search|sources|show|related|link|purge> "
                 "[folder|query|doc] [--label <name>] [--include <globs>] [--exclude <globs>] "
                 "[--max-bytes <n>] [--reindex] [--source <label>] [--limit <n>] "
                 "[--explain] [--min-score <f>] [--top-k <n>] [--meta]",
        "params": [
            ("status",   "Database size, document and chunk counts, which text index is in use."),
            ("index",    "Walk a folder and index its files. Incremental: unchanged files are skipped."),
            ("search",   "Full-text search across everything indexed."),
            ("sources",  "List indexed folders with their counts and last-indexed time."),
            ("show",     "Print one document's metadata, sections, and extracted text."),
            ("related",  "Documents connected to this one in the content graph."),
            ("link",     "Build the content graph connecting related documents. Run after indexing."),
            ("purge",    "Delete indexed content. Confirms first. Files on disk are never touched."),
            ("--label",  "index: name for this folder, used as the datasource in results. "
                         "Defaults to the folder name."),
            ("--include", "index: comma-separated globs to index. Defaults to every supported type."),
            ("--exclude", "index: comma-separated globs to skip, on top of the built-in list."),
            ("--max-bytes", "index: skip files larger than this. Default 5 MB."),
            ("--reindex", "index: re-read every file, ignoring the content-hash shortcut."),
            ("--source", "search: restrict to one folder's label."),
            ("--explain", "search: show why each result ranked where it did \u2014 the section "
                          "that matched, how many passages, which query terms hit and which "
                          "missed, the bm25 score, and whether results are tied."),
            ("--limit",  "search/related: how many results. Defaults to default_page_size."),
            ("--min-score", "link: strength threshold, 0-1. Default 0.3. Higher is stricter."),
            ("--top-k",  "link: neighbours kept per document. Default 10. 0 keeps every "
                         "link above the threshold, which on a large folder is a lot."),
            ("--meta",   "show: print metadata and sections only, not the document text."),
        ],
        "examples": [
            "/personal index ~/Documents",
            "/personal index ~/notes --label notes --include '*.md,*.txt'",
            "/personal search \"salary bands\"",
            "/personal search \"q3 roadmap\" --source notes --limit 5",
            "/personal search \"salary bands\" --explain",
            "/personal show roadmap",
            "/personal link --min-score 0.4",
            "/personal link --top-k 5",
            "/personal related roadmap",
            "/personal purge notes",
        ],
        "endpoint": "(local \u2014 ~/.gleancode/personal.db; no network calls at all)",
    },
    "mcp": {
        "summary": "Inspect, configure, and run the bundled MCP server.",
        "usage": "/mcp <status|config|start|stop> [client] [--url] [--stdio] [--name <key>] "
                 "[--port <n>] [--host <addr>] [--transport <t>] [--mock]",
        "params": [
            ("status", "Package version, compatibility, whether a server is running, and where."),
            ("config", "Print the JSON block to paste into a client. "
                       "Optional client: claude-code, claude-desktop, cursor."),
            ("start", "Run the server detached over HTTP. stdio can't be started from "
                      "the REPL — that's the transport your MCP client spawns itself."),
            ("stop", "Terminate the server started by /mcp start."),
            ("--url", "config: emit the URL form pointing at the running server."),
            ("--stdio", "config: force the command form even while a server is running."),
            ("--name", "config: key under mcpServers. Default 'glean' — use a different one "
                       "(e.g. glean-cli) to sit alongside Glean's own hosted MCP server."),
            ("--port", f"start: bind port. Default {8787}."),
            ("--host", "start: bind address. Default 127.0.0.1 (loopback only)."),
            ("--transport", "start: streamable-http (default) or sse."),
            ("--mock", "start: serve the built-in corpus. Implied when the REPL is in mock mode."),
        ],
        "examples": [
            "/mcp status",
            "/mcp config claude-code",
            "/mcp config --name glean-cli",
            "/mcp start --port 9000",
            "/mcp config --url",
            "/mcp stop",
        ],
        "endpoint": "(local — spawns glean_mcp.py)",
    },
    "flow": {
        "summary": "Map what you have investigated: captured chats, their sources, and what connects.",
        "usage": "/flow <status|enrich|link|show|timeline|purge> [--docs <n>] [--links <n>] [--limit <n>] "
                 "[--min-score <f>] [--output <file>] [--print] [--all] [--older-than <days>]",
        "params": [
            ("status", "Capture setting, database size, and what has been recorded."),
            ("enrich", "Fetch document text for captured citations. Needed before linking."),
            ("link", "Find document and cross-session links. Run after enrich."),
            ("show", "Print sessions, their sources, and the connections between them."),
            ("timeline", "Write a self-contained HTML timeline and open it."),
            ("purge", "Delete captured data. Confirms first."),
            ("--docs", "show: documents listed per session before the rest are counted. Default 6."),
            ("--links", "show: connections drawn per session before the rest are counted. Default 3."),
            ("--limit", "enrich: how many documents to fetch. Default 50."),
            ("--min-score", "link: phrase-link threshold, 0-1. Default 0.45. Higher is stricter."),
            ("--output", "timeline: where to write the HTML. Default a temp file."),
            ("--print", "timeline: write the file without opening a browser."),
            ("--all", "purge: every instance and mode, not just the current one."),
            ("--older-than", "purge: only sessions older than this many days."),
        ],
        "examples": [
            "/flow status",
            "/flow enrich",
            "/flow link --min-score 0.6",
            "/flow show",
            "/flow show --docs 3",
            "/flow timeline --output ~/flow.html",
            "/flow purge --older-than 30",
        ],
        "endpoint": "(local — ~/.gleancode/flow.db; enrich calls /getdocuments or /summarize)",
    },
    "doctor": {
        "summary": "Run a health check on your Glean Code setup. "
                   "Inspects config, URL shape, DNS, TCP and runs a tiny auth probe.",
        "usage": "/doctor",
        "params": [],
        "examples": ["/doctor"],
        "endpoint": "(local checks + POST /rest/api/v1/search probe)",
    },
    "generate-mock-data": {
        "summary": "Write a fictional corpus shaped like chosen sources, for mock mode demos.",
        "usage": "/generate-mock-data --type <source>[,<source>...] [--count <n>] [--company <name>] "
                 "[--seed <n>] [--out <file>] [--use]",
        "params": [
            ("--type", "Sources to generate: gdrive, confluence, jira, github, slack, outlook, "
                       "gmail, sharepoint, notion, salesforce, or all. Comma-separate several."),
            ("--count", "Documents per source. Default 12, at most 200."),
            ("--company", "Fictional company name used in titles, URLs and emails. Default Northwind."),
            ("--seed", "Change it for a different corpus; the same seed always gives the same file."),
            ("--out", "Where to write. Default ~/.gleancode/mock-data/<types>.json."),
            ("--use", "Point mock_corpus_path at the new file so mock mode serves it."),
        ],
        "examples": [
            "/generate-mock-data --type outlook,sharepoint --use",
            "/generate-mock-data --type all --count 30 --company Globex",
            "/generate-mock-data --type slack --seed 7 --out ~/demo/slack.json",
        ],
        "endpoint": "(local, writes a JSON corpus file)",
    },
    "history": {
        "summary": "Show recent commands. Saved across sessions in ~/.gleancode/history, tokens masked.",
        "usage": "/history [--limit <n>] [--clear]",
        "params": [
            ("--limit", "How many entries to show. Default 20."),
            ("--clear", "Delete the saved history, on disk and in the up-arrow buffer."),
        ],
        "examples": ["/history", "/history --limit 5", "/history --clear"],
        "endpoint": "(local, ~/.gleancode/history)",
    },

    # ---------------- chat and search ----------------
    "chat": {
        "summary": "Chat with the Glean Assistant. Continues the active chat by default.",
        "usage": "/chat <message> [--new] [--chat-id <id>] [--agent <name>] [--stream]",
        "params": [
            ("message", "The user message. Wrap in quotes if it has spaces."),
            ("--new", "Start a new chat thread instead of continuing the current one."),
            ("--chat-id", "Continue a specific chat id."),
            ("--agent", "Route the turn through a named agent config."),
            ("--stream", "Print the answer as it is generated, then its citations."),
        ],
        "examples": [
            "/chat \"what did engineering ship last week?\"",
            "/chat \"summarise the Q2 plan\" --new",
            "/chat \"draft an email to Alice\" --agent sales",
            "/chat \"what changed in the release?\" --stream",
        ],
        "endpoint": "POST /rest/api/v1/chat",
    },
    "search": {
        "summary": "Search the Glean index. In mock mode, ranked against the built-in Acme corpus.",
        "usage": "/search <query> [--page-size <n>] [--datasource <name>] [--cursor <cursor>]",
        "params": [
            ("query", "Free text query."),
            ("--page-size", "Number of results. Default from config. Capped at 10 in mock mode."),
            ("--datasource", "Restrict to a single datasource. Mock corpus has gdrive, "
                             "confluence, jira, github, slack."),
            ("--cursor", "Start from a cursor a previous search returned. /more does this for you."),
        ],
        "examples": [
            "/search \"quarterly planning\"",
            "/more",
            "/search \"oncall runbook\" --datasource confluence --page-size 5",
            "/search \"checkout incident\" --datasource jira",
        ],
        "endpoint": "POST /rest/api/v1/search",
    },
    "more": {
        "summary": "Show the next page of results for the last /search.",
        "usage": "/more",
        "params": [],
        "examples": ["/search \"incident\"", "/more"],
        "endpoint": "POST /rest/api/v1/search (with the previous response's cursor)",
    },
    "chats": {
        "summary": "List saved chats, read one, or resume one as the current conversation.",
        "usage": "/chats [list | show <id> | resume [<id>]] [--limit <n>] [--last <n>]",
        "params": [
            ("list", "Saved chats, most recently updated first. The default."),
            ("show", "Print a chat's recent messages."),
            ("resume", "Continue a chat: your next message goes to it. With no id, the most recent."),
            ("--limit", "How many chats to list. Default 20."),
            ("--last", "How many messages show and resume print. Default 6."),
        ],
        "examples": ["/chats", "/chats show chat_seed0001", "/chats resume"],
        "endpoint": "POST /rest/api/v1/listchats, POST /rest/api/v1/getchat",
    },
    "datasources.list": {
        "summary": "List datasources visible to the current token. "
                   "Derived from a search facet call.",
        "usage": "/datasources.list [--with-counts] [--with-status] [--sample <n>]",
        "params": [
            ("--with-counts", "Show document counts per datasource."),
            ("--with-status", "Fetch full indexing status per datasource (requires indexing_token)."),
            ("--sample", "Sample size for the underlying search. Default 100."),
        ],
        "examples": [
            "/datasources.list",
            "/datasources.list --with-counts",
            "/datasources.list --with-status",
            "/datasources.list --with-counts --sample 200",
        ],
        "endpoint": "POST /rest/api/v1/search (facets=[datasource]) + POST /api/index/v1/debug/{ds}/status",
    },
    "datasources.status": {
        "summary": "Show full indexing status for a single datasource. Requires an indexing token.",
        "usage": "/datasources.status <datasource>",
        "params": [
            ("datasource", "Datasource name, e.g. slack, gdrive, confluence."),
        ],
        "examples": [
            "/datasources.status slack",
            "/datasources.status gdrive",
        ],
        "endpoint": "POST /api/index/v1/debug/{datasource}/status (beta)",
    },
    "indexing.rotate-token": {
        "summary": "Rotate the indexing API token secret and return the new raw secret.",
        "usage": "/indexing.rotate-token",
        "params": [],
        "examples": ["/indexing.rotate-token"],
        "endpoint": "POST /api/index/v1/rotatetoken",
    },
    "autocomplete": {
        "summary": "Get query suggestions for a partial string.",
        "usage": "/autocomplete <partial>",
        "params": [("partial", "The in-progress query.")],
        "examples": ["/autocomplete \"quart\""],
        "endpoint": "POST /rest/api/v1/autocomplete",
    },
    "recommendations": {
        "summary": "Get recommended documents for a user.",
        "usage": "/recommendations [--user <email>]",
        "params": [("--user", "Target user email. Defaults to the authenticated user.")],
        "examples": ["/recommendations", "/recommendations --user alice@acme.com"],
        "endpoint": "POST /rest/api/v1/recommendations",
    },
    "feedback": {
        "summary": "Send feedback on a result or chat turn.",
        "usage": "/feedback <tracking-token> <rating> [--comment <text>]",
        "params": [
            ("tracking-token", "The trackingToken field from a previous result."),
            ("rating", "THUMBS_UP or THUMBS_DOWN."),
            ("--comment", "Optional free text."),
        ],
        "examples": ["/feedback tok_1 THUMBS_UP --comment \"great answer\""],
        "endpoint": "POST /rest/api/v1/feedback",
    },

    # ---------------- agents and tools ----------------
    "agents.list": {
        "summary": "List agents available to the caller.",
        "usage": "/agents.list [--query <text>]",
        "params": [("--query", "Filter by name or description.")],
        "examples": ["/agents.list", "/agents.list --query sales"],
        "endpoint": "POST /rest/api/v1/agents/search",
    },
    "agents.run": {
        "summary": "Run an agent and wait for the final output.",
        "usage": "/agents.run <agent-id> <input> [--stream]",
        "params": [
            ("agent-id", "The agent id from /agents.list."),
            ("input", "Free text task or prompt."),
            ("--stream", "Print the agent's output as it is generated (POST /agents/runs/stream)."),
        ],
        "examples": [
            "/agents.run agt_research \"write a market brief on AI in banking\"",
            "/agents.run agt_research \"summarise open incidents\" --stream",
        ],
        "endpoint": "POST /rest/api/v1/agents/runs/wait (or /agents/runs/stream with --stream)",
    },
    "tools.list": {
        "summary": "List callable tools exposed to agents.",
        "usage": "/tools.list",
        "params": [],
        "examples": ["/tools.list"],
        "endpoint": "GET /rest/api/v1/tools/list",
    },
    "tools.call": {
        "summary": "Invoke a tool with a JSON argument object.",
        "usage": "/tools.call <name> <json-args>",
        "params": [
            ("name", "Tool name from /tools.list."),
            ("json-args", "JSON object of arguments, e.g. {\"query\":\"pto\"}."),
        ],
        "examples": ["/tools.call search '{\"query\":\"pto policy\"}'"],
        "endpoint": "POST /rest/api/v1/tools/call",
    },

    # ---------------- documents and people ----------------
    "docs.get": {
        "summary": "Fetch one or more documents by id or URL.",
        "usage": "/docs.get [--id <id>]... [--url <url>]...",
        "params": [
            ("--id", "Glean document id. Repeatable."),
            ("--url", "Document URL. Repeatable."),
        ],
        "examples": [
            "/docs.get --id doc_123 --id doc_456",
            "/docs.get --url https://docs.acme.com/plan",
        ],
        "endpoint": "POST /rest/api/v1/getdocuments",
    },
    "docs.permissions": {
        "summary": "Fetch the permission list for a document.",
        "usage": "/docs.permissions <doc-id>",
        "params": [("doc-id", "Glean document id.")],
        "examples": ["/docs.permissions doc_123"],
        "endpoint": "POST /rest/api/v1/getdocpermissions",
    },
    "entities.list": {
        "summary": "List entities such as people, teams or groups.",
        "usage": "/entities.list [--kind PEOPLE|TEAM|GROUP] [--page-size <n>] [--query <text>]",
        "params": [
            ("--kind", "Entity type. Default PEOPLE."),
            ("--page-size", "Number of results. Default from config."),
            ("--query", "Optional filter string."),
        ],
        "examples": ["/entities.list --kind PEOPLE --query alice"],
        "endpoint": "POST /rest/api/v1/listentities",
    },
    "people.get": {
        "summary": "Look up a person by email.",
        "usage": "/people.get <email>",
        "params": [("email", "The person's email address.")],
        "examples": ["/people.get alice@acme.com"],
        "endpoint": "POST /rest/api/v1/people",
    },

    # ---------------- announcements ----------------
    "announcements.create": {
        "summary": "Create an announcement.",
        "usage": "/announcements.create --title <text> --body <text> [--audience <filter>]",
        "params": [
            ("--title", "Headline for the announcement."),
            ("--body", "Main body text."),
            ("--audience", "Optional audience filter string."),
        ],
        "examples": ["/announcements.create --title \"All hands Friday\" --body \"10am PT\""],
        "endpoint": "POST /rest/api/v1/createannouncement",
    },
    "announcements.delete": {
        "summary": "Delete an announcement by id.",
        "usage": "/announcements.delete <id>",
        "params": [("id", "Announcement id.")],
        "examples": ["/announcements.delete ann_123"],
        "endpoint": "POST /rest/api/v1/deleteannouncement",
    },

    # ---------------- collections ----------------
    "collections.list": {
        "summary": "List collections.",
        "usage": "/collections.list",
        "params": [],
        "examples": ["/collections.list"],
        "endpoint": "POST /rest/api/v1/listcollections",
    },
    "collections.create": {
        "summary": "Create a collection.",
        "usage": "/collections.create --name <text> [--description <text>]",
        "params": [
            ("--name", "Collection name."),
            ("--description", "Optional description."),
        ],
        "examples": ["/collections.create --name Onboarding --description \"New hire docs\""],
        "endpoint": "POST /rest/api/v1/createcollection",
    },

    # ---------------- pins ----------------
    "pins.list": {
        "summary": "List pinned results.",
        "usage": "/pins.list",
        "params": [],
        "examples": ["/pins.list"],
        "endpoint": "POST /rest/api/v1/listpins",
    },
    "pins.create": {
        "summary": "Pin a URL to a query.",
        "usage": "/pins.create --query <text> --url <url>",
        "params": [
            ("--query", "Search query to pin the URL to."),
            ("--url", "Target URL."),
        ],
        "examples": ["/pins.create --query pto --url https://hr.acme.com/pto"],
        "endpoint": "POST /rest/api/v1/createpin",
    },
    "pins.delete": {
        "summary": "Remove a pinned result by id.",
        "usage": "/pins.delete <id>",
        "params": [("id", "Pin id from /pins.list.")],
        "examples": ["/pins.delete pin_1"],
        "endpoint": "POST /rest/api/v1/unpin",
    },

    # ---------------- collections delete ----------------
    "collections.delete": {
        "summary": "Delete one or more collections by id.",
        "usage": "/collections.delete <id> [<id>...]",
        "params": [("id", "Collection id(s) from /collections.list. Repeatable.")],
        "examples": ["/collections.delete 1", "/collections.delete 1 2 3"],
        "endpoint": "POST /rest/api/v1/deletecollection",
    },

    # ---------------- shortcuts ----------------
    "shortcuts.list": {
        "summary": "List Go Links (shortcuts) owned by the current user.",
        "usage": "/shortcuts.list [--query <text>] [--page-size <n>]",
        "params": [
            ("--query", "Filter shortcuts by alias or description."),
            ("--page-size", "Number of results. Default 20."),
        ],
        "examples": ["/shortcuts.list", "/shortcuts.list --query eng"],
        "endpoint": "POST /rest/api/v1/listshortcuts",
    },
    "shortcuts.get": {
        "summary": "Look up a Go Link by alias.",
        "usage": "/shortcuts.get <alias>",
        "params": [("alias", "The shortcut alias, e.g. pto.")],
        "examples": ["/shortcuts.get pto", "/shortcuts.get oncall"],
        "endpoint": "POST /rest/api/v1/getshortcut",
    },
    "shortcuts.create": {
        "summary": "Create a new Go Link.",
        "usage": "/shortcuts.create --alias <alias> --url <url> [--description <text>] [--unlisted]",
        "params": [
            ("--alias", "Short alias for the link, e.g. pto."),
            ("--url", "Destination URL."),
            ("--description", "Optional description shown in search."),
            ("--unlisted", "Hide from public listing."),
        ],
        "examples": [
            "/shortcuts.create --alias pto --url https://hr.acme.com/pto",
            "/shortcuts.create --alias oncall --url https://wiki.acme.com/oncall --description \"On-call runbook\"",
        ],
        "endpoint": "POST /rest/api/v1/createshortcut",
    },
    "shortcuts.update": {
        "summary": "Update an existing Go Link.",
        "usage": "/shortcuts.update <id> [--alias <alias>] [--url <url>] [--description <text>]",
        "params": [
            ("id", "Shortcut id from /shortcuts.list."),
            ("--alias", "New alias."),
            ("--url", "New destination URL."),
            ("--description", "New description."),
        ],
        "examples": [
            "/shortcuts.update 1 --url https://hr.acme.com/new-pto",
            "/shortcuts.update 1 --alias vacay --description \"Updated vacation policy\"",
        ],
        "endpoint": "POST /rest/api/v1/updateshortcut",
    },
    "shortcuts.delete": {
        "summary": "Delete a Go Link by id.",
        "usage": "/shortcuts.delete <id>",
        "params": [("id", "Shortcut id from /shortcuts.list.")],
        "examples": ["/shortcuts.delete 1"],
        "endpoint": "POST /rest/api/v1/deleteshortcut",
    },

    # ---------------- answers ----------------
    "answers.list": {
        "summary": "List Q&A answers created by the current user.",
        "usage": "/answers.list",
        "params": [],
        "examples": ["/answers.list"],
        "endpoint": "POST /rest/api/v1/listanswers",
    },
    "answers.get": {
        "summary": "Fetch a single answer by id.",
        "usage": "/answers.get <id>",
        "params": [("id", "Answer id from /answers.list.")],
        "examples": ["/answers.get 1"],
        "endpoint": "POST /rest/api/v1/getanswer",
    },
    "answers.create": {
        "summary": "Create a new Q&A answer.",
        "usage": "/answers.create --question <text> --body <text> [--audience <filter>]",
        "params": [
            ("--question", "The question text."),
            ("--body", "The answer body text."),
            ("--audience", "Optional audience filter string."),
        ],
        "examples": [
            "/answers.create --question \"What is our PTO policy?\" --body \"20 days per year.\"",
        ],
        "endpoint": "POST /rest/api/v1/createanswer",
    },
    "answers.update": {
        "summary": "Edit an existing answer.",
        "usage": "/answers.update <id> [--question <text>] [--body <text>]",
        "params": [
            ("id", "Answer id from /answers.list."),
            ("--question", "Updated question text."),
            ("--body", "Updated answer body text."),
        ],
        "examples": ["/answers.update 1 --body \"25 days per year effective Jan 1.\""],
        "endpoint": "POST /rest/api/v1/editanswer",
    },
    "answers.delete": {
        "summary": "Delete an answer by id.",
        "usage": "/answers.delete <id>",
        "params": [("id", "Answer id from /answers.list.")],
        "examples": ["/answers.delete 1"],
        "endpoint": "POST /rest/api/v1/deleteanswer",
    },

    # ---------------- summarize ----------------
    "summarize": {
        "summary": "Ask Glean AI to summarize a document by URL or id.",
        "usage": "/summarize [--url <url>] [--id <doc-id>] [--query <focus>]",
        "params": [
            ("--url", "Document URL to summarize."),
            ("--id", "Glean document id to summarize."),
            ("--query", "Optional focus question to guide the summary."),
        ],
        "examples": [
            "/summarize --url https://docs.acme.com/q2-plan",
            "/summarize --id doc_123 --query \"What are the key risks?\"",
        ],
        "endpoint": "POST /rest/api/v1/summarize",
    },

    # ---------------- verification ----------------
    "verification.list": {
        "summary": "List documents pending or due for verification.",
        "usage": "/verification.list [--count <n>]",
        "params": [("--count", "Max number of items to return. Default 20.")],
        "examples": ["/verification.list", "/verification.list --count 50"],
        "endpoint": "POST /rest/api/v1/listverifications",
    },
    "verification.verify": {
        "summary": "Mark a document as verified (or unverify it).",
        "usage": "/verification.verify <doc-id> [--action VERIFY|UNVERIFY]",
        "params": [
            ("doc-id", "Glean document id."),
            ("--action", "VERIFY (default) or UNVERIFY."),
        ],
        "examples": [
            "/verification.verify doc_123",
            "/verification.verify doc_123 --action UNVERIFY",
        ],
        "endpoint": "POST /rest/api/v1/verify",
    },
    "verification.remind": {
        "summary": "Set a verification reminder for a document.",
        "usage": "/verification.remind <doc-id> [--days <n>] [--assignee <email>] [--reason <text>]",
        "params": [
            ("doc-id", "Glean document id."),
            ("--days", "Remind in this many days. Default 30."),
            ("--assignee", "Email of the person to assign the reminder to."),
            ("--reason", "Optional reason for the reminder."),
        ],
        "examples": [
            "/verification.remind doc_123",
            "/verification.remind doc_123 --days 7 --assignee alice@acme.com",
        ],
        "endpoint": "POST /rest/api/v1/addverificationreminder",
    },

    # ---------------- messages ----------------
    "messages.get": {
        "summary": "Retrieve a message thread from Slack, Teams, or another datasource.",
        "usage": "/messages.get --id <id> --datasource <name> [--id-type <type>] [--direction BEFORE|AFTER]",
        "params": [
            ("--id", "Message id."),
            ("--datasource", "Datasource name, e.g. slack, msteams."),
            ("--id-type", "Id type. Default MESSAGE_ID."),
            ("--direction", "BEFORE or AFTER — fetch surrounding context."),
        ],
        "examples": [
            "/messages.get --id 1234567890.123456 --datasource slack",
            "/messages.get --id 1234567890.123456 --datasource slack --direction AFTER",
        ],
        "endpoint": "POST /rest/api/v1/messages",
    },

    # ---------------- activity ----------------
    "activity.report": {
        "summary": "Report a document view or edit event to improve search quality.",
        "usage": "/activity.report --url <url> [--action VIEW|EDIT]",
        "params": [
            ("--url", "URL of the document the activity occurred on."),
            ("--action", "Activity type: VIEW (default) or EDIT."),
        ],
        "examples": [
            "/activity.report --url https://docs.acme.com/plan",
            "/activity.report --url https://docs.acme.com/plan --action EDIT",
        ],
        "endpoint": "POST /rest/api/v1/activity",
    },

    # ---------------- insights ----------------
    "insights": {
        "summary": "Retrieve aggregate usage insights from the Glean Insights Dashboard.",
        "usage": "/insights [--assistant] [--agents] [--all] [--no-per-user] [--export <file>]",
        "params": [
            ("--assistant", "Include Assistant usage metrics "
                            "(MAU, WAU, chat messages, AI answers)."),
            ("--agents",    "Include Agents usage metrics."),
            ("--all",       "Include Overview, Assistant and Agents in one call."),
            ("--no-per-user", "Suppress per-user breakdown in the response."),
            ("--export",    "Write results to a CSV file. Columns: section, metric, value."),
        ],
        "examples": [
            "/insights",
            "/insights --all",
            "/insights --assistant",
            "/insights --agents --no-per-user",
            "/insights --all --export insights.csv",
        ],
        "endpoint": "POST /rest/api/v1/insights",
    },

    # ---------------- scaffold ----------------
    "scaffold": {
        "summary": "Generate a standalone Python starter project for a Glean API surface.",
        "usage": "/scaffold <chat|search|agent> [--output <dir>]",
        "params": [
            ("template", "Which template to generate: chat, search, or agent."),
            ("--output",  "Output directory. Prompted interactively if omitted."),
        ],
        "examples": [
            "/scaffold chat",
            "/scaffold search --output ~/projects/glean-search",
            "/scaffold agent --output ./my-agent-app",
        ],
        "endpoint": "(local, writes a standalone .py file)",
    },

    # ---------------- Indexing API: Tier 1 (read-only inspection) ----------------
    "datasources.config": {
        "summary": "Get the live configuration for a custom datasource.",
        "usage": "/datasources.config <datasource>",
        "params": [("datasource", "Datasource name (e.g. gdrive, custom1).")],
        "examples": ["/datasources.config gdrive", "/datasources.config custom1"],
        "endpoint": "POST /api/index/v1/getdatasourceconfig",
    },
    "documents.status": {
        "summary": "Get upload + indexing status for a single document.",
        "usage": "/documents.status --datasource <ds> --object-type <type> --id <doc-id>",
        "params": [
            ("--datasource",  "Datasource name."),
            ("--object-type", "Object type (e.g. Article, Case)."),
            ("--id",          "Datasource-specific document id."),
        ],
        "examples": ["/documents.status --datasource gdrive --object-type Article --id doc-1"],
        "endpoint": "POST /api/index/v1/getdocumentstatus",
    },
    "documents.count": {
        "summary": "Count uploaded documents in a custom datasource.",
        "usage": "/documents.count --datasource <ds>",
        "params": [("--datasource", "Datasource name.")],
        "examples": ["/documents.count --datasource custom1", "/documents.count gdrive"],
        "endpoint": "POST /api/index/v1/getdocumentcount",
    },
    "users.count": {
        "summary": "Count users uploaded for a custom datasource.",
        "usage": "/users.count --datasource <ds>",
        "params": [("--datasource", "Datasource name.")],
        "examples": ["/users.count --datasource custom1"],
        "endpoint": "POST /api/index/v1/getusercount",
    },
    "documents.access": {
        "summary": "Check whether a user has access to a specific document.",
        "usage": "/documents.access --datasource <ds> --object-type <type> --id <doc> --user <email>",
        "params": [
            ("--datasource",  "Datasource name."),
            ("--object-type", "Object type."),
            ("--id",          "Document id."),
            ("--user",        "User email to check (alias: --email)."),
        ],
        "examples": [
            "/documents.access --datasource gdrive --object-type Article --id doc-1 --user alice@example.com",
        ],
        "endpoint": "POST /api/index/v1/checkdocumentaccess",
    },
    "debug.document": {
        "summary": "Get debug information (status + uploaded permissions) for a document.",
        "usage": "/debug.document <datasource> <doc-id> [--object-type <type>]",
        "params": [
            ("datasource",    "Datasource name (positional)."),
            ("doc-id",        "Document id (positional)."),
            ("--object-type", "Object type. Defaults to 'Article'."),
        ],
        "examples": ["/debug.document gdrive doc-1 --object-type Article"],
        "endpoint": "POST /api/index/v1/debug/{datasource}/document",
    },
    "debug.documents": {
        "summary": "Bulk debug for multiple documents in a datasource.",
        "usage": "/debug.documents <datasource> --from-file <items.json>",
        "params": [
            ("datasource",  "Datasource name (positional)."),
            ("--from-file", "JSON array of {objectType, docId} entries."),
        ],
        "examples": ["/debug.documents gdrive --from-file ./debug-batch.json"],
        "endpoint": "POST /api/index/v1/debug/{datasource}/documents",
    },
    "debug.user": {
        "summary": "Get debug information for a user in a datasource.",
        "usage": "/debug.user <datasource> <email>",
        "params": [
            ("datasource", "Datasource name."),
            ("email",      "User email."),
        ],
        "examples": ["/debug.user gdrive alice@example.com"],
        "endpoint": "POST /api/index/v1/debug/{datasource}/user",
    },

    # ---------------- Indexing API: Tier 3 (single-record CRUD) ----------------
    "index.document": {
        "summary": "Index a single document — from a JSON body or a local file path.",
        "usage": "/index.document (--from-file <doc.json> | --path <file>) [--datasource <ds>] "
                 "[--object-type <type>] [--public | --acl-from-file <perms.json>] "
                 "[--id-prefix <s>] [--view-url-prefix <url>] [--version <n>] [--dry-run]",
        "params": [
            ("--from-file",       "JSON file containing a full DocumentDefinition request body."),
            ("--path",            "Local file path. Synthesizes a DocumentDefinition from the file."),
            ("--datasource",      "(with --path) Datasource name."),
            ("--object-type",     "(with --path) Object type (e.g. Article)."),
            ("--public",          "(with --path) Make the doc world-readable. Mutually exclusive with --acl-from-file."),
            ("--acl-from-file",   "(with --path) JSON file with a DocumentPermissionsDefinition applied to the doc."),
            ("--id-prefix",       "(with --path) String prepended to the path-derived id slug."),
            ("--view-url-prefix", "(with --path) Base URL prepended to the relative path. Defaults to file://<absolute>."),
            ("--version",         "Optional version int for optimistic concurrency."),
            ("--dry-run",         "Print the assembled request body and exit without calling the API."),
        ],
        "examples": [
            "/index.document --from-file ./doc.json",
            "/index.document --path ./README.md --datasource custom1 --object-type Article --public",
            "/index.document --path ./team/onboarding.md --datasource custom1 --object-type Article "
                "--acl-from-file ./perms.json --dry-run",
        ],
        "endpoint": "POST /api/index/v1/indexdocument",
    },
    "index.delete-document": {
        "summary": "Delete a single document by id.",
        "usage": "/index.delete-document --datasource <ds> --object-type <type> --id <doc-id> [--version <n>]",
        "params": [
            ("--datasource",  "Datasource name."),
            ("--object-type", "Object type."),
            ("--id",          "Document id."),
            ("--version",     "Optional version int."),
        ],
        "examples": ["/index.delete-document --datasource gdrive --object-type Article --id doc-1"],
        "endpoint": "POST /api/index/v1/deletedocument",
    },
    "index.permissions": {
        "summary": "Update document permissions (ACL).",
        "usage": "/index.permissions --from-file <perms.json>",
        "params": [("--from-file", "JSON file containing the UpdatePermissionsRequest body.")],
        "examples": ["/index.permissions --from-file ./perms.json"],
        "endpoint": "POST /api/index/v1/updatepermissions",
    },
    "index.user": {
        "summary": "Index a single user record.",
        "usage": "/index.user --datasource <ds> --from-file <user.json> [--version <n>]",
        "params": [
            ("--datasource", "Datasource name."),
            ("--from-file",  "JSON file containing the user object."),
            ("--version",    "Optional version int."),
        ],
        "examples": ["/index.user --datasource custom1 --from-file ./user.json"],
        "endpoint": "POST /api/index/v1/indexuser",
    },
    "index.delete-user": {
        "summary": "Delete a user from a datasource.",
        "usage": "/index.delete-user --datasource <ds> --email <email> [--version <n>]",
        "params": [
            ("--datasource", "Datasource name."),
            ("--email",      "User email."),
            ("--version",    "Optional version int."),
        ],
        "examples": ["/index.delete-user --datasource custom1 --email alice@example.com"],
        "endpoint": "POST /api/index/v1/deleteuser",
    },
    "index.group": {
        "summary": "Index a single group.",
        "usage": "/index.group --datasource <ds> --from-file <group.json> [--version <n>]",
        "params": [
            ("--datasource", "Datasource name."),
            ("--from-file",  "JSON file containing the group object."),
            ("--version",    "Optional version int."),
        ],
        "examples": ["/index.group --datasource custom1 --from-file ./group.json"],
        "endpoint": "POST /api/index/v1/indexgroup",
    },
    "index.delete-group": {
        "summary": "Delete a group from a datasource.",
        "usage": "/index.delete-group --datasource <ds> --name <group-name> [--version <n>]",
        "params": [
            ("--datasource", "Datasource name."),
            ("--name",       "Group name (alias: --group)."),
            ("--version",    "Optional version int."),
        ],
        "examples": ["/index.delete-group --datasource custom1 --name engineering"],
        "endpoint": "POST /api/index/v1/deletegroup",
    },
    "index.membership": {
        "summary": "Index a single group membership.",
        "usage": "/index.membership --datasource <ds> --from-file <membership.json> [--version <n>]",
        "params": [
            ("--datasource", "Datasource name."),
            ("--from-file",  "JSON file containing the membership object."),
            ("--version",    "Optional version int."),
        ],
        "examples": ["/index.membership --datasource custom1 --from-file ./membership.json"],
        "endpoint": "POST /api/index/v1/indexmembership",
    },
    "index.delete-membership": {
        "summary": "Delete a single group membership.",
        "usage": "/index.delete-membership --datasource <ds> --from-file <membership.json> [--version <n>]",
        "params": [
            ("--datasource", "Datasource name."),
            ("--from-file",  "JSON file describing the membership to delete."),
            ("--version",    "Optional version int."),
        ],
        "examples": ["/index.delete-membership --datasource custom1 --from-file ./membership.json"],
        "endpoint": "POST /api/index/v1/deletemembership",
    },

    # ---------------- Indexing API: Tier 5 (bulk + process-all) ----------------
    "index.documents": {
        "summary": "Index a batch of documents (paged).",
        "usage": "/index.documents --from-file <body.json>",
        "params": [("--from-file", "JSON file containing IndexDocumentsRequest.")],
        "examples": ["/index.documents --from-file ./batch.json"],
        "endpoint": "POST /api/index/v1/indexdocuments",
    },
    "index.bulk-documents": {
        "summary": "Bulk index documents — from a JSON body or by walking a local file/folder.",
        "usage": "/index.bulk-documents (--from-file <body.json> | --path <file-or-dir>) "
                 "[--datasource <ds>] [--object-type <type>] "
                 "[--public | --acl-from-file <perms.json>] "
                 "[--include <globs>] [--exclude <globs>] [--max-bytes <n>] "
                 "[--id-prefix <s>] [--view-url-prefix <url>] [--upload-id <id>] [--dry-run]",
        "params": [
            ("--from-file",       "JSON file containing the BulkIndexDocumentsRequest body."),
            ("--path",            "Local file or directory. Walks recursively for directories."),
            ("--datasource",      "(with --path) Datasource name."),
            ("--object-type",     "(with --path) Object type applied to every walked file."),
            ("--public",          "(with --path) Make all docs world-readable."),
            ("--acl-from-file",   "(with --path) JSON file with a DocumentPermissionsDefinition applied to every doc."),
            ("--include",         "(with --path) Comma-separated globs to include. Default: *.txt,*.md,*.markdown,*.html,*.htm,*.json"),
            ("--exclude",         "(with --path) Comma-separated globs to exclude. Default skips .git, node_modules, __pycache__, .DS_Store"),
            ("--max-bytes",       "(with --path) Skip files larger than this many bytes. Default 5242880 (5MB)."),
            ("--id-prefix",       "(with --path) Prefix added to each path-derived id slug."),
            ("--view-url-prefix", "(with --path) Base URL prepended to each relative path. Defaults to file:// per file."),
            ("--upload-id",       "(with --path) Override the auto-generated upload id."),
            ("--dry-run",         "Print the assembled request body and exit without calling the API."),
        ],
        "examples": [
            "/index.bulk-documents --from-file ./bulk.json",
            "/index.bulk-documents --path ./docs/ --datasource custom1 --object-type Article --public",
            "/index.bulk-documents --path ./docs/ --datasource custom1 --object-type Article "
                "--public --include '*.md,*.txt' --exclude '**/draft/**' --dry-run",
        ],
        "endpoint": "POST /api/index/v1/bulkindexdocuments",
    },
    "index.bulk-users": {
        "summary": "Bulk index users in pages.",
        "usage": "/index.bulk-users --from-file <body.json>",
        "params": [("--from-file", "JSON file containing BulkIndexUsersRequest.")],
        "examples": ["/index.bulk-users --from-file ./users.json"],
        "endpoint": "POST /api/index/v1/bulkindexusers",
    },
    "index.bulk-groups": {
        "summary": "Bulk index groups in pages.",
        "usage": "/index.bulk-groups --from-file <body.json>",
        "params": [("--from-file", "JSON file containing BulkIndexGroupsRequest.")],
        "examples": ["/index.bulk-groups --from-file ./groups.json"],
        "endpoint": "POST /api/index/v1/bulkindexgroups",
    },
    "index.bulk-memberships": {
        "summary": "Bulk index group memberships in pages.",
        "usage": "/index.bulk-memberships --from-file <body.json>",
        "params": [("--from-file", "JSON file containing BulkIndexMembershipsRequest.")],
        "examples": ["/index.bulk-memberships --from-file ./memberships.json"],
        "endpoint": "POST /api/index/v1/bulkindexmemberships",
    },
    "people.bulk-employees": {
        "summary": "Bulk index employee records (org chart).",
        "usage": "/people.bulk-employees --from-file <body.json>",
        "params": [("--from-file", "JSON file containing BulkIndexEmployeesRequest.")],
        "examples": ["/people.bulk-employees --from-file ./employees.json"],
        "endpoint": "POST /api/index/v1/bulkindexemployees",
    },
    "people.bulk-teams": {
        "summary": "Bulk index team records (org chart).",
        "usage": "/people.bulk-teams --from-file <body.json>",
        "params": [("--from-file", "JSON file containing BulkIndexTeamsRequest.")],
        "examples": ["/people.bulk-teams --from-file ./teams.json"],
        "endpoint": "POST /api/index/v1/bulkindexteams",
    },
    "shortcuts.bulk-index": {
        "summary": "Bulk index shortcuts (Indexing API — distinct from /shortcuts.* Client API).",
        "usage": "/shortcuts.bulk-index --from-file <body.json>",
        "params": [("--from-file", "JSON file containing BulkIndexShortcutsRequest.")],
        "examples": ["/shortcuts.bulk-index --from-file ./shortcuts.json"],
        "endpoint": "POST /api/index/v1/bulkindexshortcuts",
    },
    "shortcuts.upload": {
        "summary": "Upload shortcuts (Indexing API).",
        "usage": "/shortcuts.upload --from-file <body.json>",
        "params": [("--from-file", "JSON file containing UploadShortcutsRequest.")],
        "examples": ["/shortcuts.upload --from-file ./shortcuts.json"],
        "endpoint": "POST /api/index/v1/uploadshortcuts",
    },
    "people.index-employee-list": {
        "summary": "Index a list of employees (with optional per-employee versions).",
        "usage": "/people.index-employee-list --from-file <list.json>",
        "params": [("--from-file", "JSON array of employee entries, or {employees: [...]}.")],
        "examples": ["/people.index-employee-list --from-file ./employees.json"],
        "endpoint": "POST /api/index/v1/indexemployeelist",
    },
    "index.process-all-documents": {
        "summary": "Trigger processing of all uploaded documents (long-running).",
        "usage": "/index.process-all-documents [--datasource <ds>]",
        "params": [("--datasource", "Optional datasource filter.")],
        "examples": ["/index.process-all-documents", "/index.process-all-documents --datasource custom1"],
        "endpoint": "POST /api/index/v1/processalldocuments",
    },
    "index.process-all-memberships": {
        "summary": "Trigger processing of all uploaded group memberships.",
        "usage": "/index.process-all-memberships [--datasource <ds>]",
        "params": [("--datasource", "Optional datasource filter.")],
        "examples": ["/index.process-all-memberships --datasource custom1"],
        "endpoint": "POST /api/index/v1/processallmemberships",
    },
    "people.process-all-employees-teams": {
        "summary": "Trigger processing of all uploaded employees and teams.",
        "usage": "/people.process-all-employees-teams",
        "params": [],
        "examples": ["/people.process-all-employees-teams"],
        "endpoint": "POST /api/index/v1/processallemployeesandteams",
    },

    # ---------------- Custom Metadata API ----------------
    "metadata.set-schema": {
        "summary": "Create or update a custom metadata schema for a group.",
        "usage": "/metadata.set-schema --group <name> "
                 "(--from-file <schema.json> | --keys name:TYPE[,name2:TYPE2]) [--dry-run]",
        "params": [
            ("--group",     "Metadata group name (alphanumeric)."),
            ("--from-file", "JSON file: a list of metadata-key dicts or "
                            "{\"metadataKeys\": [...]}."),
            ("--keys",      "Inline keys: comma-separated 'name:TYPE[:skip]' entries. "
                            "TYPE is TEXT | PICKLIST | TEXTLIST | MULTIPICKLIST."),
            ("--dry-run",   "Print the assembled request body and exit without calling the API."),
        ],
        "examples": [
            "/metadata.set-schema --group hr --keys department:PICKLIST,region:TEXT",
            "/metadata.set-schema --group hr --from-file ./hr-schema.json",
        ],
        "endpoint": "PUT /rest/api/index/custom-metadata/schema/{groupName}",
    },
    "metadata.get-schema": {
        "summary": "Fetch the current custom metadata schema for a group.",
        "usage": "/metadata.get-schema --group <name>",
        "params": [("--group", "Metadata group name.")],
        "examples": ["/metadata.get-schema --group hr"],
        "endpoint": "GET /rest/api/index/custom-metadata/schema/{groupName}",
    },
    "metadata.delete-schema": {
        "summary": "Delete the custom metadata schema for a group.",
        "usage": "/metadata.delete-schema --group <name>",
        "params": [("--group", "Metadata group name.")],
        "examples": ["/metadata.delete-schema --group hr"],
        "endpoint": "DELETE /rest/api/index/custom-metadata/schema/{groupName}",
    },
    "metadata.attach": {
        "summary": "Attach (or replace) custom metadata on an indexed document. "
                   "PUT replaces the full set for the (docId, group) pair — include all keys.",
        "usage": "/metadata.attach --doc-id <id> --group <name> "
                 "(--from-file <pairs.json> | --values name=value[,name=value]) [--dry-run]",
        "params": [
            ("--doc-id",    "Glean document id (from /docs.get or search)."),
            ("--group",     "Metadata group name."),
            ("--from-file", "JSON file: a list of {name, value} entries or "
                            "{\"customMetadata\": [...]}. Required for TEXTLIST/MULTIPICKLIST values."),
            ("--values",    "Inline string values: 'name=value,name2=value2'. "
                            "TEXT/PICKLIST only."),
            ("--dry-run",   "Print the assembled request body and exit without calling the API."),
        ],
        "examples": [
            "/metadata.attach --doc-id ABC --group hr --values department=Engineering,region=US",
            "/metadata.attach --doc-id ABC --group hr --from-file ./pairs.json",
        ],
        "endpoint": "PUT /rest/api/index/document/{docId}/custom-metadata/{groupName}",
    },
    "metadata.detach": {
        "summary": "Remove all custom metadata for a (document, group) pair.",
        "usage": "/metadata.detach --doc-id <id> --group <name>",
        "params": [
            ("--doc-id", "Glean document id."),
            ("--group",  "Metadata group name."),
        ],
        "examples": ["/metadata.detach --doc-id ABC --group hr"],
        "endpoint": "DELETE /rest/api/index/document/{docId}/custom-metadata/{groupName}",
    },
}


COMMAND_GROUPS: List[Tuple[str, List[str]]] = [
    ("Shell",          ["help", "status", "doctor", "login", "auth", "logout", "open", "ask", "config", "profile", "mode", "mcp", "flow", "history", "generate-mock-data", "clear", "exit"]),
    ("Glean Personal", ["personal"]),
    ("Chat & Search",  ["chat", "chats", "search", "more", "datasources.list", "datasources.status", "autocomplete", "recommendations", "feedback"]),
    ("Agents & Tools", ["agents.list", "agents.run", "tools.list", "tools.call"]),
    ("Docs & People",  ["docs.get", "docs.permissions", "entities.list", "people.get"]),
    ("Shortcuts",      ["shortcuts.list", "shortcuts.get", "shortcuts.create", "shortcuts.update", "shortcuts.delete"]),
    ("Answers",        ["answers.list", "answers.get", "answers.create", "answers.update", "answers.delete"]),
    ("Summarize",      ["summarize"]),
    ("Verification",   ["verification.list", "verification.verify", "verification.remind"]),
    ("Messages",       ["messages.get"]),
    ("Activity",       ["activity.report"]),
    ("Announcements",  ["announcements.create", "announcements.delete"]),
    ("Collections",    ["collections.list", "collections.create", "collections.delete"]),
    ("Pins",           ["pins.list", "pins.create", "pins.delete"]),
    ("Indexing",       ["datasources.status", "datasources.config", "indexing.rotate-token",
                        "documents.status", "documents.count", "documents.access",
                        "users.count",
                        "debug.document", "debug.documents", "debug.user"]),
    ("Indexing — write", ["index.document", "index.delete-document", "index.permissions",
                           "index.user", "index.delete-user",
                           "index.group", "index.delete-group",
                           "index.membership", "index.delete-membership"]),
    ("Indexing — bulk",  ["index.documents", "index.bulk-documents", "index.bulk-users",
                           "index.bulk-groups", "index.bulk-memberships",
                           "shortcuts.bulk-index", "shortcuts.upload",
                           "index.process-all-documents", "index.process-all-memberships"]),
    ("Indexing — people", ["people.bulk-employees", "people.bulk-teams",
                            "people.index-employee-list",
                            "people.process-all-employees-teams"]),
    ("Custom Metadata", ["metadata.set-schema", "metadata.get-schema", "metadata.delete-schema",
                         "metadata.attach", "metadata.detach"]),
    ("Insights",       ["insights"]),
    ("Scaffold",       ["scaffold"]),
]
