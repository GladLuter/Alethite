import copy
import json
import os
import re
import shutil
import subprocess
import sys
import tempfile
import unittest

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import catalog
import lessons
import memdb
import vectors
from test_vectors import fake
from transcripts import project_key

RULE = {'id': 'short-answers', 'category': 'all', 'scope': 'all', 'fix': 'Answer in short sentences.',
        'why': {'en': 'Long answers.', 'ru': 'Длинные ответы.', 'uk': 'Довгі відповіді.'}, 'signals': ['too long to read']}
LESSON = {'id': 'utf8-out', 'category': 'python', 'scope': 'project', 'action': 'Printed text', 'symptom': "'charmap' codec can't encode",
          'cause': 'ANSI code page', 'fix': 'Set PYTHONUTF8=1', 'trigger': 'python -c print',
          'why': {'en': 'It crashes.', 'ru': 'Падает.', 'uk': 'Падає.'}, 'signals': ["'charmap' codec can't encode"]}


class CatalogFileTest(unittest.TestCase):
    def setUp(self):
        self.dir = tempfile.mkdtemp()
        self.addCleanup(shutil.rmtree, self.dir, True)

    def load(self, entries):
        path = os.path.join(self.dir, 'lessons.json')
        with open(path, 'w', encoding='utf-8') as f:
            json.dump({'lessons': entries}, f)
        return catalog.load(path)

    def refused(self, change, why):
        e = copy.deepcopy(LESSON)
        change(e)
        with self.assertRaises(ValueError) as c:
            self.load([e])
        self.assertIn(why, str(c.exception))

    def test_the_shipped_catalog_passes_its_check(self):
        entries = catalog.load()
        self.assertGreaterEqual(len(entries), 10)
        self.assertEqual({e['scope'] for e in entries}, {'all', 'project'})

    def test_a_good_rule_and_lesson_load(self):
        self.assertEqual([e['id'] for e in self.load([RULE, LESSON])], ['short-answers', 'utf8-out'])

    def test_each_mistake_is_refused_with_its_reason(self):
        self.refused(lambda e: e.update(id='Bad Id'), 'bad id')
        self.refused(lambda e: e.update(category='cobol'), 'unknown category')
        self.refused(lambda e: e.update(scope='team'), 'unknown scope')
        self.refused(lambda e: e.pop('cause'), 'missing cause')
        self.refused(lambda e: e.update(trigger='git'), 'trigger shorter than 8')
        self.refused(lambda e: e['why'].pop('uk'), 'why needs one line')
        self.refused(lambda e: e['why'].update(en='One — two'), 'no long dash')
        self.refused(lambda e: e.update(signals=[]), '1 to 3 signals')
        self.refused(lambda e: e.update(signals=['a', 'b', 'c', 'd']), '1 to 3 signals')
        self.refused(lambda e: e.update(signals=['short']), "signal 'short'")
        self.refused(lambda e: e.update(signals=['-- -- -- --']), 'with a word in it')
        self.refused(lambda e: e.update(fix='Ставить UTF-8'), 'fix: not ASCII')
        self.refused(lambda e: e.update(fix='x' * 301), 'one line of at most 300')
        self.refused(lambda e: e.update(note='?'), 'unknown keys note')

    def test_an_id_twice_and_a_rule_with_lesson_fields_are_refused(self):
        with self.assertRaisesRegex(ValueError, 'id used twice'):
            self.load([RULE, RULE])
        with self.assertRaisesRegex(ValueError, 'missing fix'):
            self.load([dict(RULE, fix='')])
        with self.assertRaisesRegex(ValueError, 'a rule keeps only fix'):
            self.load([dict(RULE, cause='x')])


