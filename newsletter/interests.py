"""Which part of the front page a story belongs to, by what the reader cares about most.

Five sections, in this order by default:
- models: new models and point releases from any lab, and availability news ("routed to Codex users").
- tools: dev tools, products, APIs, SDKs, agents, apps and features.
- discoveries: research results and breakthroughs (new capabilities, papers, maths solved with AI).
- morning: the wider news for when there's time: chips and industry turmoil, security and
  cryptography, policy, big money.
- side: lawsuits, indictments, smuggling, deals, executive moves, stock talk.

Every story gets a section without spending model time: cheap rules on the headline (model names,
launch wording, research and legal words, the lab's own site) decide first, and the triage model's
answers (kind, layer) fill in when no rule is sure. A story the models never read still lands
somewhere and stays findable.
"""

import re

from .models import PATTERNS, lab_of_site, models_in, tools_in

SECTIONS = {
    "models": "Models",
    "tools": "Tools",
    "discoveries": "Discoveries",
    "morning": "Morning read",
    "side": "Side stories",
}
PRIORITY = ("models", "tools", "discoveries")
# Developer platforms whose own changelogs and blogs are tool news.
DEV_SITES = ("github.blog", "cursor.com", "ollama.com", "huggingface.co", "developers.googleblog.com")


def _rx(words: str) -> re.Pattern:
    # A word boundary before each alternative, except "$..." ones (no boundary between a space and "$").
    return re.compile(r"(?:(?<![\w$])|(?=\$))(?:" + words + r")", re.I)


# Shopping deals and similar: never news, whatever the model says.
NOISE_RE = _rx(r"save \$|\$[\d,]+ off\b|\d+% off\b|lowest price|all-time low|black friday|cyber monday|prime day|"
               r"coupon|promo code|best (?:\w+ ){0,3}deals?\b|deals? (?:of|on) (?:the|this)|discounted\b")
# Lawsuits, crime, deals, people moves and stock talk: the side stories.
SIDE_RE = _rx(r"indict\w*|lawsuits?|sues\b|sued\b|suing\b|court\b|judge\b|jury\b|on trial|stand trial|trial over|verdict|settle(?:s|d|ment)\b|"
              r"plead\w*|guilty|charged\b|charges against|arrest\w*|smuggl\w*|fraud\w*|extradit\w*|prosecut\w*|"
              r"subpoena\w*|DOJ\b|SEC\b|antitrust|stocks?\b|shares\b|shareholders?|10-[QK]\b|price target|buy rating|downgrade\w*|"
              r"shares? (?:fall|fell|rise|rose|jump\w*|slump\w*|surge\w*|drop\w*|soar\w*|tumble\w*|slide\w*|climb\w*)|"
              r"stock (?:falls?|fell|rises?|rose|jumps?|slumps?|surges?|drops?|soars?|tumbles?|slides?|climbs?)|"
              r"earnings|quarterly|investors? (?:cheer|flee)|market cap|acquir\w*|acquisition|merger|buys\b|"
              r"stake in|partners? with|partnership|teams up|hires?\b|hired\b|poach\w*|appoint\w*|steps? down|"
              r"resign\w*|departs?\b|depart(?:ure|ed)|exits?\b|ousted|fired\b|joins (?:as|the board)|chief \w+ officer|"
              r"named (?:as )?(?:CEO|CTO|CFO|president|chair)")
# The wider news: chips and industry turmoil, security and cryptography, policy, big money.
MORNING_RE = _rx(r"RSA\b|RSA-\d+|encrypt\w*|cryptograph\w*|post-quantum|PQC\b|quantum|cyber\w*|hack\w*|breach\w*|"
                 r"vulnerab\w*|exploit\w*|zero-day|ransomware|malware|outage|"
                 r"Nvidia|TSMC|AMD\b|Intel\b|chips?\b|GPUs?\b|semiconductor\w*|export controls?|tariff\w*|"
                 r"data ?cent(?:er|re)s?|power grid|electricity|nuclear|gigawatt\w*|"
                 r"regulat\w*|legislat\w*|\bbill\b|senate|congress|white house|EU\b|executive order|ban\w*\b|"
                 r"government|ministry|lawmakers?|election\w*|"
                 r"raises? \$|funding|valuation|IPO\b|billion|trillion|bubble|layoffs?|jobs\b")
# Small money is a side story; only big money (billions) is wider news.
FUNDING_RE = _rx(r"raises?\b|raised\b|funding|secures? \$|series [A-F]\b|seed round|pre-seed|valuation|financing")
BIG_MONEY_RE = _rx(r"billion|trillion|\$\d+(?:\.\d+)?\s?[BT]\b")
# Hardware is industry news, not a dev tool, even when it "launches".
HARDWARE_RE = _rx(r"chips?\b|GPUs?\b|CPUs?\b|accelerators?|servers?\b|supercomputer|wafers?|fabs?\b|racks?\b")
# "Perplexity adds ...", "WhatsApp launches ...": a company shipping something.
SHIPS_RE = re.compile(r"^(?:[A-Z][\w.&'’-]*\s+){1,3}(?i:is\s+|now\s+|quietly\s+|officially\s+)?"
                      r"(?i:launch\w*|introduc\w*|unveil\w*|releas\w*|debut\w*|ships|rolls out|adds|brings|"
                      r"open[- ]sourc\w*|expands)\b")
