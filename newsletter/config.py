import os
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
DATA_DIR = ROOT / "data"
DB_PATH = DATA_DIR / "newsletter.db"
# What the cleanup removes is kept here, one SQLite file per month (see archive.py).
ARCHIVE_DIR = DATA_DIR / "archive"
OUTPUT_DIR = ROOT / "output"
SOURCES_FILE = Path(__file__).resolve().parent / "sources.json"

OLLAMA_URL = os.environ.get("OLLAMA_URL", "http://localhost:11434")
EMBED_MODEL = os.environ.get("EMBED_MODEL", "nomic-embed-text")
CHAT_MODEL = os.environ.get("CHAT_MODEL", "qwen2.5:7b")
# A one-pass decision model: answers fixed-choice questions from letter probabilities, no text.
DECIDER_REPO = os.environ.get("DECIDER_REPO", "Mapika/decider-4b-GGUF")
DECIDER_FILE = os.environ.get("DECIDER_FILE", "decider-4b-v3-Q4_K_M.gguf")
DECIDER_THREADS = int(os.environ.get("DECIDER_THREADS", os.cpu_count() or 4))

USER_AGENT = "Mozilla/5.0 (compatible; personal-ai-digest/0.1)"

# Only items published within this window are grouped into stories and shown.
WINDOW_HOURS = 72
# Items are kept this long so source grades have history to learn from.
RETENTION_DAYS = 30
# Older articles, stories and storylines move to the monthly archive instead of being lost. Set
# NEWSLETTER_ARCHIVE=0 to archive nothing: the cleanup then waits, so an archive file is never
# started over without its earlier months.
ARCHIVE = os.environ.get("NEWSLETTER_ARCHIVE", "1") != "0"
# An item joins a story when its average similarity to the story's items is at least this.
CLUSTER_THRESHOLD = 0.84
# A story only takes articles published within this many hours of its first one. Later coverage
# starts a new story, which joins the same storyline as a new development if it is one; otherwise
# an old story would soak up today's news and keep its old headline.
STORY_SPAN_HOURS = 36
# Stories at least this similar to a storyline are offered to the model as possible members.
UMBRELLA_CANDIDATE_SIM = 0.74
# Hugging Face daily papers: keep only the most upvoted.
HF_PAPERS_LIMIT = 25
# Triage: a story is written up and shown only if an AI engineer would find it interesting
# (expected score on a 1-5 scale) or enough outlets cover it that it matters regardless.
INTEREST_THRESHOLD = 3.6
COVERAGE_OVERRIDE = 6
TRIAGE_LIMIT = int(os.environ.get("TRIAGE_LIMIT", 1500))
# A run's time budget in minutes (unset = no limit). On a slow machine the model steps take turns
# within it, each stopping at its share so the later steps, saving and publishing always happen;
# whatever is left waits for the next run.
RUN_BUDGET_MINUTES = float(os.environ.get("RUN_BUDGET_MINUTES") or 0)
_STARTED = time.monotonic()


def out_of_time(share: float = 1.0) -> bool:
    """True once this share of the run's budget is used up."""
    return bool(RUN_BUDGET_MINUTES) and time.monotonic() - _STARTED > share * RUN_BUDGET_MINUTES * 60


# Version of the writing prompts. Raising it rewrites the stories and storylines still on the page
# (within the news window) with the new prompts, a few at a time, newest first.
WRITING_STYLE = 4

# Caps on model calls per run, most important work first.
ENRICH_LIMIT = int(os.environ.get("ENRICH_LIMIT", 150))
UMBRELLA_LIMIT = int(os.environ.get("UMBRELLA_LIMIT", 120))
# Discovery: how many unknown sites to inspect per run, and how often one must be cited first.
DISCOVERY_PER_RUN = 15
DISCOVERY_MIN_MENTIONS = 3
DISCOVERY_MIN_CITERS = 2
# Probation: a discovered source needs this many on-topic items to be promoted, or is muted after.
PROMOTE_MIN_ITEMS = 3
PROBATION_DAYS = 10

