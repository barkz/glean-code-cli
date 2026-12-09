"""Dispatch status, --json, flags, paging, saved chats, profiles, history and
generated mock corpora.

All mock mode and temp directories: no network, nothing written to ~.
"""
import io
import json
import os
import sys
import tempfile
import unittest
from contextlib import redirect_stderr, redirect_stdout
from pathlib import Path
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).parent.parent))

from glean_code import history, mock_corpus, mock_generate
from glean_code import client as client_mod
from glean_code.commands import (
    BOOLEAN_FLAGS, FlagError, HANDLERS, Session, _nl_is_destructive, _num_flag,
    dispatch, parse_args,
)
from glean_code.config import Config


class _Base(unittest.TestCase):
    """Mock-mode session whose config saves into a temp dir."""

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        root = Path(self.tmp.name)
        for target, value in (("glean_code.config.CONFIG_DIR", root),
                              ("glean_code.config.CONFIG_PATH", root / "config.json")):
            p = patch(target, value)
            p.start()
            self.addCleanup(p.stop)
        sleep = patch("glean_code.client.time.sleep")
        sleep.start()
        self.addCleanup(sleep.stop)
        mock_corpus.use_path(None)
        mock_corpus.reset()
        self.addCleanup(mock_corpus.reset)
        client_mod._MOCK_CHATS.clear()
        self.s = Session(Config(mode="mock"))

    def run_line(self, line):
        out, err = io.StringIO(), io.StringIO()
        with redirect_stdout(out), redirect_stderr(err), \
                patch("glean_code.ui.supports_colour", return_value=False):
            ok = dispatch(self.s, line)
        return ok, out.getvalue(), err.getvalue()


# ---------------------------------------------------------------- dispatch ---

class TestDispatchStatus(_Base):
    def test_success_returns_true(self):
        ok, _, _ = self.run_line("/search planning")
        self.assertTrue(ok)

    def test_unknown_command_returns_false_and_writes_stderr(self):
        ok, out, err = self.run_line("/definitely-not-a-command")
        self.assertFalse(ok)
        self.assertEqual(out, "")
        self.assertIn("Unknown command", err)

    def test_handler_error_returns_false(self):
        ok, _, err = self.run_line("/search")
        self.assertFalse(ok)
        self.assertIn("Usage", err)

    def test_blank_line_is_a_success(self):
        self.assertTrue(self.run_line("   ")[0])


class TestJsonOutput(_Base):
    def test_json_flag_prints_only_the_raw_response(self):
        ok, out, _ = self.run_line("/search planning --page-size 2 --json")
        self.assertTrue(ok)
        data = json.loads(out)
        self.assertEqual(len(data["results"]), 2)
        self.assertIn("hasMoreResults", data)

    def test_json_flag_before_the_query_does_not_eat_it(self):
        ok, out, _ = self.run_line("/search --json planning")
        self.assertTrue(ok)
        self.assertTrue(json.loads(out)["results"])

    def test_output_config_makes_json_the_default(self):
        self.s.config.output = "json"
        _, out, _ = self.run_line("/agents.list")
        self.assertIn("agents", json.loads(out))

    def test_errors_are_json_on_stdout_and_text_on_stderr(self):
        ok, out, err = self.run_line("/search --json")
        self.assertFalse(ok)
        self.assertEqual(json.loads(out), {"error": "Usage: /search <query>"})
        self.assertIn("Usage", err)

    def test_command_without_an_api_call_falls_back_to_its_text(self):
        _, out, _ = self.run_line("/history --json")
        self.assertIn("/history --json", out)

    def test_bare_text_chat_honours_json_output(self):
        self.s.config.output = "json"
        _, out, _ = self.run_line("what is the pto policy")
        self.assertIn("chatId", json.loads(out))

    def test_recording_is_switched_off_afterwards(self):
        self.run_line("/search planning --json")
        self.assertIsNone(self.s.client.recorded)


# ------------------------------------------------------------------- flags ---

