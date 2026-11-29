#!/usr/bin/env python3
"""Independent Plainly AST-to-bytecode compiler and bounded virtual machine.

This backend consumes plainly_core's own AST. It never imports the legacy
compiler, Python ast, generated Python, JavaScript, or native code.
"""
import hashlib
import json
import math
import os
import struct

import plainly_core as core

MAGIC = b"PLNYCORE"
VERSION = 3
MAX_BLOB = 16 * 1024 * 1024
MAX_INSTRUCTIONS = 500000
MAX_STACK = 100000
MAX_VARIABLES = core.MAX_VARIABLES

OPS = {
    "CONST": 1, "LOAD": 2, "DECLARE": 3, "STORE": 4, "SAY": 5,
    "POP": 6, "DUP": 17, "BOOL_CHECK": 18, "UNARY": 7, "BINARY": 8, "CALL": 9, "BUILD_LIST": 10,
    "JUMP": 11, "JUMP_FALSE": 12, "JUMP_TRUE": 13,
    "REPEAT_START": 14, "REPEAT_NEXT": 15, "HALT": 16,
    "CALL_USER": 20, "RETURN": 21, "DECLARE_TYPED": 22,
    "TRY_BEGIN": 23, "END_TRY": 24, "CATCH_END": 25,
}
_ALLOWED_BINARY = {"+", "-", "*", "/", "//", "%", "**", "==", "!=", "<", "<=", ">", ">="}
_ALLOWED_CALLS = {"length", "at", "sqrt", "absolute", "largest", "smallest", "contains", "starts_with", "ends_with", "uppercase", "lowercase", "trim", "split", "join", "round", "floor", "ceil", "record", "field", "set_field", "keys", "values", "has_field", "remove_field"}


class CoreBytecodeError(Exception):
    """Invalid source, bytecode, or VM execution."""


def _instruction(op, *args):
    if op not in OPS:
        raise CoreBytecodeError("compiler emitted an unknown instruction")
    return [op, *args]


