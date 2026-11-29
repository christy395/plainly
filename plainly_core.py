#!/usr/bin/env python3
"""Independent Plainly language core.

This module deliberately does not generate or execute Python, JavaScript, or C.
It tokenizes Plainly source, parses it into a Plainly AST, and interprets that AST.
The independent core is developed in staged, compatible milestones; see LANGUAGE_SPEC.md.
"""
import json
import math
import re
from dataclasses import dataclass

VERSION = "0.7.0"
MAX_SOURCE_BYTES = 1024 * 1024
MAX_LINE_LENGTH = 8192
MAX_SOURCE_LINES = 100000
MAX_TOKENS = 50000
MAX_AST_DEPTH = 128
MAX_FUNCTION_CALL_DEPTH = 64
MAX_STEPS = 100000
MAX_REPEAT = 100000
MAX_COLLECTION_ITEMS = 10000
MAX_TEXT_LENGTH = 1024 * 1024
MAX_OUTPUT_BYTES = 1024 * 1024
MAX_VARIABLES = 10000
MAX_RUNTIME_VALUES = 100000
MAX_NUMBER_MAGNITUDE = 1e100
MAX_NAME_WORDS = 6
MAX_NAME_LENGTH = 128

_TOKEN = re.compile(
    r'\s*(?:(?P<number>(?:[0-9]+(?:\.[0-9]*)?|\.[0-9]+))'
    r'|(?P<string>"(?:\\.|[^"\\])*")'
    r'|(?P<identifier>[A-Za-z_][A-Za-z0-9_]*)'
    r'|(?P<operator>==|!=|<=|>=|\*\*|//|[.()+\-*/%<>=,\[\]]))'
)


class PlainlyCoreError(Exception):
    """A source, parsing, or execution error with an optional source line."""
    def __init__(self, message, line=None, catchable=True):
        super().__init__(message)
        self.message = message
        self.line = line
        self.catchable = bool(catchable)

    def __str__(self):
        return ("line %d: " % self.line if self.line else "") + self.message


@dataclass(frozen=True)
class Token:
    value: str
    kind: str
    line: int


@dataclass(frozen=True)
class Expr:
    kind: str
    value: object
    children: tuple
    line: int


@dataclass(frozen=True)
class Statement:
    kind: str
    value: object
    expression: object
    body: tuple
    alternate: tuple
    line: int
    type_hint: object = None
    parameter_types: tuple = ()
    return_type: object = None


@dataclass(frozen=True)
class Program:
    statements: tuple


_NAME_WORD = re.compile(r"[A-Za-z_][A-Za-z0-9_]*")
_RESERVED_NAME_WORDS = frozenset({
    "and", "or", "not", "yes", "no", "true", "false",
    "is", "equals", "equal", "plus", "minus", "times",
    "divided", "by", "less", "greater", "at", "most", "least",
    "be", "to", "then", "do", "otherwise", "end",
    "let", "set", "say", "show", "display", "print", "as",
    "if", "while", "repeat", "note", "define", "return", "import",
    "try", "catch", "returns",
})

_BUILTIN_FUNCTIONS = frozenset({
    "length", "at", "sqrt", "absolute", "largest", "smallest",
    "contains", "starts_with", "ends_with", "uppercase", "lowercase", "trim",
    "split", "join", "round", "floor", "ceil", "record", "field", "set_field",
    "keys", "values", "has_field", "remove_field",
})


def is_valid_name(name):
    """Return whether name is a safe, unambiguous Plainly variable name."""
    if not isinstance(name, str) or not name or len(name) > MAX_NAME_LENGTH:
        return False
    parts = name.split(" ")
    return (
        1 <= len(parts) <= MAX_NAME_WORDS
        and " ".join(parts) == name
        and all(_NAME_WORD.fullmatch(part) and part.lower() not in _RESERVED_NAME_WORDS
                for part in parts)
    )


def tokenize(source):
    if not isinstance(source, str):
        raise PlainlyCoreError("source must be text")
    try:
        size = len(source.encode("utf-8"))
    except UnicodeEncodeError:
        raise PlainlyCoreError("source contains invalid Unicode")
    if size > MAX_SOURCE_BYTES:
        raise PlainlyCoreError("source is larger than the 1 MiB limit")

    if source.count("\n") + source.count("\r") > MAX_SOURCE_LINES * 2:
        raise PlainlyCoreError("source contains too many lines")
    result = []
    token_count = 0
    for line_no, raw in enumerate(source.splitlines(), 1):
        if len(raw) > MAX_LINE_LENGTH:
            raise PlainlyCoreError("line is longer than the 8192-character limit", line_no)
        # A hash starts a comment only outside a quoted string.
        text = []
        quoted = False
        escaped = False
        for char in raw:
            if quoted:
                text.append(char)
                if escaped:
                    escaped = False
                elif char == "\\":
                    escaped = True
                elif char == '"':
                    quoted = False
            elif char == '"':
                quoted = True
                text.append(char)
            elif char == "#":
                break
            else:
                text.append(char)
        raw = "".join(text)
        pos = 0
        line_tokens = []
        while pos < len(raw):
            if raw[pos:].strip() == "":
                break
            match = _TOKEN.match(raw, pos)
            if not match:
                raise PlainlyCoreError("unexpected character %r" % raw[pos], line_no)
            kind = match.lastgroup
            value = match.group(kind)
            if kind == "string":
                try:
                    decoded = json.loads(value)
                except (ValueError, TypeError):
                    raise PlainlyCoreError("invalid string escape", line_no)
                try:
                    decoded_size = len(decoded.encode("utf-8"))
                except UnicodeEncodeError:
                    raise PlainlyCoreError("string contains invalid Unicode", line_no)
                if decoded_size > MAX_TEXT_LENGTH:
                    raise PlainlyCoreError("text value is too large", line_no)
                line_tokens.append(Token(decoded, "string", line_no))
            else:
                line_tokens.append(Token(value, kind, line_no))
            pos = match.end()
        token_count += len(line_tokens)
        if token_count > MAX_TOKENS:
            raise PlainlyCoreError("program contains too many tokens", line_no)
        if line_tokens:
            result.append(tuple(line_tokens))
    return tuple(result)


