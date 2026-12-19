"""Prepare a release: set the new version everywhere, then run the tests.

    uv run python scripts/release.py 0.2.1

Nothing is committed, tagged or published. See RELEASING.md for the rest.
"""

import argparse
import re
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).parents[1]
CHANGED_BY_RELEASE = ("pyproject.toml", "uv.lock", "server.json")
VERSION_LOG = "README.md"
VERSION_FORMAT = re.compile(r"(0|[1-9]\d*)\.(0|[1-9]\d*)\.(0|[1-9]\d*)")
LISTED_VERSION = re.compile(r'("version":\s*")([^"]+)(")')
LISTED_VERSIONS = 2  # the server itself, and its PyPI package


class ReleaseError(Exception):
    """Something to fix before releasing; the message says what."""


def run(*command: str) -> str:
    done = subprocess.run(command, cwd=ROOT, capture_output=True, text=True, encoding="utf-8")  # noqa: S603
    if done.returncode:
        raise ReleaseError(f"`{' '.join(command)}` failed:\n{done.stdout}{done.stderr}".rstrip())
    return done.stdout.rstrip()


def parse(version: str) -> tuple[int, ...]:
    if not VERSION_FORMAT.fullmatch(version):
        raise ReleaseError(f"{version!r} is not a version like 0.2.1.")
    return tuple(int(part) for part in version.split("."))


def check_version(new: str, current: str, log: str) -> None:
    """The version must move forward and be described in the version log."""
    if parse(new) <= parse(current):
        raise ReleaseError(f"{new} is not newer than the current version, {current}.")
    if not re.search(rf"^### {re.escape(new)}(\s|$)", log, re.MULTILINE):
        raise ReleaseError(f"Add a '### {new}' entry to the version log in {VERSION_LOG} first.")


def check_repository(new: str) -> None:
    """Release only what is on GitHub's main, plus the version log entry."""
    if (branch := run("git", "branch", "--show-current")) != "main":
        raise ReleaseError(f"Switch to main first; this is {branch or 'no branch'}.")
    changed = {line[3:] for line in run("git", "status", "--porcelain").splitlines()}
    if unexpected := sorted(changed - {VERSION_LOG}):
        raise ReleaseError(f"Commit or undo these first: {', '.join(unexpected)}.")
    run("git", "fetch", "--quiet", "--tags", "origin", "main")
    if run("git", "rev-parse", "HEAD") != run("git", "rev-parse", "origin/main"):
        raise ReleaseError("main differs from GitHub. Pull or push first.")
    if run("git", "tag", "--list", f"v{new}"):
        raise ReleaseError(f"Tag v{new} already exists.")


def with_version(listing: str, new: str) -> str:
    """server.json with every version replaced and its layout untouched."""
    updated, count = LISTED_VERSION.subn(rf"\g<1>{new}\g<3>", listing)
    if count != LISTED_VERSIONS:
        raise ReleaseError(f"Expected {LISTED_VERSIONS} versions in server.json, found {count}.")
    return updated


def set_version(new: str) -> None:
    """Update every file and run the tests, or put the files back."""
    before = {name: (ROOT / name).read_bytes() for name in CHANGED_BY_RELEASE}
    try:
        listing = with_version(before["server.json"].decode("utf-8"), new)
        (ROOT / "server.json").write_bytes(listing.encode("utf-8"))
        run("uv", "version", new)  # also updates uv.lock and the installed copy
        print("Running the tests...")
        run("uv", "run", "pytest", "-q")
    except BaseException:  # including Ctrl-C
        for name, content in before.items():
            (ROOT / name).write_bytes(content)
        print("Stopped. The version files are back as they were; `uv sync` resets the installed copy.")
        raise


def main() -> None:
    parser = argparse.ArgumentParser(
        description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter
    )
    parser.add_argument("version", help="The new version, such as 0.2.1.")
    new = parser.parse_args().version
    try:
        check_version(new, run("uv", "version", "--short"), (ROOT / VERSION_LOG).read_text(encoding="utf-8"))
        check_repository(new)
        set_version(new)
    except ReleaseError as problem:
        sys.exit(str(problem))
    print(
        f"""Ready. Review the changes with `git diff`, then:

  git commit -am "chore: release {new}"
  git push origin main

When the tests pass on GitHub, publish. This cannot be undone:

  git tag -a v{new} -m "v{new}"
  git push origin v{new}"""
    )


if __name__ == "__main__":
    main()
