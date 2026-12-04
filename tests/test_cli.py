from pathlib import Path
import subprocess
import sys
import unittest


ROOT = Path(__file__).resolve().parents[1]


class CliTests(unittest.TestCase):
    def run_cli(self, arguments):
        script = """
import runpy, socket, sys, types
def blocked(*args, **kwargs):
    raise AssertionError("Network and configuration loading are forbidden in parser checks")
socket.socket.connect = blocked
socket.socket.connect_ex = blocked
socket.getaddrinfo = blocked
sys.modules["dotenv"] = types.SimpleNamespace(load_dotenv=blocked)
sys.argv = ["main.py"] + ARGUMENTS
exit_code = 0
try:
    runpy.run_path("code/main.py", run_name="__main__")
except SystemExit as error:
    exit_code = error.code
assert not {"nltk", "chromadb", "sentence_transformers", "agent", "indexer"} & sys.modules.keys()
raise SystemExit(exit_code)
""".replace("ARGUMENTS", repr(arguments))
        return subprocess.run(
            [sys.executable, "-B", "-c", script], cwd=ROOT,
            capture_output=True, text=True, timeout=30
        )

    def test_help_runs_without_network_configuration_or_model_imports(self):
        result = self.run_cli(["--help"])
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        self.assertIn("--provider", result.stdout)

    def test_conflicting_operations_are_rejected(self):
        result = self.run_cli(["--index", "--sample", "--no-context"])
        self.assertEqual(result.returncode, 2, result.stdout + result.stderr)

    def test_no_operation_shows_help_without_configuration_loading(self):
        result = self.run_cli([])
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        self.assertIn("--provider", result.stdout)


if __name__ == "__main__":
    unittest.main()