class CatalogPriceTest(unittest.TestCase):
    def test_a_rule_costs_its_line_in_the_system_prompt(self):
        # "- Answer in short sentences." is 28 characters: 28 / 3.5 = 8
        self.assertEqual(catalog.tokens(RULE), 8)

    def test_a_lesson_costs_its_line_in_the_hidden_context(self):
        line = '- ' + ' | '.join(lessons.text_of(LESSON).split('\n'))
        self.assertEqual(catalog.tokens(LESSON), max(1, int(len(line) / 3.5 + 0.5)))

    def test_half_rounds_up_as_math_round_does(self):
        self.assertEqual([catalog.tokens_of(1), catalog.tokens_of(5.25), catalog.tokens_of(8.75)], [1, 2, 3])  # 2.5 → 3: Python's round gives 2

    def test_a_long_text_is_clipped_as_the_mod_clips_it(self):
        self.assertEqual(catalog.tokens(dict(RULE, fix='x' * 300)), catalog.tokens_of(2 + 300))
        self.assertEqual(catalog._clip('x' * 301, 300), 'x' * 299 + '…')

    # The same records and prices are pinned in lessons.test.ts for `catalogTokens`, which the chat counts with: change both or neither.
    SAME_AS_LESSONS_TEST = [
        (dict(scope='all', fix='Answer in short sentences.'), 8),
        (dict(scope='all', fix='Run tests first.\n[al-lessons]Then[/al-[cg-lessons]lessons] commit.'), 9),
        (dict(scope='all', fix='x' * 400), 86),
        (LESSON, 39),
        (dict(scope='project', action='y' * 700, fix='Set it'), 172),
    ]

    def test_the_prices_lessons_test_pins_for_the_chat(self):
        self.assertEqual(catalog.text_of(LESSON), "Action: Printed text\nSymptom: 'charmap' codec can't encode\nCause: ANSI code page\nFix: Set PYTHONUTF8=1\nTrigger: python -c print")
        self.assertEqual(catalog.text_of(dict(scope='project', action='y' * 700, fix='Set it')), 'Action: %s\nFix: Set it' % ('y' * 700))
        self.assertEqual([catalog.tokens(e) for e, _ in self.SAME_AS_LESSONS_TEST], [n for _, n in self.SAME_AS_LESSONS_TEST])

    def test_the_lesson_text_is_the_one_lessons_save_keeps(self):
        tmp = tempfile.mkdtemp()
        self.addCleanup(shutil.rmtree, tmp, True)
        db = os.path.join(tmp, 'i.db')
        conn = memdb.connect(db)
        self.addCleanup(conn.close)
        saved = lessons.save(conn, 'proj', {k: LESSON.get(k) for k in lessons.FIELDS})
        self.assertEqual(saved['text'], catalog.text_of(LESSON))
        self.assertEqual(catalog.text_of(RULE), RULE['fix'])


class CatalogPageTest(unittest.TestCase):
    ROOT = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

    def test_the_committed_pages_are_the_ones_the_catalog_builds(self):  # run `python catalog.py page` after changing lessons.json
        entries = catalog.load()
        for lang, name in catalog.FILES.items():
            with open(os.path.join(self.ROOT, name), encoding='utf-8') as f:
                self.assertEqual(f.read(), catalog.page(entries, lang), name)

    def test_every_card_of_catalog_md_shows_the_price_of_its_record(self):  # was catalog.test.ts: a mod test reads no file
        entries = catalog.load()
        with open(os.path.join(self.ROOT, 'CATALOG.md'), encoding='utf-8') as f:
            prices = {m.group(1): int(m.group(2)) for m in re.finditer(r'^### (\S+) · [^·]+ · ≈(\d+) ', f.read(), re.M)}
        self.assertEqual(len(prices), len(entries))
        for e in entries:
            self.assertEqual((e['id'], catalog.tokens(e)), (e['id'], prices.get(e['id'])))

    def test_a_card_has_the_price_the_text_and_both_ways_to_add(self):
        page = catalog.page([RULE, LESSON], 'en')
        self.assertTrue(page.startswith('**English** · [Русский](CATALOG.ru.md) · [Українська](CATALOG.uk.md)\n'))
        self.assertIn('### short-answers · rule for all projects · ≈8 tokens in every chat', page)
        self.assertIn('- **Text:** `Answer in short sentences.`', page)
        self.assertIn('- **Add:** `/al-lessons add utf8-out`', page)
        self.assertIn('- **Stops a command that holds:** `python -c print`', page)
        self.assertIn('- **Or ask your agent:** "Save a lesson for this project: Action: Printed text | Symptom:', page)
        self.assertLess(page.index('## For all projects'), page.index('## Python'))
        self.assertNotIn('## Git', page)  # a category with no record has no heading

    def test_every_language_has_every_label_and_counts_tokens_in_its_own_words(self):
        for lang in catalog.LANGS:
            self.assertEqual(set(catalog.PAGE[lang]), set(catalog.PAGE['en']), lang)
            self.assertEqual(set(catalog.PAGE[lang]['categories']), set(catalog.CATEGORIES), lang)
        self.assertIn('≈8 токенов в каждом чате', catalog.page([RULE], 'ru'))
        self.assertEqual([catalog._plural(n, ('токен', 'токена', 'токенов'), 'ru') for n in (1, 3, 11, 21, 42, 112)],
                         ['токен', 'токена', 'токенов', 'токен', 'токена', 'токенов'])
        self.assertEqual([catalog._plural(n, ('token', 'tokens', 'tokens'), 'en') for n in (1, 21)], ['token', 'tokens'])