class Compiler:
    def __init__(self):
        self.code = []
        self.functions = {}

    def emit(self, op, *args):
        if len(self.code) >= MAX_INSTRUCTIONS:
            raise CoreBytecodeError("compiled program contains too many instructions")
        self.code.append(_instruction(op, *args))
        return len(self.code) - 1

    def patch(self, index, target):
        if type(index) is not int or not 0 <= index < len(self.code):
            raise CoreBytecodeError("invalid compiler patch location")
        if type(target) is not int or target < 0:
            raise CoreBytecodeError("invalid compiler jump target")
        instruction = self.code[index]
        if instruction[0] not in ("JUMP", "JUMP_FALSE", "JUMP_TRUE", "REPEAT_START", "REPEAT_NEXT", "TRY_BEGIN"):
            raise CoreBytecodeError("compiler patch target is not a jump instruction")
        # Jump instructions store their target at operand 1 and source line
        # metadata at operand 2. Never overwrite the source-line field.
        instruction[1] = target

    def expression(self, expr):
        kind, value = expr.kind, expr.value
        if kind == "literal":
            self.emit("CONST", value, expr.line)
        elif kind == "name":
            self.emit("LOAD", value, expr.line)
        elif kind == "list":
            for item in expr.children:
                self.expression(item)
            self.emit("BUILD_LIST", len(expr.children), expr.line)
        elif kind == "field":
            self.expression(expr.children[0])
            self.emit("CONST", value, expr.line)
            self.emit("CALL", "field", 2, expr.line)
        elif kind == "unary":
            self.expression(expr.children[0])
            self.emit("UNARY", value, expr.line)
        elif kind == "call":
            for item in expr.children:
                self.expression(item)
            if value in _ALLOWED_CALLS:
                self.emit("CALL", value, len(expr.children), expr.line)
            else:
                self.emit("CALL_USER", value, len(expr.children), expr.line)
        elif kind == "binary":
            left, right = expr.children
            if value == "and":
                self.expression(left)
                self.emit("DUP", expr.line)
                jump = self.emit("JUMP_FALSE", -1, expr.line)
                self.emit("POP", expr.line)
                self.expression(right)
                self.emit("BOOL_CHECK", expr.line)
                self.patch(jump, len(self.code))
            elif value == "or":
                self.expression(left)
                self.emit("DUP", expr.line)
                jump = self.emit("JUMP_TRUE", -1, expr.line)
                self.emit("POP", expr.line)
                self.expression(right)
                self.emit("BOOL_CHECK", expr.line)
                self.patch(jump, len(self.code))
            else:
                if value not in _ALLOWED_BINARY:
                    raise CoreBytecodeError("unsupported core operator: " + str(value))
                self.expression(left)
                self.expression(right)
                self.emit("BINARY", value, expr.line)
        else:
            raise CoreBytecodeError("unsupported expression node: " + str(kind))

    def block(self, statements):
        for statement in statements:
            line = statement.line
            kind = statement.kind
            if kind == "let":
                self.expression(statement.expression)
                if statement.type_hint:
                    self.emit("DECLARE_TYPED", statement.value, statement.type_hint, line)
                else:
                    self.emit("DECLARE", statement.value, line)
            elif kind == "set":
                self.expression(statement.expression)
                self.emit("STORE", statement.value, line)
            elif kind == "say":
                self.expression(statement.expression)
                self.emit("SAY", line)
            elif kind == "if":
                self.expression(statement.expression)
                branch = self.emit("JUMP_FALSE", -1, line)
                self.block(statement.body)
                if statement.alternate:
                    finish = self.emit("JUMP", -1, line)
                    self.patch(branch, len(self.code))
                    self.block(statement.alternate)
                    self.patch(finish, len(self.code))
                else:
                    self.patch(branch, len(self.code))
            elif kind == "while":
                start = len(self.code)
                self.expression(statement.expression)
                finish = self.emit("JUMP_FALSE", -1, line)
                self.block(statement.body)
                self.emit("JUMP", start, line)
                self.patch(finish, len(self.code))
            elif kind == "repeat":
                self.expression(statement.expression)
                start = self.emit("REPEAT_START", -1, line)
                body_start = len(self.code)
                self.block(statement.body)
                self.emit("REPEAT_NEXT", body_start, line)
                self.patch(start, len(self.code))
            elif kind == "return":
                self.expression(statement.expression)
                self.emit("RETURN", line)
            elif kind == "try":
                begin = self.emit("TRY_BEGIN", -1, statement.value, line)
                self.block(statement.body)
                self.emit("END_TRY", line)
                finish = self.emit("JUMP", -1, line)
                self.patch(begin, len(self.code))
                self.block(statement.alternate)
                self.emit("CATCH_END", statement.value, line)
                self.patch(finish, len(self.code))
            elif kind in ("define", "import"):
                continue
            else:
                raise CoreBytecodeError("unsupported statement node: " + str(kind))

    def compile(self, program):
        main_statements = []
        definitions = {}
        for statement in program.statements:
            if statement.kind == "define":
                if statement.value in definitions:
                    raise CoreBytecodeError("duplicate function definition: " + str(statement.value))
                definitions[statement.value] = statement
            elif statement.kind == "import":
                raise CoreBytecodeError("imports must be compiled from a project file")
            else:
                main_statements.append(statement)

        main_code = self.code
        for name, statement in definitions.items():
            self.code = []
            self.block(statement.body)
            self.emit("CONST", False, statement.line)
            self.emit("RETURN", statement.line)
            self.functions[name] = {
                "parameters": list(statement.expression),
                "parameter_types": list(statement.parameter_types),
                "return_type": statement.return_type,
                "code": self.code,
            }
        self.code = main_code
        self.block(main_statements)
        self.emit("HALT")
        return {"format": VERSION, "code": self.code, "functions": self.functions}


