"""Solve local arrow constraints and publish signatures before the diagnostic pass.

Defines ``MAX_CHANGES``, ``MAX_TYPE_SIZE``, ``fits_budget``, ``FunctionSolver``
and ``prepare_functions``.
"""

from collections import Counter, defaultdict, deque
from collections.abc import Mapping, Sequence

from lclang.lang.analysis.arrow_signatures import get_local_type, infer_signature
from lclang.lang.analysis.container_inference import infer_item
from lclang.lang.analysis.function_constraints import FunctionConstraints
from lclang.lang.analysis.inference_state import InferenceState
from lclang.lang.analysis.overload_resolution import resolve_call
from lclang.lang.analysis.type_compatibility import UNKNOWN, get_alternatives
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
    ) -> None:
        """Link child expressions and lexical declarations to their direct users.

        :param state: Destination of the final signature and parameter estimates.
        :param nodes: Syntax occurrences in initial inference order.
        :param definitions: Effective declaration expressions keyed by symbol ID.
        """
        self.state = state
        self.trial = InferenceState(state.scope, state.declarations, state.options)
        self.trial.symbols = state.symbols.copy()
        self.constraints = FunctionConstraints(self.trial, definitions, nodes)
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
            reference = state.scope.get_reference(node)
            if reference and reference.symbol_id is not None and reference.symbol_id in bindings:
                self.users[id(bindings[reference.symbol_id])].append(node)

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
            argument = self.constraints.evidence[id(node)].infer_parameter(default)
            self.inputs[id(node)] = argument
            return get_local_type(node, argument)
        if isinstance(node, LclFunction):
            return infer_signature(self.trial, node, self.inputs)
        if isinstance(node, LclComprehensionClause):
            return infer_item(self.trial.read(node.iterable))
        if isinstance(node, LclCall):
            signatures = tuple(
                sig
                for choice in get_alternatives(self.trial.read(node.function))
                for sig in choice.signatures
            )
            result = resolve_call(
                node,
                signatures,
                self.trial.read,
                declarations=self.state.declarations,
                strict_enums=self.state.options.strict_enums,
            )
            for parameter in self.constraints.update_call(node, result):
                self.schedule(parameter)
            return result.return_type
        return infer_node(self.trial, node)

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


def prepare_functions(
    state: InferenceState,
    roots: Sequence[LclAstNode],
    definitions: Mapping[int, LclAstNode],
) -> tuple[LclAstNode, ...]:
    """Collect arrow constraints across all roots before publishing diagnostics.

    :param state: Current document and lexical index.
    :param roots: Parsed roots, including inline arrow expressions.
    :param definitions: Effective global definitions by symbol identity.
    :returns: Source occurrences where inference stopped at a local budget.
    """
    nodes = tuple(node for root in roots for node in visit_order(root))
    functions = [node for node in nodes if isinstance(node, LclFunction)]
    if not functions:
        return ()
    solver = FunctionSolver(state, nodes, definitions)
    limited = solver.solve()
    for function in functions:
        state.record(function, solver.trial.read(function))
    return limited
