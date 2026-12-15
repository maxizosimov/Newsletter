"""New tech products from any company: what makers launch themselves, and launch news.

Three kinds of source, all public feeds (no API keys):
- Product Hunt: each post is a product, with its tagline.
- Show HN: makers showing what they built, with Hacker News points and comments.
- Tech news sites: a headline counts when it says someone launched, unveiled or released something
  (no language model, just the wording), and isn't a review, deal, how-to or rumour.

News headlines are embedded so the page can merge coverage of the same launch from several sites.
"""

import re
import sqlite3
from concurrent.futures import ThreadPoolExecutor
from datetime import timedelta
from urllib.parse import urlparse

import feedparser
import httpx

from . import config
from .cluster import embed
from .db import domain_of, to_blob
from .ingest import clean, entry_time, now_utc
from .models import save_tools

LAUNCH = re.compile(config.LAUNCH_RE, re.I)
NOT_LAUNCH = re.compile(config.NOT_LAUNCH_RE, re.I)
# Who launched it: the capitalised words before the verb ("Meta is launching", "Nothing's Phone 4 debuts").
WHO_RE = re.compile(r"^((?:[A-Z0-9][\w&.'’+-]*)(?:\s+[A-Z0-9][\w&.'’+-]*){0,3}?)(?:['’]s)?\s+"
                    r"(?:is\s+|has\s+|just\s+|officially\s+|quietly\s+|finally\s+|now\s+)*"
                    r"(?:launch|unveil|introduc|debut|releas|roll|reveal|announc|ships|opens|goes)")
NOT_WHO = {"You", "Here", "This", "The", "A", "An", "It", "Why", "How", "What", "New", "Now", "Today"}
SHOW_HN_SPLIT = re.compile(r"\s+[–—-]\s+|:\s+|,\s+")
POINTS_RE = re.compile(r"Points:\s*(\d+)")
COMMENTS_RE = re.compile(r"#\s*Comments:\s*(\d+)")
FIRST_P_RE = re.compile(r"<p>(.*?)</p>", re.S)
# Feed summaries often end in a "read more" link.
MORE_RE = re.compile(r"\s*(?:\[…\]|(?:read more|continue reading)\s*(?:\.\.\.|…)?|more\s*(?:\.\.\.|…))\s*$", re.I)


def is_launch(title: str) -> bool:
    return bool(LAUNCH.search(title)) and not NOT_LAUNCH.search(title)


def company_of(title: str) -> str | None:
    hit = WHO_RE.match(title)
    if not hit or hit.group(1).split()[0] in NOT_WHO:
        return None
    return hit.group(1)


def name_from_url(url: str) -> str:
    """"github.com/petabyt/clanker-rkqemu" -> "clanker-rkqemu", "draftmux.raine.dev" -> "draftmux"."""
    p = urlparse(url)
    host = domain_of(url)
    if host in ("github.com", "gitlab.com", "codeberg.org") and p.path.strip("/").count("/") >= 1:
        return p.path.strip("/").split("/")[1]
    return host.split(".")[0] if host else url


def parse_show_hn(e) -> dict:
    title = re.sub(r"^Show HN:\s*", "", clean(e.get("title", ""), 300))
    parts = SHOW_HN_SPLIT.split(title, maxsplit=1)
    # "GoModel – an open-source AI gateway": a name, then what it is. "A GUI for polishing ..." has no
    # name of its own, so the project's address names it.
    if len(parts) == 2 and len(parts[0].split()) <= 4 and not re.match(r"(?i)(a|an|the|i|we|my|our)\b", parts[0]):
        name, tagline = parts
    else:
        name, tagline = name_from_url(e.get("link", "")), title
    summary = e.get("summary", "")
    points, comments = POINTS_RE.search(summary), COMMENTS_RE.search(summary)
    return {
        "kind": "showhn", "name": name, "company": None, "tagline": tagline[:300], "publisher": "Show HN",
        "url": e["link"], "domain": domain_of(e["link"]), "discussion": e.get("comments"),
        "points": int(points.group(1)) if points else None, "comments": int(comments.group(1)) if comments else None,
    }


