"""Paged message loading: every message exactly once, whatever the page size or duplicate timestamps."""

import pytest

from line_vault.db import VaultDB


@pytest.fixture
def db(tmp_path):
    vault = VaultDB(tmp_path / "vault.db")
    vault.upsert_chat("chat", "Synthetic chat")
    vault.upsert_chat("other", "Other chat")
    vault.upsert_messages_batch(
        [
            {
                "message_id": f"m{i:03d}",
                "chat_id": "chat",
                "text_content": "合約 needle" if i % 10 == 0 else "filler",
                "timestamp_ms": 1000 + i // 4,  # four messages share every timestamp
            }
            for i in range(50)
        ]
        + [{"message_id": "x1", "chat_id": "other", "text_content": "合約", "timestamp_ms": 5000}]
    )
    yield vault
    vault.close()


def walk(db, limit, **filters):
    pages, before = [], None
    while True:
        page = db.page_messages(limit=limit, before=before, **filters)
        pages.append(page)
        if not page["has_more"]:
            return pages
        before = (page["next_before"]["ts"], page["next_before"]["id"])


@pytest.mark.parametrize("limit", [1, 3, 7, 50, 200])
def test_pages_join_up_to_the_full_history(db, limit):
    pages = walk(db, limit, chat_id="chat")
    joined = [m for page in reversed(pages) for m in page["messages"]]
    assert joined == db.search_messages(chat_id="chat")
    assert pages[0]["total"] == 50
    assert pages[0]["messages"][-1]["message_id"] == "m049"


def test_messages_arriving_between_pages_neither_repeat_nor_hide_older_ones(db):
    first = db.page_messages(chat_id="chat", limit=10)
    db.upsert_messages_batch(
        [{"message_id": "new", "chat_id": "chat", "text_content": "new", "timestamp_ms": 9000}]
    )
    cursor = first["next_before"]
    second = db.page_messages(chat_id="chat", limit=10, before=(cursor["ts"], cursor["id"]))
    assert [m["message_id"] for m in second["messages"]] == [f"m{i:03d}" for i in range(30, 40)]


@pytest.mark.parametrize("query", ["合約", "needle"])
def test_search_still_covers_the_whole_history(db, query):
    found = [m["message_id"] for p in walk(db, 2, chat_id="chat", query=query) for m in p["messages"]]
    assert sorted(found) == ["m000", "m010", "m020", "m030", "m040"]


def test_a_message_with_several_media_rows_stays_on_one_page(db):
    for mid in ("original", "preview"):
        db.register_media(mid, "m048", "chat", "image", mid, "image/png", "png", 10, mid, mid)
    first = db.page_messages(chat_id="chat", limit=2)
    assert [m["message_id"] for m in first["messages"]] == ["m048", "m048", "m049"]
    assert first["count"] == 2


def test_include_id_reaches_an_old_message(db):
    page = db.page_messages(chat_id="chat", limit=5, include_id="m005")
    ids = [m["message_id"] for m in page["messages"]]
    assert "m005" in ids and ids[-1] == "m049"
    assert db.page_messages(chat_id="chat", limit=5, include_id="missing")["count"] == 5
