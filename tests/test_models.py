"""Model and launch names found in headlines, without any language model."""

import pytest

from newsletter.models import model_key, models_in, tools_in


def names(title):
    return [(lab["name"], name) for lab, name, _ in models_in(title)]


@pytest.mark.parametrize("title, expected", [
    # Point releases and named tiers.
    ("OpenAI launches GPT-6.3 Astra", [("OpenAI", "GPT-6.3 Astra")]),
    ("Introducing GPT-6.3 Astra", [("OpenAI", "GPT-6.3 Astra")]),
    ("OpenAI ships GPT-6.3.1 Sol", [("OpenAI", "GPT-6.3.1 Sol")]),
    ("OpenAI releases GPT-6.2 Astra and GPT-6.2 Sol", [("OpenAI", "GPT-6.2 Astra"), ("OpenAI", "GPT-6.2 Sol")]),
    ("OpenAI launches GPT-6 Luna, its fastest model yet", [("OpenAI", "GPT-6 Luna")]),
    ("OpenAI launches GPT-6 Cyber, an Astra model for security work", [("OpenAI", "GPT-6 Cyber")]),
    # The tier written before the version is the same model.
    ("OpenAI releases GPT Astra 6.3", [("OpenAI", "GPT-6.3 Astra")]),
    # Availability news counts: a model reaching more people.
    ("OpenAI routes some Codex users to GPT 6.3 Astra", [("OpenAI", "GPT-6.3 Astra")]),
    ("Google rolls out Gemini 4 Hydrogen to all users", [("Google", "Gemini 4 Hydrogen")]),
    ("Codex adds GPT-6.3 Astra for Pro users", [("OpenAI", "GPT-6.3 Astra")]),
    # Families named before the version.
    ("Meta releases Muse Ember 1.1", [("Meta", "Muse Ember 1.1")]),
    ("Anthropic releases Claude Fable 5.2", [("Anthropic", "Claude Fable 5.2")]),
])
def test_model_releases(title, expected):
    assert names(title) == expected


@pytest.mark.parametrize("title", [
    "OpenAI may launch GPT-7 soon",                              # rumour
    "OpenAI preps GPT-6.3 Astra with persistent reasoning",      # not out yet
    "Perplexity adds GPT-6.3 Astra",                             # someone else's product
    "OpenAI launches Dots agents powered by GPT-6 Astra",        # a product built on a model
    "Moonshot's Kimi beats GPT-6.2 Astra on coding",             # a comparison, no launch of it
    "DOJ Indicts Shuwei Shao in Nvidia Smuggling Case",
])
def test_not_model_releases(title):
    assert "GPT" not in " ".join(n for _, n in names(title)) or not names(title)


def test_model_key_is_spelling_free():
    assert model_key("DeepSeek V4.1 Flash") == model_key("DeepSeek 4.1 Flash")
    assert model_key("GPT-6.3 Astra") == model_key("GPT 6.3 Astra")
    assert model_key("Claude Fable 5.2") == model_key("Fable 5.2")


def tools(title, domain=""):
    return [(lab["name"], name) for lab, name in tools_in(title, domain)]


@pytest.mark.parametrize("title, domain, expected", [
    ("Introducing Skydive", "openai.com", [("OpenAI", "Skydive")]),
    ("Meet Skydive", "openai.com", [("OpenAI", "Skydive")]),
    ("Introducing OpenAI Skydive", "openai.com", [("OpenAI", "Skydive")]),
    ("OpenAI launches Skydive, a new way to control your Mac by voice", "theverge.com", [("OpenAI", "Skydive")]),
    ("OpenAI Unveils Skydive AI Tool That Lets Users Control Computers By Talking To It", "", [("OpenAI", "Skydive")]),
    ("OpenAI launches Skydive for Mac to control computers via AI", "", [("OpenAI", "Skydive")]),
    ("OpenAI Launches dots: Always-On GPT-6 Astra Agents", "", [("OpenAI", "dots")]),
    ("Anthropic launches Claude Sheets to challenge Excel", "", [("Anthropic", "Claude Sheets")]),
    ("Google Unveils Gemini Minis, AI Co-Workers for Teams", "", [("Google", "Gemini Minis")]),
])
def test_tool_launches(title, domain, expected):
    assert tools(title, domain) == expected


@pytest.mark.parametrize("title, domain", [
    ("Introducing Skydive", "techcrunch.com"),          # "Introducing" counts only on the lab's own site
    ("Introducing GPT-6.3 Astra", "openai.com"),        # a versioned model, not a tool
    ("OpenAI may launch Skydive soon", ""),             # rumour
    ("OpenAI to Provide Launch Funding for 14 New Axios Local Markets", ""),
    ("Watch Nvidia Hearing Adds Fuel to Fire for China Hawks", ""),
    ("Alphabet's Google Adds Anthropic, OpenAI Models to Gemini Enterprise", ""),
])
def test_not_tool_launches(title, domain):
    assert tools(title, domain) == []


def test_typographic_hyphens():
    # openai.com writes "GPT‑6.3" with a non-breaking hyphen.
    assert names("Introducing GPT‑6.3 Astra") == [("OpenAI", "GPT-6.3 Astra")]
    assert tools("Introducing GPT‑6.3 Astra", "openai.com") == []
