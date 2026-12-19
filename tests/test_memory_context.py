import sqlite3
import tempfile
import unittest
from concurrent.futures import ThreadPoolExecutor
from contextlib import closing
from pathlib import Path

from wingman.memory import Memory


class ContextTest(unittest.TestCase):
    def setUp(self):
        self.path = Path(self.enterContext(tempfile.TemporaryDirectory())) / "memory.sqlite3"
        self.memory = Memory(self.path)

    def test_old_relevant_preference_beats_unrelated_recents(self):
        self.memory.remember("paper size", "A4", when="invoice receipt", origin="voice#1")
        self.memory.remember("tone", "brief", when="*")
        for i in range(40):
            self.memory.remember(f"theme{i}", "green")
        reopened = Memory(self.path)
        self.assertEqual([row["key"] for row in reopened.context(None, "Print the INVOICE")],
                         ["paper size", "tone"])
        self.assertEqual([row["key"] for row in reopened.context("notes", "change paper size")], ["tone"])
        self.assertEqual(reopened.recall(query="receipt")[0]["value"], "A4")

    def test_inferred_relevance_and_scoped_override(self):
        self.memory.remember("export format", "CSV", task="budget")
        self.memory.remember("export format", "Markdown")
        self.assertEqual(self.memory.context("budget", "export")[0]["value"], "CSV")
        self.assertEqual(len(self.memory.context("budget", "export")), 1)
        self.assertEqual(self.memory.context("letters", "export")[0]["value"], "Markdown")
        self.assertEqual(self.memory.context("letters", "print a photo"), [])
        self.memory.forget("export format", task="budget")
        self.assertEqual(self.memory.context("budget", "export")[0]["value"], "Markdown")

    def test_conditional_hosts_and_unicode_search(self):
        self.memory.remember("label", "Straße", when="https://print.example.org")
        self.assertFalse(self.memory.context(None, "Open https://music.example.org"))
        self.assertEqual(self.memory.context(None, "Open https://print.example.org/new")[0]["value"], "Straße")
        self.assertEqual(self.memory.recall(query="STRASSE")[0]["key"], "label")

    def test_corrections_preserve_condition_replace_provenance_and_forget(self):
        self.memory.remember("size", "A4", when="invoice", origin="voice#1")
        self.memory.remember("Size", "A3", source="correction", origin="panel")
        entry, = Memory(self.path).context("budget", "invoice")
        self.assertEqual((entry["source"], entry["origin"], entry["superseded"], entry["confidence"]),
                         ("correction", "panel", 1, 1.0))
        self.assertGreater(entry["updated"], 0)
        self.assertFalse(self.memory.recall(query="A4"))
        self.assertFalse(self.memory.context(None, "size"))
        self.memory.remember("size", "A3", when="")
        self.assertEqual(self.memory.context(None, "size")[0]["value"], "A3")
        self.assertTrue(self.memory.forget("size"))
        self.assertFalse(Memory(self.path).entries(detailed=True))

    def test_outcomes_consolidate_independent_assessments_and_retain_negative_evidence(self):
        def trial(i):
            return Memory(self.path).record_outcome("editing", "size", "fit to page", success=i == 0,
                                                    origin=f"test-{i}")

        with ThreadPoolExecutor(max_workers=4) as pool:
            self.assertEqual(sum(pool.map(trial, [0, 1, 1, 2, 3, 2])), 4)
        entry, = self.memory.context("editing", "size")
        self.assertEqual((entry["kind"], entry["source"]), ("outcome", "evaluation"))
        self.assertEqual((entry["successes"], entry["failures"], entry["confidence"]), (1, 3, 0.333))
        self.assertEqual(self.memory.context("other", "size"), [])
        self.memory.record_outcome("editing", "size", "crop", success=True, origin="voice#1", source="feedback")
        self.assertFalse(trial(0))  # a replay of a previous revision
        update, = self.memory.context("editing", "size")
        self.assertEqual((update["source"], update["successes"], update["failures"], update["superseded"]),
                         ("feedback", 1, 0, 1))
        self.memory.forget("size", task="editing")
        with closing(sqlite3.connect(self.path)) as db:
            self.assertEqual(db.execute("SELECT count(*) FROM episodes").fetchone()[0], 0)

    def test_history_survives_restart_but_stays_out_of_current_context(self):
        self.memory.record_outcome("quest", "route", "take west bridge", success=False, origin="run-1")
        self.memory.record_outcome("quest", "route", "use stairs", success=True, origin="run-2")
        opened = Memory(self.path)
        current, prior = opened.history("quest", "ROUTE")
        self.assertTrue(current["current"] and current["success"])
        self.assertFalse(prior["current"])
        self.assertFalse(prior["success"])
        self.assertEqual((prior["origin"], prior["lesson"]), ("run-1", "take west bridge"))
        self.assertEqual(opened.history("other", "route"), [])
        self.assertNotIn("west bridge", str(opened.context("quest", "route")))
        opened.forget("route", "quest")
        self.assertEqual(opened.history("quest", "route"), [])
        self.assertNotIn(b"west bridge", self.path.read_bytes())

    def test_migration_never_attributes_current_lesson_to_old_failures(self):
        self.memory.record_outcome("quest", "route", "take west bridge", success=False, origin="run-1")
        self.memory.record_outcome("quest", "route", "use stairs", success=True, origin="run-2")
        with closing(sqlite3.connect(self.path)) as db:
            db.execute("DROP TABLE lessons")
        current, prior = Memory(self.path).history("quest", "route")
        self.assertEqual(current["lesson"], "use stairs")
        self.assertIsNone(prior["lesson"])
        self.memory.remember("route", "ask before crossing", "quest")
        self.assertFalse(self.memory.history("quest", "route"))

    def test_replacement_and_forget_scrub_deleted_database_cells(self):
        old = "previous preference " * 15
        self.memory.remember("voice", old)
        self.assertIn(old.strip().encode(), self.path.read_bytes())
        self.memory.remember("voice", "current preference")
        self.assertNotIn(old.strip().encode(), self.path.read_bytes())
        self.memory.forget("voice")
        self.assertNotIn(b"current preference", self.path.read_bytes())

    def test_outcomes_cannot_replace_user_instruction(self):
        self.memory.remember("size", "A4")
        self.memory.record_outcome("editing", "size", "fit to page", success=True, origin="one")
        self.assertEqual(self.memory.context("editing", "size")[0]["value"], "A4")
        self.memory.remember("size", "A3", task="editing")
        self.assertFalse(self.memory.record_outcome("editing", "size", "crop", success=True, origin="two"))
        entry, = self.memory.context("editing", "size")
        self.assertEqual((entry["value"], entry["successes"]), ("A3", 0))
        with self.assertRaises(ValueError):
            self.memory.remember("size", "small", source="page")
        with self.assertRaises(ValueError):
            self.memory.record_outcome(None, "size", "small", success=True, origin="two")
        with self.assertRaises(ValueError):
            self.memory.record_outcome("editing", "size", "small", success="false", origin="two")

    def test_concurrent_migration_keeps_legacy_values(self):
        path = self.path.with_name("old.sqlite3")
        with closing(sqlite3.connect(path)) as db, db:
            db.execute("""CREATE TABLE memories(id INTEGER PRIMARY KEY, scope TEXT NOT NULL,
                          key TEXT NOT NULL, value TEXT NOT NULL, UNIQUE(scope, key))""")
            db.execute("INSERT INTO memories VALUES(1, '', 'format', 'plain')")
        with ThreadPoolExecutor(max_workers=4) as pool:
            sessions = list(pool.map(Memory, [path] * 4))
        for session in sessions:
            old, = session.context(None, "format")
            self.assertEqual((old["value"], old["source"], old["updated"]), ("plain", "legacy", 0))
        sessions[0].remember("format", "CSV")
        self.assertEqual(sessions[1].recall(detailed=True)[0]["superseded"], 1)

    def test_retrieval_examples(self):
        """Compare full result sets, so extra unrelated matches also fail."""
        self.memory.remember("layout", "compact", when="https://my-store.example.org/checkout")
        self.memory.remember("labels", "short", when="store.example.org")
        self.memory.remember("queue", "draft", when="print")
        self.memory.remember("paper", "A4", when="invoice receipt")
        self.memory.remember("scale", "large", when="photo")
        self.memory.remember("snooze", "5 minutes", when="meeting")
        self.memory.remember("signature", "full", when="email")
        self.memory.remember("title", "short", when="spreadsheet")
        cases = [
            ("Open https://www.my-store.example.org/checkout", {"layout"}),
            ("Open store.example.org", {"labels"}),
            ("Open https://other-store.example.org/checkout", set()),
            ("Open https://news.example.org/?next=store.example.org", set()),
            ("Open https://print.example.org", set()),
            ("Open checkout", set()),
            ("Print an invoice", {"paper", "queue"}),
            ("Find receipts", {"paper"}),
            ("Sort the invoices", {"paper"}),
            ("Resize the pictures", {"scale"}),
            ("Rotate a photograph", {"scale"}),
            ("Move my meetings", {"snooze"}),
            ("Draft an e-mail", {"signature"}),
            ("Open the workbooks", {"title"}),
            ("Read the news", set()),
            ("Read the newspaper", set()),
            ("Set up a video call", set()),
            ("Show the photo album", {"scale"}),
        ]
        for request, expected in cases:
            with self.subTest(request=request):
                self.assertEqual({row["key"] for row in self.memory.context(None, request)}, expected)

    def test_conditional_override_falls_back_after_correction_and_forgetting(self):
        self.memory.remember("layout", "default", when="*")
        self.memory.remember("layout", "compact", task="shop", when="my-store.example.org")
        self.memory.remember("layout", "wide", task="shop", source="correction", when="other-store.example.org")
        reopened = Memory(self.path)
        for request, expected in [("my-store.example.org", "default"), ("other-store.example.org", "wide")]:
            with self.subTest(request=request):
                entry, = reopened.context("shop", request)
                self.assertEqual(entry["value"], expected)
        self.assertTrue(reopened.forget("layout", task="shop"))
        entry, = Memory(self.path).context("shop", "other-store.example.org")
        self.assertEqual(entry["value"], "default")

    def test_bare_url_and_malformed_url(self):
        self.memory.remember("paper", "A4", when="invoice")
        self.memory.remember("language", "French", when="shop.example.org")
        rows = self.memory.context(None, "Open shop.example.org:443/invoice?next=invoice")
        self.assertEqual([row["key"] for row in rows], ["language"])
        self.assertFalse(self.memory.context(None, "Open https://[invalid"))
