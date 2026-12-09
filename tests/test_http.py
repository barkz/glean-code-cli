"""The live HTTP path: retries, timeouts and streaming.

These run against a real HTTP server on 127.0.0.1 started per test, so the
socket handling, chunked reads and header parsing are exercised for real
rather than through a patched urlopen. Nothing leaves the machine.
"""
import io
import json
import sys
import threading
import unittest
from contextlib import redirect_stderr, redirect_stdout
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).parent.parent))

from glean_code import client as client_mod
from glean_code.client import (
    GleanClient, GleanError, _is_idempotent, _parse_stream_line, _retry_delay,
    merge_stream, stream_citations, stream_text,
)
from glean_code.commands import HANDLERS, Session
from glean_code.config import Config


class _Server:
    """A scripted server: each request pops the next (status, headers, body) reply."""

    def __init__(self, replies):
        self.replies = list(replies)
        self.requests = []
        outer = self

        class Handler(BaseHTTPRequestHandler):
            def do_POST(self):
                length = int(self.headers.get("Content-Length") or 0)
                outer.requests.append({
                    "path": self.path,
                    "accept": self.headers.get("Accept"),
                    "body": json.loads(self.rfile.read(length) or b"{}"),
                })
                status, headers, body = outer.replies.pop(0)
                self.send_response(status)
                for k, v in headers.items():
                    self.send_header(k, v)
                self.send_header("Content-Length", str(len(body)))
                self.end_headers()
                self.wfile.write(body)

            def log_message(self, *a):
                pass

        self.httpd = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
        self.url = f"http://127.0.0.1:{self.httpd.server_address[1]}/rest/api/v1"
        self.thread = threading.Thread(target=self.httpd.serve_forever,
                                       kwargs={"poll_interval": 0.02}, daemon=True)

    def __enter__(self):
        self.thread.start()
        return self

    def __exit__(self, *exc):
        self.httpd.shutdown()
        self.httpd.server_close()


def _live_client(server, **cfg):
    config = Config(mode="live", base_url=server.url, api_token="tok", **cfg)
    return GleanClient(config)


def _json(obj, status=200, headers=None):
    return (status, {"Content-Type": "application/json", **(headers or {})},
            json.dumps(obj).encode())


class TestRetries(unittest.TestCase):
    def setUp(self):
        self.sleeps = []
        patcher = patch.object(client_mod, "_sleep", self.sleeps.append)
        patcher.start()
        self.addCleanup(patcher.stop)

    def test_429_is_retried_and_then_succeeds(self):
        with _Server([_json({"e": 1}, 429), _json({"results": []})]) as srv:
            resp = _live_client(srv).search("q")
        self.assertEqual(resp, {"results": []})
        self.assertEqual(len(srv.requests), 2)
        self.assertEqual(len(self.sleeps), 1)

    def test_retry_after_seconds_is_honoured(self):
        with _Server([_json({}, 503, {"Retry-After": "2"}), _json({"ok": True})]) as srv:
            _live_client(srv).search("q")
        self.assertEqual(self.sleeps, [2.0])

    def test_gives_up_after_max_retries_and_says_so(self):
        with _Server([_json({"e": "busy"}, 503)] * 3) as srv:
            with self.assertRaises(GleanError) as ctx:
                _live_client(srv, max_retries=2).search("q")
        self.assertIn("HTTP 503", str(ctx.exception))
        self.assertIn("after 3 attempts", str(ctx.exception))
        self.assertEqual(len(srv.requests), 3)

    def test_zero_retries_disables_retrying(self):
        with _Server([_json({}, 429)]) as srv:
            with self.assertRaises(GleanError):
                _live_client(srv, max_retries=0).search("q")
        self.assertEqual(len(srv.requests), 1)

    def test_a_400_is_never_retried(self):
        with _Server([_json({"e": "bad"}, 400)]) as srv:
            with self.assertRaises(GleanError) as ctx:
                _live_client(srv).search("q")
        self.assertIn("HTTP 400", str(ctx.exception))
        self.assertEqual(len(srv.requests), 1)

    def test_a_gateway_504_is_retried_for_a_read(self):
        with _Server([_json({}, 504), _json({"results": []})]) as srv:
            _live_client(srv).search("q")
        self.assertEqual(len(srv.requests), 2)

    def test_a_gateway_504_is_not_retried_for_a_write(self):
        # The gateway may already have passed a write on; repeating it could
        # create a second announcement.
        with _Server([_json({}, 504)]) as srv:
            with self.assertRaises(GleanError):
                _live_client(srv).announcement_create("t", "b")
        self.assertEqual(len(srv.requests), 1)

    def test_non_json_reply_is_a_clean_error(self):
        with _Server([(200, {"Content-Type": "text/html"}, b"<html>proxy</html>")]) as srv:
            with self.assertRaises(GleanError) as ctx:
                _live_client(srv).search("q")
        self.assertIn("not JSON", str(ctx.exception))


