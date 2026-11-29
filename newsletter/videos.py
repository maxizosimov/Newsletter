"""Explainer videos from YouTube, matched to the stories they explain.

Every channel has a public feed of its latest videos, so no API key is needed. The seed channels
live in config; a channel joins on its own once articles from several of our sources link to its
videos. Each video is embedded like a news article, so the page can put it next to the storyline
it explains.
"""

import re
import sqlite3
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timedelta

import feedparser
import httpx

from . import config
from .cluster import embed
from .db import to_blob
from .ingest import now_utc

FEED = "https://www.youtube.com/feeds/videos.xml?channel_id={}"
CHANNEL_ID_RE = re.compile(r'"(?:externalId|channelId)":"(UC[\w-]{22})"')
URL_RE = re.compile(r"https?://\S+")


def sync_channels(conn: sqlite3.Connection, now: str) -> None:
    for name, cid, kind in config.YOUTUBE_CHANNELS:
        conn.execute("INSERT INTO yt_channels (channel_id, name, kind, origin, added) VALUES (?, ?, ?, 'seed', ?) "
                     "ON CONFLICT(channel_id) DO UPDATE SET name = excluded.name, kind = excluded.kind",
                     (cid, name, kind, now))


def discover(conn: sqlite3.Connection, client: httpx.Client, now: str) -> list[str]:
    """Look up who made the videos our sources link to; follow channels several sources cite."""
    todo = conn.execute("SELECT DISTINCT video_id FROM video_mentions WHERE checked = 0 LIMIT 25").fetchall()
    for (vid,) in todo:
        cid = name = None
        try:
            r = client.get("https://www.youtube.com/oembed",
                           params={"url": f"https://www.youtube.com/watch?v={vid}", "format": "json"})
            if r.status_code == 200:
                name = r.json().get("author_name")
                page = client.get(r.json()["author_url"])
                hit = CHANNEL_ID_RE.search(page.text)
                cid = hit.group(1) if hit else None
        except (httpx.HTTPError, ValueError, KeyError):
            pass
        conn.execute("UPDATE video_mentions SET checked = 1, channel_id = ?, channel = ? WHERE video_id = ?",
                     (cid, name, vid))
    rows = conn.execute(
        """SELECT m.channel_id, MAX(m.channel) AS name, COUNT(DISTINCT i.source_id) AS citers
           FROM video_mentions m JOIN items i ON i.id = m.item_id
           WHERE m.channel_id IS NOT NULL AND m.channel_id NOT IN (SELECT channel_id FROM yt_channels)
           GROUP BY m.channel_id HAVING citers >= ?""", (config.VIDEO_CHANNEL_MIN_CITERS,)).fetchall()
    for r in rows:
        # Found through articles, so it may not be all AI: its videos need an AI word or a story match.
        conn.execute("INSERT OR IGNORE INTO yt_channels (channel_id, name, kind, origin, added) "
                     "VALUES (?, ?, 'mixed', 'discovered', ?)", (r["channel_id"], r["name"] or r["channel_id"], now))
    return [r["name"] for r in rows]


def fetch(client: httpx.Client, channel: sqlite3.Row) -> list[dict]:
    r = client.get(FEED.format(channel["channel_id"]))
    r.raise_for_status()
    out = []
    for e in feedparser.parse(r.content).entries:
        if "/shorts/" in e.get("link", "") or not e.get("yt_videoid"):
            continue
        thumbs = e.get("media_thumbnail") or [{}]
        out.append({
            "id": e["yt_videoid"], "channel_id": channel["channel_id"], "channel": channel["name"],
            "title": e.get("title", "")[:300], "description": (e.get("summary") or "")[:1500],
            "published": datetime.fromisoformat(e["published"]).isoformat(),
            "views": int((e.get("media_statistics") or {}).get("views") or 0),
            "thumbnail": thumbs[0].get("url"),
        })
    return out


def video_text(v: sqlite3.Row) -> str:
    # The title says what it's about; the description's first lines add context, minus links and
    # the sponsor read that often opens it.
    desc = URL_RE.sub("", v["description"] or "")
    return f"{v['title']}. {desc[:300]}"


def run(conn: sqlite3.Connection) -> None:
    now = now_utc().isoformat()
    sync_channels(conn, now)
    headers = {"User-Agent": config.USER_AGENT, "Accept-Language": "en"}
    with httpx.Client(timeout=20, follow_redirects=True, headers=headers) as client:
        found = discover(conn, client, now)
        channels = conn.execute("SELECT * FROM yt_channels").fetchall()

        def one(ch):
            try:
                return fetch(client, ch)
            except (httpx.HTTPError, ValueError) as e:
                print(f"  ! {ch['name']}: {type(e).__name__}")
                return []

        with ThreadPoolExecutor(8) as pool:
            batches = list(pool.map(one, channels))
    cutoff = (now_utc() - timedelta(days=config.VIDEOS_DAYS)).isoformat()
    added = 0
    for v in (v for b in batches for v in b if v["published"] >= cutoff):
        cur = conn.execute(
            "INSERT INTO videos (id, channel_id, channel, title, description, published, views, thumbnail, fetched) "
            "VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?) ON CONFLICT(id) DO UPDATE SET views = excluded.views, "
            "title = excluded.title, fetched = excluded.fetched",
            (v["id"], v["channel_id"], v["channel"], v["title"], v["description"], v["published"], v["views"],
             v["thumbnail"], now))
        added += cur.rowcount
    conn.execute("DELETE FROM videos WHERE published < ?", (cutoff,))
    conn.commit()
    todo = conn.execute("SELECT * FROM videos WHERE embedding IS NULL").fetchall()
    if todo:
        for v, vec in zip(todo, embed([video_text(v) for v in todo])):
            conn.execute("UPDATE videos SET embedding = ? WHERE id = ?", (to_blob(vec), v["id"]))
        conn.commit()
    total = conn.execute("SELECT COUNT(*) FROM videos").fetchone()[0]
    print(f"videos: {len(channels)} channels, {total} recent videos ({len(todo)} new)"
          + (f"; now following {', '.join(found)}" if found else ""))
