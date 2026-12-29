"""Command line interface.

    python3 -m graphql_lab demo
    python3 -m graphql_lab query '<graphql>' [--vars '{"id": "1"}']
    python3 -m graphql_lab validate '<graphql>'
"""
from __future__ import annotations

import argparse
import json
import sys

from .demo import DEMO_QUERIES, build_demo_schema
from .execute import execute
from .lexer import GraphQLSyntaxError
from .parser import parse
from .validate import validate


def _print_json(payload) -> None:
    print(json.dumps(payload, indent=2, ensure_ascii=False))


def main(argv: list | None = None) -> int:
    parser = argparse.ArgumentParser(prog="graphql_lab",
                                     description="GraphQL execution engine (from scratch) — demo blog schema")
    sub = parser.add_subparsers(dest="command", required=True)
    sub.add_parser("demo", help="run the built-in demo queries")
    query_parser = sub.add_parser("query", help="execute a GraphQL document")
    query_parser.add_argument("document")
    query_parser.add_argument("--vars", default=None, help="variables as a JSON object")
    query_parser.add_argument("--operation", default=None, help="operation name to execute")
    validate_parser = sub.add_parser("validate", help="validate a GraphQL document")
    validate_parser.add_argument("document")
    args = parser.parse_args(argv)

    schema = build_demo_schema()

    if args.command == "demo":
        for title, document, variables in DEMO_QUERIES:
            print(f"== {title} ==")
            print(document)
            if variables:
                print(f"variables: {json.dumps(variables)}")
            _print_json(execute(schema, document, variables))
            print()
        return 0

    if args.command == "validate":
        try:
            document = parse(args.document)
        except GraphQLSyntaxError as err:
            _print_json({"valid": False, "errors": [{"message": str(err)}]})
            return 1
        errors = validate(document, schema)
        _print_json({"valid": not errors,
                     "errors": [e.to_dict() for e in errors]})
        return 0 if not errors else 1

    # query
    variables = None
    if args.vars is not None:
        try:
            variables = json.loads(args.vars)
        except json.JSONDecodeError as err:
            print(f"Invalid --vars JSON: {err}", file=sys.stderr)
            return 2
        if not isinstance(variables, dict):
            print("--vars must be a JSON object", file=sys.stderr)
            return 2
    try:
        result = execute(schema, args.document, variables,
                         operation_name=args.operation)
    except GraphQLSyntaxError as err:
        _print_json({"data": None, "errors": [{"message": str(err)}]})
        return 1
    _print_json(result)
    return 1 if result.get("errors") else 0


if __name__ == "__main__":  # pragma: no cover
    raise SystemExit(main())