class TestRetryPolicy(unittest.TestCase):
    def test_reads_and_writes_are_told_apart(self):
        self.assertTrue(_is_idempotent("POST", "/search", "client"))
        self.assertTrue(_is_idempotent("POST", "/getdocuments", "client"))
        self.assertTrue(_is_idempotent("GET", "/tools/list", "client"))
        self.assertFalse(_is_idempotent("POST", "/chat", "client"))
        self.assertFalse(_is_idempotent("POST", "/createannouncement", "client"))
        self.assertTrue(_is_idempotent("POST", "/indexdocument", "indexing"))
        self.assertFalse(_is_idempotent("POST", "/rotatetoken", "indexing"))

    def test_backoff_grows_and_is_capped(self):
        with patch("glean_code.client.random.uniform", side_effect=lambda a, b: b):
            delays = [_retry_delay(n, None) for n in range(10)]
        self.assertEqual(delays[:3], [0.5, 1.0, 2.0])
        self.assertEqual(max(delays), client_mod.MAX_BACKOFF_SECONDS)

    def test_retry_after_is_capped_and_never_negative(self):
        self.assertEqual(_retry_delay(0, "9999"), client_mod.MAX_BACKOFF_SECONDS)
        self.assertEqual(_retry_delay(0, "-5"), 0.0)

    def test_a_retry_after_date_in_the_past_means_no_wait(self):
        self.assertEqual(_retry_delay(0, "Wed, 21 Oct 2015 07:28:00 GMT"), 0.0)

    def test_a_socket_timeout_becomes_a_glean_error_with_a_hint(self):
        import socket
        c = GleanClient(Config(mode="live", base_url="http://127.0.0.1:9", api_token="t"))
        with patch("glean_code.client.urllib.request.urlopen",
                   side_effect=socket.timeout("timed out")):
            with self.assertRaises(GleanError) as ctx:
                c.search("q")
        self.assertIn("/config set timeout", str(ctx.exception))

    def test_timeout_comes_from_config(self):
        c = GleanClient(Config(timeout=5))
        self.assertEqual(c._timeout(), 5.0)
        self.assertEqual(GleanClient(Config(timeout="junk"))._timeout(), 60.0)


