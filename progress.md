# lclang feature inventory

Version is the stable release of `lclang` for Python 3.14 and newer. The
package is pure Python, MIT licensed, fully typed, and has no third-party
runtime dependencies.

Public APIs are grouped under `lang`, `config`, `cli`, `workflow`, `utils`,
`logger` and `error`. Language-independent helpers live in `utils`, which has no
language dependency. Language identifiers, source locations and shared values
live in `lang.common`. Package metadata reads the sole `__version__.py` definition.

## Language

- Python annotation import for trusted functions, classes, namespaces and
  enums, with explicit member and signature overrides.
- Function, parameter and return descriptions from Python rST docstrings
  in signature help and exported type metadata.
- Manual host type declarations, overloads, operators and immutable type snapshots
  in `lclang.lang.types`.
- Static expression analysis in `lclang.lang.analysis` with source queries,
  lexical references and structured type diagnostics.
- Cursor queries on expression and configuration results return expected
  types, call signatures and completion edits for each document instance.
- Static checks for bound methods, overloads, enum arguments, generic
  return types and host operators.
- Arrow function inference across forward references, aliases and calls.
  The analyzer checks defaults and bounds recursive type growth without
  executing the function.
- Versioned JSON metadata for editors through `export_type_metadata()`, with
  named references for recursive types and filtering for masked bindings.

- Unicode lexer with source spans, comments, literals, bytes, raw strings, and
  semantic f-strings.
- `SourceIndex` converts between Unicode offsets, LCL positions and zero-based
  UTF-16 editor positions on the original text.
- `find_definition_at()` and `find_references_of()` resolve local names, members
  and configuration overrides within a revision, including repeated imports.
- `parse_expression_tolerant` returns editor syntax, diagnostic ranges and
  cursor context for incomplete expressions without evaluating them.
- Immutable AST, versioned parser, structured syntax diagnostics, and
  precedence-aware canonical source rendering.
- Arithmetic, comparisons, boolean short-circuiting, conditionals, null
  coalescing, safe attributes, calls, subscripts, slices, and unpacking.
- Tuple, list, set, dictionary, and immutable named-record displays; generator,
  list, set, and dictionary comprehensions; sync and async iteration.
- Arrow functions with defaults, keyword arguments, lexical closures, and
  recursive-program support.
- Raise, assert, try/except/finally, and sync or async with-expressions.

- `read_text_file(fp, encoding="utf-8")` reads complete text files with strict
  decoding and deterministic cleanup, as an LCL builtin and Python utility.

## Evaluation and runtime

- Async-first custom AST interpreter with public evaluation through
  `define_module`, `define_frame`, and named Frame results.
- Immutable Modules, Presets, standard hierarchy, Frame factories, child Frames,
  and controlled host-value overlays.
- Immutable right-biased `Module.mixin()` composition with stable name order,
  sticky masks, namespace reservations, and structural validation.
- Lazy complete-expression `NEED_OVERRIDE` and `RUNTIME_OVERRIDE` markers,
  distinguishing required replacement definitions from runtime-provided values.
- Exact-name trailing-bang masking metadata across binding sources, hierarchy
  overrides, verbose diagnostics, and inspection rendering.
- Qualified scoped bindings with lazy Frame proxies across Modules, presets,
  configuration, CLI overrides, and parent lookup.
- Equivalent proxy attribute/index access, alphabetical child discovery,
  direct-child fallback, and dataclass materialization.
- Canonical live environment lookup with non-mutating scoped overrides.
- Unnamed `Frame.evaluate()` expressions with Frame lookup and `lhs()` ownership.
- Lazy result and failure snapshots, parent lookup, explicit missing-name
  fallbacks, per-name single-flight, circular diagnostics, and cancellation
  isolation.
- Atomic targeted recalculation, task-local evaluation limits, async
  context-manager finalization, deterministic close, and owned-resource cleanup.
- Definition context through `lhs()`, strict date conversion, and eager
  fixed-point recursion.

## Configuration

- `parse_config_tolerant` keeps declaration boundaries, field prefixes and
  syntax diagnostics available while editing a draft.
- `analyze_config` infers field types across forward references and overrides,
  applies exact and wildcard `ConfigSchema` rules and records unresolved directives.
- `ConfigSources` supplies unsaved files for static imports and includes, with
  separate source locations for each introduction and no filesystem reads.
