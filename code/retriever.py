"""
Stage 2: Hybrid Retriever

Implements intelligent document retrieval using hybrid search techniques.

Key Features:
- Hybrid search: Vector similarity (ChromaDB) + BM25 keyword matching
- Multi-query expansion: LLM generates semantic variants of user queries
- Reciprocal Rank Fusion (RRF): Parameter-free result merging algorithm
- Domain filtering: Prevents cross-domain contamination in results
- Automatic fallback when query expansion API unavailable

The hybrid approach combines the strengths of semantic understanding (vector)
and exact keyword matching (BM25) to handle both paraphrased queries and
precise technical terminology.
"""

import os
import re
import json
from typing import List, Dict, Optional
from pathlib import Path

import numpy as np

# Vector Database
import chromadb
from chromadb.config import Settings

# BM25
from rank_bm25 import BM25Okapi

# Embeddings
from sentence_transformers import SentenceTransformer

APP_DIR = Path(__file__).resolve().parent

class HybridRetriever:
    """
    Hybrid retriever combining vector similarity and keyword matching.
    
    Features:
    - Multi-query expansion using configured LLM provider
    - Reciprocal Rank Fusion for result merging
    - Domain filtering for targeted retrieval
    """
    
    def __init__(self, 
                 index_dir: str = None,
                 query_provider=None):
        """
        Initialize the hybrid retriever.
        
        Args:
            index_dir: Path to index directory
            query_provider: Optional LLM provider for query expansion
        """
        self.index_dir = Path(index_dir or (APP_DIR / "index")).resolve()
        self.chroma_dir = self.index_dir / "chroma_db"
        self.bm25_path = self.index_dir / "bm25_index.json"
        self.meta_path = self.index_dir / "index_metadata.json"
        
        # Verify index exists
        if not self._check_index_exists():
            raise ValueError(
                f"Index not found at {self.index_dir}. "
                "Please run indexer.py first to build the index."
            )
        
        # Load embedding model
        print("Loading embedding model...")
        self.embedder = SentenceTransformer('all-MiniLM-L6-v2')
        
        # Load ChromaDB
        print("Loading ChromaDB...")
        self.chroma_client = chromadb.PersistentClient(
            path=str(self.chroma_dir),
            settings=Settings(anonymized_telemetry=False)
        )
        self.collection = self.chroma_client.get_collection(name="support_docs")
        
        # Load BM25 index
        print("Loading BM25 index...")
        with open(self.bm25_path, 'r', encoding='utf-8') as f:
            bm25_data = json.load(f)
            self.documents = bm25_data['documents']
            self.tokenized_docs = bm25_data.get('tokenized_docs', [])
            self.bm25 = BM25Okapi(self.tokenized_docs)
        
        # Load metadata
        with open(self.meta_path, 'r', encoding='utf-8') as f:
            self.metadata = json.load(f)
        
        self.query_provider = query_provider
        if self.query_provider and self.query_provider.is_using_context():
            print(f"Query expansion provider: {self.query_provider.get_provider_name()}")
        else:
            print("Warning: No LLM query expansion provider available. Query expansion disabled.")
        
        print(f"Retriever ready: {self.metadata.get('total_chunks', '?')} chunks")
    
    def _check_index_exists(self) -> bool:
        """Check if index files exist."""
        return (self.chroma_dir.exists() and 
                self.bm25_path.exists() and 
                self.meta_path.exists() and
                any(self.chroma_dir.iterdir()))
    
    def _expand_query(self, query: str) -> List[str]:
        """
        Generate query variants for better retrieval coverage.
        
        Uses Gemini to generate 2 alternative phrasings of the query,
        which helps handle noisy or incomplete user queries.
        
        Args:
            query: Original user query
            
        Returns:
            List of query strings (original + 2 variants)
        """
        if not self.query_provider or not self.query_provider.is_using_context():
            # Fallback: return just the original query
            return [query]
        
        prompt = f"""Rephrase this support ticket query in 2 different ways to maximize retrieval coverage.
Return only a JSON array of 2 strings.

Query: {query}

Example output: ["how do I reset my password", "steps to change account password"]"""

        try:
            text = self.query_provider.generate_text(prompt, max_tokens=200)
            
            # Parse JSON response
            text = text.strip()
            # Handle potential markdown code blocks
            if '```json' in text:
                text = text.split('```json')[1].split('```')[0].strip()
            elif '```' in text:
                text = text.split('```')[1].split('```')[0].strip()
            
            variants = json.loads(text)
            
            # Validate: should be list of strings
            if isinstance(variants, list) and len(variants) >= 1:
                # Ensure we have strings
                variants = [str(v) for v in variants[:2]]
                return [query] + variants
            else:
                return [query]
                
        except Exception as e:
            # If expansion fails, return original query
            return [query]
    
    def _vector_search(self, 
                       query: str, 
                       domain: Optional[str] = None,
                       top_k: int = 20) -> List[Dict]:
        """
        Search using vector similarity in ChromaDB.
        
        Args:
            query: Search query
            domain: Optional domain filter
            top_k: Number of results to return
            
        Returns:
            List of result dicts with 'id', 'score', 'text', 'metadata'
        """
        # Embed query
        query_embedding = self.embedder.encode([query], show_progress_bar=False)
        
        # Build where clause for domain filtering
        where_clause = None
        if domain:
            where_clause = {"domain": domain}
        
        # Query ChromaDB
        results = self.collection.query(
            query_embeddings=query_embedding.tolist(),
            n_results=top_k,
            where=where_clause
        )
        
        # Format results
        formatted = []
        if results['ids'] and results['ids'][0]:
            for i, doc_id in enumerate(results['ids'][0]):
                formatted.append({
                    'id': doc_id,
                    'score': float(results['distances'][0][i]),
                    'text': results['documents'][0][i],
                    'metadata': results['metadatas'][0][i]
                })
        
        return formatted
    
    def _bm25_search(self, 
                     query: str,
                     domain: Optional[str] = None, 
                     top_k: int = 20) -> List[Dict]:
        """
        Search using BM25 keyword matching.
        
        Args:
            query: Search query
            domain: Optional domain filter
            top_k: Number of results to return
            
        Returns:
            List of result dicts with 'id', 'score', 'doc_index'
        """
        # Tokenize query same way as documents
        text = query.lower()
        text = re.sub(r'[^\w\s]', ' ', text)
        query_tokens = text.split()
        
        # Get BM25 scores for all documents
        scores = self.bm25.get_scores(query_tokens)
        
        # Create (index, score) pairs and sort
        scored_docs = [(i, score) for i, score in enumerate(scores)]
        scored_docs.sort(key=lambda x: x[1], reverse=True)
        
        # Filter by domain if specified
        if domain:
            scored_docs = [(i, score) for i, score in scored_docs 
                          if self.documents[i]['domain'] == domain]
        
        # Take top_k
        top_results = scored_docs[:top_k]
        
        # Format results
        formatted = []
        for doc_index, score in top_results:
            doc = self.documents[doc_index]
            formatted.append({
                'id': doc['id'],
                'score': float(score),
                'doc_index': doc_index,
                'text': doc['text'],
                'metadata': {
                    'domain': doc['domain'],
                    'source_file': doc['source_file'],
                    'filename': doc['filename'],
                    'chunk_id': doc['id']
                }
            })
        
        return formatted
    
    def _reciprocal_rank_fusion(self, 
                                 results_lists: List[List[Dict]], 
                                 k: int = 60,
                                 top_k: int = 8) -> List[Dict]:
        """
        Merge multiple ranked lists using Reciprocal Rank Fusion (RRF).
        
        RRF formula: score(doc) = sum(1 / (rank + k))
        
        This gives higher scores to documents that appear in multiple lists
        with good rankings, effectively combining the strengths of different
        retrieval methods.
        
        Args:
            results_lists: List of result lists from different searches
            k: RRF constant (default 60, higher = more weight to lower ranks)
            top_k: Number of final results to return
            
        Returns:
            Merged and ranked list of results
        """
        # Dictionary to accumulate RRF scores
        rrf_scores = {}
        doc_info = {}
        
        for results in results_lists:
            for rank, result in enumerate(results):
                doc_id = result['id']
                
                # Store doc info for later
                if doc_id not in doc_info:
                    doc_info[doc_id] = result
                
                # Add RRF score
                if doc_id not in rrf_scores:
                    rrf_scores[doc_id] = 0
                rrf_scores[doc_id] += 1.0 / (rank + k)
        
        # Sort by RRF score descending
        sorted_docs = sorted(rrf_scores.items(), key=lambda x: x[1], reverse=True)
        
        # Take top_k and format
        final_results = []
        for doc_id, rrf_score in sorted_docs[:top_k]:
            info = doc_info[doc_id]
            final_results.append({
                'id': doc_id,
                'score': rrf_score,
                'text': info['text'],
                'domain': info['metadata']['domain'],
                'source_file': info['metadata']['source_file'],
                'metadata': info['metadata']
            })
        
        return final_results
    
    def retrieve(self, 
                 query: str, 
                 domain: Optional[str] = None, 
                 top_k: int = 8,
                 expand_queries: bool = True) -> List[Dict]:
        """
        Retrieve relevant documents using hybrid search.
        
        Process:
        1. Optionally expand query into multiple variants
        2. For each variant: run vector + BM25 search
        3. Merge all results using RRF
        4. Return top_k deduplicated results
        
        Args:
            query: User query string
            domain: Optional domain filter ('claude', 'hackerrank', 'visa', or None)
            top_k: Number of results to return
            expand_queries: Whether to use query expansion
            
        Returns:
            List of result dicts with 'text', 'domain', 'source_file', 'score', 'metadata'
        """
        # Step 1: Expand query if enabled
        if expand_queries and self.query_provider and self.query_provider.is_using_context():
            queries = self._expand_query(query)
        else:
            queries = [query]
        
        # Step 2: Collect results from all queries and methods
        all_results = []
        
        for q in queries:
            # Vector search
            vector_results = self._vector_search(q, domain=domain, top_k=20)
            if vector_results:
                all_results.append(vector_results)
            
            # BM25 search
            bm25_results = self._bm25_search(q, domain=domain, top_k=20)
            if bm25_results:
                all_results.append(bm25_results)
        
        # If no results found, return empty
        if not all_results:
            return []
        
        # Step 3: Merge using RRF
        merged_results = self._reciprocal_rank_fusion(all_results, k=60, top_k=top_k)
        
        return merged_results
    
    def get_by_id(self, chunk_id: str) -> Optional[Dict]:
        """Retrieve a specific chunk by ID."""
        try:
            result = self.collection.get(ids=[chunk_id])
            if result['ids']:
                return {
                    'id': result['ids'][0],
                    'text': result['documents'][0],
                    'metadata': result['metadatas'][0]
                }
        except Exception:
            pass
        return None


def main():
    """CLI for testing retriever."""
    import argparse
    from dotenv import load_dotenv
    load_dotenv(APP_DIR / ".env")
    load_dotenv(APP_DIR.parent / ".env")
    
    parser = argparse.ArgumentParser(description="Test the hybrid retriever")
    parser.add_argument("query", help="Search query")
    parser.add_argument("--domain", choices=['claude', 'hackerrank', 'visa'],
                       help="Filter by domain")
    parser.add_argument("--top-k", type=int, default=5, help="Number of results")
    parser.add_argument("--no-expand", action="store_true",
                       help="Disable query expansion")
    
    args = parser.parse_args()
    
    retriever = HybridRetriever()
    results = retriever.retrieve(
        args.query,
        domain=args.domain,
        top_k=args.top_k,
        expand_queries=not args.no_expand
    )
    
    print(f"\n=== Results for: '{args.query}' ===\n")
    for i, r in enumerate(results, 1):
        print(f"{i}. [{r['domain']}] {r['source_file']}")
        print(f"   Score: {r['score']:.4f}")
        print(f"   Text: {r['text'][:200]}...\n")


if __name__ == "__main__":
    main()
