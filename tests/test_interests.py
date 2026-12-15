"""Which section of the front page a story lands in."""

import pytest

from newsletter.interests import PRIORITY, boost, classify, is_noise


def section(title, **kw):
    return classify(title, **kw)[0]


@pytest.mark.parametrize("title, expected", [
    # Models: releases, point releases, availability.
    ("GPT-6.3 Astra", "models"),
    ("OpenAI routes some Codex users to GPT 6.3 Astra", "models"),
    ("OpenAI launches GPT-6.3 Astra with Persistent mode", "models"),
    ("Google rolls out Gemini 4 Hydrogen to all users", "models"),
    # Tools: named launches, dev tools, features.
    ("OpenAI launches Skydive, a new way to control your Mac", "tools"),
    ("LangChain Launches LangSmith Managed Agents for Persistent AI Agents", "tools"),
    ("Perplexity Adds Multiplayer Collaboration to AI Teammates", "tools"),
    # Discoveries: research and breakthroughs.
    ("LLM learns to tune neural network weights", "discoveries"),
    ("Claude and Levent Alpöge Prove the Riemann Hypothesis", "discoveries"),
    ("Google DeepMind AlphaProof solves IMO problems", "discoveries"),
    # Morning read: chips and industry turmoil, security and cryptography, policy, big money.
    ("RSA-2048 broken", "morning"),
    ("Tech giants push post-quantum cryptography", "morning"),
    ("Nvidia Rehires Huang in Stunning Reversal After Trump Push", "morning"),
    ("Nvidia unveils Rubin Ultra chips", "morning"),
    ("EU passes AI Act amendments", "morning"),
    ("OpenAI raises $40 billion at $900 billion valuation", "morning"),
    # Side stories: courts, crime, deals, people, stock talk, small funding rounds.
    ("DOJ Indicts Shuwei Shao in Nvidia Smuggling Case", "side"),
    ("Nvidia Stock Price Projections", "side"),
    ("LogicMonitor Buys Openlayer", "side"),
    ("Xage Security Raises $65M Equity Financing", "side"),
    ("Former OpenAI researcher sues company over firing", "side"),
])
def test_sections(title, expected):
    assert section(title) == expected


def test_lab_post_is_a_tool():
    assert classify("Introducing Skydive", domains=("openai.com",)) == ("tools", True)
    assert section("Introducing Skydive", domains=("techcrunch.com",)) != "models"


def test_model_named_in_coverage_wins():
    # A vague headline, but its coverage names the release.
    assert section("OpenAI's big Friday", others=("OpenAI releases GPT-6.3 Astra",)) == "models"


def test_triage_answers_fill_in():
    assert section("Something happened at a startup", kind="research") == "discoveries"
    assert section("Something happened at a startup", kind="legal") == "side"
    assert section("Something happened at a startup", kind="release", layer="models") == "models"
    assert section("Something happened at a startup", kind="release", layer="apps") == "tools"
    assert section("Something happened at a startup", kind="policy") == "morning"


def test_papers_feed_is_discoveries():
    assert classify("Sparse attention at scale", papers=True) == ("discoveries", True)


def test_priority_order():
    assert PRIORITY == ("models", "tools", "discoveries")


def test_noise():
    assert is_noise("Save $2,000 on this sick Corsair RTX 5090 prebuilt")
    assert is_noise("Corsair's Xeneon Edge is $50 off in all colors")
    assert not is_noise("Nvidia closes $5 billion deal with Intel")


def test_queue_boost():
    assert boost(["Meet Skydive"], ["openai.com"])
    assert boost(["OpenAI routes some Codex users to GPT 6.3 Astra"], ["testingcatalog.com"])
    assert not boost(["DOJ Indicts Shuwei Shao in Nvidia Smuggling Case"], ["reuters.com"])
