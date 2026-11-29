# Support Triage Agent

A terminal-based support ticket triage agent for routing and drafting replies from a local documentation corpus.

The agent indexes Markdown support docs, retrieves candidate articles for each ticket, applies safety escalation rules, and writes structured CSV results. It can use local rules and excerpts for demos, or an LLM provider for classification, safety review, query expansion, contextual indexing, and draft responses.

## Learning guides

- [Project explained](PROJECT_EXPLAINED.md): beginner-friendly concepts, architecture diagrams, processing examples, technology choices, alternatives, and known risks.
- [Interview questions and answers](INTERVIEW_QUESTIONS_AND_ANSWERS.md): project-specific practice for early-career, experienced, and senior interviews.

The combined `PROJECT_DEEP_DIVE_AND_INTERVIEW_GUIDE.md` has been replaced by these two guides.

## Review status

The 29 November 2026 review inspected source and repository files only. No tests, application runs, API calls, dependency installs, or online version checks were performed.

Known issues include incomplete model-output validation, non-atomic CSV writes and index rebuilds, stale-cache detection, and missing CSV schema validation. See the [prioritized review](PROJECT_EXPLAINED.md#14-security-and-reliability-review) before using real customer data.

`replied` means a draft was produced. `escalated` means a status was assigned. The application does not send messages or create a real helpdesk handoff.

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

Remove unused key assignments or leave them empty. Nonempty example placeholders can be mistaken for configured providers. Verify that your selected model is supported before use.

If no provider key is configured, use `--no-context` for local demo runs.

This disables LLM calls, not all possible network activity. First use can download embedding-model files or NLTK tokenizer data.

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
python code\main.py --index --force --provider claude
python code\main.py --sample --provider claude
python code\main.py --run --provider claude
```

`--force` rebuilds instead of reusing the cache. It is needed to replace a local raw index with contextual indexing. Back up a valuable index first; the current rebuild is not crash-safe and contextual generation can incur API costs.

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

The CLI can be run from the repository root. Default paths are based on the project location. Custom relative `--input` and `--output` paths are based on the current shell directory.

Use one operation flag per command. Use a separate output path and keep a backup of existing CSV data. The current exporter can overwrite a selected file.

## CSV Input

Input CSV files should include these columns. The current importer does not reject missing columns:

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

The agent screens for high-risk tickets and can label them for escalation instead of drafting a reply. Its patterns cover fraud, stolen credentials, legal/compliance matters, abuse, emergency language, child safety issues, and some prompt-injection phrases. Pattern matching and model review can miss risks or flag harmless text.

With an LLM provider enabled, a second safety layer performs a nuanced risk review. In local `--no-context` mode, the agent uses the rule-based safety layer only.

Escalated tickets can still be sent to the provider for classification. Safety JSON validation currently has a missing-field approval gap. Do not treat these checks as a security guarantee.

## Public Repository Notes

- Do not commit real `.env` files or API keys.
- `code/.env`, generated indexes, virtual environments, caches, and local databases are ignored by git.
- Rebuild `code/index/` locally with `python code\main.py --index --force --no-context`, or use `--force --provider` with your chosen provider. Without `--force`, an existing cache can be reused even after document or mode changes.
- Treat `--no-context` as demo mode. Configuring an LLM provider alone does not establish production readiness.
- Minimum-only dependency versions are not a verified lockfile. Current package advisories, SDK compatibility, and model availability remain unchecked.

## Verification still required

No checks below were run during the latest review, as requested. Historical CSV outputs are not proof that the current source works.

When testing is authorized, start with offline checks and reviewed fixtures for safety JSON, reply schemas, CSV inputs, domain routing, and safe writes. Then verify provider compatibility and evaluate retrieval and draft quality. Example commands for a later verification session are:

```bash
python -m py_compile code\main.py code\agent.py code\indexer.py code\retriever.py code\safety.py code\llm_provider.py
python code\main.py --help
python code\main.py --ticket "How do I reset my Claude password?" --no-context
python code\main.py --sample --no-context --output code\index\smoke_sample_output.csv
```
