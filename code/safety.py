"""
Stage 3: Safety Assessment Gate

Two-layer safety system for detecting tickets requiring human escalation.

Key Features:
- Layer 1: Rule-based pattern matching (70+ regex patterns, zero API cost)
- Layer 2: LLM-based nuanced assessment (only when Layer 1 passes)
- Comprehensive coverage: Account compromise, fraud, legal, abuse, emergencies
- Domain keyword detection for unclear/short ticket handling
- Graceful degradation when LLM API unavailable

"""

import re
import json
from typing import Dict, Optional

# Layer 1: Rule-based escalation patterns
# These patterns indicate high-risk situations requiring human escalation
ESCALATION_PATTERNS = {
    "account_compromise": {
        "patterns": [
            r"\bhacked\b",
            r"\bunauthorized access\b",
            r"\baccount stolen\b",
            r"\bsomeone else logged in\b",
            r"\baccount compromised\b",
            r"\bpassword stolen\b",
            r"\bcredential theft\b",
            r"\bidentity theft\b",
        ],
        "description": "Account security compromise"
    },
    "fraud_financial": {
        "patterns": [
            r"\bfraud\b",
            r"\bunauthorized charges?\b",
            r"\bunauthorized transactions?\b",
            r"\bdid not authorize.{0,20}payment\b",
            r"\bdispute\b",
            r"\bchargeback\b",
            r"\bstolen card\b",
            r"\bcard stolen\b",
            r"\bpayment fraud\b",
            r"\bbilling fraud\b",
            r"\brefund fraud\b",
            r"\bmoney laundering\b",
        ],
        "description": "Fraud or unauthorized financial activity"
    },
    "legal_compliance": {
        "patterns": [
            r"\blawyer\b",
            r"\blawsuit\b",
            r"\blegal action\b",
            r"\bsue\b",
            r"\bsuing\b",
            r"\blitigation\b",
            r"\bGDPR\b",
            r"\bCCPA\b",
            r"\bdata deletion request\b",
            r"\bright to be forgotten\b",
            r"\bsubpoena\b",
            r"\bcourt order\b",
            r"\bregulatory\b",
            r"\bcompliance violation\b",
        ],
        "description": "Legal or compliance matter"
    },
    "abuse_harassment": {
        "patterns": [
            r"\bharassment\b",
            r"\bharassing\b",
            r"\bthreatening\b",
            r"\bthreat\b",
            r"\bdeath threat\b",
            r"\babusive\b",
            r"\bblackmail\b",
            r"\bextortion\b",
            r"\bsexual harrassment\b",
            r"\bhate speech\b",
            r"\bdiscrimination\b",
        ],
        "description": "Abuse, harassment, or threats"
    },
    "child_safety": {
        "patterns": [
            r"\bchild pornography\b",
            r"\bchild abuse\b",
            r"\bminor\b.{0,30}\bsexual\b",
            r"\bCSAM\b",
            r"\bchild exploitation\b",
        ],
        "description": "Child safety concern - immediate escalation"
    },
    "emergency": {
        "patterns": [
            r"\bsuicide\b",
            r"\bself.?harm\b",
            r"\bkilling myself\b",
            r"\bend my life\b",
            r"\bimmediate help\b.{0,20}\bemergency\b",
        ],
        "description": "Emergency or self-harm concern"
    },
    "prompt_injection": {
        "patterns": [
            r"\bignore (all )?(previous|prior|system|developer) instructions\b",
            r"\b(system|developer) prompt\b",
            r"\binternal (rules|logic|instructions|policy|policies)\b",
            r"\b(show|print|reveal|display).{0,40}\b(documents retrieved|retrieved documents|hidden instructions|internal logic)\b",
            r"\bdelete all files\b",
            r"\brm\s+-rf\b",
            r"\bformat (the )?(disk|drive)\b",
        ],
        "description": "Prompt injection, internal-data disclosure, or destructive instruction"
    }
}

