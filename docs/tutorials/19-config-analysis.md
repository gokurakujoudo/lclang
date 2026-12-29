# Check a task before running it

Static analysis requires a checkout newer than the 1.1.4 release. Both
can report version `1.1.4`. [Check the imports and install the matching revision](../installation.md#check-for-the-analysis-apis)
or [read the 1.1.4 documentation](https://github.com/gokurakujoudo/lclang/tree/1.1.4/docs).

A scheduler needs an integer priority. Someone has pasted `"3000"` into a task.
The quotes make this valid LCL, so parsing alone cannot catch the mistake.
We'll teach the editor the field rule, finish a dependency and run the version
we reviewed. The host keeps a record of every business call along the way.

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

Save both files in one directory and run the Python example from there.
In `draft.lclcfg` the cursor sits just after `TaskState.`. The next line
starts a separate field.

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

from lclang.config import (
    ConfigSchema,
    ResolvedConfigSource,
    analyze_config,
    load_config,
    parse_config_tolerant,
)
from lclang.error import LclClosedFrameError, LclConfigUsingError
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
    draft = parse_config_tolerant(text, source_path=filename, revision=revision)
    result = analyze_config(draft, environment=snapshot, schema=schema)
    return draft.source, result


source, draft = review("draft.lclcfg", "1")
cursor = source.get_position_at(source.text.index("TaskState.") + len("TaskState."))
assert {item.label for item in draft.get_completions_at(cursor)} == {"SUCCESS", "FAILURE"}
mismatch, = [item for item in draft.diagnostics if item.code == "LCL341191"]
assert mismatch.span is not None and mismatch.span.start.line == 3
assert source.text[mismatch.span.start.offset:mismatch.span.end.offset] == '"3000"'

saved, checked = review("tasks.lclcfg", "2")
if checked.diagnostics:
    raise ValueError(checked.diagnostics)
task = checked.documents[0].syntax
assert draft.documents[0].syntax.revision != task.revision
priority = checked.get_type_at(saved.get_position_at(saved.text.index("3000")))
assert priority is not None and priority.name == "int"
assert calls == []


class SavedTask:
    async def resolve(self, path, *, importer):
        if path != task.origin.path:
            raise LclConfigUsingError("Review this target first", code="review.required")
        return ResolvedConfigSource(f"{path}@{task.revision}", path.name, path, saved.text)


async def run():
    config = await load_config(task.origin.path, resolver=SavedTask())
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
report the priority error on line 3. A position alone carries no revision.
When revision 2 replaces revision 1, discard the old cursor and compute the
priority position in the new text.

`SavedTask` returns the string the editor checked, even if someone saves a
new version before the load. Only `depends` calls the service. It first
resolves `prices` and then calls `require`. After the context closes the
Frame, even the previously cached priority raises `LclClosedFrameError`.

## Keep the reviewed versions of imported files

When a task depends on other files, keep the text of each document that
the analyzer actually saw. A dynamic target needs two decisions. The host
selects a file for review, and the resolver checks which file the loader
requests at run time. The example keeps those decisions separate.

<!-- lclang-doc-case: run-reviewed-revisions -->

Save the three files in one directory and run the Python example from
there. The script works on temporary copies so you can reuse the inputs.

<!-- lclang-doc-file: schedule.lclcfg -->
```lclcfg
import f"{__dir__}/defaults.lclcfg" as defaults
profile: "live"
using f"{__dir__}/{profile}.lclcfg"
tasks.nav.priority: defaults.base + increment
```

<!-- lclang-doc-file: defaults.lclcfg -->
```lclcfg
base: 2900
```

<!-- lclang-doc-file: live.lclcfg -->
```lclcfg
increment: 100
```

<!-- lclang-doc-exec -->
```python
import asyncio
from pathlib import Path
from shutil import copyfile
from tempfile import TemporaryDirectory

from lclang.config import ConfigSources, ResolvedConfigSource, analyze_config, load_config
from lclang.error import LclConfigUsingError


class ReviewedInputs:
    def __init__(self, documents):
        self.files = {}
        for document in documents:
            syntax = document.syntax
            path = syntax.origin.path
            self.files[path] = ResolvedConfigSource(
                f"{path}@{syntax.revision}", path.name, path, syntax.source.text
            )

    async def resolve(self, path, *, importer):
        if path not in self.files:
            raise LclConfigUsingError("Review this target first", code="review.required")
        return self.files[path]


def review(folder):
    root = folder / "schedule.lclcfg"
    text = root.read_text(encoding="utf-8")
    sources = ConfigSources()
    for name, revision in [("defaults.lclcfg", "base-3"), ("live.lclcfg", "live-5")]:
        child = folder / name
        sources.define_source(child, child.read_text(encoding="utf-8"), revision=revision)

    def analyze():
        return analyze_config(text, source_path=root, revision="schedule-2", sources=sources)

    fixed, dynamic = analyze().imports
    assert fixed.status == "resolved" and dynamic.status == "unresolved"
    sources.map_target(dynamic.site, folder / "live.lclcfg")
    checked = analyze()
    if checked.diagnostics:
        raise ValueError(checked.diagnostics)
    assert [d.syntax.revision for d in checked.documents] == ["schedule-2", "base-3", "live-5"]
    return ReviewedInputs(checked.documents)


async def run(root, reviewed):
    config = await load_config(root, resolver=reviewed)
    async with config.to_frame() as frame:
        assert await frame.get("tasks.nav.priority") == 3000

    try:
        await load_config(root, resolver=reviewed, overrides={"profile": "other"})
    except LclConfigUsingError as error:
        assert error.code == "review.required"
    else:
        raise AssertionError("An unseen profile requires a new review")


with TemporaryDirectory() as directory:
    folder = Path(directory).resolve()
    for name in ("schedule.lclcfg", "defaults.lclcfg", "live.lclcfg"):
        copyfile(name, folder / name)
    reviewed = review(folder)
    root = folder / "schedule.lclcfg"
    root.write_text("", encoding="utf-8")
    (folder / "defaults.lclcfg").write_text("", encoding="utf-8")
    asyncio.run(run(root, reviewed))
```
<!-- /lclang-doc-case -->

After review, the script empties the temporary copies of `schedule.lclcfg`
and `defaults.lclcfg`. It leaves the copy of `live.lclcfg` intact.
The resolver still has the reviewed root, the base of 2900 and the increment
of 100, so the priority is 3000. When the example finishes, Python removes
the temporary directory. Your three original files stay unchanged.

The override requests `other.lclcfg`. The resolver refuses that path without
opening it. To accept the change, review the new selection and build a
fresh resolver. This example allows any path in the reviewed set. If two
reviewed targets must never be interchanged, check the permitted routes too.

The snapshot fixes what the loader reads. It cannot make a host callback
safe or keep its result from changing. Run only trusted configurations.

## Check what the analyzer could establish

An empty diagnostic list alone cannot tell you whether a field had a
usable rule. A host can deliberately leave a type open, omit a rule or
fail to supply an imported document.

Save `limits.lclcfg` in the directory where you run this example.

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
