# Dependency pinning scanner

Scan a directory recursively or pass a single supported file. The scanner reads
declarations offline. It never runs project code, builds images or updates files.

## Run

Install [uv](https://docs.astral.sh/uv/getting-started/installation/), then
run these commands from the scanner directory.

```bash
uv sync --locked
uv run --locked scan.py ../securitycheckdemo
uv run --locked scan.py --require-digest ../dependabotdemo > report.json
```

The project requires Python 3.11 or newer. uv manages the interpreter and
the local `.venv`. The initial setup may require network access. After setup,
use `uv run --offline --locked scan.py PATH` for offline scans.

Keep exact dependency versions in `pyproject.toml` and commit `uv.lock`
alongside it. After changing a pin, run `uv lock` and rerun the tests.
Use `--locked` in CI so an outdated lockfile fails the run.

The scanner writes JSON to standard output by default. Use `--text` for a
plain text report. Existing commands using `--json` still work.

The default target is the working directory. For CI, run the scanner from a
trusted checkout against the proposed changes. Exit codes are **0** for a clean
scan, **1** for findings and **2** for errors (including no supported files).
Errors take precedence. The scanner continues checking other files after an
error. JSON contains `scanned`, `findings` and `errors`. Line numbers are
available for Docker instructions and requirements. Inline Dockerfile line
numbers are relative to the inline text.

## Container images

- Matches Dockerfile and Containerfile names including suffixes and prefixes,
  plus compose.yml, compose.yaml, docker-compose.yml and variants such as
  docker-compose.prod.yaml and compose.override.yml.
- Checks FROM, external COPY --from, RUN mount sources, syntax directives,
  Compose service images, inline Dockerfiles, docker-image:// build contexts
  and image volumes.
- Accepts a three-part numeric tag with optional v prefix and variant
  (e.g. `node:22.12.0-alpine`) or a SHA-256 digest with 64 hex characters.
  Missing tags, latest, stable, major-only tags, unresolved versions and
  nonstandard tags are flagged. Use `--allow-minor` for releases like
  `debian:12.15-slim`. Tags can be reassigned. Use `--require-digest` to
  require content pinning instead.
- Excludes scratch, prior named stages and numeric stage indices in copy/mount
  sources. Assumes a Compose service image is local when it has a build and
  no explicit pull policy, or its pull policy is build or never. A service
  with both build and image can still pull by default. Set pull_policy to
  build for a local build or always to check an explicitly pulled image.
  For other local images repeat `--local-image myapp:dev` with exact references.
  Bare image names and registry hosts alone do not establish locality.

## Dependency declarations

| Ecosystem | Files and policy |
| --- | --- |
| Python | requirements*.txt/.in, constraints equivalents, .txt/.in under requirements or constraints, pyproject.toml (project, extras, build, groups, Poetry), Pipfile. Exact equality, no wildcards. Poetry also accepts bare exact versions. |
| Node.js | package.json dependencies, dev, optional and peer dependencies. Exact x.y.z including prereleases and npm aliases. |
| PHP | composer.json require and require-dev. Exact x.y.z, excluding common platform requirements. |
| Rust | Cargo.toml dependencies including target and workspace tables. Use `=1.2.3` because bare versions allow updates. |
| Go | go.mod require and replace including blocks. Versioned modules and local replacement paths. |
| Java | pom.xml dependency versions including dependency management and simple same-file properties. Flags ranges, snapshots and unresolved properties. |
| .NET | .csproj, .fsproj, .vbproj and Directory.Packages.props. Explicit NuGet versions must use `[1.2.3]` for exact equality. |

Local paths and workspace references in supported formats are generally
excluded. Use full commit IDs for Git sources. A lockfile does not excuse
a floating declaration. Peer ranges can be intentional for published libraries.

## Scanning uv projects

Run `uv run --locked scan.py PATH` from the scanner directory. Pass a project
directory to check both declarations and lockfiles, or point directly at
`pyproject.toml`, `uv.lock`, a script, or its `.py.lock` file.

- Checks project dependencies, extras, build requirements, dependency groups,
  legacy uv dev dependencies, constraints, build constraints and overrides.
- Checks Git revisions and URL hashes in `[tool.uv.sources]`. Unconditional local
  paths and workspace sources are exempt. Index sources still need exact pins.
  Conditional sources are checked conservatively because a registry fallback
  can apply outside their markers.
- Reads PEP 723 metadata in Python scripts without executing them. Ordinary
  Python files do not count toward the number of scanned manifests.
- Checks resolved registry versions, Git commits and direct URL SHA-256 hashes
  in uv lockfiles. A locked version does not suppress a manifest finding.
  The scanner does not require a lockfile, check freshness, compare it to the
  manifest or evaluate workspace inheritance. Use `uv lock --check` separately
  in trusted projects to verify freshness.

## Scope and tests

This is a static policy check. It does not resolve transitive packages,
other lockfile formats, inherited or omitted Maven/NuGet versions, environment files,
Compose overrides, runtime build arguments or dynamically generated manifests.
Simple global ARG defaults are substituted in FROM. Files are discovered by
name, so custom filenames referenced by includes or build settings may be
missed. The Docker parser handles common instructions and continuations,
without full shell or heredoc parsing. Unsupported formats are skipped.
The scanner skips symlink directories and common dependency, virtual
environment and VCS folders. See SKIP in scan.py for the full list.

## Test fixtures

The two trees under `tests/fixtures/` contain matching examples for each
supported ecosystem, including Containerfile, Dockerfile, compose.yml and
docker-compose.yaml. Run these commands from the scanner directory.

```bash
uv run --locked python -m unittest discover -s tests -v
uv run --locked scan.py tests/fixtures/pinned       # 20 files, 0 findings, exit 0
uv run --locked scan.py tests/fixtures/unpinned     # 20 files, 38 findings, exit 1
uv run --locked scan.py tests/fixtures/unpinned/oci # 4 files, 9 findings, exit 1
```

These are static scanner inputs. Some references are synthetic or intentionally
invalid. No builds, downloads or package installations are needed to exercise
the fixtures once the scanner dependencies are installed. Scanning this whole
repository includes the deliberately unpinned examples. To check only the
scanner's dependencies, run `uv run --locked scan.py pyproject.toml` and
`uv run --locked scan.py uv.lock`.

## Linux x86-64 releases

Each push to `main` builds the tip commit on the self-hosted Linux x86-64
runner labelled `kel-gitrunner1`. It needs `file`, `binutils`, `ldd` and an
executable runner temp directory. The workflow uses a private directory under
`RUNNER_TEMP` so the system temporary mounts can stay `noexec`. It runs
the tests, builds a single PyInstaller executable, checks its architecture and
runs both fixture suites against it. Only the publishing job, which runs on
GitHub-hosted Ubuntu 24.04, has write access.
The tag is `main-<full commit SHA>`. Reruns skip an already published release.

Download `dependency-pinning-scanner-linux-amd64` and `SHA256SUMS` from the
same GitHub Release. In the download directory, run

```bash
sha256sum --check SHA256SUMS &&
  chmod +x dependency-pinning-scanner-linux-amd64 &&
  ./dependency-pinning-scanner-linux-amd64 /path/to/repository
```

The executable bundles Python and the scanner dependencies. Target glibc-based
x86-64 Linux compatible with the build host’s glibc. The one-file bundle needs a writable
temporary directory that allows execution. The checksum detects mismatched or
corrupt downloads. Build-only wheel versions and hashes live in
`requirements-build.txt`, separate from the runtime lockfile.
