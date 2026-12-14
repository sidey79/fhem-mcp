"""Publish a release image without ever overwriting one.

Usage: python scripts/registry.py publish IMAGE VERSION REVISION [--latest] --digests DIR

A publish that stopped half way can be run again: an image that already holds
VERSION and was built from REVISION is kept and only gets its missing tags.
"""

import argparse
import json
from pathlib import Path
import subprocess
import sys


# Index annotation that records which commit an image was built from.
REVISION = "org.opencontainers.image.revision"


class RegistryError(Exception):
    pass


def imagetools(*args: str) -> subprocess.CompletedProcess:
    return subprocess.run(
        ["docker", "buildx", "imagetools", *args], capture_output=True, text=True
    )


def published_revision(ref: str, run=imagetools) -> str | None:
    """None if the tag is free, otherwise the commit it was built from ("" if unknown).

    Only a clear "not found" counts as free; any other registry error stops.
    """
    result = run("inspect", "--raw", ref)
    if result.returncode == 0:
        return json.loads(result.stdout).get("annotations", {}).get(REVISION, "")
    if "not found" in result.stderr:
        return None
    raise RegistryError(result.stderr.strip())


def create(run, tags: list[str], sources: list[str], *options: str) -> None:
    args = [item for tag in tags for item in ("-t", tag)]
    result = run("create", *options, *args, *sources)
    if result.returncode != 0:
        raise RegistryError(result.stderr.strip())


def publish(
    image: str, version: str, revision: str, latest: bool, digests: list[str], run=imagetools
) -> list[str]:
    """Tag the pushed digests as VERSION and return the tags that were written."""
    release = f"{image}:{version}"
    existing = published_revision(release, run)
    if existing is not None and existing != revision:
        raise RegistryError(
            f"{release} is already published (built from {existing or 'an unknown commit'})"
        )

    moving = []
    sha_tag = f"{image}:sha-{revision[:7]}"
    if published_revision(sha_tag, run) is None:
        moving.append(sha_tag)
    if latest:
        moving.append(f"{image}:latest")

    if existing is None:
        if not digests:
            raise RegistryError("no image digests to publish")
        tags = [release, *moving]
        sources = [f"{image}@sha256:{digest}" for digest in digests]
        create(run, tags, sources, "--annotation", f"index:{REVISION}={revision}")
        return tags
    if moving:
        create(run, moving, [release])
    return moving


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawTextHelpFormatter)
    parser.add_argument("command", choices=("publish",))
    parser.add_argument("image")
    parser.add_argument("version")
    parser.add_argument("revision")
    parser.add_argument("--latest", action="store_true")
    parser.add_argument("--digests", type=Path, required=True, help="directory with one file per digest")
    args = parser.parse_args(argv)

    digests = sorted(path.name for path in args.digests.iterdir())
    try:
        tags = publish(args.image, args.version, args.revision, args.latest, digests)
    except RegistryError as error:
        print(f"::error::{error}", file=sys.stderr)
        return 1
    print("Tagged: " + (", ".join(tags) or "nothing, all tags exist"))
    return 0


if __name__ == "__main__":
    sys.exit(main())
