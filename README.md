# Support Ticket Agent

This project triages support tickets using the documentation in this workspace. It can run with Claude, Groq, OpenRouter, Gemini, OpenAI, or in local-only mode with no API keys.

## Current Status

Last updated: May 22, 2026

Implemented:

- Multi-provider LLM support: Claude, Groq, OpenRouter, Gemini, and OpenAI
- Local/demo mode with `--no-context`
- Hybrid document retrieval using vector search and BM25
- Domain filtering for Claude, HackerRank, and Visa documentation
- Rule-based safety checks for fraud, legal, abuse, account compromise, child safety, and emergencies
- LLM-based safety review using the configured provider
- Safe index cache storage with JSON files instead of pickle
- CSV output hardening against spreadsheet formula injection
- Batch ticket processing from CSV
- Single-ticket CLI testing
- Provider selection with `--provider claude`, `--provider groq`, `--provider openrouter`, `--provider gemini`, `--provider openai`, or `--provider auto`
- Provider model overrides through environment variables

Still to build for production:

- Automated tests for safety, retrieval, provider selection, and CSV export hardening
- Answer-quality evaluation set with expected classifications and responses
- Confidence scores for retrieval and generated responses
- Citations in every response
- Human review queue for escalated or low-confidence tickets
- Audit logs for ticket id, decision, retrieved sources, provider used, and escalation reason
- PII redaction before sending prompts to external LLM providers
- Human feedback loop for improving future responses
- Review dashboard for escalations, citations, safety reasons, and pending tickets

## What It Does

- Builds a searchable index from the markdown files under `data/`
- Reads tickets from the CSV files in `support_tickets/`
- Uses safety checks to decide whether a ticket should be answered or escalated
- Retrieves relevant documentation with hybrid search
- Generates a grounded response when an LLM is available

## Project Layout

- `code/main.py` - command-line entry point
- `code/agent.py` - ticket processing logic
- `code/indexer.py` - builds the document index
- `code/retriever.py` - hybrid search over the index
- `code/safety.py` - safety and escalation checks
- `code/llm_provider.py` - provider selection for Claude, Groq, OpenRouter, Gemini, or OpenAI
- `data/` - source documentation
- `support_tickets/` - input and output CSV files
- `code/index/` - generated index files

## Setup

Open a terminal in the repository root, then run:

```bash
cd code
pip install -r requirements.txt
```

Create a `.env` file in the `code/` folder if you want to use an LLM. You can copy `code/.env.example` and fill in at least one API key:

- `ANTHROPIC_API_KEY`
- `GROQ_API_KEY`
- `OPENROUTER_API_KEY`
- `OPENAI_API_KEY`
- `GEMINI_API_KEY`

If you do not want to use any API key, you can still run the project with `--no-context` for local/demo testing. For production-style automated replies, configure at least one LLM provider key because the second safety layer uses the configured LLM provider.

## How To Run

Run all commands from the `code/` folder unless you pass full paths.

### Build the index

```bash
python main.py --index
```

Build the index without any API calls:

```bash
python main.py --index --no-context
```

If you want to force a rebuild instead of using the cached index:

```bash
python main.py --index --force
```

You can also choose a preferred provider for context generation:

```bash
python main.py --index --provider claude
python main.py --index --provider groq
python main.py --index --provider openrouter
python main.py --index --provider openai
python main.py --index --provider gemini
```

You can use the same provider flag when processing tickets:

```bash
python main.py --sample --provider groq
python main.py --run --provider openrouter
python main.py --ticket "How do I reset my password?" --provider gemini
```

### Process sample tickets

```bash
python main.py --sample
```

Local-only mode:

```bash
python main.py --sample --no-context
```

Output is written to `support_tickets/sample_output.csv`.

### Process all tickets

```bash
python main.py --run
```

Local-only mode:

```bash
python main.py --run --no-context
```

Output is written to `support_tickets/output.csv`.

### Test one ticket

```bash
python main.py --ticket "How do I reset my password?"
```

Local-only mode:

```bash
python main.py --ticket "How do I reset my password?" --no-context
```

## Command Options

- `--index` builds or rebuilds the search index
- `--force` rebuilds the index even if cached files exist
- `--no-context` skips LLM context generation and is best treated as local/demo mode
- `--provider` sets the preferred provider for indexing context generation and ticket responses: `claude`, `groq`, `openrouter`, `gemini`, `openai`, or `auto`
- `--run` processes `support_tickets/support_tickets.csv`
- `--sample` processes `support_tickets/sample_support_tickets.csv`
- `--ticket` processes one ticket from the command line
- `--input` sets a custom input CSV path
- `--output` sets a custom output CSV path

## Output

The agent writes a CSV with these columns:

- `status` - `replied` or `escalated`
- `product_area` - the most relevant support area found in the docs
- `response` - the user-facing response
- `justification` - short explanation of the routing decision
- `request_type` - `product_issue`, `feature_request`, `bug`, or `invalid`

## Notes

- The index is cached in `code/index/` after the first build
- If you change the documents or want a fresh index, use `--force`
- If the index loads from cache, no LLM context generation runs during that command. Use `python main.py --index --force --provider groq` or another provider to regenerate LLM contextual prefixes
- If you do not have API keys, use `--no-context` for local/demo indexing and ticket processing
- The scripts expect to be run from the `code/` folder because they use relative paths
- Cached index metadata is stored as JSON, not pickle. If you have an older `code/index/` cache, rebuild it with `python main.py --index --force`
- Output CSV values are sanitized before export so spreadsheet apps do not treat generated text as formulas
- Provider models can be overridden with `ANTHROPIC_MODEL`, `GROQ_MODEL`, `OPENROUTER_MODEL`, `GEMINI_MODEL`, or `OPENAI_MODEL`

## Troubleshooting

- If you see an index error, run `python main.py --index` first
- If you see an API key error, add one key to `code/.env` or use `--no-context`
- If the environment is missing packages, run `pip install -r requirements.txt` again from `code/`

## Security Notes

- Do not commit real API keys. Keep secrets only in `code/.env`
- Do not share or trust generated index files from unknown sources
- If the configured LLM safety check is unavailable, the agent escalates to human review instead of silently continuing
- Treat `--no-context` as local/demo mode. It is useful for testing, but production workflows should keep safety review enabled

## Production Roadmap For Developers

These items are not implemented yet and should be built next:

- Safety tests: add unit tests for fraud, legal, account security, abuse, off-topic, and normal product tickets
- Answer quality evaluation: create a test set with expected classifications, escalation decisions, and grounded replies
- Confidence scores: include retrieval confidence and response confidence in every output row
- Citations: include the source document path or article used for every generated response
- Human review queue: route escalated and low-confidence tickets into a clear review workflow
- Audit logs: record ticket id, decision, retrieved sources, provider used, and escalation reason
- PII redaction: detect and mask sensitive customer data before sending prompts to external LLM providers
- Agent feedback loop: let human reviewers mark answers as correct, wrong, or needs improvement, then use that data for evaluation
- Review dashboard: build a small UI to inspect tickets, model responses, citations, safety reasons, and pending escalations
