# Changelog

## Unreleased

### Documentation and examples

- Each registered error now has a direct link. The catalog includes
  corrected triggers and recovery instructions, including all four flags
  that can produce `LCL414141`.
- The development guide gives a working static preview command and the
  current test path. The documentation suite reads ordinary examples and
  file-backed cases with one Markdown reader.

### Frame and command diagnostics

- Help and usage errors from `python -m lclang.cli` now show that exact
  invocation. The root help includes an example you can run. Embedded
  scripts keep their own names and the version line stays compatible.

- When a child Frame masks an inherited name, verbose lookups now honor
  that mask before formatting the parent's value. Independent reads through
  the parent still use its own policy.
- An application command named `eval_lcl` or `parse_lcl` now follows the
  same override rules as other application commands. Only the built-in
  handlers interpret a valueless `-o FORCE` as a request to parse a marked
  `RESULT` strictly.
- Invocation logs now use the override positions captured during parsing.
  A mask on any occurrence protects every value for that name. For manually
  constructed arguments the audit uses the parsed fields.
- Logging configuration errors identify the affected field in
  `LclValidationError.field_path`. Verbose mode retains validated sink
  settings and borrowed streams.
- Log metrics distinguish pending, dispatched, filtered and failed records.
  `peak_pending` includes the record the writer is currently processing.

### Checking source from the command line

- Run `python -m lclang.cli check_lcl --expression "40 + 2"` or pass
  `--config settings.lclcfg` for a single file. The command reports syntax
  and static type errors without evaluating the source or following imports.
  It returns 1 for findings and 2 for usage and file errors.

### Host inputs and workflow signatures

- A failed or cancelled source read releases its slot even if the last
  caller has already left. A retry starts a new read.
- Use `proxy["get"]` or `proxy["path"]` to read a configuration field that
  shares a name with a Python member. Dot access keeps its usual meaning.
- `define_module` copies definitions from any mapping, including a read-only
  view. `json_decode` rejects non-finite numbers even when a later field
  overwrites the same key.
- Workflow definitions accept annotated bound methods and reject callbacks
  that cannot take three positional arguments. Actions must declare a
  dataclass result even without an output mapping. If you previously relied
  on a runtime error for a scalar result, wrap the result in a dataclass
  and update the return annotation before constructing the task.

### Collection limits

- Displays and comprehensions now stop when the result first exceeds
  `max_collection_items`. Later expressions no longer run. A duplicate
  set member or a replacement dictionary value does not increase the count.
  The diagnostic points to the element or expansion that crossed the limit.

### Configuration editing

- Editors can now complete and navigate record fields through a binding
  or alias. When a choice can produce different records, completion lists
  only fields shared by the alternatives.
- Repeated `get_type_at` queries use an index for the selected document.
  The smallest enclosing expression still wins.

- Python host functions now supply signature help from their docstrings.
  Editors and exported metadata include the opening prose, `:param name:`
  fields and `:return:` or `:returns:` text. Review this text before sharing
  a catalog, or supply explicit signatures to control what readers see.

- `ConfigSchema.define_field()` now checks the type names `"int"`, `"str"`,
  `"bool"`, `"float"` and `"bytes"`. Other unresolved field references raise
  `LCL881251`. Pass a resolved Python type or an explicit unknown descriptor
  if you previously relied on an unresolved name disabling the check.

- Use `find_definition_at()` and `find_references_of()` on expression or
  configuration analysis results to follow the selected binding across
  scopes and imported files. Hosts can use the call and argument ranges
  to link a string to a business record.
- `lclang.config.parse_config_tolerant()` reports errors across a draft,
  keeps later definitions available and identifies the field under the cursor.
  Strict parsing and loading retain their existing continuation rules.
- Tutorial 19 follows a task from an unfinished dependency and a mistyped
  priority through editor checks to its first run in a Frame.
- `lclang.config.analyze_config()` checks the final value of each field
  against a host-defined `ConfigSchema`. It resolves forward references and
  reports mismatches at the original source locations without running the draft.
