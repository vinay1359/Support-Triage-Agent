import importlib
import hashlib
import json
from pathlib import Path
import sys
import tempfile
import types
import unittest
from unittest.mock import patch


CODE = Path(__file__).resolve().parents[1] / "code"


class Array(list):
    def tolist(self):
        return list(self)


class Embedder:
    def encode(self, texts, **kwargs):
        return Array([[1.0, 0.0] for _ in texts])


class Collection:
    def __init__(self):
        self.rows = {}

    def add(self, ids, documents, metadatas, embeddings):
        for i, identifier in enumerate(ids):
            self.rows[identifier] = (documents[i], metadatas[i])

    def count(self):
        return len(self.rows)

    def get(self, ids=None, **kwargs):
        ids = list(self.rows) if ids is None else [i for i in ids if i in self.rows]
        return {"ids": ids, "documents": [self.rows[i][0] for i in ids],
                "metadatas": [self.rows[i][1] for i in ids]}


class IndexTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name)
        self.data = self.root / "corpus"
        (self.data / "claude").mkdir(parents=True)
        self.source = self.data / "claude" / "guide.md"
        self.source.write_text("Account setup instructions.", encoding="utf-8")
        self.index = self.root / "index"
        self.collections = {}

        class Client:
            def __init__(inner, path, **kwargs):
                inner.path = path
                Path(path).mkdir(parents=True, exist_ok=True)
                (Path(path) / "db").touch()

            def create_collection(inner, name, **kwargs):
                self.collections[inner.path] = Collection()
                return self.collections[inner.path]

            def get_collection(inner, name, **kwargs):
                return self.collections[inner.path]

            def delete_collection(inner, name):
                self.collections.pop(inner.path, None)

        class BM25:
            def __init__(inner, tokens):
                if not tokens or not all(tokens):
                    raise ValueError("empty tokens")
                inner.tokens = tokens

        nltk = types.SimpleNamespace(
            data=types.SimpleNamespace(find=lambda p: True),
            sent_tokenize=lambda text: [text],
        )
        self.modules = {
            "numpy": types.SimpleNamespace(),
            "chromadb": types.SimpleNamespace(PersistentClient=Client, Collection=Collection),
            "chromadb.config": types.SimpleNamespace(Settings=lambda **kw: kw),
            "sentence_transformers": types.SimpleNamespace(SentenceTransformer=lambda *a, **kw: Embedder()),
            "rank_bm25": types.SimpleNamespace(BM25Okapi=BM25),
            "nltk": nltk,
            "tqdm": types.SimpleNamespace(tqdm=lambda items, **kw: items),
            "llm_provider": types.SimpleNamespace(
                LLMProvider=lambda **kw: types.SimpleNamespace(
                    is_using_context=lambda: False, get_provider_name=lambda: "none"
                ),
                get_available_providers=lambda: {},
                CONTEXT_PROMPT_TEMPLATE="context prompt",
            ),
        }
        self.stubs = patch.dict(sys.modules, self.modules)
        self.stubs.start()
        self.addCleanup(self.stubs.stop)
        with patch.object(sys, "path", [str(CODE)] + sys.path):
            self.indexer = importlib.import_module("indexer")
            self.retriever = importlib.import_module("retriever")

    def builder(self, **kwargs):
        return self.indexer.ContextualIndexer(
            data_dir=str(self.data), index_dir=str(self.index), skip_context=True, **kwargs
        )

    def build(self):
        return self.builder().build_index()

    def pointer(self):
        return json.loads((self.index / "active.json").read_text(encoding="utf-8"))

    def generation(self):
        return self.index / "generations" / self.pointer()["generation"]

    def refresh_artifact_digests(self, count=None):
        directory = self.generation()
        metadata_path = directory / "index_metadata.json"
        metadata = json.loads(metadata_path.read_text(encoding="utf-8"))
        metadata["bm25_sha256"] = hashlib.sha256((directory / "bm25_index.json").read_bytes()).hexdigest()
        if count is not None:
            metadata["total_chunks"] = count
        metadata_path.write_text(json.dumps(metadata), encoding="utf-8")
        manifest = self.pointer()
        manifest["metadata_sha256"] = hashlib.sha256(metadata_path.read_bytes()).hexdigest()
        (self.index / "active.json").write_text(json.dumps(manifest), encoding="utf-8")

    def test_first_build_publishes_complete_generation(self):
        collection, _, docs = self.build()
        self.assertEqual(collection.count(), len(docs))
        self.assertTrue((self.generation() / "index_metadata.json").is_file())
        reader = self.retriever.HybridRetriever(index_dir=str(self.index))
        self.assertEqual(reader.documents, docs)
        self.assertEqual(Path(reader.metadata["source_root"]), self.data)

    def test_failed_first_build_never_activates(self):
        with patch.object(Embedder, "encode", side_effect=RuntimeError("embedding failed")):
            with self.assertRaises(RuntimeError):
                self.build()
        self.assertFalse((self.index / "active.json").exists())

    def test_failed_rebuild_preserves_pointer_and_pinned_reader(self):
        self.build()
        old = self.pointer()
        reader = self.retriever.HybridRetriever(index_dir=str(self.index))
        with patch.object(Embedder, "encode", side_effect=RuntimeError("embedding failed")):
            with self.assertRaises(RuntimeError):
                self.builder().build_index(force_rebuild=True)
        self.assertEqual(self.pointer(), old)
        self.assertEqual(reader.get_by_id(reader.documents[0]["id"])["text"], "Account setup instructions.")

    def test_pointer_replace_failure_preserves_previous_generation(self):
        self.build()
        old = self.pointer()
        with patch("os.replace", side_effect=PermissionError("locked")):
            with self.assertRaises(PermissionError):
                self.builder().build_index(force_rebuild=True)
        self.assertEqual(self.pointer(), old)
        self.retriever.HybridRetriever(index_dir=str(self.index))

    def test_successful_rebuild_keeps_old_readers_and_files(self):
        self.build()
        old_generation = self.generation()
        reader = self.retriever.HybridRetriever(index_dir=str(self.index))
        self.source.write_text("Updated account setup.", encoding="utf-8")
        self.builder().build_index(force_rebuild=True)
        self.assertNotEqual(self.generation(), old_generation)
        self.assertEqual(reader.generation_dir, old_generation)
        self.assertEqual(reader.get_by_id(reader.documents[0]["id"])["text"], "Account setup instructions.")
        self.assertTrue((old_generation / "index_metadata.json").is_file())
        new_reader = self.retriever.HybridRetriever(index_dir=str(self.index))
        self.assertEqual(new_reader.documents[0]["text"], "Updated account setup.")

    def test_index_command_rebuilds_changed_sources_without_force(self):
        self.build()
        previous = self.generation()
        self.source.write_text("New account instructions.", encoding="utf-8")
        self.build()
        self.assertNotEqual(self.generation(), previous)
        reader = self.retriever.HybridRetriever(index_dir=str(self.index))
        self.assertEqual(reader.documents[0]["text"], "New account instructions.")

    def test_unchanged_index_is_reused_without_loading_embedder(self):
        self.build()
        previous = self.pointer()
        with patch.object(self.indexer, "load_embedder", side_effect=AssertionError("Unexpected rebuild")):
            self.build()
        self.assertEqual(self.pointer(), previous)

    def test_index_command_upgrades_raw_to_contextual_without_force(self):
        self.build()
        previous = self.generation()
        factory = lambda **kwargs: types.SimpleNamespace(
            active_provider=types.SimpleNamespace(model="fixture-model"),
            get_provider_name=lambda: "claude",
            is_using_context=lambda: True,
            generate_context=lambda *args: "Account documentation.",
        )
        with patch.dict(sys.modules, {"llm_provider": types.SimpleNamespace(
            LLMProvider=factory, CONTEXT_PROMPT_TEMPLATE="context prompt"
        )}):
            self.indexer.ContextualIndexer(
                data_dir=str(self.data), index_dir=str(self.index), skip_context=False,
                preferred_provider="claude"
            ).build_index()
        self.assertNotEqual(self.generation(), previous)
        self.assertIn(
            "Account documentation.",
            json.loads((self.generation() / "bm25_index.json").read_text())["documents"][0]["text"]
        )

    def test_failure_stages_never_replace_active_generation(self):
        self.build()
        previous = self.pointer()
        failures = (
            patch.object(Collection, "add", side_effect=RuntimeError("write failed")),
            patch("indexer.write_json", side_effect=OSError("disk full")),
            patch("indexer.validate_collection", side_effect=ValueError("invalid vectors")),
            patch("indexer.validate_generation", side_effect=ValueError("changed source")),
            patch("json.dump", side_effect=TypeError("serialization failed")),
        )
        for failure in failures:
            with self.subTest(failure=failure), failure:
                with self.assertRaises((RuntimeError, OSError, ValueError, TypeError)):
                    self.builder().build_index(force_rebuild=True)
            self.assertEqual(self.pointer(), previous)
            self.retriever.HybridRetriever(index_dir=str(self.index))

    def test_source_add_delete_rename_edit_invalidate_before_model_or_db(self):
        for mutation in ("add", "delete", "rename", "edit"):
            with self.subTest(mutation=mutation):
                self.source.write_text("Account setup instructions.", encoding="utf-8")
                self.builder().build_index(force_rebuild=True)
                if mutation == "add":
                    extra = self.source.with_name("new.md")
                    extra.write_text("New instructions.", encoding="utf-8")
                elif mutation == "delete":
                    self.source.unlink()
                elif mutation == "rename":
                    self.source.rename(self.source.with_name("renamed.md"))
                else:
                    self.source.write_text("Different instructions.", encoding="utf-8")
                with patch.dict(sys.modules, {"sentence_transformers": None, "chromadb": None}):
                    with self.assertRaises(ValueError):
                        self.retriever.HybridRetriever(index_dir=str(self.index))
                    with self.assertRaises(ValueError):
                        self.builder().load_from_cache()
                for path in self.source.parent.glob("*.md"):
                    path.unlink()

    def test_source_change_during_build_is_not_activated(self):
        original_encode = Embedder.encode

        def changing_encode(embedder, texts, **kwargs):
            self.source.write_text("Changed during embedding.", encoding="utf-8")
            return original_encode(embedder, texts, **kwargs)

        with patch.object(Embedder, "encode", changing_encode):
            with self.assertRaises(ValueError):
                self.build()
        self.assertFalse((self.index / "active.json").exists())

    def test_corrupt_bm25_rejected_before_model_or_db(self):
        self.build()
        path = self.generation() / "bm25_index.json"
        original = path.read_text(encoding="utf-8")
        data = json.loads(original)
        for change in ("empty", "tokens", "duplicate", "missing_field", "bad_json"):
            with self.subTest(change=change):
                broken = json.loads(original)
                if change == "empty":
                    broken["documents"] = []
                elif change == "tokens":
                    broken["tokenized_docs"] = []
                elif change == "duplicate":
                    broken["documents"].append(data["documents"][0])
                    broken["tokenized_docs"].append(data["tokenized_docs"][0])
                elif change == "missing_field":
                    del broken["documents"][0]["domain"]
                path.write_text("{" if change == "bad_json" else json.dumps(broken), encoding="utf-8")
                self.refresh_artifact_digests(count=2 if change == "duplicate" else 1)
                with patch.dict(sys.modules, {"sentence_transformers": None, "chromadb": None}):
                    with self.assertRaises(ValueError):
                        self.retriever.HybridRetriever(index_dir=str(self.index))

    def test_vector_ids_must_match_actual_artifact(self):
        self.build()
        collection = next(iter(self.collections.values()))
        row = collection.rows.pop(next(iter(collection.rows)))
        collection.rows["wrong-id"] = row
        with self.assertRaises(ValueError):
            self.retriever.HybridRetriever(index_dir=str(self.index))

    def test_manifest_rejects_traversal_and_malformed_data(self):
        self.index.mkdir()
        for value in ("{", "[]", '{"generation":"../outside"}',
                      '{"generation":"C:\\\\outside"}', '{"generation":123}'):
            (self.index / "active.json").write_text(value, encoding="utf-8")
            with self.assertRaises(ValueError):
                self.retriever.HybridRetriever(index_dir=str(self.index))

    def test_metadata_corruption_and_missing_generation_rejected(self):
        self.build()
        manifest_path = self.index / "active.json"
        valid_manifest = self.pointer()
        for payload in (
            {**valid_manifest, "format": True},
            {**valid_manifest, "generation": "f" * 32},
            {**valid_manifest, "metadata_sha256": "wrong"},
        ):
            manifest_path.write_text(json.dumps(payload), encoding="utf-8")
            with patch.dict(sys.modules, {"sentence_transformers": None, "chromadb": None}):
                with self.assertRaises(ValueError):
                    self.retriever.HybridRetriever(index_dir=str(self.index))
        manifest_path.write_text(json.dumps(valid_manifest), encoding="utf-8")
        (self.generation() / "index_metadata.json").write_text("{", encoding="utf-8")
        with self.assertRaises(ValueError):
            self.builder().load_from_cache()

    def test_legacy_cache_untouched_and_requires_rebuild(self):
        (self.index / "chroma_db").mkdir(parents=True)
        legacy = self.index / "bm25_index.json"
        legacy.write_text("legacy data", encoding="utf-8")
        with self.assertRaises(ValueError):
            self.retriever.HybridRetriever(index_dir=str(self.index))
        self.build()
        self.assertEqual(legacy.read_text(encoding="utf-8"), "legacy data")

    def test_embedding_config_change_rejected_before_loading_assets(self):
        self.build()
        with patch.dict("os.environ", {"SUPPORT_EMBEDDING_REVISION": "a" * 40}):
            with patch.dict(sys.modules, {"sentence_transformers": None, "chromadb": None}):
                with self.assertRaises(ValueError):
                    self.retriever.HybridRetriever(index_dir=str(self.index))

    def test_chunk_configuration_and_corpus_root_must_match(self):
        self.build()
        with patch("index_store.CHUNK_TOKENS", 401):
            with patch.dict(sys.modules, {"sentence_transformers": None, "chromadb": None}):
                with self.assertRaises(ValueError):
                    self.retriever.HybridRetriever(index_dir=str(self.index))
        other = self.root / "other"
        (other / "claude").mkdir(parents=True)
        (other / "claude" / "guide.md").write_text("Account setup instructions.", encoding="utf-8")
        with self.assertRaises(ValueError):
            self.indexer.ContextualIndexer(
                data_dir=str(other), index_dir=str(self.index), skip_context=True,
            ).load_from_cache()

    def test_empty_corpus_is_not_activated(self):
        self.source.write_text(" ", encoding="utf-8")
        with self.assertRaises(ValueError):
            self.build()
        self.assertFalse((self.index / "active.json").exists())

    def test_builder_context_mode_must_match_but_query_provider_is_independent(self):
        self.build()
        query_provider = types.SimpleNamespace(is_using_context=lambda: True,
                                                get_provider_name=lambda: "different provider")
        reader = self.retriever.HybridRetriever(index_dir=str(self.index), query_provider=query_provider)
        self.assertTrue(reader.documents)
        with self.assertRaises(ValueError):
            self.indexer.ContextualIndexer(
                data_dir=str(self.data), index_dir=str(self.index), skip_context=False
            ).load_from_cache()

    def test_contextual_provenance_checked_only_for_builders(self):
        def factory(preferred=None):
            return types.SimpleNamespace(
                active_provider=types.SimpleNamespace(model="fixture-model"),
                get_provider_name=lambda: preferred or "claude",
                is_using_context=lambda: True,
                generate_context=lambda *args: "Account documentation.",
            )

        module = types.SimpleNamespace(LLMProvider=factory, CONTEXT_PROMPT_TEMPLATE="fixture prompt")
        with patch.dict(sys.modules, {"llm_provider": module}):
            builder = self.indexer.ContextualIndexer(
                data_dir=str(self.data), index_dir=str(self.index),
                skip_context=False, preferred_provider="claude",
            )
            builder.build_index()
            builder.load_from_cache()
            reader = self.retriever.HybridRetriever(index_dir=str(self.index), query_provider=None)
            self.assertTrue(reader.metadata["using_context"])
            self.assertIn("Account documentation.", reader.documents[0]["text"])
            with self.assertRaises(ValueError):
                self.builder().load_from_cache()
            with self.assertRaises(ValueError):
                self.indexer.ContextualIndexer(
                    data_dir=str(self.data), index_dir=str(self.index),
                    skip_context=False, preferred_provider="groq",
                ).load_from_cache()
            module.CONTEXT_PROMPT_TEMPLATE = "changed prompt"
            with self.assertRaises(ValueError):
                self.retriever.HybridRetriever(index_dir=str(self.index))

    def test_unreadable_source_fails_build_instead_of_skipping(self):
        self.source.write_bytes(b"\xff")
        with self.assertRaisesRegex(ValueError, "Cannot read source document"):
            self.build()
        self.assertFalse((self.index / "active.json").exists())


if __name__ == "__main__":
    unittest.main()