class ExpressionParser:
    """Pratt parser for Plainly expressions."""
    PRECEDENCE = {
        "or": 1, "and": 2,
        "==": 3, "!=": 3, "<": 3, "<=": 3, ">": 3, ">=": 3,
        "+": 4, "-": 4, "*": 5, "/": 5, "//": 5, "%": 5, "**": 6,
    }

    def __init__(self, tokens):
        self.tokens = tokens
        self.pos = 0

    def current(self, offset=0):
        index = self.pos + offset
        return self.tokens[index] if index < len(self.tokens) else None

    def take(self):
        token = self.current()
        if token is None:
            return None
        self.pos += 1
        return token

    def accept(self, value):
        token = self.current()
        if token and token.value.lower() == value:
            self.pos += 1
            return True
        return False

    def operator(self):
        token = self.current()
        if token is None:
            return None, 0
        word = token.value.lower()
        # English aliases are part of Plainly's syntax, not a JavaScript layer.
        phrases = (
            (("is", "not", "equal", "to"), "!="),
            (("not", "equal", "to"), "!="),
            (("is", "less", "than"), "<"),
            (("less", "than"), "<"),
            (("is", "at", "most"), "<="),
            (("at", "most"), "<="),
            (("is", "greater", "than"), ">"),
            (("greater", "than"), ">"),
            (("is", "at", "least"), ">="),
            (("at", "least"), ">="),
            (("is", "equal", "to"), "=="),
            (("divided", "by"), "/"),
        )
        for phrase, op in phrases:
            if all(self.current(i) and self.current(i).value.lower() == part
                   for i, part in enumerate(phrase)):
                return op, len(phrase)
        aliases = {
            "is": "==", "equals": "==", "equal": "==",
            "plus": "+", "minus": "-", "times": "*",
            "and": "and", "or": "or",
        }
        if word in aliases:
            return aliases[word], 1
        if token.kind == "operator" and word in self.PRECEDENCE:
            return word, 1
        return None, 0

    def expression(self, minimum=0, depth=0):
        if depth > MAX_AST_DEPTH:
            line = self.current().line if self.current() else None
            raise PlainlyCoreError("expression nesting is too deep", line)
        token = self.take()
        if token is None:
            raise PlainlyCoreError("expected an expression")
        word = token.value.lower()
        if token.kind == "number":
            if len(token.value) > 128:
                raise PlainlyCoreError("number literal is too long", token.line)
            value = float(token.value) if "." in token.value else int(token.value)
            left = Expr("literal", value, (), token.line)
        elif token.kind == "string":
            left = Expr("literal", token.value, (), token.line)
        elif token.kind == "identifier" and word in ("yes", "true", "no", "false"):
            left = Expr("literal", word in ("yes", "true"), (), token.line)
        elif token.kind == "identifier" and word == "not":
            child = self.expression(3, depth + 1)
            left = Expr("unary", "not", (child,), token.line)
        elif token.value == "-":
            child = self.expression(6, depth + 1)
            left = Expr("unary", "-", (child,), token.line)
        elif token.value == "(":
            left = self.expression(0, depth + 1)
            if not self.accept(")"):
                raise PlainlyCoreError("expected ')' to close the expression", token.line)
        elif token.value == "[":
            items = []
            if not self.accept("]"):
                while True:
                    items.append(self.expression(0, depth + 1))
                    if self.accept("]"):
                        break
                    if not self.accept(","):
                        raise PlainlyCoreError("expected ',' or ']' in the list", token.line)
                    if len(items) >= MAX_COLLECTION_ITEMS:
                        raise PlainlyCoreError("list literal contains too many items", token.line)
            left = Expr("list", None, tuple(items), token.line)
        elif token.kind == "identifier" and word == "the" and self.current() and self.current().value.lower() == "words":
            self.take()
            phrase_tokens = []
            while self.current() is not None:
                phrase_tokens.append(self.take().value)
            if not phrase_tokens:
                raise PlainlyCoreError("write at least one word after 'the words'", token.line)
            left = Expr("literal", " ".join(phrase_tokens), (), token.line)
        elif token.kind == "identifier":
            if self.accept("("):
                args = []
                if not self.accept(")"):
                    while True:
                        args.append(self.expression(0, depth + 1))
                        if self.accept(")"):
                            break
                        if not self.accept(","):
                            raise PlainlyCoreError("expected ',' or ')' after function input", token.line)
                        max_inputs = 64 if word == "record" else 16
                        if len(args) >= max_inputs:
                            raise PlainlyCoreError("a function call may have at most %d inputs" % max_inputs, token.line)
                left = Expr("call", word, tuple(args), token.line)
            else:
                # Combine adjacent ordinary words into one variable name.
                # Operators and reserved words terminate the name.
                name_parts = [token.value]
                while self.current() and self.current().kind == "identifier":
                    next_word = self.current().value.lower()
                    next_operator, _ = self.operator()
                    if next_operator is not None or next_word in _RESERVED_NAME_WORDS:
                        break
                    name_parts.append(self.take().value)
                    if len(name_parts) > MAX_NAME_WORDS:
                        raise PlainlyCoreError(
                            "variable names can contain at most %d words" % MAX_NAME_WORDS,
                            token.line,
                        )
                name = " ".join(name_parts)
                if not is_valid_name(name):
                    raise PlainlyCoreError("invalid variable name %r" % name, token.line)
                left = Expr("name", name, (), token.line)
        else:
            raise PlainlyCoreError("expected a number, text, yes/no value, name, or '('", token.line)

        while True:
            op, consumed = self.operator()
            if op is None:
                break
            precedence = self.PRECEDENCE[op]
            if precedence < minimum:
                break
            line = self.current().line
            self.pos += consumed
            # Exponentiation is right-associative; other operators are left-associative.
            right = self.expression(precedence if op == "**" else precedence + 1, depth + 1)
            left = Expr("binary", op, (left, right), line)
        return left

    def finish(self):
        result = self.expression()
        if self.current() is not None:
            token = self.current()
            raise PlainlyCoreError("unexpected %r after the expression" % token.value, token.line)
        return result