- The [multi-file example](https://gokurakujoudo.github.io/lclang/reference/configuration.html#follow-a-definition-across-files)
  shows how to navigate repeated imports and interpret each directive's status.
- Pass `ConfigSources` to analyze file introductions from in-memory revisions.
  Each occurrence has its own document ID, even under repeated aliases.
- Import analysis now collects declaration locations once and produces
  diagnostics after resolving the targets. Path expressions keep the bindings
  visible at the directive, including when a later declaration reuses a name.
- `ConfigSources.map_target()` lets the host select a dynamic target for
  each occurrence. Editing the document or a parent and updating its
  revision leaves the old selection inactive.
- Follow definitions and references inside complete `using` and `import`
  paths, including optional paths. Each path sees the definitions in
  scope at that directive, even if a later line overrides them.

### Expression evaluation and formatting

- The analyzer now reports `AsyncIterator[T]` for an LCL generator expression.
  It flags asynchronous inputs to synchronous consumers such as `sum`. Use
  `iter.collect` or a comprehension to collect those values first.
- The built-in `filter` predicate and the `key` argument to `sorted`, `min`
  and `max` now raise `LCL132197` for asynchronous callbacks. Use a
  comprehension such as `[x for x in values if x > 0]` for an LCL predicate.
  You can still collect the results of `map` with `iter.collect`.
- Parsing and printing now use the same precedence and associativity rules.
  Editor queries distinguish a complete expression from a single usable
  fragment recovered after a syntax error.
- `to_source()` preserves tuple keys in subscriptions, separates numeric
  literals from attribute names and keeps braces inside formatted fields.
  It also preserves grouping in defaults, comprehensions and nested control
  expressions. Overflowing floats print as numeric literals.

### Getting started and troubleshooting

- Run the README order example to see when shipping is computed. The
  dependency tutorial follows the same order through a price change and
  shows which values to recalculate.
- The tutorial introduction now offers paths by task alongside the ordered
  chapter list. The exception guide directs you to recovery steps for
  parsing, loading, evaluation and cleanup failures.

### Dependency snapshots

- An unevaluated definition now sees qualified names added by a local or
  inherited `mixin`. Cached results keep the static dependencies they had
  at evaluation time until the next successful or failed recalculation.
- Constructing a Frame or dependency graph no longer scans every binding
  for each definition.

### Configuration expansion

- Set `ConfigLoadLimits(max_placements=...)` to count repeated introductions
  of a cached document. Each load or analysis counts its own root and children.
  The default leaves the number of placements unrestricted.
- Static analysis now shares immutable editor tokens for repeated imports.
  Each occurrence keeps its own declarations, diagnostics and symbols.
- Tutorial 19 uses reviewed text for execution. An additional example
  rejects a new dynamic path until the host has reviewed it.

### Expression editing

- An empty argument in a draft call no longer redirects member references
  to unrelated variables with the same name. Keyword labels stay out of
  name lookup during recovery.

- Use `get_context_at()`, `get_signature_at()` and `get_completions_at()`
  on expression and configuration analysis results. Editors can suggest
  members, keywords and configuration fields while a call is still open.
- `lclang.lang.parse_expression_tolerant()` keeps the syntax and source
  ranges of unfinished expressions. Query the cursor for the active member,
  call, keyword or replacement range. Strict parsing remains available for
  execution.

### Expression evaluation

- LCL `except` handlers let iterator termination and mixed control groups
  propagate while `finally` still runs. A child task can call the same LCL
  function as its parent without triggering a recursion error. Re-entry
  within one task still raises `LCL137921`.

### Concurrent evaluation and calendar loading

- Concurrent Frame requests and calendar loads now report circular waits.
  Independent callers can still share one unfinished computation. A reader
  can keep using the previous snapshot during a refresh.
- Refreshes and failed calendar loads can retry under both Python's default
  and eager task factories.
- Retiring or replacing a calendar prevents an older load from writing back
  into the cache. Existing waiters can still receive the old request's result.
- Calendar callbacks that raise `StopAsyncIteration` now preserve iterator
  termination. Ordinary callback failures still carry the calendar ID and
  the original cause.

### Import and documentation checks

- Asking for the CLI version no longer imports the command execution
  machinery. Normal commands load it when they run.
- Development checks now distinguish constructor parameters from computed
  attributes and report empty, duplicate or obsolete documentation fields.

### Related locations and editor diagnostics

- Failure reports now use the recorded evaluation name for their heading
  and for matching repeated values. A colon in a name no longer causes
  the renderer to mistake part of the name for a display label.

- The editor guide demonstrates UTF-16 range conversion, stale edit
  detection and updated diagnostics after applying a completion.

- Syntax errors can point back to the opening delimiter when a closer is
  missing or mismatched. `lclang.error` now exports `RelatedLocation`,
  `AnalysisDiagnostic` and `TextEdit` for reporting issues and proposing edits
  without retaining the source text.
- An f-string ending at an empty field or a conversion marker now reports
  `LCL114493` or `LCL114471` with a source range. The scanner previously read
  past the input and reported `LCL111890`.

### Frame cache and binding selection

- Reading a failed definition repeatedly keeps the original failure and
  traceback without retaining an ever-growing chain of earlier callers.
  Each binding keeps its own failure site, even when nested definitions
  share an exception.
- If an initial read cancels itself, a waiting refresh now lets a concurrent
  retry finish before recalculating the definition.
- Lookup, inspection, dependency queries and recalculation now use the same
  binding selection. A definition query walks the hierarchy once.

### Frame resource ownership

- A child Frame can cache a parent resource without closing it. Refreshing
  a binding preserves the order in which the Frame acquired its resources.
  Each owned object closes once, in reverse acquisition order.
- When a definition returns a host input unchanged, the host now remains
  responsible for closing it. Supply a factory that creates a fresh object
  if you want the Frame to manage its lifetime.

### Host type declarations

- The installation guide now checks which analysis APIs are available.
  The README, analysis reference and editor tutorial also show how to
  distinguish source features from an installed release with the same
  version string.
  The reference compares the inputs for dependency and type analysis.

- Inspect expression types and references with `analyze_expression()` in
  `lclang.lang.analysis`. Type queries use the exact source revision.
- Check arguments against host signatures and overloads. The analyzer
  respects enum identity and declared operator results.
- Analysis distinguishes the `calendars.DayType` class from its members.
  Python annotations for the built-in `DayType` now use `calendars.DayType`
  in type metadata. Update any lookup that used the short name for this enum.
- A type environment now rejects unrelated Python classes that claim the
  same type identifier with `LCL881241`. Use separate environments or
  declare the types manually with distinct names.
- Host calls now accept subclasses of registered Python classes. The type
  reader also resolves Python `type` aliases, including generic aliases such
  as `type Batch[T] = list[T]`. JSON exports keep the version 1 format.
- Infer parameter and return types for LCL arrow functions from declared
  signatures, defaults and calls, including calls before a definition.
  Recursive types that exceed the inference budget produce warning `LCL154591`.

- Use trusted Python annotations to declare host types and overloaded
  functions. Explicit signatures and members take precedence.
- The analyzer now checks the instance argument when you call a Python
  instance method through its class. Completions and signature help show
  that argument for `Reference.require` and omit it for `prices.require`.
  Both call forms use the instance's generic type arguments. The JSON
  catalog keeps masked types private when only the hidden receiver refers to them.
- Declare host variables, classes, enums, callable signatures and operators in
  `lclang.lang.types`. Freeze the declarations for reuse without runtime values.
- Share a frozen type catalog with an editor using `export_type_metadata()`.
  The versioned JSON data omits masked bindings and source locations.
- The host type and analysis guides show how to publish an enum value,
  select a method overload and combine task dependencies with `&`.

### Resource cleanup

- CLI, logger and nested workflow cleanup now retain a cleanup task's
  original cancellation and report failures once when a caller cancels
  repeatedly. Bound commands close their stack before writing the result.
- A workflow records completion once per context. A context that returns
  `None` on entry still runs its normal exit and output mapping.

- A workflow now reports a root error if a resource created for a default
  value fails to close. The exception record retains any earlier task failure.
- `evaluate_config()` preserves both evaluation and cleanup failures. A
  cancellation still reaches the caller even when closing the Frame fails.
- A `with` expression checks for a usable exit method before entering a
  context. If testing the exit result fails, the error group includes the
  body failure and the failed truth test.

### Installation and release verification

- CI checks the wheel and source archive against the checkout and tests
  both installations in fresh environments. It also checks that downstream
  type checkers can read the installed annotations.
- Retrying a GitHub Release now checks the tag, notes and asset digests
  before filling in missing files. A conflicting file stops the retry.

### Documentation links and copying code

- README links now work outside the repository. Site and Wiki builds share
  source path checks and preserve the destinations specific to each format.
- The site announces whether copying succeeded. If clipboard access fails,
  the code stays selected for manual copying, including its final newline.

### Features

- The field picker example shows how to publish type and schema metadata
  together and keep runtime defaults out of the editor.

- `SourceIndex` and `Utf16Position` in `lclang.lang` convert between source
  offsets, LCL line and column numbers, and UTF-16 editor coordinates.
- An internal index now links names to declarations in a parsed expression or
  a single configuration file. It tracks local scopes and overridden definitions
  without evaluating the code or opening other files.
- Inspect the types and call signatures of default LCL bindings with
  `lclang.lang.stdlib.get_standard_types()` and extend them with host declarations.
- Registering a variable of type `BDCalendar` preserves the standard
  calendar methods, argument checks and editor completions. Explicit host
  declarations still take precedence. A different Python class with the
  same name gets a separate identifier such as `host.BDCalendar`.
- In `.lclcfg` files, expressions now continue automatically inside open
  delimiters and after operators. You can add a trailing comment on each line.
  Existing backslash continuations still work. Use one style per definition.
- Use `BDCalendar.shift_bd(d, n)` to move a date by a signed number of business
  days in Python or LCL. A zero shift keeps a business day or advances to the
  next one.
- The calendar tutorials compare weekend shifts in Python and LCL and explain
  how a one-step shift differs from a chain of mappings.

### Development checks

- The local gate checks staged and unstaged changes for whitespace errors.
  CI also checks the committed changes in each push or pull request.
- Pull requests now run Windows examples, CLI and logging tests alongside
  the full Linux checks. The calendar and settlement tutorials specify UTF-8
  for both ends of each subprocess pipe.

## 1.1.4 - 2026-12-17

### Changed

- `define_workflow()` prefixes normalized titles with `WORKFLOW: ` once.
  Update comparisons against `workflow.title`, execution root names, static
  trees and nested call logs. Task IDs and dynamic call names stay the same.
- Workflow CLI commands log one final INFO summary after command cleanup,
  for example `workflow=settle root_status=FAILURE_COVERED exit_code=3`.
  The code includes command cleanup failures and precedes logger shutdown.

## 1.1.3 - 2026-11-26

### Features

- Add `read_text_file(fp, encoding="utf-8")` as an LCL builtin and Python
  utility, with strict decoding, deterministic file cleanup, and native causes
  retained in LCL errors.

### Fixes

- Preserve explicit workflow task statuses during child aggregation and allow
  later siblings to run after a covered failure. Dynamic workflow calls retain
  their child result for inspection and aggregate status when the action ends.
- Record each workflow action under its own `<task ID>$action` status node,
  including its steps, dynamic calls, and skipped or failed outcome.

### Documentation

- Clarify configuration reload and limits, workflow resource scope and CLI
  entry points, utility failures, and logging rotation and monitoring.
- Explain calendar classification, navigation, yearly generation, and the
  functional, forward-step, and year-batch implementation strategies.
- Add executable examples for JSON calendars in CLI configuration and yearly
  database-backed calendar overrides.

## 1.1.2 - 2026-10-16

### Improvements

- Compact default log records with a five-character level column,
  `thread_name(pid)` and `qualified_module_name.py:lineno:func_name` caller
  locations. All lclang formatters display WARN, CRIT, UNSET and TRACE while
  preserving original severity names, numeric levels and filtering.
- Add keyword-only `compact=False` to every downstream logger emission method.
  Set `compact=True` for structural messages without logger names or caller
  locations; explicit configured formats retain their chosen layout.

## 1.1.1 - 2026-10-13

### Improvements

- Shorten default workflow lifecycle and business event layouts while retaining
  application caller locations and explicit logger formats. Nested workflow logs
  retain parent call paths without changing local task IDs or result keys.
- Include callback-only action, context entry and context exit durations in task
  completion logs. Status-driven context unwinding uses single-line WARNING
  records; real handling and cleanup failures retain full error diagnostics.
- Show LCL Context notes before other diagnostic branches and display identical
  wrapper/cause Python stacks once, preserving distinct frames and original exceptions.

### Fixes

- Discard ordinary failures from verbose diagnostics and DEBUG destinations so
  parsing, evaluation, cached errors and workflow execution keep their original
  results. Workflow mapping logs cannot prevent actions or replace execution and
  cleanup errors. Native control signals and explicit display contracts remain intact.

- Keep LCL callbacks and other fields with non-dataclass annotations as single
  values in verbose workflow mapping logs. Dataclass-backed callbacks no longer
  prevent task or context actions from running; declared nested records still
  expand, and masked fields remain protected.

### Maintenance

- Consolidate verbose failure guards around one shared policy and standard-library
  decorator, preserving execution results, cached errors and explicit display behavior.

## 1.1.0 - 2026-10-11

This milestone adds configuration composition, dependency-tree diagnostics and
application-controlled logging. It also changes public import paths and error contracts.

### New features

- Compose configuration with isolated, aliased `import` / `import?`, lazy
  `NEED_OVERRIDE` / `RUNTIME_OVERRIDE` declarations and immutable `Module.mixin()`.
  CLI defaults, configuration and overrides compose before evaluation so derived
  values use the effective definitions.
- Read verbose, exceptions, inspection, CLI and workflow output as consistent
  trees. Runtime trees show executed dependencies; failures show their path,
  causes first and the innermost source excerpt once. Evaluation and failure IDs
  connect events, cached failures and exception reports.
- Route task-local verbose records through lclang or standard-library loggers
  with `use_verbose(logger, *, enabled=True)`, nested suppression, masking and
  detached record context for filtering and formatting.
- Use `LclExceptionFormatter` and opt-in `install_exception_hooks` to retain
  application and external-library Python frames around LCL diagnostic trees.
  Compact mode omits lclang frames; `traceback_style="full"` restores them.
  Hooks support the main thread, worker threads and an explicitly supplied loop.
- Request the executed tree with CLI `eval_lcl -o TREE`; `parse_lcl -o EVAL`
  also uses runtime evidence. Default evaluation output remains the result value.
- Learn configuration composition and downstream logging through executable
  tutorials, including captured log output and grouped-failure examples.

### Changes

- Import public APIs from `lclang.lang`, `config`, `cli`, `workflow`, `utils`,
  `logger` and `error`; the package root no longer exports APIs. AST, runtime and
  standard-library implementations move under `lclang.lang`. Old root modules
  are removed; Python helpers live in `lclang.utils` and shared language types
  in `lclang.lang.common`.
- Builtin failures use six-digit codes and descriptive `Exx_REASON` enum members
  in `lclang.error`. Validation raises LCL exceptions; ordinary combined failures
  use `LclErrorGroup`. Diagnostic copies retain subclass fields and independent
  notes. `LclError.message` is read-only.
- Verbose displays `VERBOSE` while retaining DEBUG level and original records.
  Shorter default prefixes and per-request propagation/cache summaries reduce
  repetition. CLI stderr reports the final failure once after cleanup; file
  reports keep Python stacks without repeating the full LCL diagnostic.
- Python call nodes show the actual implementation's definition location when
  available. Deep `using` failures retain target expressions, read values,
  loading routes, original causes and failure IDs through wrappers.
- Cancellation, exit and iterator controls retain native propagation. Execution
  and cleanup failures retain all ordinary members; borrowed console streams
  stay open even when invocation setup or cleanup fails.
- JSON decoding rejects nonstandard nonfinite constants; conversion distinguishes
  unsupported values or keys, nonfinite numbers, cycles and malformed text.
- Build metadata, runtime version reporting and release validation read the
  single `lclang.__version__` source. Stable minor releases use `1.x.y`.

### Upgrade from 1.0.16

1. Upgrade in your Python 3.14-or-newer environment:

   ```console
   python -m pip install --upgrade "lclang==1.1.0"
   ```

2. Replace root and removed-module imports. For example, import `define_module`,
   `define_frame` and `Frame` from `lclang.lang`, and `LclError` from
   `lclang.error`. Read the package version from `lclang.__version__`.
3. Update exception handlers and code filters for the LCL validation types,
   six-digit codes and renamed enum members. Inspect `.code` and `__cause__`;
   handle `LclErrorGroup` where execution and cleanup can both fail.
4. Update diagnostic text expectations. Verbose remains DEBUG for filtering;
   use `LoggerHandlerConfig(traceback_style="full")` if you need all Python frames.
   Install exception hooks explicitly when your application needs uncaught reports.

Existing `.lclcfg` files keep `__LCL_VERSION__: 1` and relative-target compatibility.
Ordinary value `repr`, parseable `to_source` and default CLI result output retain
their semantics. Recheck derived CLI values that depend on overrides: they now
read the composed definitions before evaluation.

## 1.0.16 - 2026-10-10

### Configuration

- Add `using?` for optional literal or f-string `.lclcfg` targets. Only directly
  missing files are skipped; target evaluation, file access, decoding, syntax,
  nested required imports, cycles, limits, and cancellation retain their errors.
  Missing sources retry on later occurrences or loads without changing
  successful snapshot caching or concurrent required-file behavior.
- Add the compatible Boolean `ConfigUsing.optional` field, defaulting to
  `False`. Custom resolvers use `FileNotFoundError` to signal missing sources;
  filesystem checks distinguish absence from access and non-regular-file errors.
- Document optional local overrides with executable configuration examples.

## 1.0.15 - 2026-10-08

### Compatibility changes

- Remove standalone `evaluate` and `evaluate_sync` from `lclang`,
  `lclang.lang`, and `lclang.lang.evaluator`. Move expressions into
  `define_module`, supply host inputs through `define_frame(..., preset=...)`,
  and await named `Frame.get` results inside an async context manager.
  Synchronous applications use `asyncio.run` at their outer boundary.
  `Frame.evaluate` remains available for unnamed expressions in an existing Frame.
- Log timestamps now default to server local time with microseconds and a
  numeric offset. Set `LoggerHandlerConfig(timezone="utc")`,
  `logger.timezone: "utc"`, or CLI `-o logger.timezone utc` to retain UTC
  timestamps ending in `Z`. Verbose preserves the selected timezone;
  file segment names and rotation continue to use UTC.

### Configuration and documentation

- Add synchronous, lazy `Config.to_frame(preset=...)`, equivalent to
  `define_frame(config.to_module(), preset=preset)`. Each call creates a fresh,
  caller-owned Frame with independent snapshots; configuration definitions
  take precedence over preset inputs. Provenance, masking, canonical lookup,
  validation, and cleanup follow the same Module/Frame rules.
- Update application examples to use explicit symbol imports and the
  `Config.to_frame` shortcut for direct loaded-configuration execution.

### Development

- Enforce strict Pyright/Pylance across source, scripts, and tests, and pinned
  Black formatting in the local and CI quality gates. Add shared VS Code
  diagnostics and format-on-save settings.
- Reconcile the self-contained engineering, quality, and packaging requirements
  in `AGENTS.md` with the project's existing GitHub delivery and release workflow.

## 1.0.14 - 2026-09-24

- Add scoped `Workflow.execute_in_task` calls with isolated Frames, native
  results, detached child status, sticky failure propagation and cancellation-safe
  owned cleanup. Document sequential batch aggregation and result lifetimes.
- Infer dataclass CLI field help and override paths without duplicating workflow
  variables or eagerly calling default factories. Add selective `flatten_to_dict`
  for reference-preserving dotted presets; retain Frame object/path exclusivity.

- Add explicit `ValueBox` and `CallableBox` values with shallow workflow binding
  conversion, preserving zero runtime dependencies and typed projections.
  Add dedicated variable-type and mapping-shape chapters with executable best
  practices, conversion costs and supported boundaries.
- Improve business event readability with aligned multiline fields and public
  synchronous `make_repr_lines` and `make_multi_log_lines` formatting tools.

## 1.0.13 - 2026-09-23

- Add typed `utils.invoke` for synchronous and asynchronous callbacks, and
  `TaskContext.log_event` for explicitly selected and masked business values.
  Preserve application caller attribution with standard and lclang loggers.
  Extend the Python utilities tutorial with an executable resource, projection,
  nested mapping, default configuration, and event logging example.

- Add variable `default` and lazy sync/async `default_factory` bindings with
  per-execution caches, common LCL and mapping lookup, dataclass field fallback,
  and optional CLI help that never invokes factories.

- Make context resources visible throughout their owning workflow subtree,
  matching CLI inference and inherited masking. Preserve business and cleanup
  failures together while cancellation continues to propagate.

- Resolve nested workflow dataclass mappings consistently across execution,
  atomic publication, CLI discovery, and masked diagnostics. Add typed read-only
  variable field projections with root-variable dependency ownership.

## 1.0.12 - 2026-09-21

- Add action-only `TaskContext.skip_children()` to omit child subtrees without
  status records, preserving output publication and cleanup even on later failures.

- Support generic workflow variable annotations and whole-record `.quote`
  argument/output mappings, including scope-to-record inputs and shallow
  record-to-scope output publication.

- Classify defaulted workflow CLI inputs as optional, display safe static defaults,
  and group parameter help alphabetically by scope with concise type annotations.
  Accept qualified CLI preset names while preserving reserved-name checks.

## 1.0.11 - 2026-09-19

- Add `CliEntrance(..., lcl_mixin={...})` to share host values and callables
  across every routed command's configuration and workflow tasks.

- Add workflow `lcl_mixin` host bindings for configuration expressions and tasks,
  with shallow definition snapshots and CLI host-default integration.

- Move the documentation logo from the sidebar to the top of the home page content.

- Use the available documentation width with centered content, and simplify code
  blocks to one bordered surface with compact Copy controls.

- Replace the custom Pages renderer with MkDocs and its Read the Docs theme,
  preserving page URLs, canonical tutorial navigation, local search, and the logo.
  Highlight code at build time with LCL/configuration support, exact code copying,
  and escaped plain-text fallback.

- Adopt the supplied geometric lclang logo across the README, documentation,
  Wiki export, and browser icons.

## 1.0.10 - 2026-09-10

- Add `lclang.utils.SnowflakeGenerator` and the matching canonical LCL builtin
  for thread-safe 63-bit IDs with explicit worker assignment, validated epochs,
  and fail-fast clock/sequence bounds. Document ownership, uniqueness conditions,
  and Python/LCL composition with executable utility tutorial examples.
- Replace the Pages introduction with a complete documentation site generated
  from existing Markdown, with grouped navigation, section search, page contents,
  dark mode, code copying, mobile and print layouts, and verified CI artifacts.
- Read the README version badge from PyPI JSON with a shorter badge cache so
  it reflects newly published versions sooner.

## 1.0.9 - 2026-09-09

- Publish pushes to the `release` branch to PyPI after verification and builds,
  using Trusted Publishing and the dedicated `pypi` environment. Require release
  commits to come from `main` and create matching version tags and GitHub Releases.
- Add a shared PNG logo to the website, README, Wiki, and browser icons.
- Publish tested documentation to GitHub Wiki with preserved examples and
  rewritten navigation; add a GitHub Pages introduction and gated deployment.
- Export JUnit test results and portable raw, XML, JSON and HTML coverage
  reports; retain available CI reports on failure and add README status badges.
- Build wheel and source distributions after verification on every GitHub CI
  run, and declare GitHub as the package homepage in PyPI metadata.
- Move repository hosting and project links to `gokurakujoudo/lclang` on
  GitHub, with GitHub Actions verification, tag builds and manual publishing.
- Export logger, runtime, resolved configuration and metric types from
  `lclang.logger`; share public `resolve_logger_config(frame)` between CLI and
  standalone `.lclcfg` applications, with handler defaults for an absent namespace.
- Preserve Gunicorn's graceful SIGTERM handler in the documented Uvicorn worker
  so replayed shutdown signals allow queued logs to drain and files to close.

## 1.0.8 - 2026-09-08

- Add `lclang.logger` process scopes, deferred writer-thread formatting, named
  sinks, immutable metrics, reversible stdlib takeover and warnings capture.
- Add permanent successor-linked file segments with independent UTC time and
  size rotation, failure isolation and cancellation-resilient draining.
- Unify CLI/Workflow logging through `logger.console`, `logger.file.<sink>` and
  `logger.file.default`, with LCL/CLI field precedence and explicit enabled
  overrides. Diagnostics use stderr; verbose affects enabled sinks only.
- Replace standalone logger handles with scoped ownership; update executable
  tutorials, source integration tests and server integration examples.
- Replace artifact installation smoke with a source CLI integration test;
  correct the logging override to `logger.log_dir` and retain resource cleanup.
- Remove archive audits, rebuild comparisons and installation validation.
  Restrict sdist to downstream code, typing data, build metadata, license and
  root README; tag pipelines build after verification for manual publishing.
- Run whitespace, Ruff, production policies, architecture checks and mypy
  before documentation and full behavioral coverage, including default stress.
- Count at most 200 production code-bearing physical lines per file. Tighten
  semantic naming, scoped rST exception checks and constant explanations, while
  removing redundant tutorial structure and test-file requirements.
- Share parser source spans and lexer lookahead, and centralize command
  validation and immutable snapshots at construction.
- Reuse operation-local Frame binding selections, remove thin API mixins and
  redundant state protocols, and organize evaluation, lifecycle and inspection
  implementations by responsibility without changing public import layers.
- Consolidate paired calendar algorithms and common operand validation while
  preserving IDs, singletons, three-state behavior and mapping caches.
- Export `lclang.utils.safe_repr` for protected single-line representations,
  masking, canonical rendering and exact truncation budgets; share it across
  diagnostics, workflow mappings and inspection.
- Isolate all ordinary failures in the optional lunch easter egg; retain
  cancellation and process-control propagation.
- Execute exact Markdown examples through shared fixtures, derive tutorial
  structure from one table of contents, centralize the CLI reference and correct
  date conversion, dynamic using and trusted capability descriptions.
- Require permission requests for blocked filesystem or temporary-directory
  operations rather than changing paths, isolation or checks to bypass them.

## 1.0.7 - 2026-09-02

- Add Frame proxy string indexing, sorted immediate child discovery,
  direct-child fallback, and dataclass materialization for independently
  overrideable scoped collections.
- Expose live environment variables through Python and canonical LCL `env`,
  while allowing scoped config, preset, mixin, and CLI overrides without
  mutating the process environment.
- Support position-sensitive f-string `using` targets evaluated from prior
  expanded definitions, explicit loader or CLI overrides, and canonical
  builtins in disposable Frames.
- Export standalone logging configuration and logger lifecycle utilities while
  retaining the CLI compatibility surface and scoped logger behavior.
- Add exact valueless `-o FORCE` to built-in parse/eval commands for strict
  marked RESULT syntax with source-aligned, masking-aware status-2 diagnostics.
- Extend the scoped-values tutorial with an executable nested-proxy dataclass
  list built from independently overrideable endpoint fields.
- Expand the configuration tutorial with executable value- and environment-
  selected f-string `using` targets, and add a downstream Python utilities
  tutorial covering environment, logging, standard helpers, and calendars.

## 1.0.6 - 2026-08-29

- Scope CLI logger configuration beneath `logger`, print application `INFO`
  records to stdout, and include application `DEBUG` records there in verbose
  mode without changing the configured file threshold.
- Route application error logs to stderr even without file logging, and inject
  `__ymd__`, `__execution_timestamp__`, and `__command__` strings for use by
  logger configuration expressions.
- Use the configured structured log format for both file and terminal
  application records, require its level field, and make the bound log path the
  first file record.
- Refine the CLI audit into four readable records with a centered execution
  banner, exact redacted JSON argv, and sorted lazy winning configuration; stop
  appending logging argument tuples to the default format.
- Add workflow task/context lifecycle and typed verbose mapping records,
  dot-connected task Frame branches, traceback-bearing errors, one-record final
  trees, and optional `lunch.options` outcomes.
- Recommend grouped commented `.lclcfg` definitions with inferred scoped
  prefixes while retaining explicit `FRAME_PROXY` syntax for compatibility.
- Centralize CLI runtime variable keys and expose typed `__as_of_date__`,
  `__dryrun__`, and `__verbose__` bindings alongside the existing audit values;
  remove duplicate `as_of_date` and `dryrun` bindings and rename `cli_params`
  to `__cli_params__`.

## 1.0.5 - 2026-08-28

- Sort CLI configuration parameters by name in generated help without changing
  their declaration or runtime binding order.
- Add a formal default CLI log format and a masked four-line execution preamble
  covering the selected command, log path, normalized command line, and
  CLI-owned execution configuration.
- Add validated tree workflows with typed variable mappings, scoped resource
  contexts, deterministic execution and cleanup, covered failures, static tree
  rendering, inferred CLI commands, recursive command discovery, and an
  executable energy-settlement case-study tutorial.
- Add non-empty `{name=expression}` record displays that evaluate fields
  left-to-right into shallowly immutable, attribute-accessible `LclRecord`
  values shared by LCL and Python.
- Add trailing-`!` exact-name masking across configuration, Modules, Presets,
  Frames, resolver mappings, and CLI bindings. Masking survives same-name
  overrides and renders lclang-owned verbose and inspection payloads as
  `*masked*` without changing runtime values.

## 1.0.4 - 2026-08-25

- Add qualified scoped values backed by lazy Frame proxies across Python,
  configuration files, CLI overrides, inspection, and dependency analysis.
- Add uncached `Frame.evaluate()` expressions with `lhs()` set to `"<expr>"`.

## 1.0.3 - 2026-08-23

- Added `--verbose` tracing after CLI leaf commands for top-level expression
  parsing, typed value provenance, caching, fallbacks, and evaluation. Traces
  stream to stderr and enabled invocation log files without changing the
  existing `-v/--version` behavior.
- Rebuilt the tutorial collection around one human-oriented introduction and
  twelve focused chapters. Examples progress from simple to composite
  operations, assert their results inline, explain how those results are
  derived, and execute from one matching unit-test module per document under
  `tests/tutorials`.
- Documented the tutorial maintenance contract for future contributors and
  rebuilt the root README as a standalone PyPI landing page that presents the
  full language, runtime, configuration, tooling, and utility offering without
  relying on repository or external links.

## 1.0.2 - 2026-08-19

- Added the async three-state business-day calendar subsystem, including
  canonical algebra, builtin patterns, factories, immutable date mappings,
  strict JSON loading, concurrent named-calendar management, and retirement.
- Exposed calendar construction and manager helpers through canonical LCL
  builtins while moving standard namespaces into `LCL_BUILTINS`.
- Added complete calendar reference and tutorial documentation plus independent
  behavioral, documentation, and release-candidate quality gates.
- Frames now support `async with`, the preferred lifecycle syntax for
  deterministic owned-resource cleanup.
- `Frame.get()` now accepts an explicit missing-name fallback, with the public
  `NO_FALLBACK` sentinel preserving the existing exception behavior by default.

## 1.0.0 - 2026-08-10

- Stable LCL expression language with arrow functions, canonical source
  rendering, structured diagnostics, and a custom async interpreter.
- Lazy hierarchical runtime Frames with caching, concurrency control, limits,
  recalculation, dependency analysis, inspection, and deterministic cleanup.
- Composable UTF-8 `.lclcfg` loading with asynchronous includes, precedence,
  origins, caching, and cycle detection.
- Typed command-line application framework, reviewed standard utilities, and
  nested workflow status tools.
- Python 3.14 support, zero third-party runtime dependencies, strict typing,
  complete branch coverage, and portable wheel/source distributions.
