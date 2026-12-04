"""Opt-in real-library check using cached assets, synthetic data, and blocked sockets."""

import csv
import os
from pathlib import Path
import shutil
import socket
import subprocess
import sys
import tempfile


ROOT = Path(__file__).resolve().parents[1]


def check(workspace):
    def blocked(*args, **kwargs):
        raise AssertionError("Network access is forbidden in the local integration check")

    socket.socket.connect = blocked
    socket.socket.connect_ex = blocked
    socket.getaddrinfo = blocked
    os.environ["HF_HUB_OFFLINE"] = "1"
    os.environ["HF_HUB_DISABLE_TELEMETRY"] = "1"
    os.environ["TRANSFORMERS_OFFLINE"] = "1"
    sys.path.insert(0, str(ROOT / "code"))

    import agent as agent_module
    from indexer import ContextualIndexer
    from retriever import HybridRetriever
    import main as cli
    from unittest.mock import patch

    corpus = workspace / "corpus"
    (corpus / "claude" / "settings").mkdir(parents=True)
    source = corpus / "claude" / "settings" / "account.md"
    text = "Claude account subscription settings are available in the account settings page. " * 8
    source.write_text(text, encoding="utf-8")
    index = workspace / "index"
    collection, _, documents = ContextualIndexer(
        data_dir=str(corpus), index_dir=str(index), skip_context=True
    ).build_index()
    assert collection.count() == len(documents) > 0
    reader = HybridRetriever(index_dir=str(index))
    rows = reader.retrieve("Claude account subscription settings", domain="claude", expand_queries=False)
    assert rows and all(row["domain"] == "claude" for row in rows)
    old_directory = reader.generation_dir

    agent = agent_module.TriageAgent(index_dir=str(index), no_context=True)
    result = agent.process_ticket("How do I change my Claude account subscription settings?", "", "Claude")
    assert result["status"] == "replied", result
    assert set(result) == set(cli.OUTPUT_COLUMNS)
    assert all(isinstance(value, str) and value.strip() for value in result.values())

    tickets = workspace / "tickets.csv"
    output = workspace / "output.csv"
    tickets.write_text(
        "Issue,Subject,Company\n"
        "How do I change my Claude account subscription settings?,,Claude\n"
        "My Visa card has unauthorized charges,,Visa\n"
        '"   "," ",Claude\n',
        encoding="utf-8"
    )
    with patch.object(agent_module, "TriageAgent", return_value=agent):
        cli.process_csv(str(tickets), str(output), no_context=True)
    with output.open(newline="", encoding="utf-8") as handle:
        exported = list(csv.DictReader(handle))
    assert [row["status"] for row in exported] == ["replied", "escalated", "escalated"]
    assert exported[2]["request_type"] == "invalid"
    assert tickets.read_text(encoding="utf-8").startswith("Issue,Subject,Company")

    source.write_text(text + "\nUpdated subscription settings.", encoding="utf-8")
    try:
        HybridRetriever(index_dir=str(index))
    except ValueError as error:
        assert "changed" in str(error), error
    else:
        raise AssertionError("A stale index was accepted")
    ContextualIndexer(data_dir=str(corpus), index_dir=str(index), skip_context=True).build_index()
    new_reader = HybridRetriever(index_dir=str(index))
    assert new_reader.generation_dir != old_directory
    assert reader.get_by_id(documents[0]["id"])["text"] == documents[0]["text"]
    assert "Updated subscription settings." in new_reader.documents[0]["text"]
    assert old_directory.is_dir()
    print("PASS: real local embeddings, Chroma, retrieval, agent, CSV, stale rejection, and pinned-reader rebuild.")


def main():
    if len(sys.argv) == 2:
        check(Path(sys.argv[1]))
        return
    approved = Path(os.environ.get("LOCALAPPDATA", tempfile.gettempdir())) / "Temp" / "opencode"
    approved.mkdir(parents=True, exist_ok=True)
    workspace = Path(tempfile.mkdtemp(prefix="support-integration-", dir=approved))
    try:
        result = subprocess.run(
            [sys.executable, "-B", str(Path(__file__).resolve()), str(workspace)],
            cwd=ROOT, creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0), timeout=180,
            stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True,
        )
        print(result.stdout, end="")
        if result.returncode:
            raise SystemExit(result.returncode)
    finally:
        shutil.rmtree(workspace)


if __name__ == "__main__":
    main()
