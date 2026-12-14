import json
from pathlib import Path
import shutil
import subprocess
import sys

import pytest


ROOT = Path(__file__).parents[1]
sys.path.insert(0, str(ROOT / "scripts"))

from registry import REVISION, RegistryError, publish, published_revision  # noqa: E402
from release_plan import ReleaseError, main, plan  # noqa: E402
from set_version import LOCATIONS, current_version, set_version  # noqa: E402


PYPROJECT = """[project]
name = "demo"
version = "{version}"
dependencies = ["{dependency}"]

[project.optional-dependencies]
dev = ["{dev}"]
"""


def git(root: Path, *args: str) -> None:
    subprocess.run(
        ["git", "-C", str(root), "-c", "user.name=t", "-c", "user.email=t@example.invalid",
         "-c", "commit.gpgsign=false", "-c", "tag.gpgsign=false", *args],
        check=True, capture_output=True,
    )


def commit(root: Path, name: str, text: str) -> None:
    path = root / name
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(text)
    git(root, "add", name)
    git(root, "commit", "-m", name)


def pyproject(version: str = "1.0.0", dependency: str = "a==1", dev: str = "pytest") -> str:
    return PYPROJECT.format(version=version, dependency=dependency, dev=dev)


@pytest.fixture
def repo(tmp_path: Path) -> Path:
    git(tmp_path, "init", "-b", "main")
    commit(tmp_path, "pyproject.toml", pyproject())
    commit(tmp_path, "Dockerfile", "FROM python\n")
    git(tmp_path, "tag", "v1.0.0")
    return tmp_path


def test_no_release_without_image_relevant_change(repo: Path) -> None:
    commit(repo, "README.md", "docs")
    commit(repo, "tests/test_x.py", "")
    commit(repo, "pyproject.toml", pyproject(dev="pytest>=9"))
    decision = plan(repo, "weekly")
    assert not decision["release"]
    assert "no image-relevant change" in decision["reason"]


@pytest.mark.parametrize(
    ("name", "text"),
    [
        ("Dockerfile", "FROM python@sha256:1\n"),
        ("src/demo.py", "x = 1\n"),
        ("pyproject.toml", pyproject(dependency="a==2")),
    ],
)
def test_image_relevant_change_cuts_a_patch_release(repo: Path, name: str, text: str) -> None:
    commit(repo, name, text)
    decision = plan(repo, "weekly")
    assert (decision["version"], decision["changed"], decision["latest"]) == ("1.0.1", [name], True)
    assert decision["previous_tag"] == "v1.0.0"


def test_tag_next_to_main_is_compared_with_its_parent(repo: Path) -> None:
    commit(repo, "src/demo.py", "x = 1\n")
    git(repo, "checkout", "--detach")
    commit(repo, "pyproject.toml", pyproject("1.0.1"))
    git(repo, "tag", "v1.0.1")
    git(repo, "checkout", "main")
    assert not plan(repo, "weekly")["release"]
    commit(repo, "src/demo.py", "x = 2\n")
    assert plan(repo, "weekly")["version"] == "1.0.2"


@pytest.mark.parametrize("version", ["1.1.0", "2.0.0"])
def test_weekly_run_never_releases_minor_or_major(repo: Path, version: str) -> None:
    commit(repo, "pyproject.toml", pyproject(version))
    commit(repo, "src/demo.py", "x = 1\n")
    assert not plan(repo, "weekly")["release"]
    assert plan(repo, "version")["version"] == version


def test_nothing_happens_before_the_first_release(repo: Path) -> None:
    git(repo, "tag", "-d", "v1.0.0")
    assert not plan(repo, "weekly")["release"]
    assert plan(repo, "version")["version"] == "1.0.0"


def test_a_released_version_is_not_released_again(repo: Path) -> None:
    with pytest.raises(ReleaseError):
        plan(repo, "version")


def test_hand_made_release_tag_must_match_the_version(repo: Path) -> None:
    assert plan(repo, "tag", tag="v1.0.0")["latest"]
    with pytest.raises(ReleaseError):
        plan(repo, "tag", tag="v1.0.1")


def test_set_version_updates_every_location(tmp_path: Path) -> None:
    for name in LOCATIONS:
        (tmp_path / name).parent.mkdir(parents=True, exist_ok=True)
        shutil.copy(ROOT / name, tmp_path / name)
    old = current_version(tmp_path)
    set_version("9.8.7", tmp_path)
    for name in LOCATIONS:
        text = (tmp_path / name).read_text()
        assert "9.8.7" in text
        assert f"fhem-mcp:{old}" not in text


def test_set_version_rejects_anything_but_a_plain_version(tmp_path: Path) -> None:
    with pytest.raises(ValueError):
        set_version("v1.0.0", tmp_path)