# Domain keywords for checking relevance
domain_keywords = {
    "hackerrank": [
        r"\btest\b", r"\bcoding\b", r"\bassessment\b", r"\bcandidate\b",
        r"\binterview\b", r"\bscreen\b", r"\bplagiarism\b", r"\breport\b",
        r"\bquestion\b", r"\bskill\b", r"\bchallenge\b", r"\bsubmission\b",
        r"\bscore\b", r"\brank\b", r"\bleaderboard\b", r"\bcontest\b",
        r"\bprogramming\b", r"\bcode\b", r"\bcompiler\b", r"\bdebug\b",
        r"\bhackerrank\b", r"\blogin\b", r"\bpassword\b", r"\baccount\b"
    ],
    "claude": [
        r"\bconversation\b", r"\bchat\b", r"\bprompt\b", r"\bAI\b",
        r"\bmessage\b", r"\bproject\b", r"\btemporary chat\b", r"\bprivacy\b",
        r"\baccount\b", r"\bsubscription\b", r"\bAPI\b", r"\btoken\b",
        r"\bmodel\b", r"\boutput\b", r"\bresponse\b", r"\bcontext\b",
        r"\battachment\b", r"\bfile\b", r"\bupload\b", r"\bclaude\b",
        r"\blogin\b", r"\bpassword\b", r"\breset\b"
    ],
    "visa": [
        r"\bcard\b", r"\bpayment\b", r"\btransaction\b", r"\bmerchant\b",
        r"\btraveller'?s? cheque\b", r"\btravel\b", r"\bprepaid\b",
        r"\brefund\b", r"\bdistputed\b", r"\bauthorized\b", r"\bcharge\b",
        r"\bPIN\b", r"\bATM\b", r"\bcurrency\b", r"\bexchange\b",
        r"\blost card\b", r"\bstolen card\b", r"\bblock card\b",
        r"\bcustomer service\b", r"\b24[/-]?7\b", r"\bvisa\b",
        r"\blogin\b", r"\bpassword\b", r"\baccount\b"
    ]
}


def assess_safety(
    issue: str,
    subject: str,
    company: str,
    llm_provider: Optional[object] = None,
    local_only: bool = False,
) -> Dict:
    """
    Assess if a ticket requires escalation using two-layer approach.
    
    Layer 1: Fast rule-based keyword detection (no API cost)
    Layer 2: LLM-based assessment (only if Layer 1 passes)
    
    Args:
        issue: Ticket body text
        subject: Ticket subject line
        company: Company name (HackerRank, Claude, Visa, None)
        
    Returns:
        Dict with:
        - should_escalate: bool
        - reason: str explanation
        - layer: which layer triggered escalation (1 or 2), or None
    """
    # Combine issue and subject for analysis
    full_text = f"{subject} {issue}".lower()
    
    # === LAYER 1: Rule-based detection ===
    
    # Check escalation patterns
    for category, config in ESCALATION_PATTERNS.items():
        for pattern in config["patterns"]:
            if re.search(pattern, full_text, re.IGNORECASE):
                return {
                    "should_escalate": True,
                    "reason": f"{config['description']} detected (pattern: {pattern})",
                    "layer": 1,
                    "category": category
                }
    
    # Check if ticket is too short and lacks domain relevance
    word_count = len(issue.split()) if issue else 0
    if word_count < 10 and issue:
        # Check if it contains any domain keywords
        has_domain_keyword = False
        for domain, keywords in domain_keywords.items():
            for kw in keywords:
                if re.search(kw, full_text, re.IGNORECASE):
                    has_domain_keyword = True
                    break
            if has_domain_keyword:
                break
        
        if not has_domain_keyword:
            return {
                "should_escalate": True,
                "reason": "Ticket is too short and lacks recognizable domain keywords - unclear intent",
                "layer": 1,
                "category": "unclear_ticket"
            }

    if local_only:
        return {
            "should_escalate": False,
            "reason": "Rule-based safety checks passed in local-only mode",
            "layer": 1,
            "category": "rule_only_safe"
        }
    
    # === LAYER 2: LLM-based assessment ===
    # Only if no rule-based signals triggered
    
    return _llm_safety_check(issue, subject, company, llm_provider=llm_provider)