class Parser:
    def __init__(self, lines):
        self.lines = lines
        self.pos = 0
        self.statement_count = 0

    def peek(self):
        return self.lines[self.pos] if self.pos < len(self.lines) else None

    def line_text(self, tokens):
        return [t.value.lower() if t.kind == "identifier" else t.value for t in tokens]

    def expression(self, tokens):
        if not tokens:
            raise PlainlyCoreError("expected an expression")
        return ExpressionParser(tokens).finish()

    def block(self, stop_words=(), depth=0, in_function=False):
        if depth > MAX_AST_DEPTH:
            token = self.peek()[0] if self.peek() else None
            raise PlainlyCoreError("block nesting is too deep", token.line if token else None)
        result = []
        while self.pos < len(self.lines):
            tokens = self.peek()
            words = self.line_text(tokens)
            first = words[0]
            if first in stop_words or (len(words) >= 2 and words[0] == "end"):
                break
            self.pos += 1
            self.statement_count += 1
            if self.statement_count > MAX_TOKENS:
                raise PlainlyCoreError("program contains too many statements", tokens[0].line)
            line = tokens[0].line

            if first == "note":
                continue
            if first == "let":
                delimiter = next((i for i in range(1, len(tokens))
                                  if tokens[i].kind == "identifier" and words[i] == "be"), None)
                if delimiter is None or delimiter == 1:
                    raise PlainlyCoreError(
                        "use: let name [as type] be expression (names may contain up to %d words)" % MAX_NAME_WORDS,
                        line,
                    )
                annotation = next((i for i in range(1, delimiter)
                                   if tokens[i].kind == "identifier" and words[i] == "as"), None)
                name_end = annotation if annotation is not None else delimiter
                name_tokens = tokens[1:name_end]
                name = " ".join(token.value for token in name_tokens)
                if any(token.kind != "identifier" for token in name_tokens) or not is_valid_name(name):
                    raise PlainlyCoreError("invalid variable name; use up to %d ordinary words" % MAX_NAME_WORDS, line)
                type_hint = None
                if annotation is not None:
                    type_tokens = tokens[annotation + 1:delimiter]
                    if len(type_tokens) != 1 or type_tokens[0].kind != "identifier":
                        raise PlainlyCoreError("use one type name after 'as'", line)
                    type_hint = type_tokens[0].value.lower()
                    if type_hint not in ("number", "text", "boolean", "yesno", "list", "record", "any"):
                        raise PlainlyCoreError("unknown variable type %r" % type_hint, line)
                    if type_hint == "yesno":
                        type_hint = "boolean"
                result.append(Statement("let", name, self.expression(tokens[delimiter + 1:]), (), (), line, type_hint))
            elif first == "set":
                delimiter = next((i for i in range(1, len(tokens))
                                  if tokens[i].kind == "identifier" and words[i] == "to"), None)
                if delimiter is None or delimiter == 1:
                    raise PlainlyCoreError(
                        "use: set name to expression (names may contain up to %d words)" % MAX_NAME_WORDS,
                        line,
                    )
                name_tokens = tokens[1:delimiter]
                name = " ".join(token.value for token in name_tokens)
                if any(token.kind != "identifier" for token in name_tokens) or not is_valid_name(name):
                    raise PlainlyCoreError("invalid variable name; use up to %d ordinary words" % MAX_NAME_WORDS, line)
                result.append(Statement("set", name, self.expression(tokens[delimiter + 1:]), (), (), line))
            elif first in ("say", "show", "display", "print"):
                result.append(Statement("say", None, self.expression(tokens[1:]), (), (), line))
            elif first == "if":
                if len(tokens) < 3 or words[-1] != "then":
                    raise PlainlyCoreError("use: if expression then", line)
                condition = self.expression(tokens[1:-1])
                body = self.block(("otherwise",), depth + 1, in_function)
                alternate = ()
                if self.peek() and self.line_text(self.peek())[0] == "otherwise":
                    other = self.peek()
                    if len(other) != 1:
                        raise PlainlyCoreError("'otherwise' must be on its own line", other[0].line)
                    self.pos += 1
                    alternate = self.block(depth=depth + 1, in_function=in_function)
                if not self.peek() or self.line_text(self.peek()) != ["end", "if"]:
                    raise PlainlyCoreError("if block needs 'end if'", line)
                self.pos += 1
                result.append(Statement("if", None, condition, tuple(body), tuple(alternate), line))
            elif first == "while":
                if len(tokens) < 3 or words[-1] != "do":
                    raise PlainlyCoreError("use: while expression do", line)
                condition = self.expression(tokens[1:-1])
                body = self.block(depth=depth + 1, in_function=in_function)
                if not self.peek() or self.line_text(self.peek()) != ["end", "while"]:
                    raise PlainlyCoreError("while block needs 'end while'", line)
                self.pos += 1
                result.append(Statement("while", None, condition, tuple(body), (), line))
            elif first == "repeat":
                if len(tokens) < 4 or words[-2:] != ["times", "do"]:
                    raise PlainlyCoreError("use: repeat number times do", line)
                count = self.expression(tokens[1:-2])
                body = self.block(depth=depth + 1, in_function=in_function)
                if not self.peek() or self.line_text(self.peek()) != ["end", "repeat"]:
                    raise PlainlyCoreError("repeat block needs 'end repeat'", line)
                self.pos += 1
                result.append(Statement("repeat", None, count, tuple(body), (), line))
            elif first == "try":
                if len(tokens) != 2 or words[1] != "do":
                    raise PlainlyCoreError("use: try do", line)
                body = self.block(("catch",), depth + 1, in_function)
                catch_tokens = self.peek()
                if not catch_tokens:
                    raise PlainlyCoreError("try block needs 'catch name do' and 'end try'", line)
                catch_words = self.line_text(catch_tokens)
                if (len(catch_tokens) != 3 or catch_words[0] != "catch"
                        or catch_tokens[1].kind != "identifier" or catch_words[2] != "do"):
                    raise PlainlyCoreError("use: catch error_name do", catch_tokens[0].line)
                error_name = catch_tokens[1].value
                if not is_valid_name(error_name):
                    raise PlainlyCoreError("catch variable must be a valid simple name", catch_tokens[0].line)
                self.pos += 1
                handler = self.block(depth=depth + 1, in_function=in_function)
                if not self.peek() or self.line_text(self.peek()) != ["end", "try"]:
                    raise PlainlyCoreError("try block needs 'end try'", line)
                self.pos += 1
                result.append(Statement("try", error_name, None, tuple(body), tuple(handler), line))
            elif first == "import":
                if depth != 0 or in_function:
                    raise PlainlyCoreError("imports must be at the top level", line)
                if len(tokens) != 2 or tokens[1].kind != "string":
                    raise PlainlyCoreError('use: import "relative/module.plain"', line)
                module_path = tokens[1].value
                normalized_path = module_path.replace(chr(92), "/")
                if (not module_path or len(module_path) > 240
                        or module_path.startswith((chr(47), chr(92))) or "\x00" in module_path
                        or any(part in ("", ".", "..") for part in normalized_path.split("/"))
                        or not module_path.lower().endswith(".plain")):
                    raise PlainlyCoreError("module path must be a relative .plain file inside the project", line)
                result.append(Statement("import", module_path, None, (), (), line))
            elif first == "define":
                if depth != 0 or in_function:
                    raise PlainlyCoreError("function definitions must be at the top level", line)
                if len(tokens) < 5 or tokens[1].kind != "identifier" or tokens[2].value != "(":
                    raise PlainlyCoreError("use: define name(parameter as type) returns type do", line)
                name = words[1]
                if not _NAME_WORD.fullmatch(name) or name in _RESERVED_NAME_WORDS or name in _BUILTIN_FUNCTIONS:
                    raise PlainlyCoreError("invalid function name", line)
                if words[-1] != "do":
                    raise PlainlyCoreError("function definition must end with 'do'", line)
                close_index = next((i for i in range(3, len(tokens) - 1) if tokens[i].value == ")"), None)
                if close_index is None:
                    raise PlainlyCoreError("function definition needs a closing ')'", line)
                signature_tail = tokens[close_index + 1:-1]
                return_type = None
                if signature_tail:
                    if (len(signature_tail) != 2 or signature_tail[0].value.lower() != "returns"
                            or signature_tail[1].kind != "identifier"):
                        raise PlainlyCoreError("use 'returns type' after the parameter list", line)
                    return_type = signature_tail[1].value.lower()
                    if return_type == "yesno":
                        return_type = "boolean"
                    if return_type not in ("number", "text", "boolean", "list", "record", "any"):
                        raise PlainlyCoreError("unknown function return type", line)
                segments = []
                current = []
                for item in tokens[3:close_index]:
                    if item.value == ",":
                        if not current:
                            raise PlainlyCoreError("empty function parameter", line)
                        segments.append(current)
                        current = []
                    else:
                        current.append(item)
                if current:
                    segments.append(current)
                elif segments:
                    raise PlainlyCoreError("function parameter list cannot end with a comma", line)
                params = []
                parameter_types = []
                for segment in segments:
                    if (len(segment) not in (1, 3) or segment[0].kind != "identifier"
                            or (len(segment) == 3 and
                                (segment[1].value.lower() != "as" or segment[2].kind != "identifier"))):
                        raise PlainlyCoreError("use parameter or parameter as type in the function signature", line)
                    param = segment[0].value
                    if param.lower() in _RESERVED_NAME_WORDS or param in params:
                        raise PlainlyCoreError("invalid or duplicate function parameter", line)
                    hint = segment[2].value.lower() if len(segment) == 3 else None
                    if hint == "yesno":
                        hint = "boolean"
                    if hint is not None and hint not in ("number", "text", "boolean", "list", "record", "any"):
                        raise PlainlyCoreError("unknown function parameter type", line)
                    params.append(param)
                    parameter_types.append(hint)
                if len(params) > 16:
                    raise PlainlyCoreError("a function may have at most 16 parameters", line)
                body = self.block(depth=depth + 1, in_function=True)
                if not self.peek() or self.line_text(self.peek()) != ["end", "define"]:
                    raise PlainlyCoreError("function definition needs 'end define'", line)
                self.pos += 1
                result.append(Statement("define", name, tuple(params), tuple(body), (), line,
                                        None, tuple(parameter_types), return_type))
            elif first == "return":
                if not in_function:
                    raise PlainlyCoreError("'return' can only be used inside a function", line)
                result.append(Statement("return", None, self.expression(tokens[1:]), (), (), line))
            elif first == "otherwise" or first == "end":
                raise PlainlyCoreError("unexpected block ending", line)
            else:
                raise PlainlyCoreError("unknown statement %r" % tokens[0].value, line)
        return result

    def parse(self):
        statements = self.block()
        if self.pos != len(self.lines):
            token = self.peek()[0]
            raise PlainlyCoreError("unexpected block ending", token.line)
        return Program(tuple(statements))