# Research and breakthroughs.
DISCOVERY_RE = _rx(r"paper\b|study\b|studies\b|researchers?|scientists?|prove[sd]?\b|proof\b|theorem|conjecture|"
                   r"hypothesis|solv(?:es|ed|ing)\b|breakthrough|discover\w*|learns? to|learned to|"
                   r"teaches? (?:itself|models?)|self-improv\w*|arxiv|new method|new technique|benchmark\w*|"
                   r"interpretab\w*|mathematic\w*|physics|biolog\w*|protein|drug discovery|"
                   r"state[- ]of[- ]the[- ]art|finds? (?:that|way)|shows? (?:that|how)")
# Things developers use, and the verbs that say one shipped.
TOOL_NOUN_RE = _rx(r"APIs?\b|SDKs?\b|CLI\b|agents?\b|agentic|apps?\b|plugins?|extensions?|IDE\b|editor|framework|"
                   r"library|open[- ]source|GitHub|Codex|Claude Code|Copilot|Cursor|ChatGPT|Gemini CLI|features?\b|"
                   r"tools?\b|toolkit|assistant|browser|MCP\b|workflows?|platform|developers?|devs\b|coding|"
                   r"playground|studio|notebook|terminal|integrations?|connectors?|desktop|plugin|mode\b|voice")
LAUNCH_VERB_RE = _rx(r"launch\w*|introduc\w*|unveil\w*|releas\w*|debut\w*|ships?\b|shipped|rolls? out|rolled out|"
                     r"rolling out|now available|available (?:to|in|for|on)|open[- ]sourc\w*|adds?\b|brings|"
                     r"gets\b|lets you|can now|goes live|is live|is here|meet\b|announc\w*")
MODEL_WORD_RE = _rx(r"(?:new|open|open-weights?|frontier|reasoning|language|foundation) models?\b|LLMs?\b|"
                    r"weights\b|checkpoint")


def is_noise(title: str) -> bool:
    return bool(NOISE_RE.search(title or ""))


def classify(title: str, *, others: tuple[str, ...] = (), domains: tuple[str, ...] = (), kind: str | None = None,
             layer: str | None = None, papers: bool = False) -> tuple[str, bool]:
    """(section, sure) for a story. `title` is its headline (or its lead article's title), `others`
    the titles of other articles about it, `domains` the sites they're from, `kind` and `layer` the
    triage model's answers when it has read the story, `papers` when it came from a papers feed.
    `sure` says a rule recognised it outright (a model or tool launch, a lab's own post, a paper),
    which is enough to show a story the models haven't written up yet."""
    title = (title or "").replace("\u2011", "-")
    titles = (title, *others)
    lab_post = any(lab_of_site(d) or any(d == x or d.endswith("." + x) for x in DEV_SITES) for d in domains if d)
    # 1. A model launch named anywhere in its coverage, or a headline about a model by name.
    if any(models_in(t) for t in titles):
        return "models", True
    launch = bool(LAUNCH_VERB_RE.search(title))
    hardware = bool(HARDWARE_RE.search(title))
    named_tool = not hardware and any(tools_in(t, d) for t in titles for d in (domains or ("",)))
    # 2. Crime, courts, deals, people, stock talk and small funding rounds, unless it's plainly a launch.
    if not named_tool and (SIDE_RE.search(title) or (FUNDING_RE.search(title) and not BIG_MONEY_RE.search(title))):
        return "side", True
    if any(rx.search(title) for _, rx, *_ in PATTERNS):
        return "models", False
    # 3. A named tool or product from a lab.
    if named_tool:
        return "tools", True
    # 4. Security, cryptography, chips, policy and big money are the wider news, research or not.
    if MORNING_RE.search(title) and (hardware or not (launch and TOOL_NOUN_RE.search(title))):
        return "morning", kind in (None, "policy", "money", "incident", "opinion", "other")
    # 5. Research.
    if papers or DISCOVERY_RE.search(title) or kind == "research":
        return "discoveries", papers or bool(DISCOVERY_RE.search(title))
    # 6. Something developers use, launched.
    if launch and (TOOL_NOUN_RE.search(title) or lab_post):
        return "tools", True
    if launch and MODEL_WORD_RE.search(title):
        return "models", lab_post
    if lab_post:
        return "tools", True
    if SHIPS_RE.search(title) and not hardware and kind in (None, "release", "other"):
        return "tools", False
    # 7. No rule is sure: the triage model's answers decide.
    if kind == "release":
        if layer == "models":
            return "models", False
        if layer in ("apps", None):
            return "tools", False
        return "morning", False
    if kind in ("legal", "people"):
        return "side", False
    if kind == "money":
        return "side", False
    if TOOL_NOUN_RE.search(title) and layer == "apps":
        return "tools", False
    return "morning", False


def boost(titles: list[str], domains: list[str]) -> bool:
    """Should this story jump the triage queue: a lab's own post, a model or tool launch?"""
    if any(lab_of_site(d) for d in domains):
        return True
    for t in titles:
        if models_in(t) or any(tools_in(t, d) for d in (domains or [""])):
            return True
        if LAUNCH_VERB_RE.search(t) and (TOOL_NOUN_RE.search(t) or MODEL_WORD_RE.search(t)):
            return True
    return False
