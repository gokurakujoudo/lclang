"""Detached signatures and expression types used by call checking tests."""

from lclang.lang import parse_expression
from lclang.lang.analysis.container_inference import infer_dictionary, infer_sequence
from lclang.lang.analysis.type_compatibility import NONE, UNKNOWN, make_generic, make_named
from lclang.lang.ast import (
    LclAstNode,
    LclAttribute,
    LclCall,
    LclConstant,
    LclDict,
    LclList,
    LclName,
    LclSet,
    LclTuple,
    LclUnary,
)
from lclang.lang.types import CallableSignature, ParameterSpec, TypeDescriptor

INTEGER = make_named("int")
TEXT = make_named("str")
BOOLEAN = make_named("bool")
STATE = TypeDescriptor("enum", name="TaskState")
GROUP = TypeDescriptor("enum", name="StateGroup")
REFERENCE = TypeDescriptor("instance", name="TaskReference")
PAIR = make_generic("tuple", INTEGER, TEXT)
ROWS = make_generic("list", INTEGER)
VARIABLE = TypeDescriptor("typevar", name="T")


def make_signature(argument: TypeDescriptor, result: TypeDescriptor = BOOLEAN) -> CallableSignature:
    """Construct a detached signature with a single value parameter."""
    return CallableSignature((ParameterSpec("value", argument),), result)


def make_callback(argument: TypeDescriptor, result: TypeDescriptor) -> TypeDescriptor:
    """Describe a unary callable without registering a function."""
    return TypeDescriptor("callable", signatures=(make_signature(argument, result),))


def parse_call(source: str) -> LclCall:
    """Parse an expression and check that the root is a call."""
    node = parse_expression(source)
    assert isinstance(node, LclCall)
    return node


def read_type(node: LclAstNode) -> TypeDescriptor:
    """Provide the same structural evidence as a cached expression type lookup."""
    if isinstance(node, LclName):
        return {
            "rows": ROWS,
            "pair": PAIR,
            "kw": make_generic("dict", TEXT, INTEGER),
            "run": make_callback(TEXT, INTEGER),
            "prices": REFERENCE,
            "TaskReference": TypeDescriptor("class", name="TaskReference"),
            "text": TEXT,
        }.get(node.identifier, UNKNOWN)
    if isinstance(node, LclConstant):
        name = type(node.value).__name__
        return NONE if name == "NoneType" else make_named(name)
    if isinstance(node, LclUnary):
        return read_type(node.operand)
    if isinstance(node, LclAttribute) and isinstance(node.value, LclName):
        return {"TaskState": STATE, "StateGroup": GROUP}.get(node.value.identifier, UNKNOWN)
    if isinstance(node, (LclList, LclTuple, LclSet)):
        return infer_sequence(node, read_type)
    if isinstance(node, LclDict):
        return infer_dictionary(node, read_type)
    return UNKNOWN


def get_text(source: str, node: LclAstNode) -> str:
    """Extract the expression highlighted by a diagnostic."""
    return source[node.span.start.offset : node.span.end.offset]