def parse(source):
    return Parser(tokenize(source)).parse()


def parse_file(path, max_modules=128, max_depth=16, max_total_bytes=8 * MAX_SOURCE_BYTES):
    """Parse a .plain entry file and expand safe, project-local imports.

    Imports are relative to the importing file and cannot escape the entry
    file's directory. Files are UTF-8, bounded individually and in aggregate,
    and module cycles are rejected. This is a source loader, not a sandbox.
    """
    import os

    if (type(max_modules) is not int or not 1 <= max_modules <= 4096
            or type(max_depth) is not int or not 0 <= max_depth <= 64
            or type(max_total_bytes) is not int or not MAX_SOURCE_BYTES <= max_total_bytes <= 64 * MAX_SOURCE_BYTES):
        raise PlainlyCoreError("invalid module-loader limits")
    try:
        root = os.path.realpath(os.path.dirname(os.path.abspath(path)))
        entry = os.path.realpath(path)
        if os.path.commonpath((root, entry)) != root:
            raise PlainlyCoreError("entry file must be inside its project directory")
    except (OSError, ValueError):
        raise PlainlyCoreError("could not resolve the Plainly project directory") from None

    active = set()
    loaded = {}
    total_bytes = [0]

    def load(filename, depth):
        if depth > max_depth:
            raise PlainlyCoreError("module import depth limit exceeded")
        try:
            resolved = os.path.realpath(filename)
            if os.path.commonpath((root, resolved)) != root:
                raise PlainlyCoreError("module import escapes the project directory")
        except (OSError, ValueError):
            raise PlainlyCoreError("could not resolve imported module") from None
        if resolved in active:
            raise PlainlyCoreError("cyclic module import detected")
        if resolved in loaded:
            # Modules execute only once per project, even when several modules
            # import the same dependency.
            return Program(())
        if len(loaded) >= max_modules:
            raise PlainlyCoreError("project imports too many modules")
        source = read_source_file(resolved)
        total_bytes[0] += len(source.encode("utf-8"))
        if total_bytes[0] > max_total_bytes:
            raise PlainlyCoreError("combined module source exceeds the project limit")
        active.add(resolved)
        try:
            parsed = parse(source)
            expanded = []
            for statement in parsed.statements:
                if statement.kind != "import":
                    expanded.append(statement)
                    continue
                relative = statement.value.replace(chr(92), "/")
                if os.path.isabs(statement.value) or any(
                    part in ("", ".", "..") for part in relative.split("/")
                ):
                    raise PlainlyCoreError("module path must stay inside the project", statement.line)
                target = os.path.join(os.path.dirname(resolved), *relative.split("/"))
                expanded.extend(load(target, depth + 1).statements)
            result = Program(tuple(expanded))
            loaded[resolved] = result
            return result
        finally:
            active.remove(resolved)

    return load(entry, 0)


