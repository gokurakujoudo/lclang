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

The [1.1.4 release](https://github.com/gokurakujoudo/lclang/tree/1.1.4/docs) supports the
[quick start](quick-start.md). The [static analysis examples](reference/analysis.md)
and [chapter 19](tutorials/19-config-analysis.md) need two APIs added after
that release. A source build can still report `1.1.4`, so check both imports
in the interpreter you plan to use.

```console
python -c "from lclang import __file__; print(__file__); from lclang.config import analyze_config; from lclang.lang.analysis import analyze_expression"
```

If the command prints the expected package path and exits without an error,
both entry points are available. If an import fails, check the path and
the active environment. To keep using the release, follow the
[documentation at its tag](https://github.com/gokurakujoudo/lclang/tree/1.1.4/docs).

To run the examples on this page's revision, open the page's source link
on GitHub and copy the commit ID after `/blob/` in the URL. In a fresh
Python 3.14 environment, replace `COMMIT` below with that ID. If you
already have the matching checkout, use the [local installation](#install-from-a-source-checkout)
instead.

```console
python -m pip install "git+https://github.com/gokurakujoudo/lclang.git@COMMIT"
```

Repeat the import check after installation. The historical commit
`cddae8a7a33f0a2cd207c5b3111d0df6e1dc49ac` reproduces the first complete
editor example with cross-file navigation. Use the revision of the page
you are reading for later examples and fixes.

## Read type hints at runtime

`typing.get_type_hints` can read the classes and functions exported by the
public packages once you have imported the packages that own the referenced
types. Importing a name from a package is enough. For example, a diagnostic
can refer to a language source span even though the error package can load
without the language engine.

<!-- lclang-doc-exec -->
```python
from typing import get_type_hints

from lclang.error import AnalysisDiagnostic
from lclang.lang import SourceSpan
from lclang.lang.runtime import Frame, VariableInspectionTree


assert get_type_hints(AnalysisDiagnostic)["span"] == SourceSpan | None
assert get_type_hints(VariableInspectionTree)["defined_at"] is Frame
```

The first query resolves the optional span. The second finds the Frame that
owns the inspected binding. Neither query needs a dictionary of project names.
Use the following imports before inspecting records that cross package boundaries.

| Object to inspect | Import the referenced types from |
| --- | --- |
| `AnalysisDiagnostic`, `TextEdit`, `RelatedLocation`, `ConfigLoadFrame` | `lclang.lang` |
| `DiagnosticValue`, `EvaluationContextFrame` | `lclang.lang` and `lclang.utils` |
| `WorkflowException` | `lclang.workflow` |
| `Workflow.to_cli` | `lclang.cli` |

The class and its individual methods have different annotations. For a
dataclass, query the class to inspect all fields, including inherited ones.
Generated AST constructors can need `localns={"SourceSpan": SourceSpan}`.
When you inspect a method that uses a class type parameter, pass that class's
parameters in `localns`. Exception constructors may likewise need the types
named in their signatures if you inspect them separately.

## Runtime model

The distribution and import name are both `lclang`. The wheel is pure Python
and platform independent. Importing the package performs no filesystem,
process, or network setup.

Continue with the [Quick Start Guide](quick-start.md).
