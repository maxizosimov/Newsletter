"""Model releases, tracked lab by lab, plus Hugging Face trending.

Launches are found without a language model: for every tracked lab the news is searched for
launch headlines, and a headline counts when it names one of the lab's model families with a
version ("Claude Fable 5.2", "GPT-6.2 Astra", "GLM-5.4") next to a launch verb. Rumours,
previews and comparisons ("rivals Opus 5.5") don't count. Every launch found is kept for good,
so each lab always shows its latest model.
"""

import re
import sqlite3
import time
import urllib.parse
from datetime import datetime, timedelta

import feedparser
import httpx

from . import config
from .db import domain_of
from .ingest import clean, entry_time, now_utc

LAUNCH_RE = re.compile(
    r"\b(launch(?:es|ed|ing)?|releas(?:es|ed|ing)|unveil(?:s|ed|ing)?|debut(?:s|ed)?|introduc(?:es|ed|ing)|"
    r"announc(?:es|ed|ing)|rolls? out|rolled out|rolling out|ships|shipped|now available|is here|arrives?|drops|"
    r"open[- ]sources?d?|goes live|is live|"
    # Availability news counts too: a model reaching more people is news about that model.
    r"routes?|routed|routing|adds|added|brings|expands|expanded|lands|landed|gets|"
    r"available (?:to|in|for|on)|switch(?:es|ed)? to|defaults? to|upgrades? to)\b", re.I)
RUMOUR_RE = re.compile(
    r"\b(prepar\w*|testing|tests|test|reportedly|rumou?r\w*|leak\w*|release date|when will|could|might|may|"
    r"expected|expect|plans?|planning|teases?|teased|soon|upcoming|coming|next|delay\w*|pulls?|"
    r"degraded|outage|issue|bug|nears?|nearing|set to|will|to launch|to release|ahead of launch)\b", re.I)
# Everything after one of these is about some other model being compared against.
COMPARE_RE = re.compile(r"\b(rivals?|beats?|beating|vs\.?|versus|than|outperforms?|takes on|challenges?|"
                        r"compared|against|match\w*|like|cost|costs|replac\w*|instead|"
                        r"powered by|built on|based on|runs on|running on)\b", re.I)
# A version followed by one of these is a product or a whole family, not a model.
NOT_A_MODEL_RE = re.compile(r"^[\s-]*(?:[\w.-]+\s+){0,5}?(glasses|phones?|app|apps|device|headset|robots?|cars?|"
                            r"chips?|laptop|watch|earbuds|family|lineup|series)\b", re.I)
# "third Claude 5.5 model" counts members of a family, it doesn't name one.
ORDINAL_RE = re.compile(r"\b(second|third|fourth|fifth|another)\s+$", re.I)
VERSION = r"[- ]?([A-Za-z]?\d+(?:\.\d+)*[a-z]?)"
VARIANT = r"(?:[- ](" + "|".join(re.escape(v) for v in config.MODEL_VARIANTS) + r"))?"


# Some headlines put the tier before the version ("GPT Astra 6.3"); it's the same model as "GPT-6.3 Astra".
VARIANT_FIRST = r"[- ](" + "|".join(re.escape(v) for v in config.MODEL_VARIANTS) + r")"


def _compile():
    out = []
    for lab in config.LABS:
        for fam, open_weights, prefix in lab["families"]:
            # Family names in any case ("Gpt", "GLM"); variants only when capitalised ("Pro", not "small").
            rx = re.compile(r"(?<![\w-])((?i:" + fam + r"))" + VERSION + VARIANT + r"(?![\w.])")
            out.append((lab, rx, open_weights, prefix, False))
            rx = re.compile(r"(?<![\w-])((?i:" + fam + r"))" + VARIANT_FIRST + VERSION + r"(?![\w.])")
            out.append((lab, rx, open_weights, prefix, True))
    return out


PATTERNS = _compile()


