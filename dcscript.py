"""Dark Cloud scripts (.stb): the game's own script language, as text.

The game runs its town events, dungeon events and monster AI as compiled scripts for a small stack machine
(port/src/game/runscript.cpp). This module reads a .stb into functions of instructions, writes one back, and
(further down) turns the instructions into readable source and that source back into instructions.

File layout (all little-endian 32-bit words):
  header, 64 bytes: "STB\\0", main (record offset from the file start), code (offset of the code section),
                    prog (offset of the program table), prog_num, messages (offset of a town's message data that
                    follows the code, or 0), 10 words the original compiler left unset.
  program table: prog_num pairs {number, record offset from the file start}.
  code section: per function a 16-byte record {addr, name, local, arg} (offsets from the code section), 40 bytes
                the original compiler filled per argument (the game never reads them), its instructions {op, arg1, arg2} from addr up to a zero
                instruction, then the strings its PUSH_CONST 3 name (offsets from the code section).
"""
import json, os, struct

OPS = {1: 'LOAD', 2: 'ADDR', 3: 'PUSH', 4: 'POP', 5: 'STORE', 6: 'ADD', 7: 'SUB', 8: 'MUL', 9: 'DIV', 10: 'MOD',
       11: 'NEG', 12: 'ITOF', 13: 'FTOI', 14: 'CMP', 15: 'RET', 16: 'JMP', 17: 'JF', 18: 'JT', 19: 'CALL',
       20: 'PRINT', 21: 'EXT', 22: 'LABEL', 23: 'WAIT', 24: 'AND', 25: 'OR', 26: 'NOT', 27: 'END', 28: 'SKIPEND',
       29: 'SIN', 30: 'COS'}
CODES = {name: op for op, name in OPS.items()}
JUMPS = (16, 17, 18)
MAGIC = 0x425453  # "STB\0"


class ScriptError(Exception):
    pass


class Function:
    """local: frame slots, arg: how many of them are arguments, types: 10 words (1: that argument is a float),
    code: [op, arg1, arg2] with jump targets as instruction indices, CALL's arg2 as a function index and
    PUSH_CONST 3's arg2 as the string itself (bytes)."""

    def __init__(self, local=0, arg=0, types=None, code=None, name=0):
        self.local, self.arg, self.name = local, arg, name
        self.types = list(types or [0] * 10)
        self.code = code or []


class Script:
    def __init__(self):
        self.functions = []    # [Function]
        self.main = 0          # function index
        self.programs = []     # [(number, function index)]
        self.messages = b''    # town message data after the code
        self.spare = [0] * 10  # header words 6-15, kept as found


def _cstring(data, at):
    end = data.find(b'\0', at)
    if end < 0:
        raise ScriptError(f'string at {at} has no end')
    return data[at:end]


def read(data):
    """A .stb's bytes -> Script. Functions are found from the entries and the calls they make."""
    if len(data) < 64 or struct.unpack_from('<i', data, 0)[0] != MAGIC:
        raise ScriptError('not a Dark Cloud script (no STB header)')
    _, main, code, prog, prog_num, messages = struct.unpack_from('<6i', data, 0)
    script = Script()
    script.spare = list(struct.unpack_from('<10i', data, 24))
    code_end = messages if messages else len(data)
    if messages:
        script.messages = data[messages:]
    section = data[code:code_end]
    index = {}   # record offset (code relative) -> function index
    order = []

    def function_at(record):
        if record not in index:
            if not 0 <= record <= len(section) - 56:
                raise ScriptError(f'function record at {record} is outside the code')
            index[record] = len(order)
            order.append(record)
        return index[record]

    script.main = function_at(main - code)
    for i in range(prog_num):
        number, record = struct.unpack_from('<2i', data, prog + 8 * i)
        script.programs.append((number, function_at(record - code)))
    done = 0
    while done < len(order):
        record = order[done]
        addr, name, local, arg = struct.unpack_from('<4i', section, record)
        types = struct.unpack_from('<10i', section, record + 16)
        raw = []
        at = addr
        while True:
            if at + 12 > len(section):
                raise ScriptError(f'function at {record} runs past the code')
            op, a1, a2 = struct.unpack_from('<3i', section, at)
            if op == 0:
                break
            raw.append((at, op, a1, a2))
            at += 12
        where = {offset: i for i, (offset, *_) in enumerate(raw)}
        where[at] = len(raw)  # a jump to the end
        code_list = []
        for offset, op, a1, a2 in raw:
            if op in JUMPS:
                if a1 not in where:
                    raise ScriptError(f'jump to {a1} in function at {record} lands outside it')
                a1 = where[a1]
            elif op == 19:
                a2 = function_at(a2)
            elif op == 3 and a1 == 3:
                a2 = _cstring(section, a2)
            code_list.append([op, a1, a2])
        script.functions.append(Function(local, arg, types, code_list, name))
        done += 1
    # In file order, as the compiler wrote them.
    by_place = sorted(range(len(order)), key=lambda i: order[i])
    new = {old: i for i, old in enumerate(by_place)}
    script.functions = [script.functions[i] for i in by_place]
    for function in script.functions:
        for ins in function.code:
            if ins[0] == 19:
                ins[2] = new[ins[2]]
    script.main = new[script.main]
    script.programs = [(n, new[i]) for n, i in script.programs]
    return script


