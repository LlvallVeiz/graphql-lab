"""Recursive-descent parser producing an AST for GraphQL documents.

Supports executable documents only: query/mutation operations (named and
anonymous shorthand), variable definitions with types and defaults, fields
with aliases and arguments, named fragments, fragment spreads, inline
fragments with type conditions, and directives.
"""
from __future__ import annotations

from dataclasses import dataclass, field as dc_field
from typing import Any

from .lexer import GraphQLSyntaxError, Token, tokenize


# --------------------------------------------------------------------------
# AST nodes
# --------------------------------------------------------------------------

@dataclass
class NamedType:
    name: str


@dataclass
class ListType:
    of_type: Any


@dataclass
class NonNullType:
    of_type: Any


def type_to_string(type_node: Any) -> str:
    if isinstance(type_node, NamedType):
        return type_node.name
    if isinstance(type_node, ListType):
        return f"[{type_to_string(type_node.of_type)}]"
    if isinstance(type_node, NonNullType):
        return f"{type_to_string(type_node.of_type)}!"
    raise TypeError(f"unknown type node {type_node!r}")


def named_type_of(type_node: Any) -> str:
    while isinstance(type_node, (ListType, NonNullType)):
        type_node = type_node.of_type
    return type_node.name


# Value nodes ---------------------------------------------------------------

@dataclass
class Variable:
    name: str


@dataclass
class IntValue:
    value: int


@dataclass
class FloatValue:
    value: float


@dataclass
class StringValue:
    value: str


@dataclass
class BooleanValue:
    value: bool


@dataclass
class NullValue:
    pass


@dataclass
class EnumValue:
    value: str


@dataclass
class ListValue:
    values: list


@dataclass
class ObjectValue:
    fields: dict  # name -> value node


# Executable nodes ----------------------------------------------------------

@dataclass
class Argument:
    name: str
    value: Any


@dataclass
class Directive:
    name: str
    arguments: list = dc_field(default_factory=list)

    def argument(self, name: str):
        for arg in self.arguments:
            if arg.name == name:
                return arg.value
        return None


@dataclass
class Field:
    name: str
    alias: str | None = None
    arguments: list = dc_field(default_factory=list)
    directives: list = dc_field(default_factory=list)
    selection_set: list | None = None

    @property
    def response_key(self) -> str:
        return self.alias or self.name


@dataclass
class FragmentSpread:
    name: str
    directives: list = dc_field(default_factory=list)


@dataclass
class InlineFragment:
    type_condition: str | None = None
    directives: list = dc_field(default_factory=list)
    selection_set: list = dc_field(default_factory=list)


@dataclass
class VariableDefinition:
    name: str
    type: Any
    default_value: Any = None  # value node or None when absent


@dataclass
class OperationDefinition:
    operation: str  # "query" or "mutation"
    name: str | None
    variable_definitions: list
    directives: list
    selection_set: list


@dataclass
class FragmentDefinition:
    name: str
    type_condition: str
    directives: list
    selection_set: list


@dataclass
class Document:
    definitions: list

    @property
    def operations(self) -> list:
        return [d for d in self.definitions if isinstance(d, OperationDefinition)]

    @property
    def fragments(self) -> dict:
        return {d.name: d for d in self.definitions if isinstance(d, FragmentDefinition)}


# --------------------------------------------------------------------------
# Parser
# --------------------------------------------------------------------------

