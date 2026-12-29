# LCL V1 language syntax

LCL V1 is lclang's versioned, expression-only configuration language. It borrows
familiar Python spellings while using its own lexer, custom immutable AST,
parser, canonical printer, and async interpreter. It never compiles through the
Python AST, `eval`, `exec`, or bytecode.

This guide describes the implemented expression language. The implemented
[`.lclcfg` format](configuration.md) adds colon definitions and source-ordered
`using` expansion around these expressions.

## Print an expression for reuse

Pass the result of `parse_expression()` to `to_source()` to get canonical LCL.
Parsing that text again preserves the meaning of the expression and the names
it reads. Printing it a second time gives the same text. Keep the original
source for diagnostics because spacing and source positions can change.

For example, `d[1,]` looks up the tuple `(1,)` and `d[1]` looks up the integer
`1`. The printer keeps the comma for a single index in a tuple and prints the
empty tuple as `d[()]`. It groups numeric receivers such as `(1).real` so the
lexer can recognize the attribute dot. A float literal that overflows prints
as `1e999`, which parses as positive infinity even when a host defines `inf`.

The printer keeps parentheses around conditional expressions in parameter
defaults, comprehension clauses, exception matchers and context managers.
In `f"{ {1 + 2} }"`, the space separates the field opener from the set
display. Without that separation, `{{` would print a literal brace. A debug
field uses the canonical spelling of its expression in the result.

## Source positions in editors

Use `SourceIndex` to translate between offsets in the original Python string,
LCL source positions and UTF-16 editor positions. Build a new index whenever
the text changes, even if an edit preserves the number of characters.

<!-- lclang-doc-exec -->
```python
from lclang.lang import SourceIndex, SourcePosition, Utf16Position

source = SourceIndex("A😀\r\n東京")
point = source.get_position_at(2)
assert point == SourcePosition(1, 3, 2)
assert source.get_offset_at(point) == 2
assert source.convert_to_utf16(point) == Utf16Position(0, 3)
assert source.convert_from_utf16(Utf16Position(1, 0)) == SourcePosition(2, 1, 4)
```

LCL counts lines and columns from one and code-point offsets from zero.
`Utf16Position(line, character)` counts both fields from zero. Each emoji
outside the Basic Multilingual Plane occupies one Python code point and two
UTF-16 code units. The end of a line sits before its newline. CRLF advances
two offsets and one line. A final newline starts an empty last line.

The index accepts the end of the text, including offset zero for an empty
document. It raises `LclValidationError` for out-of-range coordinates, a
position between CR and LF, or a position inside a UTF-16 surrogate pair.
The line, column and offset of a supplied `SourcePosition` must agree.

