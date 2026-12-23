import argparse
import json
import os
import shutil
import subprocess
import sys
import tempfile
import unittest
from unittest import mock

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import catalog
import cg
import lessons
import memdb
import suggest
from transcripts import project_key

CHARMAP = "UnicodeEncodeError: 'charmap' codec can't encode character '\\u2192' in position {n}: character maps to <undefined>"
CATALOG = [{'id': 'python-utf8-stdout', 'category': 'python', 'scope': 'project', 'action': 'Printed text', 'symptom': "'charmap' codec can't encode",
            'cause': 'ANSI code page', 'fix': 'Set PYTHONUTF8=1', 'why': {'en': 'x', 'ru': 'x', 'uk': 'x'}, 'signals': ["'charmap' codec can't encode"]}]


class NormalizeTest(unittest.TestCase):
    def n(self, text):
        return suggest.normalize(text)

    def test_paths_of_every_kind_become_one_hole(self):
        self.assertEqual(self.n('cannot open C:\\Users\\a\\x.py'), 'cannot open <path>')
        self.assertEqual(self.n('cannot open C:/Users/a/x.py'), 'cannot open <path>')
        self.assertEqual(self.n('cannot open \\\\host\\share\\x.txt'), 'cannot open <path>')
        self.assertEqual(self.n('cannot open ~/work/x.py'), 'cannot open <path>')
        self.assertEqual(self.n('cannot open /usr/lib/x.so'), 'cannot open <path>')
        self.assertEqual(self.n('cannot open src/app/x.py'), 'cannot open <path>')
        self.assertEqual(self.n('cannot open ./run.sh'), 'cannot open <path>')

    def test_words_with_a_slash_are_no_path(self):
        self.assertEqual(self.n('read and/or write'), 'read and/or write')

    def test_hashes_ids_times_and_numbers_become_holes(self):
        self.assertEqual(self.n('fatal: bad object 3f2a9c1d0e'), 'fatal: bad object <hash>')
        self.assertEqual(self.n('no run 123e4567-e89b-12d3-a456-426614174000'), 'no run <id>')
        self.assertEqual(self.n('at 2026-12-11T10:00:00Z'), 'at <time>')
        self.assertEqual(self.n('line 12, col 3.5'), 'line <n>, col <n>')

    def test_a_status_code_and_a_windows_code_stay(self):
        self.assertEqual(self.n('HTTP Error 429: Too Many Requests'), 'HTTP Error 429: Too Many Requests')
        self.assertEqual(self.n('status: 500 after 3 tries'), 'status: 500 after <n> tries')
        self.assertEqual(self.n('[WinError 5] 0x80070005 Access is denied'), '[WinError <n>] 0x80070005 Access is denied')

    def test_a_long_quoted_string_is_a_hole_and_a_short_one_stays(self):
        self.assertEqual(self.n('KeyError: \'model\''), "KeyError: 'model'")
        self.assertEqual(self.n('not found: "%s"' % ('x' * 50)), 'not found: <s>')

    def test_the_tail_of_a_cut_error_is_its_group(self):
        self.assertEqual(self.n('Traceback (most recent call last) … ValueError: bad'), 'ValueError: bad')

    def test_two_errors_that_differ_in_a_path_and_a_line_share_a_key_and_two_kinds_do_not(self):
        a = suggest.key_of(self.n('File "C:\\a\\x.py", line 12 ' + CHARMAP.format(n=5)))
        b = suggest.key_of(self.n('File "D:\\b\\y.py", line 99 ' + CHARMAP.format(n=77).replace('2192', '00e9')))
        c = suggest.key_of(self.n('File "C:\\a\\x.py", line 12 KeyError: \'model\''))
        self.assertEqual(a, b)
        self.assertNotEqual(a, c)

    def test_the_signal_is_the_longest_piece_without_a_hole_and_a_general_error_has_none(self):
        self.assertEqual(suggest.signal_of(self.n(CHARMAP.format(n=5))), "'charmap' codec can't encode character")
        self.assertIsNone(suggest.signal_of(self.n('error <n> at C:\\x')))
        self.assertIsNone(suggest.signal_of(self.n('failed: C:\\x\\y.py')))