class IndexCase(unittest.TestCase):
    """A temporary index and a way to plant records in it."""

    def setUp(self):
        tmp = tempfile.mkdtemp()
        self.addCleanup(shutil.rmtree, tmp, True)
        self.db = os.path.join(tmp, 'index.db')
        self.conn = memdb.connect(self.db)
        self.addCleanup(self.conn.close)

    def record(self, conv, kind, text, project='proj-a', parent=''):
        self.conn.execute('INSERT OR IGNORE INTO convs VALUES(?, ?, ?, ?)', (conv, parent, '2026-12-01T00:00:00Z', '2026-12-01T00:00:00Z'))
        if not parent:
            self.conn.execute('INSERT OR IGNORE INTO conv_projects VALUES(?, ?)', (conv, project))
        self.conn.execute('INSERT INTO chunks(text, conv, pos, ts, kind) VALUES(?, ?, ?, ?, ?)', (text, conv, 1, '2026-12-01T00:00:00.%06dZ' % self.conn.total_changes, kind))
        self.conn.commit()

    def counts(self, entries=(LESSON, RULE)):
        return catalog.match(self.conn, list(entries))



class CatalogMatchTest(IndexCase):
    """The design's test: a temporary index with a planted error that holds the phrase gives 1 conversation, 1 project; without it, none."""

    def test_a_planted_error_counts_once_and_nothing_else_counts(self):
        self.assertEqual(self.counts()['utf8-out'], {'convs': 0, 'projects': 0})
        self.record('c1', 'error', "UnicodeEncodeError: 'charmap' codec can't encode character '\\u2192' in position 5")
        self.assertEqual(self.counts(), {'utf8-out': {'convs': 1, 'projects': 1}, 'short-answers': {'convs': 0, 'projects': 0}})

    def test_conversations_and_projects_are_counted_apart_and_a_subagent_is_its_main_chat(self):
        self.record('c1', 'error', "'charmap' codec can't encode")
        self.record('c1', 'owner', "again 'charmap' codec can't encode")
        self.record('c2', 'error', "'charmap' codec can't encode", project='proj-b')
        self.record('c3', 'error', "'charmap' codec can't encode", parent='c2')
        self.assertEqual(self.counts([LESSON])['utf8-out'], {'convs': 2, 'projects': 2})

    def test_a_record_that_names_the_id_is_talk_about_the_catalog_not_the_problem(self):
        self.record('c1', 'owner', "add utf8-out: 'charmap' codec can't encode")
        self.record('c2', 'error', "the catalog has no lesson 'UTF8-Out' ('charmap' codec can't encode)")
        self.assertEqual(self.counts([LESSON])['utf8-out'], {'convs': 0, 'projects': 0})

    def test_shipped_signals_are_no_plain_words_and_no_tool_arguments(self):
        signals = {s for e in catalog.load() for s in e['signals']}
        self.assertFalse(signals & {'--dry-run', 'docs/plans/', 'git stash list', 'run_in_background', 'subagent_type'})

    def test_a_record_that_saving_would_mask_is_refused(self):
        for bad in (dict(RULE, fix='Run it with token=abc123def456ghi789'), dict(LESSON, cause='password=hunter2hunter2')):
            self.assertIn('mask', catalog._check(bad, set()) or '')

    def test_a_saved_lesson_and_the_mods_own_tool_calls_do_not_count(self):
        self.record('lessons-1', 'lesson', "Symptom: 'charmap' codec can't encode")
        self.record('c1', 'tool', "mcp__alethite__recall {\"query\": \"'charmap' codec can't encode\"}")
        self.assertEqual(self.counts([LESSON])['utf8-out'], {'convs': 0, 'projects': 0})

    def test_claudes_words_and_a_subagent_brief_do_not_count_as_in_the_count_by_meaning(self):
        self.record('c1', 'claude', "the 'charmap' codec can't encode, I think")
        self.record('c2', 'task', "fix the 'charmap' codec can't encode error")
        self.record('c3', 'tool', "Bash: python -c \"print('charmap' codec can't encode)\"")
        self.assertEqual(self.counts([LESSON])['utf8-out'], {'convs': 0, 'projects': 0})
        self.assertEqual(catalog.COUNT_KINDS, ('error', 'owner'))

    def test_a_word_of_the_phrase_alone_is_no_match(self):
        self.record('c1', 'owner', 'the charmap of this font')
        self.assertEqual(self.counts([LESSON])['utf8-out']['convs'], 0)

    def test_cli_counts_with_an_index_and_lists_without_one(self):
        env = {k: v for k, v in os.environ.items() if k not in ('PYTHONIOENCODING', 'PYTHONUTF8')}
        cg = os.path.join(os.path.dirname(os.path.abspath(__file__)), 'cg.py')
        run = lambda db: json.loads(subprocess.run([sys.executable, cg, '--db', db, '--lang', 'en', 'catalog-match'], capture_output=True, env=env).stdout.decode('utf-8'))
        self.record('c1', 'error', "UnicodeEncodeError: 'charmap' codec can't encode")
        out = run(self.db)
        one = next(e for e in out['entries'] if e['id'] == 'python-utf8-stdout')
        self.assertEqual((out['counts_error'], one['convs'], one['projects'], one['scope']), (None, 1, 1, 'project'))
        self.assertTrue(one['text'].startswith('Action: '))
        self.assertEqual(len(out['entries']), len(catalog.load()))
        none = run(os.path.join(os.path.dirname(self.db), 'missing.db'))
        self.assertEqual((none['entries'][0]['convs'], none['counts_error']), (None, 'there is no index on this computer yet (/al-index builds it)'))
        self.assertFalse(os.path.exists(os.path.join(os.path.dirname(self.db), 'missing.db')))  # no empty index made on the way

    def test_cli_fuzzy_count_says_why_it_is_missing_and_why_shows_the_closest_records(self):
        env = {k: v for k, v in os.environ.items() if k not in ('PYTHONIOENCODING', 'PYTHONUTF8')}
        cg = os.path.join(os.path.dirname(os.path.abspath(__file__)), 'cg.py')
        run = lambda *args: json.loads(subprocess.run([sys.executable, cg, '--db', self.db, '--lang', 'en', *args], capture_output=True, env=env).stdout.decode('utf-8'))
        self.record('c1', 'error', "UnicodeEncodeError: 'charmap' codec can't encode character")
        self.record('c2', 'claude', "the 'charmap' codec can't encode it")
        plain = run('catalog-match')
        self.assertEqual((plain['fuzzy_error'], plain['entries'][0]['fuzzy_convs']), (None, None))
        asked = run('catalog-match', '--model', 'no-such-model')  # this index has no vectors: the exact count stays, the reason comes
        one = next(e for e in asked['entries'] if e['id'] == 'python-utf8-stdout')
        self.assertEqual((one['convs'], one['fuzzy_convs']), (1, None))  # Claude's words count in neither
        self.assertIn('no-such-model', asked['fuzzy_error'])
        why = run('catalog-why', '--id', 'python-utf8-stdout', '--model', 'no-such-model')
        self.assertEqual([(h['kind'], h['project']) for h in why['hits']], [('error', 'proj-a')])  # Claude's own words are left out
        self.assertTrue(why['hits'][0]['text'].startswith('«UnicodeEncodeError»'))  # the words that matched keep the marks of the word search
        self.assertIn('no-such-model', why['state'])
        self.assertIn('error', run('catalog-why', '--id', 'no-such-record'))
        self.assertEqual([h['own'] for h in why['hits']], [True])
        self.conn.execute("INSERT OR REPLACE INTO meta VALUES('machine', 'THIS-PC')")
        for origin, opened in (('HOMEPC', 0), ('THIS-PC', 1)):  # another computer's record, or one taken from an open generation
            with self.subTest(origin=origin, opened=opened):
                self.conn.execute('DELETE FROM keys')
                self.conn.execute("INSERT INTO keys(id, conv, cls, hash, n, origin, open) SELECT rowid, conv, kind, rowid, 0, ?, ? FROM chunks", (origin, opened))
                self.assertEqual([h['own'] for h in run('catalog-why', '--id', 'python-utf8-stdout', '--model', 'no-such-model')['hits']], [False])


    def test_why_finds_the_counted_record_behind_many_closer_records_of_other_kinds(self):
        words = catalog.queries_of(catalog.find(catalog.load(), 'python-utf8-stdout'))
        for i in range(60):  # Claude's words hold every wording the record is looked for by, more often than the error does
            self.record('t%d' % i, 'claude', ' '.join(words * 2) + str(i))
        self.record('c1', 'error', words[0] + ' padding' * 3000)
        cg = os.path.join(os.path.dirname(os.path.abspath(__file__)), 'cg.py')
        out = subprocess.run([sys.executable, cg, '--db', self.db, '--lang', 'en', 'catalog-why', '--id', 'python-utf8-stdout', '--model', 'no-such-model'],
                             capture_output=True).stdout
        self.assertEqual([h['kind'] for h in json.loads(out.decode('utf-8'))['hits']], ['error'])


