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
        elif c == '/' and not _jsx_close(src, i) and _regex_may_start(out):
            j = _regex_end(src, i)
            out.append(' ' * (j - i))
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


def _jsx_close(src, i):
    """`/>` after a value (an attribute, `}`, a quote, a tag name) closes a JSX tag; after an operator or an opening bracket it opens a regex."""
    before = src[:i].rstrip()
    return src[i + 1:i + 2] == '>' and before[-1:] not in tuple('(,=:!&|?;[{') and not re.search(r'=>$|(?<![\w$])return$', before)


def _regex_may_start(out):
    """A `/` after an operator, an opening bracket, a separator, an arrow `=>` or `return` opens a regex literal; after a value it divides."""
    code = ''.join(out[-40:]).rstrip()
    return not code or code[-1] in '(,=:!&|?{};[' or re.search(r'(?<![\w$])return$|=>$', code) is not None


def _regex_end(src, i):
    """The index after the regex literal that starts at `src[i] == '/'`, its flags included."""
    n, j, cls = len(src), i + 1, False
    while j < n and src[j] != '\n':
        if src[j] == '\\':
            j += 2
            continue
        if src[j] == '[':
            cls = True
        elif src[j] == ']':
            cls = False
        elif src[j] == '/' and not cls:
            j += 1
            break
        j += 1
    while j < n and (src[j].isalnum() or src[j] == '_'):
        j += 1
    return j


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
    """Names a top-level `function` declares, or a top-level `const` bound to a function (column 0, brace depth 0)."""
    names, depth = set(), 0
    lines = code.split('\n')
    for line in lines:
        if depth == 0:
            m = re.match(r'(?:export\s+)?(?:default\s+)?(?:async\s+)?function\s*\*?\s*([A-Za-z_$][\w$]*)', line)
            if m:
                names.add(m.group(1))
            m = re.match(r'(?:export\s+)?const\s+([A-Za-z_$][\w$]*)\s*(?::[^=]*)?=\s*(?:async\b|function\b|\(|<)', line)
            if m:
                names.add(m.group(1))
        depth += line.count('{') - line.count('}')
    return names


def imported(src, code):
    """Names imported from a relative path; `code` is `blank(src)`, so an import inside a comment or a string counts for nothing."""
    names = set()
    for m in re.finditer(r'import\s+(?:type\s+)?([^;]*?)\s+from\s+[\'"](\.[^\'"]*)[\'"]', src, re.S):
        if not code.startswith('import', m.start()):
            continue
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
        rest = code[pos + 1:].lstrip()
        if prev not in ('(', ',') or not (rest[:1] in (',', ')', '!') or re.match(r'as\b', rest)):
            continue  # not a bare argument: an arrow parameter `async $ =>`, a typed parameter `($: E)`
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
        if k >= 0 and code[k] in '>)]':
            # `inner<T>($)`, `(inner)($)`, `fns[0]($)`: the validator may refuse it, and this check cannot tell, so it fails
            line = code.count('\n', 0, pos) + 1
            found.append((line, code[max(0, k - 30):k + 1].split()[-1] + '(...)'))
            continue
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
    allowed = top_level_names(code) | imported(src, code)
    bad = []
    for line, callee in calls_with_dollar(code):
        name = callee.split('.')[0]
        if callee.endswith('(...)'):
            bad.append((line, callee, 'callee not a plain name'))
        elif '.' in callee:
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

    def test_the_check_fails_when_it_cannot_tell_the_callee(self):
        def found(body, head=''):
            return len(check(head + 'export const register = (on: any) => {\n  const inner = async ($: E) => 1\n' + body + '\n}\n'))
        for body in ('  await inner<number>($)', '  await inner($ as any)', '  await inner($!)', '  await (inner)($)', '  await fns[0]($)',
                     "  s.replace(/\"/g, ''); await inner($)", "  s.replace(/\\/\\//g, ''); await inner($)",
                     "  s.replace(/[/'\"]/g, ''); await inner($)", '  const n = a / b / c\n  await inner($)',
                     "  xs.some(p => /'/.test(p)); await inner($)"):
            self.assertEqual(found(body), 1, body)
        self.assertEqual(found('  await f($)', 'let f = async ($: E) => 1\n'), 1)
        self.assertEqual(found('  await g($)', 'const g = make()\n'), 1)
        self.assertEqual(found('  await x($)', "// import { x } from './x'\n"), 1)
        self.assertEqual(found('  await top($)', 'const top = async ($: E) => 1\n'), 0)
        self.assertEqual(found('  await top($)', 'const top = function ($: E) {}\n'), 0)
        self.assertEqual(found('  await top($)', 'const top = ($: E) => 1\n'), 0)
        self.assertEqual(found('  await top($)', 'const top = <T,>($: E, x: T) => x\n'), 0)
        # a self-closing JSX tag after `{...}` is no regex: its `/` must not hide the `}` that closes the block
        self.assertEqual(found('  await later($)', 'function C() {\n  return <V>{a && <B onPress={f} />}</V>\n}\nasync function later($: E) {}\n'), 0)
        self.assertEqual(found('  return <Text>/al-sync</Text>\n  await inner($)'), 1)
        self.assertEqual(found('  s.replace(/>"/g, ""); await inner($)'), 1)  # a regex that starts with > is no JSX close
        self.assertEqual(found("  if (x) return />'/.test(s) && inner($)"), 1)
        self.assertEqual(found("  const ok = [1].some(() => {/>'/.test(s)}) && inner($)"), 1)
        self.assertEqual(found('  await later($)', 'function C() {\n  return <V><B title="t" /></V>\n}\nasync function later($: E) {}\n'), 0)

if __name__ == '__main__':
    unittest.main()