def model_key(name: str) -> str:
    """One key however the name is written: "DeepSeek V4.1 Flash" = "DeepSeek 4.1 Flash"."""
    key = re.sub(r"[\s-]+", " ", name.lower().replace("claude ", "")).strip()
    return re.sub(r"\bv(?=\d)", "", key)


def tidy(fam: str, version: str, variant: str | None, prefix: str) -> str:
    fam = re.sub(r"\s+", " ", fam).strip()
    if prefix and not fam.lower().startswith(prefix.strip().lower()):
        fam = prefix + fam
    # Families written with a hyphen keep it ("GPT-6.2", "GLM-5.4"); the rest take a space.
    joiner = "-" if fam.upper() in {"GPT", "GLM", "GPT-OSS", "PHI", "MAI"} else " "
    name = f"{fam}{joiner}{version}"
    return f"{name} {variant}" if variant else name


# Typographic hyphens ("GPT‑6.3", with a non-breaking hyphen, on openai.com) are plain ones here.
DASHES_RE = re.compile(r"[\u2010-\u2013]")


def models_in(title: str) -> list[tuple[dict, str, bool]]:
    """(lab, model name, open weights) for every launch a headline announces."""
    title = DASHES_RE.sub("-", title or "")
    if not LAUNCH_RE.search(title) or RUMOUR_RE.search(title):
        return []
    cut = COMPARE_RE.search(title)
    head = title[: cut.start()] if cut else title
    # Whoever comes before the launch verb is doing the launching: "Sakana AI releases X built on
    # Nemotron" is Sakana's launch, not NVIDIA's.
    verb = LAUNCH_RE.search(head)
    subject = head[: verb.start()] if verb else ""
    found, seen = [], set()
    for lab, rx, open_weights, prefix, variant_first in PATTERNS:
        for m in rx.finditer(head):
            if variant_first:
                fam, variant, version = m.group(1), m.group(2), m.group(3)
            else:
                fam, version, variant = m.group(1), m.group(2), m.group(3)
            if not re.search(r"\d", version) or (version.isdigit() and int(version) > 50):
                continue  # "GPT 2026", "Grok 300" are years and counts, not versions
            if NOT_A_MODEL_RE.match(head[m.end():]) or ORDINAL_RE.search(head[: m.start()]):
                continue
            launcher_ok = (not subject.strip() or m.start() < len(subject)
                           or any(re.search(rf"\b{re.escape(w)}\b", subject, re.I) for w in lab["who"]))
            if not launcher_ok:
                continue
            if variant and variant in lab.get("closed_variants", []):
                open_weights = False
            name = tidy(fam, version, variant, prefix)
            key = (lab["name"], model_key(name))
            # The longer family wins ("GPT-oss-2" over "GPT"): skip a match inside one already found.
            if key in seen or any(m.start() >= s and m.end() <= e for s, e in [x[3] for x in found]):
                continue
            seen.add(key)
            found.append((lab, name, open_weights, (m.start(), m.end())))
    return [(lab, name, ow) for lab, name, ow, _ in found]


# ---- Named launches that aren't versioned models: tools, apps, agents, features ("Introducing Skydive") ----
TOOL_VERB = (r"(?:launch(?:es|ed)?|unveil(?:s|ed)?|introduc(?:es|ed)|debut(?:s|ed)?|releas(?:es|ed)|"
             r"roll(?:s|ed)? out|ships|shipped|announc(?:es|ed)|open[- ]sourc(?:es|ed)|brings|adds|opens)")
# A product name: capitalised words ("Codex Skydive", "ChatGPT Atlas"), or any single word right before
# a colon or comma ("dots: always-on agents").
TOOL_NAME = r"(?P<name>(?-i:[A-Z0-9][\w.+'’-]*(?:\s+[A-Z0-9][\w.+'’-]*){0,3})|[\w.+-]+(?=\s*[:,—–]))"
TOOL_RE = re.compile(
    r"^(?:(?P<who>[A-Z][\w.&'’-]*(?:\s+[A-Z][\w.&'’-]*){0,2}?)(?:['’]s)?\s+"
    r"(?:is\s+|has\s+|just\s+|officially\s+|quietly\s+|now\s+|finally\s+)*" + TOOL_VERB + r"\s+"
    r"|(?P<intro>introducing|meet|say hello to|announcing)\s+)"
    r"(?:its\s+|their\s+|a\s+|an\s+|the\s+)?(?:new\s+|first\s+)*" + TOOL_NAME, re.I)
