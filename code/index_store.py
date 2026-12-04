"""Immutable index generations and the single atomic activation boundary."""

import hashlib
import json
import os
from pathlib import Path
import re
import tempfile

from runtime_assets import embedding_identity, TOKENIZER_IDENTITY


FORMAT_VERSION = 1
DOMAINS = ("claude", "hackerrank", "visa")
CHUNK_TOKENS = 400
CHUNK_OVERLAP = 0.15


def fingerprint(value):
    return hashlib.sha256(json.dumps(value, sort_keys=True, ensure_ascii=False).encode("utf-8")).hexdigest()


def file_digest(path):
    return hashlib.sha256(Path(path).read_bytes()).hexdigest()


def tokenize(text):
    return re.sub(r"[^\w\s]", " ", text.lower()).split()


def shared_configuration():
    from llm_provider import CONTEXT_PROMPT_TEMPLATE
    return {
        "format": FORMAT_VERSION,
        "chunk_tokens": CHUNK_TOKENS,
        "chunk_overlap": CHUNK_OVERLAP,
        "tokenizer": TOKENIZER_IDENTITY,
        "bm25_tokenizer": "lowercase-unicode-word-whitespace-v1",
        "embedding": embedding_identity(),
        "context_prompt": fingerprint(CONTEXT_PROMPT_TEMPLATE),
    }


def source_snapshot(data_dir):
    root = Path(data_dir).resolve()
    if not root.is_dir():
        raise ValueError(f"Source corpus is missing at {root}. Restore it or rebuild with --data-dir.")
    documents = []
    files = []

    def failed_walk(error):
        raise error

    for domain in DOMAINS:
        domain_dir = root / domain
        if not domain_dir.exists():
            continue
        for directory, _, names in os.walk(domain_dir, onerror=failed_walk):
            for name in sorted(names):
                if not name.endswith(".md"):
                    continue
                path = Path(directory) / name
                relative = path.relative_to(domain_dir).as_posix()
                try:
                    raw = path.read_bytes()
                    content = raw.decode("utf-8")
                except (OSError, UnicodeError) as exc:
                    raise ValueError(f"Cannot read source document {path}; index build/load aborted.") from exc
                files.append((f"{domain}/{relative}", hashlib.sha256(raw).hexdigest()))
                if content.strip():
                    documents.append({
                        "path": str(path), "content": content, "domain": domain,
                        "relative_path": relative, "filename": path.name,
                    })
    documents.sort(key=lambda doc: (doc["domain"], doc["relative_path"]))
    return fingerprint(sorted(files)), documents


def read_json(path):
    try:
        with Path(path).open(encoding="utf-8") as handle:
            value = json.load(handle)
    except (OSError, ValueError) as exc:
        raise ValueError(f"Unreadable index artifact {path}. Rebuild the index with --force.") from exc
    if not isinstance(value, dict):
        raise ValueError(f"Invalid index artifact {path}. Rebuild the index with --force.")
    return value


def write_json(path, value):
    with Path(path).open("w", encoding="utf-8") as handle:
        json.dump(value, handle, ensure_ascii=False, sort_keys=True)
        handle.flush()
        os.fsync(handle.fileno())


def resolve_active(index_dir):
    root = Path(index_dir).resolve()
    manifest = read_json(root / "active.json")
    generation = manifest.get("generation")
    if (type(manifest.get("format")) is not int or manifest["format"] != FORMAT_VERSION
            or not isinstance(generation, str)
            or not re.fullmatch(r"[0-9a-f]{32}", generation)):
        raise ValueError("Invalid active index generation. Rebuild the index with --force.")
    directory = root / "generations" / generation
    if directory.resolve() != directory or not directory.is_dir():
        raise ValueError("Index generation is missing or points outside its directory. Rebuild with --force.")
    metadata_path = directory / "index_metadata.json"
    try:
        valid_hash = file_digest(metadata_path) == manifest.get("metadata_sha256")
    except OSError as exc:
        raise ValueError("Index metadata is missing. Rebuild with --force.") from exc
    if not valid_hash:
        raise ValueError("Index metadata integrity check failed. Rebuild with --force.")
    return directory