def _validate_program(program):
    if not isinstance(program, dict):
        raise CoreBytecodeError("invalid Plainly core bytecode program")
    version = program.get("format")
    if type(version) is not int or version not in (1, 2, VERSION):
        raise CoreBytecodeError("unsupported Plainly core bytecode version")
    expected_keys = {"format", "code"} if version == 1 else {"format", "code", "functions"}
    if set(program) != expected_keys:
        raise CoreBytecodeError("invalid Plainly core bytecode program")
    functions = program.get("functions", {})
    if not isinstance(functions, dict) or len(functions) > 4096:
        raise CoreBytecodeError("invalid function table in bytecode")

    for name, function in functions.items():
        if (not isinstance(name, str) or not core._NAME_WORD.fullmatch(name)
                or name.lower() in core._RESERVED_NAME_WORDS
                or name in core._BUILTIN_FUNCTIONS):
            raise CoreBytecodeError("invalid function name in bytecode")
        expected_function_keys = ({"parameters", "code"} if version == 2 else
                                  {"parameters", "parameter_types", "return_type", "code"})
        if not isinstance(function, dict) or set(function) != expected_function_keys:
            raise CoreBytecodeError("invalid function entry in bytecode")
        params = function["parameters"]
        if (not isinstance(params, list) or len(params) > 16
                or any(not isinstance(p, str) or not core._NAME_WORD.fullmatch(p)
                       or p.lower() in core._RESERVED_NAME_WORDS for p in params)
                or len(set(params)) != len(params)):
            raise CoreBytecodeError("invalid function parameters in bytecode")
        if version == 3:
            parameter_types = function["parameter_types"]
            if (not isinstance(parameter_types, list) or len(parameter_types) != len(params)
                    or any(item is not None and item not in core._TYPE_NAMES for item in parameter_types)
                    or function["return_type"] is not None and function["return_type"] not in core._TYPE_NAMES):
                raise CoreBytecodeError("invalid function type signature in bytecode")

    def validate_code(code, is_function):
        if not isinstance(code, list) or not 1 <= len(code) <= MAX_INSTRUCTIONS:
            raise CoreBytecodeError("invalid instruction sequence")
        valid_lines = range(0, core.MAX_SOURCE_LINES + 1)
        for index, item in enumerate(code):
            if not isinstance(item, list) or not item or not isinstance(item[0], str) or item[0] not in OPS:
                raise CoreBytecodeError("invalid instruction at index %d" % index)
            op = item[0]
            expected = {
                "CONST": 3, "LOAD": 3, "DECLARE": 3, "DECLARE_TYPED": 4, "STORE": 3, "SAY": 2,
                "POP": 2, "DUP": 2, "BOOL_CHECK": 2, "UNARY": 3, "BINARY": 3,
                "CALL": 4, "CALL_USER": 4, "RETURN": 2, "BUILD_LIST": 3,
                "JUMP": 3, "JUMP_FALSE": 3, "JUMP_TRUE": 3,
                "REPEAT_START": 3, "REPEAT_NEXT": 3, "HALT": 1,
                "TRY_BEGIN": 4, "END_TRY": 2, "CATCH_END": 3,
            }[op]
            if len(item) != expected:
                raise CoreBytecodeError("invalid operands for instruction %d" % index)
            if version == 1 and op in ("CALL_USER", "RETURN"):
                raise CoreBytecodeError("version-1 bytecode cannot contain function instructions")
            if op in ("LOAD", "DECLARE", "DECLARE_TYPED", "STORE") and not core.is_valid_name(item[1]):
                raise CoreBytecodeError("invalid variable name in bytecode")
            if op == "TRY_BEGIN" and (version != 3 or not core.is_valid_name(item[2])):
                raise CoreBytecodeError("invalid try/catch instruction")
            if op in ("END_TRY", "CATCH_END") and version != 3:
                raise CoreBytecodeError("invalid try/catch instruction")
            if op == "CATCH_END" and not core.is_valid_name(item[1]):
                raise CoreBytecodeError("invalid catch cleanup instruction")
            if op == "DECLARE_TYPED" and item[2] not in core._TYPE_NAMES:
                raise CoreBytecodeError("invalid declared type in bytecode")
            if op == "CONST":
                value = item[1]
                if type(value) not in (bool, int, float, str):
                    raise CoreBytecodeError("invalid constant type")
                if isinstance(value, str):
                    try:
                        text_size = len(value.encode("utf-8"))
                    except UnicodeEncodeError:
                        raise CoreBytecodeError("bytecode contains invalid Unicode text") from None
                    if text_size > core.MAX_TEXT_LENGTH:
                        raise CoreBytecodeError("bytecode text constant is too large")
                if isinstance(value, (int, float)) and not isinstance(value, bool):
                    try:
                        if not math.isfinite(float(value)) or abs(value) > core.MAX_NUMBER_MAGNITUDE:
                            raise CoreBytecodeError("numeric constant is outside the supported range")
                    except OverflowError:
                        raise CoreBytecodeError("numeric constant is outside the supported range")
            if op == "UNARY" and (not isinstance(item[1], str) or item[1] not in ("not", "-")):
                raise CoreBytecodeError("invalid unary operator")
            if op == "BINARY" and (not isinstance(item[1], str) or item[1] not in _ALLOWED_BINARY):
                raise CoreBytecodeError("invalid binary operator")
            if op == "CALL" and (not isinstance(item[1], str) or item[1] not in _ALLOWED_CALLS
                                 or type(item[2]) is not int
                                 or not 0 <= item[2] <= (64 if item[1] == "record" else 16)):
                raise CoreBytecodeError("invalid builtin call")
            if op == "CALL_USER" and (version not in (2, VERSION) or not isinstance(item[1], str)
                                      or not core._NAME_WORD.fullmatch(item[1])
                                      or type(item[2]) is not int or not 0 <= item[2] <= 16):
                raise CoreBytecodeError("invalid user function call")
            if op == "RETURN" and not is_function:
                raise CoreBytecodeError("RETURN is only valid in a function")
            if op == "HALT" and is_function:
                raise CoreBytecodeError("HALT is not valid in a function")
            if op == "BUILD_LIST" and (type(item[1]) is not int or not 0 <= item[1] <= core.MAX_COLLECTION_ITEMS):
                raise CoreBytecodeError("invalid list size")
            if op in ("JUMP", "JUMP_FALSE", "JUMP_TRUE", "REPEAT_START", "REPEAT_NEXT", "TRY_BEGIN"):
                target = item[1]
                if type(target) is not int or not 0 <= target < len(code):
                    raise CoreBytecodeError("bytecode jump is outside the program")
            line = item[-1] if op not in ("HALT",) else 0
            if type(line) is not int or line not in valid_lines:
                raise CoreBytecodeError("invalid source line metadata")
        if is_function:
            if code[-1][0] != "RETURN":
                raise CoreBytecodeError("function bytecode must end with RETURN")
            if any(item[0] == "HALT" for item in code):
                raise CoreBytecodeError("function bytecode contains HALT")
        else:
            if code[-1][0] != "HALT":
                raise CoreBytecodeError("bytecode program has no final HALT")
            if any(item[0] == "HALT" for item in code[:-1]):
                raise CoreBytecodeError("bytecode contains an early HALT instruction")

    validate_code(program["code"], False)
    for function in functions.values():
        validate_code(function["code"], True)

    for code in [program["code"]] + [f["code"] for f in functions.values()]:
        for item in code:
            if item[0] == "CALL_USER" and item[1] not in functions:
                raise CoreBytecodeError("bytecode calls an undefined function")
    return program

