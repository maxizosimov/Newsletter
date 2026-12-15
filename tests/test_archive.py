"""The cleanup moves old articles, stories and storylines to monthly archives instead of losing them."""

import sqlite3
from datetime import datetime, timezone

import pytest

from newsletter import config, db, ingest


@pytest.fixture
def conn(tmp_path, monkeypatch):
    monkeypatch.setattr(config, "DATA_DIR", tmp_path)
    monkeypatch.setattr(config, "DB_PATH", tmp_path / "newsletter.db")
    monkeypatch.setattr(config, "ARCHIVE_DIR", tmp_path / "archive")
    monkeypatch.setattr(config, "ARCHIVE", True)
    monkeypatch.setattr(ingest, "now_utc", lambda: datetime(2026, 12, 15, tzinfo=timezone.utc))
    c = db.connect()
    yield c
    c.close()


def add_story(conn, sid, published, umbrella=None):
    if umbrella:
        conn.execute("INSERT OR IGNORE INTO umbrellas (id, centroid, first_seen, last_seen, headline) "
                     "VALUES (?, x'00', ?, ?, ?)", (umbrella, published, published, f"saga {umbrella}"))
    conn.execute("INSERT INTO stories (id, centroid, first_seen, last_seen, headline, umbrella_id) "
                 "VALUES (?, x'00', ?, ?, ?, ?)", (sid, published, published, f"story {sid}", umbrella))
    cur = conn.execute("INSERT INTO items (url, title, publisher, domain, published, fetched, embedding, story_id) "
                       "VALUES (?, ?, 'X', 'x.com', ?, ?, x'01', ?)",
                       (f"https://x.com/{sid}", f"item {sid}", published, published, sid))
    conn.execute("INSERT INTO links (item_id, domain) VALUES (?, 'openai.com')", (cur.lastrowid,))


def read(month, sql):
    arc = sqlite3.connect(config.ARCHIVE_DIR / f"{month}.db")
    try:
        return arc.execute(sql).fetchall()
    finally:
        arc.close()


def test_old_rows_move_to_their_month(conn):
    add_story(conn, 1, "2026-10-20T08:00:00+00:00", umbrella=7)   # October, past retention
    add_story(conn, 2, "2026-11-10T08:00:00+00:00")               # November, past retention
    add_story(conn, 3, "2026-12-10T08:00:00+00:00", umbrella=8)   # recent, stays
    ingest.prune(conn)
    conn.commit()

    assert [r[0] for r in conn.execute("SELECT id FROM stories")] == [3]
    assert [r[0] for r in conn.execute("SELECT id FROM umbrellas")] == [8]
    assert read("2026-10", "SELECT title FROM items") == [("item 1",)]
    assert read("2026-10", "SELECT id, headline FROM stories") == [(1, "story 1")]
    assert read("2026-10", "SELECT id, headline FROM umbrellas") == [(7, "saga 7")]
    assert read("2026-10", "SELECT domain FROM links") == [("openai.com",)]
    assert read("2026-11", "SELECT title FROM items") == [("item 2",)]
    assert not (config.ARCHIVE_DIR / "2026-12.db").exists()
    # Embeddings and centroids are left behind: they are most of the size and only help clustering.
    cols = {r[1] for r in read("2026-10", "PRAGMA table_info(items)")}
    assert "embedding" not in cols and "title" in cols


def test_archiving_twice_adds_to_the_same_file(conn):
    add_story(conn, 1, "2026-11-01T08:00:00+00:00")
    ingest.prune(conn)
    add_story(conn, 2, "2026-11-02T08:00:00+00:00")
    ingest.prune(conn)
    assert read("2026-11", "SELECT id FROM stories ORDER BY id") == [(1,), (2,)]


def test_without_the_archive_nothing_is_deleted(conn, monkeypatch):
    monkeypatch.setattr(config, "ARCHIVE", False)
    add_story(conn, 1, "2026-10-20T08:00:00+00:00")
    ingest.prune(conn)
    assert conn.execute("SELECT count(*) FROM items").fetchone()[0] == 1
    assert not config.ARCHIVE_DIR.exists()