# Names that are words, not products.
NOT_TOOL = {"new", "ai", "its", "their", "a", "an", "the", "more", "major", "first", "free", "support",
            "access", "plans", "plan", "changes", "update", "updates", "partnership", "funding", "research",
            "results", "report", "guidelines", "policy", "policies", "pricing", "price", "prices", "fellowship",
            "program", "programme", "grants", "safety", "commitments", "framework", "this", "that", "our", "your",
            "fuel", "urgency", "pressure", "concerns", "warning", "warnings", "plan", "deal", "deals", "hackathon",
            "personal", "custom", "private", "smart", "proof", "proofs", "study", "paper", "findings", "benchmark",
            "index", "economic", "survey", "data"}
# Title Case headlines run the name into the words after it ("Dots Personal Agents To Users").
TRAILING_WORDS_RE = re.compile(r"(?:\s+(?:To|For|In|On|With|And|At|Of|The|As|By|From|Into|Now|Across|Inside|Out))+$")
TRAILING_NOUNS_RE = re.compile(r"\s+(?:AI|App|Apps|Agent|Agents|Tool|Tools|Feature|Features|Model|Models|Mode|API|SDK|CLI|Interface|Assistant)$")
# Words describing the launch rather than naming it ("Redesigned Gemini", "Consumer-Focused Gemini").
LEADING_ADJ_RE = re.compile(r"^(?:(?:[A-Z][a-z]+ed|[A-Z][a-z]+-[A-Z]?[a-z]+(?:ed|ing)|First|Second|Third|Next|Latest|"
                            r"Updated|Improved|Upgraded|Revamped|Faster|Smarter|Cheaper|Major|Big|Huge|Bold|Free)\s+)+")
# Title Case runs the name into what follows ("Skydive AI Tool That Lets...", "Skydive Mac"): a name
# stops at the first of these words.
NAME_STOP = {"that", "which", "who", "lets", "letting", "brings", "gives", "can", "will", "is", "are", "to", "for",
             "in", "on", "with", "and", "at", "of", "as", "by", "from", "into", "now", "across", "inside", "out",
             "mac", "macs", "macos", "windows", "iphone", "ios", "android", "web", "users", "its", "after", "amid",
             "while", "but", "so", "via", "beta", "preview", "today"}


def lab_of_site(domain: str) -> dict | None:
    domain = (domain or "").lower()
    for lab in config.LABS:
        if any(domain == d or domain.endswith("." + d) for d in lab["sites"]):
            return lab
    return None


def tools_in(title: str, domain: str = "") -> list[tuple[dict, str]]:
    """(lab, product name) when a headline says a tracked lab launched a named thing that isn't a
    versioned model: "Introducing Skydive" on openai.com, "OpenAI launches Skydive, a coding agent"."""
    title = DASHES_RE.sub("-", re.sub(r"^\W+", "", title or "")).strip()
    if RUMOUR_RE.search(title):
        return []
    m = TOOL_RE.match(title)
    # A versioned model is the model tracker's ("Introducing GPT-6.2 Astra"), not a tool.
    if not m or any(rx.search(m.group("name")) for _, rx, *_ in PATTERNS):
        return []
    own = lab_of_site(domain)
    if m.group("intro"):
        lab = own  # "Introducing X" only counts on the lab's own site
    else:
        who = m.group("who") or ""
        lab = next((l for l in config.LABS if any(re.search(rf"\b{re.escape(w)}\b", who, re.I) for w in l["who"])), None)
    if not lab:
        return []
    words = LEADING_ADJ_RE.sub("", m.group("name").strip(" .,:;—–-'’")).split()
    cut = next((i for i, w in enumerate(words) if i and w.lower().strip(".,'’") in NAME_STOP), len(words))
    name = TRAILING_WORDS_RE.sub("", " ".join(words[:cut]))
    while len(name.split()) > 1 and TRAILING_NOUNS_RE.search(name):
        name = TRAILING_NOUNS_RE.sub("", name)
    # Another lab's name, or a count ("10 African AI startups"), isn't a product.
    if re.match(r"\d+\s", name) or any(name.lower() in (l["name"].lower(), l["who"][0].lower()) for l in config.LABS):
        return []
    # Drop the lab's own name in front ("OpenAI Skydive" -> "Skydive"), but keep brands ("ChatGPT Atlas").
    name = re.sub(rf"^{re.escape(lab['name'].split()[0])}\s+", "", name)
    if not name or name.lower() in NOT_TOOL or name.split()[0].lower() in NOT_TOOL or re.fullmatch(r"[\d.]+", name):
        return []
    return [(lab, name)]