See [Apply an edit to the right revision](analysis.md#apply-an-edit-to-the-right-revision)
for both ends of a diagnostic, its opening delimiter and a completion.

## Editing unfinished expressions

Use `parse_expression_tolerant(text, *, origin=None, version=LCL_V1, revision="")`
when a user is still typing. The result describes a single revision of the
original document. It never evaluates an expression. For execution, parse
the finished text with `parse_expression()`.

<!-- lclang-doc-exec -->
```python
from lclang.lang import parse_expression_tolerant

text = 'dep.task("prices").require(TaskState.'
result = parse_expression_tolerant(text, revision="edit-7")
cursor = result.source.get_position_at(len(text))
context = result.get_context_at(cursor)
assert result.kind == "expression" and result.revision == "edit-7"
assert result.diagnostics and result.incomplete_nodes
assert context is not None and context.receiver_span is not None
receiver = context.receiver_span
assert text[receiver.start.offset:receiver.end.offset] == "TaskState"
assert context.member_prefix == "" and context.argument_index == 0
assert context.replacement_span.start == context.replacement_span.end == cursor
```

`TolerantParseResult.document` is a `SyntaxNode`. Its `kind`, `span`,
`children` and `expected` fields describe the structure and any missing input.
Complete nodes follow the strict tree's child order. An incomplete call can
still contain a valid callee and earlier arguments. The result keeps legal
`tokens`, `comments` and `newlines` separately. The source, tokens and syntax
tree contain caller input. Keep these out of public diagnostics.

Pass a `SourcePosition` from the result's `source` index to `get_context_at`.
The returned `SyntaxContext` identifies the selected node, its parents,
the receiver, call and callee ranges, the zero-based argument index, argument
ranges, keyword names and the range to replace. In `prices.req`, completion
replaces only `req`. Inside a comment the query returns `None`.
Invalid API arguments and inconsistent positions raise `LclValidationError`.
Syntax mistakes appear in `diagnostics`. Recovery has a fixed budget per
expression, so a deeply damaged suffix can appear as one error node.

If a call has an empty argument, as in `send(State.READY, , retry=1)`,
the editor can still use the complete member access `State.READY`.
The gap has zero width. A valid trailing comma does not create a gap.
If recovery loses track of a receiver, it leaves the member unresolved.
It never looks up `READY` as a local variable just because the names match.
This also applies to `State.$READY` and `State.@READY`. Fix the interrupted
access before navigating. Intact member chains in other arguments can
still resolve even after a missing keyword argument.
An invalid character before a keyword's `=` also leaves the label
unbound. The editor can still follow the expression on its right.

## Lexical structure

Source is Unicode text. Positions use one-based lines/columns and zero-based
Unicode code-point offsets. Spaces, tabs, form feeds, and physical newlines
separate tokens. Newlines are discarded before expression parsing, so a single
expression may span lines without backslashes. A `#` starts a comment through
the physical end of line, except inside a quoted literal or f-string field.

Identifiers follow Python's Unicode `str.isidentifier` rules. These lowercase
words are reserved: `and`, `or`, `not`, `if`, `else`, `for`, `in`, `is`, `true`,
`false`, `none`, `raise`, `try`, `except`, `finally`, `assert`, `with`, and
`as`. Python-compatible `True`, `False`, and `None` are also accepted.
Canonical printing uses `True`, `False`, and `None`.

`FRAME_PROXY` is a special constant used only as a complete named binding
value. It declares that binding as a scoped prefix rather than a real value.
Nested uses such as `[FRAME_PROXY]` are invalid. Prefix declarations are
optional when qualified descendants already infer the same proxy.

Names introduced at binding positions cannot begin with `__`. This applies to
record fields, function parameters, comprehension targets, exception aliases,
and context manager aliases. Ordinary references, attributes, and call
keywords are not binding positions. File-backed `.lclcfg` parsing additionally replaces
`__file__` and `__dir__` references with eager path string constants.

During Frame evaluation of a named Module/config definition, the root `lhs()`
function returns that definition name. Function values retain the definition in
which they were created, so arguments use the caller owner while the function
body uses its lexical owner. It is runtime definition context rather than
syntax or a standalone-expression magic token.

<!-- lcl-valid -->
```lcl
total # the expression continues after the ignored comment
```

Punctuation and fixed operators are:

```text
( ) [ ] { } , : . ?. ?? ->
+ - * ** / // % @ << >> & ^ | ~
< <= > >= == != =
```

Bare `=` is only record-field, parameter-default, or keyword-argument syntax.
It is not an assignment expression. `->` is one contiguous token; whitespace
may surround it but cannot split it. Canonical source places one space on each
side.

## Grammar

The following EBNF is explanatory. `expression` permits low-precedence forms;
`nonconditional` excludes an unparenthesized trailing conditional where the
surrounding grammar needs an unambiguous delimiter.

```text
expression       ::= control-form | function-form | raise-form | assert-form
                   | conditional
conditional      ::= coalesce ["if" coalesce "else" conditional]
coalesce         ::= or-expression ["??" coalesce]
or-expression    ::= and-expression {"or" and-expression}
and-expression   ::= not-expression {"and" not-expression}
not-expression   ::= "not" not-expression | comparison
comparison       ::= bit-or {comparison-op bit-or}
comparison-op    ::= "<" | "<=" | ">" | ">=" | "==" | "!="
                   | "in" | "not" "in" | "is" | "is" "not"
bit-or           ::= bit-xor {"|" bit-xor}
bit-xor          ::= bit-and {"^" bit-and}
bit-and          ::= shift {"&" shift}
shift            ::= sum {("<<" | ">>") sum}
sum              ::= product {("+" | "-") product}
product          ::= unary {("*" | "@" | "/" | "//" | "%") unary}
unary            ::= ("+" | "-" | "~") unary | power
power            ::= primary ["**" unary]
primary          ::= atom {attribute | safe-attribute | subscript | call}
record-display   ::= "{" record-field {"," record-field} [","] "}"
record-field     ::= name "=" expression
```

A top-level comma constructs a tuple. Parentheses group an expression or make
the tuple boundary explicit.

## Operator precedence

From tightest to loosest:

| Level | Syntax | Associativity / behaviour |
|---|---|---|
| Primary | `.`, `?.`, `[]`, `()` | left chained |
| Power | `**` | right associative |
| Unary | `+x`, `-x`, `~x` | power binds inside unary |
| Product | `*`, `@`, `/`, `//`, `%` | left associative |
| Sum | `+`, `-` | left associative |
| Shift | `<<`, `>>` | left associative |
| Bitwise AND/XOR/OR | `&`, `^`, `|` | three separate levels |
| Comparison | `< <= > >= == != in not in is is not` | chained, short-circuit |
| Boolean NOT | `not` | recursive prefix |
| Boolean AND/OR | `and`, then `or` | short-circuit, value preserving |
| Null coalescing | `??` | right associative, checks exactly `None` |
| Conditional | `yes if condition else no` | right associative |
| Forms | `->`, `raise`, `assert`, `try`, `with` | complete-expression forms |

<!-- lcl-valid -->
```lcl
-2 ** 2 + 3 * 4 << 1
```

<!-- lcl-valid -->
```lcl
lower <= value < upper and enabled
```

<!-- lcl-valid -->
```lcl
cached ?? load() ?? fallback
```

<!-- lcl-valid -->
```lcl
primary if ready else backup if available else none
```

`and` and `or` return operand values, not forced booleans. `not` returns a
boolean. Comparisons evaluate the shared middle operand once. `??` evaluates
its right side only when its left value is exactly `None`; false, zero, and
empty collections do not trigger fallback.

## Literals

### Numbers and constants

Integers support decimal, binary (`0b`), octal (`0o`), hexadecimal (`0x`), and
valid underscore separators. Decimal floats support fractional and exponent
forms. Complex numbers are not part of V1.

<!-- lcl-valid -->
```lcl
0b1010 + 0o12 + 0xA + 1_000 + 6.25e-2
```

<!-- lcl-valid -->
```lcl
[true, false, none, True, False, None]
```

### Text, bytes, and raw literals

Single, double, and triple quotes are supported. Prefixes are case-insensitive:
`r` makes raw text, `b` makes bytes, and `br`/`rb` make raw bytes. Ordinary text
escapes include common single-character escapes, octal, `\xhh`, `\uhhhh`,
`\Uhhhhhhhh`, and named Unicode escapes. Bytes reject Unicode escapes and
non-ASCII source characters. Physical newlines require triple quotes.

Adjacent literals of the same kind concatenate during parsing. Text and bytes
cannot be mixed.

<!-- lcl-valid -->
```lcl
"hello, " "world" + r"\literal"
```

<!-- lcl-valid -->
```lcl
b"header" b"\x00"
```

### Formatted strings

`f`, `fr`, and `rf` prefixes work with every text quote style. Use `{{` and
`}}` for literal braces. A field contains a non-empty LCL expression, optional
debug `=`, optional `!s`/`!r`/`!a`, and optional format spec. Format specs may
contain nested fields. Backslashes and comments are forbidden inside field
expression source.

<!-- lcl-valid -->
```lcl
f"user={user.name!r:>12} count={len(items)}"
```

## Primaries and calls

Ordinary attribute access uses the host object's `getattr` protocol. Safe
attribute `?.` returns `None` only when its receiver is exactly `None`; it does
not suppress a missing attribute or descriptor failure.

Record fields use the same ordinary attribute path. `{name="Ada"}.name`
therefore returns `"Ada"`; a missing field fails normally, including after
`?.` on a non-null record.

When a Frame contains qualified flat bindings, dotted access traverses lazy
Frame proxies. `A.B.C.x` requests that complete key through the current Frame
hierarchy. Safe access through an existing proxy returns `None` for a missing
descendant, so `A?.B?.C?.x ?? default` is valid. A wholly unknown root `A`
still raises `LclNameError`.

Subscriptions accept one index, a tuple of indices, or a slice. Calls evaluate
the callable first and arguments left-to-right. `*` expands sync/async iterables;
`**` requires a mapping with string keys. Positional arguments must precede
explicit keyword or keyword-unpack arguments. Explicit keyword names cannot
repeat.

<!-- lcl-valid -->
```lcl
user?.profile?.display_name ?? "anonymous"
```

<!-- lcl-valid -->
```lcl
matrix[1, 2] + items[1:8:2][0]
```

<!-- lcl-valid -->
```lcl
render(document, *sections, theme="dark", **options)
```

Every resolver result, operation result, call result, context result, and
container child is automatically awaited when it is awaitable. There is no
explicit `await` keyword in LCL.

## Collections and comprehensions

Displays use Python-like delimiters:

- `()` is the empty tuple; `(value,)` is a one-item tuple; `(value)` groups.
- `[]` is a list; `{}` is an empty dictionary; `{value}` is a set.
- `{name=value}` is a non-empty immutable record with named attributes.
- `*iterable` unpacks in tuple/list/set displays.
- `**mapping` unpacks in dictionary displays.
- Mixing set and dictionary entries is a syntax error.

<!-- lcl-valid -->
```lcl
("only",)
```

<!-- lcl-valid -->
```lcl
[0, *prefix, value, *suffix]
```

<!-- lcl-valid -->
```lcl
{**defaults, "enabled": true, **overrides}
```

<!-- lcl-valid -->
```lcl
{host=service.host, port=service.port, secure=true}.port
```

Record fields evaluate eagerly from left to right and every child result is
automatically awaited. Names must be ordinary non-reserved identifiers, cannot
start with `__`, and cannot repeat. A trailing comma is accepted. Records are
shallowly immutable: their fields cannot change, but a retained list or other
mutable host value is not copied or frozen. Record syntax has no empty form,
unpacking, or comprehension, and cannot mix with dictionary or set entries.

Generator, list, set, and dictionary comprehensions support repeated `for` and
`if` clauses. Each target is one identifier; destructuring targets are outside
V1. PEP 798-style `*` heads work for list/set comprehensions and `**` heads for
dictionary comprehensions.

<!-- lcl-valid -->
```lcl
[value * 2 for value in values if value > 0]
```

<!-- lcl-valid -->
```lcl
(pair for left in lefts for pair in combine(left) if pair)
```

<!-- lcl-valid -->
```lcl
{**mapping for mapping in mappings}
```

The first iterable of a materialized comprehension evaluates eagerly; later
iterables, filters, and output are conditional. Generator dependencies are
deferred until iteration. Targets bind only after their iterable and remain in
scope for later clauses and the head.

## Function and control forms

All forms are expressions and return values (or raise). They can appear as a
definition value, collection child, call argument, or parenthesized subexpression.

### Functions

```text
function-form ::= name "->" expression
                | "(" [parameter {"," parameter} [","]] ")"
                  "->" expression
parameter     ::= name ["=" nonconditional]
                | "*" name
                | name ["=" nonconditional]   # after *name: keyword-only
                | "**" name
```

Defaults evaluate once when the function value is created. The body uses the
defining lexical resolver and captures the same lexical `lhs()` owner. Calls are async and argument binding supports
positional, defaulted, variadic positional, keyword-only-after-`*name`, and
variadic keyword parameters. A task cannot call the same LCL function again
before its current call returns. A child task created during that call can
invoke the function independently, even while the parent is still running.
The bare-name spelling is limited to one required positional parameter. Canonical
printing always emits parenthesized signatures, and applying a function form
requires grouping, as in `((value) -> value)(1)`.

<!-- lcl-valid -->
```lcl
(value, scale=2, *extras, clamp=true, **options) -> value * scale
```

### Deliberate failures and assertions

`raise(value)` raises a source-aware `LclEvaluationError` for an ordinary value
and keeps an ordinary native exception as its cause. Existing LCL errors and
control signals propagate unchanged. `assert(condition)` returns the truthy
condition value.
`assert(condition, message)` evaluates the message only on a falsey condition,
then raises `LclEvaluationError`.

<!-- lcl-valid -->
```lcl
raise("configuration is incomplete")
```

<!-- lcl-valid -->
```lcl
assert(port > 0, f"invalid port: {port}")
```

### Try expressions

```text
try-form ::= "try" ":" expression
             {"except" [nonconditional ["as" name]] ":" expression}
             ["finally" ":" expression]
```

At least one `except` or `finally` is required. Handlers run in source order
for ordinary failures. A bare handler must come last. Typed handlers use
`isinstance` against the public error and its cause chain. An `as` binding
exists only in its handler.

Cancellation, process exit, interruption and iterator termination bypass every
handler, including typed handlers. A group containing any of these signals
propagates intact. Python converts a lone `StopIteration` escaping a coroutine
to `RuntimeError` before LCL can dispatch it. That ordinary error retains the
original signal as its cause.

`finally` always runs. If cleanup fails after success, its failure replaces the
result. If an ordinary failure in the body or handler is followed by another
in cleanup, an `LclErrorGroup` with code `LCL136963` retains them in that order.
If a control signal is pending, it continues to propagate with the cleanup
failure in its cause chain.

<!-- lcl-valid -->
```lcl
try: load() except LclNameError as error: fallback except: none finally: audit()
```

### With expressions

```text
with-form ::= "with" with-item {"," with-item} ":" expression
with-item ::= nonconditional ["as" name]
```

Managers enter left to right and exit in reverse order. Before entering
each manager, the evaluator checks that both methods are callable. It
prefers a complete asynchronous pair and otherwise checks the synchronous
pair. Both protocols can return awaitables. If the next manager cannot
enter, the evaluator still exits every manager it has already entered.

Earlier `as` bindings are visible to later manager expressions and the
body. A truthy exit result suppresses the active failure and makes the
expression return `None`. If testing that result for truth raises an
ordinary exception, the error group retains both the original failure and
the exit failure. A successful body never needs this truth test.

<!-- lcl-valid -->
```lcl
with open_resource() as resource, transaction(resource) as tx: tx.use(resource)
```

## Composite examples

These examples combine multiple grammar families and are parser-checked as a
separate composite-complex acceptance set.

<!-- lcl-composite -->
```lcl
(items, *extras, limit=10, **options) -> [*items, *extras][:limit]
```

<!-- lcl-composite -->
```lcl
try: assert(value > 0, "positive required") except LclEvaluationError as error: fallback(error) finally: audit()
```

<!-- lcl-composite -->
```lcl
with source() as rows, transaction() as tx: tx.write([transform(row) for row in rows if row?.enabled ?? false])
```

## Evaluation semantics

Evaluation is async-first and left-to-right except documented short circuits,
conditional branches, lazy generators/functions, and cleanup unwinding. Host
protocols provide arithmetic, comparison, attributes, indexing, calls,
iteration, formatting, and context management. Ordinary host `Exception`
failures are wrapped once as source-aware `LclEvaluationError`; existing LCL
errors pass through.

`NEED_OVERRIDE` and `RUNTIME_OVERRIDE` are reserved complete-expression
declaration markers. They cannot occur inside a collection, call, function
body, or other composite expression. Both fail lazily when requested without
a value. Their replacement and host-input rules are defined in the
[runtime reference](runtime.md#frame-caching-and-concurrency).

Failures render complete multiline English diagnostics with original source,
definition and function frames, and already-read value snapshots. Rendering
does not evaluate additional names. Exceptions retain their types, stable
codes, original causes, and Python tracebacks. See
[errors and inspection](../tutorials/07-errors-and-inspection.md).

Runtime Frames add lazy per-name success/failure caching, one owner task per
name, cycle detection, waiter cancellation isolation, task-local resource
limits, explicit atomic recalculation, dependency snapshots, and deterministic
close. Recalculation never invalidates dependants. LCL is trusted configuration,
not a security sandbox: host values and callables may have ordinary Python side
effects or blocking behaviour.

## Rainy cases and exceptions

The marked examples below are deliberately malformed and are continuously
checked to raise `LclSyntaxError` with a source span.

<!-- lcl-invalid -->
```lcl
1 +
```

<!-- lcl-invalid -->
```lcl
[1, 2
```

<!-- lcl-invalid -->
```lcl
{"set", "key": 2}
```

<!-- lcl-invalid -->
```lcl
{a=1, a=2}
```

<!-- lcl-invalid -->
```lcl
{a=1, "b": 2}
```

<!-- lcl-invalid -->
```lcl
[**mapping]
```

<!-- lcl-invalid -->
```lcl
call(option=1, 2)
```

<!-- lcl-invalid -->
```lcl
(x=1, y) -> x + y
```

<!-- lcl-invalid -->
```lcl
(x, x) -> x
```

<!-- lcl-invalid -->
```lcl
raise "boom"
```

<!-- lcl-invalid -->
```lcl
assert(true
```

<!-- lcl-invalid -->
```lcl
try: value
```

<!-- lcl-invalid -->
```lcl
try: value except: 0 except Error: 1
```

<!-- lcl-invalid -->
```lcl
with manager as: value
```

<!-- lcl-invalid -->
```lcl
f"{}"
```

<!-- lcl-invalid -->
```lcl
"text" b"bytes"
```

Runtime rainy cases use structured public exceptions:

| Situation | Exception / behaviour |
|---|---|
| Unknown resolver name | `LclNameError` with requesting span |
| Unsupported host operation/protocol failure | wrapped `LclEvaluationError` with cause |
| `raise` or failed `assert` | source-aware `LclEvaluationError` |
| Frame dependency cycle | `LclCircularDependencyError` with ordered path |
| Evaluation budget exceeded | `LclEvaluationError` at offending AST span |
| Request after close begins | `LclClosedFrameError` |
| Direct cancellation/BaseException | propagates unwrapped after required cleanup |
| Missing ordinary attribute after `?.` on non-None | normal failure; not suppressed |
| Duplicate `**` keyword at runtime | `LclEvaluationError` with the duplicate-keyword code |

## Unsupported Python syntax

V1 deliberately excludes statements and Python compilation semantics:

- assignment statements, annotated assignment, `:=`, and augmented assignment;
- the Python `lambda` keyword, `async def`, explicit `await`, `yield`, and `yield from`;
- `import`, `from`, `class`, `match`, loops, statement `if`, and statement `try`;
- list/set/dict target destructuring and direct same-function re-entry;
- complex literals, template strings, and bytes f-strings;
- arbitrary code loading, Python AST injection, and implicit module access.

Use LCL's `(...) -> expression`, eta-expanded fixed-point combinators when
recursion is genuinely useful, expression-form `try`/`with`, host-provided
reviewed Presets, and explicit application APIs instead.

See [errors and diagnostic codes](errors.md) for exception fields, specific
codes, cause chains, and executable troubleshooting examples. Ordinary library
validation uses `LclValidationError`; native callback and operation failures
retain their original exception in `__cause__`.

The [exception guide](exceptions.md) describes each failure family, grouped
execution and cleanup failures, actual diagnostic output, and application
handling with `except*` and native control signals.
