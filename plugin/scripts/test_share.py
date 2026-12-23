import datetime
import json
import os
import subprocess
import sys
import tempfile
import unittest
import share
from test_stats import IN_1M, call, owner_line
from test_texts import use_lang

CG = os.path.join(os.path.dirname(os.path.abspath(__file__)), 'cg.py')
SECRET = 'SecretProjectName'  # a project folder and a cwd that must never reach the block


def tool_call(mid, ts, name):
    c = call(mid, ts, IN_1M)
    c['message']['content'] = [{'type': 'tool_use', 'id': 'u' + mid, 'name': name, 'input': {'query': SECRET}}]
    return c


class ShareTest(unittest.TestCase):
    def setUp(self):
        use_lang(self, 'en')
        d = tempfile.TemporaryDirectory()
        self.addCleanup(d.cleanup)
        self.projects = os.path.join(d.name, 'projects')
        self.db = os.path.join(d.name, 'db', 'index.db')

    def write(self, name, objs):
        path = os.path.join(self.projects, *name.split('/'))
        os.makedirs(os.path.dirname(path), exist_ok=True)
        with open(path, 'wb') as f:
            f.write(''.join(json.dumps(dict(o, cwd='C:\\' + SECRET), ensure_ascii=False) + '\n' for o in objs).encode('utf-8'))

    def test_install_day_is_the_first_call_of_the_mod_or_handoff_of_either_name(self):
        self.write('C--%s/a.jsonl' % SECRET, [owner_line('about mcp__alethite__recall in words', '2026-10-01T10:00:00.000Z'),
                                             tool_call('m1', '2026-10-12T10:00:00.000Z', 'mcp__alethite__recall')])
        self.write('C--%s/b.jsonl' % SECRET, [owner_line('[cg-handoff]\nold\n[/cg-handoff]', '2026-10-09T10:00:00.000Z')])
        self.write('C--%s/c.jsonl' % SECRET, [tool_call('m2', '2026-10-02T10:00:00.000Z', 'mcp__other__recall')])
        self.assertEqual(share.install_day(self.projects), '2026-10-09')
        self.assertEqual(share.install_day(self.projects, [{'mem': [['r', '2026-10-05', 700]]}]), '2026-10-05')  # a removed chat's saved chain
        self.assertEqual(share.install_day(self.projects, [{'mem': [['h', '', 10]]}]), '2026-10-09')

    def test_no_call_of_the_mod_no_day(self):
        self.write('P/a.jsonl', [tool_call('m1', '2026-10-12T10:00:00.000Z', 'mcp__cacheguardian__x')])
        self.assertIsNone(share.install_day(self.projects))

    def test_windows_before_the_install_and_the_last_full_days_not_earlier(self):
        D = datetime.date.fromisoformat
        self.assertEqual(share.windows('2026-10-10', '2026-10-30', 7), ((D('2026-10-03'), D('2026-10-10')), (D('2026-10-23'), D('2026-10-30'))))
        self.assertEqual(share.windows('2026-10-27', '2026-10-30', 7)[1], (D('2026-10-27'), D('2026-10-30')))
        self.assertIsNone(share.windows('2026-10-30', '2026-10-30', 7)[1])

    def run_cg(self, *args):
        env = {k: v for k, v in os.environ.items() if k not in ('PYTHONIOENCODING', 'PYTHONUTF8')}
        p = subprocess.run([sys.executable, CG, '--lang', 'en', '--db', self.db, '--projects', self.projects, 'stats-share', '--machine', 'HOSTMARK', *args],
                           capture_output=True, env=env)
        return json.loads(p.stdout.decode('utf-8'))

    def test_block_holds_both_windows_and_no_name_path_or_host(self):
        self.write('C--%s/s.jsonl' % SECRET, [
            owner_line('before ' + SECRET, '2026-10-05T10:00:00.000Z'), call('b1', '2026-10-05T10:00:01.000Z', IN_1M),
            owner_line('[al-handoff]\n%s\n[/al-handoff]' % SECRET, '2026-10-10T10:00:00.000Z'),
            owner_line('after', '2026-10-25T10:00:00.000Z'), call('a1', '2026-10-25T10:00:01.000Z', IN_1M), call('a2', '2026-10-25T10:00:02.000Z', IN_1M)])
        out = self.run_cg('--today', '2026-10-30')
        self.assertEqual((out['installed'], out['errors']), ('2026-10-10', []))
        b = out['block']
        self.assertTrue(b.startswith('Alethite %s /al-stats share\nbefore: 2026-10-03 .. 2026-10-09 (7 days, calls on 1 of them)\n'
                                     'after:  2026-10-23 .. 2026-10-29 (7 days, calls on 1 of them)' % share.version()))
        self.assertNotIn('older than 30 days', b)
        self.assertIn('| owner messages | 1 | 1 |', b)
        self.assertIn('| API calls of main chats | 1 | 2 |', b)
        self.assertIn('|---|---|---|\n| $ per owner message, subagents included | $2.00 | $4.00 |', b)
        self.assertIn('| $ per owner message, main chats only | $2.00 | $4.00 |', b)
        self.assertIn('| $ per API call of main chats | $2.000 | $2.000 |', b)
        for leak in (SECRET, 'HOSTMARK', self.projects, 'C:\\'):
            self.assertNotIn(leak, b)

    def test_nothing_before_the_install_reads_as_dashes(self):
        self.write('P/s.jsonl', [owner_line('after', '2026-10-25T10:00:00.000Z'), call('a1', '2026-10-25T10:00:01.000Z', IN_1M)])
        b = self.run_cg('--today', '2026-10-30', '--installed', '2026-10-20', '--days', '3')['block']
        self.assertIn('before: 2026-10-17 .. 2026-10-19 (3 days, calls on 0 of them)\nafter:  2026-10-27 .. 2026-10-29 (3 days, calls on 0 of them)', b)
        self.assertIn('| $ per owner message, subagents included | — | — |', b)  # the after window holds no call either: no division by zero
        self.assertIn('| $ per API call of main chats | — | — |', b)
        self.assertTrue(b.endswith('No chats from before the install are left on this computer.'))

    def test_a_window_that_begins_more_than_30_days_ago_says_chats_may_be_missing(self):
        self.write('P/s.jsonl', [owner_line('after', '2026-10-25T10:00:00.000Z'), call('a1', '2026-10-25T10:00:01.000Z', IN_1M)])
        self.assertIn('older than 30 days', self.run_cg('--today', '2026-10-30', '--installed', '2026-09-20')['block'])

    def test_the_install_day_does_not_move_later_when_its_chat_is_deleted(self):
        self.write('P/a.jsonl', [tool_call('m1', '2026-10-12T10:00:00.000Z', 'mcp__alethite__recall')])
        self.write('P/b.jsonl', [tool_call('m2', '2026-10-20T10:00:00.000Z', 'mcp__alethite__recall')])
        self.assertEqual(self.run_cg('--today', '2026-10-30')['installed'], '2026-10-12')
        os.remove(os.path.join(self.projects, 'P', 'a.jsonl'))
        self.assertEqual(self.run_cg('--today', '2026-10-30')['installed'], '2026-10-12')

    def test_no_install_found_or_too_soon_is_an_error_with_what_to_do(self):
        self.write('P/s.jsonl', [owner_line('hi', '2026-10-25T10:00:00.000Z')])
        self.assertIn('/al-stats share 7 YYYY-MM-DD', self.run_cg('--today', '2026-10-30')['error'])
        self.assertIn('2026-10-30', self.run_cg('--today', '2026-10-30', '--installed', '2026-10-30')['error'])


if __name__ == '__main__':
    unittest.main()
