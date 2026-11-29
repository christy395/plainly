#!/usr/bin/env python3
"""Regression tests for Plainly's independent core bytecode backend."""
import hashlib
import os
import struct
import tempfile
import unittest

import plainly_core as core
import plainly_core_bytecode as bytecode


class CoreBytecodeTests(unittest.TestCase):
    def assertBothBackends(self, source, expected):
        self.assertEqual(core.run_source(source), expected)
        self.assertEqual(bytecode.run_source(source), expected)

    def test_standard_library_helpers_match_interpreter(self):
        source = (
            'say uppercase("plainly")\n'
            'say lowercase("HELLO")\n'
            'say trim("  hello  ")\n'
            'say contains("plainly language", "language")\n'
            'say starts_with("plainly", "plain")\n'
            'say ends_with("plainly", "ly")\n'
            'say join(split("red,green,blue", ","), " | ")\n'
            'say round(2.6)\nsay floor(2.9)\nsay ceil(2.1)\n'
        )
        expected = "PLAINLY\nhello\nhello\nyes\nyes\nyes\nred | green | blue\n3\n2\n3\n"
        self.assertBothBackends(source, expected)

    def test_bytecode_split_rejects_empty_separator(self):
        with self.assertRaisesRegex(core.PlainlyCoreError, "separator cannot be empty"):
            bytecode.run_source('say split("abc", "")\n')

    def test_typed_variables_work_in_both_backends(self):
        source = 'let score as number be 10\nset score to score plus 5\nsay score\n'
        self.assertBothBackends(source, "15\n")

    def test_typed_variables_reject_wrong_values_in_bytecode_backend(self):
        source = 'let score as number be 10\nset score to "ten"\n'
        with self.assertRaisesRegex(core.PlainlyCoreError, "cannot assign text to number"):
            bytecode.run_source(source)

    def test_typed_variable_runtime_check_in_bytecode_backend(self):
        source = (
            "define identity(value) do\nreturn value\nend define\n"
            "let score as number be identity(10)\n"
            'set score to identity("ten")\n'
        )
        with self.assertRaisesRegex(core.PlainlyCoreError, "expected number but received text"):
            bytecode.run_source(source)

    def test_arithmetic_and_precedence(self):
        self.assertBothBackends("say (2 plus 3) times 4\nsay 2 ** 3 ** 2\n", "20\n512\n")

    def test_user_functions_compile_to_function_table(self):
        source = (
            "define add(a, b) do\n"
            "return a plus b\n"
            "end define\n"
            "say add(20, 22)\n"
        )
        program = bytecode.compile_source(source)
        self.assertIn("add", program["functions"])
        self.assertEqual(bytecode.VirtualMachine().run(program), "42\n")

    def test_multi_word_names_and_output_aliases(self):
        source = (
            "let player score be 10\n"
            "set player score to player score plus 5\n"
            "display player score\n"
        )
        self.assertBothBackends(source, "15\n")
        program = bytecode.compile_source(source)
        self.assertEqual(
            bytecode.VirtualMachine().run(bytecode.loads(bytecode.dumps(program))),
            "15\n",
        )

    def test_if_and_otherwise(self):
        self.assertBothBackends(
            "let score be 12\nif score is at least 10 then\nsay \"pass\"\notherwise\nsay \"fail\"\nend if\n",
            "pass\n",
        )

    def test_while_and_repeat(self):
        self.assertBothBackends(
            "let n be 0\nwhile n is less than 3 do\nset n to n plus 1\nend while\nrepeat 2 times do\nsay n\nend repeat\n",
            "3\n3\n",
        )

    def test_lists_and_builtins(self):
        self.assertBothBackends(
            "let values be [3, 8, 2]\nsay length(values)\nsay largest(values)\nsay smallest(values)\nsay sqrt(81)\n",
            "3\n8\n2\n9\n",
        )

    def test_at_list_builtin(self):
        source = """let names be ["Ada", "Linus", "Grace"]
say at(names, 1)
say at(names, 3)
"""
        self.assertBothBackends(source, "Ada\nGrace\n")

    def test_at_rejects_invalid_positions(self):
        cases = (
            ("""say at([1, 2], 0)
""", "outside the list"),
            ("""say at([1, 2], 3)
""", "outside the list"),
            ("""say at([1, 2], 1.5)
""", "whole-number"),
        )
        for source, message in cases:
            with self.subTest(source=source):
                with self.assertRaisesRegex(core.PlainlyCoreError, message):
                    bytecode.run_source(source)

    def test_short_circuit_and(self):
        self.assertBothBackends("say no and missing_name\nsay yes and yes\n", "no\nyes\n")

    def test_short_circuit_or(self):
        self.assertBothBackends("say yes or missing_name\nsay no or yes\nsay 2\n", "yes\nyes\n2\n")

    def test_boolean_operators_validate_right_operand(self):
        for source in ("say yes and 3\n", "say no or 3\n"):
            with self.subTest(source=source):
                with self.assertRaisesRegex(core.PlainlyCoreError, "yes/no"):
                    bytecode.run_source(source)

    def test_nested_repeat_and_conditionals(self):
        self.assertBothBackends(
            "let total be 0\nrepeat 2 times do\nrepeat 3 times do\nset total to total plus 1\nend repeat\nend repeat\nif total is equal to 6 then\nsay total\nend if\n",
            "6\n",
        )

    def test_unary_minus_rejects_non_numbers_cleanly(self):
        with self.assertRaisesRegex(core.PlainlyCoreError, "needs numbers"):
            bytecode.run_source('say -"text"\n')

    def test_duplicate_json_keys_are_rejected(self):
        payload = b'{"format":1,"format":1,"code":[["HALT"]]}'
        blob = bytecode.MAGIC + struct.pack(">HI", bytecode.VERSION, len(payload)) + hashlib.sha256(payload).digest() + payload
        with self.assertRaisesRegex(bytecode.CoreBytecodeError, "duplicate"):
            bytecode.loads(blob)

    def test_unicode(self):
        self.assertBothBackends('say "नमस्ते കേരളം"\n', "नमस्ते കേരളം\n")

    def test_division_by_zero(self):
        with self.assertRaisesRegex(core.PlainlyCoreError, "division by zero"):
            bytecode.run_source("say 4 divided by 0\n")

    def test_infinite_loop_is_bounded(self):
        program = bytecode.compile_source("while yes do\nsay \"x\"\nend while\n")
        with self.assertRaisesRegex(core.PlainlyCoreError, "step limit"):
            bytecode.VirtualMachine(max_steps=30).run(program)

    def test_binary_round_trip(self):
        program = bytecode.compile_source("let x be 7\nsay x times 6\n")
        blob = bytecode.dumps(program)
        self.assertEqual(bytecode.VirtualMachine().run(bytecode.loads(blob)), "42\n")

    def test_checksum_rejects_tampering(self):
        blob = bytearray(bytecode.dumps(bytecode.compile_source("say 1\n")))
        blob[-1] ^= 1
        with self.assertRaisesRegex(bytecode.CoreBytecodeError, "checksum"):
            bytecode.loads(blob)

    def test_unknown_opcode_rejected(self):
        program = bytecode.compile_source("say 1\n")
        program["code"][0][0] = "EXECUTE_PYTHON"
        with self.assertRaisesRegex(bytecode.CoreBytecodeError, "unknown instruction|invalid instruction"):
            bytecode.dumps(program)

    def test_non_text_opcode_is_rejected_cleanly(self):
        program = bytecode.compile_source("say 1\n")
        program["code"][0][0] = []
        with self.assertRaisesRegex(bytecode.CoreBytecodeError, "invalid instruction"):
            bytecode.dumps(program)

    def test_non_text_operator_is_rejected_cleanly(self):
        program = bytecode.compile_source("say 1 plus 2\n")
        for instruction in program["code"]:
            if instruction[0] == "BINARY":
                instruction[1] = []
                break
        with self.assertRaisesRegex(bytecode.CoreBytecodeError, "invalid binary operator"):
            bytecode.dumps(program)

    def test_invalid_jump_rejected(self):
        program = bytecode.compile_source("say 1\n")
        program["code"][0] = ["JUMP", 999999, 1]
        with self.assertRaisesRegex(bytecode.CoreBytecodeError, "outside the program"):
            bytecode.dumps(program)

    def test_repeat_budget_includes_empty_body(self):
        program = bytecode.compile_source("repeat 100000 times do\nend repeat\n")
        with self.assertRaisesRegex(core.PlainlyCoreError, "step limit"):
            bytecode.VirtualMachine(max_steps=30).run(program)

    def test_user_defined_functions_compile_and_execute(self):
        source = (
            "define double(value) do\n"
            "return value times 2\n"
            "end define\n"
            "define add(a, b) do\n"
            "return a plus b\n"
            "end define\n"
            "say add(double(10), 22)\n"
        )
        self.assertEqual(bytecode.run_source(source), "42\n")

    def test_recursive_function_works_in_bytecode(self):
        source = (
            "define factorial(n) do\n"
            "if n is at most 1 then\n"
            "return 1\n"
            "end if\n"
            "return n times factorial(n minus 1)\n"
            "end define\n"
            "say factorial(6)\n"
        )
        self.assertEqual(bytecode.run_source(source), "720\n")
        self.assertEqual(bytecode.run_source(source), core.run_source(source))

    def test_bytecode_function_argument_count_is_checked(self):
        source = "define add(a, b) do\nreturn a plus b\nend define\nsay add(1)\n"
        with self.assertRaisesRegex(core.PlainlyCoreError, "expects 2 inputs"):
            bytecode.run_source(source)

    def test_user_function_bytecode_binary_round_trip(self):
        source = (
            "define add(a, b) do\n"
            "return a plus b\n"
            "end define\n"
            "say add(19, 23)\n"
        )
        compiled = bytecode.compile_source(source)
        blob = bytecode.dumps(compiled)
        self.assertEqual(bytecode.VirtualMachine().run(bytecode.loads(blob)), "42\n")

    def test_bytecode_module_imports_compile_from_project_file(self):
        with tempfile.TemporaryDirectory() as folder:
            module = os.path.join(folder, "maths.plain")
            entry = os.path.join(folder, "main.plain")
            with open(module, "w", encoding="utf-8") as handle:
                handle.write("define double(value) do\nreturn value times 2\nend define\n")
            with open(entry, "w", encoding="utf-8") as handle:
                handle.write('import "maths.plain"\nsay double(21)\n')
            compiled = bytecode.Compiler().compile(core.parse_file(entry))
            self.assertEqual(bytecode.VirtualMachine().run(compiled), "42\n")
            artifact = os.path.join(folder, "main.core.pbc")
            bytecode.compile_file(entry, artifact)
            self.assertEqual(bytecode.run_file(artifact), "42\n")


    def test_legacy_format_one_bytecode_remains_loadable(self):
        legacy = {
            "format": 1,
            "code": [["CONST", 42, 1], ["SAY", 1], ["HALT"]],
        }
        blob = bytecode.dumps(legacy)
        self.assertEqual(bytecode.VirtualMachine().run(bytecode.loads(blob)), "42\n")


    def test_typed_function_signatures_work_in_both_backends(self):
        source = (
            "define add(a as number, b as number) returns number do\n"
            "return a plus b\nend define\nsay add(19, 23)\n"
        )
        self.assertBothBackends(source, "42\n")

    def test_typed_function_argument_and_return_checks_match(self):
        bad_argument = (
            "define identity(value as number) returns number do\n"
            "return value\nend define\nsay identity(\"ten\")\n"
        )
        bad_return = (
            "define answer() returns number do\n"
            "return \"ten\"\nend define\nsay answer()\n"
        )
        for source, message in ((bad_argument, "expected number but received text"),
                                (bad_return, "declares return type number but returns text")):
            with self.subTest(message=message):
                with self.assertRaisesRegex(core.PlainlyCoreError, message):
                    core.run_source(source)
                with self.assertRaisesRegex(core.PlainlyCoreError, message):
                    bytecode.run_source(source)

    def test_try_catch_matches_interpreter_and_bytecode_vm(self):
        source = (
            "try do\nsay 8 divided by 0\n"
            "catch issue do\nsay issue\nend try\n"
            "say \"recovered\"\n"
        )
        expected = "line 2: division by zero\nrecovered\n"
        self.assertBothBackends(source, expected)
        artifact = bytecode.loads(bytecode.dumps(bytecode.compile_source(source)))
        self.assertEqual(bytecode.VirtualMachine().run(artifact), expected)

    def test_nested_try_catch(self):
        source = (
            "try do\ntry do\nsay 1 divided by 0\n"
            "catch inner do\nsay \"inner\"\nend try\n"
            "say 2 divided by 0\n"
            "catch outer do\nsay \"outer\"\nend try\n"
        )
        self.assertBothBackends(source, "inner\nouter\n")

    def test_bytecode_v2_with_user_functions_remains_loadable(self):
        legacy = {
            "format": 2,
            "code": [["CONST", 42, 1], ["SAY", 1], ["HALT"]],
            "functions": {},
        }
        self.assertEqual(bytecode.VirtualMachine().run(bytecode.loads(bytecode.dumps(legacy))), "42\n")

    def test_bytecode_v2_user_function_instruction_remains_loadable(self):
        legacy = {
            "format": 2,
            "code": [
                ["CONST", 20, 1], ["CONST", 22, 1],
                ["CALL_USER", "add", 2, 1], ["SAY", 1], ["HALT"],
            ],
            "functions": {
                "add": {
                    "parameters": ["a", "b"],
                    "code": [
                        ["LOAD", "a", 2], ["LOAD", "b", 2],
                        ["BINARY", "+", 2], ["RETURN", 2],
                    ],
                },
            },
        }
        self.assertEqual(bytecode.VirtualMachine().run(bytecode.loads(bytecode.dumps(legacy))), "42\n")

    def test_bytecode_catch_variable_is_removed_after_handler(self):
        source = (
            "try do\nsay missing_name\n"
            "catch issue do\nsay issue\nend try\n"
            "say issue\n"
        )
        with self.assertRaisesRegex(core.PlainlyCoreError, "unknown name"):
            bytecode.run_source(source)

    def test_bytecode_try_restores_repeat_state_after_error(self):
        source = (
            "try do\nrepeat 2 times do\nsay 1 divided by 0\nend repeat\n"
            "catch issue do\nsay \"caught\"\nend try\n"
            "say \"after\"\n"
        )
        self.assertEqual(bytecode.run_source(source), "caught\nafter\n")