class GroupsTest(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.mkdtemp()
        self.addCleanup(shutil.rmtree, tmp, True)
        self.db = os.path.join(tmp, 'index.db')
        self.conn = memdb.connect(self.db)
        self.addCleanup(self.conn.close)
        self.pos = 0

    def record(self, conv, kind, text, project='proj-a', parent='', day='2026-12-01'):
        self.pos += 1
        self.conn.execute('INSERT OR IGNORE INTO convs VALUES(?, ?, ?, ?)', (conv, parent, day, day))
        if not parent:
            self.conn.execute('INSERT OR IGNORE INTO conv_projects VALUES(?, ?)', (conv, project))
        self.conn.execute('INSERT INTO chunks(text, conv, pos, ts, kind) VALUES(?, ?, ?, ?, ?)', (text, conv, self.pos, '%sT10:00:00.%06dZ' % (day, self.pos), kind))
        self.conn.commit()

    def error(self, conv, n, project='proj-a', parent='', command='Bash: python C:\\w\\report.py --out x.txt', day='2026-12-01'):
        self.record(conv, 'tool', command, project, parent, day)
        self.record(conv, 'error', 'Traceback (most recent call last): File "C:\\w\\report.py", line %d, in main ' % n + CHARMAP.format(n=n), project, parent, day)

    def groups(self, project=('proj-a',), entries=(), listed=None, **kw):
        if listed is None:
            listed = lessons.listing(self.conn, None if project is None else [*project, lessons.GLOBAL])
        return suggest.groups(self.conn, None if project is None else list(project), list(entries), listed, **kw)

    def test_an_error_in_three_conversations_is_a_group_and_in_two_is_not(self):
        self.error('c1', 1)
        self.error('c2', 2)
        self.assertEqual(self.groups(), [])
        self.error('c3', 3, day='2026-12-11')
        [g] = self.groups()
        self.assertEqual((g['convs'], g['projects'], g['last'], g['catalog']), (3, 1, '2026-12-11', None))
        self.assertEqual(g['command'], 'Bash: python <path> --out x.txt')
        self.assertIn("'charmap' codec can't encode character <s>", g['sample'])
        self.assertEqual(len(g['examples']), 2)
        self.assertTrue(g['examples'][0].startswith('Traceback'))

    def test_one_error_copied_by_forks_is_one_chat(self):
        self.error('c1', 1)
        for fork in ('c2', 'c3'):
            self.conn.execute('INSERT INTO convs VALUES(?, ?, ?, ?)', (fork, '', '2026-12-01', '2026-12-01'))
            self.conn.execute('INSERT INTO conv_projects VALUES(?, ?)', (fork, 'proj-a'))
            self.conn.execute("INSERT INTO chunks(text, conv, pos, ts, kind) SELECT text, ?, pos, ts, kind FROM chunks WHERE conv = 'c1'", (fork,))
        self.assertEqual(self.groups(min_convs=2), [])
        entry = {'id': 'x', 'signals': ["codec can't encode"]}
        self.assertEqual(catalog.match(self.conn, [entry])['x']['convs'], 1)

    def test_a_subagent_is_its_main_chat(self):
        self.error('c1', 1)
        self.error('c2', 2)
        self.error('c1-sub', 3, parent='c1')
        self.assertEqual(self.groups(), [])

    def test_with_all_a_lesson_of_one_project_covers_only_its_own_chats_and_a_general_one_every_chat(self):
        fields = {'action': 'Printing', 'symptom': "'charmap' codec can't encode character", 'cause': 'code page', 'fix': 'Set PYTHONUTF8=1'}
        for i, project in enumerate((r'd:\a', r'd:\b', r'd:\b', r'd:\c'), 1):
            self.error('c%d' % i, i, project=project)
        lessons.save(self.conn, r'd:\a', fields)
        [g] = self.groups(project=None, examples=False)
        self.assertEqual((g['convs'], g['projects']), (3, 2))
        self.assertEqual(self.groups(project=None, examples=False, aliases={r'D:\B': [r'D:\A']}), [])  # d:\b reads the lessons of d:\a
        lessons.save(self.conn, lessons.GLOBAL, fields)
        self.assertEqual(self.groups(project=None, examples=False), [])

    def test_another_project_shows_only_with_all_and_then_without_raw_errors(self):
        self.error('c1', 1)
        self.error('c2', 2)
        self.error('c3', 3, project='proj-b')
        self.assertEqual(self.groups(), [])
        [g] = self.groups(project=None, examples=False)
        self.assertEqual((g['convs'], g['projects'], g['examples']), (3, 2, []))
        self.assertNotIn('report.py', json.dumps(g))  # the raw paths of the other project's errors stay out

    def test_an_error_after_the_mods_own_tool_is_no_group(self):
        for c in ('c1', 'c2', 'c3'):
            self.error(c, 1, command='mcp__alethite__recall: charmap')
        self.assertEqual(self.groups(), [])

    def test_a_refusal_of_the_mods_own_tool_is_not_in_the_index(self):  # it was tied to the last ordinary command
        projects = os.path.join(os.path.dirname(self.db), 'projects')
        for c in ('c1', 'c2', 'c3'):
            line = lambda t, content: {'type': t, 'timestamp': '2026-12-01T10:00:0%sZ' % c[1], 'cwd': 'C:\\w', 'message': {'role': t, 'content': content}}
            use = lambda name, i: line('assistant', [{'type': 'tool_use', 'id': i, 'name': name, 'input': {'command': 'git status'}}])
            fail = lambda i, text: line('user', [{'type': 'tool_result', 'tool_use_id': i, 'is_error': True, 'content': text}])
            os.makedirs(os.path.join(projects, 'C--w'), exist_ok=True)
            with open(os.path.join(projects, 'C--w', c + '.jsonl'), 'w', encoding='utf-8') as f:
                for o in (use('Bash', 't1'), use('mcp__alethite__recall', 't2'), fail('t2', 'The engine (alethite-engine.exe) is not installed'), fail('t1', 'fatal: not a git repository here')):
                    f.write(json.dumps(o) + '\n')
        memdb.update(self.conn, projects)
        rows = self.conn.execute("SELECT DISTINCT text FROM chunks WHERE kind = 'error'").fetchall()
        self.assertEqual(rows, [('fatal: not a git repository here',)])

    def test_a_lesson_by_its_trigger_or_by_its_text_covers_the_group(self):
        for c in ('c1', 'c2', 'c3'):
            self.error(c, 1)
        self.assertEqual(len(self.groups()), 1)
        saved = lessons.save(self.conn, 'proj-a', {'action': 'Ran the report', 'symptom': 'It failed', 'cause': 'code page', 'trigger': 'report.py --out'})
        self.assertEqual(self.groups(), [])
        memdb.forget(self.conn, saved['conv'], saved['pos'])
        self.assertEqual(len(self.groups()), 1)
        lessons.save(self.conn, lessons.GLOBAL, {'action': 'Print', 'symptom': "'Charmap' codec can't encode character", 'cause': 'cp1251', 'fix': 'Set PYTHONUTF8=1'})
        self.assertEqual(self.groups(), [])

    def test_a_rule_held_or_declined_here_does_not_hide_its_error(self):
        for c in ('c1', 'c2', 'c3'):
            self.error(c, 1)
        saved = lessons.save(self.conn, lessons.GLOBAL, {'action': 'Print', 'symptom': "'Charmap' codec can't encode character", 'cause': 'cp1251', 'fix': 'Set PYTHONUTF8=1'})
        self.conn.execute("UPDATE keys SET origin = 'OTHER' WHERE id = ?", (saved['id'],))  # a rule of the other computer
        self.conn.commit()
        def run(*accepted):
            args = argparse.Namespace(db=self.db, all=True, cwd=None, aliases=None, limit=10, accepted=list(accepted))
            with mock.patch('memdb.connect', return_value=self.conn):
                return cg._lessons_suggest(args)['groups']
        self.assertEqual(len(run()), 1)
        self.assertEqual(run(saved['id']), [])  # accepted here: it covers

    def test_a_catalog_record_that_covers_it_is_offered_until_it_is_added(self):
        for c in ('c1', 'c2', 'c3'):
            self.error(c, 1)
        [g] = self.groups(entries=CATALOG)
        self.assertEqual(g['catalog'], 'python-utf8-stdout')
        lessons.save(self.conn, 'proj-a', {k: CATALOG[0].get(k) for k in lessons.FIELDS})
        self.assertEqual(self.groups(entries=CATALOG, listed=lessons.listing(self.conn, ['proj-a'])), [])

    def test_a_turned_down_group_is_not_offered_again(self):
        for c in ('c1', 'c2', 'c3'):
            self.error(c, 1)
        [g] = self.groups()
        suggest.dismiss(self.conn, g['key'])
        self.assertEqual(self.groups(), [])
        self.assertIn(g['key'], json.loads(memdb.meta(self.conn, 'suggest_dismissed')))
        with self.assertRaises(ValueError):
            suggest.dismiss(self.conn, 'nope')

    def test_most_conversations_first_and_the_limit(self):
        for c in ('c1', 'c2', 'c3'):
            self.error(c, 1)
        for c in ('d1', 'd2', 'd3', 'd4'):
            self.record(c, 'error', 'fatal: bad object 3f2a9c1d0e%s' % c[1])
        found = self.groups()
        self.assertEqual([g['convs'] for g in found], [4, 3])
        self.assertEqual(found[0]['command'], None)
        self.assertEqual(len(self.groups(limit=1)), 1)

    def test_cli_lists_and_turns_down(self):
        for c in ('c1', 'c2', 'c3'):
            self.error(c, 1)
        self.conn.close()
        env = {k: v for k, v in os.environ.items() if k not in ('PYTHONIOENCODING', 'PYTHONUTF8')}
        cg = os.path.join(os.path.dirname(os.path.abspath(__file__)), 'cg.py')
        run = lambda *args: json.loads(subprocess.run([sys.executable, cg, '--db', self.db, '--lang', 'en', *args], capture_output=True, env=env).stdout.decode('utf-8'))
        out = run('lessons-suggest', '--all')
        self.assertEqual((len(out['groups']), out['all'], out['groups'][0]['examples']), (1, True, []))
        self.assertEqual(run('lessons-suggest-no', '--key', out['groups'][0]['key'])['dismissed'], out['groups'][0]['key'])
        self.assertEqual(run('lessons-suggest', '--all')['groups'], [])
        self.assertIn('/al-lessons suggest', run('lessons-suggest-no', '--key', 'zz')['error'])


class ShareTest(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.mkdtemp()
        self.addCleanup(shutil.rmtree, tmp, True)
        self.db = os.path.join(tmp, 'index.db')
        self.conn = memdb.connect(self.db)
        self.addCleanup(self.conn.close)
        self.conn.execute("INSERT INTO conv_projects VALUES('c1', '~/work/Brightpath')")
        self.conn.execute("INSERT OR REPLACE INTO meta VALUES('machine', 'DESK-7')")
        self.conn.commit()

    def lesson(self, **fields):
        base = {'action': 'Printed a report', 'symptom': "'charmap' codec can't encode", 'cause': 'the ANSI code page', 'fix': 'Set PYTHONUTF8=1'}
        saved = lessons.save(self.conn, project_key('C:\\w'), {**base, **fields})
        return next(l for l in lessons.listing(self.conn, None) if l['pos'] == saved['pos'])

    def leaks(self, **fields):
        return suggest.leaks(self.conn, suggest.share_block(self.lesson(**fields)), home='/home/annabel')

    def test_a_clean_lesson_prints_with_its_kind_text_and_symptom(self):
        block = suggest.share_block(self.lesson())
        self.assertTrue(block.startswith('Kind: Lesson of a project'))
        self.assertIn('Action: Printed a report\nSymptom:', block)
        self.assertTrue(block.endswith("What goes wrong without it:\n'charmap' codec can't encode\n"))
        self.assertEqual(self.leaks(), [])

    def test_a_rule_prints_its_fix_only(self):
        rule = lessons.save(self.conn, lessons.GLOBAL, {'action': 'a', 'symptom': 'Long answers', 'cause': 'c', 'fix': 'Answer short.'})
        [l] = [l for l in lessons.listing(self.conn, None) if l['pos'] == rule['pos']]
        self.assertEqual(suggest.share_block(l), 'Kind: Rule for all projects (in every chat)\n\nThe lesson:\nAnswer short.\n\nWhat goes wrong without it:\nLong answers\n')

    def test_a_path_a_project_a_computer_a_person_a_mail_or_a_hidden_secret_stops_it(self):
        self.assertEqual(self.leaks(cause='C:\\w\\report.py has no encoding'), ['path'])
        self.assertEqual(self.leaks(cause='the brightpath export'), ['project'])
        self.assertEqual(self.leaks(cause='only on DESK-7'), ['machine'])
        self.assertEqual(self.leaks(cause='Annabel set the code page'), ['user'])
        self.assertEqual(self.leaks(cause='ask a@b.org'), ['email'])
        self.assertEqual(self.leaks(cause='key [скрыто] expired'), ['hidden'])

    def test_the_name_of_the_other_computer_is_a_leak(self):
        self.conn.execute("INSERT INTO peers(machine) VALUES('LAPTOP-QX41')")
        self.assertEqual(suggest.leaks(self.conn, 'it happens only on LAPTOP-QX41', home='C:\\Users\\zed'), ['machine'])

    def test_cli_gives_no_block_when_it_leaks_and_says_when_there_is_no_such_lesson(self):
        clean, dirty = self.lesson(), self.lesson(cause='on DESK-7 only')
        self.conn.close()
        env = {k: v for k, v in os.environ.items() if k not in ('PYTHONIOENCODING', 'PYTHONUTF8')}
        cg = os.path.join(os.path.dirname(os.path.abspath(__file__)), 'cg.py')
        run = lambda pos: json.loads(subprocess.run([sys.executable, cg, '--db', self.db, '--lang', 'en', 'lessons-share', '--pos', str(pos), '--cwd', 'C:\\w'],
                                                    capture_output=True, env=env).stdout.decode('utf-8'))
        self.assertEqual(run(clean['pos'])['leaks'], [])
        self.assertIn('Kind:', run(clean['pos'])['block'])
        self.assertEqual((run(dirty['pos'])['block'], run(dirty['pos'])['leaks']), (None, ['machine']))
        self.assertIn('/al-lessons', run(1)['error'])


if __name__ == '__main__':
    unittest.main()
