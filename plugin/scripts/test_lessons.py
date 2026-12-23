import argparse
import datetime
import json
import os
import subprocess
import sys
import tempfile
import time
import unittest
from unittest import mock

import lessons
import memdb
import sync as cgsync
import vectors
from memdb import connect
from test_memdb import search
from test_sync import SHARE, sealing
from test_texts import use_lang
from test_vectors import fake, never
from texts import t
from transcripts import project_key, project_keys
from vectors import MODEL, embed_pending, hybrid_search, open_row

HERE = os.path.dirname(os.path.abspath(__file__))
CG = os.path.join(HERE, 'cg.py')
A = project_key('C:\\a', 'C:\\Users\\x')
B = project_key('C:\\b', 'C:\\Users\\x')
RATE = {'action': 'запустил сборку ещё раз сразу после ошибки', 'symptom': 'HTTP 429: лимит 120 запросов в час',
        'cause': 'каждый запуск дёргает API GitHub', 'fix': 'ждать час или кэшировать ответ', 'trigger': 'gh api /repos'}


class LessonsTest(unittest.TestCase):
    def setUp(self):
        use_lang(self, 'ru')
        d = tempfile.TemporaryDirectory()
        self.addCleanup(d.cleanup)
        self.dir = d.name
        self.conn = connect(os.path.join(d.name, 'index.db'))
        self.addCleanup(self.conn.close)

    def test_a_secret_is_masked_before_a_field_is_cut(self):  # a half of one is not known for one
        key = 'ghp_' + 'C' * 36
        cut = dict(RATE, cause='я' * (lessons.FIELD_CHARS - 20) + ' ' + key + ' конец')
        out = lessons.save(self.conn, A, cut)
        self.assertNotIn('ghp_', out['text'])
        self.assertNotIn('C' * 8, out['text'])

    def test_a_lesson_whose_secret_the_cut_did_not_split_keeps_its_text(self):  # saved before: found again, not doubled
        kept = dict(RATE, cause='token=abc123xyz789 ' + 'я' * lessons.FIELD_CHARS)
        old = lessons.redact(lessons.text_of(dict(kept, cause=kept['cause'][:lessons.FIELD_CHARS - 1] + '…')))
        self.assertEqual(lessons.saved_text(kept), old)

    def test_a_lesson_is_a_record_of_its_project_with_a_key(self):
        out = lessons.save(self.conn, A, RATE)
        self.assertTrue(out['new'])
        self.assertEqual(out['text'], 'Action: запустил сборку ещё раз сразу после ошибки\nSymptom: HTTP 429: лимит 120 запросов в час\n'
                                      'Cause: каждый запуск дёргает API GitHub\nFix: ждать час или кэшировать ответ\nTrigger: gh api /repos')
        row = self.conn.execute("SELECT kind, conv, pos FROM chunks WHERE rowid = ?", (out['id'],)).fetchone()
        self.assertEqual(row, ('lesson', lessons.conv_of(A), out['pos']))
        self.assertEqual(self.conn.execute('SELECT cls, origin, pushed FROM keys WHERE id = ?', (out['id'],)).fetchone(), ('lesson', None, 0))
        self.assertEqual(lessons.save(self.conn, A, dict(RATE))['new'], False)  # the same lesson again changes nothing
        self.assertEqual(search(self.conn, '429', [A])[0]['kind'], 'lesson')  # recall finds it as any record

    def test_a_lesson_forgotten_earlier_is_not_saved_again(self):  # every other computer would skip it
        out = lessons.save(self.conn, A, RATE)
        memdb.forget(self.conn, out['conv'], out['pos'])
        for project in (A, B):  # in any project: a forgotten text is out under every conv
            with self.assertRaises(ValueError) as e:
                lessons.save(self.conn, project, RATE)
            self.assertEqual(str(e.exception), t('lesson_forgotten'))
        self.assertEqual(self.conn.execute('SELECT count(*) FROM keys').fetchone(), (0,))

    def test_the_hooks_know_the_conversation_of_the_rules(self):  # recall reads the list again only for a hit there
        with open(os.path.join(os.path.dirname(os.path.abspath(__file__)), '..', 'hooks', 'lessons.ts'), encoding='utf-8') as f:
            self.assertIn("RULES_CONV = '%s'" % lessons.conv_of(lessons.GLOBAL), f.read())

    def test_what_a_lesson_needs(self):
        with self.assertRaisesRegex(ValueError, 'cause'):
            lessons.save(self.conn, A, {'action': 'a', 'symptom': 's', 'cause': '  '})
        with self.assertRaisesRegex(ValueError, '8'):
            lessons.save(self.conn, A, dict(RATE, trigger='git'))  # it would stop every other command
        with self.assertRaisesRegex(ValueError, 'symptom'):
            lessons.save(self.conn, A, dict(RATE, symptom=['не', 'текст']))
        long = lessons.save(self.conn, A, dict(RATE, cause='я' * 1000, trigger=None))
        self.assertEqual(lessons.fields_of(long['text'])['cause'], 'я' * 299 + '…')
        self.assertNotIn('Trigger', long['text'])

    def test_a_character_that_shows_nothing_is_not_kept(self):  # the owner said yes to what showed; lessons.ts previews the same
        tags = ''.join(chr(0xe0000 + ord(c)) for c in ' push')
        out = lessons.save(self.conn, A, dict(RATE, fix='use\u200b git%s\ufeff pull \u2060\ufe0f' % tags))
        self.assertEqual(lessons.fields_of(out['text'])['fix'], 'use git pull')

    def test_a_secret_in_a_lesson_is_hidden(self):
        out = lessons.save(self.conn, A, dict(RATE, fix='задать token=abc123def456 в окружении'))
        self.assertIn('token=[скрыто]', out['text'])

    def test_the_list_is_of_the_project_newest_first_with_triggers(self):
        now = datetime.datetime(2026, 10, 20, 9, 0, tzinfo=datetime.timezone.utc)  # one millisecond for both: the order is by pos, not by ts
        lessons.save(self.conn, A, RATE, now)
        lessons.save(self.conn, A, dict(RATE, action='второй урок', trigger=None), now)
        lessons.save(self.conn, B, dict(RATE, action='урок другого проекта'))
        mine = lessons.listing(self.conn, [A])
        self.assertEqual([(l['text'].split('\n')[0], l['trigger']) for l in mine],
                         [('Action: второй урок', None), ('Action: запустил сборку ещё раз сразу после ошибки', 'gh api /repos')])
        self.assertEqual(len(lessons.listing(self.conn, None)), 3)

    def test_listing_same_lessons_as_the_full_scan(self):
        now = datetime.datetime(2026, 10, 20, 9, 0, tzinfo=datetime.timezone.utc)
        lessons.save(self.conn, A, RATE, now)
        lessons.save(self.conn, B, dict(RATE, action='урок другого проекта'), now)
        lessons.save(self.conn, A, dict(RATE, action='второй урок'), now)
        old = "SELECT rowid FROM chunks WHERE kind = 'lesson' AND " + memdb.IN_PROJECT + ' ORDER BY pos DESC'
        for p in ([A], [B], [A, B], None):
            self.assertEqual([l['id'] for l in lessons.listing(self.conn, p)], [r[0] for r in self.conn.execute(old, {'p': json.dumps(p)})])

    def test_listing_after_the_project_key_was_migrated(self):
        raw, home = r'C:\old\proj', r'C:\Users\x'
        lessons.save(self.conn, raw, RATE)
        new = project_key(raw, home)
        self.conn.execute('UPDATE conv_projects SET project = ?', (new,))  # what _migrate does; the lesson conv keeps the hash of the raw key
        old = "SELECT rowid FROM chunks WHERE kind = 'lesson' AND " + memdb.IN_PROJECT
        want = [r[0] for r in self.conn.execute(old, {'p': json.dumps([new])})]
        self.assertEqual(len(want), 1)
        self.assertEqual([l['id'] for l in lessons.listing(self.conn, [new])], want)

    def test_save_finds_a_repeat_and_continues_pos(self):
        now = datetime.datetime(2026, 10, 20, 9, 0, tzinfo=datetime.timezone.utc)
        first = lessons.save(self.conn, A, RATE, now)
        again = lessons.save(self.conn, A, RATE, now)
        self.assertEqual((again['new'], again['id'], again['pos']), (False, first['id'], first['pos']))
        last = self.conn.execute('SELECT max(pos) FROM chunks WHERE conv = ?', (first['conv'],)).fetchone()[0]
        self.assertEqual(lessons.save(self.conn, A, dict(RATE, action='второй'), now)['pos'], last + 1)

    def test_a_message_finds_the_lesson_that_fits_and_only_it(self):
        fit = lessons.save(self.conn, A, RATE)
        lessons.save(self.conn, A, {'action': 'поменял модель векторов', 'symptom': 'всё пересчитывается заново', 'cause': 'векторы разных моделей несравнимы'})
        lessons.save(self.conn, B, RATE)  # another project's lesson never comes
        embed_pending(self.conn, embed_fn=fake)
        # the bag of words of the fake embedder: 0.32 for the lesson that fits, 0.17 for the one that does not, 0.07 for another theme
        found, state = lessons.match(self.conn, 'опять HTTP 429 лимит запросов в час на сборке', [A], MODEL, 0.25, embed_fn=fake)
        self.assertEqual((state, [l['id'] for l in found]), ('ok', [fit['id']]))
        self.assertGreaterEqual(found[0]['score'], 0.25)
        self.assertEqual(lessons.match(self.conn, 'покрась кнопку в синий', [A], MODEL, 0.25, embed_fn=fake)[0], [])

    def test_a_message_is_matched_against_more_lessons_than_one_query_takes_parameters(self):  # an old SQLite takes 999
        fit = lessons.save(self.conn, A, RATE)
        embed_pending(self.conn, embed_fn=fake)
        with mock.patch.object(memdb, 'parts', lambda items, n=500: [[i] for i in items]):  # one lesson a query: the parts must add up
            found, state = lessons.match(self.conn, 'опять HTTP 429 лимит запросов в час на сборке', [A], MODEL, 0.25, embed_fn=fake)
        self.assertEqual((state, [l['id'] for l in found]), ('ok', [fit['id']]))
        self.assertEqual(memdb.parts(range(1001)), [list(range(500)), list(range(500, 1000)), [1000]])

    def test_a_project_with_aliases_sees_the_lessons_of_all_its_keys(self):  # the folder moved: the lessons stay under the old key
        old = project_key('C:\\old\\proj', 'C:\\Users\\x')
        gone = lessons.save(self.conn, old, RATE)
        mine = lessons.save(self.conn, A, dict(RATE, action='урок новой папки'))
        embed_pending(self.conn, embed_fn=fake)
        self.assertEqual([l['id'] for l in lessons.listing(self.conn, [A])], [mine['id']])
        self.assertEqual({l['id'] for l in lessons.listing(self.conn, [A, old])}, {gone['id'], mine['id']})
        text = 'опять HTTP 429 лимит запросов в час на сборке'
        self.assertIn(gone['id'], [l['id'] for l in lessons.match(self.conn, text, [A, old], MODEL, 0.25, embed_fn=fake)[0]])
        self.assertNotIn(gone['id'], [l['id'] for l in lessons.match(self.conn, text, [A], MODEL, 0.25, embed_fn=fake)[0]])

    def test_global_lesson_needs_fix(self):
        bare = {k: v for k, v in RATE.items() if k != 'fix'}
        with self.assertRaisesRegex(ValueError, 'fix'):
            lessons.save(self.conn, lessons.GLOBAL, bare)
        with self.assertRaisesRegex(ValueError, 'fix'):  # a blank fix is no fix
            lessons.save(self.conn, lessons.GLOBAL, dict(RATE, fix='  '))
        self.assertEqual(self.conn.execute('SELECT count(*) FROM chunks').fetchone(), (0,))
        out = lessons.save(self.conn, lessons.GLOBAL, RATE)
        self.assertEqual(out['conv'], lessons.conv_of('*'))
        (text,) = self.conn.execute('SELECT text FROM chunks WHERE conv = ?', (out['conv'],)).fetchone()
        self.assertEqual(lessons.fields_of(text)['fix'], RATE['fix'])

    def test_listing_marks_global_and_fix(self):
        lessons.save(self.conn, A, dict(RATE, fix=None))
        lessons.save(self.conn, lessons.GLOBAL, dict(RATE, action='общий урок'))
        both = {l['text'].split(chr(10))[0]: l for l in lessons.listing(self.conn, [A, lessons.GLOBAL])}
        self.assertEqual(len(both), 2)
        self.assertEqual((both['Action: общий урок']['global'], both['Action: общий урок']['fix']), (True, RATE['fix']))
        mine = both['Action: запустил сборку ещё раз сразу после ошибки']
        self.assertEqual((mine['global'], mine['fix']), (False, None))
        self.assertEqual([l['global'] for l in lessons.listing(self.conn, [A])], [False])

    def test_match_never_returns_global(self):
        lessons.save(self.conn, lessons.GLOBAL, RATE)
        lessons.save(self.conn, A, dict(RATE, action='урок проекта'))
        embed_pending(self.conn, embed_fn=fake)
        found = lessons.match(self.conn, '429', [A], MODEL, 0.0, limit=5, embed_fn=fake)[0]
        self.assertEqual([l['text'].split(chr(10))[0] for l in found], ['Action: урок проекта'])

    def test_matching_costs_nothing_without_lessons_and_says_why_it_could_not(self):
        self.assertEqual(lessons.match(self.conn, 'что угодно', [A], MODEL, 0.4, embed_fn=never), ([], 'ok'))  # no lessons: Ollama not asked
        lessons.save(self.conn, A, RATE)
        self.assertEqual(lessons.match(self.conn, 'что угодно', [A], MODEL, 0.4, embed_fn=never)[0], [])  # no vectors yet: nor now
        embed_pending(self.conn, embed_fn=fake)

        def down(texts, model, timeout):
            raise RuntimeError('Ollama не отвечает: тест')

        self.assertEqual(lessons.match(self.conn, '429', [A], MODEL, 0.4, embed_fn=down), ([], 'Ollama не отвечает: тест'))
        self.assertIn('other', lessons.match(self.conn, '429', [A], 'other', 0.4, embed_fn=never)[1])

    def test_a_new_lesson_gets_its_vectors_at_once_when_the_model_is_the_indexs(self):
        embed_pending(self.conn, embed_fn=fake)  # the index holds this model's vectors (here: of nothing yet)
        memdb_model = self.conn.execute("SELECT value FROM meta WHERE key = 'embed_model'").fetchone()
        if not memdb_model:
            self.conn.execute("INSERT INTO meta VALUES('embed_model', ?)", (MODEL,))
        out = lessons.save(self.conn, A, RATE)
        self.assertEqual(lessons.embed_one(self.conn, out['id'], MODEL, fake), 'ok')
        self.assertEqual(self.conn.execute('SELECT count(*) FROM vecs WHERE chunk = ?', (out['id'],)).fetchone()[0], 1)
        self.assertIn('other', lessons.embed_one(self.conn, out['id'], 'other', never))  # another model's index: the next embed run does it

    def test_the_answer_says_that_ollama_is_down(self):  # the mod then leaves it alone for a while
        import cg
        args = argparse.Namespace(db=None, text='x', cwd=None, aliases=None, model=MODEL, min_score=0.4, limit=2, timeout=1)
        for err, down in ((vectors.OllamaDown('off'), True), (RuntimeError('no model'), False)):
            def match(*a, embed_fn=None, **kw):
                try:
                    with mock.patch('vectors.ollama_embed', side_effect=err):
                        embed_fn(['x'], MODEL, timeout=1)
                except RuntimeError as e:
                    return [], str(e)
            with mock.patch('lessons.match', match), mock.patch('memdb.connect'), mock.patch('cg.project_keys'), mock.patch('cg._aliases'):
                self.assertEqual(bool(cg._lessons_match(args).get('down')), down)

    def test_a_lesson_deleted_in_one_project_stays_in_the_others_and_can_be_saved_again(self):
        fields = dict(action='a', symptom='b', cause='c', fix='d', trigger=None)
        one = lessons.save(self.conn, 'c:/one', fields)
        lessons.save(self.conn, 'c:/two', fields)
        self.assertEqual(memdb.drop_lesson(self.conn, one['conv'], one['pos']), 1)
        self.assertEqual([l['conv'] for l in lessons.listing(self.conn, ['c:/one', 'c:/two'])], [lessons.conv_of('c:/two')])
        again = lessons.save(self.conn, 'c:/one', fields)
        self.assertTrue(again['new'] and not memdb.is_dropped(self.conn, again['conv'], memdb.text_hash(again['text']), again['pos']))

    def test_a_lesson_goes_to_the_other_computer_and_forget_deletes_it_there(self):
        share = os.path.join(self.dir, 'share')
        os.makedirs(share)
        other = connect(os.path.join(self.dir, 'other.db'))
        self.addCleanup(other.close)
        out = lessons.save(self.conn, A, RATE)
        embed_pending(self.conn, embed_fn=fake)
        with sealing():  # sync goes only through an encrypted folder: the test share's
            for conn, name in ((self.conn, 'HOMEPC'), (other, 'NOTEBOOK')):
                self.assertEqual(cgsync.sync(conn, share, name, digest=lambda m: None, **SHARE)['errors'], [])
            there = lessons.listing(other, [A])
            self.assertEqual([l['trigger'] for l in there], ['gh api /repos'])
            self.assertEqual(there[0]['from'], 'HOMEPC')
            self.assertEqual(memdb.forget(self.conn, out['conv'], out['pos']), 1)
            cgsync.sync(self.conn, share, 'HOMEPC', digest=lambda m: None, **SHARE)
            cgsync.sync(other, share, 'NOTEBOOK', digest=lambda m: None, **SHARE)
        self.assertEqual(lessons.listing(other, [A]), [])

    def test_a_delete_in_one_project_reaches_the_other_computer_and_a_fresh_index_and_nothing_brings_it_back(self):
        share = os.path.join(self.dir, 'share')
        os.makedirs(share)
        other, fresh = (connect(os.path.join(self.dir, n)) for n in ('other.db', 'fresh.db'))
        self.addCleanup(other.close)
        self.addCleanup(fresh.close)
        mine = lessons.save(self.conn, A, RATE)
        lessons.save(self.conn, B, RATE)
        lessons.save(other, A, RATE)  # saved there too, under its own pos
        projects = lambda conn: [l['conv'] for l in lessons.listing(conn, [A, B])]
        with sealing():
            run = lambda conn, name: self.assertEqual(cgsync.sync(conn, share, name, digest=lambda m: None, **SHARE)['errors'], [])
            run(self.conn, 'HOMEPC')
            run(other, 'NOTEBOOK')
            self.assertEqual(memdb.drop_lesson(self.conn, mine['conv'], mine['pos'], now=time.time() + 1), 1)
            run(self.conn, 'HOMEPC')
            run(other, 'NOTEBOOK')
            run(self.conn, 'HOMEPC')  # NOTEBOOK's own batch holds its copy: not taken back
            run(fresh, 'HOMEPC')  # an index made anew reads its own folder
            for conn in (self.conn, other, fresh):
                self.assertEqual(projects(conn), [lessons.conv_of(B)])

    def test_a_lesson_read_back_from_this_computers_own_folder_is_not_from_another(self):
        out = lessons.save(self.conn, A, RATE)
        self.assertIsNone(lessons.listing(self.conn, [A])[0]['from'])  # no machine name yet: the sync never ran
        self.conn.execute("INSERT OR REPLACE INTO meta VALUES('machine', 'HOMEPC')")
        self.conn.execute("UPDATE keys SET origin = 'HOMEPC' WHERE id = ?", (out['id'],))  # as an import of our own batch writes it
        self.assertIsNone(lessons.listing(self.conn, [A])[0]['from'])
        self.conn.execute("UPDATE keys SET origin = 'NOTEBOOK' WHERE id = ?", (out['id'],))
        self.assertEqual(lessons.listing(self.conn, [A])[0]['from'], 'NOTEBOOK')

    def test_recall_finds_a_lesson_by_the_trace(self):
        lessons.save(self.conn, A, RATE)
        embed_pending(self.conn, embed_fn=fake)
        hits, state = hybrid_search(self.conn, 'лишние вызовы', [A], also=['429 лимит'], embed_fn=fake)
        self.assertEqual((state, hits[0]['kind']), ('ok', 'lesson'))

    def test_a_hidden_lesson_takes_no_place_in_a_search(self):
        held = lessons.save(self.conn, A, {**RATE, 'cause': 'лимит 429, снова лимит 429'})  # the closest match of both legs
        real = lessons.save(self.conn, A, RATE)
        embed_pending(self.conn, embed_fn=fake)
        hide = [(held['conv'], held['pos'])]
        for embed in (fake, never):  # with the vectors and with the words alone
            self.assertEqual(hybrid_search(self.conn, 'лимит 429', [A], limit=1, embed_fn=embed)[0][0]['id'], held['id'])  # the test's premise
            hits, _ = hybrid_search(self.conn, 'лимит 429', [A], limit=1, embed_fn=embed, hide=hide)
            self.assertEqual([h['id'] for h in hits], [real['id']])
            hits, _ = hybrid_search(self.conn, 'лимит 429', [A], embed_fn=embed, also=['gh api'], hide=hide)
            self.assertEqual([h['id'] for h in hits], [real['id']])

    def test_a_hidden_row_hides_that_record_only(self):
        held = lessons.save(self.conn, A, {**RATE, 'cause': 'лимит 429, снова лимит 429'})
        real = lessons.save(self.conn, A, RATE)
        embed_pending(self.conn, embed_fn=fake)
        sha, conv = self.conn.execute('SELECT hash, conv FROM keys WHERE id = ?', (held['id'],)).fetchone()
        self.conn.execute('UPDATE keys SET open = 1 WHERE id = ?', (held['id'],))  # read from an open share
        row = (held['id'], sha, conv)
        for embed in (fake, never):
            for limit, also in ((1, ()), (2, ()), (1, ['gh api']), (8, ['gh api'])):  # past the limit too: a held row must not lift into the cut
                hits, _ = hybrid_search(self.conn, 'лимит 429', [A], limit=limit, embed_fn=embed, also=also, hide_rows=[held['id']])
                self.assertEqual([h['id'] for h in hits], [real['id']], (limit, also))
        self.assertTrue(open_row(self.conn, *row))
        for other in ((held['id'], 'f' * 40, conv), (held['id'], sha, conv + 'x')):  # another text or conv at that rowid: cg.py passes nothing
            self.assertFalse(open_row(self.conn, *other))
        self.conn.execute('UPDATE keys SET open = 0 WHERE id = ?', (held['id'],))  # a copy of ours at that rowid now: it stays
        self.assertFalse(open_row(self.conn, *row))

    def test_hidden_keys_with_a_colon_in_the_conv(self):
        import cg
        self.assertEqual(cg._hidden('c:d:4'), ('c:d', 4))

    def test_cli(self):
        db = os.path.join(self.dir, 'cli.db')
        env = {k: v for k, v in os.environ.items() if k not in ('PYTHONIOENCODING', 'PYTHONUTF8')}
        run = lambda *args: json.loads(subprocess.run([sys.executable, CG, '--db', db, '--lang', 'ru', *args], capture_output=True, env=env).stdout.decode('utf-8'))
        out = run('lesson-save', '--cwd', 'C:\\a', '--action', RATE['action'], '--symptom', RATE['symptom'], '--cause', RATE['cause'],
                  '--trigger', RATE['trigger'], '--model', 'nosuch')
        self.assertTrue(out['new'])
        self.assertIn('nosuch', out['vector'])  # no vectors of that model in the index: the next embed run does it
        listed = run('lessons', '--cwd', 'C:\\a')['lessons']
        self.assertEqual([l['trigger'] for l in listed], ['gh api /repos'])
        self.assertEqual(run('lessons', '--cwd', 'C:\\b')['lessons'], [])
        self.assertEqual(run('lessons-match', '--cwd', 'C:\\a', '--text', '429', '--model', 'nosuch')['lessons'], [])
        self.assertIn('уроку нужны', run('lesson-save', '--cwd', 'C:\\a', '--action', 'a', '--symptom', 's', '--cause', ' ')['error'])