class CoreBytecodeRecordMilestoneTests(unittest.TestCase):
    def test_records_match_ast_interpreter_and_bytecode(self):
        source = ('let player as record be record("name", "Ada", "score", 42)\n'
                  'say field(player, "name")\n'
                  'say set_field(player, "score", field(player, "score") plus 1)\n'
                  'say field(player, "score")\n')
        expected = "Ada\n43\n43\n"
        self.assertEqual(core.run_source(source), expected)
        self.assertEqual(bytecode.run_source(source), expected)
        artifact = bytecode.loads(bytecode.dumps(bytecode.compile_source(source)))
        self.assertEqual(bytecode.VirtualMachine().run(artifact), expected)

    def test_record_field_errors_match_backends(self):
        source = 'let item be record("id", 1)\nsay field(item, "missing")\n'
        with self.assertRaisesRegex(core.PlainlyCoreError, "no field"):
            core.run_source(source)
        with self.assertRaisesRegex(core.PlainlyCoreError, "no field"):
            bytecode.run_source(source)



    def test_record_dot_property_access_matches_backends(self):
        source = ('let player be record("name", "Ada", "score", 42)\\n'
                  'say player.name\\n'
                  'say player.score plus 1\\n')
        self.assertBothBackends(source, "Ada\\n43\\n")

    def test_record_dot_property_missing_field_matches_backends(self):
        source = 'let player be record("name", "Ada")\\nsay player.score\\n'
        for runner in (core.run_source, bytecode.run_source):
            with self.assertRaisesRegex(core.PlainlyCoreError, "record has no field"):
                runner(source)

