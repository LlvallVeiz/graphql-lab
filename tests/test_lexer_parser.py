import unittest

from graphql_lab.lexer import GraphQLSyntaxError, tokenize
from graphql_lab.parser import (
    BooleanValue, EnumValue, Field, FloatValue, FragmentSpread, InlineFragment,
    IntValue, ListType, ListValue, NonNullType, NullValue, ObjectValue,
    StringValue, Variable, parse, type_to_string,
)


class LexerTests(unittest.TestCase):
    def kinds(self, source):
        return [(t.kind, t.value) for t in tokenize(source)]

    def test_names_and_punctuators(self):
        self.assertEqual(
            self.kinds("{ user(id: 1) { name } }"),
            [("{", "{"), ("NAME", "user"), ("(", "("), ("NAME", "id"),
             (":", ":"), ("INT", "1"), (")", ")"), ("{", "{"),
             ("NAME", "name"), ("}", "}"), ("}", "}"), ("EOF", "")])

    def test_commas_and_comments_are_insignificant(self):
        self.assertEqual([k for k, _ in self.kinds("# hi\n{ a, b }")],
                         ["{", "NAME", "NAME", "}", "EOF"])

    def test_spread_and_directive_tokens(self):
        self.assertIn(("...", "..."), self.kinds("{ ...F @skip(if: true) }"))
        self.assertIn(("@", "@"), self.kinds("{ a @skip(if: true) }"))

    def test_int_float_exponent(self):
        toks = tokenize("1 -2 3.5 1e3 -1.5e-2")
        self.assertEqual([(t.kind, t.value) for t in toks[:-1]],
                         [("INT", "1"), ("INT", "-2"), ("FLOAT", "3.5"),
                          ("FLOAT", "1e3"), ("FLOAT", "-1.5e-2")])

    def test_string_escapes_and_unicode(self):
        toks = tokenize(r'"a\nb\"c\u0041"')
        self.assertEqual(toks[0].value, 'a\nb"cA')

    def test_block_string_dedent(self):
        toks = tokenize('"""\n  hello\n    world\n  """')
        self.assertEqual(toks[0].value, "hello\n  world")

    def test_invalid_character_raises_with_position(self):
        with self.assertRaises(GraphQLSyntaxError) as cm:
            tokenize("{ a % }")
        self.assertEqual(cm.exception.line, 1)

    def test_unterminated_string_raises(self):
        with self.assertRaises(GraphQLSyntaxError):
            tokenize('"abc')

    def test_invalid_number_raises(self):
        with self.assertRaises(GraphQLSyntaxError):
            tokenize("1.")


class ParserTests(unittest.TestCase):
    def test_anonymous_shorthand(self):
        doc = parse("{ posts { id } }")
        op = doc.operations[0]
        self.assertEqual(op.operation, "query")
        self.assertIsNone(op.name)
        self.assertEqual(op.selection_set[0].name, "posts")

    def test_named_mutation_with_variables_and_defaults(self):
        doc = parse("mutation Make($title: String!, $limit: Int = 3, $ids: [ID!]!) { x }")
        op = doc.operations[0]
        self.assertEqual((op.operation, op.name), ("mutation", "Make"))
        self.assertEqual([v.name for v in op.variable_definitions],
                         ["title", "limit", "ids"])
        self.assertEqual(type_to_string(op.variable_definitions[0].type), "String!")
        self.assertEqual(type_to_string(op.variable_definitions[2].type), "[ID!]!")
        self.assertEqual(op.variable_definitions[1].default_value.value, 3)

    def test_alias_and_arguments_all_value_kinds(self):
        doc = parse('{ me: user(id: 1, score: 1.5, tag: "x", ok: true, '
                    'gone: null, role: ADMIN, ids: [1, 2], '
                    'filter: {q: "hi"}, ref: $id) { name } }')
        f = doc.operations[0].selection_set[0]
        self.assertIsInstance(f, Field)
        self.assertEqual((f.alias, f.name, f.response_key), ("me", "user", "me"))
        values = {a.name: a.value for a in f.arguments}
        self.assertIsInstance(values["id"], IntValue)
        self.assertIsInstance(values["score"], FloatValue)
        self.assertIsInstance(values["tag"], StringValue)
        self.assertIsInstance(values["ok"], BooleanValue)
        self.assertIsInstance(values["gone"], NullValue)
        self.assertIsInstance(values["role"], EnumValue)
        self.assertIsInstance(values["ids"], ListValue)
        self.assertIsInstance(values["filter"], ObjectValue)
        self.assertIsInstance(values["ref"], Variable)

    def test_fragment_spread_and_definition(self):
        doc = parse("{ post { ...Bits } } fragment Bits on Post { id title }")
        spread = doc.operations[0].selection_set[0].selection_set[0]
        self.assertIsInstance(spread, FragmentSpread)
        self.assertEqual(doc.fragments["Bits"].type_condition, "Post")
        self.assertEqual(len(doc.fragments["Bits"].selection_set), 2)

    def test_inline_fragment_with_and_without_type_condition(self):
        doc = parse("{ post { ... on Post { id } ... { title } } }")
        sels = doc.operations[0].selection_set[0].selection_set
        self.assertIsInstance(sels[0], InlineFragment)
        self.assertEqual(sels[0].type_condition, "Post")
        self.assertIsNone(sels[1].type_condition)

    def test_directives_parsed(self):
        doc = parse("{ a @include(if: $x) b @skip(if: true) }")
        sels = doc.operations[0].selection_set
        self.assertEqual(sels[0].directives[0].name, "include")
        self.assertEqual(sels[1].directives[0].name, "skip")

    def test_nested_list_nonnull_type(self):
        doc = parse("query($x: [[Int!]!]!) { a }")
        t = doc.operations[0].variable_definitions[0].type
        self.assertIsInstance(t, NonNullType)
        self.assertIsInstance(t.of_type, ListType)
        self.assertEqual(type_to_string(t), "[[Int!]!]!")

    def test_syntax_error_on_missing_brace(self):
        with self.assertRaises(GraphQLSyntaxError):
            parse("{ posts { id }")

    def test_subscription_rejected(self):
        with self.assertRaises(GraphQLSyntaxError):
            parse("subscription { tick }")

    def test_variable_not_allowed_in_default(self):
        with self.assertRaises(GraphQLSyntaxError):
            parse("query($x: Int = $y) { a }")


if __name__ == "__main__":
    unittest.main()
