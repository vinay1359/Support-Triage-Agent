# Support Triage Agent interview questions and answers

Read [Support Triage Agent explained](PROJECT_EXPLAINED.md) first. That guide defines the technical terms used here.

These answers describe the inspected source as of 29 November 2026. They do not claim that tests, provider calls, security exploits, performance measurements, or dependency upgrades were performed.

Use the answers to understand the decisions, not as lines to memorize. Questions can lead to follow-ups. Senior interviewers usually care more about your reasoning and evidence than your vocabulary.

## Contents

- [Project introduction and ownership](#project-introduction-and-ownership)
- [Architecture and code](#architecture-and-code)
- [RAG, indexing, and retrieval](#rag-indexing-and-retrieval)
- [LLMs, providers, and output contracts](#llms-providers-and-output-contracts)
- [Safety, security, and privacy](#safety-security-and-privacy)
- [Data handling and reliability](#data-handling-and-reliability)
- [Evaluation and debugging](#evaluation-and-debugging)
- [Senior design and scaling questions](#senior-design-and-scaling-questions)
- [Behavioral questions and honest project claims](#behavioral-questions-and-honest-project-claims)
- [Revision and practice](#revision-and-practice)

## Project introduction and ownership

### 1. Tell me about this project.

It is a Python CLI that helps sort support tickets and draft replies. It searches saved help documents for Claude, HackerRank, and Visa. It uses safety screening and hybrid retrieval, then returns a draft or an escalation label.

It does not send the response or create a real support assignment.

### 2. What problem does it solve?

Support workers repeatedly read similar questions and search the same articles. This tool automates part of that first-pass work. A person still needs to review sensitive tickets and approve customer-facing answers.

### 3. Who is the intended user?

The current version fits one operator processing a ticket or a local CSV batch. It is not a public web service or a complete support platform.

### 4. What does "triage" mean here?

Triage means deciding how a ticket should be handled. The program identifies a product area, classifies the request, and decides between `replied` and `escalated`.

### 5. What is the business value?

The expected value is less repeated document search and more consistent first drafts. I would verify that with reviewed tickets, handling time, groundedness, and human acceptance rates. I do not have measured savings to claim.

### 6. What are the main features?

Single-ticket input, CSV processing, hybrid document search, domain-aware filtering, safety screening, provider adapters, and local demo mode. The batch output has five consistent field names.

The feature list describes code paths, not proof that every environment or model works.

### 7. Why call this an agent?

It coordinates several steps around a ticket. More precisely, it is a fixed RAG pipeline. It does not autonomously choose arbitrary tools or take actions in customer accounts.

### 8. What is the difference between `replied` and "message sent"?

`replied` is a result label for a generated draft. There is no sending integration. I would not claim that customers received a response.

### 9. What is the difference between escalation and a real handoff?

This code writes `escalated` and a message. A real handoff would create or update a helpdesk task, assign an owner, and track completion. That integration is not present.

### 10. What would you change first?

I would fix strict safety-decision and reply-schema validation. Then I would protect CSV writes and index rebuilds from data loss. These changes matter before adding more providers or a web interface.

## Architecture and code

### 11. Walk me through the architecture.

There are two flows. `indexer.py` prepares searchable documents. For tickets, `main.py` handles input, `agent.py` orchestrates the steps, `safety.py` screens risk, and `retriever.py` finds evidence.

`llm_provider.py` supplies a shared interface to external models.

### 12. Walk me through one ticket.

The agent normalizes the company or infers a domain. It screens the ticket, retrieves up to eight final chunks, and generates a response or escalation. The caller displays the five fields or writes them to CSV.

### 13. Why separate indexing from ticket processing?

Embedding and preparing documents is reusable work. Doing it for every ticket would repeat that work. The cache lets many tickets use the same prepared corpus.

### 14. Which method is the best starting point for understanding the core logic?

`TriageAgent.process_ticket` in `code/agent.py`. It shows normalization, safety, retrieval, and response generation in order.

### 15. How is the product domain selected?

Known company names map to a supported domain. If the company is missing or unknown, regex patterns inspect the subject and issue. If no match is found, retrieval searches across domains.

### 16. What happens with an ambiguous or mixed-product ticket?

Text inference returns the first matching domain, checking HackerRank before Claude and Visa. That can choose the wrong domain. A better design would preserve ambiguity or ask for clarification rather than pretend certainty.

### 17. How is `product_area` determined?

Local mode takes the most common first path component among retrieved sources. A top-level document can yield a filename rather than a clean category.

Provider mode normally uses the model's returned `product_area`. The path-derived value is a fallback in some missing-field and error cases.

### 18. What is the output contract?

The fields are `status`, `product_area`, `response`, `justification`, and `request_type`. Status is `replied` or `escalated`. Request type is `product_issue`, `feature_request`, `bug`, or `invalid`.

### 19. Does the dataclass validate model output?

No. `TriageResult` groups values, but Python dataclasses do not enforce those field types at runtime. The application needs an explicit validator at the model boundary.

### 20. Why use a CLI rather than a web application?

A CLI fits the current operator and batch workflow without requiring hosting or a frontend. A web service becomes useful when remote users or integrations need it. It would also require authentication, authorization, safe job handling, and monitoring.

### 21. What happens if several operation flags are passed together?

The parser accepts them, but the dispatch uses `if` and `elif`. Indexing takes priority over full batch, sample batch, and single-ticket processing. I would use one operation per command and make the parser enforce that later.

### 22. Can a risky ticket be screened without a usable index?

Not through the current main agent initialization. The retriever loads before `process_ticket` runs. A missing index can stop startup before safety screening begins.

## RAG, indexing, and retrieval

### 23. What is RAG?

RAG means retrieval-augmented generation. The program first finds relevant documents, then gives them to a model to help create an answer. It does not update the model's learned weights.

### 24. Why use RAG instead of asking an LLM directly?

The answer needs product-specific support facts. Those facts can change or be missing from model training. RAG supplies current indexed evidence, but it still depends on source freshness and correct retrieval.

### 25. Is this project fine-tuning a model?

No. It uses an existing embedding model and external text models. It prepares documents and builds prompts, not a training dataset and training loop.

### 26. What is an embedding?

An embedding is a numerical representation of text. Related meanings can be close in that representation. The retriever uses those numbers to find candidate chunks.

### 27. Which embedding model is used?

`all-MiniLM-L6-v2` through Sentence Transformers. It runs locally after the model assets are available. The first load can download files.

### 28. Why split documents into chunks?

A whole article can contain several topics and be too long for useful retrieval. Chunks let search select smaller relevant pieces. The tradeoff is that a chunk can lose surrounding context.

### 29. What chunk size and overlap are used?

The target is about 400 tokens, estimated as 1,600 characters. Overlap is about 15%, or 240 characters. These are approximate character-based rules, not exact token or sentence guarantees.

### 30. Why add overlap?

An answer can cross a chunk boundary. Repeating some text helps keep related information available. Too much overlap increases storage and duplicate evidence, so it needs evaluation.

### 31. What is contextual retrieval?

An LLM writes a short description that places a chunk in the article's topic. The description is added before the chunk for indexing. This can help retrieval, but a wrong description can also mislead it.

### 32. Does the contextual prefix affect only vector search?

No. The contextual text is used for both vector indexing and BM25. It can also reach reply generation because retrieval returns that text.

### 33. Does context generation read every full article in full?

No. The provider template receives the first 8,000 document characters plus the chunk. For a chunk near the end, the prompt can miss relevant surrounding material.

### 34. Can you claim contextual retrieval reduced failures by 67% here?

No. That number appears in comments about contextual retrieval research. This repository has no project-specific measurement proving the same result.

### 35. Why use BM25 as well as vector search?

BM25 is useful for exact terms. Vector search helps with paraphrases. Combining them can cover different failures, but I would compare hybrid retrieval against each method on reviewed examples.

### 36. How are BM25 words prepared?

The code lowercases text, replaces punctuation with spaces, and splits on whitespace. It uses the same basic preparation for documents and queries.

### 37. What is reciprocal rank fusion?

RRF adds a contribution based on where a chunk appears in each ranked list. This avoids directly adding BM25 scores to vector distances, which have different meanings.

The implementation uses `1 / (position + 60)`, with zero-based positions.

### 38. Is RRF parameter-free?

Not literally. This implementation has a smoothing constant of 60 and result-count settings. Its useful property is combining ranks without calibrating raw score scales.

### 39. Is an RRF score a confidence probability?

No. It describes agreement and position across ranked lists. It does not tell us the chance that a proposed answer is correct.

### 40. How many search results are collected?

Each query asks for up to 20 vector candidates and 20 BM25 candidates. The agent asks for eight final chunks after fusion. Expansion can create the original plus two rephrased queries.

### 41. What is query expansion?

An LLM writes alternative phrasings of the ticket query. Retrieval searches those phrases too. If the expansion request or parsing fails, it uses the original query.

### 42. How are duplicates removed?

RRF merges repeated appearances of the same chunk ID. It does not merge every chunk from the same article. One article can still occupy several final positions.

### 43. Does retrieval prove the documents answer the question?

No. Search usually finds nearest or highest-ranked candidates even when none is useful. BM25 also keeps zero-score candidates. The project lacks a calibrated answerability check.

### 44. Is cosine similarity explicitly configured?

No. The Chroma collection creation does not specify a distance metric. I would not describe its distance as cosine similarity without checking the actual collection configuration and library behavior.

### 45. What would improve retrieval quality?

First create reviewed query-to-evidence examples. Then inspect failures and compare chunking, prefix generation, and ranking choices. A reranker is an option if simpler changes do not solve measured problems.

### 46. What happens after documents change?

The existing cache can still be loaded. There is no source fingerprint check. The current workflow requires an explicit rebuild, and the rebuild itself needs safer activation.

### 47. Why are app-managed index files JSON rather than pickle?

JSON represents data without the Python code-execution behavior of loading an unsafe pickle. That reduces one deserialization risk. It does not make arbitrary database files or model artifacts safe to trust.

### 48. Is MD5 a security problem in chunk IDs?

Here it creates identifiers, not password hashes or signatures. The main concerns are stable identity and collision handling, not password cracking. I would not present it as an authentication vulnerability.

## LLMs, providers, and output contracts

### 49. Which providers are supported?

The adapters cover Claude, Groq, OpenRouter, Gemini, and OpenAI. Groq and OpenRouter reuse the OpenAI-compatible client style with different base URLs.

### 50. How does automatic selection work?

It checks configured clients in the order Claude, Groq, OpenRouter, Gemini, then OpenAI. It falls back to a no-context provider when none is available.

This is configuration selection, not a live model health check.

### 51. Does the application fail over after a provider outage?

No. An unavailable preference can lead to another provider during initialization. A failed request is not automatically retried on another provider.

### 52. What does `--no-context` disable?

In the main CLI, it disables LLM calls for contextual indexing, model safety, query expansion, classification, and reply generation. Retrieval and local embeddings still run.

It does not guarantee that first-use model or tokenizer downloads are unnecessary.

### 53. Is local mode equivalent to provider mode?

No. Local mode uses regex rules, keyword heuristics, and a document excerpt template. It is useful for demonstration, but it lacks nuanced model safety review and generated synthesis.

### 54. Can local mode still contain AI-generated text?

Yes, if it loads an index built earlier with contextual prefixes. Disabling current LLM calls does not rewrite cached documents.

### 55. How many model calls does a normal ticket need?

An ordinary provider-mode path can call safety review, query expansion, and reply generation. A parsing retry adds another reply call. Escalations can call classification separately.

The count of HTTP attempts can be higher because SDKs can retry internally.

### 56. How is JSON output requested and parsed?

The prompt lists five fields and asks for JSON only. The parser removes some Markdown fences and tries to read a JSON object. If reply parsing fails, generation is retried once.

Prompting for JSON is not the same as strict structured-output enforcement.

### 57. What is wrong with the current reply validation?

It does not require correct types for all fields. If completeness validation fails, the caller repairs selected labels but can still return a success status with fallback text. A partial object can therefore create a contradictory result.

### 58. How would you fix output validation?

At the model boundary, require a JSON object with all five fields, string text values, and allowed labels. Invalid output should produce a known escalation result. I would keep the rest of the pipeline working with already validated data.

### 59. Why is temperature set to zero?

It asks providers for less sampling variation. That can help consistent formatting. It does not guarantee identical output, factual accuracy, or safety across requests and model revisions.

### 60. Does the 150-word instruction enforce the response length?

No. It is a prompt instruction. Python does not count and enforce the final words.

### 61. What is the retry strategy?

Context generation retries selected rate-limit errors up to three attempts, with waits before later attempts. Reply generation retries once when parsing fails. Other paths have different fallbacks, not one shared application retry policy.

### 62. Why can `.env.example` cause an unexpected provider choice?

It contains nonempty placeholder keys. If copied unchanged, those values can look configured and cause a higher-priority adapter to be selected. Unused key assignments should be removed or left empty.

### 63. Are all configuration variables actually used?

No. `RATE_LIMIT_DELAY` and `DEBUG` appear in the example but are not read by the application. They should not be described as functioning controls.

### 64. What is the risk of the model defaults?

The defaults are hard-coded model names that can become unavailable or outdated. Environment variables allow overrides, but current provider support and compatibility were not checked in this review.

## Safety, security, and privacy

### 65. Why use two safety layers?

Rules catch known phrases without an LLM request for the safety decision. The model layer handles more nuanced cases when rules pass. Both can make mistakes, so this is risk screening rather than a guarantee.

### 66. What triggers rule-based escalation?

Patterns cover account compromise, fraud, legal issues, abuse, child safety, emergencies, and some prompt-injection phrases. Short unclear issues can also escalate.

### 67. What does fail closed mean?

When a required check fails, the system stops automated handling and escalates. Provider unavailability and many safety errors do this. Missing safety fields are an exception in the current implementation.

### 68. Explain the missing safety-field bug.

The code uses `bool(result.get("should_escalate", False))`. A valid JSON object without the field becomes approval. The fix is to require a real boolean and escalate on malformed decisions.

### 69. Why is converting `"false"` with `bool()` wrong?

In Python, a nonempty string is true, even if its text is `"false"`. A model decision should be parsed by schema, not by general truthiness.

### 70. Does rule-based escalation stop all external data sharing?

No. The escalation builder can still ask the provider to classify the ticket. A ticket flagged as sensitive can therefore leave the machine after the safety rule matches.

### 71. Can prompt injection be fully prevented with regex?

No. Instructions can be paraphrased or hidden in retrieved documents. Patterns help catch known wording, but they do not establish a trust boundary.

The raw company field also enters the reply system prompt. I would replace that value with a canonical allowlisted product name.

### 72. Can a ticket cause shell command execution?

The inspected pipeline does not give the model a shell tool or execute model-produced commands. A destructive instruction can be suspicious text, but that is not proof of remote code execution.

### 73. What is indirect prompt injection?

An instruction appears in a retrieved document rather than directly in the ticket. If the model treats reference text as instructions, its answer can change. The corpus therefore needs trusted ingestion and review too.

### 74. Does domain filtering provide authorization?

No. It selects relevant product documents. There are no users, tenant permissions, or private-document access checks in this CLI. A future multi-tenant service would need authorization before retrieval.

### 75. What private data can reach a provider?

Ticket text, subject, company, and selected document text can be sent. Contextual indexing also sends document material. The application does not automatically redact PII.

### 76. What would you do before processing real customer tickets?

Approve a provider and data policy, minimize and redact sensitive content, limit retention, and keep human review. I would also fix the known validation and write-safety gaps before relying on automated results.

### 77. Are API keys safe because `.env` is ignored?

Ignoring `.env` reduces accidental new commits. It does not remove a key already committed to history or exposed in logs. A leaked key must be rotated, and secret storage needs its own controls.

### 78. What is spreadsheet formula injection?

Spreadsheet software can treat some cell text as a formula. The exporter prefixes an apostrophe when the first non-whitespace character is `=`, `+`, `-`, or `@`.

This is defensive export handling, not a claim of universal spreadsheet safety.

### 79. Can you certify that there are no vulnerabilities?

No. This review is source-only. It found concrete validation and data-loss risks, but did not run exploit checks, package advisory checks, or the application.

### 80. Why not report CORS or JWT bugs for this repository?

There is no implemented web API, browser session flow, or JWT authentication path in the inspected application. Security findings must match actual code and an attainable impact, not unrelated checklists.

## Data handling and reliability

### 81. What columns does batch input use?

`Issue`, `Subject`, and `Company`. Extra human response and labeling columns are ignored during generation. They are not automatically used as ground truth for evaluation.

### 82. Does batch input validate its schema?

Not fully. Missing columns get default values through row lookups. A misspelled `Issue` header can silently become an empty issue.

### 83. How does checkpoint writing work?

Every ten tickets, and at the final ticket, the application rewrites all accumulated results to the output CSV. This limits some unsaved progress, but it is not a resume mechanism or an atomic checkpoint.

### 84. What happens if the process crashes?

Work since the last completed save can be lost. A crash during a write can also damage the previously saved file because writing is direct. A rerun starts processing from the beginning.

### 85. How would you make CSV writes safer?

Reject input and output paths that refer to the same file. Write results to a temporary sibling file and atomically replace the output after a successful write.

### 86. Why is a stable ticket ID important?

The output has only five generated fields. Without an ID, callers rely on row order to reconnect results to source tickets. IDs make retries, audits, and failed-row investigation safer.

### 87. What happens with an empty batch?

A header-only file has no processing iterations. The program can still print that output was written even though no new output was created. The empty-file behavior should be explicit.

### 88. Is index rebuilding crash-safe?

No. The active Chroma collection is deleted before the replacement is complete. A failure can leave vector and keyword artifacts from different generations.

### 89. How would you make index updates safer?

Build a complete replacement in a separate generation. Validate that its files and chunk IDs agree, then activate that generation together. Keep the prior index until activation succeeds.

### 90. Are repeated batch runs idempotent?

They overwrite a results file rather than append duplicate rows, but they repeat model calls and can produce different text. They do not have stable per-ticket processing records or true resume behavior.

### 91. What is the main scaling problem in CSV export?

The program keeps all results in memory and repeatedly rewrites a growing file. Total write work grows much faster than a single streaming pass. This is more important for large batches than for a small demo.

### 92. Is the current cache validation strong?

No. It checks expected paths and a nonempty directory, not that all artifacts belong together or match current source documents. Source fingerprints and index-generation metadata would make validation meaningful.

## Evaluation and debugging

### 93. How would you evaluate retrieval?

Use tickets with reviewed supporting articles or chunks. Measure recall@k and inspect cases where correct evidence is missing. Compare vector-only, BM25-only, and hybrid baselines on the same held-out set.

### 94. How would you evaluate generated replies?

Have reviewers check whether claims are supported, relevant, complete enough, and safe. Track unsupported policy claims separately. Correct JSON alone does not make a reply good.

### 95. How would you evaluate safety?

Use reviewed risky and normal examples, including paraphrases. Measure false negatives and false positives. A high-risk missed ticket has a different cost from an unnecessary escalation.

### 96. Is escalation rate a good accuracy metric?

Not by itself. Escalating every ticket produces a 100% escalation rate but no drafting value. I would pair it with missed-risk rate, reply quality, and human handling time.

### 97. What tests would you add first?

Small offline tests for malformed safety JSON, incomplete reply JSON, domain inference, local classification, and CSV sanitization. Filesystem checks should cover input/output aliasing and interrupted replacement.

These are proposed tests. They were not run during this review.

### 98. How can you test without real API keys?

Later, when testing is authorized, inject a fake provider that returns known outputs or errors. That can exercise parsing and branch behavior offline. It does not prove live provider compatibility.

### 99. Why did you not run local tests now?

The task explicitly requested no testing. Even import or help commands can trigger tokenizer initialization, and local model loading can download assets. This review therefore stayed with source and Git inspection.

### 100. How would you debug a wrong answer?

Keep a request ID, selected domain, retrieved chunk IDs, source versions, and the result. Check routing first, then evidence selection, then the generated answer. Do not assume every wrong answer is a model problem.

Sensitive ticket content should not be copied into unrestricted logs.

### 101. What metrics would you use in operation?

Latency, provider error rates, parsing failures, escalation reasons, human acceptance, and cost per ticket. I would define the workload and measurement boundaries before comparing numbers.

### 102. What is data leakage in evaluation?

It happens when evaluation examples influence the system being graded. For example, repeatedly tuning regex on the same "test" tickets makes results look better than performance on new tickets.

### 103. What is an ablation?

It compares versions with a component removed. For this project, I could disable query expansion or contextual prefixes to see whether their extra cost improves retrieval.

### 104. What would you need before claiming a speedup?

The same workload, environment, cache state, and success criteria for both versions. I would separate indexing from query time and count actual successful work, not only elapsed time.

There is no measured speedup in this review.

## Senior design and scaling questions

### 105. How would you support many concurrent users?

Keep the ticket pipeline separate from user access and job storage. Add an authenticated service, durable work records, and workers. Give each job isolated output and use a consistent active index generation.

I would not add that infrastructure for the current one-operator demo.

### 106. How would you isolate private customer documents?

Attach tenant and permission metadata during ingestion. Enforce authorization when selecting candidates, before text reaches an LLM. A product-name filter is not sufficient.

### 107. How would you handle provider downtime?

Define timeouts, bounded retries, and a clear escalation path. If failover is allowed, every alternative provider must satisfy the data policy. Sending sensitive text to another provider without approval is not an acceptable reliability shortcut.

### 108. How would you control cost?

Count model calls and input/output tokens by stage. Compare query expansion and contextual prefixes against simpler baselines. Keep local handling for cases where it is safe and useful.

I would not assume that the cheapest model produces the cheapest correct outcome.

### 109. Would you keep five providers?

Only if the actual users need them. Multiple adapters offer choice but multiply compatibility checks and policy decisions. One approved provider can be the smaller dependable starting point.

### 110. When would you replace Chroma?

When deployment or access requirements justify it. PostgreSQL with pgvector can fit an existing database and permissions model. A managed search service can fit larger operations, at the cost of external infrastructure and expense.

### 111. When would you replace pandas?

If files become too large for memory or export rewrites become a bottleneck. Standard-library `csv` supports streaming. A durable database is more appropriate when jobs need transactions, queryable progress, and resume.

### 112. How would you keep documents fresh?

Use a reviewed ingestion process with source timestamps and content fingerprints. Build and activate a new index generation when source material changes. Keep provenance so an answer can be traced to a specific document version.

### 113. What would observability add?

It would connect one ticket's steps through structured logs, metrics, and traces. Operators could distinguish routing errors, retrieval misses, provider failures, and schema failures without guessing.

The current program mainly prints progress and summary counts.

### 114. How would you prevent duplicate work after retries?

Use a stable ticket ID and a durable processing record. Claim work atomically and store completion before acknowledging it. The current CSV loop does not provide this job-processing guarantee.

### 115. What consistency problem exists during index updates?

Vector data, BM25 documents, and metadata must describe the same chunks. Updating them separately can create a mixed generation. Atomic activation of a completed generation addresses that shared consistency requirement.

### 116. How would you improve local classification?

Start with concrete mistakes such as `score` being treated as off-topic and `support` implying a feature request. Narrow those patterns and compare them against representative examples. Avoid adding more broad keywords without evidence.

### 117. What is the biggest tradeoff in local mode?

It avoids LLM requests but gives up nuanced screening and synthesis. The result is cheaper in API usage, not automatically accurate or fully offline on a new machine.

### 118. Would fine-tuning solve hallucination?

No. Fine-tuning can influence style and task behavior, but it does not guarantee factual support or current policies. Retrieval quality, strict output checks, evidence review, and human approval still matter.

### 119. What would change for multilingual tickets?

The current keyword and safety rules are mainly English, and the embedding choice needs evaluation for the target languages. I would assess multilingual retrieval and safety coverage rather than assume English rules transfer.

### 120. What is your definition of production-ready?

A defined workload, measured quality, approved data handling, repeatable dependencies, safe persistence, monitoring, and a real operational owner. This repository has useful pipeline pieces, but source inspection alone does not establish those guarantees.

## Behavioral questions and honest project claims

### 121. What was the hardest engineering challenge?

A source-grounded answer is that retrieval, safety, and output contracts interact. Correct JSON can still contain an unsupported answer, and a safety escalation can still send data for classification.

If asked what was hardest for you personally, describe an incident you actually handled. Do not turn this example into a fabricated personal story.

### 122. Tell me about a bug you identified.

One concrete bug is missing safety-field validation. An object without `should_escalate` defaults to approval. I can explain the code path and smallest fix, but I would distinguish a source finding from a regression test that has not been run.

### 123. What would you do differently if starting again?

Define the result schema and safety decision schema first. Keep one approved provider and establish a small evaluation set. Add more retrieval complexity only when it improves measured failures.

### 124. What parts can you claim ownership of?

Only the parts you actually designed or implemented. For this review, the defensible claim is repository inspection and source-grounded documentation. Reading this guide does not make every earlier commit your personal work.

### 125. What measurable result did the project achieve?

There is no new measured result to report from this task. The next step would be evaluation against reviewed tickets. I would not invent accuracy, latency, cost savings, or user counts.

### 126. Why did you not upgrade every dependency?

Minimum-only requirements and old model defaults are maintenance risks, but blind upgrades can break SDK or database compatibility. I would verify a supported set, check advisories, and lock versions when testing and network review are authorized.

### 127. Why did you not delete every generated folder?

Ignored caches, indexes, and local configuration are not automatically unwanted. Deleting them can destroy useful user work or a working local index. I separated safe cleanup candidates from tracked project inputs.

### 128. How would you explain a limitation without weakening your interview answer?

State what exists, name the limit, and give the next justified improvement. For example: "The CLI writes escalation labels. A real helpdesk assignment integration is not implemented yet."

### 129. How do you distinguish a security risk from a proven exploit?

A risk can be supported by a reachable code path and a concrete failure case. A proven exploit also demonstrates an attacker achieving impact in the actual environment. This review reports source findings, not exploited vulnerabilities.

### 130. Give me a final one-minute project summary.

Support workers spend time sorting tickets and searching documentation. This Python CLI prepares local support documents with embeddings and BM25, then uses safety screening and hybrid retrieval for incoming tickets. Provider mode can generate a grounded draft; local mode uses rules and excerpts. Results go to the terminal or CSV. It does not send replies or create real handoffs. The next priorities are strict validation, safe persistence, verified dependencies, and measured quality before customer use.

## Revision and practice

### Choose the right depth

| Interview level | Focus | Suggested questions |
|---|---|---|
| Beginner or early career | Explain the problem and trace the pipeline | 1 to 30 |
| Experienced developer | Explain ranking, contracts, failure paths, and tradeoffs | 31 to 104 |
| Senior engineer | Explain evidence, privacy, consistency, operating limits, and justified changes | 65 to 130 |

These are practice groups, not promises about which questions a company will ask.

### Practice three code walkthroughs

1. Open `code/agent.py` and explain `process_ticket` without reading the answer text.
2. Open `code/retriever.py` and explain why RRF combines positions rather than raw scores.
3. Open `code/main.py` and explain why periodic direct writes are not crash-safe resume.

### Common claims to avoid

| Do not say | Say instead |
|---|---|
| "It is fully autonomous." | "It follows a fixed ticket-processing pipeline." |
| "It sends support replies." | "It creates drafts and status labels." |
| "RAG prevents hallucinations." | "RAG supplies evidence, but unsupported answers remain possible." |
| "Local means no internet." | "Local mode avoids LLM calls; assets can still need downloading." |
| "It automatically handles provider outages." | "It selects a provider at startup; runtime failover is not implemented." |
| "The cache stays current." | "Document changes require an explicit rebuild today." |
| "The results are validated." | "Some labels are checked, but strict schema validation is missing." |
| "There are no vulnerabilities." | "Static review found risks; no complete security certification was performed." |
| "It is production-ready." | "Production readiness still needs fixes, evaluation, and operational controls." |

### What to read again

- For definitions and diagrams, revisit [the project explanation](PROJECT_EXPLAINED.md).
- For prioritized source findings, read [the security and reliability review](PROJECT_EXPLAINED.md#14-security-and-reliability-review).
- For future checks, read [what must happen before real use](PROJECT_EXPLAINED.md#16-what-must-happen-before-real-use).
- For commands and setup, use [the README](README.md). No commands were executed as part of preparing these answers.