class TestFlags(unittest.TestCase):
    def test_boolean_flags_never_take_the_next_word(self):
        pos, flags = parse_args(["--new", "what", "changed"])
        self.assertEqual(pos, ["what", "changed"])
        self.assertIs(flags["new"], True)

    def test_value_flags_still_take_a_value(self):
        _, flags = parse_args(["--page-size", "5"])
        self.assertEqual(flags["page-size"], "5")

    def test_url_is_not_treated_as_boolean(self):
        self.assertNotIn("url", BOOLEAN_FLAGS)

    def test_num_flag_reads_ints_and_floats(self):
        self.assertEqual(_num_flag({"limit": "7"}, "limit", default=1), 7)
        self.assertEqual(_num_flag({"x": "0.5"}, "x", default=1, kind=float), 0.5)
        self.assertEqual(_num_flag({}, "limit", default=3), 3)
        self.assertEqual(_num_flag({"b": "4"}, "a", "b", default=1), 4)

    def test_num_flag_rejects_bad_values(self):
        for flags, msg in (({"limit": "abc"}, "must be an integer"),
                           ({"limit": True}, "needs a value"),
                           ({"limit": "0"}, "at least 1")):
            with self.assertRaises(FlagError) as ctx:
                _num_flag(flags, "limit", default=1, minimum=1)
            self.assertIn(msg, str(ctx.exception))


class TestBadFlagsThroughDispatch(_Base):
    def test_a_non_numeric_limit_is_a_usage_error_not_a_crash(self):
        ok, _, err = self.run_line("/history --limit abc")
        self.assertFalse(ok)
        self.assertIn("--limit must be an integer", err)

    def test_a_bare_limit_is_rejected_rather_than_read_as_one(self):
        ok, _, err = self.run_line("/history --limit")
        self.assertFalse(ok)
        self.assertIn("needs a value", err)


# ------------------------------------------------------------------ paging ---

class TestSearchPaging(_Base):
    def test_more_continues_numbering_with_the_next_page(self):
        _, first, _ = self.run_line("/search incident --page-size 2")
        self.assertIn("More results: /more", first)
        _, second, _ = self.run_line("/more")
        self.assertIn("3. ", second)
        self.assertNotIn("1. ", second)

    def test_pages_do_not_repeat_results(self):
        c = self.s.client
        p1 = c.search("incident", page_size=3)
        p2 = c.search("incident", page_size=3, cursor=p1["cursor"])
        ids1 = {r["url"] for r in p1["results"]}
        ids2 = {r["url"] for r in p2["results"]}
        self.assertFalse(ids1 & ids2)

    def test_last_page_has_no_cursor(self):
        total = len(mock_corpus.rank("incident"))
        resp = self.s.client.search("incident", page_size=10,
                                    cursor=f"mock:{total - 2}")
        self.assertEqual(len(resp["results"]), 2)
        self.assertFalse(resp["hasMoreResults"])
        self.assertNotIn("cursor", resp)

    def test_more_without_a_search_is_an_error(self):
        ok, _, err = self.run_line("/more")
        self.assertFalse(ok)
        self.assertIn("/search", err)

    def test_search_sends_the_cursor(self):
        with patch("glean_code.client._mock_response", return_value={"results": []}) as m:
            self.s.client.search("q", cursor="abc")
        self.assertEqual(m.call_args[0][1]["cursor"], "abc")


# ------------------------------------------------------------------- chats ---

class TestStreamErrors(_Base):
    def test_a_bad_corpus_file_is_a_clean_error_when_streaming(self):
        self.s.config.mock_corpus_path = str(Path(self.tmp.name) / "missing.json")
        self.s.refresh_client()
        ok, _, err = self.run_line("/chat hello --stream")
        self.assertFalse(ok)
        self.assertIn("mock corpus file not found", err)
        self.assertNotIn("Unhandled", err)