# Where a story sits in the AI stack, top to bottom.
LAYERS = {
    "society": "Policy & society",
    "business": "Money & distribution",
    "apps": "Applications",
    "models": "Models",
    "infra": "Cloud & datacenters",
    "chips": "Chips & hardware",
    "energy": "Power & energy",
}
LAYER_HINTS = {
    "society": "regulation, lawsuits, safety, jobs, culture",
    "business": "funding, IPOs, stocks, deals, executives, go-to-market",
    "apps": "products, agents and tools built on AI, adoption",
    "models": "model releases, training, benchmarks, model research",
    "infra": "datacenters, cloud, compute deals, networking",
    "chips": "GPUs, accelerators, fabs, semiconductors",
    "energy": "electricity, grid, nuclear and power for AI",
}
# The field AI is being applied to, when there is one.
LENSES = ["medicine", "science", "math", "robotics", "defense", "finance", "education",
          "creative", "security", "climate", "legal"]
KINDS = ["release", "research", "money", "people", "policy", "legal", "incident", "opinion", "other"]

# Prior trust in a source kind before its own track record builds up.
KIND_DEPTH = {"primary": 0.9, "papers": 0.85, "analysis": 0.8, "news": 0.6, "aggregator": 0.5}

# Outlets that arrive through aggregators (Google News, HN), keyed by domain.
OUTLET_PRIOR = {
    "reuters.com": 0.9, "bloomberg.com": 0.9, "ft.com": 0.9, "wsj.com": 0.9, "theinformation.com": 0.9,
    "nytimes.com": 0.85, "apnews.com": 0.85, "economist.com": 0.85, "nature.com": 0.9,
    "science.org": 0.9, "washingtonpost.com": 0.8, "bbc.com": 0.8, "bbc.co.uk": 0.8,
    "technologyreview.com": 0.8, "semafor.com": 0.75, "theguardian.com": 0.75, "axios.com": 0.7,
    "cnbc.com": 0.7, "wired.com": 0.7, "arstechnica.com": 0.7, "theverge.com": 0.65,
    "techcrunch.com": 0.65, "fortune.com": 0.65, "businessinsider.com": 0.55, "forbes.com": 0.5,
    "finance.yahoo.com": 0.4, "uk.finance.yahoo.com": 0.4, "fool.com": 0.3, "benzinga.com": 0.3,
}
DEFAULT_OUTLET_PRIOR = 0.5

# Sites that are never sources in their own right: social networks, link shorteners, hosts.
DISCOVERY_BLOCKLIST = {
    "twitter.com", "x.com", "t.co", "youtube.com", "youtu.be", "linkedin.com", "facebook.com",
    "instagram.com", "threads.net", "bsky.app", "tiktok.com", "reddit.com", "old.reddit.com",
    "github.com", "gist.github.com", "google.com", "news.google.com", "docs.google.com",
    "drive.google.com", "wikipedia.org", "en.wikipedia.org", "apple.com", "apps.apple.com",
    "podcasts.apple.com", "spotify.com", "open.spotify.com", "amazon.com", "substack.com",
    "medium.com", "arxiv.org", "doi.org", "huggingface.co", "discord.com", "discord.gg",
    "archive.org", "web.archive.org", "archive.ph", "bit.ly", "goo.gl", "tinyurl.com",
    "patreon.com", "buymeacoffee.com", "paypal.com", "eepurl.com", "mailchi.mp",
    "news.ycombinator.com", "hnrss.org", "feedburner.com", "feeds.feedburner.com", "gravatar.com",
    "wp.me", "wordpress.com", "creativecommons.org", "w3.org", "schema.org", "openreview.net",
}

# ---- Models page ----
# Labs' own posts are kept (and grouped into stories) this long, longer than ordinary news.
MODELS_WINDOW_DAYS = 30
# Launch news is searched this far back for every tracked lab; found releases are kept for good,
# so each lab always shows its latest model even after a quiet stretch.
LAUNCH_SEARCH_DAYS = 60
HF_TRENDING_LIMIT = 20

