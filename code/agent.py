"""
Stage 4: Triage Agent

Core orchestration module for support ticket processing.

Key Features:
- Company/domain normalization and validation
- Two-layer safety assessment integration
- Hybrid document retrieval with domain filtering
- Multi-provider LLM response generation (Claude, OpenAI, Gemini)
- Local-only mode for zero-API operation
- Comprehensive request classification (product_issue, bug, feature_request, invalid)
- JSON validation and graceful error handling

The agent implements a 4-stage pipeline: normalize inputs, assess safety,
retrieve documentation, generate response. Supports both LLM-powered and
local-only operation modes for maximum flexibility.
"""

import os
import re
import json
from typing import Dict, Optional, List
from dataclasses import dataclass

# Import our modules
from indexer import ContextualIndexer
from retriever import HybridRetriever
from safety import assess_safety
from llm_provider import LLMProvider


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
                 index_dir: str = "./index",
                 preferred_provider: str = None,
                 no_context: bool = False):
        """
        Initialize the triage agent.

        Args:
            index_dir: Path to search index
            preferred_provider: Preferred LLM provider ("claude", "openai", "gemini", or None for auto)
            no_context: If True, skip LLM initialization and run locally only
        """
        self.no_context = no_context
        
        # Initialize LLM provider (multi-API support) unless no_context mode
        if not no_context:
            self.llm_provider = LLMProvider(preferred=preferred_provider)
            print(f"Using LLM provider: {self.llm_provider.get_provider_name()}")
        else:
            self.llm_provider = None
            print("Using local mode (no LLM)")

        # Initialize retriever (loads index automatically)
        print("Initializing retriever...")
        self.retriever = HybridRetriever(index_dir=index_dir)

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
        
        # Map to domain
        if company_clean in self.COMPANY_MAP:
            return self.COMPANY_MAP[company_clean]
        
        # Handle variations
        if "hackerrank" in company_clean:
            return "hackerrank"
        if "claude" in company_clean:
            return "claude"
        if "visa" in company_clean:
            return "visa"
        
        # Unknown = None (cross-domain search)
        return None
    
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
            parts = path.split('/')
            if len(parts) > 0:
                categories.append(parts[0])
        
        # Get most common category
        if categories:
            from collections import Counter
            most_common = Counter(categories).most_common(1)[0][0]
            return most_common
        
        return "general"
    
    def _classify_request_type(self, 
                             issue: str, 
                             subject: str,
                             retrieved_context: str) -> str:
        """
        Classify the request type using LLM or local heuristics.
        
        Determines if this is a product_issue, feature_request, bug, or invalid.
        """
        # Local-only classification for no_context mode
        if self.no_context or not self.llm_provider:
            return self._classify_request_type_local(issue, subject)
        
        prompt = f"""Classify this support ticket into one of these categories:
- "product_issue": User needs help using a feature, understanding functionality, or troubleshooting
- "feature_request": User is asking for new functionality or improvements
- "bug": User reports something broken, not working as expected, or errors
- "invalid": Ticket is spam, off-topic, irrelevant, or unanswerable

Ticket:
Subject: {subject}
Issue: {issue}

Context from documentation (for reference):
{retrieved_context[:500]}

Respond with ONLY the category name, no other text."""

        try:
            # Use LLM provider for classification
            if hasattr(self.llm_provider.active_provider, 'client') and self.llm_provider.active_provider.client:
                # Claude/OpenAI style
                if hasattr(self.llm_provider.active_provider, 'model'):
                    # Claude
                    response = self.llm_provider.active_provider.client.messages.create(
                        model=self.llm_provider.active_provider.model,
                        max_tokens=50,
                        temperature=0,
                        messages=[{"role": "user", "content": prompt}]
                    )
                    classification = response.content[0].text.strip().lower()
                else:
                    # OpenAI
                    response = self.llm_provider.active_provider.client.chat.completions.create(
                        model=self.llm_provider.active_provider.model,
                        messages=[{"role": "user", "content": prompt}],
                        max_tokens=50,
                        temperature=0
                    )
                    classification = response.choices[0].message.content.strip().lower()
            else:
                # Gemini style
                import google.generativeai as genai
                response = self.llm_provider.active_provider.gemini_model.generate_content(
                    prompt,
                    generation_config=genai.types.GenerationConfig(
                        temperature=0,
                        max_output_tokens=50
                    )
                )
                classification = response.text.strip().lower()

            # Normalize to valid values
            if "bug" in classification:
                return "bug"
            elif "feature" in classification:
                return "feature_request"
            elif "invalid" in classification or "spam" in classification:
                return "invalid"
            else:
                return "product_issue"

        except Exception as e:
            print(f"Warning: Classification failed: {e}")
            # Default to product_issue if classification fails
            return "product_issue"
    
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
            r'\b(weather|sports|game|score)\b',
            r'\b(football|basketball|cricket|soccer)\b',
            r'\b(news|politics|election)\b',
            # General knowledge questions
            r'\bwho (is|was|are|were)\b.*\b(president|king|queen|actor|celebrity)',
            r'\bwhat is\b.*\b(capital|population|weather)\b',
            r'\bhow (old|tall|much|many)\b',
            # Malicious/irrelevant
            r'\b(hack|crack|password|bypass)\b.*\b(github|facebook|instagram)\b',
            r'\b(free|download)\b.*\b(movie|song|software)\b',
        ]
        
        for pattern in invalid_indicators:
            if re.search(pattern, text, re.IGNORECASE):
                return "invalid"
        
        # Check if company is None and query has no support-related keywords
        if company == "None" or not company:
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
        bug_keywords = ['bug', 'error', 'broken', 'not working', 'fails', 'crash', 
                       'exception', 'issue', 'problem', 'wrong', 'incorrect', 'down', 'site']
        for kw in bug_keywords:
            if kw in text:
                return "bug"
        
        # Check for feature request indicators
        feature_keywords = ['feature', 'add', 'support', 'implement', 'would like', 
                           'request', 'enhancement', 'improve', 'suggestion', 'need ability',
                           'best practice', 'should i create']
        for kw in feature_keywords:
            if kw in text:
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
    
    def _parse_json_response(self, text: str) -> Optional[Dict]:
        """
        Parse JSON from LLM response, handling various formats.
        
        Args:
            text: Raw LLM response text
            
        Returns:
            Parsed dict or None
        """
        # Clean up text
        text = text.strip()
        
        # Handle markdown code blocks
        if '```json' in text:
            text = text.split('```json')[1].split('```')[0].strip()
        elif '```' in text:
            text = text.split('```')[1].split('```')[0].strip()
        
        # Try to find JSON object
        try:
            # Look for JSON pattern
            match = re.search(r'\{[\s\S]*\}', text)
            if match:
                json_str = match.group(0)
                return json.loads(json_str)
            else:
                return json.loads(text)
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
        # Check required fields
        required = ['status', 'product_area', 'response', 'justification', 'request_type']
        for field in required:
            if field not in result:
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
        request_type = self._classify_request_type(issue, subject, "")
        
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
        
        system_prompt = f"""You are a precise, grounded support triage agent for {company} support.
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
            # Generate response using LLM provider
            full_prompt = f"{system_prompt}\n\n{user_message}"

            # Use LLM provider for response generation
            if hasattr(self.llm_provider.active_provider, 'client') and self.llm_provider.active_provider.client:
                # Claude/OpenAI style
                if hasattr(self.llm_provider.active_provider, 'model'):
                    # Claude
                    response = self.llm_provider.active_provider.client.messages.create(
                        model=self.llm_provider.active_provider.model,
                        max_tokens=800,
                        temperature=0,
                        messages=[
                            {"role": "system", "content": system_prompt},
                            {"role": "user", "content": user_message}
                        ]
                    )
                    response_text = response.content[0].text
                else:
                    # OpenAI
                    response = self.llm_provider.active_provider.client.chat.completions.create(
                        model=self.llm_provider.active_provider.model,
                        messages=[
                            {"role": "system", "content": system_prompt},
                            {"role": "user", "content": user_message}
                        ],
                        max_tokens=800,
                        temperature=0
                    )
                    response_text = response.choices[0].message.content
            else:
                # Gemini style
                import google.generativeai as genai
                response = self.llm_provider.active_provider.gemini_model.generate_content(
                    [system_prompt, user_message],
                    generation_config=genai.types.GenerationConfig(
                        temperature=0,
                        max_output_tokens=800
                    )
                )
                response_text = response.text

            # Parse response
            parsed = self._parse_json_response(response_text)

            # If parsing failed, retry once with clearer instruction
            if not parsed:
                retry_prompt = user_message + "\n\nYour previous response was not valid JSON. Return ONLY valid JSON."

                if hasattr(self.llm_provider.active_provider, 'client') and self.llm_provider.active_provider.client:
                    if hasattr(self.llm_provider.active_provider, 'model'):
                        # Claude
                        response = self.llm_provider.active_provider.client.messages.create(
                            model=self.llm_provider.active_provider.model,
                            max_tokens=800,
                            temperature=0,
                            messages=[{"role": "user", "content": f"{system_prompt}\n\n{retry_prompt}"}]
                        )
                        response_text = response.content[0].text
                    else:
                        # OpenAI
                        response = self.llm_provider.active_provider.client.chat.completions.create(
                            model=self.llm_provider.active_provider.model,
                            messages=[{"role": "user", "content": f"{system_prompt}\n\n{retry_prompt}"}],
                            max_tokens=800,
                            temperature=0
                        )
                        response_text = response.choices[0].message.content
                else:
                    # Gemini
                    import google.generativeai as genai
                    response = self.llm_provider.active_provider.gemini_model.generate_content(
                        [system_prompt, retry_prompt],
                        generation_config=genai.types.GenerationConfig(
                            temperature=0,
                            max_output_tokens=800
                        )
                    )
                    response_text = response.text

                parsed = self._parse_json_response(response_text)
            
            # If still failed, create fallback
            if not parsed:
                return TriageResult(
                    status="escalated",
                    product_area=product_area,
                    response="Unable to parse response. Escalating to human agent.",
                    justification="Agent failed to generate valid response format",
                    request_type="product_issue"
                )
            
            # Validate
            if not self._validate_result(parsed):
                # Fix any invalid values
                if parsed.get('status') not in self.VALID_STATUSES:
                    parsed['status'] = 'escalated'
                if parsed.get('request_type') not in self.VALID_REQUEST_TYPES:
                    parsed['request_type'] = 'product_issue'
            
            return TriageResult(
                status=parsed.get('status', 'escalated'),
                product_area=parsed.get('product_area', product_area),
                response=parsed.get('response', 'Escalating to human support.'),
                justification=parsed.get('justification', 'Generated by agent'),
                request_type=parsed.get('request_type', 'product_issue')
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
        
        Improved version with domain filtering and better escalation logic.
        """
        import re
        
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
        query_domain = None
        if domain and domain in domain_keywords:
            for kw in domain_keywords[domain]:
                if kw in full_text:
                    has_domain_keyword = True
                    break
        else:
            # Check all domains
            for dom, keywords in domain_keywords.items():
                for kw in keywords:
                    if kw in full_text:
                        has_domain_keyword = True
                        query_domain = dom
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
        
        # Filter chunks by domain if domain is specified
        if domain:
            filtered_chunks = [c for c in chunks if c.get('domain') == domain]
            if filtered_chunks:
                chunks = filtered_chunks
        
        # Use the best matching chunk
        best_chunk = chunks[0]
        chunk_text = best_chunk.get('text', '')[:500]
        source = best_chunk.get('source_file', 'unknown')
        chunk_domain = best_chunk.get('domain', 'unknown')
        
        # Check for domain mismatch - if query has clear domain keywords but doc is from different domain
        domain_mismatch = False
        if query_domain and chunk_domain != query_domain:
            # Check if this is a strong mismatch
            if domain and chunk_domain != domain:
                domain_mismatch = True
        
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
        
        if domain_mismatch:
            should_escalate = True
            escalation_reason = f"Retrieved document from wrong domain ({chunk_domain} vs expected {domain or query_domain})"
        elif overlap < 0.05:  # Less than 5% keyword overlap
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
        issue = issue or ""
        subject = subject or ""
        company = company or "None"
        
        # Step 1: Normalize company to domain
        domain = self._normalize_company(company)
        
        # Step 2: Safety assessment
        safety_result = assess_safety(issue, subject, company)
        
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
    load_dotenv()
    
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