def dumps(program):
    _validate_program(program)
    version = program["format"]
    try:
        payload = json.dumps(program, ensure_ascii=False, separators=(",", ":"), allow_nan=False).encode("utf-8")
    except (TypeError, ValueError, UnicodeEncodeError):
        raise CoreBytecodeError("program cannot be serialized as Plainly bytecode") from None
    if len(payload) > MAX_BLOB:
        raise CoreBytecodeError("compiled program is too large")
    return MAGIC + struct.pack(">HI", version, len(payload)) + hashlib.sha256(payload).digest() + payload


def _unique_object(pairs):
    result = {}
    for key, value in pairs:
        if key in result:
            raise ValueError("duplicate JSON object key")
        result[key] = value
    return result


def loads(blob):
    if not isinstance(blob, (bytes, bytearray)) or len(blob) < 46 or len(blob) > MAX_BLOB + 46:
        raise CoreBytecodeError("invalid Plainly core bytecode file")
    blob = bytes(blob)
    if blob[:8] != MAGIC:
        raise CoreBytecodeError("not a Plainly core bytecode file")
    version, size = struct.unpack_from(">HI", blob, 8)
    if version not in (1, 2, VERSION) or size > MAX_BLOB or len(blob) != 46 + size:
        raise CoreBytecodeError("invalid or unsupported bytecode header")
    digest = blob[14:46]
    payload = blob[46:]
    if not hashlib.sha256(payload).digest() == digest:
        raise CoreBytecodeError("bytecode checksum mismatch")
    try:
        program = json.loads(payload.decode("utf-8"), object_pairs_hook=_unique_object)
    except UnicodeDecodeError:
        raise CoreBytecodeError("bytecode payload is not valid UTF-8") from None
    except RecursionError:
        raise CoreBytecodeError("bytecode JSON nesting is too deep") from None
    except ValueError as exc:
        if "duplicate JSON object key" in str(exc):
            raise CoreBytecodeError("bytecode contains duplicate JSON object keys") from None
        raise CoreBytecodeError("bytecode payload is not valid JSON") from None
    if not isinstance(program, dict) or program.get("format") != version:
        raise CoreBytecodeError("bytecode header and payload versions do not match")
    return _validate_program(program)