def write(script):
    """Script -> .stb bytes, laid out as the original compiler did."""
    head = 64 + 8 * len(script.programs)
    section = bytearray()
    records = []
    patches = []  # (offset in section, function index) for CALL
    for function in script.functions:
        record = len(section)
        records.append(record)
        addr = record + 56
        starts = [addr + 12 * i for i in range(len(function.code) + 1)]
        strings = {}
        string_at = addr + 12 * (len(function.code) + 1)
        body = bytearray()
        for op, a1, a2 in function.code:
            if op in JUMPS:
                a1 = starts[a1]
            elif op == 19:
                patches.append((addr + len(body) + 8, a2))
                a2 = 0
            elif op == 3 and a1 == 3:
                if a2 not in strings:
                    strings[a2] = string_at
                    string_at += len(a2) + 1
                a2 = strings[a2]
            body += struct.pack('<3i', op, a1, a2)
        body += bytes(12)
        section += struct.pack('<4i', addr, function.name, function.local, function.arg)
        section += struct.pack('<10i', *function.types)
        section += body
        for text in strings:
            section += text + b'\0'
        section += bytes(-len(section) % 4)
    for at, target in patches:
        struct.pack_into('<i', section, at, records[target])
    messages = head + len(section) if script.messages else 0
    out = bytearray(struct.pack('<6i', MAGIC, head + records[script.main], head, 64, len(script.programs), messages))
    out += struct.pack('<10i', *script.spare)
    for number, function in script.programs:
        out += struct.pack('<2i', number, head + records[function])
    return bytes(out + section + script.messages)


def same(a, b):
    """Whether two Scripts run alike: the same functions, reached the same way, with the same code."""
    seen = {}

    def match(i, j):
        if i in seen:
            return seen[i] == j
        seen[i] = j
        fa, fb = a.functions[i], b.functions[j]
        if (fa.local, fa.arg) != (fb.local, fb.arg) or len(fa.code) != len(fb.code):  # types: the VM never reads them
            return False
        for x, y in zip(fa.code, fb.code):
            if x[0] == 19:
                if x[:2] != y[:2] or not match(x[2], y[2]):
                    return False
            elif x != y:
                return False
        return True

    return (match(a.main, b.main) and len(a.programs) == len(b.programs) and
            all(n == m and match(i, j) for (n, i), (m, j) in zip(a.programs, b.programs)) and a.messages == b.messages)


def names(kind):
    """{number: name} of the game functions a 'event' or 'monster' script can call."""
    table = json.load(open(os.path.join(os.path.dirname(os.path.abspath(__file__)), 'dcscript_names.json'), encoding='utf-8'))
    return {int(k): v for k, v in table[kind].items()}


def monster_name(path):
    """The enemy a dun/monstor script belongs to (from the engine's monster table), or ''."""
    table = json.load(open(os.path.join(os.path.dirname(os.path.abspath(__file__)), 'dcscript_names.json'), encoding='utf-8'))
    name = os.path.basename(path.replace('\\', '/'))
    return table.get('monster_scripts', {}).get(name[:-4] if name.lower().endswith('.stb') else name, '')


def kind_of(path):
    """Monster AI (dun/monstor) calls the monster table; everything else the event table."""
    return 'monster' if '/monstor/' in path.replace('\\', '/').lower() else 'event'


# ---------------------------------------------------------------------------------------------------- source
#
# The text form (.dcs) is C-like:
#
#   script monster;                    // which game functions it calls: event (towns, dungeons) or monster (AI)
#   main = main;                       // the function run with no program number
#   program 110 = program_110;         // numbered programs the game runs
#   func program_110() {
#       int v0;  float v1;  int v2[4];
#       GET_STATUS(&v0);               // game functions by their engine name (dcscript_names.json), or ext_N
#       if (v0 >= 30 && v0 < 40) { SET_MOTION(240); } else { v1 = v1 * 0.5; }
#       while (v0 != 8) { wait; v0 = sub_3(v0, 1.5); }
#       return 0;
#   }
#
# Statements: declarations (int/float, name[n] arrays, *name pointers for arguments), assignment, if/else, while,
# break, continue, return, wait (the frame ends here and the script resumes on the next), end (the script ends),
# skip_end, print(...), calls. Expressions: + - * / % & | == != < <= > >= && || ! unary -, (int) (float) casts,
# sin(x) cos(x), &name for the game functions' out-arguments. Numbers with a point are floats. #n pushes a raw
# constant (written by the decompiler for constants no source could give). A function the decompiler can't put in
# this form is written as `asm`: its instructions one per line.

FLOAT_MODES = (8, 16, 32)
PLAIN, ARRAY, POINTER = (1, 8), (2, 16), (4, 32)
LABEL_OP = 22
PURE = {1, 2, 3, 5, 6, 7, 8, 9, 10, 11, 12, 13, 14, 19, 24, 25, 26, 29, 30}
BINARY = {6: ('+', 12), 7: ('-', 12), 8: ('*', 13), 9: ('/', 13), 10: ('%', 13), 24: ('&', 8), 25: ('|', 6)}
COMPARE = {40: ('==', 9), 41: ('!=', 9), 42: ('<', 10), 43: ('<=', 10), 44: ('>', 10), 45: ('>=', 10)}


class _Fail(Exception):
    pass


def _float_text(bits):
    value = struct.unpack('<f', struct.pack('<i', bits))[0]
    if bits < 0 or value != value or value == float('inf'):
        return None
    for digits in range(1, 12):
        text = f'{value:.{digits}g}'
        if struct.unpack('<i', struct.pack('<f', float(text)))[0] == bits:
            break
    if 'e' in text and 1e-4 <= value < 1e9:  # 600.0, not 6e+02
        text = f'{float(text):f}'.rstrip('0').rstrip('.') + '.0'
    return text if any(c in text for c in '.e') else text + '.0'


def _string_text(raw):
    out = []
    for ch in raw.decode('cp932'):
        if ch in '"\\':
            out.append('\\' + ch)
        elif ch == '\n':
            out.append('\\n')
        elif ord(ch) < 32:
            out.append(f'\\x{ord(ch):02x}')
        else:
            out.append(ch)
    return '"' + ''.join(out) + '"'


class _Node:
    def __init__(self, text, prec=15, addr=None):
        self.text, self.prec, self.addr = text, prec, addr  # addr: the variable text of an &variable

    def at(self, prec):
        return self.text if self.prec >= prec else f'({self.text})'


