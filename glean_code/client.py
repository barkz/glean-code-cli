"""Glean Client REST API wrapper.

Implements the surfaces documented at https://developers.glean.com for the
Client API. When no token is configured, the client returns realistic mock
responses so you can try every command offline.

Endpoints covered (all POST unless noted):
  /chat                      Chat with the Glean Assistant
  /search                    Search the Glean index
  /autocomplete              Query autocomplete
  /recommendations           Recommended results for a user
  /feedback                  Send feedback on a result or chat turn
  /agents/search             List or search agents
  /agents/runs/wait          Run an agent and wait for the final response
  /agents/runs/stream        Run an agent with streaming output
  /tools/list                List callable tools
  /tools/call                Invoke a tool
  /getdocuments              Fetch documents by id or URL
  /getdocpermissions         Fetch permissions for a document
  /listentities              List entities (people, teams, etc.)
  /people                    Get a person profile
  /createannouncement        Create an announcement
  /deleteannouncement        Delete an announcement
  /listcollections           List collections
  /createcollection          Create a collection
  /listpins                  List pinned results
  /pin                       Create a pinned result
  /listchats                 List the user's saved chats
  /getchat                   Fetch one chat, with its messages
"""
from __future__ import annotations

import email.utils
import json
import random
import socket
import time
import uuid
from typing import Any, Dict, Iterator, List, Optional

try:
    import urllib.request
    import urllib.error
    import urllib.parse
except Exception:  # pragma: no cover
    urllib = None  # type: ignore

from . import flow as _flow
from . import mock_corpus
from . import personal
from . import __version__
from .config import Config

# Sent on every request. Derived from the package version so a version bump
# cannot leave a stale string behind, which is exactly what happened while this
# was hardcoded as "glean-code/0.1".
USER_AGENT = f"glean-code/{__version__}"


class GleanError(Exception):
    pass


# ---------------- retries ----------------

# 429 and 503 mean the server declined the request, so sending it again cannot
# apply a write twice. 502 and 504 come from a gateway that may have passed the
# request on before failing, so they are retried only for requests that are
# safe to repeat.
RETRY_ALWAYS = frozenset({429, 503})
RETRY_IF_IDEMPOTENT = frozenset({502, 504})
MAX_BACKOFF_SECONDS = 30.0

# Client API paths that only read. Everything else (chat turns, agent runs,
# creates, feedback, tool calls) is treated as a write.
_READ_PREFIXES = (
    "/search", "/autocomplete", "/recommendations", "/agents/search",
    "/get", "/list", "/people", "/insights", "/messages", "/summarize",
)

# Patched by tests so retry paths run instantly.
_sleep = time.sleep


def _is_idempotent(method: str, path: str, surface: str) -> bool:
    if method in ("GET", "DELETE"):
        return True
    if surface == "indexing":
        # Indexing writes are upserts keyed by id; rotating the token is the
        # exception, because a second rotation invalidates the first.
        return path != "/rotatetoken"
    return path.startswith(_READ_PREFIXES)


def _retry_delay(attempt: int, retry_after: Optional[str]) -> float:
    """Seconds to wait before retry `attempt` (0-based).

    Honours Retry-After (seconds or an HTTP date), else exponential backoff
    with jitter so many clients throttled at once don't retry in lockstep.
    """
    if retry_after:
        try:
            return min(max(0.0, float(retry_after)), MAX_BACKOFF_SECONDS)
        except ValueError:
            try:
                when = email.utils.parsedate_to_datetime(retry_after)
                return min(max(0.0, when.timestamp() - time.time()), MAX_BACKOFF_SECONDS)
            except (TypeError, ValueError, OverflowError):
                pass
    base = min(MAX_BACKOFF_SECONDS, 0.5 * (2 ** attempt))
    return base / 2 + random.uniform(0, base / 2)


def _read_body(resp, label: str) -> str:
    """The whole response body, with a read timeout reported as a GleanError."""
    try:
        return resp.read().decode("utf-8")
    except (TimeoutError, socket.timeout, OSError) as e:
        raise GleanError(f"Reading the response from {label} failed: {e}") from None


# ---------------- streaming helpers ----------------

def _parse_stream_line(raw: bytes) -> Optional[Dict[str, Any]]:
    """One line of a streamed response -> its JSON object, or None to skip.

    /chat streams newline-delimited JSON; /agents/runs/stream uses server-sent
    events, where the JSON rides on `data:` lines between `id:`/`event:` lines.
    Both arrive here, so one reader serves both endpoints.
    """
    line = raw.decode("utf-8", "replace").strip()
    if not line or line.startswith((":", "id:", "event:", "retry:")):
        return None
    if line.startswith("data:"):
        line = line[5:].strip()
        if not line or line == "[DONE]":
            return None
    try:
        parsed = json.loads(line)
    except json.JSONDecodeError:
        raise GleanError(f"Malformed line in streamed response: {line[:120]}") from None
    return parsed if isinstance(parsed, dict) else None


def stream_text(event: Dict[str, Any]) -> str:
    """The user-visible text an event adds: assistant content, not progress.

    Handles both message shapes: chat's author/fragments/messageType and the
    agents API's role/content.
    """
    out: List[str] = []
    for m in event.get("messages") or []:
        if "content" in m:  # agents API
            if m.get("role", "GLEAN_AI") == "USER":
                continue
            out.extend(c.get("text", "") for c in m.get("content") or []
                       if isinstance(c, dict))
            continue
        if m.get("author") == "USER":
            continue
        if m.get("messageType") not in (None, "CONTENT"):
            continue  # UPDATE/DEBUG/... are progress, not the answer
        out.extend(f.get("text", "") for f in m.get("fragments") or []
                   if isinstance(f, dict))
    return "".join(out)


def stream_citations(event: Dict[str, Any]) -> List[Dict[str, Any]]:
    """Citations in an event: the per-message list and inline fragment ones."""
    cites: List[Dict[str, Any]] = []
    for m in event.get("messages") or []:
        cites.extend(m.get("citations") or [])
        for f in m.get("fragments") or []:
            if isinstance(f, dict) and isinstance(f.get("citation"), dict):
                cites.append(f["citation"])
    return cites


def merge_stream(events: List[Dict[str, Any]], kind: str = "chat") -> Dict[str, Any]:
    """Fold streamed events into one response, shaped like the non-stream reply.

    kind="chat" gives a ChatResponse; kind="agent" an AgentRunWaitResponse.
    This is what flow capture and --json see, so a streamed call records the
    same thing a waited one would.
    """
    text = "".join(stream_text(e) for e in events)
    if kind == "agent":
        merged: Dict[str, Any] = {"messages": [
            {"role": "GLEAN_AI", "content": [{"type": "text", "text": text}]}]}
        for e in events:
            if e.get("run"):
                merged["run"] = e["run"]
        return merged
    cites: List[Dict[str, Any]] = []
    seen = set()
    for e in events:
        for c in stream_citations(e):
            key = json.dumps(c.get("sourceDocument", c), sort_keys=True, default=str)
            if key not in seen:
                seen.add(key)
                cites.append(c)
    merged = {"messages": [{"author": "GLEAN_AI", "messageType": "CONTENT",
                            "fragments": [{"text": text}], "citations": cites}]}
    for e in events:
        if e.get("chatId"):
            merged["chatId"] = e["chatId"]
    return merged