def test_writing_the_version_into_the_files_is_not_a_change(tmp_path: Path) -> None:
    git(tmp_path, "init", "-b", "main")
    for name in LOCATIONS:
        (tmp_path / name).parent.mkdir(parents=True, exist_ok=True)
        shutil.copy(ROOT / name, tmp_path / name)
    git(tmp_path, "add", ".")
    git(tmp_path, "commit", "-m", "release")
    major, minor, patch = current_version(tmp_path).split(".")
    git(tmp_path, "tag", f"v{major}.{minor}.{patch}")

    set_version(f"{major}.{minor}.{int(patch) + 1}", tmp_path)
    git(tmp_path, "commit", "-am", "catch up")
    assert not plan(tmp_path, "weekly")["release"]

    server = tmp_path / "src/fhem_mcp/stdio_server.py"
    server.write_text(server.read_text() + "# changed\n")
    git(tmp_path, "commit", "-am", "code")
    assert plan(tmp_path, "weekly")["changed"] == ["src/fhem_mcp/stdio_server.py"]


def head(root: Path) -> str:
    return subprocess.run(
        ["git", "-C", str(root), "rev-parse", "HEAD"], check=True, capture_output=True, text=True
    ).stdout.strip()


def test_unfinished_release_is_resumed_from_the_commit_of_the_image(repo: Path) -> None:
    commit(repo, "src/demo.py", "x = 1\n")
    built_from = head(repo)
    commit(repo, "src/demo.py", "x = 2\n")
    git(repo, "update-ref", "refs/remotes/origin/main", "HEAD")

    decision = plan(repo, "weekly", revision_of={"1.0.1": built_from}.get)
    assert (decision["version"], decision["sha"]) == ("1.0.1", built_from)
    assert plan(repo, "weekly", revision_of={}.get)["sha"] == ""
    with pytest.raises(ReleaseError, match="without a recorded commit"):
        plan(repo, "weekly", revision_of={"1.0.1": ""}.get)
    with pytest.raises(ReleaseError, match="not on main"):
        plan(repo, "weekly", revision_of={"1.0.1": "0" * 40}.get)


def test_prereleases_neither_move_latest_nor_count_as_a_release(repo: Path, capsys) -> None:
    commit(repo, "src/demo.py", "x = 1\n")
    git(repo, "tag", "v1.0.1")
    commit(repo, "src/demo.py", "x = 2\n")
    prereleases = ("v1.0.1",)

    decision = plan(repo, "weekly", prereleases=prereleases)
    # 1.0.1 is taken, and the last full release is still 1.0.0.
    assert (decision["version"], decision["previous_tag"], decision["latest"]) == (
        "1.0.2", "v1.0.0", True)

    commit(repo, "pyproject.toml", pyproject("1.0.1"))
    assert not plan(repo, "tag", tag="v1.0.1", prereleases=prereleases)["latest"]
    assert main(["latest", "--root", str(repo), "--version", "1.0.1",
                 "--prereleases", "v1.0.1"]) == 0
    assert capsys.readouterr().out.strip() == "false"


def test_an_old_run_does_not_move_latest_back(repo: Path, capsys) -> None:
    git(repo, "tag", "v1.1.0")
    main(["latest", "--root", str(repo), "--version", "1.0.2"])
    main(["latest", "--root", str(repo), "--version", "1.2.0"])
    assert capsys.readouterr().out.split() == ["false", "true"]


class FakeRegistry:
    """Stands in for "docker buildx imagetools": tag -> recorded commit."""

    def __init__(self, tags: dict[str, str] | None = None, fail_on: str = "") -> None:
        self.tags, self.fail_on = dict(tags or {}), fail_on

    def __call__(self, command: str, *args: str) -> subprocess.CompletedProcess:
        if command == "inspect":
            ref = args[-1]
            if ref not in self.tags:
                return subprocess.CompletedProcess([], 1, "", f"ERROR: {ref}: not found")
            annotations = {REVISION: self.tags[ref]} if self.tags[ref] else {}
            return subprocess.CompletedProcess([], 0, json.dumps({"annotations": annotations}), "")
        revision = self.tags.get(args[-1], "")
        for flag, value in zip(args, args[1:]):
            if flag == "--annotation":
                revision = value.partition("=")[2]
        for flag, value in zip(args, args[1:]):
            if flag == "-t":
                if value == self.fail_on:
                    return subprocess.CompletedProcess([], 1, "", "push failed")
                self.tags[value] = revision
        return subprocess.CompletedProcess([], 0, "", "")


def test_publish_resumes_after_a_partial_failure() -> None:
    registry = FakeRegistry(fail_on="img:latest")
    with pytest.raises(RegistryError):
        publish("img", "1.0.1", "a" * 40, True, ["1"], registry)
    assert "img:1.0.1" in registry.tags

    registry.fail_on = ""
    assert publish("img", "1.0.1", "a" * 40, True, ["2"], registry) == ["img:latest"]
    assert registry.tags["img:latest"] == "a" * 40
    assert publish("img", "1.0.1", "a" * 40, False, ["3"], registry) == []


@pytest.mark.parametrize("recorded", ["b" * 40, ""])
def test_publish_never_overwrites_another_image(recorded: str) -> None:
    registry = FakeRegistry({"img:1.0.1": recorded})
    with pytest.raises(RegistryError, match="already published"):
        publish("img", "1.0.1", "a" * 40, True, ["1"], registry)
    assert registry.tags == {"img:1.0.1": recorded}


def test_registry_errors_do_not_count_as_free() -> None:
    def denied(*args: str) -> subprocess.CompletedProcess:
        return subprocess.CompletedProcess([], 1, "", "ERROR: unauthorized")

    with pytest.raises(RegistryError):
        published_revision("img:1", denied)