class _FunctionSource:
    """One function's instructions -> source lines, or _Fail when they don't have a shape this language writes."""

    def __init__(self, script, function, fnames, ext):
        self.script, self.f, self.fnames, self.ext = script, function, fnames, ext
        self.code = function.code
        self.vars = {}

    def declare(self):
        f = self.f
        uses = {}
        for op, a1, a2 in self.code:
            if op in (1, 2):
                if a2 not in PLAIN + ARRAY + POINTER or not 0 <= a1 < f.local:
                    raise _Fail(f'variable access mode {a2}')
                uses.setdefault(a1, set()).add(a2)
        params, decls = [], []
        if not 0 <= f.arg <= f.local:
            raise _Fail('argument count')
        for slot in range(f.arg):
            modes = uses.get(slot, set())
            is_float = any(m in FLOAT_MODES for m in modes)
            if modes & set(ARRAY):
                raise _Fail('indexed argument')
            pointer = bool(modes & set(POINTER))
            name = f'a{slot}'
            self.vars[slot] = (name, is_float, 'pointer' if pointer else 'plain')
            params.append(f'{"float" if is_float else "int"} {"*" if pointer else ""}{name}')
        slot = f.arg
        used = sorted(s for s in uses if s >= f.arg)
        while slot < f.local:
            modes = uses.get(slot, set())
            is_float = any(m in FLOAT_MODES for m in modes)
            name = f'v{slot}'
            kind = 'array' if modes & set(ARRAY) else 'pointer' if modes & set(POINTER) else 'plain'
            if len({k for k, m in ((1, set(PLAIN)), (2, set(ARRAY)), (3, set(POINTER))) if modes & m}) > 1:
                raise _Fail('variable used two ways')
            size = 1
            if kind == 'array':
                size = next((s for s in used if s > slot), f.local) - slot
            self.vars[slot] = (name, is_float, kind)
            typ = 'float' if is_float else 'int'
            decls.append(f'{typ} {"*" if kind == "pointer" else ""}{name}{f"[{size}]" if kind == "array" else ""};')
            slot += size
        return params, decls

    def access(self, a1, a2, stack):
        name, is_float, kind = self.vars[a1]
        want = {'plain': PLAIN, 'array': ARRAY, 'pointer': POINTER}[kind]
        if a2 != want[1 if is_float else 0]:
            raise _Fail('access mode does not match the variable')
        if kind == 'plain':
            return name
        return f'{name}[{self.pop(stack).text}]'

    @staticmethod
    def pop(stack):
        if not stack:
            raise _Fail('stack underflow')
        return stack.pop()

    def pure(self, i, stack):
        """Runs expression instruction i onto stack; returns the next index."""
        op, a1, a2 = self.code[i]
        if op == 1:
            stack.append(_Node(self.access(a1, a2, stack)))
        elif op == 2:
            target = self.access(a1, a2, stack)
            stack.append(_Node('&' + target, 14, addr=target))
        elif op == 3:
            if a1 == 1:
                stack.append(_Node(str(a2) if a2 >= 0 else f'#{a2}'))
            elif a1 == 2:
                text = _float_text(a2)
                stack.append(_Node(text if text else f'#f{a2 & 0xFFFFFFFF:#010x}'))
            elif a1 == 3:
                stack.append(_Node(_string_text(a2)))
            else:
                raise _Fail('constant kind')
        elif op == 5:
            value, target = self.pop(stack), self.pop(stack)
            if target.addr is None:
                raise _Fail('store through an expression')
            stack.append(_Node(f'{target.addr} = {value.at(2)}', 2))
        elif op in BINARY or op == 14:
            symbol, prec = BINARY[op] if op in BINARY else COMPARE.get(a1, (None, 0))
            if symbol is None:
                raise _Fail('compare kind')
            right, left = self.pop(stack), self.pop(stack)
            stack.append(_Node(f'{left.at(prec)} {symbol} {right.at(prec + 1)}', prec))
        elif op in (11, 26):
            value = self.pop(stack)
            stack.append(_Node(('-' if op == 11 else '!') + value.at(14), 14))
        elif op in (12, 13):
            value = self.pop(stack)
            stack.append(_Node(('(float)' if op == 12 else '(int)') + value.at(14), 14))
        elif op in (29, 30):
            value = self.pop(stack)
            stack.append(_Node(f'{"sin" if op == 29 else "cos"}({value.text})'))
        elif op == 19:
            callee = self.script.functions[a2]
            if a1 != 0 or len(stack) < callee.arg:
                raise _Fail('call')
            args = [stack.pop() for _ in range(callee.arg)][::-1]
            stack.append(_Node(f'{self.fnames[a2]}({", ".join(x.at(3) for x in args)})'))
        else:
            raise _Fail(f'op {op}')
        return i + 1

    def expression(self, i, end):
        """The instructions from i up to end as one value."""
        stack = []
        while i < end:
            i = self.logic(i, stack) if self.code[i][0] in (17, 18) else self.pure(i, stack)
        if len(stack) != 1:
            raise _Fail('expression leaves no single value')
        return stack[0]

    def logic(self, i, stack):
        op, target, keep = self.code[i]
        if keep != 1 or not i < target < len(self.code) or self.code[target][0] != LABEL_OP:
            raise _Fail('jump inside an expression')
        left = self.pop(stack)
        right = self.expression(i + 1, target)
        symbol, prec = ('&&', 5) if op == 17 else ('||', 4)
        stack.append(_Node(f'{left.at(prec)} {symbol} {right.at(prec + 1)}', prec))
        return target + 1

    def block(self, i, end, loops, depth):
        out = []
        pad = '    ' * depth
        stack = []
        while i < end:
            op, a1, a2 = self.code[i]
            if op in PURE:
                i = self.pure(i, stack)
                continue
            if op in (17, 18) and a2 == 1:
                i = self.logic(i, stack)
                continue
            if op == LABEL_OP:
                if stack:
                    raise _Fail('label inside an expression')
                loop = self.while_at(i, end)
                if loop is None:
                    raise _Fail('label that starts no loop')
                jf, exit_label = loop
                cond = self.expression(i + 1, jf)
                out.append(f'{pad}while ({cond.text}) {{')
                out += self.block(jf + 1, exit_label - 1, loops + [(i, exit_label)], depth + 1)
                out.append(f'{pad}}}')
                i = exit_label + 1
                continue
            if op == 17:  # if
                cond = self.pop(stack)
                if stack or not i < a1 <= end or self.code[a1][0] != LABEL_OP:
                    raise _Fail('if')
                t = a1
                before = self.code[t - 1]
                out.append(f'{pad}if ({cond.text}) {{')
                if (before[0] == 16 and t - 1 > i and t < before[1] <= end and before[1] < len(self.code)
                        and self.code[before[1]][0] == LABEL_OP):
                    y = before[1]
                    out += self.block(i + 1, t - 1, loops, depth + 1)
                    out.append(f'{pad}}} else {{')
                    out += self.block(t + 1, y, loops, depth + 1)
                    out.append(f'{pad}}}')
                    i = y + 1
                else:
                    out += self.block(i + 1, t, loops, depth + 1)
                    out.append(f'{pad}}}')
                    i = t + 1
                continue
            if op == 16:
                if stack or not loops:
                    raise _Fail('jump outside a loop')
                head, exit_label = loops[-1]
                if a1 == exit_label:
                    out.append(f'{pad}break;')
                elif a1 == head:
                    out.append(f'{pad}continue;')
                else:
                    raise _Fail('jump that is no break or continue')
                i += 1
                continue
            if op == 4:
                value = self.pop(stack)
                if stack:
                    raise _Fail('values left at a statement')
                out.append(f'{pad}{value.text};')
            elif op in (21, 20):
                if len(stack) != a1 or (op == 21 and a1 < 1):
                    raise _Fail('call arguments')
                args, stack = stack, []
                if op == 20:
                    out.append(f'{pad}print({", ".join(x.at(3) for x in args)});')
                else:
                    number = args[0].text
                    name = self.ext.get(int(number)) if number.isdigit() else None
                    if not number.isdigit():
                        raise _Fail('game function number is no constant')
                    out.append(f'{pad}{name or "ext_" + number}({", ".join(x.at(3) for x in args[1:])});')
            elif op == 15:
                value = self.pop(stack)
                if stack:
                    raise _Fail('values left at return')
                out.append(f'{pad}return {value.text};')
            elif op in (23, 27, 28):
                if stack:
                    raise _Fail('values left at wait/end')
                out.append(pad + {23: 'wait;', 27: 'end;', 28: 'skip_end;'}[op])
            else:
                raise _Fail(f'op {op}')
            i += 1
        if stack:
            raise _Fail('values left at the end of a block')
        return out

    def while_at(self, head, end):
        """head: a LABEL. A while loop is LABEL h, condition, JF e, body, JMP h, LABEL e."""
        for k in range(head + 1, end):
            op, a1, a2 = self.code[k]
            if op == 17 and a2 == 0:
                e = a1
                if (head < k < e <= end and self.code[e][0] == LABEL_OP and self.code[e - 1][0] == 16
                        and self.code[e - 1][1] == head):
                    return k, e
                return None
            if op not in PURE and op not in (17, 18, LABEL_OP):
                return None
        return None

    def source(self, name):
        params, decls = self.declare()
        body = self.block(0, len(self.code), [], 1)
        lines = [f'func {name}({", ".join(params)}) {{']
        lines += ['    ' + d for d in decls]
        return lines + body + ['}']

    def asm(self, name, why):
        f = self.f
        targets = {a1 for op, a1, _ in self.code if op in JUMPS}
        lines = [f'// written as instructions: {why}',
                 f'func {name} asm args {f.arg} locals {f.local} types {" ".join(map(str, f.types))} {{']
        for i, ins in enumerate(self.code + [None]):
            if i in targets:
                lines.append(f'  @{i}:')
            if ins is None:
                break
            op, a1, a2 = ins
            text = OPS.get(op, str(op))
            if op in JUMPS:
                lines.append(f'    {text} @{a1} {a2}')
            elif op == 19:
                lines.append(f'    {text} {a1} {self.fnames[a2]}')
            elif op == 3 and a1 == 3:
                lines.append(f'    {text} 3 {_string_text(a2)}')
            else:
                lines.append(f'    {text} {a1} {a2}')
        return lines + ['}']