def parse_product_hunt(e) -> dict:
    first = FIRST_P_RE.search(e.get("summary", "") or "")
    return {
        "kind": "producthunt", "name": clean(e.get("title", ""), 120), "company": None,
        "tagline": clean(first.group(1) if first else "", 300), "publisher": "Product Hunt",
        "url": e["link"].split("?")[0], "domain": "producthunt.com", "discussion": None, "points": None, "comments": None,
    }


def parse_news(e, publisher: str) -> dict | None:
    title = clean(e.get("title", ""), 300)
    if not is_launch(title):
        return None
    return {
        "kind": "news", "name": title, "company": company_of(title), "tagline": MORE_RE.sub("", clean(e.get("summary", ""), 280)),
        "publisher": publisher, "url": e["link"], "domain": domain_of(e["link"]), "discussion": None,
        "points": None, "comments": None,
    }


def fetch(client: httpx.Client, name: str, url: str, kind: str) -> list[dict]:
    r = client.get(url)
    r.raise_for_status()
    out = []
    for e in feedparser.parse(r.content).entries:
        if not e.get("link") or not e.get("title"):
            continue
        p = {"showhn": parse_show_hn, "producthunt": parse_product_hunt}.get(kind)
        row = p(e) if p else parse_news(e, name)
        if row:
            row["published"] = (entry_time(e) or now_utc()).isoformat()
            out.append(row)
    return out


def run(conn: sqlite3.Connection) -> None:
    now = now_utc()
    headers = {"User-Agent": config.USER_AGENT}
    with httpx.Client(timeout=20, follow_redirects=True, headers=headers) as client:
        def one(feed):
            try:
                return fetch(client, *feed)
            except (httpx.HTTPError, ValueError) as e:
                print(f"  ! {feed[0]}: {type(e).__name__}")
                return []

        with ThreadPoolExecutor(8) as pool:
            rows = [r for batch in pool.map(one, config.PRODUCT_FEEDS) for r in batch]
    cutoff = (now - timedelta(days=config.LAUNCHES_DAYS + 3)).isoformat()
    added = 0
    for r in rows:
        if r["published"] < cutoff:
            continue
        cur = conn.execute(
            "INSERT INTO products (url, kind, name, company, tagline, publisher, domain, discussion, points, comments, "
            "published, fetched) VALUES (:url, :kind, :name, :company, :tagline, :publisher, :domain, :discussion, "
            ":points, :comments, :published, :fetched) ON CONFLICT(url) DO UPDATE SET points = excluded.points, "
            "comments = excluded.comments, fetched = excluded.fetched",
            {**r, "fetched": now.isoformat()})
        added += cur.rowcount
    # Labs' named launches (tools, apps, agents, features) from everything the news feeds brought in.
    labs = 0
    for it in conn.execute("SELECT url, title, publisher, domain, published FROM items WHERE published >= ?", (cutoff,)).fetchall():
        labs += save_tools(conn, dict(it))
    conn.execute("DELETE FROM products WHERE published < ?", (cutoff,))
    conn.commit()
    # Embed launch headlines so the page can merge several sites' coverage of the same launch. Without
    # the embedding model each headline just stands alone.
    todo = conn.execute("SELECT url, name, tagline FROM products WHERE kind = 'news' AND embedding IS NULL").fetchall()
    if todo:
        try:
            vecs = embed([f"{t['name']}. {(t['tagline'] or '')[:200]}" for t in todo])
        except httpx.HTTPError as e:
            print(f"  ! launches not embedded: {type(e).__name__}")
        else:
            for t, v in zip(todo, vecs):
                conn.execute("UPDATE products SET embedding = ? WHERE url = ?", (to_blob(v), t["url"]))
            conn.commit()
    counts = dict(conn.execute("SELECT kind, COUNT(*) FROM products GROUP BY kind").fetchall())
    print(f"products: {counts.get('news', 0)} launch headlines, {counts.get('lab', 0)} lab launches, "
          f"{counts.get('producthunt', 0)} Product Hunt, {counts.get('showhn', 0)} Show HN ({len(rows)} fetched)")
