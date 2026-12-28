"""Propagate declared call expectations and observed arrow arguments.

Defines ``Contribution``, ``LookupDependency``, ``index_functions`` and ``FunctionConstraints``.
"""

from collections import deque
from collections.abc import Callable, Iterable, Iterator, Mapping

from lclang.lang.analysis.arrow_signatures import make_parameter
from lclang.lang.analysis.call_results import CallResolution
from lclang.lang.analysis.inference_state import InferenceState
from lclang.lang.analysis.parameter_evidence import (
    ParameterEvidence,
    index_member_owners,
    infer_receiver,
)
from lclang.lang.analysis.symbols import Symbol, SymbolIndex
from lclang.lang.analysis.type_compatibility import UNKNOWN
from lclang.lang.analysis.type_matching import match_callback
from lclang.lang.ast import (
    LclAstNode,
    LclAttribute,
    LclCall,
    LclFunction,
    LclParameter,
    LclSafeAttribute,
    ParameterKind,
)
from lclang.lang.types import CallableSignature, TypeDescriptor

type Contribution = tuple[int, TypeDescriptor, bool]
type LookupDependency = Callable[[SymbolIndex, LclAstNode], Symbol | None]


def index_functions(
    state: InferenceState, definitions: Mapping[int, LclAstNode], lookup: LookupDependency
) -> dict[int, LclFunction]:
    """Follow aliases outward from actual functions so unrelated cycles stay unresolved.

    :param state: Lexical bindings for the current document.
    :param definitions: Effective declaration expressions by symbol identity.
    :param lookup: Resolve a lexical name or an adapter's static lookup expression.
    :returns: Named functions and direct aliases indexed by their binding identities.
    """
    functions: dict[int, LclFunction] = {}
    aliases: dict[int, list[int]] = {}
    for key, node in definitions.items():
        if isinstance(node, LclFunction):
            functions[key] = node
        else:
            target = lookup(state.scope, node)
            if target is not None:
                aliases.setdefault(target.symbol_id, []).append(key)
    pending = deque(functions)
    while pending:
        key = pending.popleft()
        for alias in aliases.get(key, ()):
            functions[alias] = functions[key]
            pending.append(alias)
    return functions


class FunctionConstraints:
    """Keep one set of contributions per call instead of scanning every call repeatedly."""

    def __init__(
        self,
        state: InferenceState,
        definitions: Mapping[int, LclAstNode],
        nodes: Iterable[LclAstNode],
        lookup: LookupDependency,
    ) -> None:
        """Index parameter identities and possible member owners.

        :param state: Working state scoped to one source document.
        :param definitions: Effective global expressions by symbol identity.
        :param nodes: Expressions and binding nodes in the document.
        :param lookup: Resolve dependencies according to the enclosing document.
        """
        self.state = state
        self.lookup = lookup
        self.functions = index_functions(state, definitions, lookup)
        self.parameters: dict[int, LclParameter] = {}
        self.parameters_by_node: dict[int, LclParameter] = {}
        self.evidence: dict[int, ParameterEvidence] = {}
        self.contributions: dict[int, tuple[Contribution, ...]] = {}
        members: dict[int, set[str]] = {}
        for node in nodes:
            if isinstance(node, LclParameter):
                symbol = state.scope.node_symbols[id(node)]
                self.parameters[symbol.symbol_id] = node
                self.parameters_by_node[id(node)] = node
                self.evidence[id(node)] = ParameterEvidence()
            elif isinstance(node, (LclAttribute, LclSafeAttribute)):
                receiver = state.scope.resolve_node(node.value)
                if receiver and receiver.symbol_id in self.parameters:
                    members.setdefault(receiver.symbol_id, set()).add(node.name)
                    if isinstance(node, LclAttribute):
                        self.evidence[id(self.parameters[receiver.symbol_id])].allow_none = False
        if members:
            owners = index_member_owners(state.declarations)
            for key, names in members.items():
                evidence = self.evidence[id(self.parameters[key])]
                evidence.receiver = infer_receiver(names, owners)
                evidence.members = frozenset(names)

    def get_function(self, node: LclAstNode) -> LclFunction | None:
        """Find an inline or named function by lexical identity.

        :param node: Potential use of an LCL arrow function.
        :returns: Its declaration if available in the current document.
        """
        if isinstance(node, LclFunction):
            return node
        symbol = self.lookup(self.state.scope, node)
        return self.functions.get(symbol.symbol_id) if symbol else None

    def collect(self, call: LclCall, resolution: CallResolution) -> Iterator[Contribution]:
        """Distinguish observations at user calls from requirements inside a function.

        :param call: Parsed call with a bound signature.
        :param resolution: Binding result, possibly carrying transient type errors.
        :returns: Parameter identities with their contributed types and requirement flags.
        """
        if (len(resolution.signatures) != 1 and resolution.active_signature is None) or any(
            issue.kind != "argument_type_mismatch" for issue in resolution.issues
        ):
            return
        target = self.get_function(call.function)
        for argument in resolution.arguments:
            if target is not None:
                parameter = target.parameters[argument.parameter_index]
                yield id(parameter), argument.actual, False
                # An observed argument alone never constrains the next caller.
                if not self.evidence[id(parameter)].requirements:
                    continue
            expected = argument.parameter.type
            reference = self.state.scope.resolve_node(argument.value)
            if reference is not None and reference.symbol_id in self.parameters:
                parameter = self.parameters[reference.symbol_id]
                if parameter.kind in (ParameterKind.POSITIONAL, ParameterKind.KEYWORD_ONLY):
                    yield id(parameter), expected, True
            callback = self.get_function(argument.value)
            if callback and expected.signatures:
                # Match only the binding shape so a provisional type cannot
                # suppress the host requirement that would correct it.
                local = {str(p.name): p for p in callback.parameters}
                shape = CallableSignature(tuple(make_parameter(p) for p in local.values()), UNKNOWN)
                for signature in expected.signatures:
                    for offered, wanted in match_callback(shape, signature) or ():
                        yield id(local[offered.name]), wanted.type, True

    def update_call(
        self, call: LclCall, resolution: CallResolution | None
    ) -> Iterator[LclParameter]:
        """Replace one call's evidence and schedule only its affected parameters.

        :param call: Source occurrence supplying or requiring an argument.
        :param resolution: Current binding, or None if the target is unknown.
        :returns: Parameter declarations whose accumulated evidence changed.
        """
        before = self.contributions.get(id(call), ())
        after = tuple(self.collect(call, resolution)) if resolution else ()
        if before == after:
            return
        self.contributions[id(call)] = after
        for entries, delta in ((before, -1), (after, 1)):
            for key, value, required in entries:
                self.evidence[key].update(value, delta, required)
                yield self.parameters_by_node[key]