# When the game runs a monster's programs (monstorunit.cpp).
MONSTER_PROGRAMS = {1: 'set up, when the monster is loaded', 50: 'first frame after it shows itself',
                    100: 'its behaviour: runs again whenever it has ended', 110: 'it was hit', 120: 'it was killed'}


def decompile(script, kind, source_name='', messages_file=None):
    """Script -> .dcs text. Functions that won't go into statements are written as instructions."""
    ext = names(kind)
    fnames = [f'sub_{i}' for i in range(len(script.functions))]
    for number, i in reversed(script.programs):
        fnames[i] = f'program_{number}'
    fnames[script.main] = 'main'
    who = monster_name(source_name) if kind == 'monster' and source_name else ''
    lines = [f'// Dark Cloud script{" from " + source_name if source_name else ""}{" (" + who + ")" if who else ""}, written by dcscript.',
             '// Edit it, then save it in your mod as <the .stb path>.dcs: the Mod Manager compiles it into the game.',
             f'script {kind};']
    if script.messages:
        lines.append(f'messages "{messages_file}";')
    lines.append(f'main = {fnames[script.main]};')
    lines += [f'program {number} = {fnames[i]};' + (f'  // {MONSTER_PROGRAMS[number]}' if kind == 'monster' and number in MONSTER_PROGRAMS else '')
              for number, i in script.programs]
    asm_count = 0
    for i, function in enumerate(script.functions):
        writer = _FunctionSource(script, function, fnames, ext)
        lines.append('')
        try:
            lines += writer.source(fnames[i])
        except (_Fail, KeyError, IndexError, UnicodeDecodeError) as error:
            asm_count += 1
            lines += writer.asm(fnames[i], str(error) or type(error).__name__)
    decompile.asm_count = asm_count
    return '\n'.join(lines) + '\n'


