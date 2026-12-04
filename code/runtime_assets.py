"""Explicit asset identities and offline-only runtime loaders."""

import os
import re


DEFAULT_MODEL = "sentence-transformers/all-MiniLM-L6-v2"
DEFAULT_REVISION = "1110a243fdf4706b3f48f1d95db1a4f5529b4d41"
TOKENIZER_IDENTITY = "nltk-punkt_tab-english"


def embedding_identity():
    model = os.environ.get("SUPPORT_EMBEDDING_MODEL", DEFAULT_MODEL).strip()
    revision = os.environ.get("SUPPORT_EMBEDDING_REVISION", DEFAULT_REVISION).strip()
    if not model or not re.fullmatch(r"[0-9a-f]{40}", revision):
        raise ValueError("Set SUPPORT_EMBEDDING_MODEL and an immutable 40-hex SUPPORT_EMBEDDING_REVISION.")
    if model != DEFAULT_MODEL and "SUPPORT_EMBEDDING_REVISION" not in os.environ:
        raise ValueError("A custom SUPPORT_EMBEDDING_MODEL also requires SUPPORT_EMBEDDING_REVISION.")
    return {"model": model, "revision": revision}


def load_embedder():
    identity = embedding_identity()
    os.environ["HF_HUB_DISABLE_TELEMETRY"] = "1"
    try:
        from sentence_transformers import SentenceTransformer
        return SentenceTransformer(
            identity["model"], revision=identity["revision"], local_files_only=True,
            trust_remote_code=False,
        )
    except (ImportError, OSError, ValueError) as exc:
        raise RuntimeError(
            "Embedding assets are unavailable locally. Run python code/provision_assets.py "
            "--download explicitly on a connected machine, using the same embedding configuration."
        ) from exc


def require_tokenizer():
    try:
        import nltk
        for filename in ("collocations.tab", "sent_starters.txt", "abbrev_types.txt", "ortho_context.tab"):
            nltk.data.find(f"tokenizers/punkt_tab/english/{filename}")
    except (ImportError, LookupError) as exc:
        raise RuntimeError(
            "NLTK punkt_tab English assets are missing. Run python code/provision_assets.py --download "
            "explicitly on a connected machine; runtime never downloads tokenizers."
        ) from exc
    return nltk