class CoreBytecodeRecordSafetyAndHelpersTests(unittest.TestCase):
    def test_record_helpers_match_interpreter_and_vm(self):
        source = ('let profile be record("name", "Ada", "score", 42)\n'
                  'say join(keys(profile), ",")\n'
                  'say values(profile)\n'
                  'say has_field(profile, "score")\n'
                  'say remove_field(profile, "score")\n'
                  'say has_field(profile, "score")\n')
        expected = "name,score\n[Ada, 42]\nyes\n42\nno\n"
        self.assertEqual(core.run_source(source), expected)
        self.assertEqual(bytecode.run_source(source), expected)

    def test_record_cycle_is_rejected_by_both_backends(self):
        source = ('let item be record("name", "Ada")\n'
                  'say set_field(item, "self", item)\n')
        with self.assertRaisesRegex(core.PlainlyCoreError, "cyclic value"):
            core.run_source(source)
        with self.assertRaisesRegex(core.PlainlyCoreError, "cyclic value"):
            bytecode.run_source(source)

    def test_large_record_constructor_compiles_and_executes(self):
        args=[]
        for i in range(32):
            args.extend(['"field%d"' % i, str(i)])
        source="let item be record("+", ".join(args)+")\nsay length(item)\n"
        self.assertEqual(bytecode.run_source(source), "32\n")

if __name__ == "__main__":
    unittest.main()