class VirtualMachine:
    def __init__(self, max_steps=core.MAX_STEPS):
        if type(max_steps) is not int or not 1 <= max_steps <= core.MAX_STEPS:
            raise CoreBytecodeError("execution budget must be from 1 to %d" % core.MAX_STEPS)
        self.budget = max_steps
        self.stack = []
        self.variables = {}
        self.output = []
        self.output_bytes = 0
        self.repeats = []
        self.active_frames = [self.variables]
        self.functions = {}
        self.call_depth = 0
        self.type_frames = [{}]

    def tick(self, line):
        self.budget -= 1
        if self.budget < 0:
            raise core.PlainlyCoreError("execution step limit exceeded", line, catchable=False)

    def pop(self, line):
        if not self.stack:
            raise CoreBytecodeError("bytecode stack underflow at line %d" % line)
        return self.stack.pop()

    def push(self, value, line):
        if len(self.stack) >= MAX_STACK:
            raise core.PlainlyCoreError("runtime stack limit exceeded", line)
        self.stack.append(value)

    def binary(self, op, left, right, line):
        checker = core.Interpreter(max_steps=core.MAX_STEPS)
        if op in ("==", "!="):
            equal = (type(left) is type(right) or (core._is_number(left) and core._is_number(right))) and left == right
            return equal if op == "==" else not equal
        if op in ("<", "<=", ">", ">="):
            if type(left) is not type(right) and not (core._is_number(left) and core._is_number(right)):
                raise core.PlainlyCoreError("comparison values must have matching types", line)
            if not (core._is_number(left) or isinstance(left, str)):
                raise core.PlainlyCoreError("these values cannot be ordered", line)
            return {"<": left < right, "<=": left <= right, ">": left > right, ">=": left >= right}[op]
        if op == "+" and isinstance(left, str) and isinstance(right, str):
            result = left + right
            if len(result.encode("utf-8")) > core.MAX_TEXT_LENGTH:
                raise core.PlainlyCoreError("text result is too large", line)
            return result
        a = checker.checked_number(left, line)
        b = checker.checked_number(right, line)
        if op in ("/", "//", "%") and b == 0:
            raise core.PlainlyCoreError("division by zero", line)
        try:
            if op == "+": result = a + b
            elif op == "-": result = a - b
            elif op == "*":
                if abs(a) > 1e50 or abs(b) > 1e50:
                    raise core.PlainlyCoreError("multiplication inputs are too large", line)
                result = a * b
            elif op == "/": result = a / b
            elif op == "//": result = a // b
            elif op == "%": result = a % b
            elif op == "**":
                if abs(b) > 10000:
                    raise core.PlainlyCoreError("exponent is too large", line)
                result = a ** b
            else: raise CoreBytecodeError("unsupported operator")
        except (OverflowError, ValueError, ZeroDivisionError):
            raise core.PlainlyCoreError("the calculation is outside the supported range", line) from None
        return checker.checked_number(result, line)

    def builtin(self, name, args, line):
        if name == "record":
            return core._record_value(args, line)
        if name == "field" and len(args) == 2:
            return core._record_field(args[0], args[1], line)
        if name == "set_field" and len(args) == 3:
            return core._record_set_field(args[0], args[1], args[2], line)
        if name == "keys" and len(args) == 1:
            return core._record_keys(args[0], line)
        if name == "values" and len(args) == 1:
            return core._record_values(args[0], line)
        if name == "has_field" and len(args) == 2:
            return core._record_has_field(args[0], args[1], line)
        if name == "remove_field" and len(args) == 2:
            return core._record_remove_field(args[0], args[1], line)
        if name == "length" and len(args) == 1 and isinstance(args[0], (str, list, dict)):
            return len(args[0])
        if name == "at" and len(args) == 2 and isinstance(args[0], list):
            index = core.Interpreter().checked_number(args[1], line)
            if int(index) != index:
                raise core.PlainlyCoreError("at needs a whole-number position", line)
            if index < 1 or index > len(args[0]):
                raise core.PlainlyCoreError("list position is outside the list", line)
            return args[0][int(index) - 1]
        if name == "sqrt" and len(args) == 1:
            n = core.Interpreter().checked_number(args[0], line)
            if n < 0: raise core.PlainlyCoreError("square root needs a non-negative number", line)
            return math.sqrt(n)
        if name == "absolute" and len(args) == 1:
            return abs(core.Interpreter().checked_number(args[0], line))
        if name in ("largest", "smallest") and len(args) == 1 and isinstance(args[0], list):
            if not args[0]: raise core.PlainlyCoreError(name + " needs a non-empty list", line)
            if not all(core._is_number(x) for x in args[0]):
                raise core.PlainlyCoreError(name + " needs a list of numbers", line)
            return (max if name == "largest" else min)(args[0])

        if name == "contains" and len(args) == 2:
            if isinstance(args[0], str) and isinstance(args[1], str):
                return args[1] in args[0]
            if isinstance(args[0], list):
                return any(type(item) is type(args[1]) and item == args[1] for item in args[0])
        if name in ("starts_with", "ends_with") and len(args) == 2 and all(isinstance(x, str) for x in args):
            return args[0].startswith(args[1]) if name == "starts_with" else args[0].endswith(args[1])
        if name in ("uppercase", "lowercase", "trim") and len(args) == 1 and isinstance(args[0], str):
            result = args[0].upper() if name == "uppercase" else args[0].lower() if name == "lowercase" else args[0].strip()
            if len(result.encode("utf-8")) > core.MAX_TEXT_LENGTH:
                raise core.PlainlyCoreError("text result is too large", line)
            return result
        if name == "split" and len(args) == 2 and all(isinstance(x, str) for x in args):
            if not args[1]:
                raise core.PlainlyCoreError("split separator cannot be empty", line)
            parts = args[0].split(args[1], core.MAX_COLLECTION_ITEMS)
            if len(parts) > core.MAX_COLLECTION_ITEMS:
                raise core.PlainlyCoreError("split result contains too many items", line)
            return parts
        if name == "join" and len(args) == 2 and isinstance(args[0], list) and isinstance(args[1], str):
            if not all(isinstance(item, str) for item in args[0]):
                raise core.PlainlyCoreError("join needs a list of text values", line)
            result = args[1].join(args[0])
            if len(result.encode("utf-8")) > core.MAX_TEXT_LENGTH:
                raise core.PlainlyCoreError("text result is too large", line)
            return result
        if name in ("round", "floor", "ceil") and len(args) == 1:
            number = core.Interpreter().checked_number(args[0], line)
            result = round(number) if name == "round" else math.floor(number) if name == "floor" else math.ceil(number)
            return core.Interpreter().checked_number(result, line)
        raise core.PlainlyCoreError("unknown function or wrong inputs for %r" % name, line)

    def _store_value(self, name, value, line, is_new):
        checker = core.Interpreter(max_steps=core.MAX_STEPS)
        checker.variables = self.variables
        checker.active_frames = self.active_frames
        checker.store_value(name, value, line, is_new)

    def _execute(self, code, depth=0, in_function=False):
        pc = 0
        handlers = []
        while pc < len(code):
            item = code[pc]
            op = item[0]
            line = item[-1] if op != "HALT" else 0
            self.tick(line)
            pc += 1
            try:
                if op == "HALT":
                    if in_function or self.stack or self.repeats or handlers:
                        raise CoreBytecodeError("bytecode halted with an unbalanced runtime stack")
                    return False, None
                if op == "CONST":
                    self.push(item[1], line)
                elif op == "LOAD":
                    if item[1] not in self.variables:
                        raise core.PlainlyCoreError("unknown name %r" % item[1], line)
                    self.push(self.variables[item[1]], line)
                elif op in ("DECLARE", "DECLARE_TYPED", "STORE"):
                    value = self.pop(line)
                    name = item[1]
                    exists = name in self.variables
                    if op == "DECLARE" and exists:
                        raise core.PlainlyCoreError("name %r has already been declared" % name, line)
                    if op == "STORE" and not exists:
                        raise core.PlainlyCoreError("cannot set unknown name %r" % name, line)
                    if op == "DECLARE_TYPED":
                        core._check_value_type(value, item[2], line)
                        self.type_frames[-1][name] = item[2]
                    elif op == "STORE":
                        expected_type = self.type_frames[-1].get(name)
                        if expected_type:
                            core._check_value_type(value, expected_type, line)
                    self._store_value(name, value, line, op in ("DECLARE", "DECLARE_TYPED"))
                elif op == "SAY":
                    value = core._show(self.pop(line))
                    size = len(value.encode("utf-8")) + 1
                    if size > core.MAX_OUTPUT_BYTES - self.output_bytes:
                        raise core.PlainlyCoreError("program output exceeded the 1 MiB limit", line)
                    self.output_bytes += size
                    self.output.append(value)
                elif op == "POP":
                    self.pop(line)
                elif op == "DUP":
                    if not self.stack:
                        raise CoreBytecodeError("bytecode stack underflow")
                    self.push(self.stack[-1], line)
                elif op == "BOOL_CHECK":
                    value = self.pop(line)
                    if not isinstance(value, bool):
                        raise core.PlainlyCoreError("condition needs a yes/no value", line)
                    self.push(value, line)
                elif op == "UNARY":
                    value = self.pop(line)
                    if item[1] == "not":
                        if not isinstance(value, bool):
                            raise core.PlainlyCoreError("'not' needs a yes/no value", line)
                        self.push(not value, line)
                    else:
                        number = core.Interpreter().checked_number(value, line)
                        self.push(core.Interpreter().checked_number(-number, line), line)
                elif op == "BINARY":
                    right, left = self.pop(line), self.pop(line)
                    self.push(self.binary(item[1], left, right, line), line)
                elif op in ("CALL", "CALL_USER"):
                    count = item[2]
                    if count > len(self.stack):
                        raise CoreBytecodeError("bytecode stack underflow")
                    args = self.stack[-count:] if count else []
                    if count:
                        del self.stack[-count:]
                    if op == "CALL":
                        self.push(self.builtin(item[1], args, line), line)
                    else:
                        function = self.functions.get(item[1])
                        if function is None:
                            raise core.PlainlyCoreError("unknown function %r" % item[1], line)
                        parameters = function["parameters"]
                        parameter_types = function.get("parameter_types", [None] * len(parameters))
                        return_type = function.get("return_type")
                        if len(args) != len(parameters):
                            raise core.PlainlyCoreError(
                                "function %r expects %d inputs but received %d" %
                                (item[1], len(parameters), len(args)), line)
                        if self.call_depth >= core.MAX_FUNCTION_CALL_DEPTH:
                            raise core.PlainlyCoreError("function call depth limit exceeded", line)
                        previous_variables, previous_stack, previous_repeats = self.variables, self.stack, self.repeats
                        frame = {}
                        self.variables = frame
                        self.active_frames.append(frame)
                        self.type_frames.append({})
                        self.stack = []
                        self.repeats = []
                        self.call_depth += 1
                        try:
                            for name, argument, expected in zip(parameters, args, parameter_types):
                                if expected:
                                    core._check_value_type(argument, expected, line)
                                self._store_value(name, argument, line, True)
                            did_return, result = self._execute(function["code"], depth + 1, True)
                            if not did_return:
                                result = False
                            if return_type:
                                core._check_value_type(result, return_type, line)
                        finally:
                            self.call_depth -= 1
                            self.active_frames.pop()
                            self.type_frames.pop()
                            self.variables, self.stack, self.repeats = previous_variables, previous_stack, previous_repeats
                        self.push(result, line)
                elif op == "BUILD_LIST":
                    count = item[1]
                    if count > len(self.stack):
                        raise CoreBytecodeError("bytecode stack underflow")
                    values = self.stack[-count:] if count else []
                    if count:
                        del self.stack[-count:]
                    self.push(list(values), line)
                elif op == "JUMP":
                    pc = item[1]
                elif op == "JUMP_FALSE":
                    condition = self.pop(line)
                    if not isinstance(condition, bool):
                        raise core.PlainlyCoreError("condition needs a yes/no value", line)
                    if not condition:
                        pc = item[1]
                elif op == "JUMP_TRUE":
                    condition = self.pop(line)
                    if not isinstance(condition, bool):
                        raise core.PlainlyCoreError("condition needs a yes/no value", line)
                    if condition:
                        pc = item[1]
                elif op == "REPEAT_START":
                    count = self.pop(line)
                    if not core._is_number(count) or int(count) != count or count < 0 or count > core.MAX_REPEAT:
                        raise core.PlainlyCoreError("repeat needs a whole number from 0 to %d" % core.MAX_REPEAT, line)
                    if count == 0:
                        pc = item[1]
                    else:
                        self.repeats.append([int(count), pc])
                elif op == "REPEAT_NEXT":
                    if not self.repeats:
                        raise CoreBytecodeError("repeat stack underflow")
                    frame = self.repeats[-1]
                    frame[0] -= 1
                    if frame[0] > 0:
                        pc = item[1]
                    else:
                        self.repeats.pop()
                elif op == "RETURN":
                    if not in_function:
                        raise CoreBytecodeError("RETURN outside a function")
                    result = self.pop(line)
                    if self.stack:
                        raise CoreBytecodeError("function returned with an unbalanced runtime stack")
                    return True, result
                elif op == "TRY_BEGIN":
                    handlers.append((item[1], item[2], len(self.stack), len(self.repeats)))
                elif op == "END_TRY":
                    if not handlers:
                        raise CoreBytecodeError("try/catch handler stack underflow")
                    handlers.pop()
                elif op == "CATCH_END":
                    name = item[1]
                    if name not in self.variables:
                        raise CoreBytecodeError("catch variable cleanup without a matching variable")
                    del self.variables[name]
                    self.type_frames[-1].pop(name, None)

            except core.PlainlyCoreError as error:
                if not error.catchable or not handlers:
                    raise
                target, error_name, stack_depth, repeat_depth = handlers.pop()
                del self.stack[stack_depth:]
                del self.repeats[repeat_depth:]
                if error_name in self.variables:
                    raise core.PlainlyCoreError("catch variable %r is already declared" % error_name,
                                                line) from None
                self._store_value(error_name, str(error), line, True)
                pc = target
        if in_function:
            return False, False
        raise CoreBytecodeError("bytecode ended without HALT")

    def run(self, program):
        program = _validate_program(program)
        self.functions = program.get("functions", {})
        self.variables = {}
        self.active_frames = [self.variables]
        self.stack = []
        self.repeats = []
        self.output = []
        self.output_bytes = 0
        self.call_depth = 0
        self.type_frames = [{}]
        self._execute(program["code"])
        return "\n".join(self.output) + ("\n" if self.output else "")


