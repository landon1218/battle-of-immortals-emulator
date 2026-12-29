"""The script language of the original server (its .s files, imported by tools/data/build_real.py).

A script is a set of functions the server calls on events: OnUseItem, OnRequest, OnOption3, OnDead, EctypeTime1... Lines are statements:

  $n = GetPlayerInfo( -1, "item", 12246 )      #name = "text"      $n += 1
  if $n < 1 ... else ... endif                 while $n < 6 ... endwhile
  call Other()                                 return              BC( "screen", "player", -1, "text", $n )

Every function is turned into a Python function once. What the names it calls do is in systems/scripts.py; this file knows only the
language. Numbers are whole (division drops the rest), a variable nobody set is 0 or an empty text, and all functions of one
run share their variables."""
import collections
import re

LIMIT = 20000          # rounds of all loops of one run together; more is a script that never ends
TOKEN = re.compile(r'\s*(?:(?P<str>"(?:[^"\\]|\\.)*")|(?P<num>\d+(?:\.\d+)?)|(?P<var>\$?[$#]\w+)|(?P<name>[^\W\d]\w*|[^\x00-\x7f]+)|(?P<op>==|!=|<=|>=|&&|\|\||[-+*/%<>(),=[\]]))')
FUNCTION = re.compile(r'function\s+(\w+)\s*\(?[^){]*\)?\s*(\{?)', re.I)


class ScriptError(Exception):
    pass


class Stop(Exception):
    """exit() ends the whole run."""


def quoted(raw):
    """The text between quotes. Only \\n and \\" are escapes; paths keep their backslashes."""
    return raw[1:-1].replace('\\n', '\n').replace('\\"', '"')


def divide(a, b):
    if not b:
        return 0
    return int(a / b) if isinstance(a, int) and isinstance(b, int) else a / b


def rest(a, b):
    return a - b * int(a / b) if b else 0


def add(a, b):
    return str(a) + str(b) if isinstance(a, str) or isinstance(b, str) else a + b


def less(a, b):
    try:
        return a < b
    except TypeError:                                  # a text against a number
        return str(a) < str(b)


def same(a, b):
    if isinstance(a, Realm):
        return a == b
    return a == b or type(a) is not type(b) and str(a) == str(b)


def differ(a, b):
    return a.differs(b) if isinstance(a, Realm) else not same(a, b)


class Realm(int):
    """The number of the server's realm. The original spread its events over eight of them; here all are one, so that "only on realm 4"
    is always met and "not on odd realms" never applies: it is none of the odd ones, but not different from any."""
    REALMS = 8

    def __new__(cls):
        return super().__new__(cls, 2)

    def __eq__(self, n):
        return isinstance(n, int) and n in range(2, self.REALMS + 1, 2)

    __hash__ = int.__hash__

    def differs(self, n):
        return n not in range(1, self.REALMS + 1)

    def __str__(self):
        return '1'


class Expression:
    """Recursive descent over one line; gives Python source."""
    LEVELS = [('||',), ('&&',), ('==', '!=', '<', '>', '<=', '>=', '='), ('+', '-'), ('*', '/', '%')]

    def __init__(self, text):
        self.text, self.at, self.now = text, 0, None
        self.next()

    def next(self):
        old, m = self.now, TOKEN.match(self.text, self.at)
        if m:
            self.at, self.now = m.end(), (m.lastgroup, m[m.lastgroup])
        elif self.text[self.at:].strip():
            raise ScriptError('cannot read "%s"' % self.text[self.at:].strip())
        else:
            self.now = (None, None)
        return old

    def whole(self):
        out = self.level(0)
        while self.now[1] == ')':
            self.next()
        if self.now[0]:
            raise ScriptError('left over: ' + self.text[self.at - len(self.now[1]):])
        return out

    def level(self, n):
        if n == len(self.LEVELS):
            return self.one()
        a = self.level(n + 1)
        while self.now[1] in self.LEVELS[n] and self.now[0] == 'op':
            op = self.next()[1]
            b = self.level(n + 1)
            a = {'||': 'int(bool(%s or %s))', '&&': 'int(bool(%s and %s))', '==': 'int(same(%s, %s))', '=': 'int(same(%s, %s))', '!=': 'int(differ(%s, %s))', '<': 'int(less(%s, %s))',
                 '>': 'int(less(%s, %s))', '<=': 'int(not less(%s, %s))', '>=': 'int(not less(%s, %s))', '+': 'add(%s, %s)', '-': '(%s - %s)', '*': '(%s * %s)',
                 '/': 'divide(%s, %s)', '%': 'rest(%s, %s)'}[op] % ((b, a) if op in ('>', '<=') else (a, b))
        return a

    def one(self):
        kind, t = self.next()
        if kind == 'str':
            return repr(quoted(t))
        if kind == 'num':
            return str(float(t)) if '.' in t else str(int(t))
        if kind == 'var':
            t = t[t.startswith('$$'):]
            if self.now != ('op', '['):
                return 'v[%r]' % t
            self.next()                                # $list[$n] is a variable of its own
            which = self.level(0)
            self.expect(']')
            return 'v[%r, %s]' % (t, which)
        if t == '-':
            return '(-%s)' % self.one()
        if t == '+':
            return self.one()
        if t == '(':
            out = self.level(0)
            self.expect(')')
            return out
        if kind == 'name':
            if self.now != ('op', '('):
                return repr(t)                         # a bare word
            self.next()
            args = []
            while self.now[1] != ')' or self.now[0] != 'op':
                if self.now[0] is None:                # the closing bracket is missing here and there
                    return 'f(%r, [%s])' % (t, ', '.join(args))
                if self.now == ('op', ','):            # "a, , b" and a comma too many
                    self.next()
                    continue
                args.append(self.argument())
            self.next()
            return 'f(%r, [%s])' % (t, ', '.join(args))
        raise ScriptError('unexpected "%s"' % t)

    def argument(self):
        """A path without quotes reads up to the next comma."""
        start = self.at - len(self.now[1])
        if self.text[start:start + 2] in ('..', './') or self.now[0] == 'name' and re.match(r'\w+[\\/.]', self.text[start:]):
            end = min(i for i in (self.text.find(',', start), self.text.find(')', start), len(self.text)) if i >= 0)
            raw, self.at = self.text[start:end].strip(), end
            self.next()
            return repr(raw)
        return self.level(0)

    def expect(self, op):
        if self.now[1] != op:
            raise ScriptError('missing "%s"' % op)
        self.next()