def agent_output_text(resp: Dict[str, Any]) -> str:
    """The final answer of an agent run, from either response shape.

    The spec's AgentRunWaitResponse carries `messages` with role/content;
    `output` is accepted too so a response from an older mock still renders.
    """
    if isinstance(resp.get("output"), str):
        return resp["output"]
    texts = []
    for m in resp.get("messages") or []:
        if m.get("role", "GLEAN_AI") == "USER":
            continue
        texts.extend(c.get("text", "") for c in m.get("content") or []
                     if isinstance(c, dict) and c.get("text"))
    return "\n\n".join(texts)


class GleanClient:
    def __init__(self, config: Config):
        self.config = config
        # When a list, every response is appended to it. --json sets this to
        # print exactly what the API returned rather than the rendered view.
        self.recorded: Optional[List[Dict[str, Any]]] = None

    def _record(self, resp: Any) -> Any:
        if self.recorded is not None:
            self.recorded.append(resp)
        return resp

    def _timeout(self) -> float:
        try:
            value = float(self.config.timeout)
        except (TypeError, ValueError, AttributeError):
            return 60.0
        return value if value > 0 else 60.0

    def _max_retries(self) -> int:
        try:
            return max(0, int(self.config.max_retries))
        except (TypeError, ValueError, AttributeError):
            return 3

    def _open(self, req: "urllib.request.Request", path: str, label: str,
              surface: str = "client"):
        """urlopen with retries. Returns the open response; caller closes it.

        Only the opening is retried. A stream that fails midway is not
        replayed, because the caller has already shown part of it.
        """
        idempotent = _is_idempotent(req.get_method(), path, surface)
        retries = self._max_retries()
        attempt = 0
        while True:
            try:
                return urllib.request.urlopen(req, timeout=self._timeout())
            except urllib.error.HTTPError as e:
                retryable = e.code in RETRY_ALWAYS or (
                    idempotent and e.code in RETRY_IF_IDEMPOTENT)
                if retryable and attempt < retries:
                    retry_after = e.headers.get("Retry-After") if e.headers else None
                    e.close()
                    _sleep(_retry_delay(attempt, retry_after))
                    attempt += 1
                    continue
                body_text = e.read().decode("utf-8", "replace")
                tried = f" after {attempt + 1} attempts" if attempt else ""
                raise GleanError(f"HTTP {e.code} from {label}{tried}: {body_text}") from None
            except urllib.error.URLError as e:
                raise GleanError(f"Network error calling {label}: {e.reason}") from None
            except (TimeoutError, socket.timeout):
                # socket.timeout only became an alias of TimeoutError in 3.10.
                raise GleanError(
                    f"Timed out after {self._timeout():g}s calling {label}. "
                    "Raise it with /config set timeout <seconds>."
                ) from None

    # ---------------- low level ----------------

    def _headers(self) -> Dict[str, str]:
        h = {
            "Content-Type": "application/json",
            "Accept": "application/json",
            "User-Agent": USER_AGENT,
        }
        if self.config.effective_api_token:
            h["Authorization"] = f"Bearer {self.config.effective_api_token}"
        if self.config.act_as:
            h["X-Glean-ActAs"] = self.config.act_as
        return h

    def _capture(self, path: str, body: Dict[str, Any], resp: Dict[str, Any]) -> None:
        """Hand the exchange to the flow mapper, if capture is on for this mode.

        Every Client API call funnels through _post, so this one hook covers
        the REPL and the MCP server alike. flow.record never raises: a capture
        bug must not fail a user's command.
        """
        setting = getattr(self.config, "flow_capture", _flow.DEFAULT_CAPTURE)
        if _flow.capture_enabled(setting, self.config.effective_mode):
            _flow.record(self.config, path, body, resp)

    def _post(self, path: str, body: Dict[str, Any],
              query: Optional[Dict[str, Any]] = None,
              method: str = "POST") -> Dict[str, Any]:
        """Call a Client API endpoint.

        `query` holds parameters the spec defines as query-string rather than
        body fields; `method` covers the handful of GET endpoints. Mock and
        local dispatch stay keyed on the bare `path`, so neither is affected.
        """
        if self.config.effective_mode == "local":
            resp = _local_response(path, body)
            self._capture(path, body, resp)
            return self._record(resp)
        if self.config.effective_mode == "mock":
            mock_corpus.use_path(self.config.mock_corpus_path)
            try:
                resp = _mock_response(path, body)
            except mock_corpus.CorpusError as e:
                raise GleanError(str(e)) from None
            self._capture(path, body, resp)
            return self._record(resp)

        req = self._client_request(path, body, query, method)
        with self._open(req, path, path) as resp:
            raw = _read_body(resp, path)
        if not raw:
            return self._record({})
        try:
            parsed = json.loads(raw)
        except json.JSONDecodeError:
            raise GleanError(
                f"{path} returned a response that is not JSON: {raw[:200]}"
            ) from None
        self._capture(path, body, parsed)
        return self._record(parsed)

    def _client_request(self, path: str, body: Dict[str, Any],
                        query: Optional[Dict[str, Any]] = None,
                        method: str = "POST",
                        accept: str = "application/json") -> "urllib.request.Request":
        base = self.config.effective_base_url
        if not base:
            raise GleanError("No base URL configured. Run /login or /config set instance <name>.")
        url = f"{base}{path}"
        if query:
            pairs = {k: v for k, v in query.items() if v is not None}
            if pairs:
                url += "?" + urllib.parse.urlencode(pairs, doseq=True)
        # GET endpoints must not carry a body, or the server rejects the request.
        data = None if method == "GET" else json.dumps(body).encode("utf-8")
        headers = self._headers()
        headers["Accept"] = accept
        return urllib.request.Request(url, data=data, headers=headers, method=method)

    def _post_stream(self, path: str, body: Dict[str, Any],
                     kind: str = "chat") -> Iterator[Dict[str, Any]]:
        """Call a streaming Client API endpoint, yielding each event as it lands.

        Mock and local modes yield the same shapes in chunks, so a renderer
        written against a live stream also works offline. Once the stream is
        drained, the merged response goes to flow capture and --json, exactly
        as a non-streamed call's would.
        """
        events: List[Dict[str, Any]] = []
        mode = self.config.effective_mode
        if mode == "local":
            source: Iterator[Dict[str, Any]] = iter([_local_response(path, body)])
        elif mode == "mock":
            mock_corpus.use_path(self.config.mock_corpus_path)
            source = _mock_stream(path, body)
        else:
            source = self._live_stream(path, body)
        try:
            for event in source:
                events.append(event)
                yield event
        except mock_corpus.CorpusError as e:
            # _mock_stream is a generator, so a bad corpus file only surfaces
            # on the first iteration, here rather than where it was created.
            raise GleanError(str(e)) from None
        merged = merge_stream(events, kind=kind)
        self._capture(path, body, merged)
        self._record(merged)

    def _live_stream(self, path: str, body: Dict[str, Any]) -> Iterator[Dict[str, Any]]:
        req = self._client_request(path, body,
                                   accept="application/json, text/event-stream")
        with self._open(req, path, path) as resp:
            try:
                for raw in resp:
                    event = _parse_stream_line(raw)
                    if event is not None:
                        yield event
            except (urllib.error.URLError, OSError) as e:
                raise GleanError(f"Stream from {path} was interrupted: {e}") from None

    # ---------------- indexing API (low level) ----------------

    def _indexing_headers(self) -> Dict[str, str]:
        return {
            "Content-Type": "application/json",
            "Accept": "application/json",
            "User-Agent": USER_AGENT,
            "Authorization": f"Bearer {self.config.effective_indexing_token}",
        }

    def _indexing_post(self, path: str, body: Dict[str, Any]) -> Dict[str, Any]:
        return self._indexing_request("POST", self.config.effective_indexing_base_url, path, body)

    def _indexing_request(
        self,
        method: str,
        base: Optional[str],
        path: str,
        body: Optional[Dict[str, Any]] = None,
    ) -> Dict[str, Any]:
        if self.config.effective_mode == "local":
            raise GleanError(
                "The Indexing API pushes content into a Glean tenant, which local "
                "mode has no equivalent of. Use /personal index <folder> to add "
                "content to the local index, or /mode live to reach your tenant."
            )
        if not self.config.effective_indexing_token:
            raise GleanError(
                "No indexing token set. Add one with: /config set indexing_token <token-or-secure-ref>"
            )
        if self.config.effective_mode == "mock":
            return self._record(_mock_indexing_response(path, body or {}, method=method))
        if not base:
            raise GleanError("No instance configured for indexing API calls.")
        url = f"{base}{path}"
        data = json.dumps(body).encode("utf-8") if body is not None else None
        req = urllib.request.Request(
            url, data=data, headers=self._indexing_headers(), method=method
        )
        with self._open(req, path, f"indexing{path}", surface="indexing") as resp:
            raw = _read_body(resp, f"indexing{path}")
        try:
            return self._record(json.loads(raw) if raw else {})
        except json.JSONDecodeError:
            raise GleanError(
                f"indexing{path} returned a response that is not JSON: {raw[:200]}"
            ) from None

    def datasource_status(self, datasource: str) -> Dict[str, Any]:
        """POST /api/index/v1/debug/{datasource}/status — beta endpoint."""
        return self._indexing_post(f"/debug/{datasource}/status", {})

    def rotate_indexing_token(self) -> Dict[str, Any]:
        """POST /api/index/v1/rotatetoken — rotates the indexing token secret."""
        return self._indexing_post("/rotatetoken", {})

    # ---- Tier 1: read-only inspection ----

    def get_datasource_config(self, datasource: str) -> Dict[str, Any]:
        return self._indexing_post("/getdatasourceconfig", {"datasource": datasource})

    def get_document_status(self, datasource: str, object_type: str, doc_id: str) -> Dict[str, Any]:
        return self._indexing_post(
            "/getdocumentstatus",
            {"datasource": datasource, "objectType": object_type, "docId": doc_id},
        )

    def get_document_count(self, datasource: str) -> Dict[str, Any]:
        return self._indexing_post("/getdocumentcount", {"datasource": datasource})

    def get_user_count(self, datasource: str) -> Dict[str, Any]:
        return self._indexing_post("/getusercount", {"datasource": datasource})

    def check_document_access(self, datasource: str, object_type: str,
                              doc_id: str, user_email: str) -> Dict[str, Any]:
        return self._indexing_post("/checkdocumentaccess", {
            "datasource": datasource, "objectType": object_type,
            "docId": doc_id, "userEmail": user_email,
        })

    def debug_document(self, datasource: str, object_type: str, doc_id: str) -> Dict[str, Any]:
        return self._indexing_post(
            f"/debug/{datasource}/document",
            {"objectType": object_type, "docId": doc_id},
        )

    def debug_documents(self, datasource: str, items: List[Dict[str, Any]]) -> Dict[str, Any]:
        return self._indexing_post(
            f"/debug/{datasource}/documents",
            {"debugDocuments": items},
        )

    def debug_user(self, datasource: str, email: str) -> Dict[str, Any]:
        return self._indexing_post(f"/debug/{datasource}/user", {"email": email})

    # ---- Tier 3: single-record CRUD ----

    def index_document(self, document: Dict[str, Any],
                       version: Optional[int] = None) -> Dict[str, Any]:
        body: Dict[str, Any] = {"document": document}
        if version:
            body["version"] = version
        return self._indexing_post("/indexdocument", body)

    def delete_document(self, datasource: str, object_type: str, doc_id: str,
                        version: Optional[int] = None) -> Dict[str, Any]:
        body: Dict[str, Any] = {"datasource": datasource, "objectType": object_type, "id": doc_id}
        if version:
            body["version"] = version
        return self._indexing_post("/deletedocument", body)

    def update_permissions(self, body: Dict[str, Any]) -> Dict[str, Any]:
        return self._indexing_post("/updatepermissions", body)

    def index_user(self, datasource: str, user: Dict[str, Any],
                   version: Optional[int] = None) -> Dict[str, Any]:
        body: Dict[str, Any] = {"datasource": datasource, "user": user}
        if version:
            body["version"] = version
        return self._indexing_post("/indexuser", body)

    def delete_user(self, datasource: str, email: str,
                    version: Optional[int] = None) -> Dict[str, Any]:
        body: Dict[str, Any] = {"datasource": datasource, "email": email}
        if version:
            body["version"] = version
        return self._indexing_post("/deleteuser", body)

    def index_group(self, datasource: str, group: Dict[str, Any],
                    version: Optional[int] = None) -> Dict[str, Any]:
        body: Dict[str, Any] = {"datasource": datasource, "group": group}
        if version:
            body["version"] = version
        return self._indexing_post("/indexgroup", body)

    def delete_group(self, datasource: str, group_name: str,
                     version: Optional[int] = None) -> Dict[str, Any]:
        body: Dict[str, Any] = {"datasource": datasource, "groupName": group_name}
        if version:
            body["version"] = version
        return self._indexing_post("/deletegroup", body)

    def index_membership(self, datasource: str, membership: Dict[str, Any],
                         version: Optional[int] = None) -> Dict[str, Any]:
        body: Dict[str, Any] = {"datasource": datasource, "membership": membership}
        if version:
            body["version"] = version
        return self._indexing_post("/indexmembership", body)

    def delete_membership(self, datasource: str, membership: Dict[str, Any],
                          version: Optional[int] = None) -> Dict[str, Any]:
        body: Dict[str, Any] = {"datasource": datasource, "membership": membership}
        if version:
            body["version"] = version
        return self._indexing_post("/deletemembership", body)

    # ---- Tier 5: bulk + process-all ----

    def index_documents(self, body: Dict[str, Any]) -> Dict[str, Any]:
        return self._indexing_post("/indexdocuments", body)

    def bulk_index_documents(self, body: Dict[str, Any]) -> Dict[str, Any]:
        return self._indexing_post("/bulkindexdocuments", body)

    def bulk_index_users(self, body: Dict[str, Any]) -> Dict[str, Any]:
        return self._indexing_post("/bulkindexusers", body)

    def bulk_index_groups(self, body: Dict[str, Any]) -> Dict[str, Any]:
        return self._indexing_post("/bulkindexgroups", body)

    def bulk_index_memberships(self, body: Dict[str, Any]) -> Dict[str, Any]:
        return self._indexing_post("/bulkindexmemberships", body)

    def bulk_index_employees(self, body: Dict[str, Any]) -> Dict[str, Any]:
        return self._indexing_post("/bulkindexemployees", body)

    def bulk_index_teams(self, body: Dict[str, Any]) -> Dict[str, Any]:
        return self._indexing_post("/bulkindexteams", body)

    def bulk_index_shortcuts(self, body: Dict[str, Any]) -> Dict[str, Any]:
        return self._indexing_post("/bulkindexshortcuts", body)

    def upload_shortcuts(self, body: Dict[str, Any]) -> Dict[str, Any]:
        return self._indexing_post("/uploadshortcuts", body)

    def index_employee_list(self, employees: List[Dict[str, Any]]) -> Dict[str, Any]:
        return self._indexing_post("/indexemployeelist", {"employees": employees})

    def process_all_documents(self, datasource: Optional[str] = None) -> Dict[str, Any]:
        body: Dict[str, Any] = {}
        if datasource:
            body["datasource"] = datasource
        return self._indexing_post("/processalldocuments", body)

    def process_all_memberships(self, datasource: Optional[str] = None) -> Dict[str, Any]:
        body: Dict[str, Any] = {}
        if datasource:
            body["datasource"] = datasource
        return self._indexing_post("/processallmemberships", body)

    def process_all_employees_teams(self) -> Dict[str, Any]:
        return self._indexing_post("/processallemployeesandteams", {})

    # ---------------- custom metadata API ----------------

    def set_metadata_schema(self, group: str,
                            metadata_keys: List[Dict[str, Any]]) -> Dict[str, Any]:
        return self._indexing_request(
            "PUT", self.config.effective_metadata_base_url,
            f"/custom-metadata/schema/{group}",
            {"metadataKeys": metadata_keys},
        )

    def get_metadata_schema(self, group: str) -> Dict[str, Any]:
        return self._indexing_request(
            "GET", self.config.effective_metadata_base_url,
            f"/custom-metadata/schema/{group}",
        )

    def delete_metadata_schema(self, group: str) -> Dict[str, Any]:
        return self._indexing_request(
            "DELETE", self.config.effective_metadata_base_url,
            f"/custom-metadata/schema/{group}",
        )

    def attach_metadata(self, doc_id: str, group: str,
                        custom_metadata: List[Dict[str, Any]]) -> Dict[str, Any]:
        return self._indexing_request(
            "PUT", self.config.effective_metadata_base_url,
            f"/document/{doc_id}/custom-metadata/{group}",
            {"customMetadata": custom_metadata},
        )

    def detach_metadata(self, doc_id: str, group: str) -> Dict[str, Any]:
        return self._indexing_request(
            "DELETE", self.config.effective_metadata_base_url,
            f"/document/{doc_id}/custom-metadata/{group}",
        )

    # ---------------- chat ----------------

    @staticmethod
    def _chat_body(message: str, chat_id: Optional[str], agent: Optional[str],
                   stream: bool) -> Dict[str, Any]:
        body: Dict[str, Any] = {
            "messages": [{"author": "USER", "messageType": "CONTENT",
                          "fragments": [{"text": message}]}],
            "stream": stream,
        }
        if chat_id:
            body["chatId"] = chat_id
        if agent:
            body["agentConfig"] = {"agent": agent}
        return body

    def chat(self, message: str, chat_id: Optional[str] = None,
             agent: Optional[str] = None) -> Dict[str, Any]:
        return self._post("/chat", self._chat_body(message, chat_id, agent, False))

    def chat_stream(self, message: str, chat_id: Optional[str] = None,
                    agent: Optional[str] = None) -> Iterator[Dict[str, Any]]:
        """Yield ChatResponse lines as /chat streams them (stream: true)."""
        return self._post_stream("/chat", self._chat_body(message, chat_id, agent, True),
                                 kind="chat")

    def list_chats(self) -> Dict[str, Any]:
        """POST /listchats — the user's saved chats, newest first."""
        return self._post("/listchats", {})

    def get_chat(self, chat_id: str) -> Dict[str, Any]:
        """POST /getchat — one chat with its message history."""
        return self._post("/getchat", {"id": chat_id})

    # ---------------- search ----------------

    def search(self, query: str, page_size: int = 10,
               datasource: Optional[str] = None,
               request_options: Optional[Dict[str, Any]] = None,
               cursor: Optional[str] = None) -> Dict[str, Any]:
        body: Dict[str, Any] = {"query": query, "pageSize": page_size}
        if cursor:
            # From a previous response's `cursor`; fetches the next page.
            body["cursor"] = cursor
        if datasource:
            body["requestOptions"] = {"datasourceFilter": datasource}
        if request_options:
            body.setdefault("requestOptions", {}).update(request_options)
        return self._post("/search", body)

    def autocomplete(self, query: str) -> Dict[str, Any]:
        return self._post("/autocomplete", {"query": query})

    def list_datasources(self, sample_size: int = 100) -> Dict[str, Any]:
        """Derive the set of datasources the caller can see.

        The Glean Client REST API does not expose a dedicated 'list
        datasources' endpoint. This method runs a broad search and reads
        the datasource field (and facet counts when present) off the
        response, so it respects the caller's permissions.
        """
        body = {
            "query": "*",
            "pageSize": sample_size,
            "requestOptions": {"facetBucketSize": 50,
                                "facetFilters": [],
                                "facets": ["datasource"]},
        }
        resp = self._post("/search", body)

        sources: Dict[str, int] = {}
        # Prefer facet data if the server returned it
        for facet in (resp.get("facetResults") or []):
            if facet.get("sourceName") == "datasource" or facet.get("name") == "datasource":
                for b in facet.get("buckets", []):
                    name = b.get("value") or b.get("name")
                    if name:
                        sources[name] = int(b.get("count", 0))
                break
        # Fallback: count datasources seen in the result list
        if not sources:
            for r in resp.get("results", []):
                ds = r.get("datasource")
                if ds:
                    sources[ds] = sources.get(ds, 0) + 1
        return {"datasources": [{"name": k, "count": v}
                                 for k, v in sorted(sources.items(),
                                                    key=lambda x: -x[1])]}

    def recommendations(self, user: Optional[str] = None) -> Dict[str, Any]:
        body: Dict[str, Any] = {}
        if user:
            body["user"] = user
        return self._post("/recommendations", body)

    # Friendly aliases for the two Feedback.event values the CLI exposes.
    _FEEDBACK_EVENTS = {"THUMBS_UP": "UPVOTE", "THUMBS_DOWN": "DOWNVOTE"}

    def feedback(self, tracking_token: str, rating: str,
                 comments: Optional[str] = None,
                 category: Optional[str] = None) -> Dict[str, Any]:
        """Send feedback for a tracking token.

        `rating` accepts THUMBS_UP / THUMBS_DOWN (mapped to the spec's
        UPVOTE / DOWNVOTE) or any Feedback.event value verbatim. `event` and
        `trackingTokens` are both required by the API; `category` (SEARCH,
        CHAT, ...) is a separate enum and stays optional.
        """
        event = self._FEEDBACK_EVENTS.get(rating.upper(), rating.upper())
        body: Dict[str, Any] = {
            "event": event,
            "trackingTokens": [tracking_token],
        }
        if category:
            body["category"] = category.upper()
        if comments:
            body["manualFeedbackInfo"] = {"comments": comments}
        return self._post("/feedback", body)

    # ---------------- agents and tools ----------------

    def agents_search(self, query: Optional[str] = None) -> Dict[str, Any]:
        # The API filters agents by name; `query` is the CLI's flag name.
        return self._post("/agents/search", {"name": query or ""})

    def agent_run(self, agent_id: str, input: str) -> Dict[str, Any]:
        """POST /agents/runs/wait — block until the run finishes."""
        return self._post("/agents/runs/wait", {"agent_id": agent_id, "input": input})

    def agent_run_stream(self, agent_id: str, input: str) -> Iterator[Dict[str, Any]]:
        """POST /agents/runs/stream — yield server-sent events as the agent works."""
        return self._post_stream("/agents/runs/stream",
                                 {"agent_id": agent_id, "input": input}, kind="agent")

    def tools_list(self, tool_names: Optional[List[str]] = None) -> Dict[str, Any]:
        # GET, per the spec — the optional filter is a query parameter.
        return self._post("/tools/list", {}, method="GET",
                          query={"toolNames": tool_names} if tool_names else None)

    def tools_call(self, name: str, arguments: Dict[str, Any]) -> Dict[str, Any]:
        # The wire field is `parameters`; `arguments` is kept as the Python
        # argument name because that is what the /tools.call command calls it.
        return self._post("/tools/call", {"name": name, "parameters": arguments})

    # ---------------- documents and people ----------------

    def get_documents(self, ids: Optional[List[str]] = None,
                      urls: Optional[List[str]] = None,
                      include_content: bool = False) -> Dict[str, Any]:
        body: Dict[str, Any] = {}
        if ids:
            body["documentSpecs"] = [{"id": i} for i in ids]
        elif urls:
            body["documentSpecs"] = [{"url": u} for u in urls]
        if include_content:
            # Live Glean omits document text unless it is asked for.
            body["includeFields"] = ["DOCUMENT_CONTENT"]
        return self._post("/getdocuments", body)

    def document_permissions(self, doc_id: str) -> Dict[str, Any]:
        return self._post("/getdocpermissions", {"documentId": doc_id})

    def list_entities(self, kind: str = "PEOPLE", page_size: int = 10,
                      query: Optional[str] = None) -> Dict[str, Any]:
        body: Dict[str, Any] = {"entityType": kind, "pageSize": page_size}
        if query:
            body["query"] = query
        return self._post("/listentities", body)

    def person(self, email: str) -> Dict[str, Any]:
        return self._post("/people", {"emailIds": [email]})

    # ---------------- announcements, collections, pins ----------------

    def announcement_create(self, title: str, body_text: str,
                            audience: Optional[str] = None) -> Dict[str, Any]:
        body: Dict[str, Any] = {"title": title, "body": {"text": body_text}}
        if audience:
            body["audienceFilters"] = [{"filter": audience}]
        return self._post("/createannouncement", body)

    def announcement_delete(self, ann_id: str) -> Dict[str, Any]:
        return self._post("/deleteannouncement", {"id": ann_id})

    def collections_list(self) -> Dict[str, Any]:
        return self._post("/listcollections", {})

    def collection_create(self, name: str, description: Optional[str] = None) -> Dict[str, Any]:
        body: Dict[str, Any] = {"name": name}
        if description:
            body["description"] = description
        return self._post("/createcollection", body)

    def pins_list(self) -> Dict[str, Any]:
        return self._post("/listpins", {})

    def pin_create(self, url: Optional[str] = None, query: str = "",
                   doc_id: Optional[str] = None) -> Dict[str, Any]:
        """Pin a document as a result for one or more queries.

        The API pins by document id, while the CLI has always taken a URL, so a
        URL is resolved through /getdocuments first. Pass `doc_id` to skip that
        round trip.
        """
        if not doc_id:
            if not url:
                raise GleanError("pin_create needs either a url or a doc_id.")
            resolved = self.get_documents(urls=[url])
            docs = resolved.get("documents") or resolved.get("results") or []
            if isinstance(docs, dict):          # some tenants key by spec
                docs = list(docs.values())
            doc_id = next((d.get("id") for d in docs if isinstance(d, dict) and d.get("id")), None)
            if not doc_id:
                raise GleanError(
                    f"Could not resolve {url} to a document id, so it cannot be pinned. "
                    "Pass --doc-id instead."
                )
        return self._post("/pin", {"documentId": doc_id, "queries": [query]})

    def pin_delete(self, pin_id: str) -> Dict[str, Any]:
        return self._post("/unpin", {"id": pin_id})

    # ---------------- collections delete ----------------

    def collection_delete(self, ids: List[int]) -> Dict[str, Any]:
        return self._post("/deletecollection", {"ids": ids})

    # ---------------- shortcuts ----------------

    def shortcuts_list(self, query: Optional[str] = None,
                       page_size: int = 20) -> Dict[str, Any]:
        body: Dict[str, Any] = {"pageSize": page_size}
        if query:
            body["query"] = query
        return self._post("/listshortcuts", body)

    def shortcut_get(self, alias: str) -> Dict[str, Any]:
        return self._post("/getshortcut", {"alias": alias})

    def shortcut_create(self, alias: str, url: str,
                        description: Optional[str] = None,
                        unlisted: bool = False) -> Dict[str, Any]:
        data: Dict[str, Any] = {"inputAlias": alias, "destinationUrl": url,
                                 "unlisted": unlisted}
        if description:
            data["description"] = description
        return self._post("/createshortcut", {"data": data})

    def shortcut_update(self, shortcut_id: int,
                        alias: Optional[str] = None,
                        url: Optional[str] = None,
                        description: Optional[str] = None) -> Dict[str, Any]:
        body: Dict[str, Any] = {"id": shortcut_id}
        if alias:
            body["inputAlias"] = alias
        if url:
            body["destinationUrl"] = url
        if description is not None:
            body["description"] = description
        return self._post("/updateshortcut", body)

    def shortcut_delete(self, shortcut_id: int) -> Dict[str, Any]:
        return self._post("/deleteshortcut", {"id": shortcut_id})

    # ---------------- answers ----------------

    def answers_list(self) -> Dict[str, Any]:
        return self._post("/listanswers", {})

    def answer_get(self, answer_id: int) -> Dict[str, Any]:
        return self._post("/getanswer", {"id": answer_id})

    def answer_create(self, question: str, body_text: str,
                      audience: Optional[str] = None) -> Dict[str, Any]:
        data: Dict[str, Any] = {"question": question, "bodyText": body_text}
        if audience:
            data["audienceFilters"] = [{"filter": audience}]
        return self._post("/createanswer", {"data": data})

    def answer_update(self, answer_id: int,
                      question: Optional[str] = None,
                      body_text: Optional[str] = None) -> Dict[str, Any]:
        body: Dict[str, Any] = {"id": answer_id}
        if question:
            body["question"] = question
        if body_text:
            body["bodyText"] = body_text
        return self._post("/editanswer", body)

    def answer_delete(self, answer_id: int) -> Dict[str, Any]:
        return self._post("/deleteanswer", {"id": answer_id})

    # ---------------- summarize ----------------

    def summarize(self, url: Optional[str] = None,
                  doc_id: Optional[str] = None,
                  query: Optional[str] = None) -> Dict[str, Any]:
        body: Dict[str, Any] = {}
        if doc_id:
            body["documentSpecs"] = [{"id": doc_id}]
        elif url:
            body["documentSpecs"] = [{"url": url}]
        if query:
            body["query"] = query
        return self._post("/summarize", body)

    # ---------------- verification ----------------

    def verification_list(self, count: Optional[int] = None) -> Dict[str, Any]:
        # `count` is a query parameter in the spec, not a body field.
        return self._post("/listverifications", {},
                          query={"count": count} if count else None)

    def verification_verify(self, doc_id: str,
                             action: Optional[str] = None) -> Dict[str, Any]:
        body: Dict[str, Any] = {"documentId": doc_id}
        if action:
            body["action"] = action
        return self._post("/verify", body)

    def verification_remind(self, doc_id: str,
                             remind_in_days: Optional[int] = None,
                             assignee: Optional[str] = None,
                             reason: Optional[str] = None) -> Dict[str, Any]:
        body: Dict[str, Any] = {"documentId": doc_id}
        if remind_in_days:
            body["remindInDays"] = remind_in_days
        if assignee:
            body["assignee"] = assignee
        if reason:
            body["reason"] = reason
        return self._post("/addverificationreminder", body)

    # ---------------- messages ----------------

    def messages_get(self, msg_id: str, id_type: str,
                     datasource: str,
                     direction: Optional[str] = None) -> Dict[str, Any]:
        body: Dict[str, Any] = {"id": msg_id, "idType": id_type,
                                 "datasource": datasource}
        if direction:
            body["direction"] = direction
        return self._post("/messages", body)

    # ---------------- activity ----------------

    def activity_report(self, url: str,
                         action: str = "VIEW") -> Dict[str, Any]:
        body = {"events": [{"url": url, "action": action,
                             "timestamp": int(time.time())}]}
        return self._post("/activity", body)

    # ---------------- insights ----------------

    def insights(self, overview: bool = True, assistant: bool = False,
                 agents: bool = False, disable_per_user: bool = False,
                 locale: Optional[str] = None) -> Dict[str, Any]:
        body: Dict[str, Any] = {}
        if overview:
            body["overviewRequest"] = {}
        if assistant:
            body["assistantRequest"] = {}
        if agents:
            body["agentsRequest"] = {}
        if disable_per_user:
            body["disablePerUserInsights"] = True
        if locale:
            body["locale"] = locale
        return self._post("/insights", body)


