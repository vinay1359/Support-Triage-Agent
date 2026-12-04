import importlib
import os
from pathlib import Path
import subprocess
import sys
import types
import unittest
from unittest.mock import patch


CODE = Path(__file__).resolve().parents[1] / "code"
sys.path.insert(0, str(CODE))


class AssetTests(unittest.TestCase):
    def test_imports_and_help_do_not_load_heavy_dependencies(self):
        guard = """
import importlib.abc, runpy, sys
class Guard(importlib.abc.MetaPathFinder):
    def find_spec(self, fullname, *args):
        if fullname.split('.')[0] in {'nltk', 'chromadb', 'sentence_transformers', 'torch', 'numpy', 'rank_bm25'}:
            raise RuntimeError('heavy import: ' + fullname)
sys.meta_path.insert(0, Guard())
"""
        for module in ("indexer", "retriever", "runtime_assets", "provision_assets"):
            for help_mode in (False, True):
                script = guard + (
                    f"\nsys.argv = ['{module}', '--help']\nrunpy.run_module('{module}', run_name='__main__')"
                    if help_mode else f"\n__import__('{module}')"
                )
                result = subprocess.run(
                    [sys.executable, "-B", "-c", script], cwd=CODE,
                    capture_output=True, text=True, timeout=15,
                )
                self.assertEqual(result.returncode, 0, result.stderr)

    def test_embedder_is_pinned_and_local_only(self):
        assets = importlib.import_module("runtime_assets")
        calls = []
        stub = types.SimpleNamespace(SentenceTransformer=lambda *a, **kw: calls.append((a, kw)))
        with patch.dict(sys.modules, {"sentence_transformers": stub}):
            assets.load_embedder()
        self.assertTrue(calls[0][1]["local_files_only"])
        self.assertRegex(calls[0][1]["revision"], r"^[a-f0-9]{40}$")

    def test_missing_assets_are_actionable(self):
        assets = importlib.import_module("runtime_assets")
        with patch.dict(sys.modules, {"sentence_transformers": types.SimpleNamespace(
            SentenceTransformer=lambda *a, **kw: (_ for _ in ()).throw(OSError("missing"))
        )}):
            with self.assertRaisesRegex(RuntimeError, "provision_assets"):
                assets.load_embedder()
        stub = types.SimpleNamespace(data=types.SimpleNamespace(
            find=lambda name: (_ for _ in ()).throw(LookupError(name))
        ))
        with patch.dict(sys.modules, {"nltk": stub}):
            with self.assertRaisesRegex(RuntimeError, "punkt_tab"):
                assets.require_tokenizer()

    def test_revision_override_requires_immutable_commit(self):
        assets = importlib.import_module("runtime_assets")
        with patch.dict(os.environ, {"SUPPORT_EMBEDDING_REVISION": "main"}):
            with self.assertRaises(ValueError):
                assets.embedding_identity()

    def test_tokenizer_checks_all_required_punkt_tab_files(self):
        assets = importlib.import_module("runtime_assets")
        required = []
        stub = types.SimpleNamespace(data=types.SimpleNamespace(find=required.append))
        with patch.dict(sys.modules, {"nltk": stub}):
            assets.require_tokenizer()
        self.assertEqual(set(required), {
            "tokenizers/punkt_tab/english/collocations.tab",
            "tokenizers/punkt_tab/english/sent_starters.txt",
            "tokenizers/punkt_tab/english/abbrev_types.txt",
            "tokenizers/punkt_tab/english/ortho_context.tab",
        })


if __name__ == "__main__":
    unittest.main()
