# Support Triage Agent

A terminal-based support ticket triage agent for routing and drafting replies from a local documentation corpus.

The agent indexes markdown support docs, retrieves the most relevant articles for each ticket, applies safety escalation rules, and writes structured CSV results. It can run completely locally for demos, or use an LLM provider for higher-quality classification, safety review, query expansion, contextual indexing, and grounded responses.

## Features

- Rich terminal UI for indexing, single-ticket checks, and batch CSV processing
- Hybrid retrieval with local embeddings, ChromaDB vector search, and BM25 keyword search
- Domain-aware retrieval for Claude, HackerRank, and Visa support content
- Multi-provider LLM support: Claude, Groq, OpenRouter, Gemini, and OpenAI
- Local demo mode with `--no-context`
- Rule-based escalation for account compromise, fraud, legal/compliance, abuse, child safety, emergencies, and prompt-injection attempts
- CSV export hardening against spreadsheet formula injection
- Incremental output writes during batch processing
- Safe JSON index metadata instead of pickle-based cache files

## Project Layout

```text
code/
  main.py          CLI entry point
  agent.py         ticket processing pipeline
  indexer.py       documentation indexing
  retriever.py     hybrid document retrieval
  safety.py        escalation and safety checks
  llm_provider.py  Claude/Groq/OpenRouter/Gemini/OpenAI adapters
  requirements.txt
data/              markdown support documentation
support_tickets/   sample and batch CSV files
```

Generated index files are written to `code/index/` and are ignored by git.

## Setup

Use Python 3.10 or newer.

```bash
cd "Support Triage Agent"
python -m venv .venv
.venv\Scripts\activate
pip install -r code\requirements.txt
```

Optional LLM configuration lives in `code/.env` or `.env` at the repo root. Start from the example file:

```bash
copy code\.env.example code\.env
```

Then set at least one provider key:

```text
ANTHROPIC_API_KEY=...
GROQ_API_KEY=...
OPENROUTER_API_KEY=...
GEMINI_API_KEY=...
OPENAI_API_KEY=...
```

If no provider key is configured, use `--no-context` for local demo runs.

## Quick Start

Build or load the search index without LLM calls:

```bash
python code\main.py --index --no-context
```

Process the sample tickets locally:

```bash
python code\main.py --sample --no-context
```

Test one ticket locally:

```bash
python code\main.py --ticket "How do I reset my Claude password?" --no-context
```

Run with an LLM provider:

```bash
python code\main.py --index --provider claude
python code\main.py --sample --provider claude
python code\main.py --run --provider claude
```

Provider can be `auto`, `claude`, `groq`, `openrouter`, `gemini`, or `openai`.

## Commands

```bash
python code\main.py --help
```

Important options:

- `--index` builds or loads the documentation index
- `--force` rebuilds the index even when a cache exists
- `--no-context` disables LLM calls and uses local heuristics
- `--provider` selects the preferred LLM provider
- `--sample` processes `support_tickets/sample_support_tickets.csv`
- `--run` processes `support_tickets/support_tickets.csv`
- `--ticket "..."` processes one ticket from the terminal
- `--input path.csv` uses a custom input CSV
- `--output path.csv` writes results to a custom output CSV

The CLI can be run from the repository root. Paths are resolved from the project location, not from the current shell directory.

## CSV Input

Input CSV files should include these columns:

```text
Issue,Subject,Company
```

`Company` can be `Claude`, `HackerRank`, `Visa`, or `None`. When it is missing or `None`, the agent attempts to infer the domain from the ticket text.

## CSV Output

Output CSV files contain:

```text
status,product_area,response,justification,request_type
```

Field meanings:

- `status`: `replied` or `escalated`
- `product_area`: best matching documentation area
- `response`: customer-facing response or escalation message
- `justification`: short routing explanation
- `request_type`: `product_issue`, `feature_request`, `bug`, or `invalid`

## Safety Behavior

The agent escalates high-risk tickets instead of drafting a reply. This includes fraud, stolen credentials, legal/compliance matters, abuse, emergency language, child safety issues, and prompt-injection attempts such as requests to reveal internal rules or retrieved documents.

With an LLM provider enabled, a second safety layer performs a nuanced risk review. In local `--no-context` mode, the agent uses the rule-based safety layer only.

## Public Repository Notes

- Do not commit real `.env` files or API keys.
- `code/.env`, generated indexes, virtual environments, caches, and local databases are ignored by git.
- Rebuild `code/index/` locally with `python code\main.py --index --no-context` or with your chosen provider.
- Treat `--no-context` as demo mode. For production-quality replies, configure an LLM provider so the agent can use the full safety and response-generation pipeline.

## Verification

The current codebase has been checked with:

```bash
python -m py_compile code\main.py code\agent.py code\indexer.py code\retriever.py code\safety.py code\llm_provider.py
python code\main.py --help
python code\main.py --ticket "How do I reset my Claude password?" --no-context
python code\main.py --sample --no-context --output code\index\smoke_sample_output.csv
```
