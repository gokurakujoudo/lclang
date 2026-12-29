"""Solve local arrow constraints and publish signatures before the diagnostic pass.

Defines ``MAX_CHANGES``, ``MAX_TYPE_SIZE``, ``fits_budget``, ``FunctionSolver``, ``select_nodes``
and ``prepare_functions``.
"""

from collections import Counter, defaultdict, deque
from collections.abc import Mapping, Sequence

from lclang.error import LanguageErrorCode
from lclang.lang.analysis.arrow_signatures import get_local_type, infer_signature
from lclang.lang.analysis.container_inference import infer_item
from lclang.lang.analysis.function_constraints import FunctionConstraints, LookupDependency
from lclang.lang.analysis.inference_state import InferenceState
from lclang.lang.analysis.symbols import SymbolIndex
from lclang.lang.analysis.type_compatibility import UNKNOWN
from lclang.lang.analysis.type_inference import infer_node, visit_order
from lclang.lang.ast import LclAstNode, LclCall, LclComprehensionClause, LclFunction, LclParameter
from lclang.lang.types import TypeDescriptor

# Local solver budgets count changes per occurrence and descriptors in one
# expanded type. They bound recursive growth without limiting document length
# or the number of distinct callers whose arguments can contribute evidence.
MAX_CHANGES = 16
MAX_TYPE_SIZE = 256


def fits_budget(value: TypeDescriptor) -> bool:
    """Bound expanded descriptor size before comparing or hashing nested results.

    :param value: Candidate result of a single inference step.
    :returns: Whether this descriptor fits the per-occurrence size budget.
    """
    pending = [value]
    for _ in range(MAX_TYPE_SIZE):
        if not pending:
            return True
        current = pending.pop()
        pending.extend(current.args)
        for signature in current.signatures:
            pending.append(signature.return_type)
            pending.extend(p.type for p in signature.parameters)
    return not pending


class FunctionSolver:
    """Work in an isolated inference state so transient errors never reach the editor."""

    def __init__(
        self,
        state: InferenceState,
        nodes: Sequence[LclAstNode],
        definitions: Mapping[int, LclAstNode],
        lookup: LookupDependency,
    ) -> None:
        """Link child expressions and lexical declarations to their direct users.

        :param state: Destination of the final signature and parameter estimates.
        :param nodes: Syntax occurrences in initial inference order.
        :param definitions: Effective declaration expressions keyed by symbol ID.
        :param lookup: Resolve declaration dependencies in the current document.
        """
        self.state = state
        self.trial = InferenceState(state.scope, state.declarations, state.options)
        self.trial.symbols = state.symbols.copy()
        self.trial.deferred_accesses = state.deferred_accesses.copy()
        self.constraints = FunctionConstraints(self.trial, definitions, nodes, lookup)
        self.inputs: dict[int, TypeDescriptor] = {}
        self.queue = deque(nodes)
        self.scheduled = set(map(id, nodes))
        self.users: dict[int, list[LclAstNode]] = defaultdict(list)
        self.changes: Counter[int] = Counter()
        self.limited: dict[int, LclAstNode] = {}
        bindings = dict(definitions)
        bindings.update(self.constraints.parameters)
        for node in nodes:
            if isinstance(node, LclComprehensionClause):
                bindings[state.scope.node_symbols[id(node.target)].symbol_id] = node
        self.bindings = {id(value): symbol_id for symbol_id, value in bindings.items()}
        for node in nodes:
            for child in node.children():
                self.users[id(child)].append(node)
            reference = lookup(state.scope, node)
            if reference and reference.symbol_id in bindings:
                binding = bindings[reference.symbol_id]
                if binding is not node:
                    self.users[id(binding)].append(node)

    def schedule(self, node: LclAstNode) -> None:
        """Coalesce notifications for an occurrence already in the work queue.

        :param node: Affected parameter or dependent expression.
        """
        if id(node) not in self.scheduled and id(node) not in self.limited:
            self.queue.append(node)
            self.scheduled.add(id(node))

    def infer(self, node: LclAstNode) -> TypeDescriptor | None:
        """Recompute one occurrence from its current dependencies.

        :param node: Current expression, declaration or syntax wrapper.
        :returns: Updated estimate, or None for a transparent wrapper.
        """
        if isinstance(node, LclParameter):
            default = self.trial.read(node.default) if node.default is not None else UNKNOWN
            argument = self.constraints.evidence[id(node)].infer_parameter(
                default, self.trial.declarations
            )
            self.inputs[id(node)] = argument
            return get_local_type(node, argument)
        if isinstance(node, LclFunction):
            return infer_signature(self.trial, node, self.inputs)
        if isinstance(node, LclComprehensionClause):
            return infer_item(self.trial.read(node.iterable))
        result = infer_node(self.trial, node)
        if isinstance(node, LclCall):
            resolution = self.trial.calls.pop(id(node), None)
            for parameter in self.constraints.update_call(node, resolution):
                self.schedule(parameter)
        return result

    def update(self, node: LclAstNode, value: TypeDescriptor) -> bool:
        """Publish a changed estimate inside the work queue, limiting cycles locally.

        :param node: Current occurrence.
        :param value: Candidate descriptor.
        :returns: Whether the users of this occurrence need another pass.
        """
        key = id(node)
        within_budget = fits_budget(value)
        if within_budget and self.trial.read(node) == value:
            return False
        self.changes[key] += 1
        if self.changes[key] > MAX_CHANGES or not within_budget:
            self.limited[key] = node
            value = UNKNOWN
            if isinstance(node, LclParameter):
                self.inputs[key] = UNKNOWN
        self.trial.record(node, value)
        if key in self.bindings:
            self.trial.set_binding(self.trial.symbols[self.bindings[key]], value)
        return True

    def solve(self) -> tuple[LclAstNode, ...]:
        """Drain the queue, then transfer stable binding types to the document.

        :returns: Occurrences whose types exceeded their inference budgets.
        """
        while self.queue:
            node = self.queue.popleft()
            self.scheduled.remove(id(node))
            value = self.infer(node)
            if value is None or self.update(node, value):
                for user in self.users[id(node)]:
                    self.schedule(user)
        for symbol_id in self.bindings.values():
            self.state.set_binding(
                self.state.symbols[symbol_id], self.trial.symbols[symbol_id].type
            )
        # A growing recursive signature also exhausts the references and child
        # expressions updated by that signature. Report the definition once.
        affected = tuple(n for n in self.limited.values() if isinstance(n, LclFunction))
        return affected or tuple(self.limited.values())[:1]