SLICE_DAYS = 15


def search(client: httpx.Client, lab: dict, window: str) -> list[dict]:
    verbs = "launches OR releases OR unveils OR debuts OR introduces OR announces OR \"rolls out\""
    q = f"({lab['search']}) ({verbs}) {window}"
    url = "https://news.google.com/rss/search?" + urllib.parse.urlencode(
        {"q": q, "hl": "en-US", "gl": "US", "ceid": "US:en"})
    r = client.get(url)
    r.raise_for_status()
    out = []
    for e in feedparser.parse(r.content).entries:
        src = e.get("source") or {}
        publisher = src.get("title") or ""
        title = clean(e.get("title", ""), 300)
        if publisher and title.endswith(f" - {publisher}"):
            title = title[: -len(publisher) - 3]
        out.append({"url": e.get("link"), "title": title, "publisher": publisher,
                    "domain": domain_of(src.get("href", "")), "published": entry_time(e) or now_utc()})
    return out


def save_tools(conn: sqlite3.Connection, item: dict) -> int:
    """Keep a named launch from a lab (a tool, app, agent or feature) for the Launches page and the
    Tools section. Stored with the other product launches, as kind 'lab'."""
    n = 0
    published = item["published"]
    published = published.isoformat() if hasattr(published, "isoformat") else published
    for lab, name in tools_in(item["title"], item.get("domain") or ""):
        cur = conn.execute(
            "INSERT INTO products (url, kind, name, company, tagline, publisher, domain, published, fetched) "
            "VALUES (?, 'lab', ?, ?, ?, ?, ?, ?, ?) ON CONFLICT(url) DO UPDATE SET kind = 'lab', name = excluded.name, "
            "company = excluded.company, tagline = excluded.tagline",
            (item["url"], name, lab["name"], item["title"], item.get("publisher") or item.get("domain") or "",
             item.get("domain"), published, now_utc().isoformat()))
        n += cur.rowcount
    return n


def save(conn: sqlite3.Connection, item: dict) -> int:
    save_tools(conn, item)
    n = 0
    for lab, name, open_weights in models_in(item["title"]):
        cur = conn.execute(
            "INSERT OR IGNORE INTO launches VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)",
            (item["url"], lab["name"], name, model_key(name), int(open_weights), item["title"],
             item["publisher"], item["domain"], item["published"].isoformat()))
        n += cur.rowcount
    return n


