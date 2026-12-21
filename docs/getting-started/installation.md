# Installation

[Index](../README.md) · [First check](first-check.md) · [Agents](agents.md) · [Contributing](../contributing.md)

The one-line install below is the main path and needs no clone. The pip package `bob-quality` provides the `bob` command; the skills go to the project's `.agents/skills`.

## Install

Run this at the root of your project (a git repository):

```bash
curl -fsSL https://github.com/fazedordecodigo/bob/releases/latest/download/install.sh | sh
```

For messages in Brazilian Portuguese, add `-s -- --lang pt-BR` after `sh`.

The command installs bob in `BOB_HOME` (by default `~/.local/share/bob-quality`), links `bob` in `~/.local/bin`, and adds that folder to the `PATH` in your shell profile. Then it runs `bob setup` in the project, which installs the pinned npm tools, gitleaks `8.30.1`, the skills in `.agents/skills`, `bob.yaml`, and the pre-push hook. It uses no `git clone`, no plugin, and no `sudo`.

Requirements: Python 3.10 or newer, Node `>=22.18.0 <23 || >=24.11.0 <25` with npm, git, curl, and `sha256sum` or `shasum`. Linux and macOS, on x64 and arm64.

### Alternative: ask your AI agent

This path does not use `install.sh`. Paste [the AI agent prompt](../install-prompt.en.md) into your agent at the project root; it installs step by step and reaches the same result. If the two paths differ, the one-line install wins.

## Update

```bash
bob update
bob --version
```

`bob update` reads the latest release. When it is newer than your bob, it downloads that release's `install.sh`, checks its sha256, and runs it in the project. When only the project is behind, it runs `bob setup`. `bob --version` shows the bob version and the version of the project skills.

If the GitHub API rate limit is reached, `bob update` tries the public releases page. If that fails, set `GITHUB_TOKEN` (or `GH_TOKEN`) in your environment and retry.

## Development install (from a clone)

The rest of this page installs bob from a clone of <https://github.com/fazedordecodigo/bob>, to work on bob itself.

## Requirements

- Python 3.10 or newer. CI (`.github/workflows/ci.yml`) runs 3.10 and 3.12. `requires-python` in `pyproject.toml` is `>=3.10`.
- Node `>=22.18.0 <23 || >=24.11.0 <25`. `bob doctor` accepts that range (from `package.json`). Node 20, Node 23, Node 24 before 24.11.0, and a `-rc` suffix make `doctor` exit `4`. A prerelease does not match the `X.Y.Z` pattern `_node_version` requires.
- For the npm tools, `npm ci` at the clone root, or `bob doctor --install` after the package is installed.
- For `bob doctor` and the TypeScript security gate, [install uv](https://docs.astral.sh/uv/getting-started/installation/) so `uvx` is on `PATH`. Bob does not install uv or require it for `bob setup`.

On a current Ubuntu the system Python refuses `pip install` under PEP 668. Use a venv. For Node, run `fnm install 22.18.0` or `nvm install 22.18.0`, or download the `.tar.gz` from <https://nodejs.org/dist/v22.18.0/>. [AGENTS.md](https://github.com/fazedordecodigo/bob/blob/main/AGENTS.md) prefers the `.tar.gz` over the `.tar.xz` when the image has no `xz`.

The composite GitHub Action installs Node `22.18.0` (`.github/actions/bob/action.yml`). That pin is the Action's setup step. It is inside the range `bob doctor` accepts. See [CI](../guides/ci.md).

## The pip package

`pyproject.toml` declares the name `bob-quality`, version `0.1.0`, and the script:

```toml
[project.scripts]
bob = "bob_quality.cli:main"
```

Pinned Python dependencies in the package are `lizard==1.26.1`, `deptry==0.25.1`, `coverage==7.16.2`, `diff-cover==10.6.0`, `PyYAML==6.0.5`, `import-linter==2.15`, `grimp==3.18`, `mutmut==3.10.0`, `complexipy==9.0.0`, `bandit==1.9.4`, and `vulture==2.16`. The `dev` extra brings `pytest==9.2.0`, `jsonschema==4.26.0`, `build==1.6.1`, and `twine==7.0.0`. On Python older than 3.11 the extra also pins `tomli==2.5.0`. Semgrep 1.180.0 is not a dependency. The security gate runs `uvx --from semgrep==1.180.0`.

In a checkout, for development:

```bash
python3 -m venv .venv && . .venv/bin/activate
python -m pip install -e '.[dev]' 'uv==0.13.0'
npm ci
bob doctor
```

`pip install -e '.[dev]'` installs the `bob` command and the Python tools. `npm ci` installs, from the root `package.json` (`name`: `bob-quality-tools`), `c8@12.0.0`, `vitest@5.1.2`, `jscpd@5.4.4`, `dependency-cruiser@18.9.1`, `eslint@9.39.5`, `eslint-plugin-sonarjs@2.0.4`, `knip@6.56.2`, `@stryker-mutator/core@10.1.1`, and `@stryker-mutator/vitest-runner@10.1.1`. `bob doctor` lists each tool with the expected version and the found version and exits `0` only when every pin matches.

The pip-installed package carries `package.json`, `package-lock.json`, and `js/` (`tool.setuptools.package-data` in `pyproject.toml`). `bob doctor --install` runs `npm ci` in that package. If npm fails there with `EACCES`, `EPERM`, or `EROFS`, the install goes to `$XDG_CACHE_HOME/bob-quality` or `~/.cache/bob-quality` (`src/bob_quality/npm_tools.py`). Any other npm error exits `4` and prints the command. If the package directory is not writable, the doctor message asks for `bob doctor --install`.

The wheel carries the skills, their manifest, and `LICENSE` under `bob_quality/plugin/` (`tool.setuptools.package-data` in `pyproject.toml`). `bob setup` copies them from there, so a pip install needs no clone. See [Agents](agents.md).

On an editable checkout, `src/bob_quality/package.json` is a symlink to the root `package.json`. `bob doctor --install` installs at that root, the same place as `npm ci`. If `src/bob_quality/node_modules` already exists from an older `--install`, delete that directory before `pytest`. It breaks `tests/test_mutmut_dogfood.py`.

## Next

Run the [first check](first-check.md), or install the skills with [Agents](agents.md).
