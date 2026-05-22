"""
LLM Provider Module - Multi-API Support

Supports:
- Anthropic Claude (claude-3-haiku, claude-3-sonnet)
- OpenAI GPT (gpt-4, gpt-3.5-turbo)
- Google Gemini (gemini-1.5-flash, gemini-2.0-flash)
- Groq (OpenAI-compatible API)
- OpenRouter (OpenAI-compatible API)
- Fallback: No context generation (local only)

Priority (if multiple keys present):
1. ANTHROPIC_API_KEY (Claude - most reliable)
2. GROQ_API_KEY (Groq - free tier available)
3. OPENROUTER_API_KEY (OpenRouter - free/community models available)
4. GEMINI_API_KEY (Gemini - free tier available)
5. OPENAI_API_KEY (OpenAI)

Usage:
    provider = LLMProvider()
    context = provider.generate_context(document, chunk)
"""

import os
import time
from typing import Optional, Dict, Any
from abc import ABC, abstractmethod


CONTEXT_PROMPT_TEMPLATE = """You are a precise document analyst. Respond with only the requested text, no preamble.

<document>
{document}
</document>

Here is the chunk we want to situate:
<chunk>
{chunk}
</chunk>

Give a short 1-2 sentence context that situates this chunk within the overall document.
Explain what topic it covers and where it fits. Be specific. Don't say "this chunk".
Just provide the context directly."""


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

    @abstractmethod
    def generate_text(self, prompt: str, system_prompt: Optional[str] = None, max_tokens: int = 800) -> str:
        """Generate text from a prompt."""
        pass


class ClaudeProvider(BaseLLMProvider):
    """Anthropic Claude provider."""
    
    def __init__(self, model: str = None):
        self.model = model or os.environ.get("ANTHROPIC_MODEL", "claude-3-haiku-20240307")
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
        
        prompt = CONTEXT_PROMPT_TEMPLATE.format(document=full_document[:8000], chunk=chunk_text)

        for attempt in range(max_retries):
            try:
                return self.generate_text(prompt, max_tokens=100).strip('"')
                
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

    def generate_text(self, prompt: str, system_prompt: Optional[str] = None, max_tokens: int = 800) -> str:
        request = {
            "model": self.model,
            "max_tokens": max_tokens,
            "temperature": 0,
            "messages": [{"role": "user", "content": prompt}]
        }
        if system_prompt:
            request["system"] = system_prompt

        response = self.client.messages.create(**request)
        return response.content[0].text.strip()


class OpenAIProvider(BaseLLMProvider):
    """OpenAI GPT provider."""
    
    def __init__(self, model: str = None):
        self.model = model or os.environ.get("OPENAI_MODEL", "gpt-3.5-turbo")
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
        
        prompt = CONTEXT_PROMPT_TEMPLATE.format(document=full_document[:8000], chunk=chunk_text)

        for attempt in range(max_retries):
            try:
                return self.generate_text(prompt, max_tokens=100).strip('"')
                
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

    def generate_text(self, prompt: str, system_prompt: Optional[str] = None, max_tokens: int = 800) -> str:
        messages = []
        if system_prompt:
            messages.append({"role": "system", "content": system_prompt})
        messages.append({"role": "user", "content": prompt})

        response = self.client.chat.completions.create(
            model=self.model,
            messages=messages,
            max_tokens=max_tokens,
            temperature=0
        )
        return response.choices[0].message.content.strip()


class GroqProvider(OpenAIProvider):
    """Groq provider using the OpenAI-compatible API."""

    def __init__(self, model: str = None):
        self.model = model or os.environ.get("GROQ_MODEL", "llama-3.1-8b-instant")
        self.client = None
        self._init_client()

    def _init_client(self):
        try:
            from openai import OpenAI
            api_key = os.environ.get("GROQ_API_KEY")
            if api_key:
                self.client = OpenAI(
                    api_key=api_key,
                    base_url="https://api.groq.com/openai/v1"
                )
        except ImportError:
            pass

    def is_available(self) -> bool:
        return self.client is not None and os.environ.get("GROQ_API_KEY") is not None

    def get_name(self) -> str:
        return f"Groq ({self.model})"


