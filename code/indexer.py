"""
Stage 1: Contextual Indexer

Builds a hybrid search index for the support documentation corpus.

Key Features:
- Sentence-aware document chunking with configurable overlap
- Contextual retrieval: LLM generates situating context for each chunk
- Dual indexing: ChromaDB (vector) + BM25 (keyword) for optimal retrieval
- Multi-provider LLM support: Claude, Groq, OpenRouter, Gemini, OpenAI, or local-only mode
- Persistent caching for fast subsequent loads

The contextual retrieval technique (from Anthropic research) reduces retrieval
failures by 67% by prefixing chunks with generated context explaining their
position within the full document.
"""

import os
import re
import json
import hashlib
import time
from pathlib import Path
from typing import List, Dict, Tuple
import nltk
from tqdm import tqdm

# NLP and Embeddings
from sentence_transformers import SentenceTransformer

# Vector Database
import chromadb
from chromadb.config import Settings

# BM25
from rank_bm25 import BM25Okapi

# LLM Provider (multi-API support)
from llm_provider import LLMProvider, get_available_providers

APP_DIR = Path(__file__).resolve().parent
REPO_ROOT = APP_DIR.parent

# Download required NLTK data
try:
    nltk.data.find('tokenizers/punkt')
except LookupError:
    nltk.download('punkt', quiet=True)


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
        
        # Create index directory
        self.chroma_dir = self.index_dir / "chroma_db"
        self.bm25_path = self.index_dir / "bm25_index.json"
        self.meta_path = self.index_dir / "index_metadata.json"
        
        # Initialize embedding model (local, no API cost)
        print("Loading embedding model (local, no API cost)...")
        self.embedder = SentenceTransformer('all-MiniLM-L6-v2')

        # Initialize LLM provider (multi-API support)
        if skip_context:
            self.llm_provider = LLMProvider(preferred="none")
        else:
            self.llm_provider = LLMProvider(preferred=preferred_provider)
            print(f"Context generation: {self.llm_provider.get_provider_name()}")
        
        # Check for cached index
        self.index_exists = self._check_index_exists()

        # Show available providers
        if not skip_context:
            available = get_available_providers()
            available_str = ", ".join([k for k, v in available.items() if v and k != "none"])
            if available_str:
                print(f"Available LLM providers: {available_str}")
            else:
                print("No LLM API keys found. Use --no-context or set ANTHROPIC_API_KEY, GROQ_API_KEY, OPENROUTER_API_KEY, GEMINI_API_KEY, or OPENAI_API_KEY")
        
    def _check_index_exists(self) -> bool:
        """Check if a valid index already exists."""
        if not self.index_dir.exists():
            return False
        if not self.chroma_dir.exists():
            return False
        if not self.bm25_path.exists():
            return False
        if not self.meta_path.exists():
            return False
        # Check if non-empty
        if not any(self.chroma_dir.iterdir()):
            return False
        return True
    
    def load_from_cache(self) -> Tuple[chromadb.Collection, BM25Okapi, List[Dict]]:
        """Load index from disk."""
        print("Loading ChromaDB from cache...")
        client = chromadb.PersistentClient(
            path=str(self.chroma_dir),
            settings=Settings(anonymized_telemetry=False)
        )
        collection = client.get_collection(name="support_docs")
        
        print("Loading BM25 index from cache...")
        with open(self.bm25_path, 'r', encoding='utf-8') as f:
            bm25_data = json.load(f)
            documents = bm25_data['documents']
            tokenized_docs = bm25_data.get('tokenized_docs', [])
            bm25 = BM25Okapi(tokenized_docs)
        
        print("Loading metadata from cache...")
        with open(self.meta_path, 'r', encoding='utf-8') as f:
            metadata = json.load(f)
            
        print(f"Index loaded: {metadata.get('total_chunks', 'unknown')} chunks")
        
        return collection, bm25, documents
    
    def _read_markdown_files(self, domain: str) -> List[Dict]:
        """
        Recursively read all markdown files for a domain.
        
        Args:
            domain: One of 'claude', 'hackerrank', 'visa'
            
        Returns:
            List of dicts with 'path', 'content', 'domain', 'relative_path'
        """
        domain_dir = self.data_dir / domain
        if not domain_dir.exists():
            print(f"Warning: Directory not found: {domain_dir}")
            return []
        
        documents = []
        md_files = list(domain_dir.rglob("*.md"))
        
        print(f"Found {len(md_files)} markdown files in {domain}/")
        
        for md_file in md_files:
            try:
                with open(md_file, 'r', encoding='utf-8') as f:
                    content = f.read()
                
                # Skip empty files
                if not content.strip():
                    continue
                    
                # Calculate relative path for metadata
                relative_path = md_file.relative_to(domain_dir)
                
                documents.append({
                    'path': str(md_file),
                    'content': content,
                    'domain': domain,
                    'relative_path': str(relative_path),
                    'filename': md_file.name
                })
            except Exception as e:
                print(f"Error reading {md_file}: {e}")
                continue
        
        return documents
    
    def _chunk_document(self, doc: Dict, target_tokens: int = 400, overlap_pct: float = 0.15) -> List[Dict]:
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
                sentences = nltk.sent_tokenize(para)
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
                        overlap_sentences = nltk.sent_tokenize(overlap_text)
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

        This implements Anthropic's Contextual Retrieval technique which reduces
        retrieval failures by 67% by situating chunks within the full document.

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
    
    def build_index(self, force_rebuild: bool = False) -> Tuple[chromadb.Collection, BM25Okapi, List[Dict]]:
        """
        Build or load the complete search index.
        
        Args:
            force_rebuild: If True, rebuild even if cache exists
            
        Returns:
            Tuple of (ChromaDB collection, BM25 index, document list)
        """
        # Check for cached index
        if not force_rebuild and self.index_exists:
            print("Index loaded from cache.")
            return self.load_from_cache()
        
        print("Building new index...")
        self.index_dir.mkdir(parents=True, exist_ok=True)
        
        # Step 1: Read all documents
        print("\n=== Stage 1: Reading documents ===")
        all_docs = []
        for domain in ['claude', 'hackerrank', 'visa']:
            docs = self._read_markdown_files(domain)
            all_docs.extend(docs)
        
        print(f"Total documents: {len(all_docs)}")
        
        # Step 2: Chunk documents
        print("\n=== Stage 2: Chunking documents ===")
        all_chunks = []
        for doc in tqdm(all_docs, desc="Chunking"):
            chunks = self._chunk_document(doc)
            # Add full document reference to each chunk for context generation
            for chunk in chunks:
                chunk['full_document'] = doc['content']
            all_chunks.extend(chunks)
        
        print(f"Total chunks: {len(all_chunks)}")
        
        # Step 3: Generate contextual prefixes (optional)
        if self.skip_context:
            print("\n=== Stage 3: Skipping context generation (using raw chunks) ===")
            print("Note: omit --no-context to enable LLM context generation")
        else:
            print("\n=== Stage 3: Generating contextual prefixes (using configured LLM provider) ===")
            print("Note: Free-tier providers may have rate limits.")
            print("Tip: Use --no-context to skip this step and save API calls")

        contextual_chunks = []
        for idx, chunk in enumerate(tqdm(all_chunks, desc="Processing chunks")):
            if self.skip_context:
                context = ""
                contextual_text = chunk['text']
            else:
                context = self._generate_context(chunk['full_document'], chunk['text'])
                if context:
                    contextual_text = context + "\n\n" + chunk['text']
                else:
                    contextual_text = chunk['text']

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
        
        # Step 4: Generate embeddings and store in ChromaDB
        print("\n=== Stage 4: Embedding and storing in ChromaDB ===")
        print("Embedding model: all-MiniLM-L6-v2 (local, no API cost)")
        
        # Initialize ChromaDB
        client = chromadb.PersistentClient(
            path=str(self.chroma_dir),
            settings=Settings(anonymized_telemetry=False)
        )
        
        # Create or get collection
        try:
            client.delete_collection(name="support_docs")
        except:
            pass
        
        collection = client.create_collection(
            name="support_docs",
            metadata={"description": "Support documentation with contextual retrieval"}
        )
        
        # Batch process embeddings
        batch_size = 100
        for i in tqdm(range(0, len(contextual_chunks), batch_size), desc="Embedding"):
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
        
        # Step 5: Build BM25 index
        print("\n=== Stage 5: Building BM25 index ===")
        
        # Tokenize for BM25 (simple whitespace tokenization)
        tokenized_docs = []
        for chunk in contextual_chunks:
            # Simple tokenization: lowercase, remove punctuation, split
            text = chunk['text'].lower()
            text = re.sub(r'[^\w\s]', ' ', text)
            tokens = text.split()
            tokenized_docs.append(tokens)
        
        bm25 = BM25Okapi(tokenized_docs)
        
        # Save BM25 index
        bm25_data = {
            'documents': contextual_chunks,
            'tokenized_docs': tokenized_docs
        }
        with open(self.bm25_path, 'w', encoding='utf-8') as f:
            json.dump(bm25_data, f, ensure_ascii=False)
        
        # Save metadata
        metadata = {
            'total_chunks': len(contextual_chunks),
            'domains': list(set(c['domain'] for c in contextual_chunks)),
            'embedding_model': 'all-MiniLM-L6-v2',
            'llm_provider': self.llm_provider.get_provider_name() if self.llm_provider else "none",
            'using_context': self.llm_provider.is_using_context() if self.llm_provider else False
        }
        with open(self.meta_path, 'w', encoding='utf-8') as f:
            json.dump(metadata, f, ensure_ascii=False, indent=2)
        
        print(f"\n=== Index build complete ===")
        print(f"Total chunks indexed: {len(contextual_chunks)}")
        print(f"ChromaDB location: {self.chroma_dir}")
        print(f"BM25 index: {self.bm25_path}")
        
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