- `ConfigSources.map_target` resolves dynamic paths by source revision, offset
  and parent introductions without evaluating configuration expressions.
- Navigation inside dynamic paths follows the declarations visible at each
  directive, including earlier imports and includes.
- UTF-8 `.lclcfg` documents with version declarations, definitions, comments,
  source origins, and sticky masked-key declarations.
- Multiline definitions with automatic continuation inside delimiters and
  after operators, or explicit backslashes throughout a definition.
- Asynchronous in-memory and file loading, source-ordered `using` expansion,
  deterministic precedence, caching, concurrency sharing, and cycle detection.
- Optional `using?` expansion for missing literal or f-string targets, while
  preserving errors in existing files and retrying absent sources on reuse.
- Independent `import` and `import?` subtrees with static qualified aliases,
  scope-aware free-reference qualification, field merging, and empty namespaces.
- Explicit defining-directory targets in documentation with `f"{__dir__}/..."`.
- Position-sensitive f-string `using` targets evaluated from prior definitions,
  call or CLI overrides, and canonical builtins in disposable Frames.
- Direct conversion from loaded configuration to runtime Module and Frame
  values, including the caller-owned `Config.to_frame(preset=...)` shortcut.

## Dependencies and inspection

- Scope-aware static dependency extraction with eager, conditional, and deferred
  references.
- Immutable Module and Frame graphs, filtered queries, deterministic
  topological ordering, value terminals, and qualified lookup paths.
- Bounded dynamic lookup tracing, static/dynamic reconciliation, and immutable
  dependency snapshots.
- Non-evaluating definition lookup and variable trees with cache state, owners,
  typed values, failures, native values, canonical AST/function rendering, and
  evaluation stacks.
- Multiline English diagnostics with complete file and evaluation routes,
  immutable source excerpts, and protected snapshots of already-read values.
  Failure caches preserve their first scene; rendering never evaluates or reads files.
- Related locations for mismatched or missing delimiters, including f-string
  fields. Immutable analysis diagnostics and suggested edits omit source snapshots.
- Application-controlled verbose logger scopes with Boolean switches, structured
  DEBUG records and readable execution context. Stable failure identifiers link
  first-scene summaries, cached returns and complete exception diagnostics.
- Shared text-tree layout for verbose, errors, inspection, CLI and workflow;
  actual runtime dependencies, sorted static inspection and cached value leaves.
- Display-only TRACE labels and compact prefixes preserve DEBUG admission and
  original records. Public `LclExceptionFormatter` supports compact or full stacks;
  CLI `eval_lcl` keeps value stdout with optional `TREE`, and `parse_lcl EVAL`
  displays the current runtime tree.
- Downstream logger methods accept per-call `compact=True` for default task
  boundary records without logger names or caller locations; explicit formats
  remain authoritative.

## Error contracts

- Central `lclang.error` package with domain code tables and six-level builtin
  classification; applications may supply their own nonempty code strings.
- Structured validation, lifecycle and subsystem failures with original native
  causes, source/loading/evaluation context, protected value snapshots, and
  workflow task context.
- `LclErrorGroup` preserves ordinary execution and cleanup failures and Python
  exception-group splitting; native cancellation and protocol signals survive.
- Workflow recovery and CLI routing preserve native iterator controls and
  groups containing them. Cleanup retains prior ordinary causes at these boundaries.
- Public diagnostic-copy hooks retain declared subclass fields and cause state
  without instance dictionary access. Native group diagnostics display all leaves.
- Awaited failures are classified at the owning callback or operation boundary.
  Workflow handling and release failures retain prior errors without duplication.
- Attribute failures preserve `AttributeError` fallback and frozen-value semantics.
- Executable troubleshooting examples, a complete code directory, and a source
  audit against uncoded ordinary failures.
- A dedicated exception guide executes actual CLI, workflow, logger, resource
  cleanup and control-group diagnostics alongside application handling examples.

## Standard utilities

- Explicit value and callback boxes preserve typed projections and convert only
  at declared workflow variable or field-projection boundaries.

- Manifest-driven read-only namespaces and immutable standard presets.
- `lclang.lang.stdlib.get_standard_types()` describes the default bindings,
  namespace members, calendar operations and utility signatures without evaluation.
- Caller-owned, thread-safe Snowflake ID generation through `lclang.utils` and
  the canonical LCL `SnowflakeGenerator` builtin, with explicit worker IDs and
  fail-fast clock rollback, sequence exhaustion, and timestamp bounds.