# -------------------- mocks --------------------

def _mock_datasource_filter(body: Dict[str, Any]) -> Optional[str]:
    """Read a datasource restriction off a search body, in either shape."""
    opts = body.get("requestOptions") or {}
    ds = opts.get("datasourceFilter")
    if isinstance(ds, str) and ds:
        return ds
    for f in (opts.get("facetFilters") or []):
        if f.get("fieldName") != "datasource":
            continue
        for v in (f.get("values") or []):
            value = v.get("value") if isinstance(v, dict) else v
            if value:
                return str(value)
    return None


# Client API paths the personal index can answer. Everything else genuinely has
# no local counterpart — there are no agents, announcements or collections in a
# folder of files — and saying so beats returning a plausible-looking stub that
# an agent would treat as real.
LOCAL_PATHS = ("/search", "/chat", "/autocomplete", "/getdocuments")


def _local_response(path: str, body: Dict[str, Any]) -> Dict[str, Any]:
    """Serve a Client API call from ~/.gleancode/personal.db.

    Responses use the Client API's own shapes, so every renderer in the REPL
    and every consumer of the MCP server works unchanged — the same reason
    mock mode can reuse the whole command surface.
    """
    if path == "/search":
        wants_facets = "datasource" in (
            (body.get("requestOptions") or {}).get("facets") or []
        )
        return personal.search_response(
            body.get("query", ""),
            page_size=body.get("pageSize", 10),
            datasource=_mock_datasource_filter(body),
            facets=wants_facets,
        )
    if path == "/chat":
        try:
            message = body["messages"][-1]["fragments"][0]["text"]
        except (KeyError, IndexError, TypeError):
            message = ""
        return personal.chat_response(message, chat_id=body.get("chatId"))
    if path == "/autocomplete":
        return personal.autocomplete_response(body.get("query", ""))
    if path == "/getdocuments":
        return personal.documents_response(body)
    raise GleanError(
        f"{path} has no local equivalent. Local mode serves "
        f"{', '.join(LOCAL_PATHS)} from the personal index; use /mode live for "
        f"the rest of the Glean API, or /mode mock to explore it offline."
    )


