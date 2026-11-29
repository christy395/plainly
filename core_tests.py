import os
import tempfile
import unittest

import plainly_core as core


class PlainlyCoreTests(unittest.TestCase):
    def test_untyped_variables_keep_dynamic_assignment_behavior(self):
        source = 'let value be 10\nset value to "ten"\nsay value\n'
        self.assertEqual(core.run_source(source), "ten\n")

    def test_standard_library_text_and_list_helpers(self):
        source = (
            'say uppercase("plainly")\n'
            'say lowercase("HELLO")\n'
            'say trim("  hello  ")\n'
            'say contains("plainly language", "language")\n'
            'say starts_with("plainly", "plain")\n'
            'say ends_with("plainly", "ly")\n'
            'say join(split("red,green,blue", ","), " | ")\n'
        )
        self.assertEqual(core.run_source(source), "PLAINLY\nhello\nhello\nyes\nyes\nyes\nred | green | blue\n")

    def test_standard_library_numeric_helpers(self):
        self.assertEqual(core.run_source("say round(2.6)\nsay floor(2.9)\nsay ceil(2.1)\n"), "3\n2\n3\n")

    def test_split_rejects_empty_separator(self):
        with self.assertRaisesRegex(core.PlainlyCoreError, "separator cannot be empty"):
            core.run_source('say split("abc", "")\n')

    def test_typed_variables_accept_matching_values(self):
        source = 'let score as number be 10\nset score to score plus 5\nsay score\n'
        self.assertEqual(core.run_source(source), "15\n")

    def test_typed_variable_rejects_wrong_initial_value_statically(self):
        with self.assertRaisesRegex(core.PlainlyCoreError, "cannot receive text"):
            core.check_source('let score as number be "ten"\n')

    def test_typed_variable_rejects_wrong_assignment_statically(self):
        with self.assertRaisesRegex(core.PlainlyCoreError, "cannot assign text to number"):
            core.check_source('let score as number be 10\nset score to "ten"\n')

    def test_typed_variable_checks_dynamic_values_at_runtime(self):
        source = (
            "define identity(value) do\nreturn value\nend define\n"
            "let score as number be identity(10)\n"
            'set score to identity("ten")\n'
        )
        with self.assertRaisesRegex(core.PlainlyCoreError, "expected number but received text"):
            core.run_source(source)

    def test_type_checker_rejects_non_boolean_conditions(self):
        with self.assertRaisesRegex(core.PlainlyCoreError, "condition must be yes/no"):
            core.check_source('if 5 then\nsay "bad"\nend if\n')

    def test_own_interpreter_arithmetic_and_output(self):
        source = 'let total be 6 plus 4 times 2\nsay total\n'
        self.assertEqual(core.run_source(source), "14\n")

    def test_multi_word_variable_names_and_output_aliases(self):
        source = (
            "let player score be 10\n"
            "set player score to player score plus 5\n"
            "show player score\n"
            'display "Finished"\n'
        )
        self.assertEqual(core.run_source(source), "15\nFinished\n")

    def test_variable_names_reject_reserved_words(self):
        with self.assertRaisesRegex(core.PlainlyCoreError, "invalid variable name"):
            core.check_source("let score plus be 1\nsay score plus\n")

    def test_english_comparisons_and_branches(self):
        source = (
            "let points be 8\n"
            "if points is at least 5 then\n"
            "say \"passed\"\n"
            "otherwise\n"
            "say \"failed\"\n"
            "end if\n"
        )
        self.assertEqual(core.run_source(source), "passed\n")

    def test_while_loop_and_assignment(self):
        source = (
            "let n be 0\n"
            "while n is less than 3 do\n"
            "set n to n plus 1\n"
            "end while\n"
            "say n\n"
        )
        self.assertEqual(core.run_source(source), "3\n")

    def test_repeat_loop(self):
        source = "repeat 3 times do\nsay \"go\"\nend repeat\n"
        self.assertEqual(core.run_source(source), "go\ngo\ngo\n")

    def test_list_and_builtins(self):
        source = "let values be [3, 8, 2]\nsay length(values)\nsay largest(values)\nsay smallest(values)\n"
        self.assertEqual(core.run_source(source), "3\n8\n2\n")

    def test_short_circuit_does_not_evaluate_right_side(self):
        source = "say no and missing_name\nsay yes or missing_name\n"
        self.assertEqual(core.run_source(source), "no\nyes\n")

    def test_zero_division_is_reported(self):
        with self.assertRaisesRegex(core.PlainlyCoreError, "division by zero"):
            core.run_source("say 5 divided by 0\n")

    def test_unknown_names_are_reported(self):
        with self.assertRaisesRegex(core.PlainlyCoreError, "unknown name"):
            core.run_source("say missing\n")

    def test_invalid_block_is_reported(self):
        with self.assertRaisesRegex(core.PlainlyCoreError, "needs 'end if'"):
            core.check_source("if yes then\nsay \"x\"\n")

    def test_wrong_condition_type_is_reported(self):
        with self.assertRaisesRegex(core.PlainlyCoreError, "yes/no"):
            core.run_source("if 1 then\nsay \"x\"\nend if\n")

    def test_infinite_loop_hits_step_limit(self):
        with self.assertRaisesRegex(core.PlainlyCoreError, "step limit"):
            core.run_source("while yes do\nsay \"x\"\nend while\n", max_steps=30)

    def test_repeat_limit_is_enforced(self):
        with self.assertRaisesRegex(core.PlainlyCoreError, "repeat needs"):
            core.run_source("repeat 100001 times do\nsay \"x\"\nend repeat\n")

    def test_empty_repeat_still_spends_execution_budget(self):
        with self.assertRaisesRegex(core.PlainlyCoreError, "step limit"):
            core.run_source("repeat 100000 times do\nend repeat\n", max_steps=30)

    def test_cumulative_output_limit_is_enforced(self):
        payload = "a" * 7000
        source = 'let big be "' + payload + '"\nrepeat 200 times do\nsay big\nend repeat\n'
        with self.assertRaisesRegex(core.PlainlyCoreError, "output exceeded"):
            core.run_source(source)

    def test_text_limit_is_enforced(self):
        huge = "a" * (core.MAX_TEXT_LENGTH + 1)
        source = 'say "' + huge + '"\n'
        with self.assertRaisesRegex(core.PlainlyCoreError, "text value is too large|source is larger"):
            core.run_source(source)

    def test_token_limit_is_enforced(self):
        source = "say 1\n" * (core.MAX_TOKENS // 2 + 1)
        with self.assertRaisesRegex(core.PlainlyCoreError, "too many tokens"):
            core.check_source(source)

    def test_boolean_is_not_a_number(self):
        with self.assertRaisesRegex(core.PlainlyCoreError, "needs numbers"):
            core.run_source("say yes plus 1\n")

    def test_parentheses_and_precedence(self):
        self.assertEqual(core.run_source("say (2 plus 3) times 4\n"), "20\n")

    def test_power_binds_more_tightly_than_unary_minus(self):
        self.assertEqual(core.run_source("say -2 ** 2\n"), "-4\n")

    def test_empty_largest_list_has_clear_error(self):
        with self.assertRaisesRegex(core.PlainlyCoreError, "non-empty list"):
            core.run_source("say largest([])\n")

    def test_english_greater_than(self):
        self.assertEqual(core.run_source("say 9 is greater than 4\n"), "yes\n")

    def test_unicode_text_is_preserved(self):
        self.assertEqual(core.run_source('say "नमस्ते കേരളം"\n'), "नमस्ते കേരളം\n")

    def test_not_binds_to_comparison_before_and(self):
        self.assertEqual(core.run_source("say not 2 is less than 1\n"), "yes\n")

    def test_token_limit_counts_tokens_not_lines(self):
        with self.assertRaisesRegex(core.PlainlyCoreError, "too many tokens"):
            core.check_source("say 1\n" * (core.MAX_TOKENS // 2 + 1))

    def test_huge_integer_is_rejected_cleanly(self):
        with self.assertRaisesRegex(core.PlainlyCoreError, "number literal is too long"):
            core.run_source("say " + ("9" * 129) + "\n")

    def test_block_nesting_limit(self):
        depth = core.MAX_AST_DEPTH + 2
        source = "if yes then\n" * depth + "say 1\n" + "end if\n" * depth
        with self.assertRaisesRegex(core.PlainlyCoreError, "block nesting is too deep"):
            core.check_source(source)

    def test_unknown_function_is_reported(self):
        with self.assertRaisesRegex(core.PlainlyCoreError, "unknown function"):
            core.run_source("say do_something(1)\n")

    def test_execution_budget_rejects_invalid_values(self):
        for budget in (0, -1, True, 1.5, core.MAX_STEPS + 1):
            with self.subTest(budget=budget):
                with self.assertRaisesRegex(core.PlainlyCoreError, "execution budget"):
                    core.run_source("say 1\n", max_steps=budget)

    def test_combined_runtime_text_limit(self):
        source = 'let first be "' + ("a" * 6000) + '"\n'
        source += "".join("let copy_%d be first\n" % index for index in range(180))
        with self.assertRaisesRegex(core.PlainlyCoreError, "combined runtime text limit"):
            core.run_source(source)

    def test_source_loader_rejects_symlink(self):
        if not hasattr(os, "symlink") or not hasattr(os, "O_NOFOLLOW"):
            self.skipTest("platform does not expose no-follow file opens")
        with tempfile.TemporaryDirectory() as folder:
            target = os.path.join(folder, "target.plain")
            link = os.path.join(folder, "link.plain")
            with open(target, "w", encoding="utf-8") as handle:
                handle.write("say 1\n")
            os.symlink(target, link)
            with self.assertRaises(core.PlainlyCoreError):
                core.read_source_file(link)

    def test_source_loader_rejects_invalid_utf8(self):
        with tempfile.TemporaryDirectory() as folder:
            path = os.path.join(folder, "invalid.plain")
            with open(path, "wb") as handle:
                handle.write(b"say \xff\n")
            with self.assertRaisesRegex(core.PlainlyCoreError, "valid UTF-8"):
                core.read_source_file(path)



    def test_user_defined_function_with_parameters_and_return(self):
        source = (
            "define add(a, b) do\n"
            "return a plus b\n"
            "end define\n"
            "say add(20, 22)\n"
        )
        self.assertEqual(core.run_source(source), "42\n")

    def test_function_local_variables_do_not_leak(self):
        source = (
            "define calculate(value) do\n"
            "let doubled be value times 2\n"
            "return doubled\n"
            "end define\n"
            "say calculate(8)\n"
        )
        self.assertEqual(core.run_source(source), "16\n")
        with self.assertRaisesRegex(core.PlainlyCoreError, "unknown name"):
            core.run_source(source + "say doubled\n")

    def test_functions_can_call_later_definitions(self):
        source = (
            "define first(value) do\n"
            "return second(value) plus 1\n"
            "end define\n"
            "define second(value) do\n"
            "return value times 2\n"
            "end define\n"
            "say first(20)\n"
        )
        self.assertEqual(core.run_source(source), "41\n")

    def test_recursive_function_obeys_execution_budget(self):
        source = (
            "define forever(value) do\n"
            "return forever(value plus 1)\n"
            "end define\n"
            "say forever(0)\n"
        )
        with self.assertRaisesRegex(core.PlainlyCoreError, "function call depth limit|step limit"):
            core.run_source(source, max_steps=5000)

    def test_return_is_rejected_outside_function(self):
        with self.assertRaisesRegex(core.PlainlyCoreError, "only be used inside"):
            core.check_source("return 1\n")

    def test_user_function_cannot_shadow_builtin(self):
        source = "define length(value) do\nreturn value\nend define\nsay length(1)\n"
        with self.assertRaisesRegex(core.PlainlyCoreError, "invalid function name"):
            core.check_source(source)

    def test_function_parameter_count_is_checked(self):
        source = "define add(a, b) do\nreturn a plus b\nend define\nsay add(1)\n"
        with self.assertRaisesRegex(core.PlainlyCoreError, "expects 2 inputs"):
            core.run_source(source)

    def test_function_parameter_names_preserve_case(self):
        source = (
            "define identity(Value) do\n"
            "return Value\n"
            "end define\n"
            "say identity(9)\n"
        )
        self.assertEqual(core.run_source(source), "9\n")

    def test_zero_argument_function(self):
        source = "define answer() do\nreturn 42\nend define\nsay answer()\n"
        self.assertEqual(core.run_source(source), "42\n")

    def test_return_inside_nested_branch(self):
        source = (
            "define make_positive(value) do\n"
            "if value is less than 0 then\n"
            "return -value\n"
            "end if\n"
            "return value\n"
            "end define\n"
            "say make_positive(-7)\n"
            "say make_positive(7)\n"
        )
        self.assertEqual(core.run_source(source), "7\n7\n")

    def test_imported_module_functions_run_from_file(self):
        with tempfile.TemporaryDirectory() as folder:
            module = os.path.join(folder, "maths.plain")
            entry = os.path.join(folder, "main.plain")
            with open(module, "w", encoding="utf-8") as handle:
                handle.write("define double(value) do\nreturn value times 2\nend define\n")
            with open(entry, "w", encoding="utf-8") as handle:
                handle.write('import "maths.plain"\nsay double(21)\n')
            self.assertEqual(core.run_file(entry), "42\n")
            self.assertEqual(len(core.check_file(entry).statements), 2)

    def test_module_import_rejects_parent_directory_escape(self):
        with tempfile.TemporaryDirectory() as folder:
            project = os.path.join(folder, "project")
            os.mkdir(project)
            entry = os.path.join(project, "main.plain")
            with open(entry, "w", encoding="utf-8") as handle:
                handle.write('import "../outside.plain"\n')
            with self.assertRaisesRegex(core.PlainlyCoreError, "relative .plain file|inside the project"):
                core.check_file(entry)

    def test_module_import_cycle_is_rejected(self):
        with tempfile.TemporaryDirectory() as folder:
            first = os.path.join(folder, "first.plain")
            second = os.path.join(folder, "second.plain")
            with open(first, "w", encoding="utf-8") as handle:
                handle.write('import "second.plain"\n')
            with open(second, "w", encoding="utf-8") as handle:
                handle.write('import "first.plain"\n')
            with self.assertRaisesRegex(core.PlainlyCoreError, "cyclic module"):
                core.check_file(first)

    def test_repeated_module_import_is_loaded_once(self):
        with tempfile.TemporaryDirectory() as folder:
            module = os.path.join(folder, "maths.plain")
            entry = os.path.join(folder, "main.plain")
            with open(module, "w", encoding="utf-8") as handle:
                handle.write("define double(value) do\nreturn value times 2\nend define\n")
            with open(entry, "w", encoding="utf-8") as handle:
                handle.write('import "maths.plain"\nimport "maths.plain"\nsay double(21)\n')
            self.assertEqual(core.run_file(entry), "42\n")

    def test_module_symlink_cannot_escape_project(self):
        if not hasattr(os, "symlink"):
            self.skipTest("platform does not expose symbolic links")
        with tempfile.TemporaryDirectory() as folder:
            project = os.path.join(folder, "project")
            os.mkdir(project)
            outside = os.path.join(folder, "outside.plain")
            entry = os.path.join(project, "main.plain")
            link = os.path.join(project, "linked.plain")
            with open(outside, "w", encoding="utf-8") as handle:
                handle.write("say 1\n")
            with open(entry, "w", encoding="utf-8") as handle:
                handle.write('import "linked.plain"\n')
            try:
                os.symlink(outside, link)
            except (OSError, NotImplementedError):
                self.skipTest("symbolic link creation is unavailable")
            with self.assertRaisesRegex(core.PlainlyCoreError, "escapes the project"):
                core.check_file(entry)


    def test_typed_function_parameters_and_return_type(self):
        source = (
            "define add(a as number, b as number) returns number do\n"
            "return a plus b\nend define\nsay add(20, 22)\n"
        )
        self.assertEqual(core.run_source(source), "42\n")

    def test_typed_function_rejects_wrong_argument_at_runtime(self):
        source = (
            "define identity(value as number) returns number do\n"
            "return value\nend define\nsay identity(\"wrong\")\n"
        )
        with self.assertRaisesRegex(core.PlainlyCoreError, "expected number but received text"):
            core.run_source(source)

    def test_typed_function_rejects_wrong_return_statically(self):
        source = (
            "define answer() returns number do\n"
            "return \"wrong\"\nend define\nsay answer()\n"
        )
        with self.assertRaisesRegex(core.PlainlyCoreError, "declares return type number but returns text"):
            core.check_source(source)

    def test_try_catch_handles_runtime_errors(self):
        source = (
            "try do\nsay 1 divided by 0\n"
            "catch problem do\nsay problem\nend try\n"
            "say \"continued\"\n"
        )
        self.assertEqual(core.run_source(source), "line 2: division by zero\ncontinued\n")

    def test_try_catch_variable_is_scoped_to_handler(self):
        source = (
            "try do\nsay missing_value\n"
            "catch problem do\nsay problem\nend try\n"
            "say problem\n"
        )
        with self.assertRaisesRegex(core.PlainlyCoreError, "unknown name"):
            core.run_source(source)

    def test_execution_budget_errors_cannot_be_caught(self):
        source = "try do\nwhile yes do\nsay \"running\"\nend while\ncatch problem do\nsay problem\nend try\n"
        with self.assertRaisesRegex(core.PlainlyCoreError, "step limit"):
            core.run_source(source, max_steps=30)



class CoreRecordMilestoneTests(unittest.TestCase):
    def test_record_create_read_and_mutate(self):
        source = ('let player as record be record("name", "Ada", "score", 42)\n'
                  'say field(player, "name")\n'
                  'say set_field(player, "score", field(player, "score") plus 1)\n'
                  'say field(player, "score")\n')
        self.assertEqual(core.run_source(source), "Ada\n43\n43\n")

    def test_nested_records_and_length(self):
        source = ('let user be record("profile", record("name", "Ada"))\n'
                  'say field(field(user, "profile"), "name")\n'
                  'say length(user)\n')
        self.assertEqual(core.run_source(source), "Ada\n1\n")

    def test_record_duplicate_and_missing_fields_fail(self):
        with self.assertRaisesRegex(core.PlainlyCoreError, "duplicate field"):
            core.run_source('let item be record("id", 1, "id", 2)\n')
        with self.assertRaisesRegex(core.PlainlyCoreError, "no field"):
            core.run_source('let item be record("id", 1)\nsay field(item, "missing")\n')



    def test_record_dot_property_access(self):
        source = ('let player be record("name", "Ada", "score", 42)\\n'
                  'say player.name\\n'
                  'say player.score plus 1\\n')
        self.assertEqual(core.run_source(source), "Ada\\n43\\n")

    def test_record_dot_property_access_rejects_missing_field(self):
        with self.assertRaisesRegex(core.PlainlyCoreError, "record has no field"):
            core.run_source('let player be record("name", "Ada")\\nsay player.score\\n')

class CoreRecordSafetyAndHelpersTests(unittest.TestCase):
    def test_record_collection_helpers(self):
        source = ('let profile be record("name", "Ada", "score", 42)\n'
                  'say join(keys(profile), ",")\n'
                  'say values(profile)\n'
                  'say has_field(profile, "score")\n'
                  'say remove_field(profile, "score")\n'
                  'say has_field(profile, "score")\n')
        self.assertEqual(core.run_source(source), "name,score\n[Ada, 42]\nyes\n42\nno\n")

    def test_record_cycle_is_rejected(self):
        source = ('let item be record("name", "Ada")\n'
                  'say set_field(item, "self", item)\n')
        with self.assertRaisesRegex(core.PlainlyCoreError, "cyclic value"):
            core.run_source(source)

    def test_record_constructor_accepts_32_pairs(self):
        args=[]
        for i in range(32):
            args.extend(['"field%d"' % i, str(i)])
        source="let item be record("+", ".join(args)+")\nsay length(item)\n"
        self.assertEqual(core.run_source(source), "32\n")

    def test_record_field_limit_is_enforced(self):
        lines=["let item be record()"]
        lines.extend('say set_field(item, "field%d", %d)' % (i, i) for i in range(33))
        with self.assertRaisesRegex(core.PlainlyCoreError, "more than 32 fields"):
            core.run_source("\n".join(lines)+"\n")

if __name__ == "__main__":
    unittest.main()
