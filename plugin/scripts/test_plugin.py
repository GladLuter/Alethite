import json
import os
import unittest

ROOT = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))


def manifest(*path):
    with open(os.path.join(ROOT, *path), encoding='utf-8') as f:
        return json.load(f)


class ManifestTest(unittest.TestCase):
    def test_plugin_and_marketplace_carry_the_new_name(self):
        plugin, market = manifest('plugin', '.claude-plugin', 'plugin.json'), manifest('.claude-plugin', 'marketplace.json')
        self.assertEqual(plugin['name'], 'alethite')
        self.assertRegex(plugin['version'], r'^\d+\.\d+\.\d+$')  # the number itself goes up before every merge into master
        self.assertTrue(plugin['description'].startswith('Alethite'))
        self.assertEqual((market['name'], market['plugins'][0]['name']), ('alethite', 'alethite'))
        self.assertTrue(market['description'].startswith('Alethite'))

    def test_agents_are_lean(self):
        want = {
            'coder': 'Read, Edit, Write, Bash, PowerShell, Grep, Glob',
            'reviewer': 'Read, Grep, Glob, Bash, PowerShell',
            'scout': 'Read, Grep, Glob',
            'researcher': 'Read, Grep, Glob, WebSearch, WebFetch',
            'resident': 'Read, Grep, Glob, Bash, PowerShell',
            'browser': 'Read, ToolSearch, mcp__claude-in-chrome, mcp__Claude_Browser',
        }
        models = {'scout': 'haiku'}
        for name, tools in want.items():
            with open(os.path.join(ROOT, 'plugin', 'agents', name + '.md'), encoding='utf-8') as f:
                text = f.read()
            self.assertTrue(text.startswith('---'))
            _, head, body = text.split('---', 2)
            fm = dict(l.split(':', 1) for l in head.strip().splitlines() if not l.startswith(' '))
            fm = {k.strip(): v.strip() for k, v in fm.items()}
            self.assertEqual(fm['name'], name)
            self.assertTrue(fm['description'])
            self.assertEqual(fm['tools'], tools)
            self.assertEqual(fm['model'], models.get(name, 'sonnet'))
            for bad in ('mcp__', 'Agent', 'Skill'):
                if name != 'browser' or bad != 'mcp__':  # the browser agent is the one with MCP tools, only the two browsers
                    self.assertNotIn(bad, fm['tools'])
            self.assertEqual(fm.get('omitClaudeMd'), 'true')
            self.assertIn('no other MCP tools' if name == 'browser' else 'no MCP tools', fm['description'])
            self.assertEqual('foreground' in body, name in ('coder', 'reviewer', 'resident', 'browser'))
            self.assertIn('terse', body)
            self.assertEqual('Co-Authored-By' in body, name == 'coder')
            self.assertEqual('no --no-verify' in body, name == 'coder')
            self.assertEqual('only the files it names' in body and 'signing' in body, name == 'coder')
            self.assertIn('verbatim', body)
            self.assertIn('code and quotes', body)
            self.assertEqual('still running' in body, name in ('coder', 'reviewer', 'resident'))
            self.assertEqual('wait for it in the foreground' in body, name in ('coder', 'reviewer', 'resident'))
            self.assertEqual('report file' in body, name in ('reviewer', 'resident'))
            self.assertEqual('experimental' in fm, name == 'resident')
            self.assertEqual('cacheTtl: 1h' in head, name == 'resident')
            self.assertNotIn('effort', fm)
            if name == 'resident':
                self.assertIn('expensive', fm['description'])

            if name == 'browser':
                self.assertNotIn('Write', fm['tools'])  # page text must not be able to make it write a file
                self.assertIn('If several browsers are connected and the task names none, list them and stop.', body)


if __name__ == '__main__':
    unittest.main()