# Chats created in mock mode this process, so /chats can list and reopen them.
# Two fictional chats are seeded so the list is never empty on a first run.
_MOCK_CHATS: Dict[str, Dict[str, Any]] = {}

_MOCK_CURSOR_PREFIX = "mock:"


def _seed_mock_chats() -> None:
    if _MOCK_CHATS:
        return
    now = int(time.time())
    for i, (cid, name, q) in enumerate((
        ("chat_seed0001", "Quarterly planning deadlines", "When do planning commitments lock?"),
        ("chat_seed0002", "On-call handoff", "What does the on-call handoff checklist cover?"),
    )):
        _MOCK_CHATS[cid] = {
            "id": cid, "name": name,
            "createTime": now - 86400 * (i + 2), "updateTime": now - 86400 * (i + 1),
            "messages": [
                {"author": "USER", "messageType": "CONTENT", "fragments": [{"text": q}]},
                _mock_chat_answer(q),
            ],
        }


def _mock_chat_answer(q: str) -> Dict[str, Any]:
    cites = mock_corpus.citations(q, 3)
    titles = ", ".join(c["sourceDocument"]["title"] for c in cites)
    return {
        "author": "GLEAN_AI",
        "messageType": "CONTENT",
        "fragments": [{"text":
            f"[mock] You asked: {q}\n\n"
            f"Drawing on {len(cites)} documents from the {mock_corpus.COMPANY} index "
            f"({titles}), here is a simulated answer. Configure a real token with "
            f"/login — or sign in with /auth login — to hit live Glean."}],
        "citations": cites,
    }