# Every model on the major APIs, with release dates, prices and context sizes (models.dev, the
# catalog behind pi.dev/models). Each lab reads its own provider's list; where a provider also
# hosts other labs' models, only names matching the lab's own families count.
CATALOG_URL = "https://models.dev/api.json"
CATALOG = {
    "OpenAI": ("openai", None), "Anthropic": ("anthropic", None), "Google": ("google", None),
    "xAI": ("xai", None), "Meta": ("meta", None), "DeepSeek": ("deepseek", None),
    "Mistral": ("mistral", r"^(Mistral|Magistral|Devstral|Codestral|Ministral|Pixtral|Voxtral)"),
    "Alibaba (Qwen)": ("alibaba", r"^(Qwen|QwQ|Wan)"), "Moonshot (Kimi)": ("moonshotai", r"^Kimi"),
    "Zhipu (Z.ai)": ("zai", r"^GLM"), "MiniMax": ("minimax", r"^MiniMax"),
    "NVIDIA": ("nvidia", r"^(Nemotron|Cosmos|Llama[- ]\S*Nemotron)"), "Microsoft": ("azure", r"^(Phi|MAI)"),
}
# Industry editions, dated snapshots and plumbing models aren't releases worth a card.
CATALOG_SKIP = (r"\b(latest|healthcare|legal|finance|highspeed|contributor|customtools|exp|experimental|"
                r"embed\w*|tts|transcribe|moderation|realtime|search|audio|\d{4}|\d{6,8})\b|\(")
CATALOG_DAYS = 120

# ---- Videos ----
# Explainer videos from YouTube channels' public feeds (no API key). Seed channels below; a channel
# that articles from several of our sources link to joins on its own (as "mixed"). Kinds: "creator"
# posts about AI; "mixed" also posts other things, so its videos need an AI word in the title or a
# match to a story; "lab" is a company's own channel, shown apart (its ads get millions of paid views).
YOUTUBE_CHANNELS = [
    ("NetworkChuck", "UC9x0AN7BWHpCDHSm9NiJFJQ", "mixed"), ("Fireship", "UCsBjURrPoezykLs9EqgamOA", "mixed"),
    ("Two Minute Papers", "UCbfYPyITQ-7l4upoX8nvctg", "creator"), ("AI Explained", "UCNJ1Ymd5yFuUPtn21xtRbbw", "creator"),
    ("Yannic Kilcher", "UCZHmQk67mSJgfCCTn7xBfew", "creator"), ("Matthew Berman", "UCawZsQWqfGSbCI5yjkdVkTA", "creator"),
    ("Sam Witteveen", "UC55ODQSvARtgSyc8ThfiepQ", "creator"), ("Prompt Engineering", "UCDq7SjbgRKty5TgGafW8Clg", "creator"),
    ("bycloud", "UCgfe2ooZD3VJPB6aJAnuQng", "creator"), ("Andrej Karpathy", "UCXUPKJO5MZQN11PqgIvyuvQ", "creator"),
    ("Wes Roth", "UCqcbQf6yw5KzRoDDcZ_wBSw", "creator"), ("Matt Wolfe", "UChpleBmo18P08aKCIgti38g", "creator"),
    ("The AI Daily Brief", "UCYdbiyFFbDr-vEgm_TqQhCA", "creator"), ("Cole Medin", "UCMwVTLZIRRUyyVrkjDpn4pA", "creator"),
    ("IndyDevDan", "UC_x36zCEGilGpB1m-V4gmjg", "creator"), ("1littlecoder", "UCpV_X0VrL8-jg3t6wYGS-1g", "creator"),
    ("AI Jason", "UCrXSVX9a1mj8l0CMLwKgMVw", "creator"), ("All About AI", "UCR9j1jqqB5Rse69wjUnbYwA", "creator"),
    ("Latent Space", "UCxBcwypKK-W3GHd_RZ9FZrQ", "creator"), ("Umar Jamil", "UCtAcpQcYerN8xxZJYTfWBMw", "creator"),
    ("Dwarkesh Patel", "UCXl4i9dYBrFOabk0xGmbkRA", "creator"), ("Machine Learning Street Talk", "UCMLtBahI5DMrt0NPvDSoIRQ", "creator"),
    ("IBM Technology", "UCKWaEZ-_VweaEx1j62do_vQ", "mixed"), ("Google DeepMind", "UCP7jMXSY2xbc3KCAE0MHQ-A", "lab"),
    ("Anthropic", "UCrDwWp7EBBv4NwvScIpBDOA", "lab"), ("OpenAI", "UCXZCJLdBC09xxGZ6gcdrc6A", "lab"),
    ("TheAIGRID", "UCbY9xX3_jW5c2fjlZVBI4cg", "creator"), ("David Ondrej", "UCPGrgwfbkjTIgPoOh2q1BAg", "creator"),
    ("Greg Isenberg", "UCPjNBjflYl0-HQtUvOx0Ibw", "mixed"), ("n8n", "UCiHVTkJtWSdc9N3h0nUGWLg", "lab"),
]
AI_WORDS_RE = (r"\b(AI|A\.I\.|LLMs?|GPT[\w.-]*|Claude|Gemini|Grok|Llama|Qwen|DeepSeek|Kimi|Mistral|agents?|agentic|"
               r"model|OpenAI|Anthropic|DeepMind|Nvidia|n8n|Nod|MCP|RAG|neural|machine learning|chatbot|copilot|vibe cod\w*)\b")
