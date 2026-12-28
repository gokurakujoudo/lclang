"""Public host type declarations and frozen catalogs.

Exports ``TypeDescriptor``, ``ParameterSpec``, ``CallableSignature``, ``MemberSpec``,
``TypeDeclaration``, ``TypeBinding``, ``TypeSnapshot``, ``TypeEnvironment`` and
``export_type_metadata``.
"""

from lclang.lang.types.callable_signature import CallableSignature, ParameterSpec
from lclang.lang.types.type_declaration import MemberSpec, TypeBinding, TypeDeclaration
from lclang.lang.types.type_descriptor import TypeDescriptor
from lclang.lang.types.type_environment import TypeEnvironment
from lclang.lang.types.type_metadata import export_type_metadata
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
    "export_type_metadata",
]