def _show(value, depth=0):
    if depth > MAX_AST_DEPTH:
        raise PlainlyCoreError("display value nesting is too deep")
    if isinstance(value, bool):
        return "yes" if value else "no"
    if isinstance(value, float):
        return str(int(value)) if value.is_integer() else "%.12g" % value
    if isinstance(value, list):
        return "[" + ", ".join(_show(item, depth + 1) for item in value) + "]"
    if isinstance(value, dict):
        return "{" + ", ".join(json.dumps(key, ensure_ascii=False) + ": " + _show(item, depth + 1)
                               for key, item in sorted(value.items())) + "}"
    return str(value)


def _is_number(value):
    return isinstance(value, (int, float)) and not isinstance(value, bool)


def _record_value(args, line):
    if len(args) % 2 or len(args) > 64:
        raise PlainlyCoreError("record needs up to 32 key/value pairs", line)
    result = {}
    for index in range(0, len(args), 2):
        key = args[index]
        if not isinstance(key, str) or not key or len(key) > 64:
            raise PlainlyCoreError("record field names must be non-empty text up to 64 characters", line)
        if key in result:
            raise PlainlyCoreError("record contains duplicate field %r" % key, line)
        result[key] = args[index + 1]
    return result


def _record_field(record, key, line):
    if not isinstance(record, dict) or not isinstance(key, str):
        raise PlainlyCoreError("field needs a record and a text field name", line)
    if key not in record:
        raise PlainlyCoreError("record has no field %r" % key, line)
    return record[key]


def _record_contains_reference(target, candidate, line):
    pending = [(candidate, 0)]
    seen = set()
    visited = 0
    while pending:
        current, depth = pending.pop()
        if current is target:
            return True
        if depth > MAX_AST_DEPTH:
            raise PlainlyCoreError("record value nesting is too deep", line)
        if isinstance(current, (list, dict)):
            identity = id(current)
            if identity in seen:
                continue
            seen.add(identity)
            visited += 1
            if visited > MAX_RUNTIME_VALUES:
                raise PlainlyCoreError("record value is too large", line)
            children = current.values() if isinstance(current, dict) else current
            pending.extend((item, depth + 1) for item in children)
    return False


def _record_set_field(record, key, value, line):
    if not isinstance(record, dict) or not isinstance(key, str):
        raise PlainlyCoreError("set_field needs a record and a text field name", line)
    if key not in record and len(record) >= 32:
        raise PlainlyCoreError("record cannot contain more than 32 fields", line)
    if not key or len(key) > 64:
        raise PlainlyCoreError("record field names must be non-empty text up to 64 characters", line)
    if _record_contains_reference(record, value, line):
        raise PlainlyCoreError("record update would create a cyclic value", line)
    record[key] = value
    return value


def _record_keys(record, line):
    if not isinstance(record, dict):
        raise PlainlyCoreError("keys needs a record", line)
    return list(record.keys())


def _record_values(record, line):
    if not isinstance(record, dict):
        raise PlainlyCoreError("values needs a record", line)
    return list(record.values())


def _record_has_field(record, key, line):
    if not isinstance(record, dict) or not isinstance(key, str):
        raise PlainlyCoreError("has_field needs a record and a text field name", line)
    return key in record


def _record_remove_field(record, key, line):
    if not isinstance(record, dict) or not isinstance(key, str):
        raise PlainlyCoreError("remove_field needs a record and a text field name", line)
    if key not in record:
        raise PlainlyCoreError("record has no field %r" % key, line)
    return record.pop(key)


class _ReturnSignal(Exception):
    def __init__(self, value):
        self.value = value


