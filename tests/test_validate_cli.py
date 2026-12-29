import contextlib
import io
import json
import subprocess
import sys
import unittest

from graphql_lab import build_demo_schema, execute, parse, validate
from graphql_lab.cli import main


class ValidationTests(unittest.TestCase):
    def setUp(self):
        self.schema = build_demo_schema()

    def messages(self, source):
        return [e.message for e in validate(parse(source), self.schema)]

    def test_valid_document_has_no_errors(self):
        self.assertEqual(self.messages("{ posts { id title author { name } } }"), [])

    def test_unknown_field(self):
        msgs = self.messages("{ posts { nope } }")
        self.assertTrue(any("Cannot query field 'nope' on type 'Post'" in m for m in msgs))

    def test_unknown_root_field(self):
        msgs = self.messages("{ nope }")
        self.assertTrue(any("on type 'Query'" in m for m in msgs))

    def test_unknown_fragment_spread(self):
        msgs = self.messages("{ posts { ...Missing } }")
        self.assertTrue(any("Unknown fragment 'Missing'" in m for m in msgs))

    def test_fragment_cycle(self):
        msgs = self.messages(
            "{ post(id: \"10\") { ...A } } "
            "fragment A on Post { id ...B } fragment B on Post { title ...A }")
        self.assertTrue(any("Fragment cycle" in m for m in msgs), msgs)

    def test_self_referencing_fragment_cycle(self):
        msgs = self.messages(
            "{ post(id: \"10\") { ...A } } fragment A on Post { id ...A }")
        self.assertTrue(any("Fragment cycle" in m for m in msgs), msgs)

    def test_undefined_variable(self):
        msgs = self.messages("{ post(id: $id) { title } }")
        self.assertTrue(any("Variable '$id' is not defined" in m for m in msgs))

    def test_undefined_variable_inside_fragment(self):
        msgs = self.messages(
            "{ posts { ...F } } fragment F on Post { id @include(if: $show) }")
        self.assertTrue(any("Variable '$show' is not defined" in m for m in msgs))

    def test_unused_variable(self):
        msgs = self.messages("query($x: Int) { posts { id } }")
        self.assertTrue(any("never used" in m for m in msgs))

    def test_duplicate_operation_names(self):
        msgs = self.messages("query A { posts { id } } query A { users { id } }")
        self.assertTrue(any("Duplicate operation name 'A'" in m for m in msgs))

    def test_anonymous_operation_must_be_alone(self):
        msgs = self.messages("{ posts { id } } query B { users { id } }")
        self.assertTrue(any("Anonymous operation" in m for m in msgs))

    def test_missing_required_argument(self):
        msgs = self.messages("{ post { title } }")
        self.assertTrue(any("argument 'id'" in m and "required" in m for m in msgs))

    def test_unknown_argument(self):
        msgs = self.messages('{ post(id: "10", bogus: 1) { title } }')
        self.assertTrue(any("Unknown argument 'bogus'" in m for m in msgs))

    def test_scalar_must_not_have_selection_set(self):
        msgs = self.messages('{ post(id: "10") { title { x } } }')
        self.assertTrue(any("must not have a selection set" in m for m in msgs))

    def test_object_must_have_selection_set(self):
        msgs = self.messages('{ post(id: "10") }')
        self.assertTrue(any("must have a selection set" in m for m in msgs))

    def test_unknown_directive(self):
        msgs = self.messages("{ posts { id @cached } }")
        self.assertTrue(any("Unknown directive '@cached'" in m for m in msgs))

    def test_directive_requires_if(self):
        msgs = self.messages("{ posts { id @include } }")
        self.assertTrue(any("requires argument 'if'" in m for m in msgs))

    def test_unknown_type_condition(self):
        msgs = self.messages("{ posts { ... on Nope { id } } }")
        self.assertTrue(any("Unknown type 'Nope'" in m for m in msgs))

    def test_validation_failure_blocks_execution(self):
        result = execute(self.schema, "{ posts { nope } }")
        self.assertIsNone(result["data"])
        self.assertTrue(result["errors"])


class CliTests(unittest.TestCase):
    def run_cli(self, argv):
        buffer = io.StringIO()
        with contextlib.redirect_stdout(buffer):
            code = main(argv)
        return code, buffer.getvalue()

    def test_cli_demo(self):
        code, out = self.run_cli(["demo"])
        self.assertEqual(code, 0)
        self.assertIn("GraphQL from scratch", out)
        self.assertIn("createPost", out)

    def test_cli_query_with_vars(self):
        code, out = self.run_cli(
            ["query", "query($id: ID!) { post(id: $id) { title } }",
             "--vars", '{"id": "11"}'])
        self.assertEqual(code, 0)
        self.assertEqual(json.loads(out)["data"]["post"]["title"],
                         "Piezo tiles, revisited")

    def test_cli_query_validation_error_exit_code(self):
        code, out = self.run_cli(["query", "{ nope }"])
        self.assertEqual(code, 1)
        self.assertIn("errors", json.loads(out))

    def test_cli_validate_ok_and_bad(self):
        code, out = self.run_cli(["validate", "{ posts { id } }"])
        self.assertEqual((code, json.loads(out)["valid"]), (0, True))
        code, out = self.run_cli(["validate", "{ posts { nope } }"])
        self.assertEqual((code, json.loads(out)["valid"]), (1, False))

    def test_cli_module_entrypoint_subprocess(self):
        proc = subprocess.run(
            [sys.executable, "-m", "graphql_lab", "query", "{ users { name } }"],
            capture_output=True, text=True, timeout=30)
        self.assertEqual(proc.returncode, 0, proc.stderr)
        self.assertIn("Rivaldy", proc.stdout)


if __name__ == "__main__":
    unittest.main()
