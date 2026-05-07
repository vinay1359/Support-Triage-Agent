"""
LLM Provider Module - Multi-API Support

Supports:
- Anthropic Claude (claude-3-haiku, claude-3-sonnet)
- OpenAI GPT (gpt-4, gpt-3.5-turbo)
- Google Gemini (gemini-1.5-flash, gemini-2.0-flash)
- Fallback: No context generation (local only)

Priority (if multiple keys present):
1. ANTHROPIC_API_KEY (Claude - most reliable)
2. OPENAI_API_KEY (OpenAI)
3. GEMINI_API_KEY (Gemini - free tier available)

Usage:
    provider = LLMProvider()
    context = provider.generate_context(document, chunk)
"""

import os
import time
from typing import Optional, Dict, Any
from abc import ABC, abstractmethod


class BaseLLMProvider(ABC):
    """Abstract base class for LLM providers."""
    
    @abstractmethod
    def generate_context(self, full_document: str, chunk_text: str, max_retries: int = 3) -> str:
        """Generate contextual prefix for a chunk."""
        pass
    
    @abstractmethod
    def is_available(self) -> bool:
        """Check if this provider is available (API key set)."""
        pass
    
    @abstractmethod
    def get_name(self) -> str:
        """Get provider name."""
        pass


class ClaudeProvider(BaseLLMProvider):
    """Anthropic Claude provider."""
    
    def __init__(self, model: str = "claude-3-haiku-20240307"):
        self.model = model
        self.client = None
        self._init_client()
    
    def _init_client(self):
        try:
            import anthropic
            api_key = os.environ.get("ANTHROPIC_API_KEY")
            if api_key:
                self.client = anthropic.Anthropic(api_key=api_key)
        except ImportError:
            pass
    
    def is_available(self) -> bool:
        return self.client is not None and os.environ.get("ANTHROPIC_API_KEY") is not None
    
    def get_name(self) -> str:
        return f"Claude ({self.model})"
    
    def generate_context(self, full_document: str, chunk_text: str, max_retries: int = 3) -> str:
        if not self.client:
            return ""
        
        prompt = f"""You are a precise document analyst. Respond with only the requested text, no preamble.

<document>
{full_document[:8000]}
</document>

Here is the chunk we want to situate:
<chunk>
{chunk_text}
</chunk>

Give a short 1-2 sentence context that situates this chunk within the overall document.
Explain what topic it covers and where it fits. Be specific. Don't say "this chunk".
Just provide the context directly."""

        for attempt in range(max_retries):
            try:
                response = self.client.messages.create(
                    model=self.model,
                    max_tokens=100,
                    temperature=0,
                    messages=[{"role": "user", "content": prompt}]
                )
                context = response.content[0].text.strip()
                return context.strip('"')
                
            except Exception as e:
                error_str = str(e)
                if "429" in error_str or "rate_limit" in error_str.lower():
                    if attempt < max_retries - 1:
                        wait_time = (attempt + 1) * 5
                        print(f"  Rate limit hit, waiting {wait_time}s...")
                        time.sleep(wait_time)
                        continue
                print(f"  Warning: Claude context generation failed: {e}")
                return ""
        return ""


class OpenAIProvider(BaseLLMProvider):
    """OpenAI GPT provider."""
    
    def __init__(self, model: str = "gpt-3.5-turbo"):
        self.model = model
        self.client = None
        self._init_client()
    
    def _init_client(self):
        try:
            from openai import OpenAI
            api_key = os.environ.get("OPENAI_API_KEY")
            if api_key:
                self.client = OpenAI(api_key=api_key)
        except ImportError:
            pass
    
    def is_available(self) -> bool:
        return self.client is not None and os.environ.get("OPENAI_API_KEY") is not None
    
    def get_name(self) -> str:
        return f"OpenAI ({self.model})"
    
    def generate_context(self, full_document: str, chunk_text: str, max_retries: int = 3) -> str:
        if not self.client:
            return ""
        
        prompt = f"""You are a precise document analyst. Respond with only the requested text, no preamble.

<document>
{full_document[:8000]}
</document>

Here is the chunk we want to situate:
<chunk>
{chunk_text}
</chunk>

Give a short 1-2 sentence context that situates this chunk within the overall document.
Explain what topic it covers and where it fits. Be specific. Don't say "this chunk".
Just provide the context directly."""

        for attempt in range(max_retries):
            try:
                response = self.client.chat.completions.create(
                    model=self.model,
                    messages=[{"role": "user", "content": prompt}],
                    max_tokens=100,
                    temperature=0
                )
                context = response.choices[0].message.content.strip()
                return context.strip('"')
                
            except Exception as e:
                error_str = str(e)
                if "429" in error_str or "rate_limit" in error_str.lower() or "quota" in error_str.lower():
                    if attempt < max_retries - 1:
                        wait_time = (attempt + 1) * 5
                        print(f"  Rate limit hit, waiting {wait_time}s...")
                        time.sleep(wait_time)
                        continue
                print(f"  Warning: OpenAI context generation failed: {e}")
                return ""
        return ""