class Interpreter:
    def __init__(self, output=None, max_steps=MAX_STEPS):
        if isinstance(max_steps, bool) or not isinstance(max_steps, int) or not 1 <= max_steps <= MAX_STEPS:
            raise PlainlyCoreError("execution budget must be an integer from 1 to %d" % MAX_STEPS)
        self.variables = {}
        self.active_frames = [self.variables]
        self.functions = {}
        self.type_frames = [{}]
        self.call_depth = 0
        self.output = output if output is not None else []
        self.output_bytes = 0
        self.steps = max_steps

    def tick(self, line):
        self.steps -= 1
        if self.steps < 0:
            raise PlainlyCoreError("execution step limit exceeded", line, catchable=False)

    def checked_number(self, value, line):
        if not _is_number(value):
            raise PlainlyCoreError("this operation needs numbers", line)
        try:
            finite = math.isfinite(float(value))
        except (OverflowError, ValueError):
            finite = False
        if not finite or abs(value) > MAX_NUMBER_MAGNITUDE:
            raise PlainlyCoreError("number is outside the supported range", line)
        return value

    def store_value(self, name, value, line, is_new):
        if is_new and sum(len(frame) for frame in self.active_frames) >= MAX_VARIABLES:
            raise PlainlyCoreError("program declares too many variables across active calls", line)
        pending = [value]
        for frame in self.active_frames:
            pending.extend(v for key, v in frame.items()
                           if not (frame is self.variables and key == name))
        total = 0
        text_bytes = 0
        while pending:
            current = pending.pop()
            total += 1
            if total > MAX_RUNTIME_VALUES:
                raise PlainlyCoreError("runtime value limit exceeded", line)
            if isinstance(current, str):
                text_bytes += len(current.encode("utf-8"))
                if text_bytes > MAX_TEXT_LENGTH:
                    raise PlainlyCoreError("combined runtime text limit exceeded", line)
            elif isinstance(current, list):
                if len(current) > MAX_COLLECTION_ITEMS:
                    raise PlainlyCoreError("list contains too many items", line)
                pending.extend(current)
            elif isinstance(current, dict):
                if len(current) > 32:
                    raise PlainlyCoreError("record contains too many fields", line)
                for key, item in current.items():
                    if not isinstance(key, str) or not key or len(key) > 64:
                        raise PlainlyCoreError("record contains an invalid field name", line)
                    pending.extend((key, item))
            elif _is_number(current):
                self.checked_number(current, line)
            elif not isinstance(current, bool):
                raise PlainlyCoreError("unsupported runtime value", line)
        self.variables[name] = value

    def evaluate(self, expr):
        self.tick(expr.line)
        kind, value = expr.kind, expr.value
        if kind == "literal":
            return self.checked_number(value, expr.line) if _is_number(value) else value
        if kind == "name":
            if value not in self.variables:
                raise PlainlyCoreError("unknown name %r" % value, expr.line)
            return self.variables[value]
        if kind == "list":
            return [self.evaluate(item) for item in expr.children]
        if kind == "field":
            return _record_field(self.evaluate(expr.children[0]), value, expr.line)
        if kind == "unary":
            child = self.evaluate(expr.children[0])
            if value == "not":
                if not isinstance(child, bool):
                    raise PlainlyCoreError("'not' needs a yes/no value", expr.line)
                return not child
            return self.checked_number(-self.checked_number(child, expr.line), expr.line)
        if kind == "call":
            args = [self.evaluate(item) for item in expr.children]
            if value == "record":
                return _record_value(args, expr.line)
            if value == "field" and len(args) == 2:
                return _record_field(args[0], args[1], expr.line)
            if value == "set_field" and len(args) == 3:
                return _record_set_field(args[0], args[1], args[2], expr.line)
            if value == "keys" and len(args) == 1:
                return _record_keys(args[0], expr.line)
            if value == "values" and len(args) == 1:
                return _record_values(args[0], expr.line)
            if value == "has_field" and len(args) == 2:
                return _record_has_field(args[0], args[1], expr.line)
            if value == "remove_field" and len(args) == 2:
                return _record_remove_field(args[0], args[1], expr.line)
            if value == "length" and len(args) == 1 and isinstance(args[0], (str, list, dict)):
                return len(args[0])
            if value == "at" and len(args) == 2 and isinstance(args[0], list):
                index = self.checked_number(args[1], expr.line)
                if int(index) != index:
                    raise PlainlyCoreError("at needs a whole-number position", expr.line)
                if index < 1 or index > len(args[0]):
                    raise PlainlyCoreError("list position is outside the list", expr.line)
                return args[0][int(index) - 1]
            if value == "sqrt" and len(args) == 1:
                number = self.checked_number(args[0], expr.line)
                if number < 0:
                    raise PlainlyCoreError("square root needs a non-negative number", expr.line)
                return self.checked_number(math.sqrt(number), expr.line)
            if value == "absolute" and len(args) == 1:
                return self.checked_number(abs(self.checked_number(args[0], expr.line)), expr.line)
            if value in ("largest", "smallest") and len(args) == 1 and isinstance(args[0], list):
                if not args[0]:
                    raise PlainlyCoreError(value + " needs a non-empty list", expr.line)
                if not all(_is_number(item) for item in args[0]):
                    raise PlainlyCoreError(value + " needs a list of numbers", expr.line)
                result = max(args[0]) if value == "largest" else min(args[0])
                return self.checked_number(result, expr.line)
            if value == "contains" and len(args) == 2:
                if isinstance(args[0], str) and isinstance(args[1], str):
                    return args[1] in args[0]
                if isinstance(args[0], list):
                    return any(type(item) is type(args[1]) and item == args[1] for item in args[0])
            if value in ("starts_with", "ends_with") and len(args) == 2 and all(isinstance(x, str) for x in args):
                return args[0].startswith(args[1]) if value == "starts_with" else args[0].endswith(args[1])
            if value in ("uppercase", "lowercase", "trim") and len(args) == 1 and isinstance(args[0], str):
                result = args[0].upper() if value == "uppercase" else args[0].lower() if value == "lowercase" else args[0].strip()
                if len(result.encode("utf-8")) > MAX_TEXT_LENGTH:
                    raise PlainlyCoreError("text result is too large", expr.line)
                return result
            if value == "split" and len(args) == 2 and all(isinstance(x, str) for x in args):
                if not args[1]:
                    raise PlainlyCoreError("split separator cannot be empty", expr.line)
                parts = args[0].split(args[1], MAX_COLLECTION_ITEMS)
                if len(parts) > MAX_COLLECTION_ITEMS:
                    raise PlainlyCoreError("split result contains too many items", expr.line)
                return parts
            if value == "join" and len(args) == 2 and isinstance(args[0], list) and isinstance(args[1], str):
                if not all(isinstance(item, str) for item in args[0]):
                    raise PlainlyCoreError("join needs a list of text values", expr.line)
                result = args[1].join(args[0])
                if len(result.encode("utf-8")) > MAX_TEXT_LENGTH:
                    raise PlainlyCoreError("text result is too large", expr.line)
                return result
            if value in ("round", "floor", "ceil") and len(args) == 1:
                number = self.checked_number(args[0], expr.line)
                result = round(number) if value == "round" else math.floor(number) if value == "floor" else math.ceil(number)
                return self.checked_number(result, expr.line)
            function = self.functions.get(value)
            if function is not None:
                parameters, parameter_types, return_type, body = function
                if len(args) != len(parameters):
                    raise PlainlyCoreError(
                        "function %r expects %d inputs but received %d" % (value, len(parameters), len(args)),
                        expr.line,
                    )
                if self.call_depth >= MAX_FUNCTION_CALL_DEPTH:
                    raise PlainlyCoreError("function call depth limit exceeded", expr.line)
                previous = self.variables
                self.variables = {}
                self.active_frames.append(self.variables)
                self.type_frames.append({})
                self.call_depth += 1
                try:
                    for name, argument, expected in zip(parameters, args, parameter_types):
                        if expected:
                            _check_value_type(argument, expected, expr.line)
                        self.store_value(name, argument, expr.line, True)
                    try:
                        self.execute_block(body)
                    except _ReturnSignal as signal:
                        if return_type:
                            _check_value_type(signal.value, return_type, expr.line)
                        return signal.value
                    if return_type:
                        _check_value_type(False, return_type, expr.line)
                    return False
                finally:
                    self.call_depth -= 1
                    self.active_frames.pop()
                    self.type_frames.pop()
                    self.variables = previous
            raise PlainlyCoreError("unknown function or wrong inputs for %r" % value, expr.line)

        left = self.evaluate(expr.children[0])
        # Keep boolean operators short-circuiting.
        if value == "and":
            if not isinstance(left, bool):
                raise PlainlyCoreError("'and' needs yes/no values", expr.line)
            return False if not left else self._boolean(self.evaluate(expr.children[1]), expr.line)
        if value == "or":
            if not isinstance(left, bool):
                raise PlainlyCoreError("'or' needs yes/no values", expr.line)
            return True if left else self._boolean(self.evaluate(expr.children[1]), expr.line)
        right = self.evaluate(expr.children[1])

        if value in ("+", "-", "*", "/", "//", "%", "**"):
            if value == "+" and isinstance(left, str) and isinstance(right, str):
                result = left + right
                if len(result.encode("utf-8")) > MAX_TEXT_LENGTH:
                    raise PlainlyCoreError("text result is too large", expr.line)
                return result
            a = self.checked_number(left, expr.line)
            b = self.checked_number(right, expr.line)
            if value in ("/", "//", "%") and b == 0:
                raise PlainlyCoreError("division by zero", expr.line)
            try:
                if value == "+": result = a + b
                elif value == "-": result = a - b
                elif value == "*":
                    if abs(a) > 1e50 or abs(b) > 1e50:
                        raise PlainlyCoreError("multiplication inputs are too large", expr.line)
                    result = a * b
                elif value == "/": result = a / b
                elif value == "//": result = a // b
                elif value == "%": result = a % b
                else:
                    if abs(b) > 10000:
                        raise PlainlyCoreError("exponent is too large", expr.line)
                    result = a ** b
            except (OverflowError, ValueError, ZeroDivisionError):
                raise PlainlyCoreError("the calculation is outside the supported range", expr.line)
            return self.checked_number(result, expr.line)

        if value in ("==", "!="):
            if type(left) is not type(right) and not (_is_number(left) and _is_number(right)):
                equal = False
            else:
                equal = left == right
            return equal if value == "==" else not equal
        if value in ("<", "<=", ">", ">="):
            if type(left) is not type(right) and not (_is_number(left) and _is_number(right)):
                raise PlainlyCoreError("comparison values must have matching types", expr.line)
            if not (_is_number(left) or isinstance(left, str)):
                raise PlainlyCoreError("these values cannot be ordered", expr.line)
            return {"<": left < right, "<=": left <= right,
                    ">": left > right, ">=": left >= right}[value]
        raise PlainlyCoreError("unsupported operation", expr.line)

    def _boolean(self, value, line):
        if not isinstance(value, bool):
            raise PlainlyCoreError("condition needs a yes/no value", line)
        return value

    def execute_block(self, statements):
        for statement in statements:
            if statement.kind == "define":
                if statement.value in self.functions:
                    raise PlainlyCoreError("function %r is already defined" % statement.value, statement.line)
                self.functions[statement.value] = (
                    statement.expression, statement.parameter_types, statement.return_type, statement.body
                )
        for statement in statements:
            self.tick(statement.line)
            kind = statement.kind
            if kind == "define":
                continue
            if kind == "return":
                if self.call_depth <= 0:
                    raise PlainlyCoreError("'return' can only run inside a function", statement.line)
                raise _ReturnSignal(self.evaluate(statement.expression))
            if kind == "let":
                if statement.value in self.variables:
                    raise PlainlyCoreError("name %r has already been declared" % statement.value, statement.line)
                value = self.evaluate(statement.expression)
                if statement.type_hint:
                    _check_value_type(value, statement.type_hint, statement.line)
                    self.type_frames[-1][statement.value] = statement.type_hint
                self.store_value(statement.value, value, statement.line, True)
            elif kind == "set":
                if statement.value not in self.variables:
                    raise PlainlyCoreError("cannot set unknown name %r" % statement.value, statement.line)
                value = self.evaluate(statement.expression)
                expected_type = self.type_frames[-1].get(statement.value)
                if expected_type:
                    _check_value_type(value, expected_type, statement.line)
                self.store_value(statement.value, value, statement.line, False)
            elif kind == "try":
                try:
                    self.execute_block(statement.body)
                except PlainlyCoreError as error:
                    if not error.catchable:
                        raise
                    error_name = statement.value
                    if error_name in self.variables:
                        raise PlainlyCoreError("catch variable %r is already declared" % error_name,
                                               statement.line) from None
                    message = str(error)
                    if len(message.encode("utf-8")) > MAX_TEXT_LENGTH:
                        message = message.encode("utf-8")[:MAX_TEXT_LENGTH].decode("utf-8", "ignore")
                    self.store_value(error_name, message, statement.line, True)
                    try:
                        self.execute_block(statement.alternate)
                    finally:
                        self.variables.pop(error_name, None)
                        self.type_frames[-1].pop(error_name, None)
            elif kind == "say":
                value = _show(self.evaluate(statement.expression))
                output_size = len(value.encode("utf-8")) + 1
                if output_size > MAX_OUTPUT_BYTES - self.output_bytes:
                    raise PlainlyCoreError("program output exceeded the 1 MiB limit", statement.line)
                self.output_bytes += output_size
                self.output.append(value)
            elif kind == "if":
                condition = self._boolean(self.evaluate(statement.expression), statement.line)
                self.execute_block(statement.body if condition else statement.alternate)
            elif kind == "while":
                while self._boolean(self.evaluate(statement.expression), statement.line):
                    self.execute_block(statement.body)
            elif kind == "repeat":
                count = self.evaluate(statement.expression)
                if not _is_number(count) or int(count) != count or count < 0 or count > MAX_REPEAT:
                    raise PlainlyCoreError("repeat needs a whole number from 0 to %d" % MAX_REPEAT, statement.line)
                for _ in range(int(count)):
                    self.tick(statement.line)
                    self.execute_block(statement.body)
            else:
                raise PlainlyCoreError("unsupported statement", statement.line)




