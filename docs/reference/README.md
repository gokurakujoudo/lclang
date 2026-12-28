# References

- [LCL V1 language specification](language.md): lexical rules, grammar,
  precedence, immutable records, functions, comprehensions, and control expressions.
- [Runtime API](runtime.md): evaluation, Modules, Frames, presets, dependencies,
  inspection, limits, lifecycle, and public import layers.
- [Host type declarations](host-types.md) explains how to describe bindings,
  members and call signatures before runtime values are available.
- [Static analysis](analysis.md) shows how to inspect types and diagnostics
  without executing an expression.
- [Configuration format and API](configuration.md) covers `.lclcfg` grammar,
  field type checks, sources, includes, precedence, origins, diagnostics and
  runtime conversion.
- [Standard and workflow utilities](utilities.md): builtin inventory, standard
  namespaces, Python helper APIs, and execution-status values.
- [Tree workflows](workflow.md): typed task/context definitions, mappings,
  execution, static trees, failure covering, and CLI conversion.
- [Workflow variable types and explicit boxes](workflow-types.md): supported
  annotations, conversion costs, limitations and examples.
- [Workflow mapping shapes](workflow-mappings.md): direct, per-field and nested
  quotes, defaults, identity and publication best practices.
- [Calling workflows from actions](workflow-calls.md): isolated sequential calls,
  native results, status propagation and explicit Frame lifetimes.
- [Business day calendars](calendar.md): three-state calendars, composition,
  mappings, strict JSON loading, management, and LCL exposure.

- [Command-line API](cli.md): declaration, routing, configuration, logging and trusted command discovery.

- [Unified process logging](logger.md)
- [Text diagnostics and dependency trees](text-display.md): shared display rules,
  runtime and static trees, compact tracebacks, and external formatting.

- [Errors and diagnostic codes](errors.md): six-digit classifications, causes,
  context, exception groups, and executable troubleshooting examples.
- [Exceptions and grouped failures](exceptions.md): exception families,
  execution/cleanup combinations, actual diagnostics and application handling.
