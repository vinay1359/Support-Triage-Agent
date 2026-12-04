# Support Triage Agent

A Python CLI that retrieves support documentation, drafts replies, and marks tickets for human review.

The local corpus covers Claude, HackerRank, and Visa. Hybrid retrieval combines local embeddings with BM25 keyword search. Provider mode supports Claude, Groq, OpenRouter, Gemini, and OpenAI. Local mode uses rules and document excerpts without LLM requests.

`replied` means a draft was produced. `escalated` means human review was requested in the output. The CLI does not send messages or create helpdesk assignments.

## Project layout

```text
code/
  main.py                CLI, CSV validation, atomic checkpoints
  agent.py               ticket processing and response validation
  safety.py              local and model-assisted safety screening
  llm_provider.py         provider selection and adapters
  indexer.py              document preparation and index builds
  retriever.py            hybrid retrieval
  index_store.py          generation manifests and integrity validation
  runtime_assets.py       local model and tokenizer resources
  provision_assets.py     explicit asset setup
  lock_dependencies.py    installed dependency validation and locking
  requirements.txt       pinned direct dependency baseline
tests/                   offline regression tests
data/                    Markdown support corpus
support_tickets/         example inputs and saved outputs
```

Generated indexes and local configuration are ignored by Git.

## Installation

The direct dependency baseline targets Windows with Python 3.13. Use an isolated environment:

```powershell
python -m venv .venv
.\.venv\Scripts\python -m pip install -r code\requirements.txt
.\.venv\Scripts\python -m pip check
.\.venv\Scripts\python code\lock_dependencies.py --check
```

After validation, record exact transitive versions:

```powershell
.\.venv\Scripts\python code\lock_dependencies.py
```

The lock generator rejects missing dependencies, incompatible versions, and unsupported Python requirements before replacing `code/requirements.lock`. The generated lock targets that environment and does not include wheel hashes.

The current checkout has pinned direct requirements and a lock-generation command. A validated transitive lock is not included because the inspected machine has protobuf 4.25.9, while its Chroma/OpenTelemetry dependency requires protobuf 5 or 6. The global environment was not modified.

### Provision local assets

Model and tokenizer assets are separate from Python packages. Inspect the explicit setup command:

```powershell
.\.venv\Scripts\python code\provision_assets.py --help
```

Run `python code\provision_assets.py --download` separately on a connected setup machine to provision assets. This is the only asset-download command.

Ordinary imports, help, indexing, and retrieval do not download assets. Runtime loading uses local files only. Provision the required resources before indexing; missing assets produce setup instructions.

The default embedding model is `sentence-transformers/all-MiniLM-L6-v2`, pinned to revision `1110a243fdf4706b3f48f1d95db1a4f5529b4d41`. `SUPPORT_EMBEDDING_MODEL` and `SUPPORT_EMBEDDING_REVISION` can select another model with an explicit immutable revision. NLTK requires the English `punkt_tab` resources.

### Configure a provider

Copy `code/.env.example` to `code/.env`, then fill only the keys you use:

```powershell
Copy-Item code\.env.example code\.env
```

Model names are configurable through the corresponding `*_MODEL` variables. Credentials are never part of index fingerprints.

An explicit `--provider` selection is binding. If that provider cannot initialize, the command fails rather than sending data to another provider. `--provider auto` selects a configured provider in the documented order: Claude, Groq, OpenRouter, Gemini, then OpenAI.

Gemini, Groq, and OpenRouter use the OpenAI-compatible client with their own vendor endpoints. No legacy Gemini SDK is required.

## Commands

Run commands from the repository root using the environment's Python:

```powershell
python code\main.py --help
python code\main.py --index --no-context
python code\main.py --sample --no-context --output results.csv
python code\main.py --ticket "How do I reset my Claude password?" --no-context
python code\main.py --run --provider claude --output results.csv
```

Use one operation per command. `--force` requests a fresh index generation. Default data paths are relative to the project; custom relative input and output paths are relative to the current shell directory.

`--no-context` disables LLM requests, not document retrieval. It can use an existing contextual index without making new model requests.

## CSV contract

Input requires an `Issue` column. `Subject` and `Company` are optional. Extra columns are accepted and do not affect generation.

```csv
Issue,Subject,Company
"How do I change a setting?","Settings question","HackerRank"
```

Supported company names are `Claude`, `HackerRank`, and `Visa`. An empty company or `None` allows inference from explicit product names. Conflicting products request human review rather than selecting an arbitrary domain.

Imports preserve literal text such as `NA`. Missing or duplicate headers, malformed rows, and empty or header-only files fail before model initialization and leave existing output unchanged. A blank issue and subject produce an `escalated` / `invalid` row locally.

Output preserves these columns:

```text
status,product_area,response,justification,request_type
```

- `status` is `replied` or `escalated`.
- `request_type` is `product_issue`, `feature_request`, `bug`, or `invalid`.
- All five fields contain nonblank strings.
- Model output is validated before use. Invalid responses receive a bounded retry, then a complete escalation result.

Input and output cannot refer to the same file, including filesystem aliases. Checkpoints replace the selected output atomically every ten tickets and on completion. Failed serialization or replacement preserves the last successful checkpoint. A distinct existing output is still replaced intentionally. Close it in Excel before processing.

Formula-like exported text is prefixed with an apostrophe. Output rows correspond to input order. Checkpoints do not add restart/resume support.

## Index consistency

Each build creates a separate generation containing vectors, keyword data, and metadata. The builder validates the artifacts before atomically selecting the new generation. Readers stay on the generation they opened.

Source and configuration fingerprints detect changed documents and incompatible build settings. Indexing rebuilds when required; retrieval rejects stale indexes with a rebuild instruction. Context-building provenance is separate from the provider selected for ticket processing.

Legacy flat indexes require a rebuild. Existing generations and legacy files are retained rather than deleted. If a recorded corpus location is moved or becomes unavailable, rebuild against the intended location.

## Safety and data handling

- Local rules run before model-assisted safety screening.
- Safety JSON requires a genuine Boolean decision, a nonblank explanation, and a recognized risk level. Invalid decisions escalate.
- Escalation uses local classification and stops further provider requests.
- Raw company values never become system instructions.
- Explicit product routing excludes documents from other products.

A model-assisted safety check already sends the ticket to the selected provider. Ordinary provider-mode processing can also send ticket text and retrieved evidence. Contextual indexing sends document material. Choose provider mode according to your data policy; local mode avoids those LLM requests.

Keep human approval for customer-facing drafts. Schema validation checks structure, not the factual correctness of generated text.

## Verification

Run the offline regression suite:

```powershell
python -B -m unittest discover -s tests -v
```

Tests use synthetic fixtures, provider stubs, and temporary files. They cover validation, provider selection, disclosure after escalation, routing, safe CSV writes, index activation, cache freshness, and resource loading.

The hardening run passed 81 offline tests. Real SDK request serialization is checked through in-memory HTTP transports, without contacting providers.

With the required assets already cached, run the real local integration check:

```powershell
python -B tests\local_integration.py
```

This check blocks network sockets, uses a synthetic corpus in a temporary workspace, and exercises the real embedding model, Chroma, retrieval, ticket processing, CSV output, and generation replacement.

Live provider compatibility, current model availability, and generated-answer quality require separate credentialed evaluation. Saved example CSVs are examples, not current test results.

## Repository hygiene

Do not commit `.env`, credentials, real customer tickets, generated indexes, or local databases. Support articles under `data/` are application inputs and are not rewritten as part of code hardening.
