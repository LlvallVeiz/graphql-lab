"""Validation pass, run before execution.

Implemented rules (a practical subset of the spec's validation section):

- operation names must be unique; an anonymous operation must be alone
- fragment names must be unique
- every field must exist on its parent type; scalar fields must not have a
  selection set and object fields must have one
- arguments must be known, required arguments must be present
- fragment spreads must refer to defined fragments, type conditions must
  name known object types, and fragment spreads must not form cycles
- every variable used (including inside fragments, transitively) must be
  defined by the operation, and every defined variable must be used
- only @include / @skip directives, each with a required ``if:`` argument
"""
from __future__ import annotations

from dataclasses import dataclass

from .parser import (
    Document, Field, FragmentSpread, InlineFragment, ListValue, NonNullType,
    ObjectValue, Variable, named_type_of,
)
from .schema import SCALARS, NO_DEFAULT, Schema


@dataclass
class ValidationError:
    message: str

    def to_dict(self) -> dict:
        return {"message": self.message}


def _variables_in_value(value, out: set) -> None:
    if isinstance(value, Variable):
        out.add(value.name)
    elif isinstance(value, ListValue):
        for item in value.values:
            _variables_in_value(item, out)
    elif isinstance(value, ObjectValue):
        for item in value.fields.values():
            _variables_in_value(item, out)


def _variables_in_directives(directives, out: set) -> None:
    for directive in directives:
        for argument in directive.arguments:
            _variables_in_value(argument.value, out)


def validate(document: Document, schema: Schema) -> list[ValidationError]:
    errors: list[ValidationError] = []
    operations = document.operations
    fragments = document.fragments

    # -- operation / fragment name uniqueness -------------------------------
    seen_names: set = set()
    for op in operations:
        if op.name is None:
            if len(operations) > 1:
                errors.append(ValidationError(
                    "Anonymous operation must be the only operation in the document"))
        elif op.name in seen_names:
            errors.append(ValidationError(f"Duplicate operation name '{op.name}'"))
        else:
            seen_names.add(op.name)
    frag_names = [d.name for d in document.definitions if hasattr(d, "type_condition")
                  and d.__class__.__name__ == "FragmentDefinition"]
    for name in sorted({n for n in frag_names if frag_names.count(n) > 1}):
        errors.append(ValidationError(f"Duplicate fragment name '{name}'"))

    # -- fragment cycles ------------------------------------------------------
    for name in fragments:
        _detect_cycle(name, fragments, [], errors, set())

    # -- per-operation checks -------------------------------------------------
    for op in operations:
        root = schema.root_type(op.operation)
        if root is None:
            errors.append(ValidationError(
                f"Schema does not define a {op.operation} root type"))
            continue
        _check_directives(op.directives, errors)
        used_variables: set = set()
        _validate_selection_set(op.selection_set, root, schema, fragments,
                                errors, used_variables, visited_fragments=set())
        defined = {v.name for v in op.variable_definitions}
        for name in sorted(used_variables - defined):
            errors.append(ValidationError(
                f"Variable '${name}' is not defined by operation"
                + (f" '{op.name}'" if op.name else "")))
        for name in sorted(defined - used_variables):
            errors.append(ValidationError(
                f"Variable '${name}' is defined but never used in operation"
                + (f" '{op.name}'" if op.name else "")))

    # Fragments never reached from an operation still get field checks
    # against their type condition, so typos surface in `validate`.
    for frag in fragments.values():
        obj = schema.get_type(frag.type_condition)
        if obj is None:
            errors.append(ValidationError(
                f"Unknown type '{frag.type_condition}' in fragment '{frag.name}'"))
            continue
        _check_directives(frag.directives, errors)
        _validate_selection_set(frag.selection_set, obj, schema, fragments,
                                errors, set(), visited_fragments={frag.name},
                                check_variables=False)

    # De-duplicate identical messages (fragment fields are visited twice).
    unique, seen = [], set()
    for err in errors:
        if err.message not in seen:
            seen.add(err.message)
            unique.append(err)
    return unique


