"""Executor: variable/argument coercion, field collection, resolution,
and spec-style null propagation.

Null propagation (GraphQL spec, "Errors and Non-Nullability"): if a field
of non-null type resolves to null or raises, the error is recorded with its
path and the null bubbles to the nearest nullable parent field — which may
be the operation root, making ``data`` itself null. Nullable siblings keep
their values, giving partial data.
"""
from __future__ import annotations

from typing import Any

from .parser import (
    BooleanValue, Document, EnumValue, Field, FloatValue, FragmentSpread,
    InlineFragment, IntValue, ListType, ListValue, NamedType, NonNullType,
    NullValue, ObjectValue, StringValue, Variable, parse, type_to_string,
)
from .schema import NO_DEFAULT, SCALARS, Schema
from .validate import validate


class GraphQLError(Exception):
    def __init__(self, message: str, path: list | None = None):
        super().__init__(message)
        self.message = message
        self.path = path

    def to_dict(self) -> dict:
        out: dict = {"message": self.message}
        if self.path is not None:
            out["path"] = self.path
        return out


class _NullPropagation(Exception):
    """Internal control flow: a non-null position resolved to null."""


# --------------------------------------------------------------------------
# Value evaluation / coercion
# --------------------------------------------------------------------------

def evaluate_value(node, variables: dict):
    """Evaluate a value AST node against coerced variable values."""
    if isinstance(node, Variable):
        return variables.get(node.name)
    if isinstance(node, (IntValue, FloatValue, StringValue, BooleanValue, EnumValue)):
        return node.value
    if isinstance(node, NullValue):
        return None
    if isinstance(node, ListValue):
        return [evaluate_value(item, variables) for item in node.values]
    if isinstance(node, ObjectValue):
        return {name: evaluate_value(value, variables)
                for name, value in node.fields.items()}
    raise TypeError(f"unknown value node {node!r}")


def coerce_input(value, type_node, what: str):
    """Coerce a runtime input value to *type_node* or raise GraphQLError.

    List types accept a single non-list value (spec list coercion).
    """
    if isinstance(type_node, NonNullType):
        if value is None:
            raise GraphQLError(f"{what} of non-null type '{type_to_string(type_node)}' must not be null")
        return coerce_input(value, type_node.of_type, what)
    if value is None:
        return None
    if isinstance(type_node, ListType):
        if isinstance(value, list):
            return [coerce_input(item, type_node.of_type, what) for item in value]
        return [coerce_input(value, type_node.of_type, what)]
    # Named type
    name = type_node.name
    if name == "Int":
        if isinstance(value, bool) or not isinstance(value, int):
            raise GraphQLError(f"{what}: Int cannot represent non-integer value: {value!r}")
        return value
    if name == "Float":
        if isinstance(value, bool) or not isinstance(value, (int, float)):
            raise GraphQLError(f"{what}: Float cannot represent non numeric value: {value!r}")
        return float(value)
    if name == "String":
        if not isinstance(value, str):
            raise GraphQLError(f"{what}: String cannot represent a non string value: {value!r}")
        return value
    if name == "Boolean":
        if not isinstance(value, bool):
            raise GraphQLError(f"{what}: Boolean cannot represent a non boolean value: {value!r}")
        return value
    if name == "ID":
        if isinstance(value, bool) or not isinstance(value, (str, int)):
            raise GraphQLError(f"{what}: ID cannot represent value: {value!r}")
        return str(value)
    # Custom named input (enum / input object): passed through as-is.
    return value


def coerce_variables(operation, raw_variables: dict | None) -> dict:
    """Apply variable definitions: required checks, defaults, coercion."""
    raw = raw_variables or {}
    coerced: dict = {}
    for var_def in operation.variable_definitions:
        if var_def.name in raw:
            value = raw[var_def.name]
            if value is None and var_def.default_value is not None:
                # Explicit null wins over the default in the spec; keep null
                # unless the type is non-null (coerce_input will reject).
                coerced[var_def.name] = coerce_input(
                    None, var_def.type, f"Variable '${var_def.name}'")
            else:
                coerced[var_def.name] = coerce_input(
                    value, var_def.type, f"Variable '${var_def.name}'")
        elif var_def.default_value is not None:
            coerced[var_def.name] = coerce_input(
                evaluate_value(var_def.default_value, {}),
                var_def.type, f"Variable '${var_def.name}'")
        elif isinstance(var_def.type, NonNullType):
            raise GraphQLError(
                f"Variable '${var_def.name}' of required type "
                f"'{type_to_string(var_def.type)}' was not provided")
        # Nullable + absent + no default: variable stays undefined.
    return coerced