def track(conn: sqlite3.Connection) -> int:
    added = 0
    first = not conn.execute("SELECT 1 FROM launches LIMIT 1").fetchone()
    # Headlines already fetched by the news feeds (labs' own blogs among them) count too.
    for row in conn.execute("SELECT url, title, publisher, domain, published FROM items").fetchall():
        added += save(conn, {**dict(row), "published": datetime.fromisoformat(row["published"])})
    with httpx.Client(timeout=20, follow_redirects=True, headers={"User-Agent": config.USER_AGENT}) as client:
        # A search returns at most 100 headlines, and a lab's launch can drown in its other news.
        # So every run searches the last week, plus one 15-day slice of the older window, a different
        # slice each run, so a day's runs cover it all. The very first run sweeps every slice.
        now = now_utc()
        n_slices = config.LAUNCH_SEARCH_DAYS // SLICE_DAYS
        picked = range(n_slices) if first else [now.hour % n_slices]
        windows = ["when:7d"] + [
            f"after:{(now - timedelta(days=(k + 1) * SLICE_DAYS)).date()} before:{(now - timedelta(days=k * SLICE_DAYS - 1)).date()}"
            for k in picked]
        searches = [(lab, w) for lab in config.LABS for w in windows]
        for i, (lab, window) in enumerate(searches):
            if i:
                time.sleep(3)  # one host, so one polite request at a time
            try:
                try:
                    items = search(client, lab, window)
                except httpx.HTTPStatusError as e:
                    if e.response.status_code != 429:
                        raise
                    time.sleep(30)  # asked to slow down: wait once, then try again
                    items = search(client, lab, window)
            except Exception as e:  # one failed search must not stop the others
                print(f"  ! launches {lab['name']}: {type(e).__name__}: {e}")
                continue
            for it in items:
                if it["url"]:
                    added += save(conn, it)
    conn.commit()
    return added


def is_copy(model_id: str) -> bool:
    org = model_id.split("/")[0].lower()
    low = model_id.lower()
    return org in config.HF_REUPLOADERS or any(m in low for m in config.HF_COPY_MARKERS)


def trending(conn: sqlite3.Connection) -> int:
    r = httpx.get("https://huggingface.co/api/models",
                  params={"sort": "trendingScore", "direction": -1, "limit": 100},
                  headers={"User-Agent": config.USER_AGENT}, timeout=30)
    r.raise_for_status()
    rows = [m for m in r.json() if "/" in m["id"] and not is_copy(m["id"])][: config.HF_TRENDING_LIMIT]
    now = now_utc().isoformat()
    conn.execute("DELETE FROM hf_trending")
    for rank, m in enumerate(rows, 1):
        conn.execute(
            "INSERT INTO hf_trending VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)",
            (rank, m["id"], m["id"].split("/")[0], m.get("likes"), m.get("downloads"),
             m.get("trendingScore"), m.get("pipeline_tag"), m.get("createdAt"), now),
        )
    conn.commit()
    return len(rows)


def catalog(conn: sqlite3.Connection) -> int:
    """Each tracked lab's models from models.dev: release date, open weights, price and context."""
    r = httpx.get(config.CATALOG_URL, headers={"User-Agent": config.USER_AGENT}, timeout=60)
    r.raise_for_status()
    data = r.json()
    skip = re.compile(config.CATALOG_SKIP, re.I)
    since = (now_utc() - timedelta(days=config.CATALOG_DAYS)).date().isoformat()
    now = now_utc().isoformat()
    rows = []
    for lab, (provider, own) in config.CATALOG.items():
        for m in (data.get(provider) or {}).get("models", {}).values():
            name, released = (m.get("name") or "").strip(), m.get("release_date") or ""
            if not name or released < since or skip.search(name) or (own and not re.match(own, name, re.I)):
                continue
            cost, limit = m.get("cost") or {}, m.get("limit") or {}
            rows.append((lab, m["id"], name, released, int(bool(m.get("open_weights"))),
                         cost.get("input"), cost.get("output"), limit.get("context"), now))
    if rows:
        conn.execute("DELETE FROM catalog")
        conn.executemany("INSERT OR REPLACE INTO catalog VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)", rows)
        conn.commit()
    return len(rows)


def run(conn: sqlite3.Connection) -> None:
    n = track(conn)
    try:
        c = catalog(conn)
    except Exception as e:  # keep the last snapshot if models.dev is down
        print(f"  ! models.dev: {type(e).__name__}: {e}")
        c = 0
    try:
        t = trending(conn)
    except Exception as e:  # keep the last snapshot if Hugging Face is down
        print(f"  ! hf trending: {type(e).__name__}: {e}")
        t = 0
    print(f"models: {n} new launch headlines, {c} catalog models, {t} trending models")