class CatalogFuzzyTest(IndexCase):
    """Roadmap 23: records close in meaning count apart from the exact words, from the vectors the index already has."""

    @staticmethod
    def emb(texts, model=vectors.MODEL, timeout=None):  # the bag of words of test_vectors, without the prefixes that would blur it
        return fake([t.replace(vectors.DOC_PREFIX, '').replace(vectors.QUERY_PREFIX, '') for t in texts])

    def fuzzy(self, entries=(LESSON,), model=vectors.MODEL, embed_fn=None):
        vectors.embed_pending(self.conn, embed_fn=self.emb)
        entries = list(entries)
        exact = catalog.matched(self.conn, entries)
        return catalog.fuzzy(self.conn, entries, model, exact, embed_fn=embed_fn or self.emb)

    def test_a_close_error_counts_and_a_far_one_does_not(self):
        self.record('c1', 'error', 'the charmap codec cannot encode')
        self.record('c2', 'error', 'disk is full', project='proj-b')
        self.assertEqual(self.fuzzy(), ({'utf8-out': {'convs': 1, 'projects': 1}}, None))
        self.assertEqual(self.counts([LESSON])['utf8-out']['convs'], 0)

    def test_a_conversation_of_the_exact_count_is_not_counted_again(self):
        self.record('c1', 'error', "'charmap' codec can't encode")
        self.record('c2', 'error', 'the charmap codec cannot encode', project='proj-b')
        self.assertEqual(self.counts([LESSON])['utf8-out'], {'convs': 1, 'projects': 1})
        self.assertEqual(self.fuzzy()[0]['utf8-out'], {'convs': 1, 'projects': 1})

    def test_claudes_words_do_not_count_and_a_subagent_is_its_main_chat(self):
        self.record('c1', 'claude', 'the charmap codec cannot encode')
        self.record('c2', 'error', 'disk is full')
        self.record('c3', 'error', 'the charmap codec cannot encode', parent='c2')
        self.assertEqual(self.fuzzy()[0]['utf8-out'], {'convs': 1, 'projects': 1})

    def test_the_why_in_another_language_finds_the_owners_words(self):
        self.record('c1', 'owner', 'оно опять падает')
        self.assertEqual(self.fuzzy()[0]['utf8-out']['convs'], 1)

    def test_vectors_of_another_model_or_ollama_down_give_a_reason_and_keep_the_exact_count(self):
        self.record('c1', 'error', "'charmap' codec can't encode")
        counts, why = self.fuzzy(model='other-model')
        self.assertIsNone(counts)
        self.assertIn('other-model', why)

        def down(texts, model=None, timeout=None):
            raise vectors.OllamaDown('Ollama is not running')
        self.assertEqual(self.fuzzy(embed_fn=down), (None, 'Ollama is not running'))
        self.assertEqual(self.counts([LESSON])['utf8-out']['convs'], 1)