# ---------------------------------------------------------------------------------------------------- compiler

import re

_TOKEN = re.compile(r'''
    (?P<space>\s+|//[^\n]*|/\*.*?\*/)
  | (?P<float>\d+\.\d*(?:[eE][-+]?\d+)?|\d+[eE][-+]?\d+)
  | (?P<raw>\#f0x[0-9a-fA-F]+|\#-?\d+)
  | (?P<int>0x[0-9a-fA-F]+|\d+)
  | (?P<string>"(?:[^"\\\n]|\\.)*")
  | (?P<name>[A-Za-z_]\w*)
  | (?P<at>@\d+)
  | (?P<op>==|!=|<=|>=|&&|\|\||[-+*/%&|!<>=(){}\[\],;:])
''', re.S | re.X)


class CompileError(Exception):
    pass


def _tokens(text):
    out, at, line = [], 0, 1
    while at < len(text):
        m = _TOKEN.match(text, at)
        if not m:
            raise CompileError(f'line {line}: unexpected {text[at]!r}')
        if m.lastgroup != 'space':
            out.append((m.lastgroup, m.group(), line))
        line += m.group().count('\n')
        at = m.end()
    out.append(('end', '', line))
    return out


def _string_value(token):
    body, out, i = token[1:-1], [], 0
    while i < len(body):
        ch = body[i]
        if ch == '\\':
            nxt = body[i + 1]
            if nxt == 'n':
                out.append('\n')
            elif nxt == 'x':
                out.append(chr(int(body[i + 2:i + 4], 16)))
                i += 2
            else:
                out.append(nxt)
            i += 2
        else:
            out.append(ch)
            i += 1
    return ''.join(out).encode('cp932')