def coerce_arguments(field_node: Field, field_def, variables: dict) -> dict:
    provided = {a.name: a.value for a in field_node.arguments}
    args: dict = {}
    for arg_name, arg_def in field_def.args.items():
        node = provided.get(arg_name)
        # An argument bound to an undefined variable counts as not provided.
        if node is not None and isinstance(node, Variable) and node.name not in variables:
            node = None
        if node is not None:
            args[arg_name] = coerce_input(
                evaluate_value(node, variables), arg_def.type_node,
                f"Argument '{arg_name}'")
        elif arg_def.default is not NO_DEFAULT:
            args[arg_name] = arg_def.default
        elif isinstance(arg_def.type_node, NonNullType):
            raise GraphQLError(
                f"Argument '{arg_name}' of required type '{arg_def.type}' was not provided")
    return args


# --------------------------------------------------------------------------
# Field collection
# --------------------------------------------------------------------------

def _directives_allow(directives, variables: dict) -> bool:
    for directive in directives:
        if directive.name in ("include", "skip"):
            node = directive.argument("if")
            flag = evaluate_value(node, variables) if node is not None else None
            if directive.name == "include" and flag is not True:
                return False
            if directive.name == "skip" and flag is True:
                return False
    return True


def collect_fields(selection_set, object_type, fragments, variables,
                   visited: set | None = None) -> dict:
    """Group fields by response key, expanding fragments (spec CollectFields)."""
    grouped: dict[str, list[Field]] = {}
    visited = set() if visited is None else visited
    for sel in selection_set:
        if not _directives_allow(sel.directives, variables):
            continue
        if isinstance(sel, Field):
            grouped.setdefault(sel.response_key, []).append(sel)
        elif isinstance(sel, InlineFragment):
            if sel.type_condition is None or sel.type_condition == object_type.name:
                _merge(grouped, collect_fields(
                    sel.selection_set, object_type, fragments, variables, visited))
        elif isinstance(sel, FragmentSpread):
            if sel.name in visited:
                continue
            frag = fragments.get(sel.name)
            if frag is None:
                continue  # validation reports this
            if frag.type_condition != object_type.name:
                continue
            _merge(grouped, collect_fields(
                frag.selection_set, object_type, fragments, variables,
                visited | {sel.name}))
    return grouped


def _merge(target: dict, source: dict) -> None:
    for key, fields in source.items():
        target.setdefault(key, []).extend(fields)


# --------------------------------------------------------------------------
# Execution
# --------------------------------------------------------------------------

