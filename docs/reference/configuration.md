# `.lclcfg` configuration files

The implemented configuration API lives under `lclang.config`. It parses trusted
UTF-8 configuration files into the existing custom LCL AST, expands other files in source order, and converts final winners into reusable runtime
Modules and Frames. It never uses Python `eval`, `exec`, or Python-AST compilation.

## File grammar

The optional first meaningful declaration selects the configuration version;
version 1 is the default.

<!-- lclang-config-parse -->
```lclcfg
__LCL_VERSION__: 1

# Definitions use a colon.
base: 2
api_token!: "secret"
total: base +
    3

# The target is a quoted path or semantic f-string.
using f"{__dir__}/parts/common.lclcfg"
using f"{__dir__}/parts/{profile}.lclcfg"
using? f"{__dir__}/parts/local.lclcfg"
using? f"{__dir__}/parts/{profile}-local.lclcfg"
```

Blank lines and full-line comments can separate declarations. Keep version
metadata, `using`, `using?`, `import` and `import?` on one line each. Any
declaration can end with a `#` comment.

Definition names may be one LCL identifier or a dot-separated qualified path
of LCL identifiers. Top-level names beginning with `__` remain reserved; the
metadata name is the sole exception. `A: FRAME_PROXY` remains valid optional
metadata for a scoped prefix, while `A.x: expression` infers `A` automatically.
It is not recommended for ordinary configuration layout; prefer inference and
omit the placeholder.

A single trailing `!` marks the exact definition name as masked and is not part
of that name. For example, `service.password!: expression` is referenced as
`service.password`. Once a name is marked by any expanded declaration, later
same-name definitions and runtime overrides remain masked. Masking does not
propagate to derived definitions; mark those separately when their own values
must be hidden. Verbose parse and evaluation diagnostics render a masked
expression, value, result, or failure as `*masked*`.

## Resolving names in one file

A definition can refer to a name declared later. When several definitions
share the same name, references use the last definition, even those written
before it. Function parameters can hide that name inside the body. Their
default expressions still see the enclosing scope.

<!-- lclang-config-parse -->
```lclcfg
tasks.nav.priority: priority()
rank: 10
priority: (rank=rank) -> rank
rank: 20
```

Here `tasks.nav.priority` evaluates to `20`. The default for the parameter
reads the final outer `rank`. The function body reads its parameter, so
`priority(5)` returns `5` instead. The path `tasks.nav.priority` introduces
the prefixes `tasks` and `tasks.nav`. Neither prefix can also hold a real
value in the same scope.

## Multiline definitions

An expression continues automatically inside open `()`, `[]` or `{}` and after
an operator that needs more input. You can use both rules in one definition.

<!-- lclang-config-parse -->
```lclcfg
ports: [
    80,    # HTTP
    443    # HTTPS
]
total: subtotal +  # Add shipping before tax.
    shipping +
    tax
price: (amount, rate) ->
    amount * (1 + rate)
host: service?.
    host ?? "localhost"
```

The last token before a trailing comment determines whether an operator
continues the line. The operators are `+ - * ** / // % @ << >> & ^ | ~`,
`< <= > >= == != in is`, `and or not`, `if else`, `??`, `.`, `?.` and `->`.
Keep symbols such as `?.` together. A decimal point in `1.` belongs to the
number. Symbols inside strings or comments have no effect on continuation.

Indentation, the definition colon, a top-level comma and an operator at the
start of the next line do not trigger continuation. For example, `items: 1,`
defines a one-element tuple. To put an operator at the start of a line, wrap
the expression in parentheses.

Outside open delimiters, a new definition takes precedence over an operator
at the end of the previous line. If `total: subtotal +` is followed by
`tax: 3`, the parser reports the incomplete sum. Inside braces, a line such
as `tax: 3` can still be a dictionary entry.

You can also continue a definition explicitly. Put a backslash outside any
literal at each line break, before any trailing comment.

<!-- lclang-config-parse -->
```lclcfg
total: subtotal + \ # Add shipping before tax.
    shipping + \
    tax
```

A backslash always counts as explicit continuation, even after an operator
or inside open delimiters. It joins the next line even if that line looks
like a new definition. Each definition must use one style throughout.
Mixing explicit and automatic continuation, leaving a blank line or inserting
a comment-only line within a definition raises `LclConfigSyntaxError`.

The configuration reader identifies comments and continuation markers on
each physical line before it parses the expression. A `#` comment after an
explicit continuation marker stays a comment, even if the joined expression
contains a triple-quoted f-string. Braces in that comment do not introduce
replacement fields. The original source snapshot keeps the markers and
comments at their exact offsets.

