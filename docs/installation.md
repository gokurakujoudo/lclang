# Installation

`lclang` requires Python 3.14 or newer and has no third-party runtime
dependencies.

## Install from PyPI

Create or activate a virtual environment, then install the package:

```console
python -m pip install lclang
```

Confirm the installed version and import path:

```console
python -c "from lclang import __file__; from lclang.__version__ import __version__; print(__version__); print(__file__)"
```

## Install from a source checkout

From the repository root:

```console
python -m pip install .
```

For editable development installation, follow the
[Local Development Guide](development/README.md).

## Check for the analysis APIs

An unreleased checkout can carry the same version number as the last
release. Check which package your interpreter imports before following
the [static analysis examples](reference/analysis.md).

```console
python -c "from lclang import __file__; print(__file__); from lclang.config import analyze_config; from lclang.lang.analysis import analyze_expression"
```

If either import fails, check the printed path and the active virtual
environment. To reproduce the first complete editor example from source,
run these commands in a new directory with a clean Python 3.14 environment.
This commit includes both analysis entry points and cross-file navigation.

```console
git clone https://github.com/gokurakujoudo/lclang.git
cd lclang
git switch --detach cddae8a7a33f0a2cd207c5b3111d0df6e1dc49ac
python -m pip install .
```

Repeat the import check in that environment. For later fixes, install the
checkout that contains the documentation you are reading.

## Runtime model

The distribution and import name are both `lclang`. The wheel is pure Python
and platform independent. Importing the package performs no filesystem,
process, or network setup.

Continue with the [Quick Start Guide](quick-start.md).