class _Compiler:
    def __init__(self, text, kind=None):
        self.t = _tokens(text)
        self.p = 0
        self.kind = kind

    # tokens
    def peek(self, k=0):
        return self.t[min(self.p + k, len(self.t) - 1)]

    def take(self):
        tok = self.t[self.p]
        self.p += 1
        return tok

    def error(self, message, tok=None):
        tok = tok or self.peek()
        raise CompileError(f'line {tok[2]}: {message}' + (f' (at {tok[1]!r})' if tok[1] else ''))

    def is_(self, value, k=0):
        return self.peek(k)[1] == value and self.peek(k)[0] in ('op', 'name')

    def expect(self, value):
        if not self.is_(value):
            self.error(f'expected {value!r}')
        return self.take()

    def name(self):
        if self.peek()[0] != 'name':
            self.error('expected a name')
        return self.take()[1]

    def number(self):
        tok = self.take()
        if tok[0] != 'int':
            self.error('expected a number', tok)
        return int(tok[1], 0)

    # file
    def file(self):
        script = Script()
        main_name, programs, bodies = None, [], []
        while self.peek()[0] != 'end':
            word = self.name()
            if word == 'script':
                self.kind = self.name()
                if self.kind not in ('event', 'monster'):
                    self.error('script is event or monster')
            elif word == 'messages':
                tok = self.take()
                if tok[0] != 'string':
                    self.error('messages takes a file name in quotes', tok)
                self.messages_file = _string_value(tok[1]).decode('cp932')
            elif word == 'main':
                self.expect('=')
                main_name = self.name()
            elif word == 'program':
                number = self.number()
                self.expect('=')
                programs.append((number, self.name(), self.peek(-1)))
            elif word == 'func':
                bodies.append(self.function_head())
                continue
            else:
                self.error(f'expected script, messages, main, program or func, not {word!r}', self.peek(-1))
            self.expect(';')
        if self.kind is None:
            raise CompileError('the file needs a "script event;" or "script monster;" line')
        self.ext = {v: k for k, v in names(self.kind).items()}
        self.functions = {}
        for i, head in enumerate(bodies):
            if head['name'] in self.functions:
                raise CompileError(f'line {head["line"]}: two functions named {head["name"]}')
            if head['name'] in self.ext:
                raise CompileError(f'line {head["line"]}: {head["name"]} is a game function\'s name')
            self.functions[head['name']] = (i, head)
        for head in bodies:
            script.functions.append(self.function_body(head))
        if main_name not in self.functions:
            raise CompileError(f'main = names no function ({main_name})' if main_name else 'the file needs main = <function>;')
        script.main = self.functions[main_name][0]
        for number, fname, tok in programs:
            if fname not in self.functions:
                self.error(f'program {number} names no function', tok)
            script.programs.append((number, self.functions[fname][0]))
        return script

    def function_head(self):
        line = self.peek(-1)[2]
        name = self.name()
        if self.is_('asm'):
            self.take()
            head = {'name': name, 'line': line, 'asm': True}
            for word in ('args', 'locals'):
                if self.name() != word:
                    self.error(f'expected {word}', self.peek(-1))
                head[word] = self.number()
            if self.name() != 'types':
                self.error('expected types', self.peek(-1))
            head['types'] = [self.number() for _ in range(10)]
        else:
            self.expect('(')
            params = []
            while not self.is_(')'):
                if params:
                    self.expect(',')
                typ = self.name()
                if typ not in ('int', 'float'):
                    self.error('an argument is int or float')
                pointer = bool(self.is_('*') and self.take())
                params.append((self.name(), typ == 'float', 'pointer' if pointer else 'plain'))
            self.take()
            head = {'name': name, 'line': line, 'asm': False, 'params': params}
        # the body is compiled once every function's name is known
        start = self.p
        self.expect('{')
        depth = 1
        while depth:
            tok = self.take()
            if tok[0] == 'end':
                self.error('the function has no closing }')
            depth += {'{': 1, '}': -1}.get(tok[1], 0) if tok[0] == 'op' else 0
        head['body'] = (start, self.p)
        return head

    def function_body(self, head):
        saved = self.p
        self.p = head['body'][0]
        self.code, self.labels, self.next_label, self.loops = [], {}, 0, []
        if head['asm']:
            function = self.asm_body(head)
        else:
            self.vars, self.slots = {}, 0
            for name, is_float, kind in head['params']:
                self.declare(name, is_float, kind, 1)
            arg = self.slots
            self.block()
            if not self.code or self.code[-1][0] not in (15, 27, 16):
                self.emit(3, 1, 0)  # a function that runs off its end returns 0
                self.emit(15, 0, 0)
            function = Function(self.slots, arg, [1 if f else 0 for _, f, _ in head['params']][:10] + [0] * max(0, 10 - len(head['params'])))
            function.code = self.code
        for ins in function.code:  # labels -> instruction indices
            if ins[0] in JUMPS:
                if ins[1] not in self.labels:
                    raise CompileError(f'{head["name"]}: jump to a label that is never placed')
                ins[1] = self.labels[ins[1]]
        self.p = saved
        return function

    def asm_body(self, head):
        self.expect('{')
        while not self.is_('}'):
            tok = self.peek()
            if tok[0] == 'at':
                self.take()
                self.expect(':')
                self.labels[tok[1]] = len(self.code)
                continue
            op_tok = self.take()
            op_name = op_tok[1]
            op = CODES.get(op_name) if op_tok[0] == 'name' else int(op_name, 0) if op_tok[0] == 'int' else None
            if op is None:
                self.error(f'unknown instruction {op_name}', self.peek(-1))
            if op in JUMPS:
                target = self.take()
                if target[0] != 'at':
                    self.error('a jump goes to an @label', target)
                self.code.append([op, target[1], self.signed()])
            elif op == 19:
                a1 = self.signed()
                fname = self.name()
                if fname not in self.functions:
                    self.error(f'no function {fname}', self.peek(-1))
                self.code.append([op, a1, self.functions[fname][0]])
            elif op == 3 and self.peek()[1] == '3' and self.peek(1)[0] == 'string':
                self.take()
                self.code.append([op, 3, _string_value(self.take()[1])])
            else:
                self.code.append([op, self.signed(), self.signed()])
        self.take()
        return Function(head['locals'], head['args'], head['types'], self.code)

    def signed(self):
        negative = bool(self.is_('-') and self.take())
        value = self.number()
        return -value if negative else value

    # code
    def emit(self, op, a1=0, a2=0):
        self.code.append([op, a1, a2])

    def label(self):
        self.next_label += 1
        return self.next_label - 1

    def place(self, label):
        self.labels[label] = len(self.code)
        self.emit(LABEL_OP, label, 0)

    def declare(self, name, is_float, kind, size):
        if name in self.vars:
            self.error(f'{name} is declared twice')
        self.vars[name] = (self.slots, is_float, kind)
        self.slots += size

    def block(self):
        self.expect('{')
        while not self.is_('}'):
            self.statement()
        self.take()

    def statement(self):
        tok = self.peek()
        word = tok[1] if tok[0] == 'name' else None
        if tok[1] == '{' and tok[0] == 'op':
            self.block()
        elif word in ('int', 'float'):
            self.take()
            while True:
                pointer = bool(self.is_('*') and self.take())
                name = self.name()
                size, kind = 1, 'pointer' if pointer else 'plain'
                if self.is_('['):
                    self.take()
                    size, kind = self.number(), 'array'
                    self.expect(']')
                self.declare(name, word == 'float', kind, size)
                if not self.is_(','):
                    break
                self.take()
            self.expect(';')
        elif word == 'if':
            self.take()
            self.expect('(')
            self.expression()
            self.expect(')')
            skip = self.label()
            self.emit(17, skip, 0)
            self.statement()
            if self.is_('else'):
                self.take()
                done = self.label()
                self.emit(16, done, 0)
                self.place(skip)
                self.statement()
                self.place(done)
            else:
                self.place(skip)
        elif word == 'while':
            self.take()
            head, out = self.label(), self.label()
            self.place(head)
            self.expect('(')
            self.expression()
            self.expect(')')
            self.emit(17, out, 0)
            self.loops.append((head, out))
            self.statement()
            self.loops.pop()
            self.emit(16, head, 0)
            self.place(out)
        elif word in ('break', 'continue'):
            self.take()
            if not self.loops:
                self.error(f'{word} outside a loop', tok)
            self.emit(16, self.loops[-1][1 if word == 'break' else 0], 0)
            self.expect(';')
        elif word == 'return':
            self.take()
            if self.is_(';'):
                self.emit(3, 1, 0)
            else:
                self.expression()
            self.emit(15, 0, 0)
            self.expect(';')
        elif word in ('wait', 'end', 'skip_end') and self.is_(';', 1):
            self.take()
            self.emit({'wait': 23, 'end': 27, 'skip_end': 28}[word])
            self.expect(';')
        elif tok[0] == 'name' and self.is_('(', 1) and (word == 'print' or self.game_function(word) is not None):
            self.call_statement()
            self.expect(';')
        else:
            self.expression()
            self.emit(4)
            self.expect(';')

    def game_function(self, name):
        if name in getattr(self, 'functions', {}):
            return None
        if name in self.ext:
            return self.ext[name]
        m = re.fullmatch(r'ext_(\d+)', name)
        return int(m.group(1)) if m else None

    def call_statement(self):
        name = self.take()[1]
        if name != 'print':
            self.emit(3, 1, self.game_function(name))
        count = self.arguments()
        self.emit(20, count, 0) if name == 'print' else self.emit(21, count + 1, 0)

    def arguments(self):
        self.expect('(')
        count = 0
        while not self.is_(')'):
            if count:
                self.expect(',')
            self.expression()
            count += 1
        self.take()
        return count

    # expressions, lowest precedence first
    def expression(self):
        tok = self.peek()
        if tok[0] == 'name' and tok[1] in self.vars:
            # an assignment? name = ... or name[...] = ...
            k = 1
            if self.is_('[', 1):
                depth = 0
                while True:
                    t = self.peek(k)
                    if t[0] == 'end':
                        break
                    if t[1] == '[':
                        depth += 1
                    elif t[1] == ']':
                        depth -= 1
                        if depth == 0:
                            k += 1
                            break
                    k += 1
            if self.peek(k)[1] == '=' and self.peek(k)[0] == 'op':
                self.variable(2)
                self.take()
                self.expression()
                self.emit(5)
                return
        self.logic_or()

    def logic_or(self):
        self.logic_and()
        while self.is_('||'):
            self.take()
            after = self.label()
            self.emit(18, after, 1)
            self.logic_and()
            self.place(after)

    def logic_and(self):
        self.bit_or()
        while self.is_('&&'):
            self.take()
            after = self.label()
            self.emit(17, after, 1)
            self.bit_or()
            self.place(after)

    def binary(self, inner, ops):
        inner()
        while self.peek()[0] == 'op' and self.peek()[1] in ops:
            op = ops[self.take()[1]]
            inner()
            self.emit(*op)

    def bit_or(self):
        self.binary(self.bit_and, {'|': (25,)})

    def bit_and(self):
        self.binary(self.equality, {'&': (24,)})

    def equality(self):
        self.binary(self.relation, {'==': (14, 40), '!=': (14, 41)})

    def relation(self):
        self.binary(self.additive, {'<': (14, 42), '<=': (14, 43), '>': (14, 44), '>=': (14, 45)})

    def additive(self):
        self.binary(self.multiplicative, {'+': (6,), '-': (7,)})

    def multiplicative(self):
        self.binary(self.unary, {'*': (8,), '/': (9,), '%': (10,)})

    def unary(self):
        tok = self.peek()
        if tok[0] == 'op' and tok[1] in ('-', '!'):
            self.take()
            self.unary()
            self.emit(11 if tok[1] == '-' else 26)
        elif tok[0] == 'op' and tok[1] == '&':
            self.take()
            if self.peek()[1] not in self.vars:
                self.error('& takes a variable')
            self.variable(2)
        elif tok[1] == '(' and self.peek(1)[1] in ('int', 'float') and self.peek(2)[1] == ')':
            self.take()
            cast = self.take()[1]
            self.take()
            self.unary()
            self.emit(12 if cast == 'float' else 13)
        else:
            self.primary()

    def variable(self, op):
        name = self.take()[1]
        slot, is_float, kind = self.vars[name]
        if kind != 'plain':
            if not self.is_('['):
                self.error(f'{name} needs an index: {name}[...]')
            self.take()
            self.expression()
            self.expect(']')
        elif self.is_('['):
            self.error(f'{name} is no array')
        mode = {'plain': PLAIN, 'array': ARRAY, 'pointer': POINTER}[kind][1 if is_float else 0]
        self.emit(op, slot, mode)

    def primary(self):
        tok = self.peek()
        if tok[0] == 'int':
            self.take()
            value = int(tok[1], 0)
            self.emit(3, 1, value - (1 << 32) if value >= 1 << 31 else value)
        elif tok[0] == 'float':
            self.take()
            self.emit(3, 2, struct.unpack('<i', struct.pack('<f', float(tok[1])))[0])
        elif tok[0] == 'raw':
            self.take()
            if tok[1].startswith('#f'):
                self.emit(3, 2, struct.unpack('<i', struct.pack('<I', int(tok[1][2:], 16)))[0])
            else:
                self.emit(3, 1, int(tok[1][1:]))
        elif tok[0] == 'string':
            self.take()
            self.emit(3, 3, _string_value(tok[1]))
        elif tok[1] == '(' and tok[0] == 'op':
            self.take()
            self.expression()
            self.expect(')')
        elif tok[0] == 'name':
            name = tok[1]
            if name in self.vars:
                self.variable(1)
            elif name in ('sin', 'cos') and self.is_('(', 1):
                self.take()
                self.expect('(')
                self.expression()
                self.expect(')')
                self.emit(29 if name == 'sin' else 30)
            elif name in self.functions and self.is_('(', 1):
                self.take()
                index, head = self.functions[name]
                count = self.arguments()
                wanted = head['args'] if head['asm'] else len(head['params'])
                if count != wanted:
                    self.error(f'{name} takes {wanted} argument(s), not {count}', tok)
                self.emit(19, 0, index)
            elif self.game_function(name) is not None or name == 'print':
                self.error(f'{name}(...) gives no value: call it as a statement of its own', tok)
            else:
                self.error(f'unknown name {name}', tok)
        else:
            self.error('expected a value')


