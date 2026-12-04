import importlib.util
from importlib.metadata import PackageNotFoundError
from pathlib import Path
from types import SimpleNamespace
import unittest


SPEC = importlib.util.spec_from_file_location(
    "dependency_lock_tests", Path(__file__).resolve().parents[1] / "code" / "lock_dependencies.py"
)
locking = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(locking)


class DependencyTests(unittest.TestCase):
    def distribution(self, name):
        packages = {
            "app": SimpleNamespace(version="1.0", requires=["lib>=2", "other; extra == 'optional'"], metadata={}),
            "lib": SimpleNamespace(version="2.0", requires=[], metadata={}),
            "other": SimpleNamespace(version="3.0", requires=["lib<3"], metadata={}),
        }
        if name not in packages:
            raise PackageNotFoundError(name)
        return packages[name]

    def test_exact_transitive_versions_exclude_unrelated_packages(self):
        self.assertEqual(
            locking.resolve_installed(["app==1.0"], self.distribution),
            {"app": "1.0", "lib": "2.0"},
        )

    def test_requested_extras_are_validated(self):
        self.assertEqual(
            locking.resolve_installed(["app[optional]==1.0"], self.distribution),
            {"app": "1.0", "lib": "2.0", "other": "3.0"},
        )

    def test_conflicting_installed_version_is_rejected(self):
        with self.assertRaises(ValueError):
            locking.resolve_installed(["app==1.0", "lib>=3"], self.distribution)

    def test_missing_dependency_is_rejected(self):
        with self.assertRaises(ValueError):
            locking.resolve_installed(["missing"], self.distribution)

    def test_platform_markers_exclude_inapplicable_requirements(self):
        self.assertEqual(
            locking.resolve_installed(["missing; python_version < '2'"], self.distribution), {}
        )

    def test_unsupported_python_requirement_is_rejected(self):
        package = SimpleNamespace(version="1.0", requires=[], metadata={"Requires-Python": "<2"})
        with self.assertRaises(ValueError):
            locking.resolve_installed(["app"], lambda name: package)


if __name__ == "__main__":
    unittest.main()
