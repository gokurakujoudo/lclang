# Host type declarations

Use `lclang.lang.types` to describe the names your application supplies to
LCL. You can declare that `as_of_date` is a date before anyone selects a
business day. The declaration needs no date value, running task or Frame.

The [task tutorial](../tutorials/19-config-analysis.md) uses one set of
Python classes for both editor suggestions and runtime dependencies.

<!-- lclang-doc-exec -->
```python
from lclang.lang.types import TypeDescriptor, TypeEnvironment

environment = TypeEnvironment()
environment.define_variable(
    "as_of_date",
    TypeDescriptor("named", name="date"),
    description="Business date for this run.",
)
dates = environment.freeze()
environment.define_constant("market", TypeDescriptor("named", name="str"))

assert dates.bindings["as_of_date"].type.name == "date"
assert "market" not in dates.bindings
assert environment.freeze().bindings["market"].kind == "constant"
```

`freeze()` returns a `TypeSnapshot` with two read-only mappings.
`bindings` describes names available to expressions. `declarations` describes
the types that own members. Each snapshot keeps the registrations in effect
when you took it. To extend one in a separate environment, pass it to
`TypeEnvironment(base=dates)`.

You can refer to classes, instances, enums and namespaces before you
declare them. At `freeze()`, each such reference must resolve to the
matching kind of declaration, including references in nested signatures.
The same check applies when you construct a `TypeSnapshot` directly.
Use `named` for types such as `date` that need no member declaration.

