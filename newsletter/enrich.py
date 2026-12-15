"""Write up the stories that passed triage: a short essence line, a headline and one sentence.

Labels (layer, kind, interest, ...) come from the triage step's decision model; this step only
writes text, and only for stories worth showing.
"""

import sqlite3
from datetime import timedelta

from . import config, interests
from .ingest import now_utc
from .llm import ask_json

PROMPT = """You are the editor of a calm, no-hype AI briefing.
Below are reports from different outlets that all describe ONE story.

{reports}

Return JSON with exactly these keys:
- "kicker": the essence in 2 to 6 words, like a friend texting you the news. Factual, no hype. Name the company or person. Examples: "Huang is back at Nvidia", "Anthropic shares slide after IPO", "Google ships Gemini 3".
- "headline": neutral headline, at most 12 words, that names the concrete thing: the specific technology, product, model, law or number. Never vague words like "vulnerabilities", "advancements", "concerns", "challenges" or "gaps" without saying which.
- "what": ONE sentence saying exactly what happened, with the specifics the reports give: which technology or method, which product or model, numbers, dates, and who did it. For example "cut inference memory 40% with 4-bit KV-cache quantization", not "improved efficiency". If a claim is unconfirmed or denied, say so.
- "matters": ONE sentence on what this changes and for whom, only if the reports say so; otherwise an empty string. No generic filler like "could impact the industry" or "users will benefit".
Use only facts from the reports; never invent numbers, names or details.
"""


def format_reports(items: list[sqlite3.Row]) -> str:
    # The longest snippets carry the most facts; keep the prompt small.
    chosen = sorted(items, key=lambda i: len(i["snippet"] or ""), reverse=True)[:8]
    lines = []
    for i in chosen:
        line = f"- [{i['publisher']}] {i['title']}"
        if i["snippet"]:
            line += f" — {i['snippet'][:300]}"
        lines.append(line)
    return "\n".join(lines)


def summary_of(out: dict) -> str:
    """The summary shown under a headline: what happened, then what it changes. Asked for as two
    fields so the model can't skip the specifics and give only the implications."""
    parts = [str(out.get(k) or "").strip() for k in ("what", "matters")]
    return " ".join(p if p.endswith((".", "!", "?")) else p + "." for p in parts if p)


def write(items: list[sqlite3.Row]) -> dict:
    out = ask_json(PROMPT.format(reports=format_reports(items)))
    return {
        "kicker": str(out.get("kicker") or "")[:80] or items[0]["title"][:80],
        "headline": str(out.get("headline") or items[0]["title"])[:200],
        "summary": summary_of(out)[:600],
    }


def run(conn: sqlite3.Connection) -> None:
    news_cutoff = (now_utc() - timedelta(hours=config.WINDOW_HOURS)).isoformat()
    lab_cutoff = (now_utc() - timedelta(days=config.MODELS_WINDOW_DAYS)).isoformat()
    # Stories that passed triage and are new or grew by half since they were written; biggest first.
    rows = conn.execute(
        """SELECT s.id, s.n_items, s.enriched_n, s.interest, s.last_seen, COUNT(DISTINCT i.domain) AS outlets,
                  GROUP_CONCAT(DISTINCT i.domain) AS domains, GROUP_CONCAT(i.title, char(10)) AS titles
           FROM stories s JOIN items i ON i.story_id = s.id
           WHERE s.triaged_n > 0 AND s.scope != 'offtopic'
             AND (s.enriched_n = 0 OR s.n_items >= s.enriched_n * 1.5 + 1
                  OR (s.style < ? AND s.last_seen >= ?))
             AND s.last_seen >= ?
           GROUP BY s.id
           HAVING s.interest >= ? OR outlets >= ?""",
        (config.WRITING_STYLE, news_cutoff, lab_cutoff, config.INTEREST_THRESHOLD, config.COVERAGE_OVERRIDE),
    ).fetchall()
    # Still on the page first; there, labs' own posts and model or tool launches go ahead of the rest.
    stories = sorted(rows, key=lambda r: (
        r["last_seen"] >= news_cutoff,
        interests.boost((r["titles"] or "").split("\n")[:6], (r["domains"] or "").split(",")),
        r["enriched_n"] == 0, r["outlets"], r["interest"] or 0), reverse=True)[: config.ENRICH_LIMIT]
    done = 0
    for s in stories:
        if config.out_of_time(0.75):
            print(f"  time's up: {len(stories) - done} stories wait for the next run")
            break
        items = conn.execute("SELECT * FROM items WHERE story_id = ?", (s["id"],)).fetchall()
        try:
            out = write(items)
        except Exception as e:
            print(f"  ! story {s['id']}: {type(e).__name__}: {e}")
            continue
        conn.execute("UPDATE stories SET kicker = ?, headline = ?, summary = ?, enriched_n = ?, style = ? WHERE id = ?",
                     (out["kicker"], out["headline"], out["summary"], s["n_items"], config.WRITING_STYLE, s["id"]))
        conn.commit()
        done += 1
        if done % 20 == 0:
            print(f"  written {done}/{len(stories)}", flush=True)
    print(f"enrich: {done} stories written up")
