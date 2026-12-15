"""Keep what the 30-day cleanup removes, one file per month: data/archive/YYYY-MM.db.

The working database only holds the last RETENTION_DAYS of articles, so it stays small. Before
ingest.prune deletes old articles, and the stories and storylines left without any, they are
copied here: articles (with their outbound links) by the month they were published, stories and
storylines by the month they were last seen. Embeddings and centroids are left out; they are only
useful while a story can still grow, and they are most of the size.

Each archive is a plain SQLite file with the same column names as the working tables, so it can be
opened and queried directly. Copying is idempotent: a row archived twice is just replaced.
"""

import sqlite3
from pathlib import Path

from . import config

# Columns that are only needed for clustering, never for reading the archive.
SKIP = {"embedding", "centroid"}
TABLES = ("items", "links", "stories", "umbrellas")


def path_for(month: str) -> Path:
    return config.ARCHIVE_DIR / f"{month}.db"


def _columns(conn: sqlite3.Connection, table: str) -> list[str]:
    return [r[1] for r in conn.execute(f"PRAGMA main.table_info({table})") if r[1] not in SKIP]


def _open(month: str, main: sqlite3.Connection) -> sqlite3.Connection:
    config.ARCHIVE_DIR.mkdir(parents=True, exist_ok=True)
    arc = sqlite3.connect(path_for(month))
    for table in TABLES:
        cols = _columns(main, table)
        key = "PRIMARY KEY (item_id, domain)" if table == "links" else None
        defs = [f"{c} PRIMARY KEY" if c == "id" else c for c in cols]
        arc.execute(f"CREATE TABLE IF NOT EXISTS {table} ({', '.join(defs + ([key] if key else []))})")
        # Columns added to the working schema later are added here too.
        have = {r[1] for r in arc.execute(f"PRAGMA table_info({table})")}
        for c in cols:
            if c not in have:
                arc.execute(f"ALTER TABLE {table} ADD COLUMN {c}")
    return arc


def _copy(main: sqlite3.Connection, table: str, where: str, args: tuple, month_expr: str) -> dict[str, int]:
    """Copy the rows of `table` matching `where` into the archive of each one's month."""
    cols = _columns(main, table)
    sel = ", ".join(cols)
    marks = ", ".join("?" * len(cols))
    counts: dict[str, int] = {}
    months = [r[0] for r in main.execute(
        f"SELECT DISTINCT substr({month_expr}, 1, 7) FROM {table} WHERE {where}", args)]
    for month in months:
        rows = main.execute(f"SELECT {sel} FROM {table} WHERE ({where}) AND substr({month_expr}, 1, 7) = ?",
                            (*args, month)).fetchall()
        arc = _open(month, main)
        with arc:
            arc.executemany(f"INSERT OR REPLACE INTO {table} ({sel}) VALUES ({marks})", [tuple(r) for r in rows])
            if table == "items":
                ids = [r[0] for r in main.execute(
                    f"SELECT id FROM items WHERE ({where}) AND substr({month_expr}, 1, 7) = ?", (*args, month))]
                for i in range(0, len(ids), 500):
                    chunk = ids[i:i + 500]
                    links = main.execute(f"SELECT item_id, domain FROM links WHERE item_id IN "
                                         f"({', '.join('?' * len(chunk))})", chunk).fetchall()
                    arc.executemany("INSERT OR REPLACE INTO links (item_id, domain) VALUES (?, ?)",
                                    [tuple(r) for r in links])
        arc.close()
        counts[month] = len(rows)
    return counts


def items_before(main: sqlite3.Connection, cutoff: str) -> dict[str, int]:
    return _copy(main, "items", "published < ?", (cutoff,), "published")


def orphan_stories(main: sqlite3.Connection) -> dict[str, int]:
    return _copy(main, "stories",
                 "id NOT IN (SELECT DISTINCT story_id FROM items WHERE story_id IS NOT NULL)", (), "last_seen")


def orphan_umbrellas(main: sqlite3.Connection) -> dict[str, int]:
    return _copy(main, "umbrellas",
                 "id NOT IN (SELECT DISTINCT umbrella_id FROM stories WHERE umbrella_id IS NOT NULL)", (), "last_seen")
