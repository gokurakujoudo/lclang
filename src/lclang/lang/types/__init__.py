"""Public host type declarations and frozen catalogs.

Exports ``TypeDescriptor``, ``ParameterSpec``, ``CallableSignature``, ``MemberSpec``,
``TypeDeclaration``, ``TypeBinding``, ``TypeSnapshot`` and ``TypeEnvironment``.
"""

from lclang.lang.types.callable_signature import CallableSignature, ParameterSpec
from lclang.lang.types.type_declaration import MemberSpec, TypeBinding, TypeDeclaration
from lclang.lang.types.type_descriptor import TypeDescriptor
from lclang.lang.types.type_environment import TypeEnvironment
from lclang.lang.types.type_snapshot import TypeSnapshot

# Unitless public names keep registration and result types available from one import.
__all__ = [
    "TypeDescriptor",
    "ParameterSpec",
    "CallableSignature",
    "MemberSpec",
    "TypeDeclaration",
    "TypeBinding",
    "TypeSnapshot",
    "TypeEnvironment",
]
