# Releasing

Pushing a version tag publishes to PyPI and the MCP registry. Everything before that can be undone.

## Steps

1. **Describe the release.** Add an entry such as `### 0.2.1 (beta)` at the top of the version log in `README.md`.
   If a forecast changed, include its error before and after (`backtest/replay.py`).

2. **Set the version.** This updates `pyproject.toml`, `uv.lock` and `server.json`, then runs the tests. If anything
   fails, it puts the files back.

   ```bash
   uv run python scripts/release.py 0.2.1
   ```

3. **Review with `git diff`, then commit and push.** Wait for the tests to pass on GitHub.

   ```bash
   git commit -am "chore: release 0.2.1"
   git push origin main
   ```

4. **Publish.** This cannot be undone: PyPI never accepts the same version twice.

   ```bash
   git tag -a v0.2.1 -m "v0.2.1"
   git push origin v0.2.1
   ```

5. **Check it** a few minutes later.

   ```bash
   uvx fantasy-basketball-mcp@0.2.1 doctor
   curl "https://registry.modelcontextprotocol.io/v0.1/servers?search=fantasy-basketball&version=latest"
   ```

## Choosing a number

While the project is in beta, raise the last number for fixes (0.2.1) and the middle one for new tools or changed
results (0.3.0).

## What the tag does

`.github/workflows/release.yml` runs four jobs, each only if the one before passed:

| Job | What it does |
| --- | --- |
| `test` | The full test suite on Linux, macOS and Windows |
| `build` | Checks the tag and the registry listing, builds the package, and starts the server from it |
| `publish` | Uploads to PyPI |
| `registry` | Waits for PyPI to show the version, then updates the MCP registry |

No passwords are stored. PyPI and the registry both recognize this GitHub repository. PyPI also trusts `release.yml` by
name, so renaming it breaks publishing.

## If something goes wrong

- **`test` or `build` failed:** nothing was published. Delete the tag with `git push --delete origin v0.2.1` and
  `git tag -d v0.2.1`, fix the problem, and tag again.
- **`publish` failed:** check PyPI. If the version is not there, rerun the job.
- **`registry` failed:** the PyPI release is fine. Rerun the job, or run `mcp-publisher login github` and
  `mcp-publisher publish` yourself.
- **A bad version is out:** yank it on PyPI, so new installs skip it, and release a fix under a new number.