def _mock_chat(body: Dict[str, Any]) -> Dict[str, Any]:
    q = body["messages"][-1]["fragments"][0]["text"]
    chat_id = body.get("chatId") or f"chat_{uuid.uuid4().hex[:8]}"
    answer = _mock_chat_answer(q)
    now = int(time.time())
    entry = _MOCK_CHATS.setdefault(chat_id, {
        "id": chat_id, "name": q[:60], "createTime": now, "messages": []})
    entry["updateTime"] = now
    _MOCK_CHATS[chat_id] = _MOCK_CHATS.pop(chat_id)  # most recently touched last
    entry["messages"] += [
        {"author": "USER", "messageType": "CONTENT", "fragments": [{"text": q}]}, answer]
    return {"chatId": chat_id, "messages": [answer]}


def _mock_agent_text(body: Dict[str, Any]) -> str:
    return (f"[mock agent {body.get('agent_id')}] Finished task: "
            f"{(body.get('input') or '')[:60]}...")


def _mock_stream(path: str, body: Dict[str, Any]) -> Iterator[Dict[str, Any]]:
    """The mock answer, cut into word-sized events shaped like a live stream."""
    if path == "/chat":
        full = _mock_chat(body)
        msg = full["messages"][0]
        words = msg["fragments"][0]["text"].split(" ")
        for i, word in enumerate(words):
            time.sleep(0.01)
            piece = word if i == 0 else " " + word
            yield {"chatId": full["chatId"], "messages": [{
                "author": "GLEAN_AI", "messageType": "CONTENT",
                "fragments": [{"text": piece}], "hasMoreFragments": True}]}
        # Citations arrive last, as they do live, once the answer is grounded.
        yield {"chatId": full["chatId"], "messages": [{
            "author": "GLEAN_AI", "messageType": "CONTENT", "fragments": [],
            "citations": msg.get("citations") or []}]}
        return
    if path == "/agents/runs/stream":
        for i, word in enumerate(_mock_agent_text(body).split(" ")):
            time.sleep(0.01)
            yield {"messages": [{"role": "GLEAN_AI", "content": [
                {"type": "text", "text": word if i == 0 else " " + word}]}]}
        return
    yield _mock_response(path, body)


