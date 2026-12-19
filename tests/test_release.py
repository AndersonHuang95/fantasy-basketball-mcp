"""The release script must refuse anything half-ready, and leave no mess behind."""

from pathlib import Path

import pytest

import release

LISTING = (Path(__file__).parents[1] / "server.json").read_text(encoding="utf-8")
LOG = "## Version log\n\n### 0.3.0 (beta)\n\n- Something.\n"


def test_a_newer_described_version_is_accepted():
    release.check_version("0.3.0", "0.2.0", LOG)
    release.check_version("0.10.0", "0.9.0", "### 0.10.0")  # compared as numbers, not text


@pytest.mark.parametrize(
    ("new", "message"),
    [
        ("v0.3.0", "not a version"),
        ("0.3", "not a version"),
        ("0.3.0b1", "not a version"),
        ("0.2.0", "not newer"),
        ("0.1.9", "not newer"),
        ("0.3.1", "version log"),
        ("0.30.0", "version log"),
    ],
)
def test_other_versions_are_refused(new, message):
    with pytest.raises(release.ReleaseError, match=message):
        release.check_version(new, "0.2.0", LOG)


def test_only_versions_change_in_the_listing():
    updated = release.with_version(LISTING, "9.9.9")
    changed = [new for old, new in zip(LISTING.splitlines(), updated.splitlines(), strict=True) if old != new]
    assert [line.strip() for line in changed] == ['"version": "9.9.9",'] * 2
    with pytest.raises(release.ReleaseError, match="found 0"):
        release.with_version("{}", "9.9.9")


def git(monkeypatch, **answers):
    replies = {"branch": "main", "status": "", "rev-parse": "abc", "tag": "", "fetch": ""} | answers
    monkeypatch.setattr(release, "run", lambda *command: replies[command[1]])


def test_the_version_log_may_be_uncommitted(monkeypatch):
    git(monkeypatch, status=" M README.md")
    release.check_repository("0.3.0")


@pytest.mark.parametrize(
    ("answers", "message"),
    [
        ({"branch": "fix"}, "Switch to main"),
        ({"status": " M README.md\n M src/a.py"}, r"first: src/a\.py"),
        ({"tag": "v0.3.0"}, "already exists"),
    ],
)
def test_an_unready_repository_is_refused(monkeypatch, answers, message):
    git(monkeypatch, **answers)
    with pytest.raises(release.ReleaseError, match=message):
        release.check_repository("0.3.0")


def test_failed_tests_put_the_files_back(monkeypatch, tmp_path):
    for name in release.CHANGED_BY_RELEASE:
        (tmp_path / name).write_text(LISTING, encoding="utf-8")

    def failing(*command):
        (tmp_path / "pyproject.toml").write_text("changed", encoding="utf-8")
        if "pytest" in command:
            raise release.ReleaseError("a test failed")
        return ""

    monkeypatch.setattr(release, "ROOT", tmp_path)
    monkeypatch.setattr(release, "run", failing)
    with pytest.raises(release.ReleaseError, match="a test failed"):
        release.set_version("9.9.9")
    assert {(tmp_path / n).read_text(encoding="utf-8") for n in release.CHANGED_BY_RELEASE} == {LISTING}