def expression(text):
    return Expression(text).whole()


def bare_paths(line):
    """Arguments like ..\\Data\\Npc\\a.pwm3 come without quotes; put them in."""
    return re.sub(r'(?<=[,(])\s*(\.\.[\\/][^,")]+?|[A-Za-z_]\w*(?:[\\/.][\w\\/.]+)+)\s*(?=[,)])', lambda m: '"' + m[1] + '"', line)


def without_comment(line):
    out, inside = '', False
    for i, c in enumerate(line):
        if c == '"' and line[i - 1:i] != '\\':
            inside = not inside
        elif not inside and line.startswith('//', i):
            break
        out += c
    return out.strip()


def translate(source):
    """-> ({function name: Python source}, [(line number, what is wrong)])"""
    functions, errors, body, name, depth, stack = {}, [], [], None, 1, []

    def put(text):
        body.append('    ' * depth + text)

    def close():
        nonlocal body, name, depth, stack
        if name and name not in functions:             # the first of two with the same name counts
            functions[name] = 'def run(v, f, tick):\n    if 0: pass\n' + '\n'.join(body)
        body, name, depth, stack = [], None, 1, []

    for number, line in enumerate(source.split('\n'), 1):
        line = without_comment(line).rstrip(';').strip()
        if not line:
            continue
        m = FUNCTION.match(line)
        if m:
            close()
            name = m[1]
            line = line[m.end():].strip()
            if not line:
                continue
        if name is None:
            if line.strip('{}'):
                errors.append((number, 'outside a function: ' + line[:60]))
            continue
        line = line.strip('{').strip() if line[0] == '{' else line
        ends = line.endswith('}') and line.count('"') % 2 == 0 and not line.endswith('#}')
        line = line.rstrip('}').strip() if ends else line
        try:
            word = re.match(r'[A-Za-z]+', line)
            word = word[0].lower() if word else ''
            if not line:
                pass
            elif word in ('if', 'while'):
                what = expression(bare_paths(re.sub(r'\bthen$', '', line[len(word):].strip())))
                if word == 'while':
                    put('while %s:' % what)
                    depth += 1
                    put('tick()')
                else:
                    put('if %s:' % what)
                    depth += 1
                    put('pass')
                stack.append(word)
            elif word == 'else':
                if 'if' not in stack:
                    raise ScriptError('else without if')
                depth -= 1
                put('else:')
                depth += 1
                put('pass')
            elif word in ('endif', 'endwhile'):
                if stack:                              # some have one too many
                    stack.pop()
                    depth -= 1
            elif word == 'return':
                left = line[6:].strip()
                put('return ' + (expression(left) if left else '0'))
            elif word == 'call' and re.match(r'call\s+\w', line, re.I):
                put(expression(bare_paths(line[4:].strip())))
            elif m := re.match(r'(\$?[$#]\w+)\s*=\s*\[(.*)\]$', line):
                for i, value in enumerate(m[2].split(',')):
                    put('v[%r, %d] = %s' % (m[1], i, expression(value)))
            elif m := re.match(r'(\$?[$#]\w+(?:\[[^]=]+\])?)\s*([-+*/]?)=(?!=)\s*(.*)$', line):
                value = "''" if m[3].strip('? ') == '' else expression(bare_paths(m[3]))      # names that were lost when the files were translated
                old = expression(m[1])
                put('%s = %s' % (old, {'': '%s', '+': 'add({0}, %s)', '-': '{0} - (%s)', '*': '{0} * (%s)', '/': 'divide({0}, %s)'}[m[2]].replace('{0}', old) % value))
            else:
                put(expression(bare_paths(line)))
        except ScriptError as e:
            errors.append((number, '%s in: %s' % (e, line[:90])))
        if ends:
            close()
    close()
    return functions, errors


class Script:
    def __init__(self, path, source):
        self.path = path
        code, self.errors = translate(source)
        self.functions = {}
        for name, text in code.items():
            space = {'same': same, 'differ': differ, 'less': less, 'add': add, 'divide': divide, 'rest': rest}
            try:
                exec(compile(text, path + ':' + name, 'exec'), space)
            except SyntaxError as e:
                self.errors.append((0, '%s: %s' % (name, e)))
                continue
            self.functions[name] = space['run']

    def has(self, name):
        return name in self.functions

    def run(self, name, call):
        """Runs one function; call(name, arguments) does everything that is not part of the language. -> what it returned, 0 without a return"""
        variables, rounds = collections.defaultdict(int), 0

        def tick():
            nonlocal rounds
            rounds += 1
            if rounds > LIMIT:
                raise ScriptError('a loop does not end')

        def f(word, args):
            if word == 'exit':
                raise Stop
            if word in self.functions:
                return self.functions[word](variables, f, tick) or 0
            return call(word, args) or 0

        try:
            return self.functions[name](variables, f, tick) or 0
        except Stop:
            return 0


