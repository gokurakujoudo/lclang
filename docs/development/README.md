# Local Development Guide

## Environment

Use Python 3.14 or newer. From the repository root:

```console
python -m venv venv
venv\Scripts\python -m pip install --group dev -e .
```

On POSIX systems, replace `venv\Scripts\python` with `venv/bin/python`.

## Test and quality commands

Run the complete project gate:

```console
venv\Scripts\python -m scripts.quality
```

The gate stops at the first failed command. It checks unstaged changes with
`git diff --check`, then staged changes with `git diff --cached --check`.
Stage new files to include them. Black, Ruff, production source policies,
architecture and capability checks, strict mypy and Pyright follow. The gate
then runs documentation checks without coverage and all behavioral tests with
100% production branch coverage. Source smoke, property and stress tests run
by default.

To inspect the source policies alone, run `python -m scripts.check_project`.
The command reads each production file once and shares its syntax tree with
the error checker. It reports source policy violations first, then registry
errors and finally code references and raises, in file order. Each run reads
the current checkout afresh.

To run just the parser tests for expression forms, use

```console
venv\Scripts\python -m pytest tests/lang/engine/parser/test_forms.py -q --no-cov
```

The CLI smoke test combines configuration inclusion, expression
overrides, derived evaluation, logging through `logger.file.app.directory`
and resource closure. It uses static fixtures and a separate
`TemporaryDirectory`.

Architecture checks, optional performance measurements and explicit builds:

```console
venv\Scripts\python -m scripts.security_audit
venv\Scripts\python -m scripts.performance_baseline
venv\Scripts\python -m scripts.build_package --output dist
```

## GitHub CI and publishing

