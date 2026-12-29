"""Locate incompatible arguments, fields and individual container items in source.

Defines ``check_assignment``, ``AssignmentContext`` and ``get_literal_value``.
"""

from collections.abc import Mapping
from dataclasses import dataclass

from lclang.lang.analysis.call_results import CallIssue, ReadType
from lclang.lang.analysis.type_compatibility import get_alternatives
from lclang.lang.analysis.type_matching import (
    accepts_type,
    matches_literal,
    project_arguments,
)
from lclang.lang.ast import (
    LclAstNode,
    LclConstant,
    LclDict,
    LclKeyValue,
    LclList,
    LclSet,
    LclStarred,
    LclTuple,
    LclUnary,
)
from lclang.lang.types import TypeDeclaration, TypeDescriptor


def get_literal_value(node: LclAstNode) -> object:
    """Read a scalar constant or signed number without evaluating the expression.

    :param node: Source expression.
    :returns: The scalar or a distinct sentinel for any other expression.
    """
    if isinstance(node, LclConstant):
        return node.value
    if (
        isinstance(node, LclUnary)
        and node.operator in ("+", "-")
        and isinstance(node.operand, LclConstant)
    ):
        number = node.operand.value
        if type(number) is int or type(number) is float:
            return -number if node.operator == "-" else number
    return object()


def check_assignment(
    value: LclAstNode,
    actual: TypeDescriptor,
    expected: TypeDescriptor,
    infer: ReadType,
    *,
    declarations: Mapping[str, TypeDeclaration] | None = None,
    strict_enums: bool = True,
) -> tuple[CallIssue, ...]:
    """Validate a supplied expression against a parameter or field type.

    :param value: Source expression to check.
    :param actual: Static type of the expression.
    :param expected: Type required at this position.
    :param infer: Retrieve a nested expression's type.
    :param declarations: Published class relationships and enum values.
    :param strict_enums: Reject even explicitly published string spellings when true.
    :returns: Precise issues, including warnings for permitted enum spellings.
    """
    context = AssignmentContext(infer, declarations or {}, strict_enums)
    return context.check(value, actual, expected)


@dataclass(frozen=True, slots=True)
class AssignmentContext:
    """Share the same policy throughout nested checks.

    :param infer: Read cached expression types.
    :param declarations: Published class relationships and enum values.
    :param strict_enums: Reject ordinary strings in enum positions.
    """

    infer: ReadType
    declarations: Mapping[str, TypeDeclaration]
    strict_enums: bool

    def check(
        self, value: LclAstNode, actual: TypeDescriptor, expected: TypeDescriptor
    ) -> tuple[CallIssue, ...]:
        """Select the closest compatible branch and locate bad container elements.

        :param value: Expression being checked.
        :param actual: Known type at this position.
        :param expected: Parameter, field or element type.
        :returns: Issues for this expression or its children.
        """
        options = get_alternatives(expected)
        if isinstance(value, LclTuple) and not value.elements:
            options = tuple(
                t
                for t in options
                if t.name != "tuple" or not t.args or t.args[-1].name == "Ellipsis"
            )
            if any(accepts_type(actual, t, self.declarations) for t in options):
                return ()
        elif accepts_type(actual, expected, self.declarations):
            if isinstance(value, (LclList, LclSet, LclTuple, LclDict)):
                # Aggregate types cannot distinguish a bare tuple from the
                # empty display. Check compatible displays at their own spans.
                nested: list[tuple[CallIssue, ...]] = []
                for t in options:
                    if not accepts_type(actual, t, self.declarations):
                        continue
                    issues = self.check_elements(value, t) if t.kind == "generic" else None
                    if not issues:
                        return ()
                    nested.append(issues)
                return min(nested, key=len, default=())
            return ()
        literal = get_literal_value(value)
        for option in options:
            if option.kind == "literal" and matches_literal(literal, option):
                return ()
        if not self.strict_enums and type(literal) is str:
            for option in options:
                if option.kind == "enum":
                    declaration = self.declarations.get(str(option.name))
                    if declaration and any(
                        m.kind == "enum_member" and m.public_value == literal
                        for m in declaration.members
                    ):
                        return (
                            CallIssue(
                                "argument_type_mismatch",
                                value,
                                expected=expected,
                                actual=actual,
                                warning=True,
                            ),
                        )
        alternatives: list[tuple[CallIssue, ...]] = []
        for option in options:
            if option.kind != "generic" or project_arguments(actual, option) is None:
                continue
            result = self.check_elements(value, option)
            if result is not None:
                alternatives.append(result)
        if alternatives:
            return min(
                alternatives, key=lambda group: (sum(not i.warning for i in group), len(group))
            )
        return (CallIssue("argument_type_mismatch", value, expected=expected, actual=actual),)

    def check_elements(
        self, value: LclAstNode, expected: TypeDescriptor
    ) -> tuple[CallIssue, ...] | None:
        """Check a display only when its items map to known positions.

        :param value: Candidate container display.
        :param expected: Compatible container shape.
        :returns: Individual issues, or None if only the complete value can be checked.
        """
        issues: list[CallIssue] = []
        if isinstance(value, (LclList, LclTuple, LclSet)):
            fixed = expected.name == "tuple" and expected.args[-1].name != "Ellipsis"
            if fixed and len(value.elements) != len(expected.args):
                return None
            for index, item in enumerate(value.elements):
                if isinstance(item, LclStarred):
                    return None
                item_type = expected.args[index if fixed else 0]
                issues.extend(self.check(item, self.infer(item), item_type))
        elif isinstance(value, LclDict) and len(expected.args) == 2:
            for entry in value.entries:
                if not isinstance(entry, LclKeyValue):
                    return None
                for node, item_type in zip(entry.children(), expected.args, strict=True):
                    issues.extend(self.check(node, self.infer(node), item_type))
        else:
            return None
        return tuple(issues)
