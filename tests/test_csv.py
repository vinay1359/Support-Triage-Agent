import importlib.util
import io
import os
from pathlib import Path
import sys
import tempfile
import types
import unittest
from unittest.mock import Mock, patch

import pandas
from rich.console import Console


ROOT = Path(__file__).resolve().parents[1]


class CsvTests(unittest.TestCase):
    def setUp(self):
        self.directory = tempfile.TemporaryDirectory()
        self.addCleanup(self.directory.cleanup)
        self.root = Path(self.directory.name)
        self.input = self.root / "tickets.csv"
        self.output = self.root / "results.csv"
        self.result = {
            "status": "replied",
            "product_area": "settings",
            "response": "A synthetic draft",
            "justification": "Synthetic test evidence",
            "request_type": "product_issue",
        }
        self.factory = Mock()
        self.factory.return_value.process_ticket.return_value = self.result
        modules = {
            "agent": types.SimpleNamespace(TriageAgent=self.factory),
            "indexer": types.SimpleNamespace(ContextualIndexer=Mock()),
        }
        self.module_patch = patch.dict(sys.modules, modules)
        self.module_patch.start()
        self.addCleanup(self.module_patch.stop)
        spec = importlib.util.spec_from_file_location("csv_test_cli", ROOT / "code" / "main.py")
        self.cli = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(self.cli)
        self.cli.console = Console(file=io.StringIO(), force_terminal=False)

    def write_input(self, text):
        self.input.write_text(text, encoding="utf-8")

    def run_batch(self, output=None):
        self.cli.process_csv(str(self.input), str(output or self.output), no_context=True)

    def assert_rejected(self, text):
        self.write_input(text)
        self.output.write_bytes(b"previous output")
        with self.assertRaises(SystemExit) as caught:
            self.run_batch()
        self.assertNotEqual(caught.exception.code, 0)
        self.factory.assert_not_called()
        self.assertEqual(self.output.read_bytes(), b"previous output")

    def test_missing_issue_header_is_rejected_before_agent_initialization(self):
        self.assert_rejected("Isssue,Subject\nQuestion,Settings\n")

    def test_duplicate_headers_are_rejected(self):
        self.assert_rejected("Issue,Issue\nQuestion,Other\n")

    def test_malformed_rows_are_rejected(self):
        self.assert_rejected('Issue,Subject\n"Unclosed,question\n')

    def test_rows_with_wrong_column_count_are_rejected(self):
        self.assert_rejected("Issue,Subject\nQuestion,Settings,Unexpected\n")

    def test_empty_file_is_rejected(self):
        self.assert_rejected("")

    def test_header_only_file_is_rejected(self):
        self.assert_rejected("Issue,Subject,Company\n")

    def test_same_path_never_overwrites_input(self):
        self.write_input("Issue\nSynthetic question\n")
        before = self.input.read_bytes()
        with self.assertRaises(SystemExit):
            self.run_batch(self.input)
        self.factory.assert_not_called()
        self.assertEqual(self.input.read_bytes(), before)

    def test_hard_link_alias_is_rejected(self):
        self.write_input("Issue\nSynthetic question\n")
        try:
            os.link(self.input, self.output)
        except OSError as error:
            self.skipTest(f"Hard links unavailable: {error}")
        before = self.input.read_bytes()
        with self.assertRaises(SystemExit):
            self.run_batch()
        self.factory.assert_not_called()
        self.assertEqual(self.input.read_bytes(), before)

    def test_optional_columns_and_literal_na_are_preserved(self):
        self.write_input("Issue\nNA\n")
        self.run_batch()
        self.factory.return_value.process_ticket.assert_called_once_with("NA", "", "None")
        self.assertTrue(self.output.exists())

    def test_blank_ticket_never_reaches_agent(self):
        self.write_input('Issue,Subject,Company\n"   "," ",Claude\n')
        self.run_batch()
        self.factory.assert_not_called()
        self.factory.return_value.process_ticket.assert_not_called()
        import csv
        with self.output.open(newline="", encoding="utf-8") as stream:
            rows = list(csv.DictReader(stream))
        self.assertEqual(rows[0]["status"], "escalated")
        self.assertEqual(rows[0]["request_type"], "invalid")

    def test_symlink_alias_is_rejected(self):
        self.write_input("Issue\nSynthetic question\n")
        try:
            self.output.symlink_to(self.input)
        except OSError as error:
            self.skipTest(f"Symlinks unavailable: {error}")
        before = self.input.read_bytes()
        with self.assertRaises(SystemExit):
            self.run_batch()
        self.factory.assert_not_called()
        self.assertEqual(self.input.read_bytes(), before)

    def test_mixed_rows_keep_blank_escalation_in_position(self):
        self.write_input('Issue,Subject\nFirst question,\n"   "," "\nLast question,\n')
        self.run_batch()
        import csv
        with self.output.open(newline="", encoding="utf-8") as stream:
            rows = list(csv.DictReader(stream))
        self.assertEqual([row["status"] for row in rows], ["replied", "escalated", "replied"])
        self.assertEqual(self.factory.return_value.process_ticket.call_count, 2)

    def test_extra_columns_are_accepted_and_formula_text_is_sanitized(self):
        self.write_input("Issue,Historical label\nSynthetic question,old\n")
        self.result["response"] = "  =SUM(1,2)"
        self.run_batch()
        import csv
        with self.output.open(newline="", encoding="utf-8") as stream:
            rows = list(csv.DictReader(stream))
        self.assertEqual(list(rows[0]), list(self.result))
        self.assertEqual(rows[0]["response"], "'  =SUM(1,2)")

    def test_failed_serialization_preserves_saved_output(self):
        self.write_input("Issue\nSynthetic question\n")
        self.output.write_bytes(b"previous output")

        def partial_write(frame, destination, *args, **kwargs):
            if hasattr(destination, "write"):
                destination.write("partial")
            else:
                Path(destination).write_text("partial", encoding="utf-8")
            raise OSError("Simulated interrupted write")

        with patch.object(self.cli.pd.DataFrame, "to_csv", partial_write):
            with self.assertRaises(OSError):
                self.run_batch()
        self.assertEqual(self.output.read_bytes(), b"previous output")
        self.assertEqual(sorted(p.name for p in self.root.iterdir()), ["results.csv", "tickets.csv"])

    def test_failed_replace_preserves_saved_output(self):
        self.write_input("Issue\nSynthetic question\n")
        self.output.write_bytes(b"previous output")
        with patch("os.replace", side_effect=PermissionError("Output is open")):
            with self.assertRaises(PermissionError):
                self.run_batch()
        self.assertEqual(self.output.read_bytes(), b"previous output")
        self.assertEqual(sorted(p.name for p in self.root.iterdir()), ["results.csv", "tickets.csv"])

    def test_checkpoints_preserve_row_order(self):
        self.write_input("Issue\n" + "".join(f"Question {n}\n" for n in range(11)))
        self.factory.return_value.process_ticket.side_effect = [
            dict(self.result, response=f"Draft {n}") for n in range(11)
        ]
        self.run_batch()
        import csv
        with self.output.open(newline="", encoding="utf-8") as stream:
            rows = list(csv.DictReader(stream))
        self.assertEqual([row["response"] for row in rows], [f"Draft {n}" for n in range(11)])


if __name__ == "__main__":
    unittest.main()