VIDEOS_DAYS = 14
# A video explains a storyline when its embedding is this close to the storyline's (after removing
# what all AI texts share), or the lower bar when it also names the same company, product or person.
VIDEO_MATCH_SIM = 0.45
VIDEO_NAME_MATCH_SIM = 0.36
VIDEOS_PER_STORY = 3
# A channel joins once videos from it are linked from articles of this many different sources.
VIDEO_CHANNEL_MIN_CITERS = 2

# ---- Launches page ----
# New tech products from any company, not only AI: launches makers post themselves (Product Hunt,
# Show HN) and launch headlines from tech news sites. No language model: a headline counts when it
# says someone launched, unveiled or released something; then headlines about the same launch merge.
# (name, feed url, kind) kinds: "producthunt", "showhn", "news"
PRODUCT_FEEDS = [
    ("Product Hunt", "https://www.producthunt.com/feed", "producthunt"),
    ("Show HN", "https://hnrss.org/show?points=40", "showhn"),
    ("TechCrunch", "https://techcrunch.com/feed/", "news"),
    ("TechCrunch Startups", "https://techcrunch.com/category/startups/feed/", "news"),
    ("The Verge", "https://www.theverge.com/rss/index.xml", "news"),
    ("Engadget", "https://www.engadget.com/rss.xml", "news"),
    ("Ars Technica", "https://feeds.arstechnica.com/arstechnica/gadgets", "news"),
    ("Wired", "https://www.wired.com/feed/category/gear/latest/rss", "news"),
    ("9to5Mac", "https://9to5mac.com/feed/", "news"),
    ("9to5Google", "https://9to5google.com/feed/", "news"),
]
# A news headline is a launch when it says so ("Meta is launching a new app", "You can now use
# Claude on your Apple Watch"), and not when it's a review, a deal, a how-to or a rumour.
LAUNCH_RE = (r"\b(launch(?:es|ed|ing)?|unveil(?:s|ed|ing)?|introduc(?:es|ed|ing)|debut(?:s|ed|ing)?|"
             r"releas(?:es|ed|ing)|roll(?:s|ed|ing)? out|reveal(?:s|ed)|announc(?:es|ed) (?:a |an |its )?new|"
             r"now available|is available|can now|goes live|out of stealth|new (?:app|device|phone|laptop|tablet|watch|headphones|earbuds|feature|tool|service))\b")
NOT_LAUNCH_RE = (r"\b(review|reviewed|hands-on|deals?|sale|% off|discount|best \w+ (?:for|to|of)|how to|what is|"
                 r"explained|vs\.?|versus|leak(?:s|ed)?|rumou?r(?:s|ed)?|reportedly|could|might|may|plans? to|planning to|"
                 r"lawsuit|sues?|sued|fined|lay(?:s|ing)? off|layoffs?|earnings|stock|shares|podcast|recap|"
                 r"this week|week in|newsletter|obituary|dies|died|beta|RCs?|QPR\d*|update|updates|teases?|"
                 r"coming soon|launching soon|will launch|expect|coming|recent|replay|wrapped|report|series|season|"
                 r"episode|trailer|movie|film|album)\b|^(?:what|why|how|when|where|who|here['’]s)\b|\?$")