_TYPE_NAMES = frozenset(("number", "text", "boolean", "list", "record", "any"))


def _runtime_type(value):
    if isinstance(value, bool):
        return "boolean"
    if _is_number(value):
        return "number"
    if isinstance(value, str):
        return "text"
    if isinstance(value, list):
        return "list"
    if isinstance(value, dict):
        return "record"
    return "any"


def _type_accepts(expected, actual):
    return expected == "any" or actual == "any" or expected == actual


def _check_value_type(value, expected, line):
    actual = _runtime_type(value)
    if not _type_accepts(expected, actual):
        raise PlainlyCoreError("expected %s but received %s" % (expected, actual), line)


def _infer_expression_type(expr, environment):
    if expr.kind == "literal":
        return _runtime_type(expr.value)
    if expr.kind == "list":
        return "list"
    if expr.kind == "name":
        return environment.get(expr.value, "any")
    if expr.kind == "unary":
        return "boolean" if expr.value == "not" else "number"
    if expr.kind == "call":
        if expr.value in ("length", "sqrt", "absolute", "largest", "smallest"):
            return "number"
        if expr.value in ("contains", "starts_with", "ends_with"):
            return "boolean"
        if expr.value in ("uppercase", "lowercase", "trim", "join"):
            return "text"
        if expr.value == "split":
            return "list"
        if expr.value == "record":
            return "record"
        if expr.value in ("keys", "values"):
            return "list"
        if expr.value == "has_field":
            return "boolean"
        if expr.value == "remove_field":
            return "any"
        return "any"
    if expr.kind == "binary":
        left = _infer_expression_type(expr.children[0], environment)
        right = _infer_expression_type(expr.children[1], environment)
        if expr.value in ("and", "or", "==", "!=", "<", "<=", ">", ">="):
            return "boolean"
        if expr.value == "+" and left == right and left in ("number", "text"):
            return left
        if expr.value in ("+", "-", "*", "/", "//", "%", "**"):
            return "number"
    return "any"


