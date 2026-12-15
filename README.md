# Newsletter

A calm, local-first AI briefing. It reads AI news from dozens of sources, groups coverage of the same event into stories, ties related stories into storylines, and shows only the few that matter, each one a doorway into the stories most closely related to it.

All summarizing is done by an open model running through [Ollama](https://ollama.com): on your machine, or on the GitHub runner in the scheduled workflow. No API keys.

## Pipeline

| Step | What it does |
| --- | --- |
| `ingest` | Fetches every source (RSS/Atom, Google News searches, Hacker News, Hugging Face daily papers). Aggregated items are credited to the real outlet, and each item's outbound links are recorded. |
| `cluster` | Embeds headlines locally and groups items about the same event into a story (average-linkage, so vague "AI" headlines don't snowball). A story only takes articles from its first 36 hours; later coverage starts a new story, so new developments aren't buried under an old headline. |
| `triage` | A one-pass decision model ([Decider](https://github.com/Mapika/decider) 4B, via llama.cpp) reads every story once and answers all its questions from that single read (about a second per story on an M2): noise filters (deal? stock tip? press release?), signal (concrete news from a major player? would an AI engineer learn something?), and where it belongs (layer, kind, field, core AI vs adjacent, confirmed/claimed/rumor). Only stories that pass, or that are widely covered, go further. |
| `enrich` | The writing model writes up the stories that passed triage: a 2–6 word essence, a headline and one sentence with the cause. |
| `models` | Tracks model releases lab by lab, without a language model: for each lab (OpenAI, Anthropic, Google, xAI, Meta, Mistral, DeepSeek, Qwen, Kimi, Zhipu, MiniMax, NVIDIA, Microsoft) it searches launch news and keeps headlines where the lab itself launches a versioned model from one of its families ("Anthropic releases Claude Fable 5.2"). Rumours, previews, products built on a model and comparisons are skipped. Every launch is kept for good. Also snapshots Hugging Face trending (minus quantized re-uploads). Adds models.dev's catalog (the data behind pi.dev/models): every model on the labs' own APIs with release date, open weights, price and context, which fills in API releases the news missed. |
| `repos` | Searches GitHub for the most-starred repositories tagged with AI topics (llm, ai-agents, generative-ai, machine-learning, mcp, artificial-intelligence): new ones from the last 30 days and all-time. Records each repo's star count once a day, so the page can show which ones gained the most over the past week. |
| `videos` | Reads the public YouTube feeds of about 30 AI channels (no API key) and embeds each new video like an article. Channels that articles from several of our sources link to are added automatically. |
| `products` | Tracks new tech products from any company, AI or not, without a language model. Makers' own launches come from Product Hunt and Show HN (with points and comments). Launch headlines come from tech news sites (TechCrunch, The Verge, Engadget, Ars Technica, Wired, 9to5Mac, 9to5Google): a headline counts when it says someone launched, unveiled or released something, and not when it's a review, deal, beta, rumour or recap. Headlines are embedded so coverage of the same launch from several sites merges into one. |
| `umbrella` | Ties related stories into storylines (embeddings propose, the model confirms it's the same saga and says whether the story adds something new or repeats it) and writes one umbrella explanation per storyline. |
| `grades` | Grades every outlet on two axes from its last 30 days: **fast** (often first on stories others pick up) and **deep** (source type, plus how many other outlets cite it). Runs probation for discovered sources. |
| `discover` | Sites that several sources keep citing become candidates: their feed is found automatically, the model checks they're about AI, and they start on probation. |
| `render` | Writes `output/index.html` with five pages, plus `output/latest.json`: the top five stories on the front page (headline, essence, time, link) for other sites to show. **News** reads like a newsletter: every story from the last three days on one page, grouped by day with the biggest first, each with its headline, what happened and why, the latest development, and the best source. Open a story to see everything nested inside it without leaving the page: YouTube explainers that play right there, how it unfolded, its angles and all its coverage, and related stories (which jump to and open that story). Filter by part of the stack, or show only what's new since your last visit; stories you've opened are dimmed. A band at the top lists the week's model releases and leads to the Models page. **Launches**: new products from companies big and small, as In the news (grouped by day, with the other outlets that covered each launch), Product Hunt, and Show HN (most points first). **Models**: one row per lab with its current models as dated cards, newest on the left; a model drops off once the same family ships a higher version (GPT-6 Cyber after GPT-6.2). Opening a lab shows its whole history as a timeline. Labs with the latest launch come first, or in your own order: Arrange providers opens a list you can drag, or clear and tap labs in the order you want (saved in your browser). Each release links to the lab's own post when there is one, and releases you haven't seen yet are marked NEW (the Models tab shows how many). Hugging Face trending sits folded underneath. **Repos**: popular AI repositories on GitHub, as New this month, Gaining this week, and All-time. **Videos**: explainers matched to the storylines they explain (also shown under Watch inside each story), then what AI creators are posting, most watched first, and the labs' own channels. |

## Run locally

```sh
ollama pull nomic-embed-text
ollama pull qwen2.5:7b
python3 -m venv .venv
.venv/bin/pip install -r requirements.txt
.venv/bin/python -m newsletter          # all steps, or one: ingest | cluster | triage | enrich | umbrella | models | repos | videos | products | grades | discover | render
open output/index.html
```

Settings (models, windows, thresholds, stack layers, source priors) live in `newsletter/config.py`; seed sources in `newsletter/sources.json`.

## Schedule

`.github/workflows/brief.yml` runs back to back: each run, with a 45-minute budget for the model steps, starts the next when it finishes (GitHub fires scheduled runs only every several hours, so an hourly schedule just restarts the chain if it breaks). Work left over waits for the next run. Each run restores the database from the `data` branch, runs the pipeline with Ollama on the runner, saves the database back (vacuumed and zstd-compressed to stay under GitHub's 100 MB file limit, dropping old articles first if it ever gets close; always a single commit), and publishes the page to GitHub Pages. A merge to `main` that touches the code also republishes the page within a couple of minutes, rendered from the saved database without running the models.
