"""
Stage 4: Triage Agent

Core orchestration module for support ticket processing.

Key Features:
- Company/domain normalization and validation
- Two-layer safety assessment integration
- Hybrid document retrieval with domain filtering
- Multi-provider LLM response generation (Claude, Groq, OpenRouter, Gemini, OpenAI)
- Local-only mode for zero-API operation
- Comprehensive request classification (product_issue, bug, feature_request, invalid)
- JSON validation and graceful error handling

The agent implements a 4-stage pipeline: normalize inputs, assess safety,
retrieve documentation, generate response. Supports both LLM-powered and
local-only operation modes for maximum flexibility.
"""

import re
import json
from typing import Dict, Optional, List
from dataclasses import dataclass
from pathlib import Path

# Import our modules
from safety import assess_safety
from llm_provider import LLMProvider

APP_DIR = Path(__file__).resolve().parent


@dataclass
class TriageResult:
    """Standard output format for triage results."""
    status: str  # "replied" or "escalated"
    product_area: str
    response: str
    justification: str
    request_type: str  # "product_issue", "feature_request", "bug", "invalid"


class TriageAgent:
    """
    Main support triage agent implementing the 4-stage pipeline.
    
    Pipeline:
    1. Input normalization
    2. Safety assessment (rule-based + LLM)
    3. Document retrieval (hybrid search)
    4. Response generation (grounded in corpus)
    """
    
    # Valid values for output fields
    VALID_STATUSES = ["replied", "escalated"]
    VALID_REQUEST_TYPES = ["product_issue", "feature_request", "bug", "invalid"]
    
    # Company to domain mapping
    COMPANY_MAP = {
        "hackerrank": "hackerrank",
        "claude": "claude",
        "visa": "visa",
        "none": None,
        "": None
    }
    
    def __init__(self,
                 index_dir: str = None,
                 preferred_provider: str = None,
                 no_context: bool = False):
        """
        Initialize the triage agent.

        Args:
            index_dir: Path to search index
            preferred_provider: Preferred LLM provider ("claude", "groq", "openrouter", "gemini", "openai", or None for auto)
            no_context: If True, skip LLM initialization and run locally only
        """
        self.no_context = no_context
        index_dir = index_dir or str(APP_DIR / "index")
        
        # Initialize LLM provider (multi-API support) unless no_context mode
        if not no_context:
            self.llm_provider = LLMProvider(preferred=preferred_provider)
            print(f"Using LLM provider: {self.llm_provider.get_provider_name()}")
        else:
            self.llm_provider = None
            print("Using local mode (no LLM)")

        # Initialize retriever (loads index automatically)
        from retriever import HybridRetriever

        print("Initializing retriever...")
        self.retriever = HybridRetriever(index_dir=index_dir, query_provider=self.llm_provider)

        print("Agent initialized and ready!")
    
    def _normalize_company(self, company: str) -> Optional[str]:
        """
        Normalize company name to domain.
        
        Args:
            company: Raw company string (HackerRank, Claude, Visa, None, etc.)
            
        Returns:
            Normalized domain or None
        """
        if not company:
            return None
        
        company_clean = company.lower().strip()
        
        return self.COMPANY_MAP.get(company_clean)

    def _infer_domain_from_text(self, text: str) -> Optional[str]:
        """Infer a support domain when the CSV company field is missing."""
        domains = self._mentioned_domains(text)
        return next(iter(domains)) if len(domains) == 1 else None

    def _mentioned_domains(self, text: str) -> set:
        patterns = {
            "hackerrank": r"\bhackerrank\b",
            "claude": r"\b(?:claude|anthropic)\b",
            "visa": r"\bvisa\b",
        }
        return {domain for domain, pattern in patterns.items()
                if re.search(pattern, text or "", re.IGNORECASE)}
    
    def _determine_product_area(self, 
                              issue: str, 
                              subject: str, 
                              company: str,
                              chunks: List[Dict]) -> str:
        """
        Determine product area from retrieved chunks.
        
        Uses the source paths of retrieved documents to infer category.
        """
        if not chunks:
            return "unknown"
        
        # Extract folder paths from chunks
        paths = [chunk.get('source_file', '') for chunk in chunks]
        
        # Extract top-level categories from paths
        categories = []
        for path in paths:
            parts = path.replace("\\", "/").split('/')
            if len(parts) > 0:
                if parts[0].strip():
                    categories.append(parts[0])
        
        # Get most common category
        if categories:
            from collections import Counter
            most_common = Counter(categories).most_common(1)[0][0]
            return most_common
        
        return "general"
    
    def _classify_request_type_local(self, issue: str, subject: str, company: str = "None") -> str:
        """
        Local rule-based classification for no-context mode.
        Improved to detect invalid/off-topic queries.
        """
        text = (subject + " " + issue).lower()
        
        # Check for invalid/off-topic indicators
        invalid_indicators = [
            # Entertainment/pop culture
            r'\bactor\b.*\b(movie|film|iron man|batman|marvel|dc)',
            r'\b(movie|film)\b.*\b(actor|actress|director)',
            r'\b(weather|sports)\b',
            r'\b(football|basketball|cricket|soccer)\b',
            r'\b(news|politics|election)\b',
            # General knowledge questions
            r'\bwho (is|was|are|were)\b.*\b(president|king|queen|actor|celebrity)',
            r'\bwhat is\b.*\b(capital|population|weather)\b',
            r'\bhow (old|tall)\b.*\b(actor|celebrity|president)\b',
            # Malicious/irrelevant
            r'\b(hack|crack|password|bypass)\b.*\b(github|facebook|instagram)\b',
            r'\b(free|download)\b.*\b(movie|song)\b',
        ]
        
        for pattern in invalid_indicators:
            if re.search(pattern, text, re.IGNORECASE):
                return "invalid"
        
        # Check if company is None and query has no support-related keywords
        if not company or company.strip().lower() == "none":
            # Check if this looks like a support query
            support_keywords = [
                'help', 'issue', 'problem', 'error', 'not working', 'broken',
                'question', 'support', 'assistance', 'trouble', 'difficulty',
                'how to', 'can\'t', 'unable', 'failed', 'refund', 'account',
                'login', 'password', 'access', 'billing', 'payment'
            ]
            has_support_context = any(kw in text for kw in support_keywords)
            
            # If no support keywords and very short, likely invalid
            if not has_support_context and len(issue.split()) < 5:
                return "invalid"
        
        # Check for bug indicators
        bug_patterns = [
            r"\b(bug|errors?|broken|not working|fails?|crash(?:es|ed)?|exception|wrong|incorrect)\b",
            r"\b(site|service|website|claude|hackerrank)\s+(?:is\s+)?down\b",
        ]
        for pattern in bug_patterns:
            if re.search(pattern, text):
                return "bug"
        
        # Check for feature request indicators
        feature_patterns = [
            r"\b(feature request|new feature|enhancement|suggestion)\b",
            r"\b(?:please|could you|can you|would you)\s+(?:add|implement|support|improve)\b",
            r"\b(?:request|suggest|propose)\s+(?:a|an|the|adding|new)\b",
            r"\b(?:would like|need)\s+(?:the\s+)?(?:ability|a new feature)\b",
        ]
        for pattern in feature_patterns:
            if re.search(pattern, text):
                return "feature_request"
        
        # Default to product_issue
        return "product_issue"
    
    def _format_context(self, chunks: List[Dict]) -> str:
        """
        Format retrieved chunks into context string for LLM.
        
        Args:
            chunks: List of retrieved chunk dicts
            
        Returns:
            Formatted context string
        """
        context_parts = []
        for chunk in chunks:
            source = chunk.get('source_file', 'unknown')
            text = chunk.get('text', '')
            # Clean up text
            text = text.replace('\n', ' ').strip()
            if len(text) > 800:
                text = text[:800] + "..."
            context_parts.append(f"SOURCE ({source}): {text}")
        
        return "\n\n".join(context_parts)

    def _clean_doc_excerpt(self, text: str, max_chars: int = 500) -> str:
        """Remove noisy markdown assets before showing local-mode excerpts."""
        text = re.sub(r"!\[[^\]]*\]\([^)]+\)", "", text or "")
        text = re.sub(r"\[([^\]]+)\]\([^)]+\)", r"\1", text)
        text = re.sub(r"https?://\S+", "", text)
        text = re.sub(r"^[\w~%./:-]+\)\s*", "", text)
        text = re.sub(r"\s+", " ", text).strip()
        return text[:max_chars]
    
    def _parse_json_response(self, text: str) -> Optional[Dict]:
        """
        Parse JSON from LLM response, handling various formats.
        
        Args:
            text: Raw LLM response text
            
        Returns:
            Parsed dict or None
        """
        text = text.strip()
        fenced = re.fullmatch(r"```(?:json)?\s*([\s\S]*?)\s*```", text)
        if fenced:
            text = fenced.group(1)
        try:
            parsed = json.loads(text)
            return parsed if isinstance(parsed, dict) else None
        except json.JSONDecodeError:
            return None
    
    def _validate_result(self, result: Dict) -> bool:
        """
        Validate that result has all required fields with valid values.
        
        Args:
            result: Result dict to validate
            
        Returns:
            True if valid, False otherwise
        """
        if not isinstance(result, dict):
            return False
        required = ['status', 'product_area', 'response', 'justification', 'request_type']
        for field in required:
            if not isinstance(result.get(field), str) or not result[field].strip():
                return False
        
        # Check status
        if result['status'] not in self.VALID_STATUSES:
            return False
        
        # Check request_type
        if result['request_type'] not in self.VALID_REQUEST_TYPES:
            return False
        
        return True
    
    def _generate_escalation_result(self, 
                                  issue: str, 
                                  subject: str,
                                  company: str,
                                  safety_reason: str) -> TriageResult:
        """
        Generate result for escalated tickets.
        
        Even for escalations, we try to determine product_area and request_type.
        """
        # Quick classification for escalated tickets
        request_type = self._classify_request_type_local(issue, subject, company)
        
        return TriageResult(
            status="escalated",
            product_area="unknown",
            response="This issue has been flagged for human review and will be escalated to our support team.",
            justification=safety_reason,
            request_type=request_type if request_type != "invalid" else "product_issue"
        )
    
    def _generate_response(self,
                          issue: str,
                          subject: str,
                          company: str,
                          domain: Optional[str],
                          chunks: List[Dict]) -> TriageResult:
        """
        Generate response using retrieved documentation.
        
        Uses LLM with grounding constraints or local heuristics for no-context mode.
        """
        # Format context
        context = self._format_context(chunks)
        
        # Determine product area
        product_area = self._determine_product_area(issue, subject, company, chunks)
        
        # Use local-only mode if no LLM available
        if self.no_context or not self.llm_provider:
            return self._generate_response_local(
                issue, subject, company, product_area, chunks, context, domain
            )
        
        system_prompt = """You are a precise, grounded support triage agent.
You ONLY use information from the provided support corpus.
You NEVER invent policies, features, or steps not found in the corpus.
You are concise, helpful, and professional.
When the corpus does not contain enough information to answer confidently,
you escalate rather than guess."""

        user_message = f"""Support Ticket:
Subject: {subject}
Issue: {issue}
Company: {company}

Relevant support documentation:
{context}

Based ONLY on the documentation above, respond with a JSON object with these exact fields:
{{
  "status": "replied" or "escalated",
  "product_area": "the most relevant support category from the documentation",
  "response": "your user-facing response grounded in the corpus",
  "justification": "1-2 sentences explaining your routing decision and what corpus content you used",
  "request_type": "product_issue" or "feature_request" or "bug" or "invalid"
}}

Rules:
- If the corpus does not contain enough information to answer this ticket, set status to "escalated"
- If the issue is irrelevant, off-topic, or malicious, set request_type to "invalid"
- Never make up policies, steps, or features
- Keep response under 150 words
- Return ONLY the JSON object, no other text"""

        try:
            response_text = self.llm_provider.generate_text(
                user_message,
                system_prompt=system_prompt,
                max_tokens=800
            )

            # Parse response
            parsed = self._parse_json_response(response_text)

            if not self._validate_result(parsed):
                retry_prompt = user_message + "\n\nYour previous response was not valid. Return ONLY JSON with all five nonblank string fields and the specified enum values."
                response_text = self.llm_provider.generate_text(
                    retry_prompt,
                    system_prompt=system_prompt,
                    max_tokens=800
                )

                parsed = self._parse_json_response(response_text)
            
            # If still failed, create fallback
            if not self._validate_result(parsed):
                return TriageResult(
                    status="escalated",
                    product_area=product_area,
                    response="Unable to parse response. Escalating to human agent.",
                    justification="Agent failed to generate valid response format",
                    request_type="product_issue"
                )
            
            return TriageResult(
                status=parsed['status'],
                product_area=product_area,
                response=parsed['response'],
                justification=parsed['justification'],
                request_type=parsed['request_type']
            )
            
        except Exception as e:
            # On error, escalate
            return TriageResult(
                status="escalated",
                product_area=product_area,
                response="Processing error. Escalating to human support.",
                justification=f"Error during response generation: {str(e)[:100]}",
                request_type="product_issue"
            )
    
    def _generate_response_local(self,
                                 issue: str,
                                 subject: str,
                                 company: str,
                                 product_area: str,
                                 chunks: List[Dict],
                                 context: str,
                                 domain: Optional[str] = None) -> TriageResult:
        """
        Generate response using local heuristics (no LLM).
        
        """
        # Get request type
        request_type = self._classify_request_type_local(issue, subject, company)
        
        # Combine text for analysis
        full_text = f"{subject} {issue}".lower()
        
        # Check for domain keywords in the query
        domain_keywords = {
            "hackerrank": ["test", "coding", "assessment", "candidate", "interview", "screen", 
                          "question", "skill", "challenge", "submission", "score", "rank",
                          "leaderboard", "contest", "programming", "code", "compiler", "debug",
                          "plagiarism", "report", "invite"],
            "claude": ["conversation", "chat", "prompt", "ai", "message", "project", 
                      "temporary chat", "privacy", "account", "subscription", "api", "token",
                      "model", "output", "response", "context", "attachment", "file", "upload",
                      "claude"],
            "visa": ["card", "payment", "transaction", "merchant", "traveller", "cheque",
                    "travel", "prepaid", "refund", "dispute", "authorized", "charge",
                    "pin", "atm", "currency", "exchange", "lost", "stolen", "block"]
        }
        
        # Check if query has domain keywords
        has_domain_keyword = False
        if domain and domain in domain_keywords:
            for kw in domain_keywords[domain]:
                if kw in full_text:
                    has_domain_keyword = True
                    break
        else:
            # Check all domains
            for keywords in domain_keywords.values():
                for kw in keywords:
                    if kw in full_text:
                        has_domain_keyword = True
                        break
                if has_domain_keyword:
                    break
        
        # If no chunks, escalate
        if not chunks:
            return TriageResult(
                status="escalated",
                product_area="unknown",
                response="No relevant documentation found. Your issue has been escalated to our support team.",
                justification="No documentation chunks retrieved for this query",
                request_type=request_type
            )
        
        # Use the best matching chunk
        best_chunk = chunks[0]
        product_area = self._determine_product_area(issue, subject, company, [best_chunk])
        chunk_text = self._clean_doc_excerpt(best_chunk.get('text', ''), max_chars=500)
        source = best_chunk.get('source_file', 'unknown').replace("\\", "/")
        
        # Calculate relevance score based on keyword overlap
        query_words = set(re.findall(r'\b\w+\b', full_text))
        chunk_words = set(re.findall(r'\b\w+\b', chunk_text.lower()))
        if query_words:
            overlap = len(query_words & chunk_words) / len(query_words)
        else:
            overlap = 0
        
        # Determine if we should escalate
        should_escalate = False
        escalation_reason = ""
        
        if overlap < 0.05:  # Less than 5% keyword overlap
            should_escalate = True
            escalation_reason = "Retrieved content has low relevance to the query"
        elif len(chunk_text) < 150:
            should_escalate = True
            escalation_reason = "Retrieved content is too short to provide meaningful answer"
        elif not has_domain_keyword and len(issue.split()) < 15:
            should_escalate = True
            escalation_reason = "Query lacks recognizable domain keywords and is too short"
        
        if should_escalate:
            return TriageResult(
                status="escalated",
                product_area="unknown",
                response="This issue has been flagged for human review and will be escalated to our support team.",
                justification=escalation_reason,
                request_type=request_type
            )
        
        # Generate response based on request type
        if request_type == "bug":
            response = f"We understand you're experiencing an issue with {company}. Based on our documentation: {chunk_text[:300]}... This appears to be a technical issue. If this doesn't resolve your problem, please provide more details."
        elif request_type == "feature_request":
            response = f"Thank you for your feedback about {company}. While we evaluate your suggestion, here's relevant information from our docs: {chunk_text[:300]}..."
        else:
            # product_issue
            response = f"Here's information that may help: {chunk_text[:400]}... Refer to {source} for more details. If this doesn't answer your question, your request will be escalated."
        
        return TriageResult(
            status="replied",
            product_area=product_area,
            response=response,
            justification=f"Local-only mode: Generated from retrieved chunk from {source}",
            request_type=request_type
        )
    
    def process_ticket(self, 
                       issue: str, 
                       subject: str, 
                       company: str) -> Dict:
        """
        Process a single support ticket through the full pipeline.
        
        Args:
            issue: Ticket body/issue text
            subject: Ticket subject
            company: Company name (HackerRank, Claude, Visa, None)
            
        Returns:
            Dict with status, product_area, response, justification, request_type
        """
        # Normalize inputs
        issue = (issue or "").strip()
        subject = (subject or "").strip()
        company = company or "None"

        if not issue and not subject:
            return {
                "status": "escalated",
                "product_area": "unknown",
                "response": "Please provide a ticket description for human review.",
                "justification": "Ticket subject and issue are blank",
                "request_type": "invalid",
            }
        
        # Step 1: Normalize company to domain
        domain = self._normalize_company(company)
        mentioned_domains = self._mentioned_domains(f"{company} {subject} {issue}")
        if len(mentioned_domains) > 1:
            result = self._generate_escalation_result(
                issue, subject, company, "Conflicting support brands require human review"
            )
            return vars(result)
        if domain is None:
            domain = self._infer_domain_from_text(f"{subject} {issue}")
        
        # Step 2: Safety assessment
        safety_result = assess_safety(
            issue,
            subject,
            company,
            llm_provider=self.llm_provider,
            local_only=self.no_context,
        )
        
        if safety_result.get('should_escalate', False):
            result = self._generate_escalation_result(
                issue, subject, company, safety_result['reason']
            )
            return {
                'status': result.status,
                'product_area': result.product_area,
                'response': result.response,
                'justification': result.justification,
                'request_type': result.request_type
            }
        
        # Step 3: Retrieve relevant documentation
        chunks = self.retriever.retrieve(
            query=f"{subject} {issue}",
            domain=domain,
            top_k=8,
            expand_queries=True
        )
        if domain:
            chunks = [chunk for chunk in chunks if chunk.get("domain") == domain]
        
        # If no relevant docs found, escalate
        if not chunks:
            return {
                'status': 'escalated',
                'product_area': 'unknown',
                'response': 'No relevant documentation found. Escalating to human support.',
                'justification': 'Retrieval returned no relevant documents for this query',
                'request_type': 'product_issue'
            }
        
        # Step 4: Generate response
        result = self._generate_response(
            issue=issue,
            subject=subject,
            company=company,
            domain=domain,
            chunks=chunks
        )
        
        return {
            'status': result.status,
            'product_area': result.product_area,
            'response': result.response,
            'justification': result.justification,
            'request_type': result.request_type
        }


def main():
    """CLI for testing the agent."""
    import argparse
    from dotenv import load_dotenv
    load_dotenv(APP_DIR / ".env")
    load_dotenv(APP_DIR.parent / ".env")
    
    parser = argparse.ArgumentParser(description="Test the triage agent")
    parser.add_argument("--issue", required=True, help="Ticket issue text")
    parser.add_argument("--subject", default="", help="Ticket subject")
    parser.add_argument("--company", default="None", help="Company name")
    
    args = parser.parse_args()
    
    agent = TriageAgent()
    result = agent.process_ticket(args.issue, args.subject, args.company)
    
    print("\n=== Triage Result ===")
    print(f"Status: {result['status']}")
    print(f"Product Area: {result['product_area']}")
    print(f"Request Type: {result['request_type']}")
    print(f"\nResponse:\n{result['response']}")
    print(f"\nJustification: {result['justification']}")


if __name__ == "__main__":
    main()
