import tempfile
import unittest
from pathlib import Path

from line_vault.db import VaultDB


class ScopedChineseSearchTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.path = Path(self.tmp.name) / "vault.db"
        self.db = VaultDB(self.path)
        self.addCleanup(self.db.close)
        self.db.upsert_chat("a", "Synthetic A")
        self.db.upsert_chat("b", "Synthetic B")
        self.term = "\u6295\u8cc7"

    def message(self, mid, chat="a", offset=0, **fields):
        return dict(message_id=mid, chat_id=chat, timestamp_ms=1764547200000 + offset, **fields)

    def ids(self, term=None, **filters):
        return [
            m["message_id"]
            for m in self.db.search_messages(self.term if term is None else term, **filters)
        ]

    def test_other_chat_token_cannot_mask_literal_substring(self):
        row = self.message("a1", text_content="\u5168\u7403" + self.term + "\u914d\u7f6e")
        other = self.message("b1", "b", 1000, text_content=self.term)
        self.db.upsert_messages_batch([row])
        self.assertEqual(self.ids(chat_id="a"), ["a1"])
        self.db.upsert_messages_batch([other])
        self.assertEqual(self.ids(chat_id="a"), ["a1"])
        self.assertEqual(self.ids(), ["a1", "b1"])
        replay = self.db._conn.total_changes
        self.db.upsert_messages_batch([row, other])
        self.assertEqual(self.db._conn.total_changes - replay, 0)
        reopened = VaultDB(self.path)
        try:
            self.assertEqual(
                [m["message_id"] for m in reopened.search_messages(self.term, chat_id="a")], ["a1"]
            )
        finally:
            reopened.close()

    def test_same_chat_literals_in_text_sender_filename_and_mixed_case(self):
        t = self.term
        self.db.upsert_messages_batch(
            [
                self.message("a1", text_content="\u5168\u7403" + t + "\u914d\u7f6e"),
                self.message("a2", offset=1000, text_content=t),
                self.message("a3", offset=2000, sender_name="\u5148" + t + "\u8005"),
                self.message("a4", offset=3000, file_name="\u5e74\u5831" + t + ".txt"),
                self.message("a5", offset=4000, text_content="\u5168\u7403ETF" + t),
            ]
        )
        self.assertEqual(self.ids(chat_id="a"), ["a1", "a2", "a3", "a4", "a5"])
        self.assertEqual(self.ids("etf" + t, chat_id="a"), ["a5"])

    def test_filters_still_limit_han_results(self):
        t = self.term
        self.db.upsert_messages_batch(
            [
                self.message("a1", text_content="ETF" + t),
                self.message("a2", offset=86400000, text_content="Top" + t, content_type="file"),
                self.message("b1", "b", 2000, text_content=t, content_type="file"),
            ]
        )
        self.db._conn.execute("UPDATE messages SET bookmarked=1 WHERE message_id='a2'")
        self.db._conn.commit()
        self.assertEqual(self.ids(chat_id="a", limit=1), ["a1"])
        self.assertEqual(self.ids(chat_id="a", content_type="file", only_bookmarked=True), ["a2"])
        self.assertEqual(self.ids(chat_id="a", date_from="2025-12-02"), ["a2"])

    def test_han_literal_does_not_treat_percent_or_underscore_as_wildcards(self):
        t = self.term
        self.db.upsert_messages_batch(
            [
                self.message("a1", text_content=t + "%_"),
                self.message("a2", offset=1, text_content=t + "Ax"),
            ]
        )
        self.assertEqual(self.ids(t + "%_", chat_id="a"), ["a1"])

    def test_non_han_fts_and_fallback_are_unchanged(self):
        self.db.upsert_messages_batch(
            [
                self.message("a1", text_content="alpha"),
                self.message("a2", offset=1, text_content="alphabet"),
            ]
        )
        if self.db.has_fts5:
            self.assertEqual(self.ids("alpha"), ["a1"])
        self.assertEqual(self.ids("lphab"), ["a2"])