def select_nodes(
    state: InferenceState,
    roots: Sequence[LclAstNode],
    definitions: Mapping[int, LclAstNode],
    lookup: LookupDependency,
) -> tuple[LclAstNode, ...]:
    """Restrict the solver to expressions connected to an arrow in either direction.

    :param state: Lexical references linking definitions to their users.
    :param roots: Top-level expressions in source order.
    :param definitions: Effective definitions keyed by symbol identity.
    :param lookup: Resolve lexical and document-specific declaration references.
    :returns: Arrow bodies, their dependencies and callers in initial visit order.
    """
    groups = {id(root): tuple(visit_order(root)) for root in roots}
    selected = {
        key for key, group in groups.items() if any(isinstance(n, LclFunction) for n in group)
    }
    if not selected:
        return ()
    links: dict[int, set[int]] = defaultdict(set)
    for key, group in groups.items():
        for node in group:
            ref = lookup(state.scope, node)
            if ref and ref.symbol_id in definitions:
                dependency = id(definitions[ref.symbol_id])
                links[key].add(dependency)
                links[dependency].add(key)
    pending = list(selected)
    while pending:
        for key in links[pending.pop()]:
            if key not in selected:
                selected.add(key)
                pending.append(key)
    return tuple(n for key, group in groups.items() if key in selected for n in group)


def prepare_functions(
    state: InferenceState,
    roots: Sequence[LclAstNode],
    definitions: Mapping[int, LclAstNode],
    lookup: LookupDependency = SymbolIndex.resolve_node,
    *,
    root_documents: Mapping[int, int] | None = None,
) -> tuple[LclAstNode, ...]:
    """Collect arrow constraints across all roots before publishing diagnostics.

    :param state: Current document and lexical index.
    :param roots: Parsed roots, including inline arrow expressions.
    :param definitions: Effective global definitions by symbol identity.
    :param lookup: Optional document-specific rule for resolving dependencies.
    :param root_documents: Document ID by root expression identity for shared analysis.
    :returns: Source occurrences where inference stopped at a local budget.
    """
    nodes = select_nodes(state, roots, definitions, lookup)
    functions = [node for node in nodes if isinstance(node, LclFunction)]
    if not functions:
        return ()
    solver = FunctionSolver(state, nodes, definitions, lookup)
    limited = solver.solve()
    for function in functions:
        signature = solver.trial.read(function)
        state.record(function, signature)
        for index, parameter in enumerate(function.parameters):
            evidence = solver.constraints.evidence[id(parameter)]
            if (
                signature.signatures
                and evidence.members
                and solver.trial.read(parameter) == UNKNOWN
            ):
                state.receiver_checks[id(signature), index] = evidence
    original = state.document_id
    owners: dict[int, int] = {}
    if limited and root_documents:
        for root in roots:
            owner = root_documents.get(id(root), original)
            owners.update((id(node), owner) for node in visit_order(root))
    for node in limited:
        state.document_id = owners.get(id(node), original)
        state.report(
            LanguageErrorCode.E54_INFERENCE_LIMIT,
            node.span,
            "Type inference stopped at the local work limit.",
            severity="warning",
        )
    state.document_id = original
    return limited