class TestStreaming(unittest.TestCase):
    """The two wire formats Glean streams in, read off a real socket."""

    CHAT_LINES = [
        {"chatId": "c1", "messages": [{"author": "GLEAN_AI", "messageType": "UPDATE",
                                       "fragments": [{"text": "Searching..."}]}]},
        {"chatId": "c1", "messages": [{"author": "GLEAN_AI", "messageType": "CONTENT",
                                       "fragments": [{"text": "Hello"}]}]},
        {"chatId": "c1", "messages": [{"author": "GLEAN_AI", "messageType": "CONTENT",
                                       "fragments": [{"text": ", world"}],
                                       "citations": [{"sourceDocument": {
                                           "title": "Doc", "url": "https://x/doc"}}]}]},
    ]

    def _ndjson(self):
        body = "\n".join(json.dumps(line) for line in self.CHAT_LINES).encode() + b"\n"
        return (200, {"Content-Type": "application/json"}, body)

    def test_chat_ndjson_yields_each_line(self):
        with _Server([self._ndjson()]) as srv:
            events = list(_live_client(srv).chat_stream("hi"))
        self.assertEqual(len(events), 3)
        self.assertEqual("".join(stream_text(e) for e in events), "Hello, world")
        self.assertTrue(srv.requests[0]["body"]["stream"])
        self.assertIn("text/event-stream", srv.requests[0]["accept"])

    def test_agent_sse_yields_data_payloads(self):
        sse = (
            'id: 1\nevent: message\ndata: {"messages":[{"role":"GLEAN_AI","content":[{"text":"Hel","type":"text"}]}]}\n\n'
            'id: 2\nevent: message\ndata: {"messages":[{"role":"GLEAN_AI","content":[{"text":"lo","type":"text"}]}]}\n\n'
        ).encode()
        with _Server([(200, {"Content-Type": "text/event-stream"}, sse)]) as srv:
            events = list(_live_client(srv).agent_run_stream("agt", "go"))
        self.assertEqual("".join(stream_text(e) for e in events), "Hello")
        self.assertEqual(srv.requests[0]["path"], "/rest/api/v1/agents/runs/stream")

    def test_stream_error_before_the_first_byte_is_a_glean_error(self):
        with _Server([_json({"e": "nope"}, 401)]) as srv:
            with self.assertRaises(GleanError) as ctx:
                list(_live_client(srv).chat_stream("hi"))
        self.assertIn("HTTP 401", str(ctx.exception))

    def test_chat_stream_command_prints_text_and_citations(self):
        with _Server([self._ndjson()]) as srv:
            s = Session(Config(mode="live", base_url=srv.url, api_token="tok"))
            out = io.StringIO()
            with redirect_stdout(out), redirect_stderr(out), \
                    patch("glean_code.ui.supports_colour", return_value=False):
                HANDLERS["chat"](s, ["hi"], {"stream": True})
        text = out.getvalue()
        self.assertIn("Hello, world", text)
        self.assertNotIn("Searching...", text)  # progress, not the answer
        self.assertIn("https://x/doc", text)
        self.assertEqual(s.current_chat_id, "c1")

    def test_json_mode_prints_the_merged_stream(self):
        from glean_code.commands import dispatch
        with _Server([_json({"chatId": "c1", "messages": []})]) as srv:
            s = Session(Config(mode="live", base_url=srv.url, api_token="tok"))
            out, err = io.StringIO(), io.StringIO()
            with redirect_stdout(out), redirect_stderr(err):
                ok = dispatch(s, "/chat hi --stream --json")
        self.assertTrue(ok)
        # --json drops --stream: one waited call, its response printed whole.
        self.assertFalse(srv.requests[0]["body"]["stream"])
        self.assertEqual(json.loads(out.getvalue())["chatId"], "c1")


class TestStreamHelpers(unittest.TestCase):
    def test_parse_skips_sse_framing_and_blank_lines(self):
        for raw in (b"", b"\n", b"id: 3\n", b"event: message\n", b": keepalive\n",
                    b"data: [DONE]\n"):
            self.assertIsNone(_parse_stream_line(raw))
        self.assertEqual(_parse_stream_line(b'data: {"a": 1}\n'), {"a": 1})
        self.assertEqual(_parse_stream_line(b'{"a": 2}\n'), {"a": 2})

    def test_parse_rejects_garbage(self):
        with self.assertRaises(GleanError):
            _parse_stream_line(b"not json at all\n")

    def test_user_turns_are_not_echoed(self):
        event = {"messages": [{"author": "USER", "fragments": [{"text": "my q"}]},
                              {"role": "USER", "content": [{"text": "my q"}]}]}
        self.assertEqual(stream_text(event), "")

    def test_inline_fragment_citations_are_collected(self):
        event = {"messages": [{"fragments": [{"citation": {"sourceDocument": {"url": "u"}}}]}]}
        self.assertEqual(stream_citations(event), [{"sourceDocument": {"url": "u"}}])

    def test_merge_deduplicates_citations_and_keeps_chat_id(self):
        cite = {"sourceDocument": {"title": "D", "url": "u"}}
        events = [
            {"chatId": "c9", "messages": [{"fragments": [{"text": "a"}], "citations": [cite]}]},
            {"messages": [{"fragments": [{"text": "b"}], "citations": [cite]}]},
        ]
        merged = merge_stream(events)
        self.assertEqual(merged["chatId"], "c9")
        self.assertEqual(merged["messages"][0]["fragments"][0]["text"], "ab")
        self.assertEqual(len(merged["messages"][0]["citations"]), 1)

    def test_mock_chat_stream_arrives_in_pieces(self):
        c = GleanClient(Config(mode="mock"))
        with patch("glean_code.client.time.sleep"):
            events = list(c.chat_stream("when does planning lock"))
        self.assertGreater(len(events), 5)
        self.assertIn("You asked: when does planning lock",
                      "".join(stream_text(e) for e in events))
        self.assertTrue(any(stream_citations(e) for e in events))


if __name__ == "__main__":
    unittest.main()
