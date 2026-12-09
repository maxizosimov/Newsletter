import json
import sqlite3
from urllib.parse import urlparse

import numpy as np

from . import config

SCHEMA = """
CREATE TABLE IF NOT EXISTS sources (
    id INTEGER PRIMARY KEY,
    name TEXT NOT NULL,
    url TEXT NOT NULL UNIQUE,
    kind TEXT NOT NULL,
    domain TEXT,
    status TEXT NOT NULL DEFAULT 'active',      -- active | candidate | muted
    origin TEXT NOT NULL DEFAULT 'seed',        -- seed | discovered
    added TEXT,
    status_changed TEXT,
    last_fetched TEXT,
    last_error TEXT,
    fail_count INTEGER NOT NULL DEFAULT 0
);
CREATE TABLE IF NOT EXISTS items (
    id INTEGER PRIMARY KEY,
    url TEXT NOT NULL UNIQUE,
    title TEXT NOT NULL,
    snippet TEXT,
    publisher TEXT NOT NULL,
    domain TEXT NOT NULL,
    source_id INTEGER REFERENCES sources(id),
    published TEXT NOT NULL,
    fetched TEXT NOT NULL,
    embedding BLOB,
    story_id INTEGER REFERENCES stories(id)
);
CREATE INDEX IF NOT EXISTS items_story ON items(story_id);
CREATE INDEX IF NOT EXISTS items_published ON items(published);
CREATE INDEX IF NOT EXISTS items_domain ON items(domain);
-- Outbound links: which sites an item points readers to. Feeds discovery and "deep" grades.
CREATE TABLE IF NOT EXISTS links (
    item_id INTEGER NOT NULL REFERENCES items(id) ON DELETE CASCADE,
    domain TEXT NOT NULL,
    PRIMARY KEY (item_id, domain)
);
CREATE TABLE IF NOT EXISTS stories (
    id INTEGER PRIMARY KEY,
    centroid BLOB NOT NULL,
    first_seen TEXT NOT NULL,
    last_seen TEXT NOT NULL,
    n_items INTEGER NOT NULL DEFAULT 0,
    headline TEXT,
    kicker TEXT,
    summary TEXT,
    layer TEXT,
    lens TEXT,
    kind TEXT,
    scope TEXT,                                  -- core | adjacent | offtopic
    importance INTEGER,
    status TEXT,
    enriched_n INTEGER NOT NULL DEFAULT 0,
    umbrella_id INTEGER REFERENCES umbrellas(id)
);
CREATE TABLE IF NOT EXISTS umbrellas (
    id INTEGER PRIMARY KEY,
    centroid BLOB NOT NULL,
    first_seen TEXT NOT NULL,
    last_seen TEXT NOT NULL,
    n_stories INTEGER NOT NULL DEFAULT 0,
    kicker TEXT,
    headline TEXT,
    why TEXT,
    seed_text TEXT,                              -- the founding story; matches are judged against it
    written_n INTEGER NOT NULL DEFAULT 0
);
CREATE TABLE IF NOT EXISTS outlets (
    domain TEXT PRIMARY KEY,
    name TEXT NOT NULL,
    prior REAL NOT NULL,
    fast REAL NOT NULL,
    deep REAL NOT NULL,
    n_items INTEGER NOT NULL,
    n_multi INTEGER NOT NULL,
    n_early INTEGER NOT NULL,
    cited_by INTEGER NOT NULL,
    updated TEXT NOT NULL
);
-- Every headline that announces a model launch, found by the release tracker. Kept for good.
CREATE TABLE IF NOT EXISTS launches (
    url TEXT NOT NULL,
    provider TEXT NOT NULL,
    model TEXT NOT NULL,
    model_key TEXT NOT NULL,
    open_weights INTEGER NOT NULL,
    title TEXT NOT NULL,
    publisher TEXT,
    domain TEXT,
    published TEXT NOT NULL,
    PRIMARY KEY (url, provider, model_key)
);
CREATE INDEX IF NOT EXISTS launches_model ON launches (provider, model_key);
-- Latest snapshot of Hugging Face's trending models, minus quantized re-uploads.
CREATE TABLE IF NOT EXISTS hf_trending (
    rank INTEGER PRIMARY KEY,
    model_id TEXT NOT NULL,
    org TEXT NOT NULL,
    likes INTEGER,
    downloads INTEGER,
    trending REAL,
    task TEXT,
    created TEXT,
    fetched TEXT NOT NULL
);
-- Latest snapshot of the most-starred AI repositories on GitHub.
CREATE TABLE IF NOT EXISTS gh_repos (
    name TEXT PRIMARY KEY,                      -- owner/repo
    description TEXT,
    language TEXT,
    stars INTEGER NOT NULL,
    forks INTEGER,
    topics TEXT,
    created TEXT,
    pushed TEXT,
    is_new INTEGER NOT NULL DEFAULT 0,          -- created within REPOS_NEW_DAYS
    fetched TEXT NOT NULL
);
-- One star count per repository per day, so the page can show which repos are gaining fastest.
CREATE TABLE IF NOT EXISTS repo_stars (
    name TEXT NOT NULL,
    day TEXT NOT NULL,
    stars INTEGER NOT NULL,
    PRIMARY KEY (name, day)
);
-- Latest models.dev snapshot for the tracked labs.
CREATE TABLE IF NOT EXISTS catalog (
    lab TEXT NOT NULL,
    model_id TEXT NOT NULL,
    name TEXT NOT NULL,
    released TEXT NOT NULL,
    open_weights INTEGER,
    input_cost REAL,
    output_cost REAL,
    context INTEGER,
    fetched TEXT NOT NULL,
    PRIMARY KEY (lab, model_id)
);
-- New tech products: launches posted by their makers (Product Hunt, Show HN) and launch headlines
-- from tech news. Kept a little longer than the Launches page shows them.
CREATE TABLE IF NOT EXISTS products (
    url TEXT PRIMARY KEY,
    kind TEXT NOT NULL,                         -- producthunt | showhn | news
    name TEXT NOT NULL,                         -- the product (makers' posts) or the headline (news)
    company TEXT,                               -- who launched it, when the headline says
    tagline TEXT,
    publisher TEXT NOT NULL,
    domain TEXT,
    discussion TEXT,                            -- Hacker News thread
    points INTEGER,
    comments INTEGER,
    published TEXT NOT NULL,
    fetched TEXT NOT NULL,
    embedding BLOB
);
CREATE INDEX IF NOT EXISTS products_published ON products(published);
-- YouTube channels whose feeds are read: the seed list plus channels our sources keep linking to.
CREATE TABLE IF NOT EXISTS yt_channels (
    channel_id TEXT PRIMARY KEY,
    name TEXT NOT NULL,
    kind TEXT NOT NULL DEFAULT 'creator',       -- creator | mixed | lab
    origin TEXT NOT NULL DEFAULT 'seed',
    added TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS videos (
    id TEXT PRIMARY KEY,                        -- YouTube video id
    channel_id TEXT NOT NULL,
    channel TEXT NOT NULL,
    title TEXT NOT NULL,
    description TEXT,
    published TEXT NOT NULL,
    views INTEGER,
    thumbnail TEXT,
    fetched TEXT NOT NULL,
    embedding BLOB
);
-- YouTube videos linked from articles we read, for finding new channels.
CREATE TABLE IF NOT EXISTS video_mentions (
    video_id TEXT NOT NULL,
    item_id INTEGER NOT NULL REFERENCES items(id) ON DELETE CASCADE,
    channel_id TEXT,
    channel TEXT,
    checked INTEGER NOT NULL DEFAULT 0,
    PRIMARY KEY (video_id, item_id)
);
CREATE TABLE IF NOT EXISTS discovery (
    domain TEXT PRIMARY KEY,
    mentions INTEGER NOT NULL,
    citers INTEGER NOT NULL,
    first_seen TEXT NOT NULL,
    tried_at TEXT,
    result TEXT
);
"""