def _mock_offset(cursor: Optional[str]) -> int:
    if cursor and cursor.startswith(_MOCK_CURSOR_PREFIX):
        try:
            return max(0, int(cursor[len(_MOCK_CURSOR_PREFIX):]))
        except ValueError:
            pass
    return 0


def _mock_response(path: str, body: Dict[str, Any]) -> Dict[str, Any]:
    time.sleep(0.25)  # feel of a network call
    if path == "/chat":
        return _mock_chat(body)
    if path == "/listchats":
        _seed_mock_chats()
        # Newest first. Reversing insertion order before the stable sort
        # breaks same-second ties toward the chat touched last.
        chats = sorted(reversed(list(_MOCK_CHATS.values())),
                       key=lambda c: -c.get("updateTime", 0))
        return {"chatResults": [
            {"chat": {k: v for k, v in c.items() if k != "messages"}} for c in chats]}
    if path == "/getchat":
        _seed_mock_chats()
        chat = _MOCK_CHATS.get(body.get("id") or "")
        if chat is None:
            raise GleanError(f"HTTP 404 from /getchat: no chat with id {body.get('id')!r}")
        return {"chatResult": {"chat": chat},
                "pagination": {"hasNextPage": False, "hasPreviousPage": False}}
    if path == "/search":
        q = body.get("query", "")
        n = body.get("pageSize", 10)
        datasource = _mock_datasource_filter(body)
        wants_facets = "datasource" in (
            (body.get("requestOptions") or {}).get("facets") or []
        )
        offset = _mock_offset(body.get("cursor"))
        results, has_more = mock_corpus.search_page(
            q, page_size=n, datasource=datasource, offset=offset)
        resp: Dict[str, Any] = {"results": results, "hasMoreResults": has_more}
        if has_more:
            resp["cursor"] = f"{_MOCK_CURSOR_PREFIX}{offset + len(results)}"
        if wants_facets:
            resp["facetResults"] = [{
                "sourceName": "datasource",
                "buckets": mock_corpus.facet_buckets(datasource),
            }]
        return resp
    if path == "/autocomplete":
        q = body.get("query", "")
        return {"results": [{"suggestion": s} for s in mock_corpus.suggestions(q, 3)]}
    if path == "/recommendations":
        return {"results": mock_corpus.search("*", page_size=5)}
    if path == "/feedback":
        return {"status": "ok"}
    if path == "/agents/search":
        agents = [
            {"id": "agt_research", "name": "Research Agent",
             "description": "Deep research across company knowledge."},
            {"id": "agt_sales", "name": "Sales Assistant",
             "description": "Summarises accounts and prepares call notes."},
        ]
        # The API filters by agent name; mirror that so offline behaviour and
        # live behaviour agree.
        name = (body.get("name") or "").strip().lower()
        if name:
            agents = [a for a in agents if name in a["name"].lower()]
        return {"agents": agents}
    if path in ("/agents/runs/wait", "/agents/runs/stream"):
        # AgentRunWaitResponse, as the spec defines it: the run plus messages.
        return {
            "run": {"agent_id": body.get("agent_id"), "status": "SUCCESS"},
            "messages": [
                {"role": "USER", "content": [{"type": "text", "text": body.get("input", "")}]},
                {"role": "GLEAN_AI", "content": [{"type": "text", "text": _mock_agent_text(body)}]},
            ],
        }
    if path == "/tools/list":
        return {"tools": [
            {"name": "search", "description": "Search the company index."},
            {"name": "create_doc", "description": "Create a new document."},
        ]}
    if path == "/tools/call":
        return {"name": body.get("name"), "result": "ok",
                "output": f"[mock tool {body.get('name')}] args={body.get('parameters')}"}
    if path == "/getdocuments":
        specs = body.get("documentSpecs", [])
        docs = []
        for s in specs:
            hit = mock_corpus.find(s)
            if hit:
                doc = mock_corpus.as_document(hit)
                # Real /getdocuments returns document text; the mock used to
                # return metadata only, which left anything downstream of a
                # citation (the flow mapper especially) with nothing to read.
                doc["body"] = {"mimeType": "text/plain",
                               "textContent": mock_corpus.expand(hit["body"])}
                docs.append(doc)
                continue
            # Unknown id/url: echo it back so callers still get what they asked for.
            docs.append({"id": s.get("id") or s.get("url"),
                          "title": "Untitled document (not in the mock corpus)",
                          "url": s.get("url", "https://example.com")})
        return {"documents": docs}
    if path == "/getdocpermissions":
        doc = mock_corpus.find(body)
        owner = (doc or {}).get("author")
        roster = mock_corpus.people(4)
        perms = []
        if owner:
            perms.append({"email": owner, "role": "owner"})
        perms += [{"email": p["email"], "role": "viewer"}
                  for p in roster if p["email"] != owner]
        return {"permissions": perms}
    if path == "/listentities":
        return {"results": mock_corpus.people(int(body.get("pageSize") or 10))}
    if path == "/people":
        emails = body.get("emailIds") or []
        return mock_corpus.person(emails[0] if emails else None)
    if path == "/createannouncement":
        return {"id": f"ann_{uuid.uuid4().hex[:6]}", "status": "created"}
    if path == "/deleteannouncement":
        return {"id": body.get("id"), "status": "deleted"}
    if path == "/listcollections":
        return {"collections": [
            {"id": "col_1", "name": "Quarterly Planning", "itemCount": 6},
            {"id": "col_2", "name": "On-Call and Incidents", "itemCount": 5},
            {"id": "col_3", "name": "New Engineer Onboarding", "itemCount": 4},
        ]}
    if path == "/createcollection":
        return {"id": f"col_{uuid.uuid4().hex[:6]}", "name": body.get("name")}
    if path == "/listpins":
        return {"pins": [{"id": "pin_1", "query": "pto", "url": "https://example.com/pto"}]}
    if path == "/pin":
        return {"id": f"pin_{uuid.uuid4().hex[:6]}", "status": "created",
                "documentId": body.get("documentId"),
                "queries": body.get("queries") or []}
    if path == "/unpin":
        return {"id": body.get("id"), "status": "unpinned"}
    if path == "/deletecollection":
        return {"ids": body.get("ids"), "status": "deleted"}
    if path == "/listshortcuts":
        q = body.get("query", "")
        return {"shortcuts": [
            {"id": 1, "inputAlias": "pto", "destinationUrl": "https://hr.acme.com/pto",
             "description": "PTO policy"},
            {"id": 2, "inputAlias": "oncall", "destinationUrl": "https://wiki.acme.com/oncall",
             "description": "On-call runbook"},
        ] if not q else [
            {"id": 1, "inputAlias": q, "destinationUrl": f"https://acme.com/{q}",
             "description": f"Shortcut for {q}"}
        ]}
    if path == "/getshortcut":
        alias = body.get("alias", "")
        return {"shortcut": {"id": 1, "inputAlias": alias,
                              "destinationUrl": f"https://acme.com/{alias}",
                              "description": f"Shortcut for {alias}"}}
    if path == "/createshortcut":
        data = body.get("data", {})
        return {"id": int(uuid.uuid4().int % 10000),
                "inputAlias": data.get("inputAlias"),
                "destinationUrl": data.get("destinationUrl"),
                "status": "created"}
    if path == "/updateshortcut":
        return {"id": body.get("id"), "status": "updated"}
    if path == "/deleteshortcut":
        return {"id": body.get("id"), "status": "deleted"}
    if path == "/listanswers":
        return {"answers": [
            {"id": 1, "question": "What is our PTO policy?",
             "bodyText": "Employees get 20 days of PTO per year."},
            {"id": 2, "question": "Where is the oncall runbook?",
             "bodyText": "See go/oncall for the full runbook."},
        ]}
    if path == "/getanswer":
        return {"answer": {"id": body.get("id"),
                           "question": "Mock question?",
                           "bodyText": "Mock answer body."}}
    if path == "/createanswer":
        data = body.get("data", {})
        return {"id": int(uuid.uuid4().int % 10000),
                "question": data.get("question"),
                "status": "created"}
    if path == "/editanswer":
        return {"id": body.get("id"), "status": "updated"}
    if path == "/deleteanswer":
        return {"id": body.get("id"), "status": "deleted"}
    if path == "/summarize":
        specs = body.get("documentSpecs") or []
        spec = specs[0] if specs else {}
        src = spec.get("url") or spec.get("id") or "the document"
        doc = mock_corpus.find(spec)
        if doc:
            return {"summary": f"[mock] {mock_corpus.summarize(doc)}"}
        return {"summary": f"[mock] This is a summary of {src}. "
                           "Configure a real token with /login to get a live summary."}
    if path == "/listverifications":
        # Alternate verified / unverified over the freshest corpus documents.
        out = []
        for i, r in enumerate(mock_corpus.search("*", page_size=6)):
            verified = i % 2 == 1
            out.append({
                "documentId": r["id"],
                "title": r["title"],
                "url": r["url"],
                "datasource": r["datasource"],
                "lastVerifiedTs": (int(time.time()) - 86400 * 30) if verified else None,
                "status": "VERIFIED" if verified else "UNVERIFIED",
            })
        return {"verifications": out}
    if path == "/verify":
        return {"documentId": body.get("documentId"), "status": "VERIFIED"}
    if path == "/addverificationreminder":
        return {"documentId": body.get("documentId"), "status": "reminder_set"}
    if path == "/messages":
        thread = mock_corpus.rank("thread", datasource="slack")
        return {"messages": [
            {"id": body.get("id") or d["id"],
             "text": mock_corpus.expand(d["body"]),
             "channel": d.get("container", ""),
             "author": d.get("author", ""),
             "timestampMillis": (int(time.time()) - 86400 * int(d.get("updated_days_ago", 0))) * 1000}
            for d in thread[:3]
        ]}
    if path == "/activity":
        return {"status": "ok", "processed": len(body.get("events", []))}
    if path == "/insights":
        resp: Dict[str, Any] = {}
        if "overviewRequest" in body:
            resp["overviewResponse"] = {
                "monthlyActiveUsers": 312,
                "weeklyActiveUsers": 148,
                "employeeCount": 520,
                "totalSignups": 401,
                "searchSessionSatisfaction": 0.87,
                "lastUpdatedTs": int(time.time()) - 3600,
                "searchDatasourceCounts": {
                    "gdrive": 1840, "confluence": 920,
                    "slack": 610, "jira": 430,
                },
            }
        if "assistantRequest" in body:
            resp["assistantResponse"] = {
                "monthlyActiveUsers": 198,
                "weeklyActiveUsers": 94,
                "lastUpdatedTs": int(time.time()) - 3600,
            }
        if "agentsRequest" in body:
            resp["agentsResponse"] = {
                "monthlyActiveUsers": 67,
                "weeklyActiveUsers": 31,
                "lastUpdatedTs": int(time.time()) - 3600,
            }
        return resp
    return {"mock": True, "path": path, "body": body}