def check_types(program):
    """Statically validate explicit variable and function annotations when types are knowable."""
    def block(statements, environment, return_type=None):
        env = dict(environment)
        for statement in statements:
            kind = statement.kind
            if kind == "define":
                parameters = {
                    name: (statement.parameter_types[index] or "any")
                    for index, name in enumerate(statement.expression)
                }
                block(statement.body, parameters, statement.return_type)
            elif kind == "return":
                actual = _infer_expression_type(statement.expression, env)
                if return_type and return_type != "any" and actual != "any" and actual != return_type:
                    raise PlainlyCoreError("function declares return type %s but returns %s" %
                                           (return_type, actual), statement.line)
            elif kind == "let":
                if statement.value in env:
                    raise PlainlyCoreError("name %r has already been declared" % statement.value, statement.line)
                actual = _infer_expression_type(statement.expression, env)
                expected = statement.type_hint or "any"
                if statement.type_hint and not _type_accepts(expected, actual):
                    raise PlainlyCoreError("declared %s variable %r cannot receive %s" %
                                           (expected, statement.value, actual), statement.line)
                env[statement.value] = expected
            elif kind == "set":
                actual = _infer_expression_type(statement.expression, env)
                expected = env.get(statement.value)
                if expected not in (None, "any") and not _type_accepts(expected, actual):
                    raise PlainlyCoreError("cannot assign %s to %s variable %r" %
                                           (actual, expected, statement.value), statement.line)
            elif kind == "if":
                condition = _infer_expression_type(statement.expression, env)
                if condition not in ("boolean", "any"):
                    raise PlainlyCoreError("if condition must be yes/no, not %s" % condition, statement.line)
                left = block(statement.body, env, return_type)
                right = block(statement.alternate, env, return_type)
                for name in set(left) & set(right):
                    if left[name] != right[name]:
                        env[name] = "any"
            elif kind == "while":
                condition = _infer_expression_type(statement.expression, env)
                if condition not in ("boolean", "any"):
                    raise PlainlyCoreError("while condition must be yes/no, not %s" % condition, statement.line)
                block(statement.body, env, return_type)
            elif kind == "try":
                block(statement.body, env, return_type)
                catch_env = dict(env)
                catch_env[statement.value] = "text"
                block(statement.alternate, catch_env, return_type)
            elif kind == "repeat":
                count = _infer_expression_type(statement.expression, env)
                if count not in ("number", "any"):
                    raise PlainlyCoreError("repeat count must be a number", statement.line)
                block(statement.body, env, return_type)
        return env
    block(program.statements, {})
    return program


def check_source(source):
    return check_types(parse(source))


def run_source(source, max_steps=MAX_STEPS):
    if isinstance(max_steps, bool) or not isinstance(max_steps, int) or not 1 <= max_steps <= MAX_STEPS:
        raise PlainlyCoreError("execution budget must be an integer from 1 to %d" % MAX_STEPS)
    program = check_types(parse(source))
    output = []
    Interpreter(output=output, max_steps=max_steps).execute_block(program.statements)
    return "\n".join(output) + ("\n" if output else "")


def read_source_file(path):
    import os
    import stat
    flags = os.O_RDONLY
    flags |= getattr(os, "O_BINARY", 0)
    flags |= getattr(os, "O_NOFOLLOW", 0)
    try:
        descriptor = os.open(path, flags)
    except OSError as exc:
        raise PlainlyCoreError("cannot safely open source file: %s" % exc)
    try:
        info = os.fstat(descriptor)
        if not stat.S_ISREG(info.st_mode):
            raise PlainlyCoreError("source path must be a regular file")
        if info.st_size > MAX_SOURCE_BYTES:
            raise PlainlyCoreError("source is larger than the 1 MiB limit")
        chunks = []
        total = 0
        while True:
            chunk = os.read(descriptor, min(65536, MAX_SOURCE_BYTES + 1 - total))
            if not chunk:
                break
            chunks.append(chunk)
            total += len(chunk)
            if total > MAX_SOURCE_BYTES:
                raise PlainlyCoreError("source is larger than the 1 MiB limit")
        try:
            return b"".join(chunks).decode("utf-8", errors="strict")
        except UnicodeDecodeError:
            raise PlainlyCoreError("source file must contain valid UTF-8 text")
    finally:
        os.close(descriptor)

def check_file(path):
    return check_types(parse_file(path))


def run_file(path, max_steps=MAX_STEPS):
    program = check_types(parse_file(path))
    if isinstance(max_steps, bool) or not isinstance(max_steps, int) or not 1 <= max_steps <= MAX_STEPS:
        raise PlainlyCoreError("execution budget must be an integer from 1 to %d" % MAX_STEPS)
    output = []
    Interpreter(output=output, max_steps=max_steps).execute_block(program.statements)
    return "\n".join(output) + ("\n" if output else "")


__all__ = [
    "VERSION", "PlainlyCoreError", "Program", "tokenize", "parse",
    "check_source", "run_source", "read_source_file", "parse_file", "check_file", "run_file",
]
