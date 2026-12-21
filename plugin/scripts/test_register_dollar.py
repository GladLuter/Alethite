"""The mod validator (`claude plugin validate --strict`) refuses a register.tsx that passes the engine object `$` to a function not declared at
the top level of the file (a `function`, or a top-level `const` bound to one) nor imported from a file of the mod; then the whole hooks module
does not load. It names one such call at a time: this finds them all, here and without the desktop binary."""
import os
import re
import unittest

REGISTER = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), 'hooks', 'register.tsx')
IDENT = re.compile(r'[A-Za-z_$][A-Za-z0-9_$]*')


def blank(src):
    """The source with comments, string and template text replaced by spaces (newlines kept), `${...}` code inside templates kept."""
    out, i, n = [], 0, len(src)
    stack = []  # brace depth per open template expression
    depth = 0
    while i < n:
        c = src[i]
        two = src[i:i + 2]
        if stack and c == '}' and depth == stack[-1]:
            stack.pop()
            out.append(' ')
            i += 1
            i = _template(src, i, out, stack, lambda: depth)
            continue
        if two == '//':
            j = src.find('\n', i)
            j = n if j < 0 else j
            out.append(' ' * (j - i))
            i = j
        elif two == '/*':
            j = src.find('*/', i + 2)
            j = n if j < 0 else j + 2
            out.append(re.sub(r'[^\n]', ' ', src[i:j]))
            i = j
        elif c in '\'"':
            j = i + 1
            while j < n and src[j] != c and src[j] != '\n':
                j += 2 if src[j] == '\\' else 1
            out.append(' ' * (j + 1 - i))
            i = j + 1
        elif c == '`':
            out.append(' ')
            i = _template(src, i + 1, out, stack, lambda: depth)
        else:
            if c == '{':
                depth += 1
            elif c == '}':
                depth -= 1
            out.append(c)
            i += 1
    return ''.join(out)


def _template(src, i, out, stack, depth_now):
    """Blank template text from `i` until the closing backtick or a `${`; returns the index to continue at."""
    n = len(src)
    while i < n:
        if src[i] == '\\':
            out.append('  ')
            i += 2
        elif src[i] == '`':
            out.append(' ')
            return i + 1
        elif src.startswith('${', i):
            out.append('  ')
            stack.append(depth_now())
            return i + 2
        else:
            out.append('\n' if src[i] == '\n' else ' ')
            i += 1
    return i


def top_level_names(code):
    """Names a top-level `function` or `const` declares (column 0, brace depth 0), and names imported from a relative path."""
    names, depth = set(), 0
    lines = code.split('\n')
    for line in lines:
        if depth == 0:
            m = re.match(r'(?:export\s+)?(?:default\s+)?(?:async\s+)?function\s*\*?\s*([A-Za-z_$][\w$]*)', line)
            if m:
                names.add(m.group(1))
            m = re.match(r'(?:export\s+)?(?:const|let|var)\s+([A-Za-z_$][\w$]*)\s*(?::[^=]*)?=', line)
            if m:
                names.add(m.group(1))
        depth += line.count('{') - line.count('}')
    return names


def imported(src):
    names = set()
    for m in re.finditer(r'import\s+(?:type\s+)?([^;]*?)\s+from\s+[\'"](\.[^\'"]*)[\'"]', src, re.S):
        spec = m.group(1)
        for part in re.findall(r'[A-Za-z_$][\w$]*(?:\s+as\s+[A-Za-z_$][\w$]*)?', spec.replace('{', ' ').replace('}', ' ')):
            names.add(part.split()[-1])
    return names


def calls_with_dollar(code):
    """(line, callee text) for every call whose own arguments hold `$` as a value (not `$.x`)."""
    found = []
    for m in re.finditer(r'(?<![\w$.])\$(?![\w$.])', code):
        pos = m.start()
        prev = code[:pos].rstrip()[-1:]
        nxt = code[pos + 1:].lstrip()[:1]
        if prev not in ('(', ',') or nxt not in (',', ')'):
            continue  # not a bare argument: a regex anchor, an arrow parameter `async $ =>`, a typed parameter `($: E)`
        # walk back to the open paren of the argument list holding this `$`
        depth, j = 0, pos - 1
        while j >= 0:
            ch = code[j]
            if ch in ')]}':
                depth += 1
            elif ch in '([{':
                if depth == 0:
                    break
                depth -= 1
            j -= 1
        if j < 0 or code[j] != '(':
            continue  # `$` in an array, object or a parameter list of an arrow `($: E) =>`
        k = j - 1
        while k >= 0 and code[k] in ' \t\n':
            k -= 1
        end = k + 1
        while k >= 0 and (code[k].isalnum() or code[k] in '_$.?!'):
            k -= 1
        callee = code[k + 1:end].replace('?.', '.').rstrip('!')
        if not callee or callee in ('if', 'while', 'for', 'switch', 'return', 'catch', 'function'):
            continue
        # a parameter list: `($: EngineInterface)` / `async ($)` / `function f($, x)`
        after = code[pos + 1:pos + 40].lstrip()
        if after.startswith(':'):
            continue
        before = code[max(0, k - 20):k + 1]
        if re.search(r'function\s*\*?\s*$', before) or callee in ('async',):
            continue
        line = code.count('\n', 0, pos) + 1
        found.append((line, callee))
    return found


def check(src):
    code = blank(src)
    allowed = top_level_names(code) | imported(src)
    bad = []
    for line, callee in calls_with_dollar(code):
        name = callee.split('.')[0]
        if '.' in callee:
            if name == '$':
                continue  # a method of the engine itself
            bad.append((line, callee, 'method, not a top-level function'))
        elif callee not in allowed:
            bad.append((line, callee, 'not declared at the top level nor imported from the mod'))
    return bad


class DollarRuleTest(unittest.TestCase):
    def test_register_passes_the_engine_only_to_top_level_functions(self):
        with open(REGISTER, encoding='utf-8') as f:
            bad = check(f.read())
        self.assertEqual(['%d: $ passed to %s (%s)' % b for b in bad], [])

    def test_the_check_sees_a_nested_function_and_spares_the_rest(self):
        src = ("import { helper } from './helper'\n"
               "const top = async ($: E, x: string) => x\n"
               "function also($: E) {}\n"
               "export const register = (on: any) => {\n"
               "  const inner = async ($: E) => 1\n"
               "  on('command.run', {}, async ($, e) => {\n"
               "    await top($, 'a')\n"
               "    also($)\n"
               "    helper($)\n"
               "    $.ui.ask(`${x}$`, [])\n"
               "    'a$b'.replace(/x$/, '$1')\n"
               "    await inner($)\n"
               "    await obj.run(1, $)\n"
               "  })\n"
               "  on('session.start', async $ => {})\n"
               "}\n")
        self.assertEqual([(c, w.split()[0]) for _, c, w in check(src)], [('inner', 'not'), ('obj.run', 'method,')])


if __name__ == '__main__':
    unittest.main()
