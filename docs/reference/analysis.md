# Static analysis

Static analysis requires a checkout newer than the 1.1.4 release. Both
can report version `1.1.4`. [Check the imports and install the matching revision](../installation.md#check-for-the-analysis-apis)
or [read the 1.1.4 documentation](https://github.com/gokurakujoudo/lclang/tree/1.1.4/docs).

Use `analyze_expression()` to check an expression before you have values
for its inputs. It reads declarations from a [host type snapshot](host-types.md)
and the standard catalog. It never creates a Frame, runs an LCL function,
awaits a service or calls a Python property.

## Check an expression

<!-- lclang-doc-exec -->
```python
from lclang.lang.analysis import analyze_expression
from lclang.lang.types import TypeEnvironment

types = TypeEnvironment()
types.define_variable("codes", list[int])
catalog = types.freeze()

result = analyze_expression("codes[0] + 1", environment=catalog, revision="v1")
source = result.documents[0].syntax.source
item = result.get_type_at(source.get_position_at(5))
assert item is not None and item.name == "int"
assert result.expression_types[0].type.name == "int"
assert result.diagnostics == ()
```

The opening bracket belongs to the subscription. The catalog tells the
analyzer that an item of `codes` has type `int`. It does not tell the
analyzer whether index zero exists.

The synchronous entry point accepts source text or the result of
`parse_expression_tolerant()`. The keyword arguments are `environment`,
`options`, `origin`, `version` and `revision`. A parsed input keeps its
own origin and revision. Leave them unspecified or supply matching values.
A configuration document, conflicting metadata or an invalid Python argument
raises `LclValidationError`. Source errors appear in `diagnostics`.

## Choose the input for each check

Use a strict syntax tree to ask which names an expression might read.
For a type check, supply the text or the editor's parse result instead.
The latter preserves the positions and revision for later queries.

<!-- lclang-doc-exec -->
```python
from lclang.config import analyze_config
from lclang.error import LclValidationError
from lclang.lang import parse_expression, parse_expression_tolerant
from lclang.lang.analysis import analyze_expression
from lclang.lang.runtime import analyze_dependencies
from lclang.lang.types import TypeEnvironment, export_type_metadata

text = "count + 1"
tree = parse_expression(text)
assert [str(ref.name) for ref in analyze_dependencies(tree)] == ["count"]

types = TypeEnvironment()
types.define_variable("count", int)
snapshot = types.freeze()
draft = parse_expression_tolerant(text, revision="edit-3")
for source in (text, draft):
    result = analyze_expression(source, environment=snapshot)
    assert not result.diagnostics
    assert result.expression_types[0].type.name == "int"

try:
    analyze_expression(tree)
except LclValidationError as error:
    assert error.code == "LCL811111"
else:
    raise AssertionError("Expected source text or an editor parse result")

metadata = export_type_metadata(snapshot)
try:
    analyze_config("next_count: count + 1", environment=metadata)
except LclValidationError as error:
    assert error.code == "LCL156191"
else:
    raise AssertionError("Expected a frozen type snapshot")
```

Keep the snapshot on the Python side. The exported dictionary lets an
editor display the catalog, but it cannot replace the snapshot in a call
to the analyzer. To execute a finished configuration, follow the
[loading and Frame example](configuration.md#python-api-and-lifecycle).

## Interpret the result

An `AnalysisResult` holds immutable tuples. Each `AnalysisDocument` keeps its
syntax and the coordinate index for that exact revision. The expression
document has ID zero, no parent, no introduction site and no alias.
Reanalyzing edited text leaves the original result intact.

| Attribute | Contents |
| --- | --- |
| `documents` | Source revisions indexed by document ID. |
| `symbols` | Declarations with a local identity, name, qualified name, kind, type, description and optional location. |
| `references` | Identifier uses in source order. A resolved reference carries its declaration's symbol ID. |
| `expression_types` | `TypedExpression` records with document ID, span and type. For a shared start offset the outer expression comes first. |
| `diagnostics` | [Structured issues](errors.md), including syntax errors and incompatible types. |

`get_type_at(position, *, document_id=0)` selects the smallest expression
whose half-open span contains the specified code point. The result indexes
these ranges separately for each document instance. If two matching ranges
have equal length, the first in `expression_types` wins. The query returns `None`
outside expressions and a descriptor with `kind="unknown"` when the type
cannot be established. Invalid positions and unknown document IDs raise
`LclValidationError`. Use the document's own index to convert UTF-16 editor
coordinates. Source text, syntax and tokens belong to the caller and may
contain sensitive values.

<!-- lclang-doc-exec -->
```python
from lclang.lang.analysis import AnalysisOptions, analyze_expression

options = AnalysisOptions(include_standard_types=False)
result = analyze_expression("[1, 2]['first']", options=options)
issue, = result.diagnostics
assert issue.code == "LCL153192"
assert issue.actual_type == "str"
assert issue.span is not None and issue.span.start.offset == 7
```

A list needs an integer index or a slice. A host can declare a variable
of type `slice`. For slices written in LCL, each bound must be an integer,
an object that supports indexing or `None`. The diagnostic points to the
incompatible index or bound. For a tuple with known positions a literal index
can select the exact element type. For dictionaries the result uses the
declared or inferred value type. An incompatible key or an unhashable
list, dictionary or set produces an index diagnostic. Mixed displays preserve distinct
alternatives, and an empty list starts with an unknown element type.

### Read a reference

A `Reference` describes one use of a name. To jump to its declaration,
pass `ref.span.start` and `document_id=ref.document_id` to
`find_definition_at()` on the same analysis result.

| Field | Meaning |
| --- | --- |
| `document_id` | Which document contains the use. Two imports of the same file have different IDs. |
| `span` | The half-open range of the token in that document, including the quotes for a string key used to access a scoped field. |
| `name` | The identifier, member name or qualified path that the analyzer looked up. Use the span to recover the original spelling. |
| `kind` | `"name"` for a bare identifier, `"member"` for an attribute or `"path"` for a scoped lookup. |
| `symbol_id` | The identity of the selected declaration in this result. `None` means the analyzer could not establish a binding. |

Two tokens with the same spelling can refer to different declarations.
In this expression the arrow parameter hides the host's `items` only
inside the function body.

<!-- lclang-doc-exec -->
```python
from lclang.lang.analysis import analyze_expression
from lclang.lang.types import TypeEnvironment

host = TypeEnvironment()
host.define_variable("items", list[int])
text = "(items -> len(items))(items)"
result = analyze_expression(text, environment=host.freeze())
assert not result.diagnostics
position = result.documents[0].syntax.source.get_position_at
body = position(text.index("items", text.index("len")))
argument = position(text.rindex("items"))
local = result.find_definition_at(body)
assert local and local.kind == "parameter" and local.span
assert local.span.start == position(text.index("items"))
use, = result.find_references_of(local.span.start)
assert use.span.start == body and use.symbol_id == local.symbol_id

external = result.find_definition_at(argument)
assert external and external.kind == "variable"
assert external.document_id is None and external.span is None
other, = result.find_references_of(argument)
assert other.span.start == argument and other.symbol_id != use.symbol_id
assert result.find_definition_at(position(0)) is None
```

The call argument identifies the host variable. The editor can list its
uses even though the host supplied no location to open. The opening
parenthesis has no symbol, so the query returns `None`. An unbound name
also has no destination. An implicit prefix such as `tasks` in a reference
to `tasks.nav` can have uses without a declaration of its own.

For [references across files](configuration.md#follow-a-definition-across-files),
switch to the declaration's document ID when you look up its uses.

## Type evidence and options

All `AnalysisOptions` arguments are keyword-only Booleans.
`include_standard_types=True` makes default names available. An explicit
host declaration takes precedence. `strict_enums=True` preserves enum
identity. `report_unknown_types=False` suppresses optional information
messages about incomplete root types. A name with no declaration still
produces an error.

The analyzer handles literals, interpolated strings, built-in operators,
conditionals, containers, indexing, comprehensions and declared members.
It keeps possible operand types for `and` and `or`. Null-safe access
preserves `None` as a possibility, while `??` replaces only the null
alternative. Unknown operands and opaque classes can limit inference.
The presence of a type does not guarantee that evaluation will succeed.

### Record fields

If you write `point: {x=1, y=2}` and `start: point`, the editor suggests
`x` and `y` after `start.`. Both fields have type `int`. Asking for
`start.z` reports the missing field at `z`. A jump from `start.x` goes
to the `x` in the original record, even when you imported that record
from another file. Two imports of the same file have separate targets.

For a choice between records, completions show the fields common to
every alternative. If their types differ, the field has a union type.
The editor offers a jump only when all alternatives refer to the same
declaration. An unknown record shape supplies no field list. Masked
declarations keep their fields private. This evidence belongs to the
analysis result and does not change the host type catalog.

## Infer arrow functions

An arrow's body can identify the types of its parameters even before the
first call. In the standard catalog, only `BDCalendar` declares `prev_bd`.
Its signature tells the analyzer that `day` and the result have type `date`.

<!-- lclang-doc-exec -->
```python
from lclang.lang.analysis import analyze_expression

result = analyze_expression("(cal, day) -> cal.prev_bd(day)")
signature, = result.expression_types[0].type.signatures
assert [p.type.name for p in signature.parameters] == ["BDCalendar", "date"]
assert signature.return_type.name == "date"
assert result.diagnostics == ()
```

If several classes provide the same members, the receiver stays unknown
until a call supplies more information. A parameter must satisfy each
declared requirement in its function body. For example, if one method
accepts `int | None` and another requires `int`, the shared parameter
must be an `int`. Passing `None` then produces a diagnostic at the call.
An integer cannot supply the `prev_bd` method, even if several calendar
classes declare it. The analyzer reports the integer at the call site and
uses compatible arguments to infer the receiver. A wrapper that forwards
its parameter to another arrow inherits that member requirement. Without
a compatible argument or a unique class, the receiver stays unknown.

When an imported source is still unresolved, an arrow keeps references
to its missing fields open. For example, `rates?.price` has an unknown
type both inside and outside the arrow until the source is available.

The analyzer also considers default expressions in the enclosing scope
and combines types from different calls. It never evaluates a default
or runs the function body.

Configuration analysis considers calls throughout the document, including
calls that precede the definition.

<!-- lclang-doc-exec -->
```python
from datetime import date

from lclang.config import analyze_config
from lclang.lang.types import TypeEnvironment

types = TypeEnvironment()
types.define_variable("business_day", date)
result = analyze_config(
    'tasks.nav.argv: demo("nav", "UK", business_day)\n'
    'demo: (name, book, day) -> ["python", name, book, f"{day}"]',
    environment=types.freeze(),
)
demo = next(symbol for symbol in result.symbols if symbol.name == "demo")
signature, = demo.type.signatures
assert [p.type.name for p in signature.parameters] == ["str", "str", "date"]
assert signature.return_type.name == "list"
assert signature.return_type.args[0].name == "str"
assert result.diagnostics == ()
```

`demo` formats its date argument as text, so every list element has type
`str`. When calls supply several types for an unconstrained parameter, the
analyzer can keep a union. For simple functions such as `x -> x` and
`x -> [x]`, it can preserve the input and result relationship with a type
variable and specialize the result at each call.

A recursive function can have an unknown return type. If a type keeps
growing or changing beyond the local inference budget, the analyzer emits
warning [`LCL154591`](errors.md) and continues checking independent expressions.

## Calls and operators

Declare a signature for each callable the expression may use. The analyzer
matches positional and keyword arguments, specializes generic parameters
and checks methods without invoking them. It can use an async
function's declared result even when no event loop is running.

For an [instance method read from Python](host-types.md#read-trusted-python-annotations),
the expression before the dot determines which arguments you supply.
For example, `prices.require(state)` passes `prices` automatically.
Through the class, write `Reference.require(prices, state)`. If you save
`Reference.require` under another name, calls through that name still
need the instance. Signature help and completions follow the same rule.
Each overload keeps its first parameter's name, calling convention and
optional status. If the parameter has no annotation, the analyzer expects
an instance of the class.

If you [register both Python classes](host-types.md#read-trusted-python-annotations),
a subclass instance can stand in for a base instance. A subclass also
satisfies a `type[Base]` parameter when you pass the class itself. An
overload for the exact type wins over one for a base. The checker does
not infer inheritance from matching member names or translate type
arguments between different generic classes.

The receiver also supplies the type arguments of a generic class.
If `box` has type `Box[int]` and `Box[T].twice` takes a second value of
type `T`, both `box.twice("text")` and `Box.twice(box, "text")` report
that the second value must be an integer. Keyword order does not affect
that check. After `Box.twice(box, `, signature help already expects an
integer. A method returning `Self` keeps the instance's type arguments.

For a method declared as `require(self, state, **kw)`, the instance
already fills `self` in `prices.require("ok", self=prices)`. Supplying
it again causes an argument conflict. If the method declares
`require(self, /, state, **kw)`, the slash makes `self` positional-only
and Python passes the extra keyword through `kw`.

<!-- lclang-doc-exec -->
```python
from enum import StrEnum

from lclang.lang.analysis import analyze_expression
from lclang.lang.types import TypeEnvironment


class State(StrEnum):
    READY = "ready"


async def accepts(state: State) -> bool:
    raise AssertionError("Static checks must not call the host.")


types = TypeEnvironment()
types.define_enum("State", State)
types.define_function("accepts", accepts)
catalog = types.freeze()
valid = analyze_expression("accepts(State.READY)", environment=catalog)
assert not valid.diagnostics
assert valid.expression_types[0].type.name == "bool"

invalid = analyze_expression('accepts("ready")', environment=catalog)
issue, = invalid.diagnostics
assert issue.code == "LCL152191" and issue.severity == "error"
assert issue.expected_type == "State" and issue.actual_type == "str"
```

The string has the same value as the enum member. Only the member has
the declared type. With `AnalysisOptions(strict_enums=False)` a string
literal matching a published enum value produces a warning. Other strings
still fail the check. Neither setting converts values.

When several overloads fit equally well, the result keeps their possible
return types. One function may offer a different overload for each
argument type. The analyzer checks up to 64 combinations of union members
and literal values, then falls back to checking the combined argument
types. If a variable can hold several different functions, each possible
function must accept the call.

An unpacked value of unknown length can leave the number of
arguments undecided. In that case the analyzer reports only conflicts it
can establish. A bad item in a list can have its own diagnostic range.

An LCL generator expression produces an asynchronous iterator. For example,
`(x for x in [1, 2])` has type `AsyncIterator[int]`. A comprehension,
a starred display or `iter.collect` can consume it directly. Python's
`sum` needs a synchronous iterable, so the analyzer flags the argument in
`sum((x for x in [1, 2]))`. Use `sum([x for x in [1, 2]])` or, for an
existing asynchronous source, `sum(iter.collect(rows))`.

The analyzer uses the declared item type of a host `AsyncIterable[T]`,
`AsyncIterator[T]` or `AsyncGenerator[T, Send]` for loop variables and
member completions. An unknown input leaves the item type open.

The standard `filter` predicate and the `key` argument to `sorted`, `min`
and `max` must run synchronously. The analyzer flags a direct LCL arrow in
these positions. Use a comprehension for an LCL predicate. A host function
with the same name uses its own declaration.

Operators on host types use their declared signatures. For instance,
declaring a method `__and__(self, other: Self) -> Self` on a dependency
type allows `prices & positions` when both operands have that type.
An incompatible right operand produces `LCL153191`.

## Combine task dependencies

Suppose a report needs prices and positions. For each task, you can
require one state or choose from several acceptable states. An overload
describes the result for one possible argument type. Here
`require(TaskState.SUCCESS)` produces one dependency, while
`require(StateGroup.SUCCESS)` produces a list of alternatives.
The two `SUCCESS` members belong to [different enums](host-types.md#publish-an-enum-value).

<!-- lclang-doc-exec -->
```python
import asyncio
from enum import StrEnum
from typing import Self, overload

from lclang.lang import define_frame, define_module
from lclang.lang.analysis import analyze_expression
from lclang.lang.types import TypeDescriptor, TypeEnvironment


class TaskState(StrEnum):
    SUCCESS = "Success"
    CACHED = "Cached"


class StateGroup(StrEnum):
    SUCCESS = "SuccessGroup"


class Dependency:
    def __init__(self, checks: tuple[str, ...]):
        self.checks = checks

    @overload
    def require(self, state: TaskState) -> Self: ...
    @overload
    def require(self, state: StateGroup) -> list[Self]: ...
    def require(self, state: TaskState | StateGroup) -> Self | list[Self]:
        if state is StateGroup.SUCCESS:
            return [self.require(TaskState.SUCCESS), self.require(TaskState.CACHED)]
        return type(self)(tuple(f"{name}:{state.value}" for name in self.checks))

    def __and__(self, other: Self) -> Self:
        return type(self)(self.checks + other.checks)


types = TypeEnvironment()
types.define_enum("TaskState", TaskState)
types.define_enum("StateGroup", StateGroup)
types.define_class(Dependency)
types.define_variable("Dependency", type[Dependency])
types.define_variable("prices", Dependency)
types.define_variable("positions", Dependency)
catalog = types.freeze()

single = "prices.require(TaskState.SUCCESS)"
choices = "prices.require(StateGroup.SUCCESS)"
both = f"{single} & positions.require(TaskState.SUCCESS)"
dependency = TypeDescriptor("instance", name="Dependency")
alternatives = TypeDescriptor("generic", name="list", args=[dependency])
for source, index, expected in [(single, 0, dependency), (choices, 1, alternatives)]:
    result = analyze_expression(source, environment=catalog)
    assert not result.diagnostics
    assert result.expression_types[0].type == expected
    cursor = result.documents[0].syntax.source.get_position_at(source.index("SUCCESS"))
    signature = result.get_signature_at(cursor)
    assert signature and signature.active_signature == index
    assert [p.name for p in signature.signatures[index].parameters] == ["state"]

combined = analyze_expression(both, environment=catalog)
assert not combined.diagnostics and combined.expression_types[0].type == dependency
issue, = analyze_expression("prices & 123", environment=catalog).diagnostics
assert issue.code == "LCL153191"


async def main() -> None:
    expressions = {
        "one": single,
        "explicit": "Dependency.require(prices, TaskState.SUCCESS)",
        "options": choices,
        "report": both,
    }
    module = define_module("report", expressions)
    preset = {
        "TaskState": TaskState,
        "StateGroup": StateGroup,
        "Dependency": Dependency,
        "prices": Dependency(("prices",)),
        "positions": Dependency(("positions",)),
    }
    async with define_frame(module, preset=preset) as frame:
        one = await frame.get("one")
        explicit = await frame.get("explicit")
        assert one.checks == explicit.checks == ("prices:Success",)
        options = await frame.get("options")
        assert [item.checks for item in options] == [("prices:Success",), ("prices:Cached",)]
        report = await frame.get("report")
        assert report.checks == ("prices:Success", "positions:Success")


asyncio.run(main())
```

The analyzer uses the enum type to select the overload. At `SUCCESS`,
signature help selects the first overload (index 0) for `TaskState`
and the second (index 1) for `StateGroup`. Both show only `state`
because the expression already supplies `prices`.
`Self` means the type of the receiving instance, so `&` accepts two
dependencies and returns a dependency. The integer in `prices & 123`
doesn't meet that requirement.

The Frame calls the Python implementation. Access through `prices`
supplies the instance automatically. Access through `Dependency` takes
`prices` as its first argument. Both calls produce the same price check.
The group allows a cached price, while the report requires both tasks
to finish with `TaskState.SUCCESS`.

## Complete an unfinished call

Use the position immediately after the dot to request enum members.
The same query identifies the enclosing method and the type it expects.

<!-- lclang-doc-exec -->
```python
from enum import StrEnum

from lclang.config import ConfigSchema, analyze_config, parse_config_tolerant
from lclang.lang.types import TypeEnvironment


class TaskState(StrEnum):
    SUCCESS = "Success"
    ERROR = "Error"


class PriceTask:
    def require(self, required: TaskState) -> bool:
        raise AssertionError("Analysis must never call this method.")


types = TypeEnvironment()
types.define_enum("TaskState", TaskState)
types.define_class(PriceTask)
types.define_variable("prices", PriceTask)
schema = ConfigSchema()
schema.define_field("tasks.*.priority", int)
text = 'tasks.nav.depends: prices.require(TaskState.\ntasks.nav.priority: "3000"'
draft = parse_config_tolerant(text, revision="7")
result = analyze_config(draft, environment=types.freeze(), schema=schema)
position = draft.source.get_position_at(text.index("\n"))
context = result.get_context_at(position)
assert context and context.receiver_type and context.receiver_type.kind == "class"
assert context.expected_type and context.expected_type.kind == "enum"
help_info = result.get_signature_at(position)
assert help_info and help_info.argument_index == 0
items = result.get_completions_at(position)
assert [item.label for item in items] == ["SUCCESS", "ERROR"]
assert all(item.replacement_span.snapshot is None for item in items)
assert any(issue.code == "LCL341191" for issue in result.diagnostics)
```

`TaskState` names the class. Its members are the enum values that
`require` accepts. The missing member and closing parenthesis leave the
next declaration available for checking. Its quoted priority is a string,
so the field rule reports a mismatch.

The three queries also work on `analyze_expression()` results. Each takes
a `SourcePosition` and an optional keyword-only `document_id` that defaults
to zero. When an import appears twice, use the ID of the occurrence being
edited and the position from that document's own source index. An invalid
position or document ID raises `LclValidationError`.

| Query | Result |
| --- | --- |
| `get_context_at()` | `AnalysisContext` with the parser's `syntax`, `receiver_type`, `expected_type`, `visible_symbols` and optional `signature`. |
| `get_signature_at()` | `SignatureHelp` with `signatures`, `active_signature`, `argument_index` and `keyword_name`. Indices start at zero. The active signature can be unknown when several overloads fit. |
| `get_completions_at()` | A tuple of `Completion` records. Display the `label`, `kind`, `description` and optional `type`. Apply `insert_text` to the half-open `replacement_span` in that revision. |

Without a matching context or a known signature, the corresponding query
returns `None`. Unavailable completions produce an empty tuple. Keyword
suggestions omit arguments already supplied, including those in a known
tuple or dictionary expansion. After a named argument, the expected type
reflects the remaining keyword choices. A literal argument can select an
overload even before the closing parenthesis. If several signatures still
fit, a shared keyword can accept a union of their types.

Registered configuration fields can suggest concrete names and allowed
scalar values. The edit replaces the whole scalar, including a numeric
sign. The result keeps the field rules in effect at analysis time.

Edit ranges omit the source snapshot. The parser's syntax context still
belongs to the original source. A host can use its `callee_span` and
`argument_spans` to locate a string passed to `dep.task("publish_prices")`
and decide how to navigate to that task.

## Apply an edit to the right revision

The first line of this draft closes a list with `)`. On the second line the
author wants to replace `-12` with a suggested priority. Both edits must
use positions from the text that produced them. Store the document ID and
the host revision alongside each suggestion. A document ID is local to
one analysis, so scope the revision to the corresponding document and
analysis session.

<!-- lclang-doc-exec -->
```python
from lclang.config import ConfigSchema, analyze_config, parse_config_tolerant

schema = ConfigSchema()
schema.define_field("tasks.*.priority", int, allowed_values=(5,))
text = 'info: ["中文😀")\r\ntasks.nav.priority: -12'
draft = parse_config_tolerant(text, revision="7")
analysis = analyze_config(draft, schema=schema)
issue, = analysis.diagnostics
opening, = issue.related_locations
assert issue.code == "LCL121414" and issue.document_id == opening.document_id == 0
cursor = draft.source.get_position_at(text.index("-12") + 2)
items = analysis.get_completions_at(cursor, document_id=0)
choice, = [item for item in items if item.kind == "value" and item.label == "5"]
assert choice.insert_text == "5"


def editor_range(document_id, span):
    index = analysis.documents[document_id].syntax.source
    start, end = (index.convert_to_utf16(p) for p in (span.start, span.end))
    assert (index.convert_from_utf16(start), index.convert_from_utf16(end)) == (
        span.start, span.end
    )
    return start, end


start, end = editor_range(issue.document_id, issue.span)
assert (start.line, start.character, end.character) == (0, 13, 14)
left, right = editor_range(opening.document_id, opening.span)
assert (left.line, left.character, right.character) == (0, 6, 7)
selection = editor_range(0, choice.replacement_span)
assert [(p.line, p.character) for p in selection] == [(1, 20), (1, 23)]


def apply_choice(active_id, active_revision, current_text):
    if (active_id, active_revision) != (0, draft.revision) or current_text != text:
        raise ValueError("Request completions for the current draft")
    begin, stop = [draft.source.convert_from_utf16(p).offset for p in selection]
    assert current_text[begin:stop] == "-12"
    return current_text[:begin] + choice.insert_text + current_text[stop:]


for wrong_document, stale_revision in [(1, "7"), (0, "8")]:
    try:
        apply_choice(wrong_document, stale_revision, text)
    except ValueError:
        pass
    else:
        raise AssertionError("Accepted a suggestion for a different draft")

edited = apply_choice(0, "7", text)
assert edited == 'info: ["中文😀")\r\ntasks.nav.priority: 5'
updated = parse_config_tolerant(edited, revision="8")
remaining, = analyze_config(updated, schema=schema).diagnostics
assert remaining.code == issue.code
span = remaining.span
assert edited[span.start.offset:span.end.offset] == ")"
fixed = edited[:span.start.offset] + "]" + edited[span.end.offset:]
assert fixed == 'info: ["中文😀"]\r\ntasks.nav.priority: 5'
assert not analyze_config(fixed, revision="9", schema=schema).diagnostics
```

The emoji uses one Python character and two UTF-16 code units. The closing
delimiter starts at Python offset 12 and editor character 13. The range
ends just after it. The opening bracket comes before the emoji, so its
offset agrees with its editor character. CRLF stays intact. After replacing
the priority, the example asks revision 8 for the remaining error before
changing the delimiter. The host owns these revision checks.

Keep the original text, syntax tree and tokens inside the trusted editor.
They may still contain masked values. Send only approved diagnostic fields
and ranges to a display or log. See [source coordinates](language.md) and
[diagnostic records](errors.md).

### Offer only unused keywords

A call can be useful before it has a closing parenthesis. The first argument
below already supplies `day`. A missing member after a dot provides no
member definition to follow.

<!-- lclang-doc-exec -->
```python
from lclang.lang import parse_expression_tolerant
from lclang.lang.analysis import analyze_expression
from lclang.lang.types import TypeEnvironment


def schedule(day: str, *, offset: int = 0) -> str:
    return day


types = TypeEnvironment()
types.define_function("schedule", schedule)
snapshot = types.freeze()
for text in ('schedule("Fri", ', 'schedule(day="Fri", '):
    partial = parse_expression_tolerant(text)
    result = analyze_expression(partial, environment=snapshot)
    cursor = partial.source.get_position_at(len(text))
    items = result.get_completions_at(cursor)
    assert [item.insert_text for item in items if item.kind == "keyword"] == ["offset="]

text = "schedule."
broken = parse_expression_tolerant(text)
result = analyze_expression(broken, environment=snapshot)
assert result.find_definition_at(broken.source.get_position_at(len(text))) is None
```

When a query has no target, disable the jump. Searching for the nearest
matching name could take the author to an unrelated definition.

## Connect a configuration editor

Register the host's types once and share the exported catalog with the
editor. The host can analyze an unfinished call, locate a definition and
show other errors from the same revision.

<!-- lclang-doc-case: editor-integration -->

<!-- lclang-doc-file: tasks.lclcfg -->
```lclcfg
prices: dep.task("publish_prices")
tasks.nav.depends: prices.require(TaskState.
tasks.nav.priority: "3000"
```

<!-- lclang-doc-exec -->
```python
from enum import StrEnum
from pathlib import Path

from lclang.config import ConfigSchema, analyze_config, parse_config_tolerant
from lclang.lang.types import TypeEnvironment, export_type_metadata


class TaskState(StrEnum):
    SUCCESS = "Success"
    FAILURE = "Failure"


class TaskDependency:
    pass


class TaskReference:
    def require(self, state: TaskState) -> TaskDependency:
        raise AssertionError("No task lookup is needed.")


class Dependencies:
    def task(self, name: str) -> TaskReference:
        raise AssertionError("The editor needs only the signature.")


types = TypeEnvironment()
types.define_class(TaskDependency)
types.define_class(TaskReference)
types.define_enum("TaskState", TaskState)
types.define_namespace("dep", Dependencies)
environment = types.freeze()
metadata = export_type_metadata(environment)
assert metadata["schema_version"] == 1

schema = ConfigSchema()
schema.define_field("tasks.*.depends", TaskDependency | None)
schema.define_field("tasks.*.priority", int)
text = Path("tasks.lclcfg").read_text(encoding="utf-8")
draft = parse_config_tolerant(text, source_name="tasks.lclcfg", revision="7")
result = analyze_config(draft, environment=environment, schema=schema)
position = draft.source.get_position_at
cursor = position(text.index("TaskState.") + len("TaskState."))
assert {item.label for item in result.get_completions_at(cursor)} == {
    "SUCCESS", "FAILURE"
}
signature = result.get_signature_at(cursor)
assert signature and signature.argument_index == 0
assert any(d.code == "LCL341191" for d in result.diagnostics)

use = position(text.index("prices.require"))
symbol = result.find_definition_at(use)
assert symbol and symbol.span and symbol.span.start.line == 1
references = result.find_references_of(symbol.span.start)
assert len(references) == 1 and references[0].span.start == use

argument = result.get_context_at(position(text.index("publish_prices")))
assert argument and argument.syntax.callee_span
callee = argument.syntax.callee_span
assert text[callee.start.offset:callee.end.offset] == "dep.task"
value, = argument.syntax.argument_spans
assert text[value.start.offset:value.end.offset] == '"publish_prices"'
```

<!-- /lclang-doc-case -->

The editor can offer the two enum members at the cursor and mark the
priority string on the next line. The definition of `prices` is in the
first line. The host decides whether the string argument identifies a task
in another system.

`find_definition_at(position, *, document_id=0)` returns the selected
`Symbol`. A host declaration without a source location has a name and type
but no span. Check the span before jumping. `find_references_of()` returns
only uses of that exact declaration. Both queries follow bindings across
import instances, local parameters and overrides.

In a [dynamic file path](configuration.md#select-a-dynamic-target), both
queries use the definitions available when the loader reaches that
directive. Later overrides still apply to ordinary configuration values.
You can navigate a complete interpolation even while the host is choosing
the file.

The full dotted name on the left side of a definition shares one range,
including its separators. Each segment of a reference has its own range.
Positions use the original source revision. After an edit, analyze the
new revision and use its document IDs and positions together.

An extra comma can leave an argument missing while the callee and other
arguments remain available for navigation. In a damaged call, a keyword
label such as `state` in `state=current` does not reference a variable
called `state`. The value `current` can still have a definition.

If a pending file may replace a declaration, the editor can still offer
its name. The candidate has an unknown type and the reference has no
jump destination. For an enum, member suggestions return once the
declaration is known. Analyze again after mapping the target or
confirming that an optional file is missing.