def compile_source(source):
    try:
        return Compiler().compile(core.check_types(core.parse(source)))
    except core.PlainlyCoreError:
        raise
    except CoreBytecodeError:
        raise
    except Exception as exc:
        raise CoreBytecodeError("could not compile Plainly core source: %s" % exc) from None


def run_source(source, max_steps=core.MAX_STEPS):
    return VirtualMachine(max_steps).run(compile_source(source))


def compile_file(source_path, output_path=None):
    program = Compiler().compile(core.check_types(core.parse_file(source_path)))
    blob = dumps(program)
    if output_path is None:
        output_path = os.path.splitext(source_path)[0] + ".core.pbc"
    flags = os.O_WRONLY | os.O_CREAT | os.O_EXCL | getattr(os, "O_BINARY", 0) | getattr(os, "O_CLOEXEC", 0)
    flags |= getattr(os, "O_NOFOLLOW", 0)
    try:
        fd = os.open(output_path, flags, 0o600)
    except FileExistsError:
        raise CoreBytecodeError("refusing to overwrite existing bytecode: " + output_path) from None
    except OSError:
        raise CoreBytecodeError("could not safely create bytecode output") from None
    try:
        with os.fdopen(fd, "wb") as handle:
            handle.write(blob)
    except BaseException:
        try: os.unlink(output_path)
        except OSError: pass
        raise
    return output_path