def validate_generation(directory, data_dir=None):
    """Validate disk and source/config boundaries before importing models or databases."""
    directory = Path(directory)
    metadata = read_json(directory / "index_metadata.json")
    config = metadata.get("configuration")
    source_root = metadata.get("source_root")
    if (type(metadata.get("format")) is not int or metadata["format"] != FORMAT_VERSION
            or metadata.get("generation") != directory.name
            or not isinstance(config, dict) or config.get("shared") != shared_configuration()
            or metadata.get("configuration_fingerprint") != fingerprint(config)
            or not isinstance(source_root, str) or not Path(source_root).is_absolute()
            or not isinstance(config.get("context"), dict)
            or type(config["context"].get("enabled")) is not bool):
        raise ValueError("Index configuration is invalid or incompatible. Rebuild with --force.")
    context = config["context"]
    if (set(context) != {"enabled", "provider", "model"}
            or (not context["enabled"] and context != {"enabled": False, "provider": "none", "model": None})
            or (context["enabled"] and any(not isinstance(context[key], str) or not context[key].strip()
                                          for key in ("provider", "model")))):
        raise ValueError("Index context provenance is invalid. Rebuild with --force.")
    if data_dir is not None and Path(source_root).resolve() != Path(data_dir).resolve():
        raise ValueError("Index was built from a different corpus root. Rebuild with --force.")
    source_fingerprint, _ = source_snapshot(source_root)
    if metadata.get("source_fingerprint") != source_fingerprint:
        raise ValueError("Source documents changed. Rebuild the index with --force.")
    bm25_path = directory / "bm25_index.json"
    try:
        valid_hash = file_digest(bm25_path) == metadata.get("bm25_sha256")
    except OSError as exc:
        raise ValueError("BM25 artifact is missing. Rebuild with --force.") from exc
    if not valid_hash:
        raise ValueError("BM25 integrity check failed. Rebuild with --force.")
    bm25_data = read_json(bm25_path)
    documents = bm25_data.get("documents")
    tokens = bm25_data.get("tokenized_docs")
    count = metadata.get("total_chunks")
    if (type(count) is not int or count <= 0 or not isinstance(documents, list)
            or not isinstance(tokens, list) or len(documents) != count or len(tokens) != count):
        raise ValueError("Index document/token counts do not match. Rebuild with --force.")
    ids = []
    for document, token_list in zip(documents, tokens):
        if (not isinstance(document, dict)
                or any(not isinstance(document.get(key), str) or not document[key].strip()
                       for key in ("id", "text", "domain", "source_file", "filename"))
                or document["domain"] not in DOMAINS
                or not isinstance(token_list, list) or not token_list
                or token_list != tokenize(document["text"])):
            raise ValueError("Invalid BM25 document or tokens. Rebuild with --force.")
        ids.append(document["id"])
    if len(set(ids)) != count:
        raise ValueError("Duplicate BM25 document IDs. Rebuild with --force.")
    if not (directory / "chroma_db").is_dir():
        raise ValueError("Vector database is missing. Rebuild with --force.")
    return metadata, documents, tokens


def open_collection(directory, create=False):
    import chromadb
    from chromadb.config import Settings

    try:
        client = chromadb.PersistentClient(
            path=str(Path(directory) / "chroma_db"),
            settings=Settings(anonymized_telemetry=False),
        )
        collection = (client.create_collection(name="support_docs", embedding_function=None)
                      if create else client.get_collection(name="support_docs", embedding_function=None))
    except Exception as exc:
        raise ValueError("Cannot open the vector index. Rebuild with --force.") from exc
    return client, collection


def validate_collection(collection, documents):
    rows = collection.get(include=["documents", "metadatas"])
    ids = rows["ids"]
    expected = {document["id"]: document for document in documents}
    if (collection.count() != len(expected) or len(ids) != len(expected)
            or len(set(ids)) != len(ids) or set(ids) != set(expected)
            or len(rows["documents"]) != len(ids) or len(rows["metadatas"]) != len(ids)):
        raise ValueError("Vector/BM25 document IDs or counts differ. Rebuild with --force.")
    for identifier, text, metadata in zip(ids, rows["documents"], rows["metadatas"]):
        document = expected[identifier]
        if (text != document["text"] or not isinstance(metadata, dict)
                or any(metadata.get(key) != document[key] for key in ("domain", "source_file", "filename"))
                or metadata.get("chunk_id") != identifier):
            raise ValueError("Vector/BM25 document contents differ. Rebuild with --force.")


def activate(index_dir, directory):
    """Replace only a closed sibling file; never rename an open database."""
    root = Path(index_dir)
    manifest = {
        "format": FORMAT_VERSION, "generation": Path(directory).name,
        "metadata_sha256": file_digest(Path(directory) / "index_metadata.json"),
    }
    fd, temporary = tempfile.mkstemp(prefix=".active-", suffix=".json", dir=root)
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as handle:
            json.dump(manifest, handle)
            handle.flush()
            os.fsync(handle.fileno())
        os.replace(temporary, root / "active.json")
    finally:
        if os.path.exists(temporary):
            os.unlink(temporary)