The repository is hosted at [gokurakujoudo/lclang](https://github.com/gokurakujoudo/lclang).
The `CI` GitHub Actions workflow runs the full `scripts.quality` gate on Ubuntu.
The verification job fetches the full history so Git can also check whitespace
in committed changes before Black runs.

- For a pull request, Git compares the proposed head with its common ancestor
  with the target branch. Changes on the target branch alone stay out of the diff.
- For a push, Git compares the tip before the push with the new tip. This
  includes changes from earlier commits in the same push.
- A new branch has no previous tip. Git starts at the common ancestor with
  the default branch, or at the empty tree for an initial or unrelated history.
  A deleted ref or manual run has no pair of revisions to compare.

Pull requests also run a Windows job on Python 3.14. It exercises documentation
examples, CLI entry points, paths with spaces, workflow summaries and logging,
including file rotation. This job runs once per pull request update. Pushes
keep the Ubuntu checks without repeating the Windows suite.

Resolve the temporary workspace before comparing paths. On Windows the same
directory can have both a short name and a long one. A Python subprocess and
the site builder can report the long name even when the test received the
short one. Only replace paths to files declared in the example.

In tests, use `monkeypatch.setenv` to change individual environment variables.
Restoring the entire process environment on Windows can drop empty entries.
For example, a later Git subprocess may see the configuration count but lose
one of its values and refuse to initialize a temporary repository.

The build job creates distributions after Ubuntu verification. CI retains
test reports, coverage and distributions for seven days.

### Verify the distributions

After building into a new or empty `dist` directory, run this check from the
repository root with the development environment active.

```console
python -m scripts.verify_distributions --dist dist
```

The check compares both archives with the checkout, including the package
files, `py.typed`, license, README and Python requirement. It rejects extra
files and runtime dependencies. It rebuilds a wheel from the extracted source
archive with the pinned Hatchling backend.

Each wheel gets a separate virtual environment outside the checkout. The
installer uses the local file without contacting a package index. Both
environments run the README order example, CLI help and a typed consumer.
The host runs strict mypy and Pyright against each installed package. The
consumer environments contain only `lclang`. The check prints the artifact
names, version and SHA-256 digests for the release jobs.

The gate runs strict mypy and strict Pyright over source, scripts and tests,
including the public typing contracts in `tests/typing`. Both are development tools;
the installed library retains zero third-party runtime dependencies.

### Editor and formatting

Install the workspace's recommended Python, Pylance and Black Formatter VS Code
extensions, then select the project's `venv` interpreter. Pylance uses the root
`pyrightconfig.json` strict settings for workspace diagnostics; the same configuration
runs through Pyright in CI. See the [Pylance configuration guide](https://github.com/microsoft/pylance-release/blob/main/docs/settings/python_analysis_typeCheckingMode.md).

Strict mode retains runtime `isinstance` validation for untyped callers by disabling
only `reportUnnecessaryIsInstance` in the shared configuration. Implementation modules
that share private owner state declare a local `reportPrivateUsage` exception.
Incomplete dependency and standard-library stubs have narrowly documented exceptions;
unknown types elsewhere still fail the gate.
The runner passes its own interpreter to Pyright so dependency resolution matches
the environment used by tests.

Python files are formatted on save using the environment's pinned Black version.
Black and Ruff share a 100-character line length. Format all maintained Python files:

```console
venv\Scripts\python -m black src scripts tests
```

The quality gate uses `black --check` and never rewrites files. CI invokes the same
gate, so formatting drift fails before tests. Generated output and virtual environments
are excluded. See [Black configuration](https://black.readthedocs.io/en/stable/usage_and_configuration/the_basics.html).

The quality gate writes `reports/tests-docs.xml` and `reports/tests-behavior.xml`
in JUnit XML format for test-result consumers. Behavioral tests also write
`reports/coverage.xml` (Cobertura), `reports/coverage.json`, and the browsable
`reports/htmlcov/index.html` report. The raw `.coverage` database uses relative
source paths so coverage.py can read it from another checkout of the same commit.
These generated files are ignored by Git.

Download `test-results` and `coverage` from a CI run's artifacts. Reports already
produced are uploaded even when verification fails. Because the gate fails fast,
a failure before pytest produces no test report, and a documentation failure
prevents behavioral reports from being generated. The README coverage badge
states the enforced 100% requirement; measured results are in each run's reports.
The PyPI version badge reads `info.version` from PyPI's project JSON through
Shields' dynamic JSON badge with a five-minute badge cache. It follows published
versions without editing the README; upstream PyPI and browser caches may add
delay. The standard Shields PyPI badge can retain a version for three hours.

Every push to the persistent `release` branch publishes its wheel and source
distribution to PyPI after the full quality gate and builds pass. Prepare a
new version in `src/lclang/__version__.py` and its changelog on `main`, then fast-forward
`release` to the tested commit and push it. The publishing gate fetches `main`
and rejects any commit that is not already in its history. It also requires a
nonempty dated changelog section matching the stable `1.x.y` package version,
with decimal minor and patch numbers without leading zeroes. Minor releases
can include documented migration changes; patch releases stay on their minor line.
Manual tag builds must match that version, and an existing version tag must
point to the publishing commit.

After PyPI succeeds, the GitHub Release job checks the checkout commit,
version and both files against the build manifest. It creates a missing tag
at the publishing commit and verifies the remote tag before creating the
release or uploading files. An existing tag must resolve to that same commit.

If a request times out, check the tag, release and attachments before retrying.
Once PyPI shows the correct files, **rerun only the failed GitHub Release job**.
The job checks the title, notes and all matching attachments before uploading
anything missing. It skips an uploaded file with the expected SHA-256 digest
and stops on a different or unavailable digest. A conflict needs investigation.
Do not move the tag or overwrite an attachment to make a retry pass.

Keep `release` as a persistent branch and fast-forward it from `main` for each
version. Every PyPI release needs a new version. Uploads for existing versions
fail explicitly.

PyPI uses [Trusted Publishing](https://docs.pypi.org/trusted-publishers/adding-a-publisher/)
with owner `gokurakujoudo`, repository `lclang`, workflow filename `ci.yml`, and
GitHub environment `pypi`. Register those values in the PyPI project's Publishing
settings. Configure the GitHub `pypi` environment to allow the `release` branch
and version tags. No PyPI username or password secret is needed. Only the upload
job can request an identity token; it downloads the already verified build
artifacts without checking out or executing project code. Uploads are serialized.

Manual publishing remains available: dispatch `ci.yml` with `publish=pypi`
on `release` or a version tag, or `publish=artifactory` on a tag. Other branches
cannot publish. A manual run with the default `publish=none` only verifies and
builds, even on `release`. Pull requests never publish. The selected ref must
contain this workflow, and the workflow must exist on the default branch for
manual dispatch. Artifactory still uses its matching GitHub environment,
`ARTIFACTORY_REPOSITORY_URL` variable, and `ARTIFACTORY_USERNAME` and
`ARTIFACTORY_PASSWORD` secrets.

See GitHub's [workflow triggering guide](https://docs.github.com/en/actions/how-tos/write-workflows/choose-when-workflows-run/trigger-a-workflow)
for manual dispatch using a tag ref.

## Documentation publishing

The [documentation site](https://gokurakujoudo.github.io/lclang/) is served by
GitHub Pages, with the [Wiki](https://github.com/gokurakujoudo/lclang/wiki) as an
alternative view. Keep editing Markdown under `docs/`:
it remains the canonical source and its marked examples run in the quality gate.
The Wiki export preserves those examples and rewrites local prose links into
Wiki navigation. Non-Markdown attachments link to the exact source revision.

Use relative Markdown links between pages under `docs/`. The site builder
leaves these links for MkDocs. The Wiki exporter maps them to flat page names.
Both check local files, keep query strings and fragments, and leave code
examples alone. In the root README, link to published HTML pages or full
GitHub URLs. PyPI displays that same README without a repository directory.

After moving a page or changing a heading, run the documentation checks.

```console
python -m pytest -q --no-cov tests/documentation tests/scripts/test_export_wiki.py tests/scripts/test_document_links.py
```

The checks follow links and images
in the source, generated Wiki pages and package README. They check site
fragments against the generated HTML and preview GitHub heading anchors locally.
They make no requests to external sites.

CI exports all pages as the `wiki` artifact. To publish the current checked-out
documentation after quality checks, initialize the Wiki's Home page on GitHub
once, then use a separate Wiki checkout:

```console
git clone https://github.com/gokurakujoudo/lclang.wiki.git build/wiki-checkout
python -m scripts.export_wiki build/wiki-checkout
git -C build/wiki-checkout add --all
git -C build/wiki-checkout commit -m "Publish tested documentation"
git -C build/wiki-checkout push
```

Reuse an existing checkout on later updates, pulling before export. Generated
pages are overwritten; unrelated files are preserved. When retiring or renaming
a source page, remove its obsolete exported page in the Wiki checkout before
committing. The tutorial introduction remains the single ordered series index.
Wiki pushes use the maintainer's Git credentials; no personal token is stored
in the workflow. Direct Wiki edits should be made in `docs/` instead.

The site uses [MkDocs](https://www.mkdocs.org/) with its built-in Read the Docs
theme, configured in the root `mkdocs.yml`. MkDocs owns the page layout,
responsive navigation, breadcrumbs, previous/next links, and local search.
The small adapters under `scripts/` derive navigation from canonical Markdown,
resolve repository attachments at the built revision, and include the shared
logo and assets from `site/`. Existing `.html` page URLs are retained.

Tutorial navigation follows the series introduction, and the build rejects
pages missing from navigation. The package version comes from
`src/lclang/__version__.py`, which also supplies dynamic build metadata.
The library still has no runtime dependencies; MkDocs, PyMdown Extensions,
Pygments, and markdown-it-py are documentation build dependencies only.

Labeled code fences receive Pygments colors at build time. `lcl` and `lclcfg`
use Python-style highlighting extended for LCL literals and operators; colors
are a reading aid, not syntax validation. Unknown, unlabeled, and `text` blocks
remain escaped plain text. A SuperFences adapter preserves the exact source,
including tabs and trailing blank lines, for selection and the Copy button.
Highlighting and navigation work without JavaScript; search and copying use
local scripts. No CDN, analytics, or external search service is required.
The Read the Docs theme uses its standard light reading surface.
Content fills the available width beside the sidebar with balanced horizontal
padding. Code blocks use one bordered surface, a compact Copy button, and
horizontal scrolling for long lines without widening the page.
The Copy button aligns with the first code line without reserving an extra row.
It appears on code-block hover or keyboard focus, remains visible on devices
without hover, and is hidden when printing.
Press Tab to focus Copy, then Enter or Space to copy the exact code. A status
message reports the result without moving focus. If the browser blocks clipboard
access, the page selects the code for you to copy manually. You can also select
the text yourself if the browser does not support automatic selection.

### Preview the site locally

Activate the project environment and run these commands from the repository
root. The preview uses the same `/lclang/` path as GitHub Pages.

```console
python -m pip install --group docs
python -m scripts.build_site --output build/preview/lclang
python -m http.server 8000 --bind 127.0.0.1 --directory build/preview
```

Open `http://127.0.0.1:8000/lclang/`. The preview has no automatic reload.
After changing Markdown, repeat the build command in a second terminal
and refresh the page. Press Ctrl+C to stop the server.

For a regular build, run `python -m scripts.build_site`. It writes to
`build/site/`. Both the wrapper and `python -m mkdocs build` use strict
validation and require a destination inside `build/`. Keep generated HTML
out of Git. The pinned version of `mkdocs serve` uses a temporary directory
outside that tree, which the build hook rejects.

CI builds and retains the `documentation-site` artifact on every verified run.
The CI `pages` job publishes that same artifact only after verification and
package builds pass, on pushes to the repository
variable `PAGES_SOURCE_BRANCH` (or the default branch when unset). During the
normal publishing this variable selects `main`. Pages uses the native GitHub
Actions deployment mechanism.

## Project logo

The canonical [PNG logo](../../site/assets/logo.png) lives in `site/assets/`.
The supplied artwork combines a blue, navy, and pale-blue geometric symbol
with the lclang wordmark on a light background.
Use the same asset above the home page content and in the favicon, README, and Wiki
home and sidebar. README images use the absolute Pages URL so the package
description also works on PyPI when a new distribution is published.

Keep the square proportions, original background, and surrounding clear space.
Browser icon assets use the same supplied PNG, scaled by the browser. The
wordmark is part of the image and needs no font or runtime dependency.
Asset provenance and usage are recorded alongside the logo.

## Change workflow

For a bug, update the relevant reference and prove a reproducing test fails
before fixing it. New features may use exploratory implementation, but acceptance
requires documentation and behavioral tests. Keep public claims in the root
README, changelog and feature inventory synchronized.

Before refactoring, run the existing tests. Change production code and pass those
tests before moving or consolidating tests; then verify the new organization.
Run affected checks while editing and the complete gate after each independent
code refactor and at final delivery. Pure prose changes need appropriate document
structure and link checks; changed examples must execute their exact source.
Tutorial structure changes run all documentation tests, without a mandatory
chapter/series/full-gate repetition.

English documentation prose follows the installed Humanizer skill. Preserve
technical contracts, code, commands, paths, diagnostic output, metadata, and
links. Show configuration content directly in `lclcfg` blocks and start each
file introduction with `f"{__dir__}/..."`.

Put the `lclang-doc-exec` marker directly before a complete Python fence.
Import the symbols you use, for example `from lclang.lang import define_frame`.
The tests check imports for both kinds of examples and identify the document,
example or case, and offending module. They run each standalone example in
a fresh namespace.

Wrap a file-backed example in a named `lclang-doc-case`. Include exactly
one marked Python fence, with `lclang-doc-file` and `lclang-doc-output`
comments for its fixtures and expected results. The standalone collector
leaves that case to a separate process in its own temporary directory.
Tests compare stdout, stderr, exit status and declared output files.
They replace temporary fixture paths with the filenames shown in the
chapter and compare the rest of the output exactly.

Production files have a hard limit of 200 code-bearing physical lines, excluding
imports, declaration/attribute docstrings, pure comments and blanks. Standalone
strings outside documentation positions still count. Names must describe their behavior;
ordinary underscore-prefixed functions and classes are forbidden. Every production
function, including nested helpers, documents parameters, results and escaping
intentional exceptions in English rST. Constants need associated explanations of
units (or non-applicability), source, purpose and rationale; groups may share an
explanation. These policies apply to `src/lclang`; scripts and tests still run
through Ruff and mypy.

Static architecture scans enforce implementation constraints; they do not prove
that trusted configuration is a hostile-code sandbox. Builds are explicit local
operations or CI jobs after verification. Distribution archives contain
only downstream code, typing data, build metadata, the license and root README.

Tests mirror production subsystem ownership. Reusable fixtures belong in
dedicated support modules. Mock external connectivity and isolate file I/O in a
per-test temporary directory.

If permissions block a test or tool, stop the affected operation and request the
required permission. Do not move temporary files, change temporary-directory
environment variables, weaken isolation, skip checks or substitute another path
solely to bypass that failure without authorization. Continue independent work.

See [Architecture and module layout](architecture.md) for package boundaries and
dependency direction.
