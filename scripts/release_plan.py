"""Decide whether a release is due and which version it gets. Changes nothing.

Modes:
  weekly    patch release if image-relevant files changed since the last release
  version   release the version set in pyproject.toml (manual, any level)
  tag       check that the tag of a hand-made GitHub release matches that version
"""

import argparse
from pathlib import Path
import re
import subprocess
import sys
import tomllib


TAG = re.compile(r"v(\d+)\.(\d+)\.(\d+)")

# Files that end up in the image. README.md is copied for package metadata only.
IMAGE_PATHS = ("Dockerfile", ".dockerignore", "pyproject.toml", "src")


class ReleaseError(Exception):
    pass


def git(root: Path, *args: str) -> str:
    return subprocess.run(
        ["git", "-C", str(root), *args], check=True, capture_output=True, text=True
    ).stdout.strip()


def parse(version: str) -> tuple[int, ...]:
    return tuple(int(part) for part in version.split("."))


def released_versions(root: Path) -> dict[str, str]:
    """Map released version -> git ref, taken from the vX.Y.Z tags."""
    return {tag[1:]: tag for tag in git(root, "tag", "--list").split() if TAG.fullmatch(tag)}


def image_metadata(text: str) -> dict:
    """The parts of pyproject.toml that influence the image."""
    data = tomllib.loads(text)
    project = dict(data.get("project", {}))
    project.pop("version", None)
    extras = dict(project.get("optional-dependencies", {}))
    extras.pop("dev", None)
    project["optional-dependencies"] = extras
    return {
        "build-system": data.get("build-system"),
        "project": project,
        "setuptools": data.get("tool", {}).get("setuptools"),
    }


def changed_image_files(root: Path, ref: str) -> list[str]:
    # A patch release tag sits on a version commit next to main, so compare
    # against the commit on main it was cut from.
    base = git(root, "merge-base", ref, "HEAD")
    changed = git(root, "diff", "--name-only", base, "HEAD", "--", *IMAGE_PATHS).splitlines()
    if "pyproject.toml" in changed:
        before = image_metadata(git(root, "show", f"{base}:pyproject.toml"))
        after = image_metadata(git(root, "show", "HEAD:pyproject.toml"))
        if before == after:
            changed.remove("pyproject.toml")
    return changed


def plan(root: Path, mode: str, tag: str = "", last_release: str = "") -> dict:
    file_version = tomllib.loads((root / "pyproject.toml").read_text())["project"]["version"]
    released = released_versions(root)
    if last_release:  # dry run: pretend VERSION was released from REF
        version, _, ref = last_release.partition("@")
        released = {version: ref}
    latest = max(released, key=parse, default="")

    def result(version: str, reason: str, changed: list[str] | None = None) -> dict:
        others = [v for v in released if v != version]
        newest = bool(version) and all(parse(version) > parse(v) for v in others)
        return {
            "release": bool(version),
            "version": version,
            "latest": newest,
            "previous_tag": f"v{latest}" if latest and latest != version else "",
            "reason": reason,
            "changed": changed or [],
        }

    if mode == "tag":
        if tag != f"v{file_version}":
            raise ReleaseError(f"tag {tag!r} does not match version {file_version} in pyproject.toml")
        return result(file_version, f"GitHub release {tag}")

    if mode == "version":
        if latest and parse(file_version) <= parse(latest):
            raise ReleaseError(
                f"version {file_version} is not newer than the last release {latest};"
                " raise it in a pull request first"
            )
        return result(file_version, "manual release of the version in pyproject.toml")

    if not latest:
        return result("", "no release yet; the first release has to be started by hand")
    if parse(file_version)[:2] > parse(latest)[:2]:
        return result(
            "",
            f"pyproject.toml is at {file_version}, last release is {latest}:"
            " minor and major releases have to be started by hand",
        )
    changed = changed_image_files(root, released[latest])
    if not changed:
        return result("", f"no image-relevant change since {latest}")
    major, minor, patch = parse(latest)
    version = max(f"{major}.{minor}.{patch + 1}", file_version, key=parse)
    return result(version, f"image-relevant changes since {latest}", changed)


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawTextHelpFormatter)
    parser.add_argument("mode", choices=("weekly", "version", "tag"))
    parser.add_argument("--root", type=Path, default=Path(__file__).resolve().parents[1])
    parser.add_argument("--tag", default="", help="release tag (mode tag)")
    parser.add_argument("--last-release", default="", metavar="VERSION@REF", help="dry run only")
    parser.add_argument("--output", type=Path, help="append key=value lines (GITHUB_OUTPUT)")
    args = parser.parse_args(argv)

    try:
        decision = plan(args.root, args.mode, args.tag, args.last_release)
    except ReleaseError as error:
        print(f"error: {error}", file=sys.stderr)
        return 1

    if decision["release"]:
        print(f"Release {decision['version']}: {decision['reason']}")
    else:
        print(f"No release: {decision['reason']}")
    for name in decision["changed"]:
        print(f"- {name}")

    if args.output:
        with args.output.open("a") as output:
            for key in ("release", "latest"):
                print(f"{key}={str(decision[key]).lower()}", file=output)
            for key in ("version", "previous_tag"):
                print(f"{key}={decision[key]}", file=output)
    return 0


if __name__ == "__main__":
    sys.exit(main())
