"""Write one release version into every file that names it.

Usage: python scripts/set_version.py X.Y.Z
"""

from pathlib import Path
import re
import sys
import tomllib


ROOT = Path(__file__).resolve().parents[1]
IMAGE = "ghcr.io/sidey79/fhem-mcp:"

# file -> literal text in front of the version
LOCATIONS = {
    "pyproject.toml": ['\nversion = "'],
    "compose.yaml": [IMAGE],
    "server/fhem-mcp.yaml": ["\nversion: ", IMAGE],
    "src/fhem_mcp/stdio_server.py": ['"version": "'],
    "README.md": [IMAGE],
    "docs/streamable-http.md": [IMAGE],
}


def current_version(root: Path = ROOT) -> str:
    return tomllib.loads((root / "pyproject.toml").read_text())["project"]["version"]


def set_version(new: str, root: Path = ROOT) -> None:
    if not re.fullmatch(r"\d+\.\d+\.\d+", new):
        raise ValueError(f"not a MAJOR.MINOR.PATCH version: {new!r}")
    old = current_version(root)
    contents = {}
    for name, prefixes in LOCATIONS.items():
        text = (root / name).read_text()
        for prefix in prefixes:
            pattern = re.escape(prefix + old) + r"(?![\w.])"
            text, count = re.subn(pattern, lambda _: prefix + new, text)
            if not count:
                raise ValueError(f"{name}: {(prefix + old).strip()!r} not found")
        contents[name] = text
    # Write only after every location matched, so a failure leaves the tree untouched.
    for name, text in contents.items():
        (root / name).write_text(text)


if __name__ == "__main__":
    if len(sys.argv) != 2:
        sys.exit(__doc__)
    try:
        set_version(sys.argv[1])
    except ValueError as error:
        sys.exit(str(error))