- Reviewed iterable, text, immutable-data, strict JSON, date, and recursion
  helpers without ambient I/O or dynamic-code capabilities.
- Process-scoped queue logging with named sinks, template defaults, UTC time/size
  rotation, permanent linked segments, diagnostics and reversible stdlib takeover;
  public logger/runtime/configuration/metric types and async Frame configuration
  resolution for standalone applications; a live Python environment utility.
- Configurable log-line timestamps: server local time with numeric offsets by
  default, or explicit UTC, shared by Python, Frame and CLI configuration.
- Async three-state business-day calendars with canonical composition, bounded
  mappings, direct date shifts with `BDCalendar.shift_bd(d, n)`, strict JSON
  loading, and dependency-aware cache retirement.
- Validated tree workflows with typed dataclass mappings, named variables,
  subtree-scoped context resources, parent-first depth-first execution, explicit
  publication, reverse cleanup, static rendering, and complete status trees.
  Workflow `lcl_mixin` snapshots expose host values and callables to configs and tasks.
- Scoped action-owned workflow calls with isolated Frames, native results,
  detached status attachment beneath action nodes, status aggregation and awaited cleanup.
- Generic variable annotations and whole-record workflow mappings with recursive
  scope-to-record conversion and shallow record-to-scope publication.
- Recursive workflow dataclass mappings and typed read-only field projections,
  with consistent CLI inference, atomic publication, and masked diagnostics.
- Per-execution variable defaults and lazy sync/async factories available to LCL,
  mappings and optional CLI parameters without changing cached snapshots.
- Typed async `utils.invoke` and task business events with explicit field selection,
  pre-read masking, bounded representations, and application caller attribution.
  Workflow logs retain nested call paths, compact lifecycle/event layouts, callback
  body durations and single-line stopping warnings without changing local task IDs.
- Per-execution action control to omit child subtrees without status records,
  while preserving action outputs, context cleanup, and failure propagation.
- Nested task and step status management with covered-failure semantics,
  deterministic aggregation, locking, scoped mutation, and failure capture.

## Command-line framework

- Dataclass metadata supplies nested field help and override paths, with shared
  constructor defaults and masking. Selective dataclass flattening creates
  dotted presets without deep-copying leaves.

- Entrance `lcl_mixin` snapshots share host defaults across routed commands,
  configuration expressions, and workflow tasks while preserving local precedence.

- Immutable invocation values, typed async commands, decorators, nested command
  groups, full-argument parsing, scope-grouped A-Z parameter help with static defaults, and
  platform-neutral process entry points.
- Preset/default/config/override Frame layering, boolean overrides, dry-run
  pass-through, scoped logger configuration with invocation date, timestamp,
  command, parameters, as-of date, dry-run, and verbose runtime values exposed
  only through reserved double-underscore keys and shared constants. Named
  logger configuration shares LCL/CLI override precedence; enabled flags inherit
  only when absent. One writer handles stderr and files, redacted argv and lazy
  audits, runtime verbose tracing, and complete output drain.
- Built-in `builtins`, `parse_lcl`, and `eval_lcl` commands for inventory,
  inspection, evaluation, and optional strict marked-RESULT parsing.
- The module command `check_lcl` checks one expression or configuration file
  without evaluation. It distinguishes definite errors from usage and input
  failures and leaves stdout free for scripts.
- Workflow commands with inferred external parameters, help and masks,
  dot-branch lifecycle and verbose typed mapping logs, one-record final status
  trees with `WORKFLOW: ` root titles, an INFO summary of the root status and
  exit code after command cleanup, and recursive package discovery.

## Source quality

- Strict mypy and Pyright/Pylance checking across source, scripts and tests,
  pinned Black formatting with editor automation and CI verification, linting,
  100% branch coverage, parser differential and
  property tests, concurrency and dependency stress tests, leak checks, and
  executable documentation.
- Source CLI smoke, default full stress execution, and minimal downstream sdist
  contents. CI builds follow source verification on every run; the `release`
  branch publishes to PyPI with Trusted Publishing, and tags support manual publishing.
- Public `lclang.utils.safe_repr` protects single-line value rendering, masking,
  canonical renderers and exact truncation budgets.
- Synchronous record representation and multiline message tools share protected,
  aligned field rendering with business event logs.
