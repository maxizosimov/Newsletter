"""Turn the database into the data the page shows: storylines, their angles, momentum and sources."""

import json
import math
import urllib.parse
import re
import sqlite3
from collections import defaultdict
from datetime import datetime, timedelta

import numpy as np

from . import config, interests
from .db import from_blob
from .ingest import now_utc
from .triage import passes

BUCKET_HOURS = 6
# Each storyline links to this many others, the closest first, so the reader can keep going deeper.
DOORS = 12
DOORS_MIN = 4
# Below this similarity a link is only offered when it shares a named company, person or product.
# Measured after removing what all of today's stories have in common ("it's AI news").
DOOR_MIN_SIM = 0.30
DOOR_NAME_MIN_SIM = 0.10
# Storylines this close (same measure), naming the same company, product or person, are one saga.
# Measured on Dec 8: the parts of the AI encryption story sat at 0.64-0.87, unrelated pairs below 0.6
# unless they shared no names.
SAGA_MIN_SIM = 0.62

NAME_RE = re.compile(r"\b[A-Z][A-Za-z0-9]*(?:[-.][A-Za-z0-9]+)*\b")
NOT_NAMES = {
    "AI", "The", "A", "An", "And", "Of", "In", "On", "For", "To", "With", "New", "How", "Why", "What",
    "Is", "Are", "As", "At", "By", "From", "Its", "It", "After", "Over", "Into", "More", "Than", "Says",
    "Report", "First", "Big", "Tech", "US", "U.S", "CEO", "Inc", "Model", "Models", "Data", "Open",
}


SENTENCE_START_RE = re.compile(r"(?:^|[.!?:]\s+|\s[-\u2014]\s)([A-Z][A-Za-z0-9]*)")


def names_in(text: str) -> set[str]:
    """Companies, people and products named in sentence-case text, a cheap stand-in for entities.
    A capitalised word only counts when it isn't just starting a sentence."""
    text = text or ""
    starts = {m.start(1) for m in SENTENCE_START_RE.finditer(text)}
    return {m.group() for m in NAME_RE.finditer(text)
            if m.start() not in starts and m.group() not in NOT_NAMES and len(m.group()) > 1
            and not m.group().startswith("AI-")}


def coverage_bonus(n_outlets: int) -> int:
    return (n_outlets >= 5) + (n_outlets >= 15)


def iso(dt: datetime) -> str:
    return dt.isoformat(timespec="minutes")


