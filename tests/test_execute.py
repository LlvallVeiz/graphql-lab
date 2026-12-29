import unittest

from graphql_lab import ObjectType, Schema, arg, build_demo_schema, execute, field


def build_lab_schema():
    """Small schema exercising errors, nullability, coercion, context."""
    def boom(parent, args, ctx):
        raise ValueError("kaboom")

    item = ObjectType("Item", {
        "name": field("String!"),
        "note": field("String"),
    })
    query = ObjectType("Query", {
        "greeting": field("String!", {"name": arg("String", default="world")},
                          lambda p, a, c: f"hello {a['name']}"),
        "maybe": field("String", resolver=boom),
        "must": field("String!", resolver=boom),
        "nothing": field("String", resolver=lambda p, a, c: None),
        "mustNothing": field("String!", resolver=lambda p, a, c: None),
        "item": field("Item", resolver=lambda p, a, c: {"name": None, "note": "n"}),
        "strictItem": field("Item!", resolver=lambda p, a, c: {"name": None, "note": "n"}),
        "items": field("[Item]", resolver=lambda p, a, c: [
            {"name": "a", "note": None}, {"name": None, "note": "x"},
            {"name": "c", "note": None}]),
        "strictItems": field("[Item!]!", resolver=lambda p, a, c: [
            {"name": "a", "note": None}, {"name": None, "note": "x"}]),
        "badNumbers": field("[Int!]", resolver=lambda p, a, c: [1, None, 3]),
        "nullableNumbers": field("[Int]", resolver=lambda p, a, c: [1, None, 3]),
        "echoIds": field("[ID!]!", {"ids": arg("[ID!]!")},
                         lambda p, a, c: a["ids"]),
        "find": field("String", {"filter": arg("Filter"), "status": arg("Status")},
                      lambda p, a, c: f"{a.get('status')}:{a.get('filter', {}).get('q')}"),
        "whoami": field("String", resolver=lambda p, a, c: (c or {}).get("user")),
        "ratio": field("Float", resolver=lambda p, a, c: 2),
    })
    return Schema(query, types=[item], input_types=["Filter", "Status"])


class DemoExecutionTests(unittest.TestCase):
    def setUp(self):
        self.schema = build_demo_schema()

    def test_anonymous_shorthand_nested(self):
        result = execute(self.schema, "{ user(id: \"1\") { name posts { title } } }")
        self.assertNotIn("errors", result)
        self.assertEqual(result["data"]["user"]["name"], "Rivaldy")
        self.assertEqual(len(result["data"]["user"]["posts"]), 2)

    def test_alias(self):
        result = execute(self.schema,
                         '{ a: post(id: "10") { title } b: post(id: "11") { title } }')
        self.assertEqual(result["data"]["a"]["title"], "GraphQL from scratch")
        self.assertEqual(result["data"]["b"]["title"], "Piezo tiles, revisited")

    def test_field_merging_same_response_key(self):
        result = execute(self.schema,
                         '{ post(id: "10") { id } post(id: "10") { title } }')
        self.assertEqual(result["data"]["post"],
                         {"id": "10", "title": "GraphQL from scratch"})

    def test_field_merging_via_fragment(self):
        result = execute(self.schema,
                         '{ post(id: "10") { id ...F } } '
                         'fragment F on Post { title id }')
        self.assertEqual(result["data"]["post"],
                         {"id": "10", "title": "GraphQL from scratch"})

    def test_fragment_and_inline_fragment(self):
        result = execute(self.schema,
                         '{ post(id: "10") { ... on Post { title } '
                         '... { likes } ... on User { name } } }')
        # Inline fragment on a non-matching type contributes nothing.
        self.assertEqual(result["data"]["post"],
                         {"title": "GraphQL from scratch", "likes": 7})

    def test_variables_and_default_argument(self):
        result = execute(self.schema,
                         "query($id: ID!) { post(id: $id) { title } posts { id } }",
                         {"id": "12"})
        self.assertEqual(result["data"]["post"]["title"], "Notes on MQTT")
        self.assertEqual(len(result["data"]["posts"]), 3)  # limit default 10

    def test_variable_default_value(self):
        result = execute(self.schema,
                         "query($limit: Int = 1) { posts(limit: $limit) { id } }")
        self.assertEqual(len(result["data"]["posts"]), 1)

    def test_argument_default_overridden(self):
        result = execute(self.schema, "{ posts(limit: 2) { id } }")
        self.assertEqual(len(result["data"]["posts"]), 2)

    def test_directive_include_true_and_false(self):
        query = ("query($show: Boolean!) { user(id: \"1\") "
                 "{ name email @include(if: $show) } }")
        shown = execute(self.schema, query, {"show": True})
        hidden = execute(self.schema, query, {"show": False})
        self.assertIn("email", shown["data"]["user"])
        self.assertNotIn("email", hidden["data"]["user"])

    def test_directive_skip(self):
        result = execute(self.schema,
                         '{ user(id: "1") { name email @skip(if: true) } }')
        self.assertEqual(result["data"]["user"], {"name": "Rivaldy"})

    def test_directive_on_fragment_spread(self):
        result = execute(self.schema,
                         '{ post(id: "10") { id ...F @skip(if: true) } } '
                         'fragment F on Post { title }')
        self.assertEqual(result["data"]["post"], {"id": "10"})

    def test_mutation_create_and_like(self):
        created = execute(self.schema,
                          'mutation { createPost(authorId: "1", title: "New") '
                          '{ id title likes } }')
        self.assertEqual(created["data"]["createPost"]["title"], "New")
        liked = execute(self.schema,
                        'mutation { likePost(id: "10") { likes } }')
        self.assertEqual(liked["data"]["likePost"]["likes"], 8)

    def test_mutation_error_partial_data(self):
        result = execute(self.schema,
                         'mutation { createPost(authorId: "99", title: "X") { id } '
                         'likePost(id: "10") { likes } }')
        self.assertIsNone(result["data"]["createPost"])
        self.assertEqual(result["data"]["likePost"]["likes"], 8)
        self.assertEqual(result["errors"][0]["path"], ["createPost"])

    def test_typename(self):
        result = execute(self.schema, '{ post(id: "10") { __typename id } }')
        self.assertEqual(result["data"]["post"]["__typename"], "Post")

    def test_multiple_operations_require_name(self):
        doc = "query A { posts { id } } query B { users { id } }"
        self.assertIn("errors", execute(self.schema, doc))
        result = execute(self.schema, doc, operation_name="B")
        self.assertEqual(len(result["data"]["users"]), 2)


