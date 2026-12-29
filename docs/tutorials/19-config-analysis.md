# Check a task before running it

Static analysis requires a checkout newer than the 1.1.4 release. Both
can report version `1.1.4`. [Check the imports and install the matching revision](../installation.md#check-for-the-analysis-apis)
or [read the 1.1.4 documentation](https://github.com/gokurakujoudo/lclang/tree/1.1.4/docs).

A scheduler needs an integer priority. Someone has pasted `"3000"` into a task.
The quotes make this valid LCL, so parsing alone cannot catch the mistake.
We'll teach the editor the field rule, finish a dependency and run the saved
file. The host keeps a record of every business call along the way.

## Find the value that needs editing

<!-- lclang-doc-exec -->
```python
from lclang.config import ConfigSchema, analyze_config

text = 'tasks.nav.priority: "3000"'
assert not analyze_config(text).diagnostics

schema = ConfigSchema()
schema.define_field("tasks.*.priority", int)
field = schema.get_field("tasks.nav.priority")
assert field is not None and field.type.name == "int"

issue, = analyze_config(text, schema=schema).diagnostics
assert issue.code == "LCL341191"
assert (issue.expected_type, issue.actual_type) == ("int", "str")
assert issue.span is not None
assert text[issue.span.start.offset:issue.span.end.offset] == '"3000"'
```

The `*` matches one segment, here `nav`. Highlight just the quoted value.
Removing the quotes gives the scheduler an integer. A spelling such as
`tasks.nav.priorty` misses the rule entirely, so the host should also
check its list of required fields.

## Finish a dependency and run the saved file

<!-- lclang-doc-case: review-task-before-running -->

Save these two files beside the Python script. In `draft.lclcfg` the cursor
sits just after `TaskState.`. The next line starts a separate field.

<!-- lclang-doc-file: draft.lclcfg -->
```lclcfg
prices: dep.task("publish_prices")
tasks.nav.depends: prices.require(TaskState.
tasks.nav.priority: "3000"
```

In `tasks.lclcfg` the author chose `SUCCESS`, closed the call and removed the
quotes from the priority.

<!-- lclang-doc-file: tasks.lclcfg -->
```lclcfg
prices: dep.task("publish_prices")
tasks.nav.depends: prices.require(TaskState.SUCCESS)
tasks.nav.priority: 3000
```

The example host records a dependency as a pair. The type catalog describes
the methods available to the author. Only the Frame receives a live service.

<!-- lclang-doc-exec -->
```python
import asyncio
from enum import StrEnum
from pathlib import Path

from lclang.config import ConfigSchema, analyze_config, load_config, parse_config_tolerant
from lclang.error import LclClosedFrameError
from lclang.lang.types import TypeEnvironment

calls = []


class TaskState(StrEnum):
    SUCCESS = "Success"
    FAILURE = "Failure"


class TaskReference:
    def __init__(self, name: str):
        self.name = name

    def require(self, state: TaskState) -> tuple[str, TaskState]:
        calls.append("require")
        return self.name, state


class Dependencies:
    def task(self, name: str) -> TaskReference:
        calls.append("task")
        return TaskReference(name)


types = TypeEnvironment()
types.define_enum("TaskState", TaskState)
types.define_class(TaskReference)
types.define_namespace("dep", Dependencies)
snapshot = types.freeze()
assert not snapshot.diagnostics
schema = ConfigSchema()
schema.define_field("tasks.*.priority", int)
schema.define_field("tasks.*.depends", tuple[str, TaskState])


def review(filename, revision):
    text = Path(filename).read_text(encoding="utf-8")
    draft = parse_config_tolerant(text, source_name=filename, revision=revision)
    result = analyze_config(draft, environment=snapshot, schema=schema)
    return draft.source, result


source, draft = review("draft.lclcfg", "1")
cursor = source.get_position_at(source.text.index("TaskState.") + len("TaskState."))
assert {item.label for item in draft.get_completions_at(cursor)} == {"SUCCESS", "FAILURE"}
mismatch, = [item for item in draft.diagnostics if item.code == "LCL341191"]
assert mismatch.span is not None and mismatch.span.start.line == 3
assert source.text[mismatch.span.start.offset:mismatch.span.end.offset] == '"3000"'

saved, checked = review("tasks.lclcfg", "2")
assert not checked.diagnostics
priority = checked.get_type_at(saved.get_position_at(saved.text.index("3000")))
assert priority is not None and priority.name == "int"
assert calls == []


async def run():
    config = await load_config("tasks.lclcfg")
    async with config.to_frame(preset={"dep": Dependencies(), "TaskState": TaskState}) as frame:
        assert await frame.get("tasks.nav.priority") == 3000
        assert calls == []
        name, state = await frame.get("tasks.nav.depends")
        assert name == "publish_prices" and state is TaskState.SUCCESS
        assert calls == ["task", "require"]
    try:
        await frame.get("tasks.nav.priority")
    except LclClosedFrameError:
        pass
    else:
        raise AssertionError("The Frame should have closed on exit")


asyncio.run(run())
```
<!-- /lclang-doc-case -->

Both reviews used the same frozen declarations. The unfinished call still
had a known receiver, so the editor could offer the two enum members and
report the priority error on line 3. The second review used fresh positions.

Load only the reviewed, trusted revision. In a live editor, save it and
ensure the file hasn't changed before loading. Reading the priority needs
neither service method. Reading `depends` first resolves `prices` and then
calls `require`. Leaving the context closes the Frame.

## Check what the analyzer could establish

An empty diagnostic list alone cannot tell you whether a field had a
usable rule. A host can deliberately leave a type open, omit a rule or
fail to supply an imported document.

<!-- lclang-doc-case: review-coverage -->

<!-- lclang-doc-file: limits.lclcfg -->
```lclcfg
import? f"{__dir__}/rules.lclcfg" as rules
note: None
tasks.nav.priority: 10000
```

<!-- lclang-doc-exec -->
```python
from pathlib import Path

from lclang.config import ConfigSchema, ConfigSources, analyze_config, parse_config_tolerant
from lclang.lang.stdlib import get_standard_types
from lclang.lang.types import TypeDescriptor, TypeEnvironment
from lclang.utils.calendar import BDCalendar

schema = ConfigSchema()
schema.define_field("note", TypeDescriptor("unknown"))
schema.define_field("tasks.*.priority", int)
assert schema.get_field("note").type.kind == "unknown"
assert schema.get_field("tasks.nav.timeout") is None

types = TypeEnvironment(base=get_standard_types())
types.define_variable("schedule", BDCalendar)
types.define_variable("memo", TypeDescriptor("unknown"))
snapshot = types.freeze()
assert not snapshot.diagnostics
assert "prev_bd" in {m.name for m in snapshot.declarations["BDCalendar"].members}

text = Path("limits.lclcfg").read_text(encoding="utf-8")
syntax = parse_config_tolerant(text, source_path="limits.lclcfg", revision="3")
result = analyze_config(syntax, environment=snapshot, schema=schema, sources=ConfigSources())
edge, = result.imports
assert edge.status == "unresolved" and edge.optional
position = syntax.source.get_position_at
assert result.get_type_at(position(text.index("note:") + 4)) is None
assert result.get_type_at(position(text.index("None"))).kind == "none"
assert result.get_type_at(position(text.index("10000"))).name == "int"
assert all(d.code != "LCL341191" for d in result.diagnostics)
example = parse_config_tolerant("note: memo")
check = analyze_config(example, environment=snapshot, schema=schema)
assert check.get_type_at(example.source.get_position_at(6)).kind == "unknown"


def accepts_priority(value):
    return type(value) is int and 0 <= value <= 9999


assert accepts_priority(3000)
assert not accepts_priority(10000)
```
<!-- /lclang-doc-case -->

Python `None` at the colon means the query found no expression there.
`unknown` leaves the expected type open. A query on `memo` finds an
expression whose type is still unknown. The LCL value `None` has its own
type, `none`. The optional file remains unresolved until the host supplies
its text or confirms it is missing. The analyzer never opens it.

The last assertion illustrates this scheduler's range rule with a literal.
In an application, validate the actual priority before dispatching the task.
An integer type alone admits `10000`. For a calendar field, check the
[standard declarations](../reference/utilities.md) and any diagnostics on
the [host snapshot](../reference/host-types.md) before trusting a call hint.

See [field rules and files](../reference/configuration.md#check-field-types-before-loading)
and [cursor queries](../reference/analysis.md) for the full contracts.

[Previous: Application logging](18-application-logging.md) | [Return to the series introduction](README.md)