def build(conn: sqlite3.Connection) -> dict:
    now = now_utc()
    cutoff = now - timedelta(hours=config.WINDOW_HOURS)
    outlets = {r["domain"]: r for r in conn.execute("SELECT * FROM outlets")}
    on_probation = {r[0] for r in conn.execute("SELECT id FROM sources WHERE status = 'candidate'")}

    stories = conn.execute(
        "SELECT * FROM stories WHERE last_seen >= ? AND enriched_n > 0 AND scope != 'offtopic'",
        (cutoff.isoformat(),),
    ).fetchall()
    items_by_story = defaultdict(list)
    if stories:
        marks = ",".join("?" * len(stories))
        for i in conn.execute(f"SELECT * FROM items WHERE story_id IN ({marks}) ORDER BY published",
                              [s["id"] for s in stories]):
            items_by_story[i["story_id"]].append(i)
    umbrellas = {u["id"]: u for u in conn.execute(
        "SELECT * FROM umbrellas WHERE last_seen >= ?", (cutoff.isoformat(),))}

    def deep(i):
        o = outlets.get(i["domain"])
        return o["deep"] if o else config.DEFAULT_OUTLET_PRIOR

    def link(i):
        return {"publisher": i["publisher"], "title": i["title"], "url": i["url"], "time": i["published"][:16]}

    source_kind = {r["id"]: r["kind"] for r in conn.execute("SELECT id, kind FROM sources")}
    groups = defaultdict(list)
    for s in stories:
        items = items_by_story[s["id"]]
        # A story from sources on probation alone stays hidden until another source picks it up.
        if not items or all(i["source_id"] in on_probation for i in items):
            continue
        domains = {i["domain"] for i in items}
        # Same gate as the write-up step: only interesting or widely covered stories are shown.
        if s["triaged_n"] and not passes(s["interest"] or 0, s["scope"], len(domains)):
            continue
        best = max(items, key=lambda i: (deep(i), -datetime.fromisoformat(i["published"]).timestamp()))
        # A story not yet placed in a storyline stands alone (negative id keeps the keys apart).
        groups[s["umbrella_id"] or -s["id"]].append({
            "row": s, "items": items, "domains": domains,
            "view": {
                "kicker": s["kicker"], "headline": s["headline"], "summary": s["summary"],
                "outlets": len(domains), "best": link(best), "layer": s["layer"],
            },
        })

    result = []
    for uid, members in groups.items():
        members.sort(key=lambda m: len(m["domains"]), reverse=True)
        lead = members[0]["row"]
        u = umbrellas.get(uid)
        items = sorted((i for m in members for i in m["items"]), key=lambda i: i["published"])
        domains = {i["domain"] for i in items}
        importance = max(m["row"]["importance"] or 1 for m in members)
        size = min(5, importance + coverage_bonus(len(domains)))

        # Momentum: how many outlets joined the story in each 6-hour slot of the window.
        n_buckets = config.WINDOW_HOURS // BUCKET_HOURS
        buckets = [0] * n_buckets
        seen = set()
        for i in items:
            if i["domain"] in seen:
                continue
            seen.add(i["domain"])
            age_h = (now - datetime.fromisoformat(i["published"])).total_seconds() / 3600
            buckets[max(0, n_buckets - 1 - int(max(age_h, 0) // BUCKET_HOURS))] += 1
        rising = sum(buckets[-2:])

        last_seen = datetime.fromisoformat(max(i["published"] for i in items))
        age_h = max(0.0, (now - last_seen).total_seconds() / 3600)

        # Who broke it: a stray older article clustered in shouldn't count, so skip the earliest tenth.
        first = items[len(items) // 10]
        # Each story is one development; when it broke is its own coverage minus stray early articles.
        def broke_at(m):
            its = m["items"]
            return its[len(its) // 10]["published"][:16]
        devs = sorted(({"kicker": m["row"]["kicker"], "why": m["row"]["summary"], "at": broke_at(m),
                        "outlets": len(m["domains"]), "best": m["view"]["best"]}
                       # A story the model judged a repeat of news already in the storyline isn't one.
                       for m in members if m["row"]["development"] != 0),
                      key=lambda d: d["at"], reverse=True)
        if not devs:
            devs = [{"kicker": lead["kicker"], "why": lead["summary"], "at": broke_at(members[0]),
                     "outlets": len(members[0]["domains"]), "best": members[0]["view"]["best"]}]
        best = max(items, key=lambda i: (deep(i), -datetime.fromisoformat(i["published"]).timestamp()))
        statuses = {m["row"]["status"] for m in members}
        written = u is not None and u["written_n"] > 0 and len(members) > 1
        layer_votes = defaultdict(int)
        for m in members:
            layer_votes[m["row"]["layer"]] += len(m["domains"])
        vecs = [from_blob(m["row"]["centroid"]) for m in members if m["row"]["centroid"]]
        vec = np.mean(vecs, axis=0) if vecs else None
        text = " ".join(m["row"]["summary"] or "" for m in members)
        headline = (u["headline"] if written else lead["headline"]) or ""
        section, _ = interests.classify(
            headline or lead["kicker"] or items[0]["title"],
            others=tuple(dict.fromkeys(i["title"] for i in items))[:8], domains=tuple(domains),
            kind=lead["kind"], layer=lead["layer"],
            papers=any(source_kind.get(i["source_id"]) == "papers" for i in items))
        result.append({
            "_vec": vec / (np.linalg.norm(vec) or 1) if vec is not None else None,
            "_domains": domains,
            "_names": names_in(text + " " + ((u["why"] or "") if written else "")),
            "_title_words": set(NAME_RE.findall(" ".join(m["row"]["kicker"] or "" for m in members))),
            "id": uid,
            "kicker": (u["kicker"] if written else lead["kicker"]) or lead["headline"],
            "headline": headline,
            "section": section,
            "_story_ids": {m["row"]["id"] for m in members},
            "why": (u["why"] if written else lead["summary"]) or "",
            "layer": max(layer_votes, key=layer_votes.get),
            "lenses": sorted({m["row"]["lens"] for m in members if m["row"]["lens"]}),
            "kinds": sorted({m["row"]["kind"] for m in members if m["row"]["kind"]}),
            "scope": "core" if any(m["row"]["scope"] == "core" for m in members) else "adjacent",
            "status": "confirmed" if "confirmed" in statuses else ("claimed" if "claimed" in statuses else "rumor"),
            "size": size,
            "outlets": len(domains),
            "rising": rising,
            "momentum": buckets,
            "_interest": max(m["row"]["interest"] or m["row"]["importance"] or 1 for m in members),
            "_fresh": 0.5 + 0.5 * math.exp(-age_h / 36),
            "first_seen": first["published"][:16],
            "broke_at": devs[-1]["at"],
            # The newest development first; the page dates a storyline by it.
            "developments": devs[:8],
            "latest_at": devs[0]["at"],
            "last_seen": iso(last_seen),
            "broke": {**link(first), "fast": round(outlets[first["domain"]]["fast"], 2) if first["domain"] in outlets else None},
            "best": link(best),
            "angles": [m["view"] for m in members],
            "coverage": [link(i) for i in reversed(items)][:80],
        })
    result = merge_sagas(result)
    for r in result:
        del r["_domains"]
    # Every story that survives triage is "interesting", so absolute scores bunch up. Size is a rank
    # instead: interest and coverage combined, then a fixed share of storylines per size.
    for r in result:
        r["_score"] = 0.5 * (r.pop("_interest") - 1) / 4 + 0.5 * min(1.0, math.log1p(r["outlets"]) / math.log1p(40))
    shares = [(0.05, 5), (0.15, 4), (0.35, 3), (0.65, 2)]
    ranked = sorted(result, key=lambda r: r["_score"], reverse=True)
    for i, r in enumerate(ranked):
        pct = i / max(1, len(ranked))
        r["size"] = next((size for cut, size in shares if pct < cut), 1)
        r["heat"] = round((r["size"] + 0.5 * math.log2(1 + r["outlets"]) + 0.3 * min(r["rising"], 10)) * r.pop("_fresh"), 3)
        del r["_score"]
    result.sort(key=lambda r: r["heat"], reverse=True)
    videos = build_videos(conn, result, now)  # before link_doors, which re-centres the vectors
    link_doors(result)
    shown = {sid: r["id"] for r in result for sid in r.pop("_story_ids")}
    unwritten, story_index = build_unwritten(conn, now, cutoff, shown, outlets, on_probation, source_kind)
    # Search finds a written storyline by its own words and by its coverage's headlines.
    story_index = [["story", r["headline"] or r["kicker"], f"{r['best']['publisher']} · {outlets_word(r['outlets'])}",
                    r["best"]["url"], r["latest_at"], r["section"],
                    " ".join([r["kicker"] or "", (r["why"] or "")[:200]] + [c["title"][:110] for c in r["coverage"][:4]]),
                    r["id"]] for r in result] + story_index
    result += unwritten

    models = build_models(conn, outlets)
    launches = build_launches(conn, now)
    repos = build_repos(conn, now)
    triaged = conn.execute("SELECT COUNT(*) FROM stories WHERE last_seen >= ? AND triaged_n > 0",
                           (cutoff.isoformat(),)).fetchone()[0]
    week = (now - timedelta(days=7)).isoformat()
    graded = conn.execute("SELECT * FROM outlets WHERE n_items >= 3").fetchall()
    return {
        "generated": iso(now),
        "window_hours": config.WINDOW_HOURS,
        "bucket_hours": BUCKET_HOURS,
        "layers": [{"key": k, "name": v, "hint": config.LAYER_HINTS[k]} for k, v in config.LAYERS.items()],
        "sections": [{"key": k, "name": v, "priority": k in interests.PRIORITY} for k, v in interests.SECTIONS.items()],
        "storylines": result,
        "filtered": max(0, triaged - sum(len(groups[g]) for g in groups)),
        "models": models,
        "repos": repos,
        "videos": videos,
        "launches": launches,
        "search": story_index + search_index(models, launches, repos, videos),
        "sources": {
            "active": conn.execute("SELECT COUNT(*) FROM sources WHERE status = 'active'").fetchone()[0],
            "probation": [r[0] for r in conn.execute(
                "SELECT name FROM sources WHERE status = 'candidate' ORDER BY added DESC")],
            "promoted": [r[0] for r in conn.execute(
                "SELECT name FROM sources WHERE origin = 'discovered' AND status = 'active' AND status_changed >= ?", (week,))],
            "muted": [r[0] for r in conn.execute(
                "SELECT name FROM sources WHERE status = 'muted' AND status_changed >= ?", (week,))],
            "fastest": [r["name"] for r in sorted((g for g in graded if g["n_multi"] >= 3),
                                                  key=lambda g: g["fast"], reverse=True)[:6]],
            "deepest": [r["name"] for r in sorted(graded, key=lambda g: g["deep"], reverse=True)[:6]],
            "outlets": len({c["publisher"] for s in result for c in s["coverage"]}),
        },
    }


# Stories no model has written up yet are still shown, with their own headline, when a rule is sure
# what they are (a model or tool launch, a lab's own post, a paper) or enough outlets cover them.
UNWRITTEN_MIN_OUTLETS = 3
UNWRITTEN_LIMIT = 150


def build_unwritten(conn: sqlite3.Connection, now: datetime, cutoff: datetime, shown: dict, outlets: dict,
                    on_probation: set, source_kind: dict) -> tuple[list[dict], list[list]]:
    """Every story in the window that isn't shown written up: a few as headline-only storylines, and
    all of them in the search index, so nothing the sources brought in is out of reach."""
    rows = {r["id"]: r for r in conn.execute(
        "SELECT * FROM stories WHERE last_seen >= ? AND (scope IS NULL OR scope != 'offtopic')", (cutoff.isoformat(),))}
    items_by_story = defaultdict(list)
    for i in conn.execute("SELECT i.* FROM items i JOIN stories s ON s.id = i.story_id WHERE s.last_seen >= ? "
                          "ORDER BY i.published", (cutoff.isoformat(),)):
        items_by_story[i["story_id"]].append(i)

    def deep(i):
        o = outlets.get(i["domain"])
        return o["deep"] if o else config.OUTLET_PRIOR.get(i["domain"], config.DEFAULT_OUTLET_PRIOR)

    def link(i):
        return {"publisher": i["publisher"], "title": i["title"], "url": i["url"], "time": i["published"][:16]}

    picked, index = [], []
    for sid, s in rows.items():
        items = items_by_story.get(sid)
        # A written storyline is in the index already; probation-only stories wait for another source.
        if sid in shown or not items or all(i["source_id"] in on_probation for i in items):
            continue
        titles = list(dict.fromkeys(i["title"] for i in items))
        if all(interests.is_noise(t) for t in titles):
            continue
        best = max(items, key=lambda i: (deep(i), -datetime.fromisoformat(i["published"]).timestamp()))
        domains = {i["domain"] for i in items}
        title = s["headline"] or best["title"]
        section, sure = interests.classify(
            title, others=tuple(titles[:8]), domains=tuple(domains), kind=s["kind"], layer=s["layer"],
            papers=any(source_kind.get(i["source_id"]) == "papers" for i in items))
        alt = [t for t in titles if t != title][:2]
        # A story the model read and found dull stays out of the sections (unless the rules know it's
        # a launch), but not out of search.
        dull = s["triaged_n"] and not passes(s["interest"] or 0, s["scope"], len(domains))
        index.append(["story", title, f"{best['publisher']}" + (f" · {len(domains)} outlets" if len(domains) > 1 else ""),
                      best["url"], items[-1]["published"][:16], section, " ".join(t[:110] for t in alt)])
        # A launch the rules are sure of is shown even if the model took it for a press release.
        if (section in interests.PRIORITY and sure) or (not dull and len(domains) >= UNWRITTEN_MIN_OUTLETS):
            picked.append((s, items, domains, best, title, section, index[-1]))
    # The surest and most covered first, then the newest.
    picked.sort(key=lambda p: (p[5] in interests.PRIORITY, len(p[2]), p[1][-1]["published"]), reverse=True)
    out = []
    for s, items, domains, best, title, section, entry in picked[:UNWRITTEN_LIMIT]:
        first = items[len(items) // 10]
        last_seen = datetime.fromisoformat(items[-1]["published"])
        age_h = max(0.0, (now - last_seen).total_seconds() / 3600)
        n_buckets = config.WINDOW_HOURS // BUCKET_HOURS
        buckets = [0] * n_buckets
        seen = set()
        for i in items:
            if i["domain"] in seen:
                continue
            seen.add(i["domain"])
            h = (now - datetime.fromisoformat(i["published"])).total_seconds() / 3600
            buckets[max(0, n_buckets - 1 - int(max(h, 0) // BUCKET_HOURS))] += 1
        rising = sum(buckets[-2:])
        at = first["published"][:16]
        sid = f"u{s['id']}"
        entry.append(sid)  # search results open it in place
        snippet = next((i["snippet"] for i in sorted(items, key=lambda i: -len(i["snippet"] or "")) if i["snippet"]), "")
        out.append({
            "id": sid, "raw": True, "section": section,
            "kicker": title, "headline": title, "why": short(snippet or "", 240),
            "layer": s["layer"] or "", "lenses": [s["lens"]] if s["lens"] else [], "kinds": [s["kind"]] if s["kind"] else [],
            "scope": s["scope"] or "core", "status": s["status"] or "confirmed", "size": 1,
            "outlets": len(domains), "rising": rising, "momentum": buckets,
            "first_seen": at, "broke_at": at, "latest_at": items[-1]["published"][:16], "last_seen": iso(last_seen),
            "developments": [{"kicker": title, "why": "", "at": at, "outlets": len(domains), "best": link(best)}],
            "broke": link(first), "best": link(best), "angles": [],
            "coverage": [link(i) for i in reversed(items)][:80], "doors": [], "videos": [],
            "heat": round((1 + 0.5 * math.log2(1 + len(domains)) + 0.3 * min(rising, 10)) * (0.5 + 0.5 * math.exp(-age_h / 36)), 3),
        })
    return out, index


def search_index(models: dict, launches: dict, repos: dict, videos: dict) -> list[list]:
    """Everything else the page has, in the same compact rows as stories:
    [type, title, meta, url, date, section, extra text]."""
    out = []
    for lab in models["labs"]:
        for m in lab["releases"]:
            out.append(["release", m["model"], lab["lab"] + (" · open weights" if m["open"] else ""), m["url"],
                        m["date"][:16], "models", m.get("headline") or ""])
    for n in launches.get("labs", []):
        meta = n["lab"] if n["publisher"].lower() == n["lab"].lower() else f"{n['lab']} · {n['publisher']}"
        out.append(["launch", n["name"], meta, n["url"], n["at"], "tools", n["headline"]])
    for n in launches["news"]:
        out.append(["launch", n["headline"], n["publisher"], n["url"], n["at"], "tools", n["tagline"][:160]])
    for kind in ("producthunt", "showhn"):
        for m in launches[kind]:
            out.append(["launch", m["name"], "Product Hunt" if kind == "producthunt" else "Show HN", m["url"], m["at"],
                        "tools", m["tagline"][:160]])
    seen = set()
    for r in repos["new"] + repos["rising"] + repos["top"]:
        if r["name"] not in seen:
            seen.add(r["name"])
            out.append(["repo", r["name"], f"{r['stars']:,} stars" + (f" · {r['language']}" if r["language"] else ""),
                        f"https://github.com/{r['name']}", r["created"], "tools", r["description"][:160]])
    for v in videos["list"]:
        out.append(["video", v["title"], v["channel"], f"https://www.youtube.com/watch?v={v['id']}", v["published"][:16], "", ""])
    return out


def merge_sagas(storylines: list[dict]) -> list[dict]:
    """Join storylines that are one saga the storyline step kept apart (a big story can end up as
    several: "AI finds encryption flaws", "Tech giants push post-quantum", ...), so the page shows it
    once, with all its developments. Two storylines join when they're very close in meaning once
    what all of today's stories share is removed, and name the same company, product or person."""
    vecs = [s["_vec"] for s in storylines if s["_vec"] is not None]
    if len(vecs) < 2:
        return storylines
    mean = np.mean(vecs, axis=0)
    unit = lambda v: (v - mean) / (np.linalg.norm(v - mean) or 1)
    parent = list(range(len(storylines)))
    def root(i):
        while parent[i] != i:
            parent[i] = parent[parent[i]]
            i = parent[i]
        return i
    for i, a in enumerate(storylines):
        for j in range(i + 1, len(storylines)):
            b = storylines[j]
            if a["_vec"] is None or b["_vec"] is None or not (a["_names"] & b["_names"]):
                continue
            if float(unit(a["_vec"]) @ unit(b["_vec"])) >= SAGA_MIN_SIM:
                parent[root(j)] = root(i)
    groups = defaultdict(list)
    for i, s in enumerate(storylines):
        groups[root(i)].append(s)
    return [g[0] if len(g) == 1 else join_storylines(g) for g in groups.values()]


def join_storylines(group: list[dict]) -> dict:
    """One storyline from several: the most covered one leads and gives the headline."""
    group = sorted(group, key=lambda s: len(s["_domains"]), reverse=True)
    lead = group[0]
    domains = set().union(*(s["_domains"] for s in group))
    devs, seen = [], set()
    for d in sorted((d for s in group for d in s["developments"]), key=lambda d: d["at"], reverse=True):
        if d["kicker"] not in seen:
            seen.add(d["kicker"])
            devs.append(d)
    statuses = {s["status"] for s in group}
    vec = np.mean([s["_vec"] for s in group if s["_vec"] is not None], axis=0)
    coverage = sorted((c for s in group for c in s["coverage"]), key=lambda c: c["time"], reverse=True)
    return {
        **lead,
        "_vec": vec / (np.linalg.norm(vec) or 1),
        "_domains": domains,
        "_names": set().union(*(s["_names"] for s in group)),
        "_title_words": set().union(*(s["_title_words"] for s in group)),
        "_story_ids": set().union(*(s["_story_ids"] for s in group)),
        "_interest": max(s["_interest"] for s in group),
        "_fresh": max(s["_fresh"] for s in group),
        "lenses": sorted({l for s in group for l in s["lenses"]}),
        "kinds": sorted({k for s in group for k in s["kinds"]}),
        "scope": "core" if any(s["scope"] == "core" for s in group) else "adjacent",
        "status": "confirmed" if "confirmed" in statuses else ("claimed" if "claimed" in statuses else "rumor"),
        "outlets": len(domains),
        "rising": sum(s["rising"] for s in group),
        "momentum": [sum(b) for b in zip(*(s["momentum"] for s in group))],
        "first_seen": min(s["first_seen"] for s in group),
        "broke_at": min(s["broke_at"] for s in group),
        "broke": min((s["broke"] for s in group), key=lambda b: b["time"]),
        "developments": devs[:8],
        "latest_at": devs[0]["at"] if devs else lead["latest_at"],
        "last_seen": max(s["last_seen"] for s in group),
        "angles": sorted((a for s in group for a in s["angles"]), key=lambda a: a["outlets"], reverse=True),
        "coverage": coverage[:80],
    }


def link_doors(storylines: list[dict]) -> None:
    """Give every storyline its closest neighbours, each with a short reason for the link."""
    # Headlines are in Title Case, so a capitalised headline word only counts as a name when some
    # summary also uses it as one.
    known = set().union(*(s["_names"] for s in storylines)) if storylines else set()
    for s in storylines:
        s["_names"] |= s.pop("_title_words") & known
    # Every story is AI news, so raw similarities are all high and a few broad stories look close to
    # everything. Subtracting the shared direction leaves what makes each story itself.
    with_vec = [s for s in storylines if s["_vec"] is not None]
    if with_vec:
        mean = np.mean([s["_vec"] for s in with_vec], axis=0)
        for s in with_vec:
            v = s["_vec"] - mean
            s["_vec"] = v / (np.linalg.norm(v) or 1)
    for s in storylines:
        options, fallback = [], []
        for o in storylines:
            if o is s or s["_vec"] is None or o["_vec"] is None:
                continue
            sim = float(s["_vec"] @ o["_vec"])
            fallback.append((sim, o["id"], "Closest topic"))
            shared = sorted(s["_names"] & o["_names"], key=len, reverse=True)
            # A shared name alone isn't enough when the stories are about different things.
            if sim < DOOR_MIN_SIM and (not shared or sim < DOOR_NAME_MIN_SIM):
                continue
            lens = set(s["lenses"]) & set(o["lenses"])
            score = sim + 0.15 * min(2, len(shared)) + 0.04 * (o["layer"] == s["layer"]) + 0.01 * min(o["heat"], 10)
            if shared:
                why = f"Also {shared[0]}"
            elif lens:
                why = f"More on {sorted(lens)[0]}"
            elif o["layer"] == s["layer"]:
                why = f"More in {config.LAYERS.get(o['layer'], 'this area')}"
            else:
                why = "Close topic"
            options.append((score, o["id"], why))
        options.sort(reverse=True)
        # Never a dead end: when few stories are close, the nearest others fill in.
        picked = options[:DOORS]
        taken = {i for _, i, _ in picked}
        picked += [f for f in sorted(fallback, reverse=True) if f[1] not in taken][:max(0, DOORS_MIN - len(picked))]
        s["doors"] = [{"id": i, "why": why} for _, i, why in picked]
    for s in storylines:
        del s["_vec"], s["_names"]


def launch_date(rows) -> str:
    """The first day two outlets agree on (within two days of each other), so one site with a
    wrong date can't move a launch a month early. A launch only one outlet covered keeps its date."""
    times = sorted({(datetime.fromisoformat(r["published"]), r["domain"] or r["publisher"]) for r in rows})
    for t, who in times:
        if any(o != who and timedelta(0) <= u - t <= timedelta(days=2) for u, o in times):
            return t.isoformat(timespec="minutes")[:16]
    return times[0][0].isoformat(timespec="minutes")[:16]


VERSION_RE = re.compile(r"^(.*?)[- ]?[A-Za-z]?(\d+)(?:\.\d+)*")


def drop_stale(releases: list[dict]) -> list[dict]:
    """Hide "launches" of an older major version after a newer one already shipped ("Opus 4.8"
    after "Opus 5.5"): those are old articles re-dated by a republishing site."""
    def parts(m):
        hit = VERSION_RE.match(m["model"])
        return (hit.group(1).strip().lower(), int(hit.group(2))) if hit else (m["model"].lower(), 0)
    keep = []
    for m in releases:
        fam, major = parts(m)
        if not any(parts(o)[0] == fam and parts(o)[1] > major and o["date"] < m["date"] for o in releases):
            keep.append(m)
    return keep


NAME_PARTS_RE = re.compile(r"^(.*?)[- ]?v?(\d+(?:\.\d+)*)\b(.*)$", re.I)


def name_parts(model: str) -> tuple[str, tuple[int, ...]]:
    """"GPT-6.2 Astra" -> ("gpt", (6, 2)); the variant after the version doesn't matter here."""
    hit = NAME_PARTS_RE.match(model)
    if not hit or not hit.group(1).strip():
        return model.lower(), ()
    return hit.group(1).strip(" -").lower(), tuple(int(x) for x in hit.group(2).split("."))


def mark_current(releases: list[dict]) -> None:
    """A release is current until the same family ships a higher version: GPT-6 Cyber is old news
    once GPT-6.2 is out, while GPT-6.2 Astra and GPT-6.2 Sol both stay."""
    parts = [name_parts(m["model"]) for m in releases]
    for m, (fam, ver) in zip(releases, parts):
        m["current"] = not any(f == fam and v > ver and o["date"] >= m["date"]
                               for o, (f, v) in zip(releases, parts) if o is not m)


PARAMS_RE = re.compile(r"(\s+(?:VL\s+)?\d+(?:\.\d+)?B(?:\s+A\d+(?:\.\d+)?B)?)+$", re.I)


def same_model(name: str) -> str:
    """One spelling for a model however it's written: "Qwen4 Max" = "Qwen 4 Max", "MiniMax-M3.1-Flash" =
    "MiniMax M3.1 Flash", "Claude Fable 5.2" = "Fable 5.2"."""
    n = re.sub(r"[\s_-]+", " ", name.lower().replace("claude ", ""))
    return re.sub(r"(?<=[a-z])(?=\d)", " ", n).strip()


def merge_catalog(conn: sqlite3.Connection, releases: dict) -> None:
    """Add models.dev's entries to the news-found releases: price and context on releases already
    found, and the API releases the news never picked up."""
    for c in conn.execute("SELECT * FROM catalog"):
        name = PARAMS_RE.sub("", c["name"])
        spec = {"price": [c["input_cost"], c["output_cost"]] if c["input_cost"] is not None else None,
                "context": c["context"]}
        date = c["released"] + "T12:00"
        found = next((m for m in releases[c["lab"]] if same_model(m["model"]) == same_model(name)), None)
        if found:
            found.update(spec)
            found["date"] = min(found["date"], date)
            found["api"] = True
        else:
            releases[c["lab"]].append({
                "key": f"{c['lab']}|{same_model(name)}", "model": name, "open": bool(c["open_weights"]),
                "date": date, "outlets": 0, "url": f"https://models.dev/?search={urllib.parse.quote(name)}",
                "source": "models.dev", "headline": f"{name} on the {c['lab']} API", "api": True, **spec,
            })


def build_models(conn: sqlite3.Connection, outlets: dict) -> dict:
    """Every tracked lab with its releases, newest first; the lab with the latest release on top."""
    labs = {lab["name"]: lab for lab in config.LABS}
    by_model = defaultdict(list)
    for r in conn.execute("SELECT * FROM launches ORDER BY published"):
        # Keys saved before "V4.1" and "4.1" were one model are folded together here.
        by_model[(r["provider"], re.sub(r"\bv(?=\d)", "", r["model_key"]))].append(r)

    def rank(r):
        # The lab's own post first, then the most trusted outlet, then whoever was earliest.
        own = any(r["domain"] == d or (r["domain"] or "").endswith("." + d) for d in labs[r["provider"]]["sites"])
        o = outlets.get(r["domain"])
        trust = o["deep"] if o else config.OUTLET_PRIOR.get(r["domain"], config.DEFAULT_OUTLET_PRIOR)
        return (own, trust, -datetime.fromisoformat(r["published"]).timestamp())

    releases = defaultdict(list)
    for (provider, key), rows in by_model.items():
        date = launch_date(rows)
        # The link comes from coverage of the launch itself, not from a site that dated it wrongly.
        near = [r for r in rows if abs(datetime.fromisoformat(r["published"]) - datetime.fromisoformat(date + ":00+00:00")) <= timedelta(days=3)]
        best = max(near or rows, key=rank)
        # The most common spelling is the name shown ("GPT-6.2 Sol", not "gpt-6.2 sol").
        names = defaultdict(int)
        for r in rows:
            names[r["model"]] += 1
        releases[provider].append({
            "key": f"{provider}|{key}", "model": max(names, key=names.get), "open": bool(best["open_weights"]),
            "date": date, "outlets": len({r["domain"] or r["publisher"] for r in rows}),
            "url": best["url"], "source": best["publisher"] or best["domain"], "headline": best["title"],
        })
    merge_catalog(conn, releases)
    result = []
    for name in labs:
        rel = sorted(drop_stale(releases.get(name, [])), key=lambda m: m["date"], reverse=True)
        mark_current(rel)
        # Past the search window a model is history (some catalog names have no version for a newer
        # one to replace), unless it's still the lab's newest.
        old = (now_utc() - timedelta(days=config.LAUNCH_SEARCH_DAYS)).isoformat()[:16]
        for m in rel[1:]:
            if m["date"] < old:
                m["current"] = False
        result.append({"lab": name, "country": config.COUNTRY.get(name, ""), "releases": rel,
                       "open": bool(rel) and all(m["open"] for m in rel)})
    result.sort(key=lambda l: l["releases"][0]["date"] if l["releases"] else "", reverse=True)

    trending = [{
        "rank": t["rank"], "id": t["model_id"], "org": t["org"], "name": t["model_id"].split("/", 1)[1],
        "likes": t["likes"], "downloads": t["downloads"], "score": t["trending"], "task": t["task"],
        "created": (t["created"] or "")[:16], "country": config.COUNTRY.get(t["org"].lower(), ""),
    } for t in conn.execute("SELECT * FROM hf_trending ORDER BY rank")]
    return {"labs": result, "trending": trending, "search_days": config.LAUNCH_SEARCH_DAYS}


def outlets_word(n: int) -> str:
    return f"{n} outlet{'' if n == 1 else 's'}"


def short(text: str, n: int) -> str:
    return text if len(text) <= n else text[:n].rsplit(" ", 1)[0].rstrip(",.;:") + "…"


def build_repos(conn: sqlite3.Connection, now: datetime) -> dict:
    """New repos by stars, all-time repos by stars, and (once a few days are recorded) the fastest risers."""
    week_ago = (now - timedelta(days=7)).date().isoformat()
    today = now.date().isoformat()
    # Stars gained since the oldest count within the last week; nothing until a day has passed.
    base = {r["name"]: (r["stars"], r["day"]) for r in conn.execute(
        "SELECT name, stars, MIN(day) AS day FROM repo_stars WHERE day >= ? AND day < ? GROUP BY name",
        (week_ago, today))}
    rows = []
    for r in conn.execute("SELECT * FROM gh_repos"):
        then = base.get(r["name"])
        rows.append({
            "name": r["name"], "owner": r["name"].split("/")[0], "repo": r["name"].split("/", 1)[1],
            "description": short(r["description"] or "", 200), "language": r["language"], "stars": r["stars"],
            "topics": json.loads(r["topics"] or "[]")[:4], "created": (r["created"] or "")[:16],
            "pushed": (r["pushed"] or "")[:16], "new": bool(r["is_new"]),
            "gain": r["stars"] - then[0] if then else None, "since": then[1] if then else None,
        })
    by_stars = sorted(rows, key=lambda r: r["stars"], reverse=True)
    rising = sorted([r for r in rows if r["gain"]], key=lambda r: r["gain"], reverse=True)
    fetched = conn.execute("SELECT MAX(fetched) FROM gh_repos").fetchone()[0]
    return {
        "new": [r for r in by_stars if r["new"]][: config.REPOS_LIMIT],
        "rising": rising[: config.REPOS_LIMIT],
        "top": [r for r in by_stars if not r["new"]][: config.REPOS_LIMIT],
        "new_days": config.REPOS_NEW_DAYS, "topics": config.REPO_TOPICS, "fetched": fetched,
    }


def build_launches(conn: sqlite3.Connection, now: datetime) -> dict:
    """New tech products: launch news (coverage of one launch merged), Product Hunt and Show HN."""
    since = (now - timedelta(days=config.LAUNCHES_DAYS)).isoformat()
    rows = conn.execute("SELECT * FROM products WHERE published >= ? ORDER BY published", (since,)).fetchall()

    def trust(r):
        return config.OUTLET_PRIOR.get(r["domain"], config.DEFAULT_OUTLET_PRIOR)

    # Each headline joins the launch it's closest to, if close enough and from the same couple of days.
    groups = []
    for r in (r for r in rows if r["kind"] == "news"):
        v = from_blob(r["embedding"]) if r["embedding"] else None
        t = datetime.fromisoformat(r["published"])
        best, best_sim = None, config.LAUNCH_GROUP_SIM
        if v is not None:
            for g in groups:
                if g["vec"] is None or t - g["first"] > timedelta(days=2):
                    continue
                sim = float(v @ (g["vec"] / (np.linalg.norm(g["vec"]) or 1)))
                if sim >= best_sim:
                    best, best_sim = g, sim
        if best:
            best["rows"].append(r)
            best["vec"] = best["vec"] + v
        else:
            groups.append({"rows": [r], "vec": v, "first": t})
    news = []
    for g in groups:
        rs = g["rows"]
        lead = max(rs, key=lambda r: (trust(r), -datetime.fromisoformat(r["published"]).timestamp()))
        news.append({
            "headline": lead["name"], "tagline": short(lead["tagline"] or "", 220),
            "company": next((r["company"] for r in rs if r["company"]), None),
            "url": lead["url"], "publisher": lead["publisher"], "at": rs[0]["published"][:16],
            "outlets": len({r["publisher"] for r in rs}),
            "coverage": [{"publisher": r["publisher"], "title": r["name"], "url": r["url"]} for r in rs if r is not lead],
        })
    news.sort(key=lambda n: n["at"], reverse=True)

    def maker(r):
        return {"name": r["name"], "tagline": short(r["tagline"] or "", 200), "url": r["url"], "at": r["published"][:16],
                "domain": r["domain"], "discussion": r["discussion"], "points": r["points"], "comments": r["comments"]}
    hunt = sorted((maker(r) for r in rows if r["kind"] == "producthunt"), key=lambda m: m["at"], reverse=True)
    show = sorted((maker(r) for r in rows if r["kind"] == "showhn"), key=lambda m: m["points"] or 0, reverse=True)
    # Labs' named launches (tools, apps, agents, features): one entry per product, its coverage merged.
    # "Skydive", "ChatGPT Skydive" and "Skydive Mac" are one launch: grouped by the first word that
    # isn't the lab's brand.
    brands = {w.lower() for lab in config.LABS for w in lab["who"] + [lab["name"]]} | {"ai", "the", "new"}

    def launch_key(r):
        words = [w.lower().strip(".,:'’") for w in r["name"].split()]
        return (r["company"], next((w for w in words if w not in brands), words[0] if words else ""))
    by_name = defaultdict(list)
    for r in rows:
        if r["kind"] == "lab":
            by_name[launch_key(r)].append(r)
    labs = []
    for (lab, _), rs in by_name.items():
        site = next((r for r in rs if any(r["domain"] == d or (r["domain"] or "").endswith("." + d)
                                          for l in config.LABS if l["name"] == lab for d in l["sites"])), None)
        lead = site or max(rs, key=lambda r: (trust(r), -datetime.fromisoformat(r["published"]).timestamp()))
        names = defaultdict(int)
        for r in rs:
            names[r["name"]] += 1
        labs.append({
            # The most common spelling, the shorter one on a tie ("Skydive" over "ChatGPT Skydive").
            "name": max(names, key=lambda n: (names[n], -len(n))), "lab": lab, "headline": lead["tagline"] or lead["name"],
            "url": lead["url"], "publisher": lead["publisher"], "at": min(r["published"] for r in rs)[:16],
            "outlets": len({r["domain"] or r["publisher"] for r in rs}), "own": site is not None,
        })
    labs.sort(key=lambda n: (n["at"][:10], n["outlets"]), reverse=True)
    fetched = conn.execute("SELECT MAX(fetched) FROM products").fetchone()[0]
    return {
        "labs": labs[: config.LAUNCHES_LIMIT],
        "news": news[: config.LAUNCHES_LIMIT], "producthunt": hunt[: config.LAUNCHES_LIMIT],
        "showhn": show[: config.LAUNCHES_LIMIT], "days": config.LAUNCHES_DAYS, "fetched": fetched,
        "sites": [name for name, _, kind in config.PRODUCT_FEEDS if kind == "news"],
    }


def build_videos(conn: sqlite3.Connection, storylines: list[dict], now: datetime) -> dict:
    """Put each storyline's best explainer videos on it, and list recent videos for the Videos tab:
    the ones explaining a current story first, then the rest by how fast they're being watched."""
    rows = [r for r in conn.execute(
        "SELECT v.*, c.kind FROM videos v JOIN yt_channels c ON c.channel_id = v.channel_id "
        "WHERE v.embedding IS NOT NULL")]
    for s in storylines:
        s["videos"] = []
    if not rows:
        return {"list": [], "channels": 0}
    # Every AI text looks alike to the embedding model (raw similarities all sit around 0.8-0.9),
    # so compare what's left after removing what all stories and videos share.
    with_vec = [s for s in storylines if s["_vec"] is not None]
    if not with_vec:
        return {"list": [], "channels": 0}
    V = np.stack([from_blob(r["embedding"]) for r in rows])
    S = np.stack([s["_vec"] for s in with_vec])
    mean = np.vstack([V, S]).mean(axis=0)
    unit = lambda X: (X - mean) / np.maximum(np.linalg.norm(X - mean, axis=-1, keepdims=True), 1e-9)
    V, S = unit(V), unit(S)
    names = [names_in(r["title"]) for r in rows]
    published = [datetime.fromisoformat(r["published"]) for r in rows]
    explains = {}
    for s, sv in zip(with_vec, S):
        sims = V @ sv
        # A video explains news from around when it was posted, not a story from weeks later.
        start = datetime.fromisoformat(s["broke_at"] + ":00+00:00") - timedelta(days=3)
        # Close in meaning, or fairly close and naming the same company, product or person.
        ok = lambda i: sims[i] >= config.VIDEO_MATCH_SIM or (sims[i] >= config.VIDEO_NAME_MATCH_SIM and names[i] & s["_names"])
        picks = [i for i in np.argsort(-sims)[:20] if ok(i) and published[i] >= start][: config.VIDEOS_PER_STORY]
        s["videos"] = [rows[i]["id"] for i in picks]
        for i in picks:
            if rows[i]["id"] not in explains or explains[rows[i]["id"]][0] < sims[i]:
                explains[rows[i]["id"]] = (float(sims[i]), s["id"], s["kicker"])
    ai = re.compile(config.AI_WORDS_RE, re.I)
    out = []
    for r, t in zip(rows, published):
        match = explains.get(r["id"])
        if r["kind"] == "mixed" and not match and not ai.search(r["title"]):
            continue
        hours = max(1.0, (now - t).total_seconds() / 3600)
        out.append({
            "id": r["id"], "title": r["title"], "channel": r["channel"], "published": iso(t),
            "views": r["views"], "thumb": r["thumbnail"], "lab": r["kind"] == "lab",
            "explains": {"id": match[1], "kicker": match[2]} if match else None,
            # Views per hour, damped so a day-old hit still beats an hour-old upload with 200 views.
            "pace": round((r["views"] or 0) / hours ** 0.8, 1),
        })
    out.sort(key=lambda v: v["pace"], reverse=True)
    return {"list": out[:80], "channels": conn.execute("SELECT COUNT(*) FROM yt_channels").fetchone()[0]}
