from pathlib import Path
import shutil
import subprocess
import sys

import pytest


ROOT = Path(__file__).parents[1]
sys.path.insert(0, str(ROOT / "scripts"))

from release_plan import ReleaseError, plan  # noqa: E402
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