class CoercionAndErrorTests(unittest.TestCase):
    def setUp(self):
        self.schema = build_lab_schema()

    def test_missing_required_variable(self):
        result = execute(self.schema, "query($id: ID!) { echoIds(ids: [$id]) }")
        self.assertIsNone(result["data"])
        self.assertIn("was not provided", result["errors"][0]["message"])

    def test_null_for_nonnull_variable(self):
        result = execute(self.schema, "query($name: String!) { greeting(name: $name) }",
                         {"name": None})
        self.assertIsNone(result["data"])
        self.assertIn("must not be null", result["errors"][0]["message"])

    def test_wrong_variable_type(self):
        result = execute(self.schema, "query($name: String!) { greeting(name: $name) }",
                         {"name": 42})
        self.assertIsNone(result["data"])
        self.assertIn("String cannot represent", result["errors"][0]["message"])

    def test_list_coercion_single_variable_value(self):
        result = execute(self.schema, "query($ids: [ID!]!) { echoIds(ids: $ids) }",
                         {"ids": "7"})
        self.assertEqual(result["data"]["echoIds"], ["7"])

    def test_list_coercion_single_literal_argument(self):
        result = execute(self.schema, '{ echoIds(ids: "7") }')
        self.assertEqual(result["data"]["echoIds"], ["7"])

    def test_list_argument_values_and_id_int_coercion(self):
        result = execute(self.schema, "{ echoIds(ids: [1, 2]) }")
        self.assertEqual(result["data"]["echoIds"], ["1", "2"])

    def test_enum_and_object_arguments(self):
        result = execute(self.schema, '{ find(status: OPEN, filter: {q: "hi"}) }')
        self.assertEqual(result["data"]["find"], "OPEN:hi")

    def test_context_passed_to_resolver(self):
        result = execute(self.schema, "{ whoami }", context={"user": "rivaldy"})
        self.assertEqual(result["data"]["whoami"], "rivaldy")

    def test_float_serializes_int_as_float(self):
        result = execute(self.schema, "{ ratio }")
        self.assertEqual(result["data"]["ratio"], 2.0)
        self.assertIsInstance(result["data"]["ratio"], float)

    def test_nullable_resolver_error_partial_data(self):
        result = execute(self.schema, "{ maybe greeting }")
        self.assertIsNone(result["data"]["maybe"])
        self.assertEqual(result["data"]["greeting"], "hello world")
        self.assertEqual(result["errors"][0],
                         {"message": "kaboom", "path": ["maybe"]})

    def test_nonnull_resolver_error_nulls_root(self):
        result = execute(self.schema, "{ must greeting }")
        self.assertIsNone(result["data"])
        self.assertEqual(result["errors"][0]["path"], ["must"])

    def test_nullable_null_is_fine(self):
        result = execute(self.schema, "{ nothing }")
        self.assertEqual(result, {"data": {"nothing": None}})

    def test_nonnull_null_propagates_to_root(self):
        result = execute(self.schema, "{ mustNothing greeting }")
        self.assertIsNone(result["data"])
        self.assertEqual(result["errors"][0]["path"], ["mustNothing"])
        self.assertIn("Cannot return null", result["errors"][0]["message"])

    def test_nonnull_child_nulls_nullable_parent_only(self):
        result = execute(self.schema, "{ item { name note } greeting }")
        self.assertIsNone(result["data"]["item"])
        self.assertEqual(result["data"]["greeting"], "hello world")
        self.assertEqual(result["errors"][0]["path"], ["item", "name"])

    def test_nonnull_child_of_nonnull_parent_nulls_root(self):
        result = execute(self.schema, "{ strictItem { name } greeting }")
        self.assertIsNone(result["data"])
        self.assertEqual(result["errors"][0]["path"], ["strictItem", "name"])

    def test_null_in_nullable_list_items(self):
        result = execute(self.schema, "{ items { name } }")
        self.assertEqual(result["data"]["items"],
                         [{"name": "a"}, None, {"name": "c"}])
        self.assertEqual(result["errors"][0]["path"], ["items", 1, "name"])

    def test_null_in_nonnull_list_items_nulls_list(self):
        result = execute(self.schema, "{ strictItems { name } greeting }")
        self.assertIsNone(result["data"])  # [Item!]! is itself non-null
        self.assertEqual(result["errors"][0]["path"], ["strictItems", 1, "name"])

    def test_null_scalar_in_nonnull_list(self):
        result = execute(self.schema, "{ badNumbers greeting }")
        self.assertIsNone(result["data"]["badNumbers"])
        self.assertEqual(result["data"]["greeting"], "hello world")
        self.assertEqual(result["errors"][0]["path"], ["badNumbers", 1])

    def test_null_scalar_in_nullable_list(self):
        result = execute(self.schema, "{ nullableNumbers }")
        self.assertEqual(result["data"]["nullableNumbers"], [1, None, 3])
        self.assertNotIn("errors", result)


if __name__ == "__main__":
    unittest.main()