def _mock_indexing_response(path: str, body: Dict[str, Any],
                            method: str = "POST") -> Dict[str, Any]:
    time.sleep(0.15)
    now = int(time.time())

    # ---- read-only / debug ----
    if path.endswith("/status") and path.startswith("/debug/"):
        return {
            "datasourceStatusOverview": "OK",
            "documents": {"uploadedCount": 12450, "indexedCount": 12318,
                          "lastIndexedTs": now, "lastUploadedTs": now - 600},
            "users": {"uploadedCount": 980, "indexedCount": 980, "lastUploadedTs": now - 3600},
            "groups": {"uploadedCount": 64, "indexedCount": 64},
            "memberships": {"uploadedCount": 4210, "indexedCount": 4210},
            "recentEvents": [
                {"ts": now - 300,  "type": "INDEX_BATCH", "status": "SUCCESS", "count": 218},
                {"ts": now - 1200, "type": "INDEX_BATCH", "status": "SUCCESS", "count": 184},
            ],
        }
    if path.startswith("/debug/") and path.endswith("/document"):
        return {
            "status": {"uploadStatus": "UPLOADED",
                       "lastUploadedAt": now - 600,
                       "lastIndexedAt": now - 540,
                       "errors": []},
            "uploadedPermissions": {"allowedUsers": ["alice@example.com"],
                                     "allowedGroups": ["engineering"]},
        }
    if path.startswith("/debug/") and path.endswith("/documents"):
        items = body.get("debugDocuments") or []
        return {"debugResults": [{
            "docId": d.get("docId", ""),
            "objectType": d.get("objectType", ""),
            "debugInfo": {"status": {"uploadStatus": "UPLOADED",
                                      "lastUploadedAt": now - 600}},
        } for d in items]}
    if path.startswith("/debug/") and path.endswith("/user"):
        return {
            "status": {"uploadStatus": "UPLOADED", "lastUploadedAt": now - 1800},
            "uploadedGroups": [{"name": "engineering"}, {"name": "all-hands"}],
        }

    if path == "/getdatasourceconfig":
        return {"datasource": body.get("datasource"),
                "displayName": (body.get("datasource") or "").title(),
                "objectDefinitions": [
                    {"name": "Article",   "displayLabel": "Article"},
                    {"name": "Comment",   "displayLabel": "Comment"},
                ],
                "isUserReferencedByEmail": True,
                "trustedDomains": ["example.com"],
                "iconUrl": "https://example.com/icon.png",
                "datasourceCategory": "PUBLISHED_CONTENT"}
    if path == "/getdocumentstatus":
        return {"uploadStatus": "UPLOADED",
                "lastUploadedAt": now - 600,
                "lastIndexedAt": now - 540,
                "indexingErrors": []}
    if path == "/getdocumentcount":
        return {"documentCount": 12450}
    if path == "/getusercount":
        return {"userCount": 980}
    if path == "/checkdocumentaccess":
        return {"hasAccess": True}

    # ---- custom metadata API ----
    if path.startswith("/custom-metadata/schema/"):
        group = path.rsplit("/", 1)[-1]
        if method == "GET":
            return {"group": group,
                    "metadataKeys": [
                        {"name": "department", "propertyType": "PICKLIST"},
                        {"name": "region",     "propertyType": "TEXT"},
                    ]}
        keys = body.get("metadataKeys") or []
        return {"status": "ACCEPTED", "group": group,
                "metadataKeysAccepted": len(keys)}
    if path.startswith("/document/") and "/custom-metadata/" in path:
        items = body.get("customMetadata") or []
        return {"status": "ACCEPTED",
                "metadataAccepted": len(items)}

    # ---- write / bulk / process — ack-style ----
    if path.startswith("/bulkindex") or path == "/uploadshortcuts":
        return {"uploadId": body.get("uploadId") or f"upload_{now}",
                "ack": True}
    if path == "/indexdocuments":
        return {"uploadId": body.get("uploadId") or f"upload_{now}",
                "documentsAccepted": len(body.get("documents") or [])}
    if path == "/indexemployeelist":
        return {"employeesAccepted": len(body.get("employees") or [])}
    if path.startswith("/processall"):
        return {"status": "STARTED", "datasource": body.get("datasource")}
    if path.startswith("/index") or path.startswith("/delete") or path == "/updatepermissions":
        return {"status": "ACCEPTED"}

    return {"mock": True, "path": path, "body": body}