class Parser:
    def __init__(self, source: str):
        self.tokens = tokenize(source)
        self.pos = 0

    # -- token helpers ------------------------------------------------------
    @property
    def peek(self) -> Token:
        return self.tokens[self.pos]

    def advance(self) -> Token:
        tok = self.tokens[self.pos]
        self.pos += 1
        return tok

    def error(self, message: str):
        tok = self.peek
        raise GraphQLSyntaxError(message, tok.line, tok.column)

    def expect(self, kind: str) -> Token:
        tok = self.peek
        if tok.kind != kind:
            self.error(f"Expected {kind!r}, found {tok.kind} {tok.value!r}")
        return self.advance()

    def skip(self, kind: str) -> bool:
        if self.peek.kind == kind:
            self.advance()
            return True
        return False

    def expect_name(self, value: str | None = None) -> str:
        tok = self.peek
        if tok.kind != "NAME" or (value is not None and tok.value != value):
            wanted = f"name {value!r}" if value else "a name"
            self.error(f"Expected {wanted}, found {tok.kind} {tok.value!r}")
        return self.advance().value

    # -- entry point --------------------------------------------------------
    def parse_document(self) -> Document:
        definitions = []
        while self.peek.kind != "EOF":
            definitions.append(self.parse_definition())
        if not definitions:
            self.error("Expected a definition, found EOF")
        return Document(definitions)

    def parse_definition(self):
        tok = self.peek
        if tok.kind == "{":
            # Anonymous shorthand query.
            return OperationDefinition("query", None, [], [], self.parse_selection_set())
        if tok.kind == "NAME":
            if tok.value in ("query", "mutation"):
                return self.parse_operation()
            if tok.value == "fragment":
                return self.parse_fragment_definition()
            if tok.value == "subscription":
                self.error("Subscriptions are not supported")
        self.error(f"Unexpected {tok.kind} {tok.value!r}; expected an operation or fragment")

    def parse_operation(self) -> OperationDefinition:
        operation = self.advance().value
        name = self.advance().value if self.peek.kind == "NAME" else None
        var_defs = self.parse_variable_definitions() if self.peek.kind == "(" else []
        directives = self.parse_directives()
        selection_set = self.parse_selection_set()
        return OperationDefinition(operation, name, var_defs, directives, selection_set)

    def parse_fragment_definition(self) -> FragmentDefinition:
        self.expect_name("fragment")
        name = self.expect_name()
        if name == "on":
            self.error("Fragment name must not be 'on'")
        self.expect_name("on")
        type_condition = self.expect_name()
        directives = self.parse_directives()
        selection_set = self.parse_selection_set()
        return FragmentDefinition(name, type_condition, directives, selection_set)

    def parse_variable_definitions(self) -> list:
        self.expect("(")
        defs = []
        while self.peek.kind != ")":
            self.expect("$")
            name = self.expect_name()
            self.expect(":")
            type_node = self.parse_type()
            default = None
            if self.skip("="):
                default = self.parse_value(const=True)
            self.parse_directives()  # variable directives: parsed, ignored
            defs.append(VariableDefinition(name, type_node, default))
        self.expect(")")
        if not defs:
            self.error("Variable definitions must not be empty")
        return defs

    def parse_type(self):
        if self.skip("["):
            inner = self.parse_type()
            self.expect("]")
            type_node: Any = ListType(inner)
        else:
            type_node = NamedType(self.expect_name())
        if self.skip("!"):
            type_node = NonNullType(type_node)
        return type_node

    def parse_selection_set(self) -> list:
        self.expect("{")
        selections = []
        while self.peek.kind != "}":
            if self.peek.kind == "EOF":
                self.error("Unterminated selection set")
            selections.append(self.parse_selection())
        self.expect("}")
        if not selections:
            self.error("Selection set must not be empty")
        return selections

    def parse_selection(self):
        if self.peek.kind == "...":
            self.advance()
            if self.peek.kind == "NAME" and self.peek.value == "on":
                self.advance()
                type_condition = self.expect_name()
                directives = self.parse_directives()
                return InlineFragment(type_condition, directives, self.parse_selection_set())
            if self.peek.kind == "NAME":
                name = self.advance().value
                return FragmentSpread(name, self.parse_directives())
            # Inline fragment without a type condition.
            directives = self.parse_directives()
            return InlineFragment(None, directives, self.parse_selection_set())
        return self.parse_field()

    def parse_field(self) -> Field:
        name = self.expect_name()
        alias = None
        if self.skip(":"):
            alias, name = name, self.expect_name()
        arguments = self.parse_arguments() if self.peek.kind == "(" else []
        directives = self.parse_directives()
        selection_set = self.parse_selection_set() if self.peek.kind == "{" else None
        return Field(name, alias, arguments, directives, selection_set)

    def parse_arguments(self) -> list:
        self.expect("(")
        args = []
        while self.peek.kind != ")":
            name = self.expect_name()
            self.expect(":")
            args.append(Argument(name, self.parse_value()))
        self.expect(")")
        if not args:
            self.error("Arguments must not be empty")
        return args

    def parse_directives(self) -> list:
        directives = []
        while self.peek.kind == "@":
            self.advance()
            name = self.expect_name()
            arguments = self.parse_arguments() if self.peek.kind == "(" else []
            directives.append(Directive(name, arguments))
        return directives

    def parse_value(self, const: bool = False):
        tok = self.peek
        if tok.kind == "$":
            if const:
                self.error("Variables are not allowed in constant values")
            self.advance()
            return Variable(self.expect_name())
        if tok.kind == "INT":
            self.advance()
            return IntValue(int(tok.value))
        if tok.kind == "FLOAT":
            self.advance()
            return FloatValue(float(tok.value))
        if tok.kind == "STRING":
            self.advance()
            return StringValue(tok.value)
        if tok.kind == "NAME":
            self.advance()
            if tok.value == "true":
                return BooleanValue(True)
            if tok.value == "false":
                return BooleanValue(False)
            if tok.value == "null":
                return NullValue()
            return EnumValue(tok.value)
        if tok.kind == "[":
            self.advance()
            values = []
            while self.peek.kind != "]":
                values.append(self.parse_value(const=const))
            self.expect("]")
            return ListValue(values)
        if tok.kind == "{":
            self.advance()
            fields = {}
            while self.peek.kind != "}":
                name = self.expect_name()
                self.expect(":")
                fields[name] = self.parse_value(const=const)
            self.expect("}")
            return ObjectValue(fields)
        self.error(f"Unexpected {tok.kind} {tok.value!r}; expected a value")


def parse(source: str) -> Document:
    """Parse *source* into a :class:`Document` AST."""
    return Parser(source).parse_document()
