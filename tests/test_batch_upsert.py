import sqlite3
import tempfile
import unittest
from pathlib import Path

from line_vault.db import VaultDB


class BatchUpsertTests(unittest.TestCase):
    def setUp(self):
        self.scratch = tempfile.TemporaryDirectory()
        self.addCleanup(self.scratch.cleanup)
        self.path = Path(self.scratch.name) / "test.db"
        self.db = VaultDB(self.path)
        self.addCleanup(lambda: self.db.close())
        self.db.upsert_chat("sample", "Synthetic")
        if not self.db.has_fts5:
            self.skipTest("SQLite build does not include FTS5")
        self.row = dict(message_id="a", chat_id="sample", timestamp_ms=1000,
                        text_content="originaltoken", sender_name="initialname", file_name="firstfile")

    def ids(self, term):
        return [m["message_id"] for m in self.db.search_messages(term, chat_id="sample")]

    def test_identical_replay_does_not_write(self):
        self.db.upsert_messages_batch([self.row])
        changes = self.db._conn.total_changes
        self.assertEqual(self.db.upsert_messages_batch([self.row]), 1)
        self.assertEqual(self.db._conn.total_changes, changes)

    def test_mixed_batch_indexes_preserved_values_and_last_filename(self):
        self.db.upsert_messages_batch([self.row])
        batch = [
            dict(self.row, file_name="newfile", text_content="phantomtoken"),
            dict(self.row, file_name="", text_content="differenttoken"),
            dict(self.row, message_id="b", timestamp_ms=2000, text_content="fresh", file_name=""),
        ]
        self.assertEqual(self.db.upsert_messages_batch(batch), 3)
        self.db.close()
        self.db = VaultDB(self.path)
        self.assertEqual(self.ids("newfile"), ["a"])
        self.assertEqual(self.ids("originaltoken"), ["a"])
        self.assertEqual(self.ids("phantomtoken"), [])
        self.assertEqual(self.ids("firstfile"), [])
        self.assertEqual(self.ids("fresh"), ["b"])
        self.assertEqual(self.db._conn.execute("SELECT count(*) FROM messages_fts").fetchone()[0], 2)

    def test_index_failure_rolls_back_message_and_chat(self):
        self.db.upsert_messages_batch([self.row])
        chat_before = self.db.get_chat("sample")
        self.db._conn.execute("DROP TABLE messages_fts")
        self.db._conn.commit()
        with self.assertRaises(sqlite3.OperationalError):
            self.db.upsert_messages_batch([dict(self.row, message_id="b", timestamp_ms=2000)])
        self.assertEqual(self.db._conn.execute("SELECT count(*) FROM messages").fetchone()[0], 1)
        self.assertEqual(self.db.get_chat("sample"), chat_before)

    def test_batch_spans_lookup_chunks(self):
        batch = [dict(self.row, message_id=str(i)) for i in range(1205)]
        self.assertEqual(self.db.upsert_messages_batch(batch), len(batch))
        self.assertEqual(self.db._conn.execute("SELECT count(*) FROM messages_fts").fetchone()[0], len(batch))
        before = self.db._conn.total_changes
        self.db.upsert_messages_batch(batch)
        self.assertEqual(self.db._conn.total_changes, before)