class TriggerTest(unittest.TestCase):
    def test_the_table_of_cases_of_the_mod(self):
        src = open(os.path.join(os.path.dirname(HERE), 'tests', 'trigger-cases.ts'), encoding='utf-8').read()
        for name, command, trigger, stopped in json.loads(src[src.index('= [') + 2:]):
            with self.subTest(name):
                self.assertEqual(lessons.stops(command, trigger), stopped)

    def test_a_command_of_100_kb_takes_no_time_to_speak_of(self):
        command = 'echo "a b" <<X @\\\' # y\n' * 5000 + 'ssh x "a b" python -c "c d" ' * 5000 + "x'" * 20000
        t0 = time.monotonic()
        lessons.bare(command)
        self.assertLess(time.monotonic() - t0, 1)


class WidthTest(unittest.TestCase):
    def setUp(self):
        d = tempfile.TemporaryDirectory()
        self.addCleanup(d.cleanup)
        self.tmp = d.name
        self.projects = os.path.join(d.name, 'projects')
        self.work = os.path.join(d.name, 'work')

    def chat(self, name, commands, cwd=None, age=0, tool='Bash'):
        path = os.path.join(self.projects, 'P', *name.split('/')) + '.jsonl'
        os.makedirs(os.path.dirname(path), exist_ok=True)
        ts = (datetime.datetime.now(datetime.timezone.utc) - datetime.timedelta(days=age)).strftime('%Y-%m-%dT%H:%M:%S.000Z')
        with open(path, 'a', encoding='utf-8') as f:
            for n, command in enumerate(commands):
                use = {'type': 'tool_use', 'id': '%s-%d' % (name, n), 'name': tool, 'input': {'command': command}}
                f.write(json.dumps({'type': 'assistant', 'timestamp': ts, 'cwd': cwd or self.work, 'message': {'content': [use]}}) + '\n')

    def width(self, trigger='npm publish', keys=True, **kw):
        return lessons.width(self.projects, project_keys(self.work, {}) if keys else None, trigger, **kw)

    def test_commands_and_chats_of_the_project_in_the_last_days_subagents_too(self):
        self.chat('one', ['npm publish', 'echo "do not npm publish"', 'NPM PUBLISH --tag next', 'ls'])
        self.chat('one/subagents/agent-a1', ['npm publish'], tool='PowerShell')
        self.chat('old', ['npm publish'], age=30)
        self.chat('other', ['npm publish'], cwd=os.path.join(self.tmp, 'elsewhere'))
        w = self.width()
        self.assertEqual((w['commands'], w['chats'], w['wide'], w['partial']), (3, 1, False, False))
        self.assertEqual(self.width(keys=False)['chats'], 2)

    def test_a_chat_of_the_project_is_counted_wherever_its_commands_ran(self):
        sub = os.path.join(self.work, 'sub')
        for i in range(7):
            self.chat('c%d' % i, ['ls'])  # the chat starts in the project folder, then works below it
            self.chat('c%d' % i, ['cd sub', 'npm publish'], cwd=sub)
        self.chat('c0/subagents/agent-a1', ['npm publish -s'], cwd=sub)
        self.chat('elsewhere', ['npm publish'], cwd=sub)  # started below the project: another project for the index too
        w = self.width()
        self.assertEqual((w['chats'], w['wide']), (7, True))

    def test_more_than_five_chats_is_wide_with_one_clipped_masked_example(self):
        for i in range(lessons.WIDE_CHATS):
            self.chat('c%d' % i, ['npm publish'])
        self.assertFalse(self.width()['wide'])
        self.chat('last', ['npm publish --token=ghp_' + 'a1B2' * 9 + ' ' + 'x' * 300])
        os.utime(os.path.join(self.projects, 'P', 'last.jsonl'), (time.time() + 60,) * 2)
        w = self.width()
        self.assertTrue(w['wide'])
        self.assertNotIn('a1B2a1B2', w['example'])
        self.assertLessEqual(len(w['example']), 160)

    def test_out_of_time_says_at_least(self):
        self.chat('one', ['npm publish'])
        self.assertTrue(self.width(seconds=-1)['partial'])

    def test_cli(self):
        self.chat('one', ['npm publish'])
        args = ['--db', os.path.join(self.tmp, 'i.db'), '--projects', self.projects, 'lesson-width', '--cwd', self.work,
                '--action', 'a', '--symptom', 's', '--cause', 'c', '--trigger', 'npm publish']
        p = subprocess.run([sys.executable, CG, *args], capture_output=True, encoding='utf-8')
        self.assertEqual(json.loads(p.stdout)['commands'], 1, p.stderr)
        self.assertFalse(os.path.exists(os.path.join(self.tmp, 'i.db')))  # the count reads the transcripts alone


if __name__ == '__main__':
    unittest.main()