def _detect_cycle(name, fragments, stack, errors, reported):
    if name in stack:
        cycle = stack[stack.index(name):] + [name]
        message = "Fragment cycle detected: " + " -> ".join(cycle)
        key = frozenset(cycle)
        if key not in reported:
            reported.add(key)
            errors.append(ValidationError(message))
        return
    frag = fragments.get(name)
    if frag is None:
        return
    stack.append(name)
    for spread in _spreads_in(frag.selection_set):
        _detect_cycle(spread, fragments, stack, errors, reported)
    stack.pop()


def _spreads_in(selection_set) -> list:
    names = []
    for sel in selection_set:
        if isinstance(sel, FragmentSpread):
            names.append(sel.name)
        elif isinstance(sel, (Field, InlineFragment)) and sel.selection_set:
            names.extend(_spreads_in(sel.selection_set))
    return names


def _check_directives(directives, errors) -> None:
    for directive in directives:
        if directive.name not in ("include", "skip"):
            errors.append(ValidationError(f"Unknown directive '@{directive.name}'"))
            continue
        arg_names = {a.name for a in directive.arguments}
        if "if" not in arg_names:
            errors.append(ValidationError(
                f"Directive '@{directive.name}' requires argument 'if'"))
        for extra in sorted(arg_names - {"if"}):
            errors.append(ValidationError(
                f"Unknown argument '{extra}' on directive '@{directive.name}'"))


def _validate_selection_set(selection_set, parent_type, schema, fragments,
                            errors, used_variables, visited_fragments,
                            check_variables=True) -> None:
    for sel in selection_set:
        _check_directives(sel.directives, errors)
        if check_variables:
            _variables_in_directives(sel.directives, used_variables)

        if isinstance(sel, FragmentSpread):
            frag = fragments.get(sel.name)
            if frag is None:
                errors.append(ValidationError(f"Unknown fragment '{sel.name}'"))
                continue
            if sel.name in visited_fragments:
                continue  # cycle already reported; do not recurse forever
            target = schema.get_type(frag.type_condition)
            if target is None:
                errors.append(ValidationError(
                    f"Unknown type '{frag.type_condition}' in fragment '{frag.name}'"))
                continue
            _validate_selection_set(
                frag.selection_set, target, schema, fragments, errors,
                used_variables, visited_fragments | {sel.name}, check_variables)
            continue

        if isinstance(sel, InlineFragment):
            target = parent_type
            if sel.type_condition is not None:
                target = schema.get_type(sel.type_condition)
                if target is None:
                    errors.append(ValidationError(
                        f"Unknown type '{sel.type_condition}' in inline fragment"))
                    continue
            _validate_selection_set(
                sel.selection_set, target, schema, fragments, errors,
                used_variables, visited_fragments, check_variables)
            continue

        # Field
        if check_variables:
            for argument in sel.arguments:
                _variables_in_value(argument.value, used_variables)
        if sel.name == "__typename":
            if sel.selection_set:
                errors.append(ValidationError(
                    "Field '__typename' of type 'String!' must not have a selection set"))
            continue
        fdef = parent_type.fields.get(sel.name)
        if fdef is None:
            errors.append(ValidationError(
                f"Cannot query field '{sel.name}' on type '{parent_type.name}'"))
            continue

        provided = {a.name for a in sel.arguments}
        for extra in sorted(provided - set(fdef.args)):
            errors.append(ValidationError(
                f"Unknown argument '{extra}' on field '{parent_type.name}.{sel.name}'"))
        for arg_name, arg_def in fdef.args.items():
            if (arg_name not in provided
                    and isinstance(arg_def.type_node, NonNullType)
                    and arg_def.default is NO_DEFAULT):
                errors.append(ValidationError(
                    f"Field '{sel.name}' argument '{arg_name}' of type "
                    f"'{arg_def.type}' is required"))

        named = named_type_of(fdef.type_node)
        if named in SCALARS:
            if sel.selection_set:
                errors.append(ValidationError(
                    f"Field '{sel.name}' of type '{fdef.type}' must not have a selection set"))
        else:
            if not sel.selection_set:
                errors.append(ValidationError(
                    f"Field '{sel.name}' of type '{fdef.type}' must have a selection set"))
            else:
                _validate_selection_set(
                    sel.selection_set, schema.get_type(named), schema, fragments,
                    errors, used_variables, visited_fragments, check_variables)