class TestSavedChats(_Base):
    def test_list_shows_seeded_chats_when_none_exist(self):
        _, out, _ = self.run_line("/chats")
        self.assertIn("chat_seed0001", out)

    def test_a_new_chat_is_listed_and_resumable(self):
        self.run_line("/chat what is the on-call rota")
        chat_id = self.s.current_chat_id
        self.s.current_chat_id = None
        _, out, _ = self.run_line("/chats")
        self.assertIn(chat_id, out)
        ok, out, _ = self.run_line(f"/chats resume {chat_id}")
        self.assertTrue(ok)
        self.assertEqual(self.s.current_chat_id, chat_id)
        self.assertIn("what is the on-call rota", out)

    def test_resume_without_an_id_takes_the_most_recent(self):
        self.run_line("/chat older")
        self.run_line("/chat --new newest one")
        newest = self.s.current_chat_id
        self.s.current_chat_id = None
        self.run_line("/chats resume")
        self.assertEqual(self.s.current_chat_id, newest)

    def test_show_does_not_change_the_current_chat(self):
        self.run_line("/chats show chat_seed0001")
        self.assertIsNone(self.s.current_chat_id)

    def test_unknown_chat_is_an_error(self):
        ok, _, err = self.run_line("/chats show chat_missing")
        self.assertFalse(ok)
        self.assertIn("404", err)

    def test_client_uses_spec_paths(self):
        with patch("glean_code.client._mock_response", return_value={}) as m:
            self.s.client.list_chats()
            self.s.client.get_chat("c1")
        self.assertEqual([c[0][0] for c in m.call_args_list], ["/listchats", "/getchat"])
        self.assertEqual(m.call_args_list[1][0][1], {"id": "c1"})

    def test_local_mode_refuses_rather_than_inventing_chats(self):
        self.s.config.mode = "local"
        ok, _, err = self.run_line("/chats")
        self.assertFalse(ok)
        self.assertIn("no local equivalent", err)


# ---------------------------------------------------------------- profiles ---

class TestProfiles(_Base):
    def _connect(self, instance, token):
        self.s.config.instance = instance
        self.s.config.api_token = token

    def test_save_use_round_trip(self):
        self._connect("prod-be.glean.com", "tok_prod_1111")
        self.run_line("/profile save prod")
        self._connect("sbx-be.glean.com", "tok_sbx_2222")
        self.run_line("/profile save sandbox")
        ok, _, _ = self.run_line("/profile use prod")
        self.assertTrue(ok)
        self.assertEqual(self.s.config.instance, "prod-be.glean.com")
        self.assertEqual(self.s.config.api_token, "tok_prod_1111")
        self.assertEqual(self.s.config.profile, "prod")
        # And it was persisted, not just set in memory.
        self.assertEqual(Config.load().profile, "prod")

    def test_switching_saves_edits_to_the_outgoing_profile(self):
        self._connect("a-be.glean.com", "t1")
        self.run_line("/profile save a")
        self.run_line("/profile save b")
        self.run_line("/profile use a")
        self.run_line("/config set act_as me@example.com")
        self.run_line("/profile use b")
        self.assertIsNone(self.s.config.act_as)
        self.run_line("/profile use a")
        self.assertEqual(self.s.config.act_as, "me@example.com")

    def test_switching_drops_tenant_scoped_session_state(self):
        self.run_line("/profile save a")
        self.s.current_chat_id = "chat_from_a"
        self.run_line("/search x")
        self.run_line("/profile use a")
        self.assertIsNone(self.s.current_chat_id)
        self.assertIsNone(self.s.last_search)

    def test_display_settings_are_not_part_of_a_profile(self):
        self.run_line("/profile save a")
        self.s.config.theme = "neon"
        self.run_line("/profile use a")
        self.assertEqual(self.s.config.theme, "neon")

    def test_list_and_config_mask_literal_tokens(self):
        self._connect("p-be.glean.com", "glean_secret_value_9876")
        self.run_line("/profile save p")
        for line in ("/profile", "/config list", "/config get api_token",
                     "/config get profiles"):
            _, out, _ = self.run_line(line)
            self.assertNotIn("glean_secret_value", out, line)
            self.assertIn("***9876", out, line)

    def test_secure_refs_are_shown_verbatim(self):
        self._connect("p-be.glean.com", "token.secure.client")
        self.run_line("/profile save p")
        _, out, _ = self.run_line("/config list")
        self.assertIn("token.secure.client", out)

    def test_unknown_and_invalid_names_are_errors(self):
        self.assertFalse(self.run_line("/profile use nope")[0])
        self.assertFalse(self.run_line('/profile save "has space"')[0])
        self.assertFalse(self.run_line("/profile save ../etc")[0])

    def test_delete_keeps_the_active_connection(self):
        self._connect("p-be.glean.com", "t")
        self.run_line("/profile save p")
        self.run_line("/profile delete p")
        self.assertEqual(self.s.config.profiles, {})
        self.assertIsNone(self.s.config.profile)
        self.assertEqual(self.s.config.instance, "p-be.glean.com")

    def test_logout_clears_the_token_from_the_active_profile_too(self):
        self._connect("p-be.glean.com", "glean_literal_5555")
        self.run_line("/profile save p")
        with patch("glean_code.auth.AuthManager"):
            self.run_line("/logout")
        self.assertIsNone(self.s.config.profiles["p"]["api_token"])
        self.assertNotIn("glean_literal_5555",
                         (Path(self.tmp.name) / "config.json").read_text())

    def test_config_set_updates_the_active_profile(self):
        self.run_line("/profile save p")
        self.run_line("/config set act_as me@example.com")
        self.assertEqual(self.s.config.profiles["p"]["act_as"], "me@example.com")

    def test_profiles_cannot_be_set_through_config(self):
        ok, _, err = self.run_line("/config set profile x")
        self.assertFalse(ok)
        self.assertIn("/profile", err)

    def test_planner_gates_history_clear_wherever_the_switch_is(self):
        self.assertTrue(_nl_is_destructive("history", "--limit 5 --clear"))
        self.assertFalse(_nl_is_destructive("history", "--limit 5"))

    def test_planner_treats_profile_changes_as_destructive(self):
        self.assertTrue(_nl_is_destructive("profile", "use prod"))
        self.assertTrue(_nl_is_destructive("profile", "delete prod"))
        self.assertFalse(_nl_is_destructive("profile", "list"))
        self.assertTrue(_nl_is_destructive("generate-mock-data", "--type slack"))


