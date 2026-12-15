"""Write the page: one static HTML file with the data embedded, plus the data as JSON."""

import json
import sqlite3
from datetime import datetime

from jinja2 import Environment, FileSystemLoader, select_autoescape

from . import config, views
from .interests import PRIORITY

# Where the page is published; the small feed links each story back into it.
PAGE_URL = "https://maxizosimov.github.io/Newsletter/"
FEED_STORIES = 5


def run(conn: sqlite3.Connection) -> None:
    data = views.build(conn)
    env = Environment(loader=FileSystemLoader(config.ROOT / "newsletter" / "templates"),
                      autoescape=select_autoescape())
    page = env.get_template("brief.html").render(data=data)
    config.OUTPUT_DIR.mkdir(exist_ok=True)
    (config.OUTPUT_DIR / "index.html").write_text(page, encoding="utf-8")
    (config.OUTPUT_DIR / "data.json").write_text(json.dumps(data), encoding="utf-8")
    (config.OUTPUT_DIR / "latest.json").write_text(json.dumps(feed(data), ensure_ascii=False), encoding="utf-8")
    print(f"render: {len(data['storylines'])} storylines -> {config.OUTPUT_DIR / 'index.html'}")


def feed(data: dict) -> dict:
    """The top stories of the Priority sections (Models, Tools, Discoveries), for other sites to show."""
    generated = data.get("generated") or ""
    try:
        edition = f"{datetime.fromisoformat(generated):%A %-d %B %Y}"
    except ValueError:
        edition = ""
    stories = []
    try:
        for s in priority(data.get("storylines") or [])[:FEED_STORIES]:
            when = latest(s)
            stories.append({
                "headline": s.get("headline") or s.get("kicker") or "",
                "essence": s.get("kicker") or "",
                # Times in the data are UTC, to the minute.
                "when": (when + ":00+00:00" if len(when) == 16 else when) or None,
                "url": f"{PAGE_URL}#s/{s['id']}" if s.get("id") is not None else None,
            })
    except (KeyError, TypeError, AttributeError) as e:
        print(f"render: latest.json left empty ({e})")
        stories = []
    return {"updated": generated, "edition": edition, "stories": stories}


def latest(s: dict) -> str:
    return s.get("latest_at") or s.get("broke_at") or s.get("first_seen") or ""


def priority(storylines: list[dict]) -> list[dict]:
    """The top of the page with the default settings: stories from the Models, Tools and Discoveries
    sections, in the page's own order."""
    top = [s for s in front_page(storylines) if s.get("section") in PRIORITY]
    # Written-up stories first; headline-only ones fill in when there aren't enough yet.
    return [s for s in top if not s.get("raw")] + [s for s in top if s.get("raw")]


def front_page(storylines: list[dict]) -> list[dict]:
    """The page's own order: newest day first, the biggest stories first within a day."""
    days: dict[str, list[dict]] = {}
    for s in storylines:  # already sorted by heat
        days.setdefault(latest(s)[:10], []).append(s)
    return [s for d in sorted(days, reverse=True) for s in days[d]]
