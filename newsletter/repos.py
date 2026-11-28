"""The most popular AI repositories on GitHub: new ones rising fast, and the all-time biggest.

GitHub's search API answers one topic at a time, so each tracked topic is searched twice (created
recently, and all-time) and the results merge. Each run also records every repo's star count for
the day, so the page can show which repos gained the most stars over the last week.
"""

import json
import sqlite3
import time
from datetime import timedelta

import httpx

from . import config
from .ingest import now_utc

API = "https://api.github.com/search/repositories"


def search(client: httpx.Client, q: str) -> list[dict]:
    r = client.get(API, params={"q": q, "sort": "stars", "order": "desc", "per_page": config.REPOS_LIMIT})
    if r.status_code == 403 or r.status_code == 429:  # rate limited: wait out the minute once
        time.sleep(61)
        r = client.get(API, params={"q": q, "sort": "stars", "order": "desc", "per_page": config.REPOS_LIMIT})
    r.raise_for_status()
    return r.json().get("items", [])


def fetch() -> tuple[dict, set]:
    since = (now_utc() - timedelta(days=config.REPOS_NEW_DAYS)).date().isoformat()
    headers = {"Accept": "application/vnd.github+json", "User-Agent": config.USER_AGENT}
    if config.GITHUB_TOKEN:
        headers["Authorization"] = f"Bearer {config.GITHUB_TOKEN}"
    pause = 2.5 if config.GITHUB_TOKEN else 6.5
    repos, new = {}, set()
    with httpx.Client(timeout=30, headers=headers) as client:
        for topic in config.REPO_TOPICS:
            for fresh in (True, False):
                q = f"topic:{topic} archived:false" + (f" created:>={since}" if fresh else "")
                for r in search(client, q):
                    repos[r["full_name"]] = r
                    if fresh:
                        new.add(r["full_name"])
                time.sleep(pause)
    return repos, new


def run(conn: sqlite3.Connection) -> None:
    try:
        repos, new = fetch()
    except Exception as e:  # keep the last snapshot if GitHub is unreachable
        print(f"repos: skipped, {type(e).__name__}: {e}")
        return
    if not repos:
        print("repos: GitHub returned nothing, kept the last snapshot")
        return
    now = now_utc()
    today = now.date().isoformat()
    conn.execute("DELETE FROM gh_repos")
    for name, r in repos.items():
        conn.execute(
            "INSERT INTO gh_repos VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
            (name, (r.get("description") or "")[:300], r.get("language"), r["stargazers_count"],
             r.get("forks_count"), json.dumps(r.get("topics") or []), r.get("created_at"), r.get("pushed_at"),
             int(name in new), now.isoformat()),
        )
        conn.execute("INSERT OR REPLACE INTO repo_stars VALUES (?, ?, ?)", (name, today, r["stargazers_count"]))
    conn.execute("DELETE FROM repo_stars WHERE day < ?", ((now - timedelta(days=30)).date().isoformat(),))
    conn.commit()
    print(f"repos: {len(repos)} repositories, {len(new)} created in the last {config.REPOS_NEW_DAYS} days")
