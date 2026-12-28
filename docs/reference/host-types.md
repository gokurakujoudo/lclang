# Host type declarations

Use `lclang.lang.types` to describe the names your application supplies to
LCL. You can declare that `as_of_date` is a date before anyone selects a
business day. The declaration needs no date value, running task or Frame.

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

Registration takes explicit descriptors and leaves any runtime preset
untouched. Pass the actual values under the same names
when you [create a Frame](runtime.md#preferred-definitions-and-canonical-hierarchy).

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

`define_enum` and `define_namespace` register both a declaration and a
visible name. Members belong to the declaration, so two enums can both
have a member called `SUCCESS`.

<!-- lclang-doc-exec -->
```python
from lclang.lang.types import MemberSpec, TypeDescriptor, TypeEnvironment

environment = TypeEnvironment()
state = TypeDescriptor("enum", name="TaskState")
group = TypeDescriptor("enum", name="StateGroup")
environment.define_enum(
    "TaskState",
    members=(MemberSpec("SUCCESS", state, kind="enum_member", public_value="Success"),),
)
environment.define_enum(
    "StateGroup",
    members=(MemberSpec("SUCCESS", group, kind="enum_member", public_value="SuccessGroup"),),
)
states = TypeDescriptor("generic", name="list", args=(state,))
environment.define_variable("required", TypeDescriptor("union", args=(state, group, states)))

snapshot = environment.freeze()
assert snapshot.declarations["TaskState"].members[0].type == state
assert snapshot.declarations["StateGroup"].members[0].type == group
assert snapshot.bindings["required"].type.args[2].args == (state,)
```

The three alternatives for `required` describe one task state, one state
group or a list of task states. Each member's type must name its own enum.
For example, supplying the `TaskState` member to `define_enum("StateGroup", ...)`
raises `LclValidationError` even though both enums use the name `SUCCESS`.

## Build descriptors

`TypeDescriptor(kind, *, name=None, args=(), literals=(), signatures=())`
describes a type. Pass nested descriptors in `args` and overloads in
`signatures`.

| Kind | Meaning |
| --- | --- |
| `unknown` | The host lacks type information. |
| `none` | The value is `None`. Include this descriptor in a union for an optional value. |
| `named` | A type identified by name, such as `str` or `date`. |
| `instance`, `class` | An instance of a declared class or the class itself. |
| `enum`, `namespace` | A reference to a named enum or namespace. |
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

## Register declarations and bindings

| Operation | What it records |
| --- | --- |
| `define_type(declaration)` | A `TypeDeclaration(name, kind)` for a `class`, `enum` or `namespace`. Optional keywords are `members`, `type_parameters`, `description` and `span`. |
| `define_binding(binding)` | A `TypeBinding(name, type)`. Optional keywords are `kind`, `description`, `masked` and `span`. The default kind is `variable`. |
| `define_variable(name, annotation)`, `define_constant(name, annotation)` | A variable or constant with the supplied type descriptor. |
| `define_function(name, signatures=...)` | A visible function with one signature or several overloads. |
| `define_class(cls, members=...)` | A class declaration identified by its name. |
| `define_enum(name, members=...)`, `define_namespace(name, members=...)` | A named declaration and its corresponding binding. |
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
Other names keep their own flags.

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