# Launch news is shown for this many days and kept a little longer.
LAUNCHES_DAYS = 7
# Headlines this similar (embeddings) about launches within two days of each other are one launch.
LAUNCH_GROUP_SIM = 0.85
LAUNCHES_LIMIT = 60

# ---- Repos page ----
# The most-starred AI repositories on GitHub: new ones from the last REPOS_NEW_DAYS, and all-time.
# GitHub's search can't OR topics together, so each topic is its own search and the results merge.
REPO_TOPICS = ["llm", "ai-agents", "generative-ai", "machine-learning", "mcp", "artificial-intelligence"]
REPOS_NEW_DAYS = 30
REPOS_LIMIT = 30
# A token raises GitHub's search limit from 10 to 30 a minute; the Actions runner provides one.
GITHUB_TOKEN = os.environ.get("GITHUB_TOKEN", "")
# Labs whose releases are tracked: the news search for each, who may announce its launches (the lab,
# its brands, its leaders), its own sites (preferred as the link), and its model families. A family is a name pattern; the version and an optional variant follow it.
# (family regex, open weights, display prefix)
LABS = [
    {"name": "OpenAI", "who": ["OpenAI", "ChatGPT", "Altman", "Codex"], "search": "OpenAI", "sites": ["openai.com"],
     "families": [(r"GPT-oss", True, ""), (r"GPT", False, ""), (r"Sora", False, "")]},
    {"name": "Anthropic", "who": ["Anthropic", "Claude", "Claude Code", "Amodei"], "search": "Anthropic OR Claude", "sites": ["anthropic.com", "claude.com"],
     "families": [(r"(?:Claude\s+)?(?:Fable|Mythos|Opus|Sonnet|Haiku)", False, "Claude "), (r"Claude", False, "")]},
    {"name": "Google", "who": ["Google", "DeepMind", "Gemini", "Pichai", "Hassabis"], "search": "Gemini OR DeepMind OR Gemma", "sites": ["blog.google", "deepmind.google", "googleblog.com"],
     "families": [(r"Gemma", True, ""), (r"Gemini", False, ""), (r"Veo", False, ""), (r"Imagen", False, ""), (r"Genie", False, "")]},
    {"name": "xAI", "who": ["xAI", "Grok", "Musk", "SpaceX"], "search": "xAI OR Grok", "sites": ["x.ai"], "families": [(r"Grok\s+Voice", False, ""), (r"Grok", False, "")]},
    {"name": "Meta", "who": ["Meta", "Zuckerberg", "Llama"], "search": "Meta Llama OR \"Meta AI\"", "sites": ["ai.meta.com", "about.fb.com"],
     "families": [(r"Muse\s+(?:Ember|Wonder|Spark)", False, ""), (r"Llama", True, "")]},
    {"name": "Mistral", "who": ["Mistral"], "search": "\"Mistral AI\" OR Mistral", "sites": ["mistral.ai"],
     "families": [(r"Mistral\s+(?:Large|Medium)", False, ""), (r"Mistral(?:\s+Small)?", True, ""),
                  (r"Magistral", True, ""), (r"Devstral", True, ""), (r"Codestral", False, "")]},
    {"name": "DeepSeek", "who": ["DeepSeek"], "search": "DeepSeek", "sites": ["deepseek.com"], "families": [(r"DeepSeek", True, "")]},
    {"name": "Alibaba (Qwen)", "who": ["Alibaba", "Qwen"], "closed_variants": ["Max"], "search": "Qwen OR \"Alibaba AI\"", "sites": ["qwenlm.github.io", "alibabacloud.com"],
     "families": [(r"Qwen", True, ""), (r"Wan", True, "")]},
    {"name": "Moonshot (Kimi)", "who": ["Moonshot", "Kimi"], "search": "Kimi OR \"Moonshot AI\"", "sites": ["moonshot.ai", "moonshot.cn"],
     "families": [(r"Kimi", True, "")]},
    {"name": "Zhipu (Z.ai)", "who": ["Zhipu", "Z.ai", "GLM"], "search": "Zhipu OR GLM OR \"Z.ai\"", "sites": ["z.ai", "zhipuai.cn"],
     "families": [(r"GLM", True, "")]},
    {"name": "MiniMax", "who": ["MiniMax"], "search": "MiniMax", "sites": ["minimax.io", "minimaxi.com"], "families": [(r"MiniMax", True, "")]},
    {"name": "NVIDIA", "who": ["Nvidia", "Huang", "Nemotron"], "search": "Nvidia Nemotron OR Cosmos", "sites": ["nvidia.com"],
     "families": [(r"Nemotron", True, ""), (r"Cosmos", True, "")]},
    {"name": "Microsoft", "who": ["Microsoft", "Nadella", "Suleyman"], "search": "Microsoft Phi OR \"Microsoft AI\" model", "sites": ["microsoft.com"],
     "families": [(r"Phi", True, ""), (r"MAI", False, "")]},
]
# Words that may follow a version as part of a model's name ("Gemini 4 Pro", "GPT-6.2 Astra").
MODEL_VARIANTS = ["Pro", "Flash-Lite", "Flash", "Mini", "Nano", "Ultra", "Max", "Lite", "Turbo", "Air",
                  "Thinking", "Instant", "Plus", "Codex", "Coder", "Omni", "Vision", "Fast", "Heavy",
                  "Preview", "Exp", "Super", "Maverick", "Scout", "Behemoth", "Neon", "Carbon", "Astra",
                  "Sol", "Luna", "Terra", "Nova", "Cyber", "Hydrogen", "Argon", "Bolt", "Large", "Medium",
                  "Small", "Reasoner", "Agent"]