Registration accepts explicit descriptors and trusted Python annotations.
It leaves any runtime preset untouched. Pass the actual values under the same names
when you [create a Frame](runtime.md#preferred-definitions-and-canonical-hierarchy).

## Read trusted Python annotations

Register the classes and functions whose type information you want to
share. Python can run arbitrary code when it resolves an annotation. Only
register objects you trust. Use explicit descriptors for all other inputs.
Registration inspects the class definition without creating an instance,
calling a property getter or running a business method. Freezing a catalog
does not inspect the original objects again.

<!-- lclang-doc-exec -->
```python
from datetime import date
from enum import StrEnum
from typing import Self

from lclang.lang.analysis import analyze_expression
from lclang.lang.types import TypeEnvironment

class State(StrEnum):
    SUCCESS = "Success"
    ERROR = "Error"

class Reference:
    def require(self, state: State | list[State]) -> Self:
        raise AssertionError("Registration must never call this method.")

    async def prev_bd(self, day: date) -> date:
        raise AssertionError("Registration must never start a query.")

env = TypeEnvironment()
env.define_enum("State", State)
env.define_class(Reference)
env.define_variable("Reference", type[Reference])
env.define_variable("prices", Reference)
env.define_variable("as_of_date", date)
snapshot = env.freeze()
members = {m.name: m for m in snapshot.declarations["Reference"].members}
require = members["require"].type.signatures[0]
assert require.parameters[0].name == "state"
assert require.parameters[0].type.args[0].name == "State"
assert require.return_type.kind == "self"
assert members["prev_bd"].type.signatures[0].return_type.name == "date"
assert snapshot.bindings["prices"].type.kind == "instance"

for source, names in [
    ("Reference.require(prices, State.SUCCESS)", ["self", "state"]),
    ("prices.require(State.SUCCESS)", ["state"]),
]:
    result = analyze_expression(source, environment=snapshot)
    assert not result.diagnostics
    cursor = result.documents[0].syntax.source.get_position_at(source.index("SUCCESS"))
    help_info = result.get_signature_at(cursor)
    assert help_info and help_info.active_signature == 0
    assert [p.name for p in help_info.signatures[0].parameters] == names
    assert result.expression_types[0].type == snapshot.bindings["prices"].type
```

The snapshot and its JSON export show the signature for
`prices.require(State.SUCCESS)`. It starts at `state` because Python supplies
`prices` as the first argument. Registering `Reference` with `type[Reference]`
also exposes the class itself. The signature for
`Reference.require(prices, State.SUCCESS)` starts at `self` because
the caller supplies the instance.
The [call checker](analysis.md#calls-and-operators) and editor queries
use the signature for the way you access the method. The JSON export
omits the explicit receiver. A reference in that parameter alone cannot
make a masked type visible in the export.

The result of `prev_bd` is the date that LCL gets after awaiting
the call. `define_enum` reads the member names. Publish a stored value only
by passing an explicit `MemberSpec` with `public_value`. If you register
`define_enum("TaskState", State)`, the binding is named `TaskState` and
the declaration retains the Python name `State`. This keeps annotations
and member references tied to the same enum.

For `DayType` from `lclang.utils.calendar`, annotations and enum aliases
use the standard identifier `calendars.DayType`. If your editor previously
looked up this Python type as `DayType`, use `calendars.DayType` in type
metadata and manual descriptors. A host enum with the Python name
`DayType` keeps its own identity. The visible alias you choose in
`define_enum("Kind", DayType)` remains `Kind`.

If you only need an alias for the class, use
`define_variable("Kind", type[DayType])`. With the standard catalog enabled,
this keeps the published member values. Under `strict_enums=False`, passing
`"BusinessDay"` where a member is expected gives a warning.
`define_enum("Kind", DayType)` replaces the declaration for both names.
It publishes member names alone, so the same string gives an error unless
you supply the value in a `MemberSpec`.

The reader handles ordinary and keyword-only parameters, positional-only
parameters, both variadic forms, overloads, inherited annotations,
properties, static and class methods, and operators such as `__and__`.
For a class mentioned only in an annotation, the snapshot keeps its name
and kind. During analysis, the [standard catalog](utilities.md#standard-type-declarations)
supplies members for recognized lclang classes such as `BDCalendar`.
This also works when you extend a snapshot that contains the annotation.
An explicit declaration such as `define_class("BDCalendar")` takes precedence
even when you supply no members.

Register a base class and its subclasses with `define_class` in any order.
For example, if `Fund` inherits from `Account`, a parameter annotated
`Account` accepts a `Fund`. The reader records Python's inheritance order
when you register the class. It includes indirect bases and multiple
inheritance. Replacing a member leaves these relationships intact.
Declaring a class by name alone supplies no evidence of inheritance.
The analyzer uses the frozen declarations even if Python has since
collected the classes. The version 1 JSON catalog still lists members
without exporting the inheritance graph.

An unrelated Python class called `BDCalendar` gets the type identifier
`host.BDCalendar`. Register that class with `define_class` to describe its
members. Use its qualified identifier in manual descriptors and in
`define_member`. The same rule applies to other Python classes that share
a name with a standard declaration.

A type identifier can refer to only one Python class or enum in a
`TypeEnvironment` and its derived snapshots. Registering a different
Python class under the same identifier raises `LclValidationError`
with code `LCL881241` before changing the environment. This includes
rebuilding a class dynamically after the original has gone out of scope.
The snapshot keeps only a weak reference for this check.

If you previously registered two classes with the same name, a different
binding alias alone cannot distinguish them. Use separate environments or
declare distinct types manually. For example, two calendars can each name
a member `Holiday` and use different rules to classify it.

<!-- lclang-doc-exec -->
```python
from lclang.lang.types import MemberSpec, TypeDescriptor, TypeEnvironment

host = TypeEnvironment()
for name in ("MarketDay", "OfficeDay"):
    day = TypeDescriptor("enum", name=name)
    host.define_enum(name, members=[MemberSpec("Holiday", day, kind="enum_member")])

snapshot = host.freeze()
market = snapshot.declarations["MarketDay"].members[0]
office = snapshot.declarations["OfficeDay"].members[0]
assert market.type.name == "MarketDay"
assert office.type.name == "OfficeDay"
```

Each member refers to its own declaration. Use those same identifiers
in manual signatures and field descriptors.

If you register a bound method as a standalone function, the reader
uses the bound class to resolve `Self` and local references. For a method
on a class declaration, `Self` keeps the receiving type open until the
method is used. A property backed by a custom callable object can have
an unknown type. Supply an explicit member to describe it without
inspecting the getter object.
If a metaclass uses a custom descriptor for its class dictionary or
base classes, the reader skips automatic member discovery. Pass the
members explicitly in this case.

The type reader recognizes unions, generic containers, `Literal` scalars,
`Callable`, `Self` and type variables. A fixed tuple lists each element type.
A variable-length `tuple[str, ...]` has two arguments, `str` and the named
marker `Ellipsis`. A Python `Awaitable[T]` result exposes `T`. The reader
unwraps nested awaitables in each alternative of a result union.

Python `type` aliases work wherever you can supply an annotation.
For example, `type Count = int` and `type Batch[T] = list[T]` make
`Batch[Count]` equivalent to `list[int]` for argument checks, result
types and JSON export. Registration reads the alias target, so the same
trust requirement applies. A missing target, a recursive reference or an
unsupported parameter list leaves that part of the type unknown and
produces the annotation warning described below. For example, diagnostics
show `type Tree = int | list[Tree]` as `int | list[Tree]`. The inner
`Tree` marks the point where expansion stopped. The reader limits
expansion to keep deeply nested aliases from exhausting the stack.

For a callable without an inspectable signature, supply one directly.
Explicit signatures bypass callable inspection. A manually supplied
member replaces just that member and leaves the rest of the class intact.
For a manual method, list the arguments callers supply. The analyzer
uses that signature for both class and instance access, even if the
member replaces a method read from Python.

<!-- lclang-doc-exec -->
```python
from datetime import timedelta

from lclang.lang.types import CallableSignature, ParameterSpec, TypeDescriptor, TypeEnvironment

minutes = ParameterSpec(
    "minutes", TypeDescriptor("named", name="int"), kind="keyword_only", required=False
)
duration = CallableSignature([minutes], TypeDescriptor("named", name="timedelta"))
env = TypeEnvironment()
env.define_function("duration", timedelta, signatures=[duration])
assert env.freeze().bindings["duration"].type.signatures == (duration,)
```

This declaration describes the subset of `timedelta` exposed by the host.
It stores only whether `minutes` may be omitted. The runtime callable
remains responsible for choosing the default.

When inspection cannot recover a signature or annotation, the corresponding
type has `kind="unknown"`. Check `snapshot.diagnostics` for an
[`LCL155891` warning](errors.md). A warning identifies the registration
by name and omits the exception and private data. A derived environment
can replace the registration without changing the original snapshot.
Overriding a member clears warnings for that member alone. A binding with
the same name as a class does not replace its type declaration.

## Declare a type and expose a name

Suppose the host supplies `prices`, a reference to an upstream task.
`prices.on(day)` returns another reference of the same type. The host can
describe that relationship by name without building a recursive Python object.

<!-- lclang-doc-exec -->
```python
from lclang.lang.types import (
    CallableSignature,
    MemberSpec,
    ParameterSpec,
    TypeDescriptor,
    TypeEnvironment,
)

environment = TypeEnvironment()
reference = TypeDescriptor("instance", name="TaskReference")
day = ParameterSpec("day", TypeDescriptor("named", name="date"))
on = CallableSignature((day,), reference)
environment.define_class(
    "TaskReference",
    members=(MemberSpec("on", TypeDescriptor("callable", signatures=(on,)), kind="method"),),
)
environment.define_variable("prices", reference)

snapshot = environment.freeze()
assert "TaskReference" not in snapshot.bindings
assert snapshot.bindings["prices"].type == reference
method = snapshot.declarations["TaskReference"].members[0]
assert method.name == "on"
assert method.type.signatures[0].return_type == reference
```

`define_class` records the class and its members. The explicit variable
declaration makes `prices` visible. If the host also exposes the class
itself, use `define_binding` with a `TypeBinding` of kind `class` and a
`TypeDescriptor` of kind `class`.

## Publish an enum value

`define_enum` and `define_namespace` register both a declaration and a
visible name. Two enums can both have a member called `SUCCESS`. Here
`TaskState.SUCCESS` describes one outcome. `StateGroup.SUCCESS` names
a group of outcomes. A function that expects a single state rejects
the group, even though both members have the same name.

Suppose older configurations pass the string `"Success"`. To flag those
calls as warnings during a migration, publish that value on the member
and pass `AnalysisOptions(strict_enums=False)` to the analyzer.

<!-- lclang-doc-exec -->
```python
from lclang.lang.analysis import AnalysisOptions, analyze_expression
from lclang.lang.types import (
    CallableSignature,
    MemberSpec,
    ParameterSpec,
    TypeDescriptor,
    TypeEnvironment,
)

environment = TypeEnvironment()
state = TypeDescriptor("enum", name="TaskState")
group = TypeDescriptor("enum", name="StateGroup")
environment.define_enum(
    "TaskState",
    members=(MemberSpec("SUCCESS", state, kind="enum_member"),),
)
environment.define_enum(
    "StateGroup",
    members=(MemberSpec("SUCCESS", group, kind="enum_member"),),
)
states = TypeDescriptor("generic", name="list", args=(state,))
environment.define_variable("required", TypeDescriptor("union", args=(state, group, states)))
accepts = CallableSignature([ParameterSpec("state", state)], TypeDescriptor("named", name="bool"))
environment.define_function("accepts", signatures=[accepts])

original = environment.freeze()
environment.define_member(
    "TaskState", MemberSpec("SUCCESS", state, kind="enum_member", public_value="Success")
)
snapshot = environment.freeze()
assert original.declarations["TaskState"].members[0].public_value is None
assert snapshot.declarations["TaskState"].members[0].type == state
assert snapshot.declarations["StateGroup"].members[0].type == group
assert snapshot.declarations["TaskState"].members[0].public_value == "Success"
assert snapshot.declarations["StateGroup"].members[0].public_value is None
assert snapshot.bindings["required"].type.args[2].args == (state,)
assert not analyze_expression("accepts(TaskState.SUCCESS)", environment=snapshot).diagnostics

strict = AnalysisOptions()
relaxed = AnalysisOptions(strict_enums=False)
for catalog, options, argument, severity in [
    (snapshot, strict, "StateGroup.SUCCESS", "error"),
    (snapshot, strict, '"Success"', "error"),
    (original, relaxed, '"Success"', "error"),
    (snapshot, relaxed, '"Success"', "warning"),
    (snapshot, relaxed, '"Other"', "error"),
]:
    result = analyze_expression(f"accepts({argument})", environment=catalog, options=options)
    issue, = result.diagnostics
    assert issue.code == "LCL152191" and issue.severity == severity
```

The three alternatives for `required` describe one task state, one state
group or a list of task states. Each member's type must name its own enum.
For example, supplying the `TaskState` member to `define_enum("StateGroup", ...)`
raises `LclValidationError` even though both enums use the name `SUCCESS`.

`define_member` replaces only `TaskState.SUCCESS` in the new snapshot.
The original snapshot still treats `"Success"` as an error in relaxed
mode. Publishing the value lets the analyzer recognize the exact string.
It also includes that value in exported metadata. A warning leaves the
runtime argument as a string, so migrate the call to `TaskState.SUCCESS`
before relying on enum behavior. To accept both a single state and a
group, [give each one its own overload](analysis.md#combine-task-dependencies).

## Build descriptors

`TypeDescriptor(kind, *, name=None, args=(), literals=(), signatures=())`
describes a type. Pass nested descriptors in `args` and overloads in
`signatures`.

| Kind | Meaning |
| --- | --- |
| `unknown` | The host lacks type information. |
| `none` | The value is `None`. Include this descriptor in a union for an optional value. |
| `named` | A type identified by name, such as `str` or `date`. |
| `instance`, `class` | An instance of a declared class or a class object. The latter includes `type[Status]` for an enum class. |
| `enum`, `namespace` | A reference to a named enum or namespace. As an annotation, `Status` expects an enum member. |
| `generic` | A type such as `list[str]`, with the name `list` and one type argument. |
| `union` | Alternatives supplied in `args`. |
| `literal` | Specific values supplied in `literals`. |
| `callable` | One or more call signatures. |
| `typevar`, `self` | A named type parameter or the receiving instance's type. |

`ParameterSpec(name, type, *, kind="positional_or_keyword", required=True, description="")`
records how a caller supplies an argument. The other kinds are
`positional_only`, `var_positional`, `keyword_only` and `var_keyword`.
Use `required=False` for an argument callers may omit. Variadic parameters
always allow zero arguments. The declaration stores no default value. A
required parameter can still accept `None` if its type includes `none`.

`CallableSignature(parameters, return_type, *, description="", return_description="")`
describes one way to call a function. Pass the alternatives in order to
`define_function(name, signatures=...)`. For a bound method, list the
arguments the caller supplies. Use the result type that LCL receives
after waiting for an asynchronous call.

## Read help from a Python docstring

When you register a Python function, the editor can show its docstring
alongside the call signature. For example, the label `x` in `x=234`
selects the parameter's help even if the configuration defines its own `x`.

<!-- lclang-doc-exec -->
```python
from lclang.config import analyze_config, parse_config_tolerant
from lclang.lang.types import TypeEnvironment


def func(value: int, *, x: int) -> int:
    """Add an offset to a reading.

    :param value: Original reading.
    :param x: Offset in degrees.
    :returns: Adjusted reading.
    """
    return value + x


types = TypeEnvironment()
types.define_function("func", func)
text = "x: 789\na: func(123, x=234)"
draft = parse_config_tolerant(text)
result = analyze_config(draft, environment=types.freeze())
cursor = draft.source.get_position_at(text.index("x="))
help_info = result.get_signature_at(cursor)
assert help_info and help_info.keyword_name == "x"
assert help_info.active_signature == 0
signature = help_info.signatures[0]
assert signature.description == "Add an offset to a reading."
assert signature.parameters[1].description == "Offset in degrees."
assert signature.return_description == "Adjusted reading."
```

The signature keeps the prose before the first top-level rST field.
Use `:param name:` or `:param type name:` for each parameter and
`:return:` or `:returns:` for the result. Indent continuation lines.
Types still come from annotations. The reader ignores unrelated fields
and unmatched names. It leaves missing descriptions empty. Each overload
can override individual descriptions from the implementation.

These descriptions appear in exported metadata. Review docstrings before
sharing a catalog. Pass explicit `signatures=` to bypass inspection.
Function name completions use the implementation's opening prose. A
nonempty `description=` overrides that text for the binding alone.

## Register declarations and bindings

| Operation | What it records |
| --- | --- |
| `define_type(declaration)` | A `TypeDeclaration(name, kind)` for a `class`, `enum` or `namespace`. Optional keywords are `members`, `type_parameters`, `description` and `span`. |
| `define_binding(binding)` | A `TypeBinding(name, type)`. Optional keywords are `kind`, `description`, `masked` and `span`. The default kind is `variable`. |
| `define_variable(name, annotation)`, `define_constant(name, annotation)` | A variable or constant with the supplied type descriptor. |
| `define_function(name, function=None, *, signatures=...)` | A visible function with one signature or several overloads. |
| `define_class(cls, *, members=...)` | A class declaration from its name or a trusted class. |
| `define_enum(name, enum_type=None, *, members=...)`, `define_namespace(name, namespace_type=None, *, members=...)` | A named declaration and its corresponding binding, optionally read from a trusted class. |
| `define_member(owner, member)` | A new member or a replacement for the member with that name. |
| `define_operator(owner, operator, signatures)` | An operator such as `&` and the signatures its owner supports. |

The variable, constant, function, class, enum and namespace helpers accept
an optional `description` keyword. To attach a source location, pass a
`SourceSpan` from `lclang.lang` to the corresponding record. The record
keeps the origin and range and drops the source text. Use plain strings
for source names and concrete `pathlib.Path` objects for file paths.

`MemberSpec(name, type, *, kind="attribute", description="", public_value=None, span=None)`
describes a member. Other kinds are `property`, `method`, `staticmethod`,
`classmethod`, `enum_member` and `operator`. Methods and operators need
callable descriptors. Reserve `public_value` for enum values the host
explicitly intends to disclose. Keep credentials and private data out of
descriptions, literal types and public values.

## Extend a snapshot

Build each environment in one writer. Share the frozen snapshot with
readers. An environment created with `base=...` can replace an inherited
binding or type by registering the same name once. A second local
registration of that name fails. To refine just one member and keep its
siblings, call `define_member`. Earlier snapshots keep the previous type.

Set `masked=True` on a `TypeBinding` to mark that exact name as sensitive.
The flag stays set when a derived environment replaces the binding.
The analyzer keeps the name and declaration location for navigation. It
uses an unknown type and an empty description for that host binding, so
queries cannot expose its literal values, signatures or private help text.
A local parameter with the same spelling has its own identity and type.

Use a dotted binding such as `service.port` when the host supplies that
exact name. If the host supplies the object `service`, describe `port` as a
member of its type. Registering both `service` and `service.port` as
bindings raises `LCL841221`.

Invalid declarations raise `LclValidationError` from `lclang.error`.
Check the [error code](errors.md) for a conflicting declaration
(`LCL881241`), an invalid type descriptor (`LCL881251`) or an invalid
signature (`LCL881271`).

## Export type metadata for an editor

Pass a frozen snapshot to `export_type_metadata()` to get a fresh dictionary
that you can send to an editor as JSON. The editor can look up a variable by
name, then follow its type to the corresponding declaration.

<!-- lclang-doc-exec -->
```python
import json

from lclang.lang.types import (
    MemberSpec,
    TypeBinding,
    TypeDescriptor,
    TypeEnvironment,
    export_type_metadata,
)

environment = TypeEnvironment()
task = TypeDescriptor("instance", name="Task")
environment.define_class("Task", members=[MemberSpec("parent", task)])
environment.define_variable("prices", task)
environment.define_binding(TypeBinding("token", TypeDescriptor("named", name="str"), masked=True))

metadata = export_type_metadata(environment.freeze())
catalog = json.loads(json.dumps(metadata, allow_nan=False))
assert catalog["schema_version"] == 1
assert list(catalog["bindings"]) == ["prices"]
reference = catalog["bindings"]["prices"]["type"]
assert reference == {"kind": "instance", "name": "Task"}
members = catalog["declarations"][reference["name"]]["members"]
assert members[0]["name"] == "parent"
assert members[0]["type"] == reference
```

The `parent` member points back to `Task` by name. Even for a recursive type,
the editor receives the member list only once. The masked `token` binding
never appears in the catalog.

Version 1 uses three top-level keys. `schema_version` is the integer `1`.
`declarations` and `bindings` are objects keyed by name in sorted order.
Arrays preserve the order in the snapshot.

| Record | Fields |
| --- | --- |
| Declaration | `kind`, `description`, `type_parameters` and `members` |
| Binding | `kind`, `description` and `type` |
| Member | `name`, `kind`, `description` and `type`. An enum member also has `value` if the host supplied a non-`None` `public_value`. |
| Type | `kind`, plus `name`, `args`, `literals` or `signatures` when applicable |
| Signature | `parameters`, `return_type`, `description` and `return_description` |
| Parameter | `name`, `kind`, `type`, `required` and `description` |

The export omits masked bindings and declarations that only those bindings
use. Independently declared types and types shared with a public binding
remain available. The editor receives no source text, paths or runtime
defaults. Treat names, descriptions, literal alternatives and published
enum values as public text or data. Keep credentials out of those fields.

## Publish a field picker

A picker for `tasks.nav.state` needs two things. The field rule identifies
the expected type. The type catalog lists the members of that enum. Generate
both documents from the same host definitions and ship them together.
Each version number describes a data format. It cannot tell you whether two
exports came from the same application revision.

<!-- lclang-doc-exec -->
```python
import json

from lclang.config import ConfigSchema, analyze_config, parse_config_tolerant
from lclang.lang.types import (
    MemberSpec,
    TypeBinding,
    TypeDescriptor,
    TypeEnvironment,
    export_type_metadata,
)


def label(prefix: str = "internal-prefix") -> str:
    return prefix


types = TypeEnvironment()
state = TypeDescriptor("enum", name="State")
draft = parse_config_tolerant("internal_name: 1", source_name="private.lclcfg")
location = draft.tokens[0].span
types.define_enum("State", members=[
    MemberSpec("READY", state, kind="enum_member", public_value="ready",
               description="The task can run.", span=location)
])
types.define_function("label", label)
types.define_class("Credential")
types.define_binding(TypeBinding(
    "token", TypeDescriptor("instance", name="Credential"), masked=True
))
snapshot = types.freeze()
schema = ConfigSchema()
schema.define_field("tasks.*.state", state)
schema.define_field("tasks.*.priority", int, allowed_values=(1, 2), default_display="1")

public_types = export_type_metadata(snapshot)
public_fields = schema.export_metadata()
type_json = json.dumps(public_types, allow_nan=False)
field_json = json.dumps(public_fields, allow_nan=False)
catalog, rules = json.loads(type_json), json.loads(field_json)
assert catalog["schema_version"] == rules["schema_version"] == 1
for hidden in ("token", "Credential", "internal-prefix", "private.lcl", "internal_name", '"span"'):
    assert hidden not in type_json + field_json

pattern = schema.get_field("tasks.nav.state").pattern
reference = rules["fields"][pattern]["type"]
assert reference == {"kind": "enum", "name": "State"}
member, = catalog["declarations"][reference["name"]]["members"]
assert member["type"] == reference
assert (member["name"], member["value"]) == ("READY", "ready")
assert member["description"] == "The task can run."
hints = rules["fields"]["tasks.*.priority"]
assert hints["allowed_values"] == [1, 2] and hints["default_display"] == "1"

def check(text):
    return analyze_config(text, environment=snapshot, schema=schema)


provided = check("tasks.nav.priority: 3")
assert not provided.diagnostics
assert any(s.qualified_name == "tasks.nav.priority" for s in provided.symbols)
missing = check("tasks.nav.state: State.READY")
assert not missing.diagnostics
assert any(s.qualified_name == "tasks.nav.state" for s in missing.symbols)
assert all(s.qualified_name != "tasks.nav.priority" for s in missing.symbols)

public_types["declarations"]["State"]["members"][0]["value"] = "changed"
public_fields["fields"]["tasks.*.priority"]["allowed_values"].clear()
assert json.dumps(export_type_metadata(snapshot), allow_nan=False) == type_json
assert json.dumps(schema.export_metadata(), allow_nan=False) == field_json
```

The server selects the matching pattern with
[`get_field()`](configuration.md#check-field-types-before-loading).
The picker can display `ready` and insert `State.READY`. Priority `3`
passes the integer check even though the picker offered only `1` and `2`.
Leaving priority out creates no definition.

Keep the `TypeSnapshot` and `ConfigSchema` on the Python side. Pass them
to `analyze_config()` and use [`get_signature_at()`](analysis.md) for the
call under the cursor. The receiver and arguments can change which
signature applies. The two JSON documents supply display data.

Review the output before publishing it. Masking the token also removes
`Credential` here because no public declaration needs it. Masking cannot
hide text that you separately put in a public description, field hint,
type name, literal or enum value.