class TestConfigKeys(_Base):
    def test_numeric_keys_are_validated(self):
        self.assertTrue(self.run_line("/config set timeout 120")[0])
        self.assertEqual(self.s.config.timeout, 120)
        self.assertFalse(self.run_line("/config set timeout soon")[0])
        self.assertFalse(self.run_line("/config set max_retries -1")[0])
        self.assertTrue(self.run_line("/config set max_retries 0")[0])

    def test_choice_keys_are_validated(self):
        self.assertFalse(self.run_line("/config set output yaml")[0])
        self.assertTrue(self.run_line("/config set output json")[0])
        self.assertFalse(self.run_line("/config set mode turbo")[0])


# ----------------------------------------------------------------- history ---

class TestHistoryFile(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.path = Path(self.tmp.name) / "sub" / "history"

    def test_append_creates_an_owner_only_file(self):
        history.append("/search q", path=self.path)
        self.assertEqual(history.load(self.path), ["/search q"])
        self.assertEqual(os.stat(self.path).st_mode & 0o777, 0o600)

    def test_trims_to_the_limit(self):
        for i in range(12):
            history.append(f"/cmd {i}", path=self.path, limit=5)
        self.assertEqual(history.load(self.path), [f"/cmd {i}" for i in range(7, 12)])

    def test_missing_file_is_empty(self):
        self.assertEqual(history.load(self.path), [])

    def test_unwritable_location_does_not_raise(self):
        history.append("/x", path=Path("/proc/definitely/not/writable/history"))


class TestHistoryPersistence(_Base):
    def setUp(self):
        super().setUp()
        self.s.history_file = Path(self.tmp.name) / "history"

    def test_commands_are_saved_with_tokens_masked(self):
        self.run_line("/config set api_token glean_literal_secret")
        self.run_line("/search planning")
        saved = history.load(self.s.history_file)
        self.assertEqual(saved[-1], "/search planning")
        self.assertNotIn("glean_literal_secret", "\n".join(saved))

    def test_no_file_is_written_when_history_file_is_unset(self):
        self.s.history_file = None
        self.run_line("/search planning")
        self.assertFalse((Path(self.tmp.name) / "history").exists())

    def test_clear_removes_the_file_and_memory(self):
        self.run_line("/search planning")
        ok, _, _ = self.run_line("/history --clear")
        self.assertTrue(ok)
        self.assertFalse(self.s.history_file.exists())
        self.assertEqual(self.s.command_history, [])


# -------------------------------------------------------------- mock data ---

class TestGenerateMockData(_Base):
    def test_writes_a_loadable_corpus_for_the_chosen_types(self):
        out = Path(self.tmp.name) / "c.json"
        ok, _, _ = self.run_line(f"/generate-mock-data --type outlook,jira --count 5 --out {out}")
        self.assertTrue(ok)
        mock_corpus.use_path(str(out))
        mock_corpus.reset()
        docs = mock_corpus.documents()
        self.assertEqual(len(docs), 10)
        self.assertEqual({d["datasource"] for d in docs}, {"outlook", "jira"})

    def test_use_points_mock_mode_at_the_file(self):
        out = Path(self.tmp.name) / "c.json"
        self.run_line(f"/generate-mock-data --type slack --out {out} --use")
        self.assertEqual(self.s.config.mock_corpus_path, str(out))
        _, text, _ = self.run_line("/search incident --datasource slack")
        self.assertIn("slack.com/archives", text)

    def test_regenerating_the_same_path_serves_the_new_file(self):
        out = Path(self.tmp.name) / "c.json"
        self.run_line(f"/generate-mock-data --type slack --count 2 --out {out} --use")
        self.run_line("/search x")
        self.run_line(f"/generate-mock-data --type slack --count 7 --out {out} --use")
        self.assertEqual(len(mock_corpus.documents()), 7)

    def test_scaffold_is_not_captured_by_json_mode(self):
        from glean_code.commands import _JSON_EXEMPT
        self.assertIn("scaffold", _JSON_EXEMPT)

    def test_default_location_is_the_data_directory(self):
        with patch("glean_code.mock_generate.DATA_DIR", Path(self.tmp.name) / "mock-data"):
            self.run_line("/generate-mock-data --type gdrive --count 2")
            self.assertTrue((Path(self.tmp.name) / "mock-data" / "gdrive.json").exists())

    def test_same_inputs_give_the_same_corpus(self):
        a = mock_generate.generate(["notion"], count=4, seed=3)
        self.assertEqual(a, mock_generate.generate(["notion"], count=4, seed=3))
        self.assertNotEqual(a, mock_generate.generate(["notion"], count=4, seed=4))

    def test_all_expands_to_every_type(self):
        self.assertEqual(mock_generate.parse_types("all"), list(mock_generate.SOURCE_TYPES))

    def test_unknown_type_and_bad_count_are_errors(self):
        self.assertFalse(self.run_line("/generate-mock-data --type myspace")[0])
        self.assertFalse(self.run_line("/generate-mock-data --type slack --count 0")[0])
        self.assertFalse(self.run_line("/generate-mock-data --type slack --count 9999")[0])
        self.assertFalse(self.run_line("/generate-mock-data")[0])

    def test_generated_people_use_a_reserved_domain(self):
        corpus = mock_generate.generate(["gmail"], count=3)
        self.assertTrue(all(e.endswith(".example") for e in corpus["people"]))
        self.assertTrue(all(d["author"].endswith(".example") for d in corpus["documents"]))

    def test_placeholders_are_left_for_read_time_expansion(self):
        corpus = mock_generate.generate(list(mock_generate.SOURCE_TYPES), count=20)
        text = json.dumps(corpus)
        self.assertNotIn("{project}", text)
        self.assertNotIn("{team}", text)
        mock_corpus_doc = mock_corpus.expand(
            next(d["title"] for d in corpus["documents"] if "FY{FY}" in d["title"]))
        self.assertRegex(mock_corpus_doc, r"FY\d\d")


if __name__ == "__main__":
    unittest.main()
