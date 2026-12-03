from collections import Counter

from line_vault.db import VaultDB


def test_media_message_index_migrates_existing_vault_without_changing_results(tmp_path):
    path = tmp_path / "vault.db"
    db = VaultDB(path)
    try:
        db.upsert_chat("chat", "Synthetic chat")
        db.upsert_messages_batch(
            [
                {
                    "message_id": "m1",
                    "chat_id": "chat",
                    "text_content": "portfolio",
                    "timestamp_ms": 1,
                },
                {
                    "message_id": "m2",
                    "chat_id": "chat",
                    "text_content": "no attachment",
                    "timestamp_ms": 2,
                },
            ]
        )
        for mid in ("original", "preview"):
            db.register_media(mid, "m1", "chat", "image", mid, "image/png", "png", 10, mid, mid)
        with db._conn:
            db._conn.execute("DROP INDEX idx_media_message")
        baseline = db.search_messages(chat_id="chat")
        assert Counter((r["message_id"], r["media_id"]) for r in baseline) == {
            ("m1", "original"): 1,
            ("m1", "preview"): 1,
            ("m2", None): 1,
        }
    finally:
        db.close()

    for _ in range(2):  # Opening again must be safe after the first migration.
        migrated = VaultDB(path)
        try:
            index_cols = [
                r["name"] for r in migrated._conn.execute("PRAGMA index_info(idx_media_message)")
            ]
            assert index_cols == ["message_id"]
            assert migrated.search_messages(chat_id="chat") == baseline
        finally:
            migrated.close()
