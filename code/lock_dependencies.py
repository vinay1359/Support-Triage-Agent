"""Validate the project's installed dependency closure before writing exact pins."""

import argparse
from importlib import metadata
import os
from pathlib import Path
import platform
from tempfile import NamedTemporaryFile

from packaging.requirements import Requirement
from packaging.specifiers import SpecifierSet
from packaging.utils import canonicalize_name


APP_DIR = Path(__file__).resolve().parent


def resolve_installed(requirements, distribution=metadata.distribution):
    pending = [(Requirement(line), "") for line in requirements]
    resolved = {}
    visited = set()
    while pending:
        requirement, extra = pending.pop()
        if requirement.marker and not requirement.marker.evaluate({"extra": extra}):
            continue
        name = canonicalize_name(requirement.name)
        try:
            package = distribution(name)
        except metadata.PackageNotFoundError as error:
            raise ValueError(f"Missing dependency: {requirement}") from error
        if package.version not in requirement.specifier:
            raise ValueError(f"Incompatible dependency: {requirement}; installed {package.version}")
        python_requirement = package.metadata.get("Requires-Python")
        if python_requirement and platform.python_version() not in SpecifierSet(python_requirement):
            raise ValueError(f"{name} requires Python {python_requirement}")
        resolved[name] = package.version
        for selected_extra in {""} | set(requirement.extras):
            key = (name, selected_extra)
            if key not in visited:
                visited.add(key)
                pending.extend((Requirement(value), selected_extra) for value in package.requires or [])
    return resolved


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--check", action="store_true", help="Validate without creating or changing a lock")
    parser.add_argument("--output", type=Path, default=APP_DIR / "requirements.lock")
    args = parser.parse_args()
    roots = [
        line.split("#", 1)[0].strip()
        for line in (APP_DIR / "requirements.txt").read_text(encoding="utf-8").splitlines()
    ]
    try:
        resolved = resolve_installed([line for line in roots if line])
    except (ValueError, metadata.PackageNotFoundError) as error:
        parser.exit(1, f"{error}\nInstall requirements in an isolated environment before generating its lock.\n")
    if args.check:
        print(f"Validated {len(resolved)} project dependencies.")
        return
    content = (
        f"# Validated installed closure: {platform.system()} / Python {platform.python_version()}\n"
        "# Exact versions, not wheel hashes. Generate after installation and pip check.\n"
        + "".join(f"{name}=={version}\n" for name, version in sorted(resolved.items()))
    )
    temporary = None
    try:
        with NamedTemporaryFile(
            mode="w", encoding="utf-8", dir=args.output.resolve().parent,
            prefix=f".{args.output.name}.", suffix=".tmp", delete=False
        ) as stream:
            temporary = Path(stream.name)
            stream.write(content)
            stream.flush()
            os.fsync(stream.fileno())
        os.replace(temporary, args.output)
    finally:
        if temporary is not None:
            temporary.unlink(missing_ok=True)
    print(f"Wrote {len(resolved)} exact dependency pins to {args.output}.")


if __name__ == "__main__":
    main()