def compile_source(text, kind=None):
    """.dcs text -> Script. CompileError names the line."""
    compiler = _Compiler(text, kind)
    script = compiler.file()
    compile_source.messages_file = getattr(compiler, 'messages_file', None)
    return script


# ---------------------------------------------------------------------------------------------------- files

def build(source_path):
    """A .dcs file -> .stb bytes (the messages file it names is read from beside it)."""
    with open(source_path, encoding='utf-8-sig') as f:
        text = f.read()
    try:
        script = compile_source(text)
    except CompileError as e:
        raise CompileError(f'{os.path.basename(source_path)}: {e}') from None
    if compile_source.messages_file:
        with open(os.path.join(os.path.dirname(source_path), compile_source.messages_file), 'rb') as f:
            script.messages = f.read()
    return write(script)


def decompile_file(stb_path, out_path, data_rel=''):
    """Writes out_path (<x>.stb.dcs) from a game script, and <x>.stb.messages beside it when the script has them."""
    with open(stb_path, 'rb') as f:
        script = read(f.read())
    base = os.path.basename(out_path)[:-4]  # x.stb
    messages = base + '.messages' if script.messages else None
    text = decompile(script, kind_of(data_rel or stb_path), data_rel or os.path.basename(stb_path), messages)
    os.makedirs(os.path.dirname(os.path.abspath(out_path)), exist_ok=True)
    with open(out_path, 'w', encoding='utf-8', newline='\n') as f:
        f.write(text)
    if messages:
        with open(os.path.join(os.path.dirname(os.path.abspath(out_path)), messages), 'wb') as f:
            f.write(script.messages)
    return decompile.asm_count