The configuration reader follows Python's `str.splitlines()` when it finds
declarations. A form feed or Unicode line separator after a comment starts
a new physical line. Use LF, CRLF or CR for files shared with tools that
count lines using the standalone expression rules.

## Editing incomplete configuration

Use `parse_config_tolerant(text, *, source_name="<memory>", source_path=None,
revision="")` to inspect a draft. It returns the same
[editor result](language.md#editing-unfinished-expressions) as the expression
parser, with `kind="config"`. Each child of `document` describes one declaration.
The parser records syntax errors in `diagnostics` and keeps later declarations
available for cursor queries. It never loads targets or evaluates expressions.

<!-- lclang-doc-exec -->
```python
from lclang.config import parse_config_tolerant

text = "tasks.nav.depends: prices.require(TaskState.\ntasks.nav.priority: 3"
result = parse_config_tolerant(text, revision="draft-2")
cursor = result.source.get_position_at(text.index("\n"))
context = result.get_context_at(cursor)
assert result.diagnostics and len(result.document.children) == 2
assert context is not None and context.argument_index == 0
assert context.assignment_target == "tasks.nav.depends"
next_field = result.get_context_at(result.source.get_position_at(len(text)))
assert next_field is not None and next_field.call_span is None
assert next_field.assignment_target == "tasks.nav.priority"
```

The unfinished call stops before the second definition. A colon that can
still belong to a dictionary, slice, `with` or `except` clause stays inside
its expression. Diagnostics follow the same continuation rules as strict
parsing. The editor reports one primary failure per damaged declaration and
at most 32 diagnostics per draft. Later declarations remain available even
when the draft reaches that limit.

Editor paths are normalized without following symbolic links. Without a
`source_path`, the parser preserves `__dir__` and `__file__` inside f-string
`using` and `import` targets for a later resolver. Ordinary definitions still
require a path when they use these names.

An unfinished name such as `tasks.nav.` is available as `assignment_target`
before the user enters the colon. Masked definitions keep their original
ranges and suppress diagnostic details. The source, tokens and syntax tree
still contain the user's input. Keep them private.

For execution, pass the finished source to `parse_config()` or use `load_config()`.
Neither API accepts the editor result as a parsed document.

## Recommended layout

Keep definitions from the same scope on consecutive rows without blank lines.
Separate different scopes or functional groups with one blank line. Use an
inline `#` comment to explain an individual definition and a standalone comment
line to name each section. A `# scope: <description>` line communicates the
purpose of qualified leaves without creating a `FRAME_PROXY` declaration.

<!-- lclang-config-parse -->
```lclcfg
# scope: service endpoint
service.host: "api.example.com" # DNS name selected by deployment policy
service.port: 8443 # TLS listener

# Pricing
pricing.rate: 0.18 # Contract rate per unit
pricing.tax: 0.08 # Tax rate as a decimal
```

These rules are readability recommendations, not grammar restrictions. Blank
lines, comments, and explicit `FRAME_PROXY` declarations retain their existing
meaning.

## File magic and paths

Within a file-backed definition, `__file__` and `__dir__` become eager string
constants for the canonical absolute defining file and its parent directory.
They are not runtime variables or dependency edges. A definition expanded from
a child file retains that child's values. Pathless `parse_config` calls reject
these magic values.

Start every `using`, `using?`, `import`, and `import?` target with
`f"{__dir__}/..."`. The defining file's directory is then explicit at each
introduction, including nested files. For example,
`import f"{__dir__}/services/pricing.lclcfg" as pricing` loads a sibling module,
and `using f"{__dir__}/../shared.lclcfg"` loads a file in the parent directory.

Every root and introduction target ends exactly in `.lclcfg`. Absolute targets
are used directly. Existing relative targets still resolve from the importing
file's directory; the legacy literal `__dir__/` prefix is also supported.
The optional filesystem `allowed_root` policy can reject a resulting path
after normalization.

Files decode as UTF-8; a BOM is accepted only at byte zero. Loading performs no
globbing or network access. A `using` target may be a literal string or an LCL
f-string and must evaluate to non-empty text ending in `.lclcfg`; other target
expression forms are rejected.

## Check field types before loading

Follow [one task from its first diagnostic to execution](../tutorials/19-config-analysis.md)
to see where the application supplies types and when its methods run.

Use `analyze_config()` to check an editor draft against the types your
application expects. You can supply a string or reuse the result of
`parse_config_tolerant()`. The analyzer reads the source and the host's
type declarations without creating a Frame, calling a business function or
opening a referenced file.

```text
analyze_config(text, *, environment=None, schema=None, sources=None,
               options=None, source_name="<memory>", source_path=None,
               revision="", limits=None) -> ConfigAnalysisResult
```

Pass a frozen `TypeSnapshot` as `environment`, a `ConfigSchema` for field
rules and `ConfigSources` for other files. Use `AnalysisOptions` for the
type-checking policy and `ConfigLoadLimits` to bound expansion. With raw
text, use `source_name` for display, `source_path` for relative targets and
`revision` to identify the edit. With a parsed draft, leave those arguments
at their defaults or match the original document. Invalid API inputs raise
`LclValidationError`. Look in `result.diagnostics` for issues in the source.

<!-- lclang-doc-case: task-field-analysis -->

Suppose `tasks.lclcfg` contains an old priority and a command that mixes a
string with a number.

<!-- lclang-doc-file: tasks.lclcfg -->
```lclcfg
tasks.nav.priority: "old"
tasks.nav.argv: [command, 12]
tasks.nav.priority: 3000
```

The host knows the type of `command` before it knows the command itself.
It supplies that type and two field rules.

<!-- lclang-doc-exec -->
```python
from pathlib import Path

from lclang.config import ConfigSchema, analyze_config
from lclang.lang.types import TypeEnvironment

schema = ConfigSchema()
schema.define_field("tasks.*.argv", list[str], description="Command arguments")
schema.define_field("tasks.*.priority", int, default_display="100")
types = TypeEnvironment()
types.define_variable("command", str)

draft = Path("tasks.lclcfg").read_text(encoding="utf-8")
result = analyze_config(draft, schema=schema, environment=types.freeze(), revision="1")
issue, = result.diagnostics
assert issue.code == "LCL341191"
assert issue.span is not None
assert draft[issue.span.start.offset:issue.span.end.offset] == "12"
assert (issue.expected_type, issue.actual_type) == ("str", "int")
```

<!-- /lclang-doc-case -->

Only the last `priority` definition needs to satisfy the integer rule.
The diagnostic points to the second argument because the host requires
every list element to be a string. A masked field keeps the diagnostic
range but omits value details. Long type labels in diagnostics stop at
32 nested components or 512 Unicode code points. An ellipsis marks the
omission. The underlying type descriptor remains available for queries.
For an enum field, use a member such as `Status.READY` or a variable
of type `Status`. The name `Status` alone refers to the class. To require the
class itself, declare the field as `type[Status]`.

Each `*` matches one path segment. An exact path takes precedence, followed
by rules with fewer wildcards. If equally specific rules overlap,
`define_field()` raises `LclValidationError` with code `LCL341241` before
changing the schema. Use `get_field("tasks.nav.argv")` to inspect the
selected immutable `ConfigField`. It returns `None` for paths without a rule.

Register dynamic field names before analysis. Field types accept the same
[trusted Python annotations and explicit descriptors](host-types.md) as
host variables. Use `description`, `allowed_values` and `default_display` only
for public editor hints. Suggestions do not restrict the accepted values,
and the analyzer never supplies a missing default. The host checks required
fields and business rules such as priority ranges. `schema.export_metadata()`
returns a detached JSON object with `schema_version` and `fields`. Each
pattern maps to its type and hints, in Unicode order.
See [Publish a field picker](host-types.md#publish-a-field-picker) to
look up the enum members of a field in the exported type catalog.

### Type names in field rules

Pass Python types when you have them. If a field annotation is still text,
`define_field()` recognizes the exact names `int`, `str`, `bool`, `float` and
`bytes`, including references inside a container such as `list["int"]`.
It treats `Literal["int"]` as the string value `"int"`.

An unresolved name or a whole expression such as `"list[int]"` raises
`LclValidationError` (`LCL881251`) before the schema changes. Supply
`list[int]` instead. For a trusted Python class, you can resolve its annotations
with `typing.get_type_hints()` before registering fields. Resolving Python
annotations can run code. The schema never evaluates a string.

If a field deliberately accepts an unknown type, use `Any` or
`TypeDescriptor("unknown")`. A clean report for that field tells you
nothing about the value's type.

### Configuration analysis results

`ConfigAnalysisResult` provides the same symbols, references, diagnostics and
position queries as [expression analysis](analysis.md). Its `imports` tuple
records each `using` and `import` directive, including optional ones.
The directive's `ImportSite` records its source path or logical name, revision,
keyword offset and chain of parent sites.

## Analyze a set of source files

Register the editor's current text for each available source. The analyzer
normalizes paths without following symbolic links. It never opens a path,
calls a source resolver or evaluates a file target.

### Follow a definition across files

<!-- lclang-doc-case: unsaved-analysis -->

The root file imports the same defaults for London and Tokyo. It changes
the retry count for London only. Both copies of `limit` use the word
`retries` at the same offset. Which line should an editor open?

<!-- lclang-doc-file: root.lclcfg -->
```lclcfg
import f"{__dir__}/defaults.lclcfg" as london
import f"{__dir__}/defaults.lclcfg" as tokyo
london.retries: 3
```

<!-- lclang-doc-file: defaults.lclcfg -->
```lclcfg
limit: retries
retries: 2
```

<!-- lclang-doc-exec -->
```python
from pathlib import Path

from lclang.config import ConfigSources, analyze_config

sources = ConfigSources()
defaults = Path("defaults.lclcfg").read_text(encoding="utf-8")
sources.define_source("defaults.lclcfg", defaults, revision="draft-7")
root = Path("root.lclcfg").read_text(encoding="utf-8")
result = analyze_config(root, source_path="root.lclcfg", sources=sources)
assert not result.diagnostics
assert [edge.document_id for edge in result.imports] == [1, 2]
assert result.documents[1].syntax.revision == "draft-7"
assert result.documents[2].alias == "tokyo"
assert [ref.document_id for ref in result.references] == [1, 2]
assert result.references[0].symbol_id != result.references[1].symbol_id

# Each row gives the use document, definition document and definition line.
for owner, destination, line in [(1, 0, 3), (2, 2, 2)]:
    source = result.documents[owner].syntax.source
    cursor = source.get_position_at(defaults.index("retries"))
    definition = result.find_definition_at(cursor, document_id=owner)
    assert definition and definition.span
    assert definition.document_id == destination
    assert definition.span.start.line == line

    use, = result.find_references_of(
        definition.span.start, document_id=definition.document_id
    )
    assert use.document_id == owner and use.span.start == cursor
    assert use.symbol_id == definition.symbol_id
```

<!-- /lclang-doc-case -->

The host reads the drafts here. An editor can pass unsaved strings instead.
London's use in document 1 points to the override on line 3 of the root
document, whose ID is 0. Tokyo's use in document 2 points to line 2 of
document 2. Each reverse query returns one [reference](analysis.md#read-a-reference)
in the document where the query started. Use each reference's own
`document_id` and `span` to highlight it.

These IDs belong to one analysis result. After an edit, get the document
IDs and positions from the new result together. Each imported document
also records its parent ID and the span of the directive in that parent.

### Read directive results

Each `ImportResolution` in `result.imports` describes one directive.
The analyzer visits a child and its directives before continuing with
the next directive in the parent.

| Field | Meaning |
| --- | --- |
| `site` | An `ImportSite` with the source path or logical name, revision, zero-based keyword offset and chain of parent sites. Pass it to `map_target()` to select a dynamic path for this occurrence. |
| `kind` | `"using"` for an include or `"import"` for a named import. |
| `optional` | `True` for `using?` and `import?`. Only a confirmed direct absence can be skipped. |
| `alias` | The name written after `as`, including any dots, or `None` for an include. |
| `status` | One of the five outcomes below. |
| `target_path` | The normalized absolute path as a string when known, otherwise `None`. A path alone does not establish that the source exists. |
| `document_id` | Index of the child in `result.documents` for a resolved directive, otherwise `None`. |

| Status | What the editor knows |
| --- | --- |
| `resolved` | The analyzer added a document. An empty source counts, and a source with errors can still have diagnostics. |
| `unresolved` | The analyzer needs a source, a path context or a current host selection. |
| `missing` | The host confirmed absence. A required file produces an error. |
| `cycle` | The target would reintroduce the current document or an ancestor. |
| `invalid` | The analyzer rejected the path or reached a loading limit while following it. |

`define_source(path, text, *, source_name=None, revision="")` records one
revision. Empty text describes an existing source. `mark_missing(path)`
confirms absence. Repeated identical registrations are harmless. Conflicting
registrations, including a disagreement with the root, raise
`LclValidationError` with `LCL342241`. Build a fresh catalog for new text.

Literal targets resolve from their defining file. Interpolated targets
can use plain string constants and file magic with no formatting or with
`!s`. Relative targets and file magic need the owner's `source_path`
(`LCL342382`). A target without a known source remains unresolved
(`LCL342381`). Only a confirmed direct absence can be skipped by an optional
directive. A pending optional import can supply names but reserves its
namespace only after the target resolves. A pending `using` may replace
an earlier definition or introduce a local name that hides one from an
outer scope. References that depend on that choice have type `Unknown`
until the host selects a target or confirms its absence. A pending
replacement also leaves the reference unbound. An earlier function's
signature cannot constrain calls through that name or an alias. Later explicit
definitions and function parameters still have their usual precedence.
An unrelated file outside that scope still reports its own unbound names.
Required absences, cycles, invalid targets and exceeded
`ConfigLoadLimits` appear in the diagnostics. Character and declaration
budgets count each distinct source once. The optional placement budget counts
the root and each resolved child, even when two aliases refer to the same
file. An over-budget directive has status `invalid` and diagnostic `LCL323532`.
The analyzer skips that subtree and can still report errors elsewhere.

Within one analysis, repeated introductions of the same source revision
share the text index and editor tokens. Each introduction has its own syntax
tree and document ID. Always pass the ID of the occurrence you are editing.
After an edit, query the new result using positions from the new revision.

<!-- lclang-doc-case: directive-outcomes -->

In this draft, the host has an empty defaults file and knows that one
file is missing. It has no information yet about `pending.lclcfg`.

<!-- lclang-doc-file: root.lclcfg -->
```lclcfg
import f"{__dir__}/empty.lclcfg" as defaults
using? f"{__dir__}/pending.lclcfg"
using? f"{__dir__}/missing.lclcfg"
using f"{__dir__}/missing.lclcfg"
import f"{__dir__}/root.lclcfg" as again
using f"{__dir__}/bad.json"
```

<!-- lclang-doc-exec -->
```python
from pathlib import Path

from lclang.config import ConfigSources, analyze_config

sources = ConfigSources()
sources.define_source("empty.lclcfg", "")
sources.mark_missing("missing.lclcfg")
text = Path("root.lclcfg").read_text(encoding="utf-8")
result = analyze_config(text, source_path="root.lclcfg", sources=sources, revision="3")
empty, pending, optional, required, cycle, invalid = result.imports
assert empty.site.revision == "3" and empty.site.offset == 0
assert empty.kind == "import" and empty.alias == "defaults"
assert empty.status == "resolved" and empty.document_id == 1
assert pending.status == "unresolved" and pending.document_id is None
assert pending.target_path == str(Path("pending.lclcfg").absolute())
assert optional.kind == "using" and optional.alias is None
assert optional.status == required.status == "missing"
assert optional.optional and not required.optional
assert cycle.status == "cycle" and cycle.document_id is None
assert invalid.status == "invalid" and invalid.target_path is None
assert [(d.span.start.line, d.code) for d in result.diagnostics if d.span] == [
    (2, "LCL342381"),
    (4, "LCL321711"),
    (5, "LCL323960"),
    (6, "LCL324982"),
]
```

<!-- /lclang-doc-case -->

The second line still needs a decision from the host. Lines 3 and 4
name the same missing file. Only line 4 requires it, so only that line
reports a missing-file error. Line 5 points back to the root and line 6
has the wrong file extension.

### Select a dynamic target

A host can choose a file for a path that depends on business data. Call
`map_target(site, target)` with the `ImportSite` from the first analysis,
then analyze the same draft again.

<!-- lclang-doc-case: dynamic-target-analysis -->

Suppose an unsaved task template imports rules for the current market.

<!-- lclang-doc-file: tasks.lclcfg -->
```lclcfg
import? f"{__dir__}/rules/{market}.lclcfg" as rules
tasks.nav.priority: rules.priority
```

The host already has an unsaved copy of the UK rules.

<!-- lclang-doc-file: rules/UK.lclcfg -->
```lclcfg
priority: 3000
```

<!-- lclang-doc-exec -->
```python
from pathlib import Path

from lclang.config import ConfigSources, analyze_config, parse_config_tolerant

text = Path("tasks.lclcfg").read_text(encoding="utf-8")
draft = parse_config_tolerant(text, source_path="tasks.lclcfg", revision="7")
sources = ConfigSources()
uk = Path("rules/UK.lclcfg")
sources.define_source(uk, uk.read_text(encoding="utf-8"), revision="2")
first = analyze_config(draft, sources=sources)
directive, = first.imports
assert directive.status == "unresolved"
sources.map_target(directive.site, uk)
second = analyze_config(draft, sources=sources)
assert second.imports[0].status == "resolved"
assert not second.diagnostics
position = draft.source.get_position_at(text.rindex("priority"))
field_type = second.get_type_at(position)
assert field_type is not None and field_type.name == "int"
assert first.imports[0].status == "unresolved"

edited = parse_config_tolerant(text, source_path="tasks.lclcfg", revision="8")
stale = analyze_config(edited, sources=sources)
new_site = stale.imports[0].site
assert new_site.offset == directive.site.offset
assert new_site.revision == "8"
assert stale.imports[0].status == "unresolved"
assert [d.code for d in stale.diagnostics] == ["LCL342242"]
sources.map_target(new_site, uk)
updated = analyze_config(edited, sources=sources)
assert updated.imports[0].status == "resolved" and not updated.diagnostics
assert stale.imports[0].status == "unresolved"
```

<!-- /lclang-doc-case -->

The first analysis knows the UK document exists but cannot choose it.
`map_target()` supplies that choice for one occurrence. The second analysis
uses the registered text and infers `int` for `rules.priority`. Neither pass
evaluates `market` or reads the target from disk. The Python host reads both
files in this example.

You can follow a name inside a complete path expression before you select
a file. For example, consider two definitions of `market`.

```lclcfg
market: "US"
import f"{__dir__}/{market}.lclcfg" as rules
market: "UK"
report_market: market
```

In the path, `find_definition_at()` points to line 1. In `report_market`
it points to line 3. Calling `find_references_of()` on either definition
returns just its own use. Mapping the import to a file leaves both
answers unchanged.

Each `using`, `using?`, `import` or `import?` path sees the definitions
already expanded in its scope. An included file shares that scope.
A named import starts a fresh scope for paths inside the imported file.
If the host declares a qualified name such as `cfg.market`, a path can
refer to it before any file defines `cfg`. The implicit prefix `cfg`
has uses but no source location. A later declaration of `cfg.market`
leaves the earlier path linked to the host.

For a simple alias such as `kind: calendars.DayType`, the analyzer
follows the names and attributes visible at the directive to identify
`kind.BusinessDay`. A later assignment to `kind` cannot change that
member. A `RUNTIME_OVERRIDE` placeholder uses the host declaration when
one is available. A `NEED_OVERRIDE` placeholder still needs a replacement.

If an earlier unresolved file could replace the selected definition,
the path reference stays unbound. A name supplied only at load time also
has no jump destination and triggers no unknown-name diagnostic in a path.

Use the same catalog path for `map_target()` and `define_source()`.
An unregistered target remains unresolved. An empty document counts as
present. Pass `None` to confirm that this direct target is missing, or call
`mark_missing()` to confirm the absence of a path for the whole catalog.
Only a confirmed direct absence allows `using?` or `import?` to skip the
file. Static paths keep the target written in the source.

Revision 8 keeps the import at the same offset. The host must confirm
its selection for the new revision. The old result still describes the
draft before that confirmation.

Mapping the same site again updates the next analysis. The key includes
the source identity, revision and keyword offset of the directive and
every parent introduction. This lets two imports of a shared template
choose different markets. Change the revision whenever the text changes.
A different revision at the same location leaves the target unresolved
and reports `LCL342242`. Use the site returned by the new analysis to
update the mapping. A moved directive has a different location and needs
a separate mapping. Without a `source_path`, the site uses the document’s
`source_name`. Choose a distinct name for each in-memory draft.

## Expansion and precedence

Named imports use `import f"{__dir__}/part.lclcfg" as module`, or `import?` when the
direct target may be absent. The alias may be a qualified name. An imported
file expands in its own configuration context; it cannot read preceding
definitions from the importing file. Explicit loading overrides and builtins
remain available. Its complete subtree is validated before insertion.

Imported definition names and free references to locally defined roots receive
the alias prefix. Undeclared references remain external inputs. Function
parameters and other lexical bindings keep their original names. Repeated
imports into an alias merge fields in source order; an empty existing file still
establishes the namespace. An absent optional target establishes nothing.

Qualification uses the complete expanded child subtree, so forward references
to its definitions become local too. Existing inferred scopes and explicit
empty namespaces count as local roots. Undeclared external names and function
parameters retain their meanings. Each occurrence is qualified independently;
introducing another file later cannot retroactively rewrite an external name.
Physical file origins, positions, declaration history, and sticky masks remain
attached to their original definitions. Namespaces and their ancestors cannot
also be ordinary values. A later parent declaration cannot repair an invalid
child subtree.

`NEED_OVERRIDE` and `RUNTIME_OVERRIDE` are complete-definition placeholders.
Both fail only when an unfilled value is requested. `NEED_OVERRIDE` requires a
later configuration definition or CLI override. `RUNTIME_OVERRIDE` also accepts
host inputs, including `None`; its declaration replaces an earlier configuration
value rather than preserving that value as a default.

`using` is C-style source-order expansion: the child's recursively expanded
definitions are inserted at the declaration position. Every occurrence expands,
even when retrieval and parsing use a cached immutable snapshot. Direct and
indirect cycles are errors.

`using?` has the same target syntax and expansion rules as `using`, but skips
its declaration when the directly requested file does not exist. The `?` must
immediately follow `using`. A skipped declaration contributes no definitions
or history. An existing file still reports retrieval, UTF-8 decoding, syntax,
version, nested required-file, cycle, and resource-limit errors. Dynamic target
evaluation and validation failures are never suppressed.

`ConfigUsing.optional` is a Boolean flag defaulting to `False`; parsing
`using?` sets it to `True`. The unresolved document retains the declaration
even when later loading skips a missing source. Parsed declarations still
participate in the loader's existing declaration limits.

A dynamic `using` f-string sees only expanded definitions occurring before its
declaration, call-supplied loader overrides at higher precedence, and canonical
builtins such as live `env`. Unresolved forward names, evaluation failures,
non-string results, empty targets, and invalid suffixes become source-spanned
`LclConfigUsingError` failures. Selecting a dynamic target evaluates the preceding definitions needed by its
f-string. Each target uses a fresh temporary Frame that is
always closed and discarded; target evaluation never seeds final runtime
caches. Complete expansion still computes final winners independently, so a
later declaration may change the eventual runtime value without retroactively
changing a target already selected.

Duplicate names are valid in one or many files. The last chronological
definition wins without moving the name's first-appearance iteration position.
`Config.history` retains every occurrence. The runtime Module is created after
complete expansion and contains final winners, so forward references and later
overrides are independent of declaration order.

Scoped conflicts are checked against final winners. Exact-name replacement and
sibling leaves are valid, but two real winners such as `A` and `A.x`, or `A.x`
and `A.x.y`, are rejected before runtime conversion.

## Python API and lifecycle

`parse_config(text, source_name="<memory>", source_path=None)` synchronously
parses one unresolved document and performs no I/O. Supplying `source_path`
enables file magic without reading that path.

`await load_config(path, resolver=None, limits=None, overrides=None)` uses
`FileConfigResolver` by default. Each `load_config` call creates a fresh loader
with a fresh source cache. Embedders may provide an async
`ConfigSourceResolver`; returned sources remain path-backed so relative targets
and magic stay deterministic. `ConfigLoader.load` accepts the same `overrides`
mapping. LCL AST values are lazy definitions during dynamic target evaluation;
all other values are literals.

Custom resolvers signal a directly requested source's absence by raising
`FileNotFoundError`. Other retrieval and authorization exceptions remain load
errors, including `KeyError`; they do not indicate optional absence. Filesystem
authorization is checked before retrieval, including for absent paths.

```python
from pathlib import Path

from lclang.config import load_config


async def read_result() -> object:
    config = await load_config(Path("settings.lclcfg"))
    async with config.to_frame() as frame:
        return await frame.get("result")
```

`Config.definitions` exposes final declarations, `Config.history` exposes
provenance, and `Config.to_frame(*, preset=None)` creates a fresh canonical
Frame for direct execution. It is exactly equivalent to
`define_frame(config.to_module(), preset=preset)`: creation is synchronous and
lazy, each call owns independent snapshots, and the optional preset is a
dictionary of host inputs or `None`. Configuration definitions take precedence
over preset inputs. Source spans, sticky masking, builtin lookup, and validation
follow the same Module/Frame rules. Use
`async with config.to_frame(preset={"environment": environment}) as frame:`
to share named results within one closed scope.

`Config.to_module()` creates an immutable Module for advanced composition, and
`Config.frame_factory()` creates reusable independent-Frame policy with presets,
parents, and evaluation limits. Callers own the Frames they create and should
use them as async context managers.

`await evaluate_config(config, name)` closes its temporary Frame before it
returns the value. If you need a live resource, use it inside
`async with config.to_frame() as frame:` and fetch it with `await frame.get(name)`.
When evaluation and cleanup both fail, `evaluate_config` raises an
`LclErrorGroup` with the evaluation error first and the cleanup error second.
If evaluation is cancelled, the cancellation propagates with any cleanup
failure attached as its cause.

`Config.masked_names` exposes the immutable exact-name mask policy accumulated
from expanded declarations. The final value still follows ordinary
last-definition-wins precedence; the mask flag is sticky across those
overrides.

`ConfigImport(target, span, ordinal, alias, optional=False)` is the immutable
public import declaration. Its target shares `ConfigUsing`'s contract; the alias
is a static qualified name and `optional` must be Boolean. `ConfigDeclaration`
includes definitions, shared introductions, and independent imports.
`Config.namespace_names` is a keyword-only frozenset, empty by default.
`Config.to_module()` preserves those reservations. Empty-namespace proxy
definitions are runtime metadata and do not appear in `Config.history`.

Each expansion placement adds a detached `ConfigLoadFrame` to a copied
diagnostic. Shared source tasks retain their original exceptions, so concurrent
callers keep independent loading routes. Concrete exception classes, codes,
direct causes, and Python tracebacks survive propagation. A dynamic child target
failure shows both loading and evaluation routes. Loading uses the child's
original names; evaluation after import uses the qualified runtime names.
See [configuration composition](../tutorials/17-configuration-composition.md)
for complete examples and expected diagnostics.

Dynamic-target exceptions retain the target expression and values already read.
The `LclConfigUsingError` wrapper keeps the original failure ID when verbose
observed the failure, and adds its loading route without repeating the source
body. First verbose failures show the route already visited. Successful targets
emit one resolution event; expression and dependency details remain available in
the detached log-record context.

Config-created Frames use the canonical lclang hierarchy by default. Definitions
therefore have the root `lhs()` function (the current definition name), builtin
`parse_ymd`/`to_ymd` date conversion, the `recursive` fixed-point helper, safe
Python builtins, and reviewed standard namespaces. An explicit parent replaces
the canonical imports layer.

## Loading limits and filesystem boundary

Set each ceiling in `ConfigLoadLimits` to a positive integer. Booleans are
invalid. Leave `max_placements` at `None` to allow unlimited placements.

| Parameter | Default | Counted work |
| --- | ---: | --- |
| `max_sources` | 1,000 | Distinct requested canonical source paths held by the loader. |
| `max_depth` | 100 | Recursive loading depth, with the root at depth 1. |
| `max_characters` | 10,000,000 | Decoded characters across unique loaded source identities. |
| `max_declarations` | 100,000 | Parsed declarations across unique loaded source identities. |
| `max_placements` | `None` | Root plus each document entered through `using` or `import` in one expansion. |

A reusable loader retains successfully parsed source snapshots and their
source, character and declaration counts across calls. Each call to `load()`
starts a separate placement count, including concurrent calls. Exceeding a ceiling raises `LclConfigLimitError`. Optional missing
sources are retried and do not become successful cached sources. For a complete
example passing both limits and a resolver, see
[Restrict file loading and resource use](../tutorials/04-configuration-files.md#restrict-file-loading-and-resource-use).

These limits do not cap peak memory or the bytes read for one source. The
resolver returns the complete decoded text before the character limit is checked,
and the declaration limit is checked after parsing. The depth limit applies to
expansion: a child source can be read and parsed before its depth is rejected.

Suppose the root imports one file under two aliases. That takes two source
paths and three placements. With `max_placements=2` the loader reports
`LCL323532` at the second import before expanding that child again.
An optional target that resolves counts just like a required one. A missing
optional file uses no placement. The loader still evaluates each target and
resolves the child before checking the placement limit. This limit does
not bound the cost of a single document or a host callback.

`FileConfigResolver(allowed_root=Path(...))` resolves the boundary and requested
paths canonically before checking containment. A symbolic link whose resolved
target lies outside that boundary is rejected. Only regular files are read as
UTF-8 with an optional initial BOM; there is no globbing, environment expansion,
or network I/O. Keep paths and links under application control while loading:
checking containment and reading the file are separate filesystem operations.
This boundary and the limits do not sandbox trusted LCL or host callables.

Concurrent calls to `ConfigLoader.load` share one read and parse per path
within a single event loop. The loader rejects calls from another loop.
Cancelling a caller leaves the shared work running, even if that caller was
the last one waiting. The loader keeps successful snapshots. A failed or
cancelled read or parse frees its slot in `max_sources` as soon as it ends,
so the next call can retry that path or load a different one.

Missing optional sources are not cached. A later occurrence or load retries
retrieval and can discover a file that has appeared; successful source
snapshots keep their ordinary cache behavior. Concurrent required and optional
requests share retrieval while each declaration applies its own missing-file
policy. Cancellation always propagates.

The language is for trusted application configuration, not hostile-code
sandboxing. Evaluation retains the ordinary powers of host-provided values and
callables.

See [errors and diagnostic codes](errors.md) for exception fields, specific
codes, cause chains, and executable troubleshooting examples. Ordinary library
validation uses `LclValidationError`; native callback and operation failures
retain their original exception in `__cause__`.