# Columns added after a table first shipped; the database on the data branch gets them on next run.
MIGRATIONS = [
    ("umbrellas", "seed_text", "TEXT"),
    ("stories", "interest", "REAL"),
    ("stories", "triaged_n", "INTEGER NOT NULL DEFAULT 0"),
    # 1 when a story is a new development in its storyline, 0 when it repeats news already there.
    ("stories", "development", "INTEGER"),
    # Which version of the writing prompts wrote a story or storyline (see config.WRITING_STYLE).
    ("stories", "style", "INTEGER NOT NULL DEFAULT 0"),
    ("umbrellas", "style", "INTEGER NOT NULL DEFAULT 0"),
]


def connect() -> sqlite3.Connection:
    config.DATA_DIR.mkdir(exist_ok=True)
    conn = sqlite3.connect(config.DB_PATH)
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA foreign_keys = ON")
    conn.executescript(SCHEMA)
    for table, column, kind in MIGRATIONS:
        have = {r[1] for r in conn.execute(f"PRAGMA table_info({table})")}
        if column not in have:
            conn.execute(f"ALTER TABLE {table} ADD COLUMN {column} {kind}")
    return conn


def domain_of(url: str) -> str:
    host = urlparse(url).netloc.lower().split(":")[0]
    return host[4:] if host.startswith("www.") else host


def to_blob(v: np.ndarray) -> bytes:
    return np.asarray(v, dtype=np.float32).tobytes()


def from_blob(b: bytes) -> np.ndarray:
    return np.frombuffer(b, dtype=np.float32)


def sync_sources(conn: sqlite3.Connection, now: str) -> None:
    """Make the seed file the source of truth for seeded sources."""
    seeds = json.loads(config.SOURCES_FILE.read_text())
    for s in seeds:
        domain = s.get("domain") or (None if s["kind"] == "aggregator" else domain_of(s["url"]))
        conn.execute(
            "INSERT INTO sources (name, url, kind, domain, origin, added) VALUES (?, ?, ?, ?, 'seed', ?) "
            "ON CONFLICT(url) DO UPDATE SET name = excluded.name, kind = excluded.kind, domain = excluded.domain",
            (s["name"], s["url"], s["kind"], domain, now),
        )
    conn.commit()
