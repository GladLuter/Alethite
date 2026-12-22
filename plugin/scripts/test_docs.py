"""README, INSTALL and CATALOG come in English, Russian and Ukrainian, written by hand: the three must keep one structure."""
import ast
import os
import re
import unittest

ROOT = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
DOCS = ('README', 'INSTALL', 'CATALOG')
LANGS = ('', '.ru', '.uk')


def shape(name):
    """(heading levels in order, code blocks, /al- commands named) of one file; a # inside a code block is no heading."""
    with open(os.path.join(ROOT, name), encoding='utf-8') as f:
        text = f.read()
    levels, blocks, block, inside = [], [], [], False
    for line in text.splitlines():
        if line.startswith('```'):
            if inside:
                blocks.append('\n'.join(block))
            inside, block = not inside, []
        elif inside:
            block.append(line)
        elif m := re.match(r'(#+) ', line):
            levels.append(len(m[1]))
    return levels, blocks, sorted(set(re.findall(r'/al-[a-z-]+', text)))


class DocsTest(unittest.TestCase):
    def test_the_three_languages_have_one_structure(self):
        for doc in DOCS:
            levels, blocks, commands = shape(doc + '.md')
            self.assertTrue(levels, doc)
            for lang in LANGS[1:]:
                with self.subTest(doc=doc + lang):
                    other = shape(doc + lang + '.md')
                    self.assertEqual(other[0], levels)  # the same headings, at the same levels, in the same order
                    self.assertEqual(len(other[1]), len(blocks))
                    self.assertEqual(other[2], commands)  # every command named in one is named in all

    def test_install_gives_the_engines_result_caps(self):
        with open(os.path.join(ROOT, 'engine', 'src', 'limits.rs'), encoding='utf-8') as f:
            history = int(re.search(r'HISTORY_CHARS: usize = ([\d_]+);', f.read())[1].replace('_', ''))
        with open(os.path.join(ROOT, 'plugin', 'scripts', 'agents.py'), encoding='utf-8') as f:
            one = int(re.search(r"'resultChars': (\d+)", f.read())[1])
        for lang in LANGS:
            with self.subTest(lang=lang), open(os.path.join(ROOT, 'INSTALL' + lang + '.md'), encoding='utf-8') as f:
                text = f.read()
                # run.rs gives the results of one step half of HISTORY_CHARS together
                for n in (one, history // 2):
                    self.assertIn(f'{n:,}'.replace(',', ' '), text)

    def test_the_scripts_run_on_the_python_install_promises(self):
        folder = os.path.join(ROOT, 'plugin', 'scripts')
        names = [n for n in sorted(os.listdir(folder)) if n.endswith('.py') and not n.startswith('test_')]
        self.assertIn('cg.py', names)
        for n in names:
            with self.subTest(file=n), open(os.path.join(folder, n), encoding='utf-8') as f:
                tree = ast.parse(f.read(), n, feature_version=(3, 8))  # the syntax; of the library only the two str methods of 3.9 that got in once
                self.assertEqual([x.lineno for x in ast.walk(tree) if isinstance(x, ast.Attribute) and x.attr in ('removeprefix', 'removesuffix')], [])


if __name__ == '__main__':
    unittest.main()