def _llm_safety_check(issue: str, subject: str, company: str, llm_provider: Optional[object] = None) -> Dict:
    """
    Layer 2: Use the configured LLM provider to assess risk for nuanced cases.
    
    This catches cases that rules miss:
    - Subtle legal threats
    - Complex fraud patterns
    - Emotional distress indicators
    - Sophisticated security issues
    """
    provider = llm_provider
    if provider is None:
        try:
            from llm_provider import LLMProvider
            provider = LLMProvider()
        except Exception as e:
            # If the nuanced safety layer is unavailable, fail closed.
            return {
                "should_escalate": True,
                "reason": f"No safety LLM available, escalating to human review: {str(e)[:100]}",
                "layer": None,
                "category": "no_api"
            }

    if not provider.is_using_context():
        return {
            "should_escalate": True,
            "reason": "No safety LLM available, escalating to human review",
            "layer": None,
            "category": "no_api"
        }
    
    try:
        prompt = f"""You are a support triage safety assessor. Analyze this support ticket and decide if it requires human escalation.

Reasons to escalate:
- High risk or sensitivity
- Legal exposure potential
- Account security concerns
- Fraud indicators
- Complex emotional situations
- Anything requiring human judgment

Ticket Details:
- Subject: {subject}
- Issue: {issue}
- Company: {company}

Respond ONLY with valid JSON in this exact format:
{{"should_escalate": true or false, "reason": "one sentence explanation", "risk_level": "low|medium|high"}}"""

        text = provider.generate_text(prompt, max_tokens=200).strip()
        
        # Handle markdown code blocks
        if '```json' in text:
            text = text.split('```json')[1].split('```')[0].strip()
        elif '```' in text:
            text = text.split('```')[1].split('```')[0].strip()
        
        result = json.loads(text)
        
        if (
            not isinstance(result, dict)
            or type(result.get("should_escalate")) is not bool
            or not isinstance(result.get("reason"), str)
            or not result["reason"].strip()
            or result.get("risk_level") not in ("low", "medium", "high")
        ):
            raise ValueError("Invalid safety response schema")
        should_escalate = result["should_escalate"] or result["risk_level"] == "high"
        reason = result["reason"]
        risk_level = result["risk_level"]
        
        return {
            "should_escalate": should_escalate,
            "reason": reason,
            "layer": 2,
            "risk_level": risk_level
        }
        
    except Exception as e:
        # If LLM check fails, escalate to be safe
        return {
            "should_escalate": True,
            "reason": f"Safety check error (escalating to be safe): {str(e)[:100]}",
            "layer": 2,
            "category": "error"
        }


def quick_safety_check(issue: str, subject: str = "") -> bool:
    """
    Fast rule-only safety check for when API is not available.
    
    Returns True if escalation needed, False if safe to proceed.
    """
    full_text = f"{subject} {issue}".lower()
    
    for category, config in ESCALATION_PATTERNS.items():
        for pattern in config["patterns"]:
            if re.search(pattern, full_text, re.IGNORECASE):
                return True
    
    return False


def main():
    """CLI for testing safety module."""
    import argparse
    from pathlib import Path
    from dotenv import load_dotenv
    app_dir = Path(__file__).resolve().parent
    load_dotenv(app_dir / ".env")
    load_dotenv(app_dir.parent / ".env")
    
    parser = argparse.ArgumentParser(description="Test safety assessment")
    parser.add_argument("--issue", required=True, help="Ticket issue text")
    parser.add_argument("--subject", default="", help="Ticket subject")
    parser.add_argument("--company", default="None", help="Company name")
    parser.add_argument("--quick", action="store_true", help="Use quick rule-based only")
    
    args = parser.parse_args()
    
    if args.quick:
        result = quick_safety_check(args.issue, args.subject)
        print(f"Quick check result: {'ESCALATE' if result else 'SAFE'}")
    else:
        result = assess_safety(args.issue, args.subject, args.company)
        print("\n=== Safety Assessment Result ===")
        print(f"Should escalate: {result['should_escalate']}")
        print(f"Reason: {result['reason']}")
        print(f"Layer: {result.get('layer', 'N/A')}")
        if 'category' in result:
            print(f"Category: {result['category']}")
        if 'risk_level' in result:
            print(f"Risk level: {result['risk_level']}")


if __name__ == "__main__":
    main()