# Where a lab or Hugging Face org is based, for the open-weights pane.
COUNTRY = {
    "OpenAI": "US", "Anthropic": "US", "Google": "US", "xAI": "US", "Meta": "US", "Mistral": "FR",
    "DeepSeek": "CN", "Alibaba (Qwen)": "CN", "Moonshot (Kimi)": "CN", "Zhipu (Z.ai)": "CN",
    "MiniMax": "CN", "NVIDIA": "US", "Microsoft": "US", "Amazon": "US", "Apple": "US",
    "Cohere": "CA", "Ai2": "US", "Tencent": "CN", "Baidu": "CN", "ByteDance": "CN", "Xiaomi": "CN",
    "IBM": "US", "Thinking Machines": "US", "Reflection AI": "US", "Sber": "RU",
    # Hugging Face orgs
    "qwen": "CN", "deepseek-ai": "CN", "moonshotai": "CN", "zai-org": "CN", "thudm": "CN",
    "minimaxai": "CN", "tencent": "CN", "tencent-hunyuan": "CN", "baidu": "CN", "paddlepaddle": "CN",
    "bytedance-seed": "CN", "bytedance": "CN", "xiaomimimo": "CN", "stepfun-ai": "CN",
    "internlm": "CN", "opengvlab": "CN", "inclusionai": "CN", "meituan-longcat": "CN",
    "kwaipilot": "CN", "kwai-kolors": "CN", "baai": "CN", "openbmb": "CN", "wan-ai": "CN",
    "alibaba-nlp": "CN", "skywork": "CN", "meta-llama": "US", "facebook": "US", "google": "US",
    "nvidia": "US", "microsoft": "US", "openai": "US", "allenai": "US", "ibm-granite": "US",
    "apple": "US", "amazon": "US", "thinkingmachines": "US", "liquidai": "US", "salesforce": "US",
    "mistralai": "FR", "black-forest-labs": "DE", "stabilityai": "GB", "lightricks": "IL",
    "ai21labs": "IL", "tiiuae": "AE", "sakanaai": "JP", "cohereforai": "CA", "coherelabs": "CA",
    "huggingfacetb": "US",
}
# Re-uploaders and quantizers: their repos are copies of someone else's model.
HF_REUPLOADERS = {"unsloth", "bartowski", "lmstudio-community", "mlx-community", "thebloke",
                  "quantfactory", "mradermacher", "atomicchat", "nousresearch-quants", "ggml-org"}
HF_COPY_MARKERS = ("gguf", "-awq", "-gptq", "-mlx", "-4bit", "-8bit", "-fp8", "-int4", "-int8",
                   "uncensored", "abliterated", "-exl2", "-bnb")
