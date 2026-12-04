"""
Stage 1: Contextual Indexer

Builds a hybrid search index for the support documentation corpus.

Key Features:
- Sentence-aware document chunking with configurable overlap
- Contextual retrieval: LLM generates situating context for each chunk
- Dual indexing: ChromaDB (vector) + BM25 (keyword) for optimal retrieval
- Multi-provider LLM support: Claude, Groq, OpenRouter, Gemini, OpenAI, or local-only mode
- Persistent caching for fast subsequent loads

"""

from __future__ import annotations

import hashlib
from pathlib import Path
from typing import List, Dict, Tuple
import uuid

from runtime_assets import load_embedder, require_tokenizer
from index_store import (
    CHUNK_TOKENS, CHUNK_OVERLAP, FORMAT_VERSION, activate, file_digest, fingerprint,
    open_collection, resolve_active, shared_configuration, source_snapshot, tokenize,
    validate_collection, validate_generation, write_json,
)

APP_DIR = Path(__file__).resolve().parent
REPO_ROOT = APP_DIR.parent

class ContextualIndexer:
    """
    Builds and manages the contextual search index.
    
    Architecture:
    - Chunks documents with sentence-aware splitting
    - Uses Gemini to generate contextual prefixes (Contextual Retrieval technique)
    - Embeds contextual chunks with sentence-transformers
    - Stores in ChromaDB with metadata
    - Builds parallel BM25 index for hybrid search
    """
    
    def __init__(self,
                 data_dir: str = None,
                 index_dir: str = None,
                 skip_context: bool = False,
                 preferred_provider: str = None):
        """
        Initialize the indexer.

        Args:
            data_dir: Path to data directory containing claude/, hackerrank/, visa/
            index_dir: Path where index files will be stored
            skip_context: If True, skip LLM context generation (saves API calls)
            preferred_provider: Preferred LLM provider ("claude", "groq", "openrouter", "gemini", "openai", or None for auto)
        """
        self.data_dir = Path(data_dir or (REPO_ROOT / "data")).resolve()
        self.index_dir = Path(index_dir or (APP_DIR / "index")).resolve()
        self.skip_context = skip_context
        self.preferred_provider = preferred_provider
        
        self.embedder = None
        self.llm_provider = None
        self.index_exists = self._has_active_manifest()
        
    def _has_active_manifest(self) -> bool:
        return (self.index_dir / "active.json").exists()

    def _pin_directory(self, directory):
        self.generation_dir = directory
        self.chroma_dir = directory / "chroma_db"
        self.bm25_path = directory / "bm25_index.json"
        self.meta_path = directory / "index_metadata.json"

    def _context_configuration(self):
        if self.skip_context:
            return {"enabled": False, "provider": "none", "model": None}
        if self.llm_provider is None:
            from llm_provider import LLMProvider
            self.llm_provider = LLMProvider(preferred=self.preferred_provider)
        if not self.llm_provider.is_using_context():
            raise ValueError("Context generation was requested but no context provider is available. Use --no-context.")
        active = self.llm_provider.active_provider
        return {
            "enabled": True,
            "provider": self.llm_provider.get_provider_name(),
            "model": getattr(active, "model", None),
        }
    
    def load_from_cache(self) -> Tuple[object, object, List[Dict]]:
        """Resolve once and validate before loading any model or database."""
        directory = resolve_active(self.index_dir)
        metadata, documents, tokens = validate_generation(directory, self.data_dir)
        if metadata["configuration"]["context"]["enabled"] != (not self.skip_context):
            raise ValueError("Cached context mode differs from the requested build. Rebuild with --force.")
        if metadata["configuration"]["context"] != self._context_configuration():
            raise ValueError("Cached context provider/model differs. Rebuild with --force.")
        self._pin_directory(directory)
        self.chroma_client, collection = open_collection(directory)
        validate_collection(collection, documents)
        from rank_bm25 import BM25Okapi
        bm25 = BM25Okapi(tokens)
        return collection, bm25, documents
    
    def _read_markdown_files(self, domain: str) -> List[Dict]:
        """
        Recursively read all markdown files for a domain.
        
        Args:
            domain: One of 'claude', 'hackerrank', 'visa'
            
        Returns:
            List of dicts with 'path', 'content', 'domain', 'relative_path'
        """
        _, documents = source_snapshot(self.data_dir)
        return [doc for doc in documents if doc["domain"] == domain]
    
    def _chunk_document(self, doc: Dict, target_tokens: int = CHUNK_TOKENS, overlap_pct: float = CHUNK_OVERLAP) -> List[Dict]:
        """
        Chunk a document into segments with sentence-aware splitting.
        
        Strategy:
        1. First split on double newlines (paragraphs)
        2. Then split sentences within paragraphs if needed
        3. Merge small chunks to reach target size
        4. Add overlap between chunks
        
        Args:
            doc: Document dict with 'content', 'domain', etc.
            target_tokens: Target chunk size in tokens (~4 chars per token)
            overlap_pct: Percentage of overlap between chunks
            
        Returns:
            List of chunk dicts
        """
        content = doc['content']
        
        # Estimate: ~4 characters per token on average
        target_chars = target_tokens * 4
        overlap_chars = int(target_chars * overlap_pct)
        
        # First, split on double newlines (paragraph boundaries)
        paragraphs = [p.strip() for p in content.split('\n\n') if p.strip()]
        
        chunks = []
        current_chunk = []
        current_length = 0
        
        for para in paragraphs:
            para_len = len(para)
            
            # If paragraph itself is too long, split into sentences
            if para_len > target_chars * 1.5:
                sentences = require_tokenizer().sent_tokenize(para)
                for sent in sentences:
                    sent_len = len(sent)
                    
                    # If adding this sentence would exceed target, finalize current chunk
                    if current_length + sent_len > target_chars and current_chunk:
                        chunk_text = ' '.join(current_chunk)
                        chunks.append({
                            'text': chunk_text,
                            'domain': doc['domain'],
                            'source_file': doc['relative_path'],
                            'filename': doc['filename']
                        })
                        
                        # Start new chunk with overlap
                        overlap_text = chunk_text[-overlap_chars:] if len(chunk_text) > overlap_chars else chunk_text
                        # Get last sentences that fit in overlap
                        overlap_sentences = require_tokenizer().sent_tokenize(overlap_text)
                        current_chunk = overlap_sentences[-2:] if len(overlap_sentences) > 1 else overlap_sentences
                        current_length = sum(len(s) for s in current_chunk)
                    
                    current_chunk.append(sent)
                    current_length += sent_len
            else:
                # Paragraph fits normally
                if current_length + para_len > target_chars and current_chunk:
                    chunk_text = '\n\n'.join(current_chunk)
                    chunks.append({
                        'text': chunk_text,
                        'domain': doc['domain'],
                        'source_file': doc['relative_path'],
                        'filename': doc['filename']
                    })
                    
                    # Start new chunk with overlap
                    overlap_text = chunk_text[-overlap_chars:] if len(chunk_text) > overlap_chars else chunk_text
                    current_chunk = [overlap_text, para]
                    current_length = len(overlap_text) + para_len
                else:
                    current_chunk.append(para)
                    current_length += para_len
        
        # Don't forget the last chunk
        if current_chunk:
            chunk_text = '\n\n'.join(current_chunk)
            chunks.append({
                'text': chunk_text,
                'domain': doc['domain'],
                'source_file': doc['relative_path'],
                'filename': doc['filename']
            })
        
        return chunks
    
    def _generate_context(self, full_document: str, chunk_text: str) -> str:
        """
        Generate contextual prefix for a chunk using configured LLM provider.

        Args:
            full_document: Complete document text
            chunk_text: The specific chunk to contextualize

        Returns:
            Context string (1-2 sentences)
        """
        if self.skip_context or not self.llm_provider.is_using_context():
            return ""
        return self.llm_provider.generate_context(full_document, chunk_text)
    
    def _get_chunk_id(self, chunk: Dict, index: int = 0) -> str:
        """Generate unique ID for a chunk based on content hash and index."""
        content = f"{chunk['domain']}:{chunk['source_file']}:{chunk['text'][:200]}:{index}"
        return hashlib.md5(content.encode()).hexdigest()
    
    def build_index(self, force_rebuild: bool = False) -> Tuple[object, object, List[Dict]]:
        """
        Build or load the complete search index.
        
        Args:
            force_rebuild: If True, rebuild even if cache exists
            
        Returns:
            Tuple of (ChromaDB collection, BM25 index, document list)
        """
        if not force_rebuild and self._has_active_manifest():
            try:
                return self.load_from_cache()
            except ValueError as error:
                print(f"Cached index cannot be reused: {error} Building a replacement generation.")
        source_fingerprint, all_docs = source_snapshot(self.data_dir)
        configuration = {
            "shared": shared_configuration(),
            "context": self._context_configuration(),
        }
        require_tokenizer()
        all_chunks = []
        for doc in all_docs:
            chunks = self._chunk_document(doc)
            for chunk in chunks:
                chunk['full_document'] = doc['content']
            all_chunks.extend(chunks)
        if not all_chunks:
            raise ValueError("Source corpus has no nonempty chunks; no index was activated.")
        contextual_chunks = []
        for idx, chunk in enumerate(all_chunks):
            if self.skip_context:
                context = ""
                contextual_text = chunk['text']
            else:
                context = self._generate_context(chunk['full_document'], chunk['text'])
                if not isinstance(context, str) or not context.strip():
                    raise ValueError("Context generation failed; no index was activated. Retry or use --no-context.")
                contextual_text = context + "\n\n" + chunk['text']

            chunk_id = self._get_chunk_id(chunk, idx)
            contextual_chunks.append({
                'id': chunk_id,
                'text': contextual_text,
                'original_text': chunk['text'],
                'context_prefix': context,
                'domain': chunk['domain'],
                'source_file': chunk['source_file'],
                'filename': chunk['filename']
            })
        
        from rank_bm25 import BM25Okapi
        tokenized_docs = [tokenize(chunk["text"]) for chunk in contextual_chunks]
        if not all(tokenized_docs):
            raise ValueError("A source chunk has no searchable tokens; no index was activated.")
        bm25 = BM25Okapi(tokenized_docs)
        self.embedder = load_embedder()
        directory = self.index_dir / "generations" / uuid.uuid4().hex
        directory.mkdir(parents=True)
        client, collection = open_collection(directory, create=True)
        batch_size = 100
        for i in range(0, len(contextual_chunks), batch_size):
            batch = contextual_chunks[i:i+batch_size]
            
            # Generate embeddings
            texts = [c['text'] for c in batch]
            embeddings = self.embedder.encode(texts, show_progress_bar=False)
            
            # Prepare for ChromaDB
            ids = [c['id'] for c in batch]
            metadatas = [{
                'domain': c['domain'],
                'source_file': c['source_file'],
                'filename': c['filename'],
                'chunk_id': c['id']
            } for c in batch]
            documents = [c['text'] for c in batch]
            
            # Add to collection
            collection.add(
                ids=ids,
                embeddings=embeddings.tolist(),
                metadatas=metadatas,
                documents=documents
            )
        
        bm25_data = {
            'documents': contextual_chunks,
            'tokenized_docs': tokenized_docs
        }
        write_json(directory / "bm25_index.json", bm25_data)
        metadata = {
            'format': FORMAT_VERSION,
            'generation': directory.name,
            'total_chunks': len(contextual_chunks),
            'domains': sorted(set(c['domain'] for c in contextual_chunks)),
            'embedding_model': configuration["shared"]["embedding"]["model"],
            'llm_provider': configuration["context"]["provider"],
            'using_context': configuration["context"]["enabled"],
            'configuration': configuration,
            'configuration_fingerprint': fingerprint(configuration),
            'source_root': str(self.data_dir),
            'source_fingerprint': source_fingerprint,
            'bm25_sha256': file_digest(directory / "bm25_index.json"),
        }
        write_json(directory / "index_metadata.json", metadata)
        validate_collection(collection, contextual_chunks)
        validate_generation(directory, self.data_dir)
        activate(self.index_dir, directory)
        self._pin_directory(directory)
        self.chroma_client = client
        self.index_exists = True
        print(f"Activated generation {directory.name}: {len(contextual_chunks)} chunks")
        return collection, bm25, contextual_chunks