def run_file(path, max_steps=core.MAX_STEPS):
    nofollow = getattr(os, "O_NOFOLLOW", 0)
    if not nofollow and os.path.islink(path):
        raise CoreBytecodeError("symbolic links are not allowed for bytecode input")
    flags = os.O_RDONLY | getattr(os, "O_BINARY", 0) | getattr(os, "O_CLOEXEC", 0) | nofollow
    try:
        fd = os.open(path, flags)
    except OSError:
        raise CoreBytecodeError("could not safely open bytecode file") from None
    try:
        import stat
        info = os.fstat(fd)
        if not stat.S_ISREG(info.st_mode) or info.st_nlink != 1 or info.st_size > MAX_BLOB + 46:
            raise CoreBytecodeError("bytecode path must be a regular, unlinked file within the size limit")
        chunks = []
        total = 0
        while True:
            chunk = os.read(fd, min(65536, MAX_BLOB + 47 - total))
            if not chunk: break
            chunks.append(chunk)
            total += len(chunk)
            if total > MAX_BLOB + 46: raise CoreBytecodeError("bytecode file is too large")
    finally:
        os.close(fd)
    return VirtualMachine(max_steps).run(loads(b"".join(chunks)))


__all__ = ["CoreBytecodeError", "Compiler", "VirtualMachine", "compile_source", "run_source", "dumps", "loads", "compile_file", "run_file"]
