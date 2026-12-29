# graphql-lab

A GraphQL execution engine built from scratch in pure Python 3.12
(standard library only — no dependencies). It implements the core pipeline
of a GraphQL server: **lexer → parser (AST) → validation → execution**,
following the GraphQL specification's execution and null-propagation rules
for the supported subset below. A small in-memory blog schema
(User / Post / Comment) is included as a demo.

## Quick start

```bash
python3 -m graphql_lab demo
python3 -m graphql_lab query '{ posts { id title author { name } } }'
python3 -m graphql_lab query 'query($id: ID!) { post(id: $id) { title likes } }' --vars '{"id": "10"}'
python3 -m graphql_lab validate '{ posts { nope } }'
python3 -m unittest discover -s tests -v
```

Example output:

```console
$ python3 -m graphql_lab query 'query($id: ID!) { post(id: $id) { title likes author { name } } }' --vars '{"id": "10"}'
{
  "data": {
    "post": {
      "title": "GraphQL from scratch",
      "likes": 7,
      "author": {
        "name": "Rivaldy"
      }
    }
  }
}
```

Partial data with an error path (a failing nullable field does not take
its siblings down):

```console
$ python3 -m graphql_lab query 'mutation { createPost(authorId: "99", title: "X") { id } likePost(id: "10") { likes } }'
{
  "data": {
    "createPost": null,
    "likePost": {
      "likes": 8
    }
  },
  "errors": [
    {
      "message": "Author '99' does not exist",
      "path": [
        "createPost"
      ]
    }
  ]
}
```

## Architecture

| Module | Responsibility |
| --- | --- |
| `graphql_lab/lexer.py` | Tokenizer: names, int/float, strings + block strings (with dedent), punctuators, `...`; skips whitespace, commas, comments; errors carry line/column. |
| `graphql_lab/parser.py` | Recursive-descent parser → AST dataclasses (operations, fragments, fields, directives, all value kinds, named/list/non-null types). |
| `graphql_lab/schema.py` | Programmatic schema: `ObjectType`, `field("String!", args, resolver)`, `arg("ID!")`; type references are strings like `"[Post!]!"`, checked at schema construction. |
| `graphql_lab/validate.py` | Pre-execution validation pass (rules listed below). |
| `graphql_lab/execute.py` | Variable/argument coercion, field collection & merging, resolution, scalar serialization, null propagation, error paths. |
| `graphql_lab/demo.py` | Demo blog schema + in-memory data + demo queries. |
| `graphql_lab/cli.py` | `demo` / `query` / `validate` subcommands. |

Resolvers receive `(parent, args, context)`. A field without a resolver
falls back to dict-key / attribute lookup on the parent value.

### Defining your own schema

```python
from graphql_lab import ObjectType, Schema, arg, execute, field

query = ObjectType("Query", {
    "greeting": field("String!", {"name": arg("String", default="world")},
                      lambda parent, args, ctx: f"hello {args['name']}"),
})
schema = Schema(query)
print(execute(schema, '{ greeting(name: "Rivaldy") }'))
# {'data': {'greeting': 'hello Rivaldy'}}
```

## Supported spec subset

- **Operations:** `query` and `mutation`, named or anonymous shorthand;
  operation selection by name when a document holds several operations.
- **Variables:** definitions with named/list/non-null types and constant
  default values; coercion with required/non-null checks, type checks, and
  list coercion (a single value is accepted where a list is expected).
- **Fields:** aliases, arguments of every value kind
  (int/float/string/bool/null/enum/list/object/variable), argument defaults,
  field merging for repeated response keys (including via fragments).
- **Fragments:** named definitions, spreads, inline fragments with or
  without a type condition.
- **Directives:** `@include(if:)` and `@skip(if:)` on fields, spreads, and
  inline fragments.
- **Execution:** `__typename`, context passed to resolvers, partial data,
  errors as `{message, path}`, and spec null propagation — a null or error
  in a non-null position bubbles to the nearest nullable parent (possibly
  making `data` itself `null`), including inside lists.
- **Validation:** unknown fields/arguments/directives/type conditions,
  unknown fragment spreads, fragment cycles, undefined variables (including
  inside fragments), unused variables, duplicate operation/fragment names,
  anonymous operation must be alone, missing required arguments, and
  selection-set shape (scalars must not have one, objects must).

## Explicit non-goals

- No subscriptions (rejected at parse time).
- No introspection schema (`__schema` / `__type`); only `__typename`.
- No interfaces or unions — fragment type conditions match concrete object
  types exactly.
- No SDL schema parsing; schemas are defined in Python. Enum and
  input-object argument types are declared by name via
  `Schema(..., input_types=[...])` and passed to resolvers as plain Python
  values (no per-field input validation).
- No custom scalar types, no `@defer`/`@stream`, no persisted queries,
  no HTTP transport — `execute()` is a plain function call.

## Demo schema

```
Query:    user(id: ID!): User        users: [User!]!
          posts(limit: Int = 10, authorId: ID): [Post!]!
          post(id: ID!): Post
Mutation: createPost(authorId: ID!, title: String!, body: String): Post
          likePost(id: ID!): Post
User:     id, name, email, posts
Post:     id, title, body, likes, author, comments
Comment:  id, body, author
```

`build_demo_schema()` returns fresh in-memory data on every call, so
mutations never leak between runs.

## Tests

77 unit tests (`unittest`, stdlib only) covering lexer tokens, parser
shapes, aliases, variables/defaults, fragments, directives, field merging,
list coercion, enum/object arguments, context, null propagation
(nullable vs non-null, objects and lists), resolver error paths,
validation errors, mutations, and CLI smoke tests:

```bash
python3 -m unittest discover -s tests -v
# Ran 77 tests ... OK
```