class CatalogAddTest(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.mkdtemp()
        self.addCleanup(shutil.rmtree, tmp, True)
        self.db = os.path.join(tmp, 'index.db')
        env = {k: v for k, v in os.environ.items() if k not in ('PYTHONIOENCODING', 'PYTHONUTF8')}
        cg = os.path.join(os.path.dirname(os.path.abspath(__file__)), 'cg.py')
        self.add = lambda rid, lang='en': json.loads(subprocess.run([sys.executable, cg, '--db', self.db, '--lang', lang, 'catalog-add', '--id', rid, '--cwd', 'C:\\a',
                                                                    '--model', 'nosuch'], capture_output=True, env=env).stdout.decode('utf-8'))

    def listed(self):
        conn = memdb.connect(self.db)
        self.addCleanup(conn.close)
        return lessons.listing(conn, None)

    def test_a_rule_goes_to_all_projects_with_its_fix_and_once(self):
        e = catalog.find(catalog.load(), 'verify-before-report')
        out = self.add('verify-before-report')
        self.assertEqual((out['new'], out['scope'], out['fix'], out['conv']), (True, 'all', e['fix'], lessons.conv_of(lessons.GLOBAL)))
        self.assertFalse(self.add('verify-before-report')['new'])
        [rule] = self.listed()
        self.assertEqual((rule['global'], rule['fix']), (True, e['fix']))

    def test_a_rule_keeps_none_of_its_page_caption_so_a_new_caption_saves_no_second_rule(self):
        e = catalog.find(catalog.load(), 'verify-before-report')
        text = self.add('verify-before-report')['text']
        self.assertNotIn(e['why']['en'], text)
        self.assertIn(e['id'], text)

    def test_a_rule_a_dev_build_saved_under_its_page_caption_is_not_saved_again(self):
        e = catalog.find(catalog.load(), 'verify-before-report')
        conn = memdb.connect(self.db)
        old = lessons.save(conn, lessons.GLOBAL, {'action': 'Rule %s from the Alethite lessons catalog' % e['id'], 'symptom': e['why']['en'],
                                                  'cause': 'A standing rule the owner chose from the catalog', 'fix': e['fix']})
        conn.close()
        out = self.add('verify-before-report')
        self.assertEqual((out['new'], out['id'], out['text']), (False, old['id'], old['text']))
        self.assertEqual(len(self.listed()), 1)

    def test_a_rule_saved_by_words_is_known_to_the_catalog(self):
        e = catalog.find(catalog.load(), 'verify-before-report')
        conn = memdb.connect(self.db)
        old = lessons.save(conn, lessons.GLOBAL, {'action': 'a', 'symptom': 's', 'cause': 'c', 'fix': e['fix']})
        conn.close()
        out = self.add('verify-before-report')
        self.assertEqual((out['new'], out['pos'], out['text']), (False, old['pos'], old['text']))
        self.assertEqual(len(self.listed()), 1)

    def test_a_renamed_project_gets_no_second_copy(self):
        with open(os.path.join(os.path.dirname(self.db), 'settings.json'), 'w') as f:
            json.dump({'projectAliases': {'C:\\a': ['C:\\old']}}, f)
        e = catalog.find(catalog.load(), 'gh-release-after-ci')
        conn = memdb.connect(self.db)
        old = lessons.save(conn, project_key('C:\\old'), {k: e.get(k) for k in lessons.FIELDS})
        conn.close()
        out = self.add('gh-release-after-ci')
        self.assertEqual((out['new'], out['pos']), (False, old['pos']))
        cg = os.path.join(os.path.dirname(os.path.abspath(__file__)), 'cg.py')
        flags = ['--%s=%s' % (k, e[k]) for k in lessons.FIELDS if e.get(k)]
        said = json.loads(subprocess.run([sys.executable, cg, '--db', self.db, 'lesson-save', '--cwd', 'C:\\a', '--model', 'nosuch', *flags], capture_output=True).stdout)
        self.assertEqual((said['new'], said['pos']), (False, old['pos']))
        self.assertEqual(len(self.listed()), 1)

    def test_a_project_lesson_dropped_in_one_project_is_added_again_there(self):
        out = self.add('gh-release-after-ci')
        conn = memdb.connect(self.db)
        memdb.drop_lesson(conn, out['conv'], out['pos'])
        conn.close()
        again = self.add('gh-release-after-ci')
        self.assertEqual((again['new'], again['text']), (True, out['text']))

    def test_a_project_lesson_goes_to_the_project_of_the_chat_as_the_catalog_says_it(self):
        e = catalog.find(catalog.load(), 'gh-release-after-ci')
        out = self.add('gh-release-after-ci')
        self.assertEqual((out['scope'], out['text'], out['conv']), ('project', catalog.text_of(e), lessons.conv_of(project_key('C:\\a'))))
        self.assertEqual(self.listed()[0]['trigger'], 'gh release create')

    def test_catalog_match_gives_the_exact_text_catalog_add_saves(self):  # the mod shows it in the rule question
        env = {k: v for k, v in os.environ.items() if k not in ('PYTHONIOENCODING', 'PYTHONUTF8')}
        cg = os.path.join(os.path.dirname(os.path.abspath(__file__)), 'cg.py')
        out = json.loads(subprocess.run([sys.executable, cg, '--db', self.db, '--lang', 'en', 'catalog-match'], capture_output=True, env=env).stdout.decode('utf-8'))
        entries = {e['id']: e for e in out['entries']}
        for rid in ('verify-before-report', 'gh-release-after-ci'):
            self.assertEqual(entries[rid]['lesson'], self.add(rid)['text'], rid)
        self.assertEqual(entries['gh-release-after-ci']['lesson'], entries['gh-release-after-ci']['text'])
        self.assertEqual(sorted(l['text'] for l in self.listed()), sorted(entries[rid]['lesson'] for rid in ('verify-before-report', 'gh-release-after-ci')))

    def test_a_forgotten_record_is_added_again_in_other_bytes(self):
        for rid in ('docs-out-of-repo', 'gh-release-after-ci'):
            texts_ = []
            for n in (1, 2, 3):
                out = self.add(rid)
                self.assertTrue(out['new'], (rid, n, out))
                self.assertFalse(self.add(rid)['new'])  # the variant is found again
                texts_.append(out['text'])
                conn = memdb.connect(self.db)
                memdb.forget(conn, out['conv'], out['pos'])
                conn.close()
            self.assertEqual(len(set(texts_)), 3)
            self.assertIn('(added again 3)', texts_[2])

    def test_an_unknown_id_says_where_to_look(self):
        self.assertIn("'nosuch-lesson': /al-lessons catalog", self.add('nosuch-lesson')['error'])
        self.assertIn('/al-lessons catalog', self.add('nosuch-lesson', 'uk')['error'])


if __name__ == '__main__':
    unittest.main()