class _Executor:
    def __init__(self, schema: Schema, fragments: dict, variables: dict, context):
        self.schema = schema
        self.fragments = fragments
        self.variables = variables
        self.context = context
        self.errors: list[GraphQLError] = []

    def execute_selection_set(self, selection_set, object_type, parent, path) -> dict:
        grouped = collect_fields(selection_set, object_type, self.fragments, self.variables)
        result: dict = {}
        for response_key, field_nodes in grouped.items():
            field_node = field_nodes[0]
            field_path = path + [response_key]
            if field_node.name == "__typename":
                result[response_key] = object_type.name
                continue
            field_def = object_type.fields[field_node.name]
            try:
                args = coerce_arguments(field_node, field_def, self.variables)
                resolved = self._resolve(field_def, parent, args, field_node.name)
                # Merge sub-selection sets of all nodes sharing this key.
                merged: list = []
                for node in field_nodes:
                    merged.extend(node.selection_set or [])
                result[response_key] = self._complete_value(
                    field_def.type_node, merged, resolved, field_path)
            except _NullPropagation:
                # A non-null descendant failed; this field becomes null.
                # Bubble further only if this field itself is non-null.
                if isinstance(field_def.type_node, NonNullType):
                    raise
                result[response_key] = None
            except GraphQLError as err:
                if err.path is None:
                    err.path = field_path
                self.errors.append(err)
                if isinstance(field_def.type_node, NonNullType):
                    raise _NullPropagation() from err
                result[response_key] = None
            except Exception as err:  # resolver raised
                self.errors.append(GraphQLError(str(err) or err.__class__.__name__, field_path))
                if isinstance(field_def.type_node, NonNullType):
                    raise _NullPropagation() from err
                result[response_key] = None
        return result

    def _resolve(self, field_def, parent, args, field_name):
        if field_def.resolver is not None:
            return field_def.resolver(parent, args, self.context)
        if parent is None:
            return None
        value = parent.get(field_name) if isinstance(parent, dict) else getattr(parent, field_name, None)
        return value() if callable(value) else value

    def _complete_value(self, type_node, selection_set, result, path):
        if isinstance(type_node, NonNullType):
            completed = self._complete_value(type_node.of_type, selection_set, result, path)
            if completed is None:
                # Only record an error here if the null did not already come
                # with one (e.g. resolver returned None without raising).
                raise GraphQLError(
                    f"Cannot return null for non-nullable field at path "
                    f"'{'.'.join(str(p) for p in path)}'", path)
            return completed
        if result is None:
            return None
        if isinstance(type_node, ListType):
            if not isinstance(result, (list, tuple)):
                raise GraphQLError(
                    f"Expected a list at path '{'.'.join(str(p) for p in path)}'", path)
            completed_items = []
            for index, item in enumerate(result):
                try:
                    completed_items.append(self._complete_value(
                        type_node.of_type, selection_set, item, path + [index]))
                except _NullPropagation:
                    if isinstance(type_node.of_type, NonNullType):
                        raise
                    completed_items.append(None)
                except GraphQLError as err:
                    if err.path is None:
                        err.path = path + [index]
                    self.errors.append(err)
                    if isinstance(type_node.of_type, NonNullType):
                        raise _NullPropagation() from err
                    completed_items.append(None)
            return completed_items
        # Named type
        if type_node.name in SCALARS:
            return self._serialize_scalar(type_node.name, result, path)
        object_type = self.schema.get_type(type_node.name)
        return self.execute_selection_set(selection_set, object_type, result, path)

    @staticmethod
    def _serialize_scalar(name: str, value, path):
        if name == "Int":
            if isinstance(value, bool) or not isinstance(value, int):
                raise GraphQLError(f"Int cannot represent non-integer value: {value!r}", path)
            return value
        if name == "Float":
            if isinstance(value, bool) or not isinstance(value, (int, float)):
                raise GraphQLError(f"Float cannot represent non numeric value: {value!r}", path)
            return float(value)
        if name == "String":
            if not isinstance(value, str):
                raise GraphQLError(f"String cannot represent a non string value: {value!r}", path)
            return value
        if name == "Boolean":
            if not isinstance(value, bool):
                raise GraphQLError(f"Boolean cannot represent a non boolean value: {value!r}", path)
            return value
        if name == "ID":
            if isinstance(value, bool) or not isinstance(value, (str, int)):
                raise GraphQLError(f"ID cannot represent value: {value!r}", path)
            return str(value)
        return value


def execute(schema: Schema, document, variables: dict | None = None,
            context=None, operation_name: str | None = None) -> dict:
    """Validate and execute a document (source string or parsed Document).

    Returns ``{"data": ...}`` plus ``"errors": [...]`` when errors occurred.
    Validation / variable-coercion failures return ``data: None``.
    """
    if isinstance(document, str):
        document = parse(document)

    validation_errors = validate(document, schema)
    if validation_errors:
        return {"data": None, "errors": [e.to_dict() for e in validation_errors]}

    operations = document.operations
    if operation_name is not None:
        operation = next((op for op in operations if op.name == operation_name), None)
        if operation is None:
            return {"data": None,
                    "errors": [{"message": f"Unknown operation named '{operation_name}'"}]}
    elif len(operations) == 1:
        operation = operations[0]
    else:
        return {"data": None, "errors": [{
            "message": "Operation name is required when the document "
                       "contains multiple operations"}]}

    try:
        coerced_variables = coerce_variables(operation, variables)
    except GraphQLError as err:
        return {"data": None, "errors": [err.to_dict()]}

    root_type = schema.root_type(operation.operation)
    executor = _Executor(schema, document.fragments, coerced_variables, context)
    try:
        data = executor.execute_selection_set(operation.selection_set, root_type, None, [])
    except _NullPropagation:
        data = None
    response: dict = {"data": data}
    if executor.errors:
        response["errors"] = [e.to_dict() for e in executor.errors]
    return response
