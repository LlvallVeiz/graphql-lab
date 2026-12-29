"""Programmatic schema definition.

Types are declared in Python; field and argument types are written as
GraphQL type-reference strings such as ``"String!"`` or ``"[Post!]!"`` and
parsed into the same type nodes the document parser produces.

A resolver is a callable ``resolver(parent, args, context)``. When a field
has no resolver, the executor falls back to a dict key / attribute lookup on
the parent value (calling it if it is callable).
"""
from __future__ import annotations

from dataclasses import dataclass, field as dc_field
from typing import Any, Callable

from .parser import ListType, NamedType, NonNullType

SCALARS = {"String", "Int", "Float", "Boolean", "ID"}

# Sentinel distinguishing "no default" from "default is None".
NO_DEFAULT = object()


def parse_type_ref(text: str):
    """Parse a type-reference string like ``[Post!]!`` into a type node."""
    pos = 0

    def parse_inner():
        nonlocal pos
        while pos < len(text) and text[pos].isspace():
            pos += 1
        if pos < len(text) and text[pos] == "[":
            pos += 1
            inner = parse_inner()
            while pos < len(text) and text[pos].isspace():
                pos += 1
            if pos >= len(text) or text[pos] != "]":
                raise ValueError(f"Invalid type reference {text!r}: expected ']'")
            pos += 1
            node: Any = ListType(inner)
        else:
            start = pos
            while pos < len(text) and (text[pos] == "_" or text[pos].isalnum()):
                pos += 1
            if start == pos:
                raise ValueError(f"Invalid type reference {text!r}")
            node = NamedType(text[start:pos])
        while pos < len(text) and text[pos].isspace():
            pos += 1
        if pos < len(text) and text[pos] == "!":
            pos += 1
            node = NonNullType(node)
        return node

    node = parse_inner()
    if text[pos:].strip():
        raise ValueError(f"Invalid type reference {text!r}: trailing characters")
    return node


@dataclass
class ArgumentDef:
    type: str
    default: Any = NO_DEFAULT

    @property
    def type_node(self):
        return parse_type_ref(self.type)


@dataclass
class FieldDef:
    type: str
    args: dict = dc_field(default_factory=dict)  # name -> ArgumentDef
    resolver: Callable | None = None
    description: str = ""

    @property
    def type_node(self):
        return parse_type_ref(self.type)


def arg(type_: str, default: Any = NO_DEFAULT) -> ArgumentDef:
    return ArgumentDef(type_, default)


def field(type_: str, args: dict | None = None, resolver: Callable | None = None,
          description: str = "") -> FieldDef:
    return FieldDef(type_, args or {}, resolver, description)


@dataclass
class ObjectType:
    name: str
    fields: dict  # name -> FieldDef
    description: str = ""


class Schema:
    """A schema with a root Query type and an optional root Mutation type."""

    def __init__(self, query: ObjectType, mutation: ObjectType | None = None,
                 types: list | None = None, input_types: list | None = None):
        """``input_types`` names enum / input-object types usable in
        arguments (passed through to resolvers as plain Python values)."""
        self.query = query
        self.mutation = mutation
        self.input_types = set(input_types or [])
        self.types: dict[str, ObjectType] = {}
        for obj in [query, mutation, *(types or [])]:
            if obj is not None:
                self.types[obj.name] = obj
        self._check()

    def _check(self) -> None:
        """Fail fast on schema authoring mistakes (unknown type names)."""
        for obj in self.types.values():
            for fname, fdef in obj.fields.items():
                self._check_type_ref(fdef.type, f"{obj.name}.{fname}")
                for aname, adef in fdef.args.items():
                    self._check_type_ref(adef.type, f"argument {obj.name}.{fname}({aname}:)")

    def _check_type_ref(self, text: str, where: str) -> None:
        node = parse_type_ref(text)
        while isinstance(node, (ListType, NonNullType)):
            node = node.of_type
        if (node.name not in SCALARS and node.name not in self.types
                and node.name not in self.input_types):
            raise ValueError(f"Unknown type {node.name!r} referenced by {where}")

    def get_type(self, name: str) -> ObjectType | None:
        return self.types.get(name)

    def root_type(self, operation: str) -> ObjectType | None:
        return self.query if operation == "query" else self.mutation