def main():
    """CLI entry point for indexing."""
    import argparse

    parser = argparse.ArgumentParser(description="Build support documentation index")
    parser.add_argument("--force", action="store_true", help="Force rebuild even if cache exists")
    parser.add_argument("--data-dir", default=str(REPO_ROOT / "data"), help="Path to data directory")
    parser.add_argument("--index-dir", default=str(APP_DIR / "index"), help="Path to index directory")
    parser.add_argument("--no-context", action="store_true", help="Skip LLM context generation (saves API calls)")
    parser.add_argument("--provider", choices=["claude", "groq", "openrouter", "gemini", "openai", "auto"],
                       default="auto", help="Preferred LLM provider (default: auto-select)")

    args = parser.parse_args()

    # Load environment variables
    from dotenv import load_dotenv
    load_dotenv(APP_DIR / ".env")
    load_dotenv(REPO_ROOT / ".env")

    # Map 'auto' to None for auto-selection
    preferred_provider = None if args.provider == "auto" else args.provider

    indexer = ContextualIndexer(
        data_dir=args.data_dir,
        index_dir=args.index_dir,
        skip_context=args.no_context,
        preferred_provider=preferred_provider
    )

    collection, bm25, documents = indexer.build_index(force_rebuild=args.force)

    print("\nIndex ready for use!")


if __name__ == "__main__":
    main()
