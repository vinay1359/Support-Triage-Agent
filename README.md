# Support Ticket Agent

This project triages support tickets using the documentation in this workspace. It can run with an LLM for richer context, or in local-only mode with no API keys.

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
- `code/llm_provider.py` - provider selection for Claude, OpenAI, or Gemini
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
- `OPENAI_API_KEY`
- `GEMINI_API_KEY`

If you do not want to use any API key, you can still run the project with `--no-context`.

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
python main.py --index --provider openai
python main.py --index --provider gemini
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
- `--no-context` skips LLM context generation and runs locally
- `--provider` sets the preferred provider for indexing context generation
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
- If you do not have API keys, use `--no-context` for both indexing and ticket processing
- The scripts expect to be run from the `code/` folder because they use relative paths

## Troubleshooting

- If you see an index error, run `python main.py --index` first
- If you see an API key error, add one key to `code/.env` or use `--no-context`
- If the environment is missing packages, run `pip install -r requirements.txt` again from `code/`