class GeminiProvider(BaseLLMProvider):
    """Google Gemini provider."""
    
    def __init__(self, model: str = "gemini-2.0-flash"):
        self.model = model
        self.genai = None
        self.gemini_model = None
        self._init_client()
    
    def _init_client(self):
        try:
            import google.generativeai as genai
            api_key = os.environ.get("GEMINI_API_KEY")
            if api_key:
                genai.configure(api_key=api_key)
                self.genai = genai
                self.gemini_model = genai.GenerativeModel(self.model)
        except ImportError:
            pass
    
    def is_available(self) -> bool:
        return self.gemini_model is not None and os.environ.get("GEMINI_API_KEY") is not None
    
    def get_name(self) -> str:
        return f"Gemini ({self.model})"
    
    def generate_context(self, full_document: str, chunk_text: str, max_retries: int = 3) -> str:
        if not self.gemini_model:
            return ""
        
        prompt = f"""You are a precise document analyst. Respond with only the requested text, no preamble.

<document>
{full_document[:8000]}
</document>

Here is the chunk we want to situate:
<chunk>
{chunk_text}
</chunk>

Give a short 1-2 sentence context that situates this chunk within the overall document.
Explain what topic it covers and where it fits. Be specific. Don't say "this chunk".
Just provide the context directly."""

        for attempt in range(max_retries):
            try:
                response = self.gemini_model.generate_content(
                    prompt,
                    generation_config=self.genai.types.GenerationConfig(
                        temperature=0,
                        max_output_tokens=100
                    )
                )
                context = response.text.strip()
                return context.strip('"')
                
            except Exception as e:
                error_str = str(e)
                if "429" in error_str or "quota" in error_str.lower():
                    if attempt < max_retries - 1:
                        wait_time = (attempt + 1) * 5
                        print(f"  Rate limit hit, waiting {wait_time}s...")
                        time.sleep(wait_time)
                        continue
                print(f"  Warning: Gemini context generation failed: {e}")
                return ""
        return ""


class NoContextProvider(BaseLLMProvider):
    """Fallback provider - no context generation."""
    
    def generate_context(self, full_document: str, chunk_text: str, max_retries: int = 3) -> str:
        return ""
    
    def is_available(self) -> bool:
        return True  # Always available
    
    def get_name(self) -> str:
        return "No Context (Local Only)"


class LLMProvider:
    """
    Unified LLM provider that automatically selects the best available API.
    
    Priority:
    1. Claude (most reliable, good rate limits)
    2. OpenAI (widely used)
    3. Gemini (free tier available)
    4. No context (fallback)
    """
    
    def __init__(self, preferred: Optional[str] = None):
        """
        Initialize provider.
        
        Args:
            preferred: Preferred provider name ("claude", "openai", "gemini", or None for auto)
        """
        self.providers: Dict[str, BaseLLMProvider] = {}
        self.active_provider: Optional[BaseLLMProvider] = None
        
        # Initialize all providers
        self.providers["claude"] = ClaudeProvider()
        self.providers["openai"] = OpenAIProvider()
        self.providers["gemini"] = GeminiProvider()
        self.providers["none"] = NoContextProvider()
        
        # Select provider
        if preferred and preferred in self.providers:
            if self.providers[preferred].is_available():
                self.active_provider = self.providers[preferred]
            else:
                print(f"Warning: Preferred provider '{preferred}' not available, trying others...")
        
        # Auto-select if no preference or preferred not available
        if not self.active_provider:
            self.active_provider = self._auto_select()
    
    def _auto_select(self) -> BaseLLMProvider:
        """Auto-select best available provider."""
        priority = ["claude", "openai", "gemini", "none"]
        
        for name in priority:
            provider = self.providers[name]
            if provider.is_available():
                print(f"Using LLM provider: {provider.get_name()}")
                return provider
        
        # Fallback to no context
        return self.providers["none"]
    
    def generate_context(self, full_document: str, chunk_text: str, max_retries: int = 3) -> str:
        """Generate contextual prefix using active provider."""
        return self.active_provider.generate_context(full_document, chunk_text, max_retries)
    
    def get_provider_name(self) -> str:
        """Get name of active provider."""
        return self.active_provider.get_name() if self.active_provider else "None"
    
    def is_using_context(self) -> bool:
        """Check if context generation is enabled."""
        return not isinstance(self.active_provider, NoContextProvider)


def get_available_providers() -> Dict[str, bool]:
    """Check which providers are available (API keys set)."""
    return {
        "claude": os.environ.get("ANTHROPIC_API_KEY") is not None,
        "openai": os.environ.get("OPENAI_API_KEY") is not None,
        "gemini": os.environ.get("GEMINI_API_KEY") is not None,
        "none": True  # Always available
    }


if __name__ == "__main__":
    # Test the provider
    print("Available providers:")
    for name, available in get_available_providers().items():
        status = "[OK]" if available else "[--]"
        print(f"  {status} {name}")
    
    print("\nInitializing LLMProvider...")
    provider = LLMProvider()
    print(f"Active: {provider.get_provider_name()}")
    print(f"Using context: {provider.is_using_context()}")