class OpenRouterProvider(OpenAIProvider):
    """OpenRouter provider using the OpenAI-compatible API."""

    def __init__(self, model: str = None):
        self.model = model or os.environ.get("OPENROUTER_MODEL", "meta-llama/llama-3.1-8b-instruct:free")
        self.client = None
        self._init_client()

    def _init_client(self):
        try:
            from openai import OpenAI
            api_key = os.environ.get("OPENROUTER_API_KEY")
            if api_key:
                self.client = OpenAI(
                    api_key=api_key,
                    base_url="https://openrouter.ai/api/v1"
                )
        except ImportError:
            pass

    def is_available(self) -> bool:
        return self.client is not None and os.environ.get("OPENROUTER_API_KEY") is not None

    def get_name(self) -> str:
        return f"OpenRouter ({self.model})"


class GeminiProvider(BaseLLMProvider):
    """Google Gemini provider."""
    
    def __init__(self, model: str = None):
        self.model = model or os.environ.get("GEMINI_MODEL", "gemini-2.0-flash")
        self.genai = None
        self.gemini_model = None
        self._init_client()
    
    def _init_client(self):
        api_key = os.environ.get("GEMINI_API_KEY")
        if not api_key:
            return

        try:
            import google.generativeai as genai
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
        
        prompt = CONTEXT_PROMPT_TEMPLATE.format(document=full_document[:8000], chunk=chunk_text)

        for attempt in range(max_retries):
            try:
                return self.generate_text(prompt, max_tokens=100).strip('"')
                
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

    def generate_text(self, prompt: str, system_prompt: Optional[str] = None, max_tokens: int = 800) -> str:
        parts = [prompt]
        if system_prompt:
            parts = [system_prompt, prompt]

        response = self.gemini_model.generate_content(
            parts,
            generation_config=self.genai.types.GenerationConfig(
                temperature=0,
                max_output_tokens=max_tokens
            )
        )
        return response.text.strip()


class NoContextProvider(BaseLLMProvider):
    """Fallback provider - no context generation."""
    
    def generate_context(self, full_document: str, chunk_text: str, max_retries: int = 3) -> str:
        return ""
    
    def is_available(self) -> bool:
        return True  # Always available
    
    def get_name(self) -> str:
        return "No Context (Local Only)"

    def generate_text(self, prompt: str, system_prompt: Optional[str] = None, max_tokens: int = 800) -> str:
        return ""


class LLMProvider:
    """
    Unified LLM provider that automatically selects the best available API.
    
    Priority:
    1. Claude (most reliable, good rate limits)
    2. Groq (free tier available)
    3. OpenRouter (free/community models available)
    4. Gemini (free tier available)
    5. OpenAI (widely used)
    6. No context (fallback)
    """
    
    def __init__(self, preferred: Optional[str] = None):
        """
        Initialize provider.
        
        Args:
            preferred: Preferred provider name ("claude", "groq", "openrouter", "gemini", "openai", or None for auto)
        """
        self.providers: Dict[str, BaseLLMProvider] = {}
        self.active_provider: Optional[BaseLLMProvider] = None
        
        # Initialize all providers
        self.providers["claude"] = ClaudeProvider()
        self.providers["groq"] = GroqProvider()
        self.providers["openrouter"] = OpenRouterProvider()
        self.providers["gemini"] = GeminiProvider()
        self.providers["openai"] = OpenAIProvider()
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
        priority = ["claude", "groq", "openrouter", "gemini", "openai", "none"]
        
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

    def generate_text(self, prompt: str, system_prompt: Optional[str] = None, max_tokens: int = 800) -> str:
        """Generate text using active provider."""
        return self.active_provider.generate_text(prompt, system_prompt, max_tokens)
    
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
        "groq": os.environ.get("GROQ_API_KEY") is not None,
        "openrouter": os.environ.get("OPENROUTER_API_KEY") is not None,
        "gemini": os.environ.get("GEMINI_API_KEY") is not None,
        "openai": os.environ.get("OPENAI_API_KEY") is not None,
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