def _game_data():
    here = os.path.dirname(os.path.abspath(__file__))
    try:
        with open(os.path.join(here, 'settings.json')) as f:
            chronicle = json.load(f).get('chronicle')
    except (OSError, ValueError):
        chronicle = None
    return os.path.join(chronicle or os.path.join(os.path.dirname(here), 'Chronicle'), 'port', 'run', 'data')


USAGE = """dcscript - Dark Cloud's own scripts (town and dungeon events, monster AI) as text.

  py dcscript.py list [filter]              the game's scripts (paths inside its data; monsters by name)
  py dcscript.py get <path> <mod folder>    writes <mod>/data/<path>.dcs to edit (e.g. dun/monstor/c01a.stb)
  py dcscript.py check <file.dcs>...        compiles, says what's wrong and on which line
  py dcscript.py compile <file.dcs> [out]   writes the .stb (the Mod Manager does this for turned-on mods)
  py dcscript.py names event|monster        the game functions a script can call

In a mod, data/<path>.stb.dcs replaces the game's <path>.stb: save it while the game runs from the Mod Manager and
the place that uses it is loaded again (a town's events, a dungeon floor's monsters)."""


def main(argv):
    if not argv or argv[0] in ('-h', '--help', 'help'):
        print(USAGE)
        return 0
    command, args = argv[0], argv[1:]
    data = _game_data()
    if command == 'list':
        for d, _, files in os.walk(data):
            for name in sorted(files):
                if name.lower().endswith('.stb'):
                    rel = os.path.relpath(os.path.join(d, name), data).replace('\\', '/')
                    who = monster_name(rel) if kind_of(rel) == 'monster' else ''
                    line = rel + (f'  ({who})' if who else '')
                    if not args or args[0].lower() in line.lower():
                        print(line)
        return 0
    if command == 'get' and len(args) == 2:
        rel = args[0].replace('\\', '/').lstrip('/')
        src = os.path.join(data, *rel.split('/'))
        if not os.path.isfile(src):
            print(f'no {rel} in the game data ({data}); see: py dcscript.py list')
            return 1
        out = os.path.join(args[1], 'data', *rel.split('/')) + '.dcs'
        asm = decompile_file(src, out, rel)
        print(f'wrote {out}' + (f' ({asm} function(s) as instructions)' if asm else ''))
        return 0
    if command == 'check' and args:
        bad = 0
        for path in args:
            try:
                data_bytes = build(path)
                script = read(data_bytes)
                print(f'{path}: ok, {len(script.functions)} function(s), {len(script.programs)} program(s)')
            except (CompileError, ScriptError, OSError, UnicodeError) as e:
                print(f'{path}: {e}')
                bad += 1
        return 1 if bad else 0
    if command == 'compile' and args:
        out = args[1] if len(args) > 1 else args[0][:-4] if args[0].lower().endswith('.dcs') else args[0] + '.stb'
        try:
            data_bytes = build(args[0])
        except (CompileError, OSError, UnicodeError) as e:
            print(e)
            return 1
        with open(out, 'wb') as f:
            f.write(data_bytes)
        print(f'wrote {out}')
        return 0
    if command == 'names' and args and args[0] in ('event', 'monster'):
        for number, name in sorted(names(args[0]).items()):
            print(f'{number:5d}  {name}')
        return 0
    print(USAGE)
    return 1


def _self_check():
    """Compiles a small script and reads it back: the shapes the decompiler writes come back as written."""
    text = '''script monster;
main = main;
program 100 = program_100;
func main() { return 0; }
func helper(int a0, float *a1) { a1[0] = a0 * 1.5; return a0 + 1; }
func program_100() {
    int v0; float v1; int v2[3];
    v0 = 0;
    while (v0 < 3 && !(v0 == 7)) {
        v2[v0] = helper(v0, &v1);
        if (v1 > 2.0) { SET_GLOBAL_INT(1, v0); } else { v0 = v0 + 1; continue; }
        v0 = v0 + 1;
        wait;
    }
    print("done", -v0, #-5);
}
'''
    script = read(write(compile_source(text)))
    again = compile_source(decompile(script, 'monster'))
    assert same(script, again), 'round trip'
    function = script.functions[script.programs[0][1]]
    assert function.local == 5 and function.code[-1][0] == 15, 'locals / implicit return'
    assert [n for n, _ in script.programs] == [100]
    try:
        compile_source('script monster; main = main; func main() { x = 1; }')
        raise AssertionError('unknown name compiled')
    except CompileError as e:
        assert 'line 1' in str(e) and 'x' in str(e)
    print('dcscript self-check ok')


if __name__ == '__main__':
    import sys
    if sys.argv[1:] == ['--self-check']:
        _self_check()
    else:
        sys.exit(main(sys.argv[1:]))
