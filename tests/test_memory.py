import tempfile
import unittest
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

from wingman.memory import Memory


class MemoryTest(unittest.TestCase):
    def setUp(self):
        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.path = Path(directory.name) / "data" / "memory.sqlite3"
        self.memory = Memory(self.path)

    def test_reopen_update_forget_and_task_isolation(self):
        self.memory.remember("Format", "Markdown")
        self.memory.remember("format", "CSV", task="export")
        self.memory.remember("format", "plain text", task="notes")
        reopened = Memory(self.path)
        reopened.remember(" FORMAT ", "JSON", task="export")
        self.assertEqual(reopened.recall("export"), [
            {"scope": "task:export", "key": "format", "value": "JSON"},
            {"scope": "global", "key": "format", "value": "Markdown"},
        ])
        self.assertTrue(reopened.forget("format", task="export"))
        self.assertFalse(reopened.forget("format", task="export"))
        self.assertEqual(reopened.recall("export"), reopened.recall())
        self.assertEqual(reopened.recall("notes", "PLAIN")[0]["value"], "plain text")

    def test_entries_lists_all_scopes_in_update_order(self):
        self.memory.remember("format", "text")
        for i in range(25):
            self.memory.remember("format", str(i), task=str(i))
        self.memory.remember("format", "JSON")
        entries = self.memory.entries()
        self.assertEqual(entries[0], {"scope": "global", "key": "format", "value": "JSON"})
        self.assertEqual([entry["scope"] for entry in entries[1:]],
                         [f"task:{i}" for i in reversed(range(25))])

    def test_bounds_and_literal_query(self):
        for i in range(30):
            self.memory.remember(str(i), "50%" if i == 0 else "other")
        self.assertEqual(len(self.memory.recall()), 24)
        self.assertEqual(self.memory.recall(query="%")[0]["key"], "0")
        for args in [("", "value"), ("key", " "), ("key", "x" * 501), ("key", "value", "")]:
            with self.assertRaises(ValueError):
                self.memory.remember(*args)

    def test_concurrent_sessions_preserve_independent_entries(self):
        def record(i):
            Memory(self.path).remember(str(i), str(i))

        with ThreadPoolExecutor(max_workers=4) as pool:
            list(pool.map(record, range(12)))
        self.assertEqual(len(self.memory.recall()), 12)
