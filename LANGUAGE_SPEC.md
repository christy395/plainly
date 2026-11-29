# Plainly language specification — Beginner-first core

This document specifies the independent Plainly core interpreter introduced in 1.5.0. It is a deliberately small foundation, not a claim that all planned Plainly features already exist.

## Design goals

- Plainly source is processed by Plainly's own tokenizer, parser, abstract syntax tree, compiler, and virtual machine.
- The core compiler translates its own AST into versioned Plainly bytecode; it does not translate programs into Python, JavaScript, or C.
- Syntax should remain readable and English-oriented.
- Invalid operations should produce source-line diagnostics.
- Program execution must have explicit source, parser, numeric, collection, text, and instruction limits.
- Filesystem, network, process, browser, and native capabilities are not available in this core.

## Source format

A source file uses UTF-8 and the .plain extension. Each statement occupies one line. A hash (#) begins a comment outside a quoted string. A note line is ignored by the interpreter and can be used for a human-readable note.

Names use ASCII letters, digits, and underscores, and must begin with a letter or underscore. Names are case-sensitive and may contain up to six words separated by single spaces. Reserved language words and operators cannot be part of a variable name. For example, `player score` is valid.

## Beginner-friendly writing\n\nPlainly supports an easy text form that does not need quotation marks. Write `say the words Hello there` to display Hello there, or `let greeting be the words Welcome` to remember that text. The words after `the words` are treated as the text value until the end of that line. This is the first step toward a fully punctuation-free beginner syntax; older forms remain accepted while the language is rebuilt.\n\n~~~plain\nsay the words Hello there\nlet greeting be the words Welcome to Plainly\nsay greeting\n~~~\n\n## Statements

Variables may declare an optional type: `let score as number be 10`. Supported types are `number`, `text`, `boolean` (yes/no), `list`, `record`, and `any`. The independent checker rejects mismatches it can determine before execution; values whose types are unknown until runtime are checked when assigned. Untyped declarations retain dynamic behavior.

Declare a value once:

~~~plain
let score be 10
~~~

Change an existing value. Variable names can use spaces:

~~~plain
let player score be 10
set player score to player score plus 5
say player score
~~~

Display a value with `say`, `show`, `display`, or `print`:

~~~plain
say score
show "Hello from Plainly"
display "This also works"
~~~

Choose a branch:

~~~plain
if score is at least 15 then
say "Passed"
otherwise
say "Try again"
end if
~~~

Repeat while a yes/no condition is true:

~~~plain
while score is less than 20 do
set score to score plus 1
end while
~~~

Repeat a fixed number of times:

~~~plain
repeat 3 times do
say "Hello"
end repeat
~~~

Declarations currently use one program-wide variable environment. Declare loop variables before a loop and update them with set. The words `say`, `show`, `display`, and `print` are equivalent output statements.

## Values and expressions

The core supports numbers, text, yes/no values, lists, and mutable records. List values use square brackets and comma-separated expressions:

~~~plain
let scores be [12, 18, 9]
say length(scores)
say largest(scores)
~~~

Quoted text remains supported for compatibility. New learners can use the words form above without quotation marks. Unicode text is preserved.

Operators include:

| Operation | Supported spellings |
|---|---|
| Add | +, plus |
| Subtract | -, minus |
| Multiply | *, times |
| Divide | /, divided by |
| Floor divide | // |
| Remainder | % |
| Power | ** |
| Equal | ==, is, equals, is equal to |
| Not equal | !=, is not equal to, not equal to |
| Less / at most | <, less than, is less than, <=, at most, is at most |
| Greater / at least | >, greater than, is greater than, >=, at least, is at least |
| Boolean | and, or, not |

Parentheses group expressions. The and and or operators short-circuit. Conditions must evaluate to yes/no values. Numbers and text cannot be mixed in arithmetic; + joins two text values.

The first core includes these built-in functions:

- length(value) accepts text, a list, or a record.
- at(list, position) returns a list item using a one-based whole-number position and reports an error when the position is invalid.
- sqrt(number) returns the square root of a non-negative number.
- absolute(number) returns the absolute value.
- largest(list) and smallest(list) accept non-empty lists of numbers.
- contains(container, value) checks for a substring or list item.
- starts_with(text, prefix) and ends_with(text, suffix) return yes/no.
- uppercase(text), lowercase(text), and trim(text) return transformed text.
- split(text, separator) returns a bounded list of text; the separator cannot be empty.
- join(list, separator) joins a list containing only text values.
- round(number), floor(number), and ceil(number) return whole-number results.
- record(key, value, ...) creates a mutable record with up to 32 unique text field names.
- field(record, key) reads a field and reports an error for a missing field.
- set_field(record, key, value) updates or adds a field within the limit and returns the assigned value.
- length(record) returns the number of fields in a record.
- keys(record) returns field names in insertion order; values(record) returns matching field values.
- has_field(record, key) checks whether a field exists; remove_field(record, key) removes and returns an existing field.
- Record updates reject cyclic references, and record rendering has a nesting-depth limit.

~~~plain
let player as record be record("name", "Ada", "score", 42)
say field(player, "name")
set_field(player, "score", field(player, "score") plus 1)
say field(player, "score")
~~~

Records may be nested inside lists and other records. Field names are case-sensitive. Record keys and values count toward runtime value and text limits.

### User-defined functions (Core 0.2 interpreter)

The independent core interpreter supports top-level function definitions. Function names and parameters are single identifiers; parameters are comma-separated. Functions have local variables and return a value with `return`. Functions may call definitions that appear later in the file and may call themselves, subject to a maximum call depth of 64. A function that reaches its end without returning produces `no`.

~~~plain
define multiply(a, b) do
let result be a times b
return result
end define

say multiply(6, 7)
~~~

Function declarations are registered before the main program executes. Function definitions must be at the top level; nested function definitions are rejected. `return` is only valid inside a function. The AST-to-bytecode compiler and VM support the same user-defined function syntax, including recursion and a shared execution budget.

### Typed function parameters and return values (Core 0.5–0.6)

Function parameters may declare their expected type, and a function may declare the type it returns:

~~~plain
define multiply(left as number, right as number) returns number do
return left times right
end define

say multiply(6, 7)
~~~

Supported function signature types are `number`, `text`, `boolean`, `list`, `record`, and `any`. Existing untyped signatures remain valid. Known return mismatches are rejected by the checker; argument and dynamically determined return values are checked at runtime in both the AST interpreter and bytecode VM. A typed function that finishes without returning a compatible value reports a type error.

### Mutable records (Core 0.6)

Records are mutable key/value collections. Keys are text, are case-sensitive, and must be unique when constructing a record. A record can contain nested records and lists, subject to the runtime value, text, and collection limits.

~~~plain
let player as record be record("name", "Ada", "score", 42)
say field(player, "name")
set_field(player, "score", field(player, "score") plus 1)
say keys(player)
say has_field(player, "score")
say remove_field(player, "score")
~~~

The record helpers are `record(key, value, ...)`, `field(record, key)`, `set_field(record, key, value)`, `keys(record)`, `values(record)`, `has_field(record, key)`, and `remove_field(record, key)`. Records support `length(record)`. Constructors accept up to 32 key/value pairs; keys must be non-empty text within the key-length limit. Duplicate keys, missing fields, invalid key types, excessive field counts, and cyclic updates produce runtime errors. Record values and their nested contents count toward aggregate runtime limits. The AST interpreter and bytecode VM implement the same record operations.

Records are not class instances. Class declarations, methods, inheritance, and punctuation-based property access are not part of the beginner-first syntax. The explicit built-ins are the supported record interface.

### Structured error handling (Core 0.5)

A `try` block can catch a catchable runtime error. The handler receives a temporary text variable containing the line-aware error message:

~~~plain
try do
say 10 divided by 0
catch problem do
say problem
end try
~~~

Syntax, parsing, and static-checking errors happen before execution and cannot be caught by a running program. Execution-budget errors are deliberately non-catchable so a program cannot hide resource exhaustion. The catch variable exists only while the handler runs. The bytecode VM restores loop and expression-stack state when control transfers into a handler.

### Project-local modules (Core 0.3)

A source file may import another `.plain` file with a top-level relative import:

~~~plain
import "maths.plain"
say double(21)
~~~

The importer resolves paths relative to the importing file. Imports cannot escape the entry file's project directory; absolute paths, parent-directory segments, symlink-resolved escapes, cycles, excessive depth, excessive module count, and excessive combined source size are rejected. Imported statements are expanded into one program before execution or compilation. Each canonical module is expanded only once per project, even when imported from more than one file. This is a simple source-module system, not a package registry or dynamic runtime loader.

Class declarations, nullable/maybe values, asynchronous tasks, packages, and a versioned public standard-library API are not implemented in the independent core yet. Records are supported through the Core 0.6 built-ins documented above. The current checker handles explicit variable and function signatures but is not a complete generic or flow-sensitive type system.

## Current core limits

| Limit | Value |
|---|---:|
| Source file | 1 MiB |
| Source lines | 100,000 |
| Characters per line | 8,192 |
| Tokens | 50,000 |
| Expression / block nesting | 128 |
| Execution steps | 100,000 |
| Repeat count | 100,000 |
| List items | 10,000 |
| Text value / retained variable text / output | 1 MiB |
| Declared variables | 10,000 |
| Aggregate runtime values | 100,000 |
| Numeric magnitude | 10^100 |
| Function call depth | 64 |
| Imported modules | 128 per project |
| Module import depth | 16 |
| Combined imported source | 8 MiB |

The runtime also validates caller-supplied execution budgets and safely opens source files with descriptor-based checks, strict UTF-8 decoding, bounded reads, and no-follow behavior where the operating system supports it. Limits are defense-in-depth against accidental resource exhaustion. They do not turn the interpreter into a secure sandbox.

## Run and check

The independent core has separate commands while compatibility work continues:

~~~sh
plainly core-check hello.plain
plainly core-run hello.plain
plainly core-compile hello.plain
plainly core-execute hello.core.pbc
~~~

The `core-compile` command creates a checksummed, version-3 `.core.pbc` bytecode file from the independent AST. `core-execute` validates and runs that bytecode in the independent stack VM. The existing run, check, build, c, native, compile, and execute commands are legacy execution paths for the larger 1.4 language. In particular, the legacy run path still uses the existing Python-based implementation. It has not yet been replaced because the independent core does not yet implement the complete legacy language. Do not mistake the new core preview for full feature parity.

## Security boundary

The core runtime has no file, network, process, browser, native-extension, or dynamic-import statements. It does not execute source strings or generate code for another language. The current compiler and VM implementation still runs inside the host Python process, and parser/runtime defects are possible. It is not an OS sandbox and must not be used to host untrusted multi-tenant code. Use OS-level isolation, least privilege, quotas, and independent security review for hosted workloads.
