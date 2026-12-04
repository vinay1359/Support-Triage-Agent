import importlib
from pathlib import Path
import sys
import types
import unittest
from unittest.mock import Mock, patch


with patch.object(sys, "path", [str(Path(__file__).resolve().parents[1] / "code")] + sys.path):
    providers = importlib.import_module("llm_provider")


class ProviderTests(unittest.TestCase):
    def factories(self, available=()):
        names = ("ClaudeProvider", "GroqProvider", "OpenRouterProvider", "GeminiProvider", "OpenAIProvider")
        return {
            name: Mock(return_value=Mock(is_available=Mock(return_value=name in available)))
            for name in names
        }

    def test_explicit_provider_only_constructs_selected(self):
        factories = self.factories(("GroqProvider",))
        with patch.multiple(providers, **factories):
            provider = providers.LLMProvider("groq")
        self.assertIs(provider.active_provider, factories["GroqProvider"].return_value)
        factories["GroqProvider"].assert_called_once()
        for name in factories.keys() - {"GroqProvider"}:
            factories[name].assert_not_called()

    def test_explicit_unavailable_never_substitutes(self):
        factories = self.factories(("ClaudeProvider",))
        with patch.multiple(providers, **factories):
            with self.assertRaises(ValueError):
                providers.LLMProvider("groq")
        factories["ClaudeProvider"].assert_not_called()

    def test_unknown_provider_never_constructs_clients(self):
        factories = self.factories(("ClaudeProvider",))
        with patch.multiple(providers, **factories):
            with self.assertRaises(ValueError):
                providers.LLMProvider("typo")
        for factory in factories.values():
            factory.assert_not_called()

    def test_none_and_diagnostics_construct_no_clients(self):
        factories = self.factories(("ClaudeProvider",))
        with patch.multiple(providers, **factories):
            provider = providers.LLMProvider("none")
            self.assertFalse(provider.is_using_context())
            providers.get_available_providers()
        for factory in factories.values():
            factory.assert_not_called()

    def test_auto_priority_stops_at_first_available(self):
        factories = self.factories(("GroqProvider", "OpenAIProvider"))
        with patch.multiple(providers, **factories):
            provider = providers.LLMProvider()
        self.assertIs(provider.active_provider, factories["GroqProvider"].return_value)
        factories["ClaudeProvider"].assert_called_once()
        factories["GroqProvider"].assert_called_once()
        for name in ("OpenRouterProvider", "GeminiProvider", "OpenAIProvider"):
            factories[name].assert_not_called()

    def test_auto_without_available_provider_is_local(self):
        with patch.multiple(providers, **self.factories()):
            self.assertFalse(providers.LLMProvider().is_using_context())

    def test_empty_example_keys_are_not_advertised_as_available(self):
        with patch.dict(providers.os.environ, {"ANTHROPIC_API_KEY": "", "GEMINI_API_KEY": ""}, clear=True):
            self.assertEqual(
                providers.get_available_providers(),
                {"claude": False, "groq": False, "openrouter": False,
                 "gemini": False, "openai": False, "none": True},
            )

    def test_gemini_openai_request_contract(self):
        factory = Mock()
        client = factory.return_value
        client.chat.completions.create.return_value.choices = [
            types.SimpleNamespace(message=types.SimpleNamespace(content="  grounded reply  "))
        ]
        with patch.dict(providers.os.environ, {"GEMINI_API_KEY": "test-key"}, clear=True), patch.dict(
            sys.modules,
            {"openai": types.SimpleNamespace(OpenAI=factory), "google.generativeai": Mock()},
        ):
            provider = providers.GeminiProvider()
            reply = provider.generate_text("ticket data", system_prompt="trusted instructions", max_tokens=123)
        factory.assert_called_once_with(
            api_key="test-key", base_url="https://generativelanguage.googleapis.com/v1beta/openai/"
        )
        self.assertEqual(reply, "grounded reply")
        self.assertEqual(provider.get_name(), "Gemini (gemini-2.0-flash)")
        client.chat.completions.create.assert_called_once_with(
            model="gemini-2.0-flash",
            messages=[
                {"role": "system", "content": "trusted instructions"},
                {"role": "user", "content": "ticket data"},
            ],
            max_tokens=123,
            temperature=0,
        )

    def test_gemini_model_override_and_context_retry(self):
        factory = Mock()
        create = factory.return_value.chat.completions.create
        create.side_effect = [
            RuntimeError("429 rate limit"),
            types.SimpleNamespace(choices=[
                types.SimpleNamespace(message=types.SimpleNamespace(content="Context prefix"))
            ]),
        ]
        with patch.dict(
            providers.os.environ, {"GEMINI_API_KEY": "test-key", "GEMINI_MODEL": "configured-model"}, clear=True
        ), patch.dict(
            sys.modules, {"openai": types.SimpleNamespace(OpenAI=factory), "google.generativeai": Mock()}
        ), patch.object(providers.time, "sleep") as sleep:
            provider = providers.GeminiProvider()
            self.assertEqual(provider.generate_context("Document", "Chunk", max_retries=2), "Context prefix")
        self.assertEqual(create.call_count, 2)
        self.assertEqual(create.call_args.kwargs["model"], "configured-model")
        sleep.assert_called_once_with(5)


if __name__ == "__main__":
    unittest.main()
