import contextlib
import datetime
import json
import os
import secrets
import shutil
import subprocess
import sqlite3
import tempfile
import unittest
from types import SimpleNamespace
from unittest import mock
import crypto
import dialogs
import encrypt
import indexdir
import job as jobs
import lessons
import memdb
import suggest
import sync as cgsync
import texts
from indexdir import MARK, MIN_FREE, Where, absorb, merge_back, resolve
from test_encrypt import FakeUI
from test_memdb import claude_line, owner_line
from test_sync import SHARE, Computer, sealing
from test_texts import use_lang
from test_vectors import fake
from texts import t
from vectors import DIMS, MODEL, embed_pending, pack

GB = 2 ** 30


class ResolveTest(unittest.TestCase):
    def setUp(self):
        use_lang(self, 'ru')
        d = tempfile.TemporaryDirectory()
        self.addCleanup(d.cleanup)
        self.home = os.path.join(d.name, 'home')  # the mod's folder: the settings, and the C: index
        self.far = os.path.join(d.name, 'far')  # what indexDir names
        os.makedirs(self.home)
        self.db = os.path.join(self.home, 'index.db')
        self.far_db = os.path.join(self.far, 'index.db')
        self.mark = os.path.join(self.home, MARK)
        self.asked = []

    def free(self, gb=10):
        def free(path):
            self.asked.append(path)
            return int(gb * GB)
        return free

    def settings(self, raw=None, **fields):
        with open(os.path.join(self.home, 'settings.json'), 'w', encoding='utf-8-sig') as f:  # a BOM, as PowerShell writes it
            f.write(raw if raw is not None else json.dumps(fields))

    def touch(self, path, text=''):
        os.makedirs(os.path.dirname(path), exist_ok=True)
        with open(path, 'w', encoding='utf-8') as f:
            f.write(text)

    def where(self, gb=10):
        return resolve(self.home, self.free(gb))

    def test_no_settings_or_no_indexdir_is_the_standard_folder(self):
        for fields in (None, {}, {'language': 'ru'}, {'indexDir': None}):
            if fields is not None:
                self.settings(**fields)
            self.assertEqual(self.where(), Where(self.db, None, False, None))
        self.assertEqual(os.listdir(self.home), ['settings.json'])  # not even the index is made: that is memdb's
        self.assertEqual(self.asked, [])

    def test_indexdir_that_is_the_standard_folder_in_any_spelling(self):
        for spelling in (self.home.upper(), self.home.replace('\\', '/') + '/', os.path.join(self.home, '..', 'home'), self.home + os.sep):
            self.settings(indexDir=spelling)
            self.assertEqual(self.where(), Where(self.db, None, False, None), spelling)
        self.assertFalse(os.path.exists(self.mark))

    def test_an_empty_indexdir_is_not_set(self):  # a hand-emptied value means no folder: no fallback, no mark, no notice
        for value in ('', '   ', ' \t'):
            self.settings(indexDir=value)
            self.assertEqual(self.where(), Where(self.db, None, False, None), repr(value))
        self.assertEqual(os.listdir(self.home), ['settings.json'])
        self.assertEqual(self.asked, [])

    def test_a_folder_with_the_index_is_where_it_is_and_nothing_is_written(self):
        self.touch(self.far_db)
        self.settings(indexDir=self.far)
        self.assertEqual(self.where(), Where(self.far_db, self.far, False, None))
        self.assertEqual(sorted(os.listdir(self.home)), ['settings.json'])
        self.assertEqual(self.asked, [])

    def test_the_standard_index_is_to_merge_only_with_the_mark(self):
        self.touch(self.far_db)
        self.settings(indexDir=self.far)
        self.touch(self.db)  # an old copy of the move: no mark, nobody touches it
        self.assertEqual(self.where().merge_from, None)
        self.touch(self.mark, self.far)
        self.assertEqual(self.where(), Where(self.far_db, self.far, False, self.db))
        os.remove(self.db)  # a mark with no index beside it: nothing to merge
        self.assertEqual(self.where().merge_from, None)

    def test_no_folder_no_file_or_a_bad_value_is_work_on_the_standard_folder(self):
        os.makedirs(self.far)  # the folder is there and empty: the index is not
        for value, shown in ((self.far, self.far), (self.far + 'x', self.far + 'x'), ('rel\\x', 'rel\\x'), (5, '5')):
            if os.path.exists(self.mark):
                os.remove(self.mark)
            self.settings(indexDir=value)
            self.assertEqual(self.where(), Where(self.db, shown, True, None), value)
            with open(self.mark, encoding='utf-8') as f:
                self.assertEqual(f.read(), shown)
        self.assertFalse(os.path.exists(self.far + 'x'))  # nothing is made for the folder

    def test_the_mark_is_never_written_over(self):
        self.settings(indexDir=self.far)
        self.touch(self.mark, 'D:\\older')
        self.assertTrue(self.where().fallback)
        with open(self.mark, encoding='utf-8') as f:
            self.assertEqual(f.read(), 'D:\\older')

    def test_an_old_copy_on_the_standard_folder_is_used_whatever_the_free_space(self):
        self.settings(indexDir=self.far)
        self.touch(self.db)
        self.assertEqual(self.where(0), Where(self.db, self.far, True, None))
        self.assertTrue(os.path.exists(self.mark))
        self.assertEqual(self.asked, [])  # nothing new is made, so nothing is measured

    def test_a_new_index_on_the_standard_folder_needs_2_gb(self):
        self.settings(indexDir=self.far)
        self.assertEqual(MIN_FREE, 2 * GB)
        self.assertEqual(self.where(2), Where(self.db, self.far, True, None))  # exactly 2 GB is enough
        os.remove(self.mark)
        before = sorted(os.listdir(self.home))
        with self.assertRaises(ValueError) as e:
            self.where(1.54)
        self.assertEqual(str(e.exception), t('index_fallback_no_space', dir=self.far, home=self.home, free=1.5, min=2))
        self.assertIn('1.5', str(e.exception))
        self.assertEqual(sorted(os.listdir(self.home)), before)  # no mark, no new file
        self.assertFalse(os.path.exists(self.far))
        self.assertEqual(self.asked, [self.home, self.home])

    def test_settings_that_cannot_be_read_leave_the_standard_folder_when_it_has_an_index(self):
        path = os.path.join(self.home, 'settings.json')
        self.touch(self.db)
        for raw in ('{ "indexDir": ', '[1]', 'not json'):
            self.settings(raw=raw)
            self.assertEqual(self.where()[:4], Where(self.db, None, False, None)[:4], raw)
            self.assertTrue(self.where().settings_error, raw)
        os.remove(path)
        os.mkdir(path)  # a folder, not a file: OSError
        self.assertEqual(self.where()[:4], Where(self.db, None, False, None)[:4])
        self.assertTrue(self.where().settings_error)
        self.assertFalse(os.path.exists(self.mark))
        self.assertEqual(self.asked, [])

    @unittest.skipUnless(os.name == 'nt', 'only Windows refuses to open a file that is being replaced')
    def test_settings_that_are_being_replaced_are_waited_for_and_the_old_copy_is_not_taken_for_the_index(self):
        import _winapi
        self.touch(self.far_db)
        self.touch(self.db)  # the old copy, kept with No
        self.settings(indexDir=self.far)
        handle = _winapi.CreateFile(os.path.join(self.home, 'settings.json'), _winapi.GENERIC_READ, 0, 0, _winapi.OPEN_EXISTING, 0, 0)
        with mock.patch('time.sleep') as sleep:  # it stays held: after a second the home index is all there is to go by
            self.assertTrue(self.where().settings_error)
        self.assertEqual(sleep.call_count, 10)
        with mock.patch('time.sleep', side_effect=lambda s: _winapi.CloseHandle(handle)):
            self.assertEqual(self.where(), Where(self.far_db, self.far, False, None))

    def test_settings_that_cannot_be_read_and_no_index_is_an_error_that_says_which_file(self):
        self.settings(raw='{ "indexDir": ')
        with self.assertRaises(ValueError) as e:
            self.where()
        self.assertIn(os.path.join(self.home, 'settings.json'), str(e.exception))
        self.assertIn(t('settings_broken', path=os.path.join(self.home, 'settings.json')), str(e.exception))
        self.assertEqual(sorted(os.listdir(self.home)), ['settings.json'])

    def test_the_gigabytes_in_the_refusal_are_the_floor_in_force(self):
        self.settings(indexDir=self.far)
        with mock.patch('indexdir.MIN_FREE', 3 * GB), self.assertRaises(ValueError) as e:
            self.where(1)
        self.assertEqual(str(e.exception), t('index_fallback_no_space', dir=self.far, home=self.home, free=1.0, min=3))
        self.assertIn('3', str(e.exception))

    def test_defaults_are_the_home_of_the_mod_and_the_free_space_of_the_disk(self):
        self.settings(indexDir=self.far)
        with mock.patch.object(crypto, 'HOME_DIR', self.home), mock.patch('shutil.disk_usage', return_value=SimpleNamespace(free=MIN_FREE - 1)) as usage:
            with self.assertRaises(ValueError):
                resolve()
            usage.return_value = SimpleNamespace(free=MIN_FREE)
            self.assertEqual(resolve(), Where(self.db, self.far, True, None))
        usage.assert_called_with(self.home)

    def test_index_dir_setting_inside_old_folder_resolves_to_new(self):  # indexDir was written under the old name, the folder moved with the file
        old = os.path.join(os.path.dirname(self.home), 'old')  # gone, as after crypto.move_home
        inside = os.path.join(self.home, 'idx')
        self.touch(os.path.join(inside, 'index.db'))
        with mock.patch.object(crypto, 'OLD_HOME_DIR', old), mock.patch.object(crypto, 'HOME_DIR', self.home):
            self.settings(indexDir=os.path.join(old, 'idx'))
            self.assertEqual(self.where(), Where(os.path.join(inside, 'index.db'), inside, False, None))
            self.settings(indexDir=old)  # the old home itself is "no indexDir", like the new one
            self.assertEqual(self.where(), Where(self.db, None, False, None))

    def test_index_elsewhere_stays_and_settings_move(self):
        root = os.path.dirname(self.home)
        old, new = os.path.join(root, 'old'), os.path.join(root, 'new')
        self.touch(os.path.join(old, 'settings.json'), json.dumps({'indexDir': self.far}))
        self.touch(self.far_db)
        with mock.patch.object(crypto, 'OLD_HOME_DIR', old), mock.patch.object(crypto, 'HOME_DIR', new):
            self.assertEqual(crypto.move_home(), [])
            self.assertEqual(resolve(), Where(self.far_db, self.far, False, None))  # the same index, its settings now from the new home
        self.assertEqual((os.path.isfile(os.path.join(new, 'settings.json')), os.path.exists(old)), (True, False))


class StatusTest(unittest.TestCase):
    def setUp(self):
        use_lang(self, 'ru')
        self.conn = sqlite3.connect(':memory:')
        self.addCleanup(self.conn.close)
        self.conn.execute('CREATE TABLE meta(key TEXT PRIMARY KEY, value TEXT)')
        p = mock.patch.object(crypto, 'HOME_DIR', 'H')  # no such folder: the real one is not looked at
        p.start()
        self.addCleanup(p.stop)

    def old(self, name='old'):
        """A folder with an old copy of the index in it."""
        d = tempfile.TemporaryDirectory()
        self.addCleanup(d.cleanup)
        path = os.path.join(d.name, name)
        os.makedirs(path)
        open(os.path.join(path, 'index.db'), 'w').close()
        return path

    def test_an_old_copy_that_was_deleted_by_hand_is_not_named(self):
        gone, backup = self.old(), self.old()
        os.remove(os.path.join(gone, 'index.db'))
        os.rename(os.path.join(backup, 'index.db'), os.path.join(backup, 'index.before-stage2.db'))  # its backup holds the text too
        self.meta(old_copy='\n'.join((gone, backup, 'X:\\away')))
        self.assertEqual(indexdir.status(self.conn, None)['notes'], [t('index_old_copy', dir=backup), t('index_old_copy', dir='X:\\away')])  # a disk that is not connected may still hold it

    def meta(self, **kv):
        self.conn.executemany('INSERT INTO meta VALUES(?, ?)', kv.items())

    def test_nothing_to_say(self):
        quiet = {'configured': None, 'fallback': False, 'notes': []}
        self.assertEqual(indexdir.status(self.conn, None), quiet)
        self.assertEqual(indexdir.status(self.conn, Where('H\\index.db', None, False, None)), quiet)
        self.assertEqual(indexdir.status(self.conn, Where('D:\\x\\index.db', 'D:\\x', False, None)), dict(quiet, configured='D:\\x'))

    def test_work_on_the_standard_folder_and_an_old_copy_are_notes_in_this_order_and_a_failed_merge_with_no_index_to_merge_is_none(self):
        old = self.old()
        self.meta(old_copy=old, merge_error='диск занят')
        out = indexdir.status(self.conn, Where('H\\index.db', 'D:\\x', True, None))
        self.assertEqual(out, {'configured': 'D:\\x', 'fallback': True, 'notes': [t('index_fallback', dir='D:\\x', home='H'), t('index_old_copy', dir=old)]})
        self.assertEqual(indexdir.status(self.conn, Where('D:\\x\\index.db', 'D:\\x', False, None))['notes'], [t('index_old_copy', dir=old)])  # the temporary index is gone

    def test_a_failed_merge_follows_the_old_copy_while_the_temporary_index_waits(self):
        old = self.old()
        self.meta(old_copy=old, merge_error='диск занят')
        out = indexdir.status(self.conn, Where('D:\\x\\index.db', 'D:\\x', False, 'H\\index.db'))
        self.assertEqual(out['notes'], [t('index_old_copy', dir=old), t('index_merge_failed', dir='D:\\x', home='H', e='диск занят')])
        self.assertIn('H', out['notes'][1])
        self.assertIn('диск занят', out['notes'][1])

    def test_the_last_merge_is_told_in_the_language_of_the_run_and_names_the_folders_it_had(self):
        self.meta(merge_done=json.dumps({'dir': 'D:\\x', 'home': 'H', 'n': 3}))
        for where in (None, Where('E:\\y\\index.db', 'E:\\y', False, None)):  # a later move does not change what it says
            self.assertEqual(indexdir.status(self.conn, where)['notes'], [t('index_merged', dir='D:\\x', home='H', n=3)])
        use_lang(self, 'en')
        self.assertEqual(indexdir.status(self.conn, None)['notes'], [t('index_merged', dir='D:\\x', home='H', n=3)])
        self.assertIn('(records: 3)', indexdir.status(self.conn, None)['notes'][0])

    def test_old_copy_inside_old_folder_is_found_after_move(self):  # meta.old_copy and merge_done were written under the old name
        d = tempfile.TemporaryDirectory()
        self.addCleanup(d.cleanup)
        old, new = (os.path.join(d.name, n) for n in ('old', 'new'))
        other = self.old('other')
        os.makedirs(os.path.join(new, 'idx'))
        open(os.path.join(new, 'idx', 'index.db'), 'w').close()
        self.meta(old_copy=os.path.join(old, 'idx') + '\n' + other, merge_done=json.dumps({'dir': 'D:\\x', 'home': old, 'n': 3}))
        with mock.patch.object(crypto, 'OLD_HOME_DIR', old), mock.patch.object(crypto, 'HOME_DIR', new):
            notes = indexdir.status(self.conn, None)['notes']
        self.assertEqual(notes, [t('index_old_copy', dir=os.path.join(new, 'idx')), t('index_old_copy', dir=other), t('index_merged', dir='D:\\x', home=new, n=3)])

    def test_the_notes_of_the_index_itself_show_without_a_where(self):  # a run with --db has none
        old = self.old()
        self.meta(old_copy=old, merge_error='диск занят')  # a failed merge needs both folders to be told, and a run with --db knows neither
        self.assertEqual(indexdir.status(self.conn, None)['notes'], [t('index_old_copy', dir=old)])


HOME = 'C:\\Users\\x'  # the home the project keys are made against
REAL, OTHER = (pack(fake([w])[0]) for w in ('alpha', 'omega'))  # two vectors of the length an index keeps


def texts_of(conn):
    return sorted(r[0] for r in conn.execute('SELECT text FROM chunks'))


def key_of(conn, text):
    return conn.execute('SELECT k.conv, k.cls, k.hash, k.n FROM keys k JOIN chunks c ON c.rowid = k.id WHERE c.text = ?', (text,)).fetchone()


def put(conn, conv, text, kind='owner', pos=1, n=0, vec=None, **marks):
    """A record with its key, and a vector (bytes, b'' is the empty one of a record that failed to embed) when given; `marks`: origin, pushed, vec_pushed."""
    rid = conn.execute('INSERT INTO chunks(text, conv, pos, ts, kind) VALUES(?, ?, ?, ?, ?)', (text, conv, pos, '2026-10-13T10:00:00.000Z', kind)).lastrowid
    conn.execute('INSERT INTO keys(id, conv, cls, hash, n, origin, pushed, vec_pushed) VALUES(?, ?, ?, ?, ?, ?, ?, ?)',
                 (rid, conv, memdb.cls_of(kind), memdb.text_hash(text), n, marks.get('origin'), marks.get('pushed', 0), marks.get('vec_pushed', 0)))
    if vec is not None:
        conn.execute('INSERT INTO vecs VALUES(?, 0, ?, ?)', (rid, conv, vec))
    return rid


class MergeTest(unittest.TestCase):
    """The temporary index in the standard folder (home) and the index in its folder (far), made here from synthetic transcripts."""

    def setUp(self):
        use_lang(self, 'en')
        d = tempfile.TemporaryDirectory()
        self.addCleanup(d.cleanup)
        self.addCleanup(self.close)  # first of the two to run: Windows will not remove a folder with an open file in it
        self.home, self.far, self.projects = (os.path.join(d.name, n) for n in ('home', 'far', 'projects'))
        self.src, self.db = os.path.join(self.home, 'index.db'), os.path.join(self.far, 'index.db')
        self.mark = os.path.join(self.home, MARK)
        self.where = Where(self.db, self.far, False, self.src)
        self.open = []
        os.makedirs(self.home)
        with open(self.mark, 'w', encoding='utf-8') as f:
            f.write(self.far)

    def close(self):
        for conn in self.open:
            conn.close()
        self.open.clear()

    def test_a_second_merge_that_looked_before_the_first_ended_says_nothing(self):  # two chats that start together
        self.say('S1', 'alpha')
        self.read(self.index(self.src))
        self.index(self.db)
        self.assertEqual(self.merge(), t('index_merged', n=1, dir=self.far, home=self.home))
        self.assertIsNone(self.merge())
        conn = self.index(self.db)
        self.assertEqual((memdb.meta(conn, 'merge_error'), memdb.meta(conn, 'merge_done') is not None), (None, True))

    def index(self, path, key=None):
        """The index at `path` (made when it is not there, encrypted with `key` as memdb makes it), open until `close`."""
        os.makedirs(os.path.dirname(path), exist_ok=True)
        if key:
            conn = crypto.open_db(path, key, page=crypto.INDEX_PAGE)
            conn.executescript(memdb._SCHEMA)
        else:
            conn = memdb.connect(path)
        self.open.append(conn)
        return conn

    def say(self, conv, *texts, mode='wb'):
        """The transcript of `conv`: the texts are lines, the owner's and the answer's by turns; `mode` 'ab' adds lines to it."""
        path = os.path.join(self.projects, 'P', conv + '.jsonl')
        os.makedirs(os.path.dirname(path), exist_ok=True)
        lines = [(owner_line if i % 2 == 0 else claude_line)(text) for i, text in enumerate(texts)]
        with open(path, mode) as f:
            f.write(''.join(json.dumps(o, ensure_ascii=False) + '\n' for o in lines).encode('utf-8'))

    def read(self, conn):
        return memdb.update(conn, self.projects, home=HOME)

    def embed(self, conn):
        return embed_pending(conn, MODEL, fake)

    def merge(self, key=None):
        self.close()
        return merge_back(self.where, key)

    def free(self):
        """Every lock either index has can be taken: nothing is held."""
        for path in (self.db, self.src):
            for name in indexdir.LOCKS:
                memdb.lock(path, name, 0).close()

    def two(self, key=None, other=None):
        """Both indexes read the same two lines, the temporary one also reads two more (and has vectors for all); the pair is closed."""
        self.say('S1', 'alpha one', 'beta two')
        d = self.index(self.db, key)
        self.read(d)
        self.embed(d)
        c = self.index(self.src, other)
        self.read(c)
        self.say('S1', 'gamma three', 'delta four', mode='ab')
        self.read(c)
        self.embed(c)
        self.close()

    def test_what_the_temporary_index_has_comes_over_what_it_forgot_goes_and_it_is_deleted(self):
        self.say('S1', 'alpha one', 'beta two')
        d = self.index(self.db)
        self.read(d)
        self.embed(d)
        d.execute("INSERT INTO meta VALUES('merge_error', 'the disk was busy')")  # a try before this one failed
        c = self.index(self.src)
        self.read(c)  # the standard folder began empty and read every transcript again
        self.say('S1', 'gamma three', 'delta four', mode='ab')
        self.read(c)
        lesson = lessons.save(c, 'proj', {'action': 'did a', 'symptom': 'saw b', 'cause': 'because c'})['text']
        self.embed(c)
        key = key_of(c, 'beta two')
        self.assertEqual(memdb.forget(c, key[0], c.execute('SELECT pos FROM chunks WHERE text = ?', ('beta two',)).fetchone()[0]), 1)
        line = json.dumps({'type': 'forget', 'key': list(key)}, ensure_ascii=False)
        self.assertEqual(c.execute('SELECT line FROM outbox').fetchall(), [(line,)])
        self.assertEqual(self.merge(), t('index_merged', dir=self.far, home=self.home, n=3))
        d = self.index(self.db)
        self.assertEqual(texts_of(d), sorted(['alpha one', 'gamma three', 'delta four', lesson]))
        self.assertEqual(d.execute('SELECT count(*) FROM chunks c WHERE NOT EXISTS (SELECT 1 FROM vecs v WHERE v.chunk = c.rowid AND length(v.vec) = ?)',
                                   (4 * DIMS,)).fetchone(), (0,))  # every record has its vector, the new ones from the temporary index
        self.assertEqual(d.execute('SELECT count(*) FROM vecs').fetchone(), (4,))  # and none is left of the forgotten one
        self.assertEqual(d.execute('SELECT conv, cls, hash, n FROM forgotten').fetchall(), [key])
        self.assertEqual(d.execute('SELECT line FROM outbox').fetchall(), [(line,)])  # for the other computers
        self.assertIsNone(memdb.meta(d, 'merge_error'))
        self.assertEqual([os.path.exists(p) for p in (self.src, self.src + '-journal', self.mark)], [False] * 3)
        self.free()

    def test_a_removed_chat_of_the_temporary_index_comes_over(self):
        self.two()
        c = self.index(self.src)
        d = self.index(self.db)
        d.execute("INSERT INTO removed(conv, path, at, last_usage, read_new, chains) VALUES('S8', 'P/S8.jsonl', '2026-11-10T10:00:00+00:00', 'null', 'null', '[1]')")
        d.commit()
        c.execute("INSERT INTO removed(conv, path, at, last_usage, read_new, chains) VALUES('S8', 'P/S8.jsonl', '2026-11-11T10:00:00+00:00', 'null', 'null', '[2]')")  # the newer snapshot
        c.execute("INSERT INTO removed(conv, path, at, last_usage, read_new, chains) VALUES('S9', 'P/S9.jsonl', '2026-11-11T10:00:00+00:00', 'null', 'null', '[]')")
        c.commit()
        self.merge()
        self.assertEqual(self.index(self.db).execute('SELECT conv, chains FROM removed ORDER BY conv').fetchall(), [('S8', '[2]'), ('S9', '[]')])
        self.free()

    def test_a_temporary_index_without_the_agents_column_merges(self):
        self.two()
        c = self.index(self.src)
        c.execute('DROP TABLE removed')  # made by 0.7.x: the table without `agents`
        c.execute('CREATE TABLE removed(conv TEXT PRIMARY KEY, path TEXT NOT NULL, at TEXT NOT NULL, last_usage TEXT, read_new TEXT, chains TEXT NOT NULL)')
        c.execute("INSERT INTO removed VALUES('S7', 'P/S7.jsonl', '2026-11-11T10:00:00+00:00', 'null', 'null', '[]')")
        c.commit()
        self.merge()
        d = self.index(self.db)
        self.assertIsNone(memdb.meta(d, 'merge_error'))
        self.assertEqual(d.execute('SELECT conv, agents FROM removed').fetchall(), [('S7', None)])
        self.free()

    def test_a_temporary_index_without_agents_keeps_the_agents_main_holds(self):
        self.two()
        d = self.index(self.db)
        d.execute("INSERT INTO removed(conv, path, at, last_usage, read_new, chains, agents) VALUES('S7', 'P/S7.jsonl', '2026-11-10T10:00:00+00:00', 'null', 'null', '[]', '{\"r\": 1}')")
        d.commit()
        c = self.index(self.src)
        c.execute('DROP TABLE removed')
        c.execute('CREATE TABLE removed(conv TEXT PRIMARY KEY, path TEXT NOT NULL, at TEXT NOT NULL, last_usage TEXT, read_new TEXT, chains TEXT NOT NULL)')
        c.execute("INSERT INTO removed VALUES('S7', 'P/S7.jsonl', '2026-11-11T10:00:00+00:00', 'null', 'null', '[]')")
        c.commit()
        self.merge()
        self.assertEqual(self.index(self.db).execute('SELECT at, agents FROM removed').fetchall(), [('2026-11-11T10:00:00+00:00', '{"r": 1}')])
        self.free()

    def test_a_temporary_index_without_the_removed_table_merges(self):
        self.two()
        c = self.index(self.src)
        c.execute('DROP TABLE removed')  # made by a version of before 0.7.0
        c.commit()
        self.merge()
        self.assertIsNone(memdb.meta(self.index(self.db), 'merge_error'))
        self.free()

    def test_a_record_forgotten_here_after_the_copy_was_taken_does_not_come_back(self):
        self.say('S1', 'alpha one', 'beta two')
        d, c = self.index(self.db), self.index(self.src)
        for conn in (d, c):
            self.read(conn)
            self.embed(conn)
        key = key_of(d, 'beta two')
        self.assertEqual(memdb.forget(d, key[0], d.execute('SELECT pos FROM chunks WHERE text = ?', ('beta two',)).fetchone()[0]), 1)
        line = d.execute('SELECT line FROM outbox').fetchone()
        self.assertEqual(self.merge(), t('index_merged', dir=self.far, home=self.home, n=0))
        d = self.index(self.db)
        self.assertEqual(texts_of(d), ['alpha one'])
        self.assertEqual(d.execute('SELECT chunk FROM vecs').fetchall(), [(d.execute('SELECT rowid FROM chunks').fetchone()[0],)])
        self.assertEqual(d.execute('SELECT conv, cls, hash, n FROM forgotten').fetchall(), [key])
        self.assertEqual(d.execute('SELECT line FROM outbox').fetchall(), [line])  # its own line, once
        self.assertFalse(os.path.exists(self.src))

    def test_a_merge_is_kept_for_health_until_the_next_result_which_takes_it_away(self):  # the background job tells nobody
        self.two()
        self.assertEqual(self.merge(), t('index_merged', dir=self.far, home=self.home, n=2))
        d = self.index(self.db)
        done = Where(self.db, self.far, False, None)
        self.assertEqual(indexdir.status(d, done)['notes'], [t('index_merged', dir=self.far, home=self.home, n=2)])
        self.index(self.src)  # the folder went away again, and there is a temporary index to merge
        self.close()
        with mock.patch.object(indexdir, 'absorb', side_effect=OSError('the disk is gone')):  # the next try fails
            merge_back(self.where, None)
        d = self.index(self.db)
        self.assertEqual((memdb.meta(d, 'merge_done'), memdb.meta(d, 'merge_error') is None), (None, False))
        self.assertEqual(len(indexdir.status(d, self.where)['notes']), 1)  # the failure, not the merge before it

    def test_a_lock_that_is_taken_leaves_everything_as_it_was_and_none_is_kept(self):
        self.two()
        before = {}
        for p in (self.db, self.src):
            with open(p, 'rb') as f:
                before[p] = f.read()
        for path, name in ((self.src, 'embed'), (self.db, 'sync'), (self.db, 'maintain'), (self.src, 'sync')):
            held = memdb.lock(path, name, 0)
            self.assertIsNone(merge_back(self.where, None), (path, name))
            held.close()
            self.free()  # the ones the refused try took before it met the busy one are given back
        for p, data in before.items():
            with open(p, 'rb') as f:
                self.assertEqual(f.read(), data)
        self.assertTrue(os.path.exists(self.mark))
        self.assertEqual(self.merge(), t('index_merged', dir=self.far, home=self.home, n=2))  # and once nothing is taken it goes through

    def test_a_changed_stamp_keeps_the_temporary_index_and_the_next_run_merges_nothing_and_deletes_it(self):
        self.two()
        with mock.patch.object(encrypt, '_stamp', side_effect=[b'before', b'after']):  # a run that began earlier wrote to it meanwhile
            self.assertIsNone(merge_back(self.where, None))
        self.assertTrue(os.path.exists(self.src) and os.path.exists(self.mark))
        self.assertEqual(texts_of(self.index(self.db)), ['alpha one', 'beta two', 'delta four', 'gamma three'])  # what was there is merged already
        self.assertEqual(self.merge(), t('index_merged', dir=self.far, home=self.home, n=0))
        self.assertEqual([os.path.exists(p) for p in (self.src, self.mark)], [False, False])

    def test_a_lesson_saved_on_the_temporary_index_at_the_end_of_the_merge_is_not_deleted_with_it(self):
        self.two()
        real = indexdir._set_old

        def late(*a):
            real(*a)
            with contextlib.closing(memdb.connect(self.src)) as conn:
                put(conn, 'S1', 'late lesson', kind='lesson', pos=9)

        with mock.patch.object(indexdir, '_set_old', late):
            self.assertIsNone(merge_back(self.where, None))
        self.assertTrue(os.path.exists(self.src) and os.path.exists(self.mark))
        self.assertEqual(self.merge(), t('index_merged', dir=self.far, home=self.home, n=1))  # the next run takes it
        self.assertIn('late lesson', texts_of(self.index(self.db)))
        self.assertFalse(os.path.exists(self.src))

    def test_a_suggestion_turned_down_on_the_temporary_index_stays_turned_down(self):
        self.two()
        keys = ['%016x' % i for i in range(3)]
        for path, had in ((self.db, keys[:2]), (self.src, keys[1:])):
            for k in had:
                suggest.dismiss(self.index(path), k)
        self.assertEqual(self.merge(), t('index_merged', dir=self.far, home=self.home, n=2))
        self.assertEqual(suggest.dismissed(self.index(self.db)), keys)

    def test_the_read_marks_of_the_transcripts_come_over_so_the_next_update_adds_no_twin(self):
        self.two()
        self.assertEqual(self.merge(), t('index_merged', dir=self.far, home=self.home, n=2))
        d = self.index(self.db)
        self.say('S1', 'epsilon five', mode='ab')
        self.assertEqual(self.read(d)['rows'], 1)  # gamma and delta are not read again as new
        self.assertEqual(texts_of(d), ['alpha one', 'beta two', 'delta four', 'epsilon five', 'gamma three'])

    def test_the_handoffs_written_beside_the_temporary_index_go_to_the_folder_that_stays(self):
        self.two()
        old, new = (os.path.join(p, 'handoffs') for p in (self.home, self.far))
        os.makedirs(old)
        os.makedirs(new)
        for folder, name, text in ((old, 'S1.md', 'new'), (old, 'S1.sent', 'at'), (old, 'S2.md', 'taken'), (new, 'S2.md', 'kept'), (new, 'S3.md', 'there')):
            with open(os.path.join(folder, name), 'w') as f:
                f.write(text)
        self.assertEqual(self.merge(), t('index_merged', dir=self.far, home=self.home, n=2))
        self.assertEqual(sorted(os.listdir(new)), ['S1.md', 'S1.sent', 'S2.md', 'S3.md'])  # the mark that a handoff went through comes along
        for name, text in (('S1.md', 'new'), ('S2.md', 'kept')):  # what D: has is not written over
            with open(os.path.join(new, name)) as f:
                self.assertEqual(f.read(), text)
        self.assertEqual(os.listdir(old), ['S2.md'])

    def test_merge_back_efs(self):  # both indexes are plain SQLite in folders under EFS: the records come over, the handoffs stay encrypted
        for folder in (self.home, self.far):
            os.makedirs(folder, exist_ok=True)
            crypto.efs_encrypt(folder)
        self.two()
        old = os.path.join(self.home, 'handoffs')
        os.makedirs(old)
        with open(os.path.join(old, 'S1.md'), 'w') as f:
            f.write('handoff')
        self.assertTrue(crypto.efs_on(self.src) and crypto.efs_on(os.path.join(old, 'S1.md')))
        self.assertEqual(self.merge(), t('index_merged', dir=self.far, home=self.home, n=2))
        d = self.index(self.db)
        self.assertEqual(texts_of(d), ['alpha one', 'beta two', 'delta four', 'gamma three'])
        moved = os.path.join(self.far, 'handoffs', 'S1.md')
        self.assertEqual([crypto.efs_on(p) for p in (self.db, moved)], [True, True])
        self.assertEqual([os.path.exists(p) for p in (self.src, self.mark)], [False, False])
        self.free()

    def test_the_lock_files_of_the_temporary_index_go_with_it_and_those_of_the_index_stay(self):
        self.two()
        self.assertEqual(self.merge(), t('index_merged', dir=self.far, home=self.home, n=2))
        self.assertEqual(sorted(os.listdir(self.home)), [])
        self.assertEqual(sorted(n for n in os.listdir(self.far) if n.endswith('.lock')), sorted('index.db.%s.lock' % n for n in indexdir.LOCKS))

    def check_pair(self, db_key, src_key):
        self.two(db_key, src_key)
        self.assertEqual(self.merge(db_key or src_key), t('index_merged', dir=self.far, home=self.home, n=2))
        d = self.index(self.db, db_key)
        self.assertEqual(texts_of(d), ['alpha one', 'beta two', 'delta four', 'gamma three'])
        self.assertEqual(d.execute('SELECT count(*) FROM vecs WHERE length(vec) = ?', (4 * DIMS,)).fetchone(), (4,))
        self.assertEqual(crypto.is_encrypted(self.db), bool(db_key))
        self.assertFalse(os.path.exists(self.src))

    def test_an_encrypted_pair_merges_with_its_key_and_its_16_kb_pages(self):
        key = secrets.token_bytes(32)
        self.check_pair(key, key)
        d = self.index(self.db, key)
        self.assertEqual(d.execute('PRAGMA cipher_page_size').fetchone(), ('16384',))
        with self.assertRaises(ValueError):
            crypto.open_db(self.db, key)  # the default page does not open it: the merge kept the pages it has

    def test_an_encrypted_index_takes_in_an_open_temporary_one(self):
        self.check_pair(secrets.token_bytes(32), None)

    def test_two_open_indexes_need_no_key(self):
        self.check_pair(None, None)

    def test_an_open_index_and_an_encrypted_temporary_one_is_a_failed_merge_that_changes_nothing(self):
        key = secrets.token_bytes(32)
        self.two(None, key)
        why = t('index_merge_mixed')
        self.assertEqual(self.merge(key), t('index_merge_failed', dir=self.far, home=self.home, e=why))
        d = self.index(self.db)
        self.assertEqual((memdb.meta(d, 'merge_error'), texts_of(d)), (why, ['alpha one', 'beta two']))
        self.assertTrue(all(os.path.exists(p) for p in (self.src, self.mark)))
        self.free()

    def test_an_encrypted_temporary_index_merges_into_one_that_efs_holds(self):  # `encrypt on` with EFS leaves the file open for ever: not the mix
        key = secrets.token_bytes(32)
        self.two(None, key)
        with mock.patch.object(crypto, 'efs_on', lambda path: path == self.db):
            self.assertEqual(self.merge(key), t('index_merged', dir=self.far, home=self.home, n=2))
        d = self.index(self.db)
        self.assertEqual(texts_of(d), ['alpha one', 'beta two', 'delta four', 'gamma three'])
        self.assertFalse(crypto.is_encrypted(self.db) or os.path.exists(self.src))

    def test_the_failed_merge_text_names_both_folders_and_the_reason_in_every_language(self):
        for lang in texts.TABLES:
            with mock.patch.object(texts, 'lang', lang):
                text = t('index_merge_failed', dir='THE-DIR', home='THE-HOME', e='THE-WHY')
            self.assertTrue(all(word in text for word in ('THE-DIR', 'THE-HOME', 'THE-WHY')), lang)

    def test_an_error_is_told_and_kept_in_the_index_and_goes_when_a_try_succeeds(self):
        self.two()
        with mock.patch.object(indexdir, 'absorb', side_effect=OSError('the disk is gone')):
            self.assertEqual(merge_back(self.where, None), t('index_merge_failed', dir=self.far, home=self.home, e='the disk is gone'))
        self.assertEqual(memdb.meta(self.index(self.db), 'merge_error'), 'the disk is gone')
        self.assertTrue(os.path.exists(self.src))
        self.assertEqual(self.merge(), t('index_merged', dir=self.far, home=self.home, n=2))
        self.assertIsNone(memdb.meta(self.index(self.db), 'merge_error'))

    def test_a_temporary_index_that_cannot_be_deleted_is_a_failed_merge_and_the_next_run_deletes_it(self):
        self.two()
        with mock.patch.object(encrypt, '_remove', side_effect=PermissionError('in use')):
            self.assertEqual(merge_back(self.where, None), t('index_merge_failed', dir=self.far, home=self.home, e='in use'))
        self.assertEqual(memdb.meta(self.index(self.db), 'merge_error'), 'in use')
        self.assertEqual(self.merge(), t('index_merged', dir=self.far, home=self.home, n=0))
        self.assertIsNone(memdb.meta(self.index(self.db), 'merge_error'))

    def test_a_mark_that_cannot_be_deleted_is_no_failed_merge_once_the_temporary_index_is_gone(self):  # a note that nothing would ever take away
        self.two()
        remove = os.remove

        def refuse_the_mark(path):
            if path == self.mark:
                raise PermissionError('in use')
            remove(path)

        with mock.patch('os.remove', refuse_the_mark):
            self.assertEqual(merge_back(self.where, None), t('index_merged', dir=self.far, home=self.home, n=2))
        self.assertEqual([os.path.exists(self.src), os.path.exists(self.mark)], [False, True])
        self.assertIsNone(memdb.meta(self.index(self.db), 'merge_error'))

    def test_a_missing_or_wrong_key_is_a_failed_merge_that_changes_nothing(self):
        key = secrets.token_bytes(32)
        self.two(key, key)
        for wrong, why in ((None, 'key_missing'), (secrets.token_bytes(32), 'key_wrong')):
            self.assertEqual(merge_back(self.where, wrong), t('index_merge_failed', dir=self.far, home=self.home, e=t(why)))
            self.assertTrue(all(os.path.exists(p) for p in (self.src, self.mark)))
        self.assertEqual(self.merge(key), t('index_merged', dir=self.far, home=self.home, n=2))

    def test_the_note_of_an_old_copy_goes_with_the_temporary_index_that_was_that_copy(self):  # the move left it on C: and the owner said No
        self.two()
        d = self.index(self.db)
        d.execute("INSERT INTO meta VALUES('old_copy', ?)", (self.home.upper() + '\\',))  # the same folder, written another way
        self.assertEqual(self.merge(), t('index_merged', dir=self.far, home=self.home, n=2))
        self.assertIsNone(memdb.meta(self.index(self.db), 'old_copy'))

    def test_the_note_of_an_old_copy_stays_while_its_backup_lies_there(self):  # the text is in it, and nothing else names it
        self.two()
        backup = os.path.join(self.home, 'index.before-stage2.db')
        open(backup, 'w').close()
        self.index(self.db).execute("INSERT INTO meta VALUES('old_copy', ?)", (self.home,))
        self.assertEqual(self.merge(), t('index_merged', dir=self.far, home=self.home, n=2))
        d = self.index(self.db)
        self.assertEqual((memdb.meta(d, 'old_copy'), os.path.exists(self.src), os.path.exists(backup)), (self.home, False, True))
        self.assertIn(t('index_old_copy', dir=self.home), indexdir.status(d, Where(self.db, self.far, False, None))['notes'])

    def test_the_note_of_another_old_copy_stays(self):
        self.two()
        elsewhere = os.path.join(os.path.dirname(self.home), 'elsewhere')
        self.index(self.db).execute("INSERT INTO meta VALUES('old_copy', ?)", (elsewhere,))
        self.assertEqual(self.merge(), t('index_merged', dir=self.far, home=self.home, n=2))
        self.assertEqual(memdb.meta(self.index(self.db), 'old_copy'), elsewhere)


class AbsorbTest(unittest.TestCase):
    """absorb on indexes with hand-made rows: what each step does. `a` is the index in its folder, `b` the temporary one."""

    def setUp(self):
        use_lang(self, 'en')
        d = tempfile.TemporaryDirectory()
        self.addCleanup(d.cleanup)
        self.db, self.src = (os.path.join(d.name, n, 'index.db') for n in ('far', 'home'))
        self.a, self.b = memdb.connect(self.db), memdb.connect(self.src)
        for conn in (self.a, self.b):
            self.addCleanup(conn.close)

    def absorb(self):
        return absorb(self.db, self.src, None)

    def model(self, a, b):
        for conn, name in ((self.a, a), (self.b, b)):
            if name:
                conn.execute("INSERT INTO meta VALUES('embed_model', ?)", (name,))

    def test_absorb_creates_the_forgotten_index_an_older_index_lacks(self):
        self.a.execute('DROP INDEX forgotten_text')
        self.a.commit()
        self.absorb()
        self.assertIsNotNone(self.a.execute("SELECT 1 FROM sqlite_master WHERE type = 'index' AND name = 'forgotten_text'").fetchone())

    def test_an_index_that_0_14_0_opened_last_has_no_file_tails_and_still_takes_the_merge(self):
        for table in ('file_tails', 'masked'):
            self.a.execute('DROP TABLE ' + table)
        self.b.execute('DROP TABLE masked')
        self.a.commit()
        put(self.b, 'S', 'fresh')
        put(self.a, 'S', 'gone')
        memdb.forget_key(self.b, *key_of(self.a, 'gone'))
        self.assertEqual((self.absorb()['records'], texts_of(self.a)), (1, ['fresh']))

    def test_new_records_come_with_their_marks_and_vectors_and_a_second_run_adds_nothing(self):
        self.model('m1', 'm1')
        put(self.a, 'S', 'shared', vec=REAL)
        put(self.b, 'S', 'shared', vec=REAL)
        put(self.b, 'S', 'fresh', pos=5, vec=OTHER, origin='OTHER-PC', pushed=1, vec_pushed=1)
        put(self.b, 'S', 'unsent', pos=6)
        self.assertEqual(self.absorb(), {'records': 2, 'vectors': 1, 'forgets': 0})
        rows = self.a.execute('SELECT c.text, c.pos, c.kind, k.origin, k.pushed, k.vec_pushed FROM chunks c JOIN keys k ON k.id = c.rowid ORDER BY c.pos').fetchall()
        self.assertEqual(rows, [('shared', 1, 'owner', None, 0, 0), ('fresh', 5, 'owner', 'OTHER-PC', 1, 1), ('unsent', 6, 'owner', None, 0, 0)])
        self.assertEqual(self.a.execute('SELECT c.text, v.vec FROM vecs v JOIN chunks c ON c.rowid = v.chunk ORDER BY c.pos').fetchall(), [('shared', REAL), ('fresh', OTHER)])
        self.assertEqual(self.absorb(), {'records': 0, 'vectors': 0, 'forgets': 0})
        self.assertEqual(self.a.execute('SELECT count(*) FROM chunks').fetchone(), (3,))

    def test_a_held_record_stays_held_and_the_answers_for_facts_come_over(self):
        rid = put(self.b, 'S', 'held', origin='OTHER-PC', pushed=1, vec_pushed=1)
        self.b.execute('UPDATE keys SET open = 1 WHERE id = ?', (rid,))
        for conn, k, state in ((self.b, 'fact:a', 'no'), (self.b, 'fact:b', 'held'), (self.b, 'fact:c', 'yes'), (self.a, 'fact:c', 'held'), (self.a, 'fact:d', 'yes'), (self.b, 'fact:d', 'no')):
            conn.execute("INSERT INTO meta VALUES(?, ?)", (k, json.dumps({'state': state})))
        self.absorb()
        self.assertEqual(self.a.execute("SELECT open FROM keys WHERE origin = 'OTHER-PC'").fetchall(), [(1,)])
        got = {k: json.loads(v)['state'] for k, v in self.a.execute("SELECT key, value FROM meta WHERE key LIKE 'fact:%'")}
        self.assertEqual(got, {'fact:a': 'no', 'fact:b': 'held', 'fact:c': 'yes', 'fact:d': 'yes'})  # an answer in main is not changed

    def test_facts_that_still_wait_for_their_pointer_come_over(self):
        for conn, names in ((self.a, ['one.md']), (self.b, ['one.md', 'two.md'])):
            conn.execute("INSERT INTO meta VALUES('unlisted:p', ?)", (json.dumps(names),))
        self.absorb()
        self.assertEqual(json.loads(memdb.meta(self.a, 'unlisted:p')), ['one.md', 'two.md'])

    def test_a_record_both_have_is_sent_here_when_the_temporary_index_sent_it(self):
        sent = put(self.a, 'S', 'sent there', pos=1)
        unsent = put(self.a, 'S', 'sent nowhere', pos=2)
        put(self.b, 'S', 'sent there', pos=1, pushed=1)
        put(self.b, 'S', 'sent nowhere', pos=2)
        self.assertEqual(self.absorb()['records'], 0)
        self.assertEqual(self.a.execute('SELECT id, pushed FROM keys ORDER BY id').fetchall(), [(sent, 1), (unsent, 0)])

    def test_a_record_with_another_hash_is_not_marked_sent(self):
        other = put(self.a, 'S', 'mine', pos=1)
        put(self.b, 'S', 'theirs', pos=1, pushed=1)  # the same conv, pos and kind, another text
        self.assertEqual(self.absorb()['records'], 1)
        self.assertEqual(self.a.execute('SELECT pushed FROM keys WHERE id = ?', (other,)).fetchone(), (0,))

    def test_vectors_of_another_model_stay_behind(self):
        self.model('m1', 'm2')
        put(self.b, 'S', 'fresh', vec=REAL)
        self.assertEqual(self.absorb(), {'records': 1, 'vectors': 0, 'forgets': 0})
        self.assertEqual((self.a.execute('SELECT count(*) FROM vecs').fetchone(), memdb.meta(self.a, 'embed_model')), ((0,), 'm1'))

    def test_an_index_with_no_model_takes_the_one_of_the_vectors_it_gets(self):
        self.model(None, 'm2')
        put(self.b, 'S', 'fresh', vec=REAL)
        self.assertEqual(self.absorb(), {'records': 1, 'vectors': 1, 'forgets': 0})
        self.assertEqual((self.a.execute('SELECT count(*) FROM vecs').fetchone(), memdb.meta(self.a, 'embed_model')), ((1,), 'm2'))

    def test_a_vector_the_index_lacks_comes_in_place_of_the_empty_one_and_a_real_one_stays(self):
        self.model('m1', 'm1')
        lacking = put(self.a, 'S', 'lacking', pos=1, vec=b'')  # it failed to embed here
        put(self.b, 'S', 'lacking', pos=1, vec=REAL, vec_pushed=1)
        kept = put(self.a, 'S', 'kept', pos=2, vec=OTHER)
        put(self.b, 'S', 'kept', pos=2, vec=REAL)
        self.assertEqual(self.absorb(), {'records': 0, 'vectors': 1, 'forgets': 0})
        self.assertEqual(self.a.execute('SELECT chunk, part, vec FROM vecs ORDER BY chunk').fetchall(), [(lacking, 0, REAL), (kept, 0, OTHER)])
        self.assertEqual(self.a.execute('SELECT vec_pushed FROM keys WHERE id = ?', (lacking,)).fetchone(), (1,))

    def test_a_forget_of_the_temporary_index_is_done_here_a_forget_here_stays_and_the_outbox_is_not_doubled(self):
        put(self.a, 'S', 'gone here', pos=1, vec=REAL)
        put(self.b, 'S', 'gone here', pos=1)
        put(self.a, 'S', 'gone there', pos=2)
        put(self.b, 'S', 'gone there', pos=2)  # forgotten here, and the temporary index still has it
        self.assertEqual((memdb.forget(self.b, 'S', 1), memdb.forget(self.a, 'S', 2)), (1, 1))
        self.assertEqual(self.absorb(), {'records': 0, 'vectors': 0, 'forgets': 1})
        count = lambda table: self.a.execute('SELECT count(*) FROM ' + table).fetchone()[0]
        self.assertEqual([count(n) for n in ('chunks', 'keys', 'vecs', 'forgotten', 'outbox')], [0, 0, 0, 2, 2])  # an own line and the temporary one's
        lines = sorted(self.a.execute('SELECT line FROM outbox').fetchall())
        self.assertEqual(self.absorb()['forgets'], 0)
        self.assertEqual(sorted(self.a.execute('SELECT line FROM outbox').fetchall()), lines)

    def test_a_forget_of_the_temporary_index_takes_the_text_here_under_every_conv(self):  # the index on D: has a copy C: never had
        put(self.a, 'S', 'secret', pos=1, vec=REAL)
        put(self.a, 'X', 'secret', pos=4, vec=REAL)
        put(self.b, 'S', 'secret', pos=1)
        self.assertEqual(memdb.forget(self.b, 'S', 1), 1)
        self.assertEqual(self.absorb()['forgets'], 1)
        self.assertEqual([self.a.execute('SELECT count(*) FROM ' + n).fetchone()[0] for n in ('chunks', 'keys', 'vecs', 'forgotten')], [0, 0, 0, 2])

    def test_a_line_a_fixed_filter_masked_in_the_temporary_index_stays_here_masked_under_every_conv(self):
        put(self.a, 'S', 'key zq-1', pos=1, vec=REAL)
        put(self.a, 'X', 'key zq-1', pos=4, vec=REAL)  # a chat off the disk: the temporary index never had it
        put(self.b, 'S', 'key zq-1', pos=1)
        with mock.patch.object(memdb, 'redact', lambda s: s.replace('zq-1', '***')):
            memdb._remask(self.b)
            self.assertEqual(self.absorb(), {'records': 0, 'vectors': 0, 'forgets': 1})
        self.assertEqual(self.a.execute('SELECT conv, text, pos FROM chunks ORDER BY conv').fetchall(), [('S', 'key ***', 1), ('X', 'key ***', 4)])
        self.assertEqual([(json.loads(l)['key'][0], json.loads(l)['masked']) for l in cgsync._collect(self.a)[0] if 'forget' in l], [('S', 1), ('X', 1)])

    def test_a_text_forgotten_here_does_not_come_in_under_another_conv(self):
        put(self.a, 'S', 'secret', pos=1)
        memdb.forget(self.a, 'S', 1)
        put(self.b, 'Y', 'secret', pos=2)  # the temporary index never heard of that forget
        put(self.b, 'Y', 'fine', pos=3)
        self.assertEqual(self.absorb()['records'], 1)
        self.assertEqual(texts_of(self.a), ['fine'])

    def test_a_text_forgotten_here_does_not_come_in_from_the_transcript_of_a_helper(self):  # the words of the owner are a task there
        put(self.a, 'S', 'secret', pos=1)
        put(self.a, 'S', 'reply', kind='claude', pos=2)
        for pos in (1, 2):
            memdb.forget(self.a, 'S', pos)
        for pos, (text, kind) in enumerate((('secret', 'task'), ('reply', 'sub'), ('fine', 'task'))):
            put(self.b, 'agent-1', text, kind=kind, pos=pos)
        self.assertEqual(self.absorb()['records'], 1)
        self.assertEqual(texts_of(self.a), ['fine'])

    def test_a_forget_the_temporary_index_only_read_in_our_open_history_takes_nothing_here_for_the_copy_of_a_helper(self):
        for conn in (self.a, self.b):
            put(conn, 'S', 'line', pos=1)
        put(self.b, 'agent-1', 'line', kind='task', pos=1)
        h = memdb.text_hash('line')
        self.assertEqual(memdb.forget_text(self.b, 'owner', h, push=False), 2)
        memdb.add_history_texts(self.b, [('owner', h)])
        self.assertEqual((self.absorb()['forgets'], texts_of(self.a)), (0, ['line']))

    def test_a_report_of_the_temporary_index_replaces_the_one_here(self):
        put(self.a, 'AG', 'first', kind='sub', pos=1)
        put(self.a, 'AG', 'last', kind='report', pos=2)
        put(self.b, 'AG', 'first', kind='sub', pos=1)
        put(self.b, 'AG', 'last', kind='sub', pos=2)
        put(self.b, 'AG', 'newest', kind='report', pos=3)
        self.assertEqual(self.absorb()['records'], 1)
        self.assertEqual(self.a.execute('SELECT text, kind FROM chunks ORDER BY pos').fetchall(), [('first', 'sub'), ('last', 'sub'), ('newest', 'report')])

    def test_conversations_projects_memory_files_peers_and_read_marks_merge_the_way_sync_takes_them_in(self):
        a, b = self.a, self.b
        a.executemany('INSERT INTO convs VALUES(?, ?, ?, ?)', [('S', '', '2026-10-02', '2026-10-05')])
        b.executemany('INSERT INTO convs VALUES(?, ?, ?, ?)', [('S', '', '2026-10-01', '2026-10-04'), ('T', 'S', '2026-10-06', '2026-10-07')])
        a.execute("INSERT INTO conv_projects VALUES('S', '~p1')")
        b.executemany('INSERT INTO conv_projects VALUES(?, ?)', [('S', '~p1'), ('S', '~p2')])
        a.execute("INSERT INTO mem_files VALUES('proj', 'f.md', 'A', 'f.md', 'h1')")
        b.executemany('INSERT INTO mem_files VALUES(?, ?, ?, ?, ?)', [('proj', 'f.md', 'B', 'f.md', 'h2'), ('proj', 'g.md', 'B', 'g.md', 'h3')])
        a.executemany('INSERT INTO peers(machine, last_batch, gen, created) VALUES(?, ?, ?, ?)', [('M1', 3, 0, 'x'), ('M2', 1, 1, 'x'), ('M3', 4, 0, 'x')])
        b.executemany('INSERT INTO peers(machine, last_batch, skipped, gen, created) VALUES(?, ?, ?, ?, ?)',
                      [('M1', 5, '[4]', 0, 'y'), ('M2', 9, '[]', 0, 'y'), ('M4', 2, '[]', 0, 'y')])
        a.executemany('INSERT INTO files(path, size, offset) VALUES(?, ?, ?)', [('p1', 100, 100), ('p2', 50, 50)])
        b.executemany('INSERT INTO files(path, size, offset) VALUES(?, ?, ?)', [('p1', 200, 190), ('p2', 40, 40), ('p3', 10, 10)])
        a.execute("INSERT INTO file_tails VALUES('p2', 50, 'mine', 1)")
        b.executemany('INSERT INTO file_tails VALUES(?, ?, ?, ?)', [('p1', 190, 'theirs', 2), ('p2', 40, 'behind', 3), ('p3', 10, 'new', 4)])
        self.absorb()
        self.assertEqual(a.execute('SELECT * FROM file_tails ORDER BY path').fetchall(),
                         [('p1', 190, 'theirs', 2), ('p2', 50, 'mine', 1), ('p3', 10, 'new', 4)])  # only a hash of the read mark that stays
        self.assertEqual(a.execute('SELECT * FROM convs ORDER BY conv').fetchall(), [('S', '', '2026-10-01', '2026-10-05'), ('T', 'S', '2026-10-06', '2026-10-07')])
        self.assertEqual(a.execute('SELECT * FROM conv_projects ORDER BY project').fetchall(), [('S', '~p1'), ('S', '~p2')])
        self.assertEqual(a.execute('SELECT project, name, source, hash FROM mem_files ORDER BY name').fetchall(), [('proj', 'f.md', 'A', 'h1'), ('proj', 'g.md', 'B', 'h3')])
        self.assertEqual(a.execute('SELECT machine, last_batch, skipped, gen, created FROM peers ORDER BY machine').fetchall(),
                         [('M1', 5, '[4]', 0, 'y'), ('M2', 1, '[]', 1, 'x'), ('M3', 4, '[]', 0, 'x'), ('M4', 2, '[]', 0, 'y')])  # the one that has gone further, a new generation beats a long run
        self.assertEqual(a.execute('SELECT path, size, offset FROM files ORDER BY path').fetchall(), [('p1', 200, 190), ('p2', 50, 50), ('p3', 10, 10)])

    def test_the_marks_of_indexes_of_0_14_merge_without_the_label_date(self):
        for conn in (self.a, self.b):
            conn.execute('ALTER TABLE peers DROP COLUMN created')
        self.b.execute("INSERT INTO peers(machine, last_batch, gen) VALUES('M1', 5, 1)")
        self.absorb()
        self.assertEqual(self.a.execute('SELECT machine, last_batch, gen, created FROM peers').fetchall(), [('M1', 5, 1, None)])

    def test_the_index_is_opened_with_temp_in_memory(self):  # %TEMP% is not under EFS
        with contextlib.closing(indexdir._connect(self.db, None)) as conn:
            self.assertEqual(conn.execute('PRAGMA temp_store').fetchone()[0], 2)

    def test_a_key_that_did_not_come_over_is_no_merge_at_all(self):
        put(self.b, 'S', 'good', pos=1)
        put(self.b, 'S', 'broken', pos=2)
        self.b.execute("DELETE FROM chunks WHERE text = 'broken'")  # a key with no record: it cannot come over
        with self.assertRaises(ValueError) as e:
            self.absorb()
        self.assertEqual(str(e.exception), t('index_merge_differs'))
        self.assertEqual([self.a.execute('SELECT count(*) FROM ' + n).fetchone()[0] for n in ('chunks', 'keys')], [0, 0])  # the good one is undone too


def counts(path, key=None):
    """The rows of the tables that matter, from a fresh open."""
    with contextlib.closing(indexdir._connect(path, key)) as conn:
        return encrypt._counts(conn)


class HandoffsInTest(unittest.TestCase):
    def test_the_handoff_texts_and_their_marks_of_the_folder_and_nothing_deeper(self):
        d = tempfile.TemporaryDirectory()
        self.addCleanup(d.cleanup)
        h = os.path.join(d.name, 'handoffs')
        os.makedirs(os.path.join(h, 'deeper.md'))
        for name in ('S1.md', 'S1.sent', 'S2.md', 'notes.txt', os.path.join('deeper.md', 'S3.md')):
            open(os.path.join(h, name), 'w').close()
        self.assertEqual(sorted(os.path.basename(p) for p in indexdir._handoffs_in(d.name)), ['S1.md', 'S1.sent', 'S2.md'])


class CopyFileTest(unittest.TestCase):
    """The chunked copy of an index file: the lock-byte page (SQLite's, at 1 GB in a real file) is written as zeros and not read. The offset
    is a parameter here, so that a small file stands for a big one."""

    def setUp(self):
        d = tempfile.TemporaryDirectory()
        self.addCleanup(d.cleanup)
        self.path, self.copy = (os.path.join(d.name, n) for n in ('index.db', 'index.db.cg-move'))

    def copied(self, data, page, lock, chunk=None):
        with open(self.path, 'wb') as f:
            f.write(data)
        with mock.patch.object(indexdir, 'CHUNK', chunk or indexdir.CHUNK):
            indexdir._copyfile(self.path, self.copy, page, lock)
        with open(self.copy, 'rb') as f:
            return f.read()

    def test_the_bytes_outside_the_lock_byte_page_are_equal_and_the_page_is_zeros(self):
        data = secrets.token_bytes(1000)
        for chunk in (None, 100, 64, 7, 256, 320):  # chunks that end before, at, inside and after the page
            got = self.copied(data, 64, 256, chunk)
            self.assertEqual(got, data[:256] + bytes(64) + data[320:], chunk)

    def test_a_file_that_ends_before_inside_or_at_the_page_keeps_its_size(self):
        data = secrets.token_bytes(1000)
        self.assertEqual(self.copied(data[:200], 64, 256), data[:200])
        self.assertEqual(self.copied(data[:256], 64, 256), data[:256])
        self.assertEqual(self.copied(data[:300], 64, 256), data[:256] + bytes(44))
        self.assertEqual(self.copied(data[:320], 64, 256), data[:256] + bytes(64))
        self.assertEqual(self.copied(b'', 64, 256), b'')

    def test_the_real_lock_byte_is_where_sqlite_keeps_it(self):
        self.assertEqual(indexdir.LOCK_BYTE, 0x40000000)
        data = secrets.token_bytes(5000)
        self.assertEqual(self.copied(data, 4096, indexdir.LOCK_BYTE), data)  # a file of the usual size never reaches it


@unittest.skipUnless(os.name == 'nt', 'the move is Windows only')
class MoveTest(unittest.TestCase):
    """indexdir.move on temporary folders. `home` stands for ~/.claude/alethite: crypto.HOME_DIR is patched, the real one is never read.
    The fakes answer the drive type and the free space, and record what they were asked."""

    def setUp(self):
        use_lang(self, 'en')
        d = tempfile.TemporaryDirectory()
        self.addCleanup(d.cleanup)
        self.root = d.name
        self.target = os.path.join(d.name, 'new')
        self.kind, self.room, self.roots, self.asked = 3, 10 * GB, [], []  # DRIVE_FIXED, plenty of room
        env = mock.patch.dict(os.environ)  # the OneDrive of this computer is no business of the temp folder
        env.start()
        self.addCleanup(env.stop)
        for var in indexdir.CLOUD:
            os.environ.pop(var, None)
        self.make_home(os.path.join(d.name, 'home'))

    def make_home(self, home):
        self.home = home
        os.makedirs(home)
        self.settings, self.src, self.mark = (os.path.join(home, n) for n in ('settings.json', 'index.db', MARK))
        self.where = Where(self.src, None, False, None)
        for patch in (mock.patch.object(crypto, 'HOME_DIR', home), mock.patch.object(crypto, 'INDEX_DIRS', set())):
            patch.start()
            self.addCleanup(patch.stop)

    def drive(self, root):
        self.roots.append(root)
        return self.kind

    def free(self, path):
        self.asked.append(path)
        return self.room

    def move(self, target=None, ui=None, key=None, where=None, **kw):
        self.ui = ui or FakeUI()
        return indexdir.move(where or self.where, target or self.target, key, self.ui, drive_type=self.drive, free=self.free, **kw)

    def index(self, path, *texts, key=None):
        """An index at `path` with a record and a vector for each text, closed."""
        os.makedirs(os.path.dirname(path), exist_ok=True)
        if key:
            conn = crypto.open_db(path, key, page=crypto.INDEX_PAGE)
            conn.executescript(memdb._SCHEMA)
            conn.execute("INSERT INTO meta VALUES('schema', '2')")  # as memdb.connect leaves it: opening it later migrates nothing
        else:
            conn = memdb.connect(path)
        with contextlib.closing(conn):
            for i, text in enumerate(texts):
                put(conn, 'S', text, pos=i + 1, vec=REAL)

    def write(self, path, text='x'):
        os.makedirs(os.path.dirname(path), exist_ok=True)
        with open(path, 'w', encoding='utf-8') as f:
            f.write(text)

    def tree(self, *folders):
        """{path: bytes} of every file under the folders: what 'nothing was changed' compares."""
        out = {}
        for folder in folders:
            for dp, _, names in os.walk(folder):
                for n in names:
                    with open(os.path.join(dp, n), 'rb') as f:
                        out[os.path.join(dp, n)] = f.read()
        return out

    def fields(self):
        with open(self.settings, encoding='utf-8') as f:
            return json.load(f)

    def full_home(self, key=None):
        """The index with two records, the backup of stage 2, a handoff, job.xml and a settings file with a language."""
        self.index(self.src, 'alpha', 'beta', key=key)
        self.index(os.path.join(self.home, 'index.before-stage2.db'), 'alpha', key=key)
        self.write(os.path.join(self.home, 'handoffs', 'S1.md'), 'handoff')
        self.write(os.path.join(self.home, 'job.xml'), '<Task/>')
        crypto.set_fields(self.settings, {'language': 'ru'})

    def new_db(self, folder=None):
        return os.path.join(folder or self.target, 'index.db')

    def old_copy(self, db):
        with contextlib.closing(memdb.connect(db)) as conn:
            return memdb.meta(conn, 'old_copy')

    def test_a_move_copies_checks_switches_the_setting_and_leaves_the_old_copy_when_the_answer_is_no(self):
        self.full_home()
        crypto.save_key(self.settings, secrets.token_bytes(32))  # a key is set, the index is open: the field must come through the move
        was = self.fields()
        want = {n: counts(os.path.join(self.home, n)) for n in ('index.db', 'index.before-stage2.db')}
        self.assertEqual(want['index.db']['chunks'], 2)
        out = self.move(ui=FakeUI([False]))
        self.assertEqual(out, {'action': 'index-dir', 'done': True, 'dir': self.target, 'notes': [t('index_old_kept', dir=self.home)]})
        for name, rows in want.items():
            self.assertEqual(counts(os.path.join(self.target, name)), rows)
        for name, text in (('handoffs\\S1.md', 'handoff'), ('job.xml', '<Task/>')):
            with open(os.path.join(self.target, name), encoding='utf-8') as f:
                self.assertEqual(f.read(), text)
        self.assertEqual(sorted(os.listdir(self.target)), ['handoffs', 'index.before-stage2.db', 'index.db', 'job.xml'])  # no .cg-move
        self.assertEqual(self.fields(), dict(was, indexDir=self.target))  # the key and the rest as they were
        self.assertEqual(self.ui.asked, [t('dlg_delete_old_index', dir=self.home)])
        self.assertEqual(self.roots, [os.path.splitdrive(self.target)[0] + '\\'])  # the root of the drive
        self.assertEqual(self.asked, [self.root])  # the target is not there yet: the nearest folder that is
        self.assertEqual(crypto.INDEX_DIRS, {crypto.norm(self.target)})
        self.assertTrue(os.path.exists(self.src))  # No: nothing of the old copy is touched
        self.assertEqual(self.old_copy(self.new_db()), self.home)
        with contextlib.closing(memdb.connect(self.new_db())) as conn:  # and /al-health says where it lies
            self.assertEqual(indexdir.status(conn, Where(self.new_db(), self.target, False, None))['notes'], [t('index_old_copy', dir=self.home)])

    def test_yes_deletes_the_listed_files_of_the_old_copy_and_its_note_and_nothing_else(self):
        self.full_home()
        locks = [memdb.lock(self.src, name, 0) for name in indexdir.LOCKS]  # what cg.py holds meanwhile: given back before the old copy goes
        self.write(self.mark)
        self.write(os.path.join(self.home, 'notes.txt'))
        self.write(os.path.join(self.home, 'other', 'keep.txt'))
        out = self.move(locks=locks)
        self.assertEqual(out['notes'], [])  # no file was busy
        self.assertEqual(sorted(os.listdir(self.home)), ['notes.txt', 'other', 'settings.json', 'settings.json.settings.lock'])
        self.assertEqual(self.fields(), {'language': 'ru', 'indexDir': self.target})
        self.assertIsNone(self.old_copy(self.new_db()))

    def test_the_same_folder_in_any_spelling_is_here_and_asks_about_the_old_copy_again(self):
        self.full_home()
        self.move(ui=FakeUI([False]))
        where = resolve(self.home, self.free)
        self.assertEqual(where, Where(self.new_db(), self.target, False, None))
        for spelling in (self.target.upper(), self.target.replace('\\', '/') + '/', self.target + '\\', os.path.join(self.target, '..', 'new')):
            out = self.move(spelling, where=where, ui=FakeUI([False]))
            self.assertEqual(out['notes'], [t('index_dir_here', dir=out['dir']), t('index_old_kept', dir=self.home)], spelling)
            self.assertIs(out.get('here'), True, spelling)  # the reply must not say "now in X" over "already in X"
            self.assertEqual((out['done'], self.ui.asked), (True, [t('dlg_delete_old_index', dir=self.home)]), spelling)
        self.assertTrue(os.path.exists(self.src))
        out = self.move(where=where)  # and Yes deletes it
        self.assertEqual(out['notes'], [t('index_dir_here', dir=self.target)])
        self.assertEqual(sorted(os.listdir(self.home)), ['settings.json', 'settings.json.settings.lock'])
        self.assertIsNone(self.old_copy(self.new_db()))
        self.move(where=where)  # nothing is left to ask about
        self.assertEqual(self.ui.asked, [])

    def test_another_name_of_the_folder_in_use_is_here_and_the_index_is_no_old_copy_of_itself(self):
        self.full_home()
        link = os.path.join(self.root, 'link')
        if subprocess.run(['cmd', '/c', 'mklink', '/J', link, self.home], capture_output=True).returncode:
            self.skipTest('no junction here')
        self.addCleanup(os.rmdir, link)
        shutil.rmtree(os.path.join(self.home, 'handoffs'))  # with a file to copy onto itself 0.14.1 stopped before the harm
        os.remove(os.path.join(self.home, 'job.xml'))
        was, had = self.fields(), counts(self.src)
        out = self.move(link)  # Yes to every question
        self.assertEqual((out.get('here'), self.ui.asked, self.fields()), (True, [], was))
        self.assertEqual(counts(self.src), had)
        # as 0.14.1 left it when the answer was No: the setting names the junction, the note the folder itself
        crypto.set_fields(os.path.join(self.home, 'settings.json'), {'indexDir': link})
        with contextlib.closing(memdb.connect(self.src)) as conn:
            conn.execute("INSERT OR REPLACE INTO meta VALUES('old_copy', ?)", (self.home,))
            where = resolve(self.home, self.free)
            self.assertEqual(indexdir.status(conn, where)['notes'], [])  # nobody is told to delete the live index
        self.move(link, where=where)
        self.assertEqual((self.ui.asked, counts(self.src), self.old_copy(self.src)), ([], had, None))

    def test_a_note_that_names_the_folder_in_use_or_no_full_path_deletes_nothing_and_only_goes(self):  # the index must never be its own old copy
        self.full_home()
        self.move()
        where = resolve(self.home, self.free)
        for value in (self.target.upper() + '\\', 'relative\\x'):
            with contextlib.closing(memdb.connect(self.new_db())) as conn:
                conn.execute("INSERT OR REPLACE INTO meta VALUES('old_copy', ?)", (value,))
            self.move(where=where)
            self.assertEqual(self.ui.asked, [], value)
            self.assertEqual(counts(self.new_db())['chunks'], 2)
            self.assertIsNone(self.old_copy(self.new_db()))

    def test_a_move_back_neither_calls_the_live_index_an_old_copy_nor_keeps_the_word_of_an_old_merge(self):
        self.full_home()
        self.move(ui=FakeUI([False]))
        with contextlib.closing(memdb.connect(self.new_db())) as conn:
            conn.execute("INSERT INTO meta VALUES('merge_done', ?)", (json.dumps({'dir': self.target, 'home': self.home, 'n': 3}),))
        for name in ('index.db', 'index.before-stage2.db'):  # the old copy is deleted by hand
            os.remove(os.path.join(self.home, name))
        self.move(self.home, where=resolve(self.home, self.free), ui=FakeUI([False]))
        self.assertEqual(self.old_copy(self.src), self.target)
        with contextlib.closing(memdb.connect(self.src)) as conn:
            self.assertEqual(indexdir.status(conn, resolve(self.home, self.free))['notes'], [t('index_old_copy', dir=self.target)])

    def test_a_move_cut_after_the_rename_and_before_the_setting_is_finished_by_the_repeat(self):
        self.full_home()
        was = self.fields()
        with mock.patch.object(crypto, 'set_fields', side_effect=OSError('cut')), mock.patch.object(encrypt, '_remove'), self.assertRaises(OSError):
            self.move()  # a kill cleans nothing up
        self.assertEqual(self.fields(), was)
        self.assertTrue(os.path.exists(self.new_db()))  # renamed already
        out = self.move(ui=FakeUI([False]))  # the same index in the target is the half-done copy of this move
        self.assertEqual(out['notes'], [t('index_old_kept', dir=self.home)])
        self.assertEqual(self.fields(), dict(was, indexDir=self.target))
        self.assertEqual(counts(self.new_db()), counts(self.src))
        self.assertEqual(sorted(os.listdir(self.target)), ['handoffs', 'index.before-stage2.db', 'index.db', 'job.xml'])

    def test_a_move_that_cannot_write_the_settings_leaves_nothing_the_repeat_would_call_foreign(self):
        self.full_home()
        self.write(os.path.join(self.target, 'handoffs', 'S0.md'), 'of the target')
        with open(self.settings, encoding='utf-8'), mock.patch('time.sleep'), self.assertRaises(PermissionError):  # an editor holds the file
            self.move()
        self.assertEqual(self.tree(self.target), {os.path.join(self.target, 'handoffs', 'S0.md'): b'of the target'})
        self.late('late lesson')  # a chat goes on in the index meanwhile
        self.assertEqual(self.move()['notes'], [])
        self.assertTrue(self.has(self.new_db(), 'late lesson'))

    def test_the_copy_of_a_move_that_was_killed_is_named_and_the_next_move_deletes_it(self):
        self.full_home()
        left = self.new_db() + '.cg-move'
        with mock.patch.object(indexdir, '_copy', side_effect=lambda path, copy, key: shutil.copyfile(path, copy) and 1 / 0), \
                mock.patch.object(encrypt, '_remove'), mock.patch('os.remove'), self.assertRaises(ZeroDivisionError):
            self.move()  # a kill cleans nothing up
        self.assertTrue(os.path.exists(left))
        with contextlib.closing(memdb.connect(self.src)) as conn:
            self.assertEqual(indexdir.status(conn, self.where)['notes'], [t('index_move_cut', path=left)])
        other = os.path.join(self.root, 'other')
        self.assertTrue(self.move(other, ui=FakeUI([False]))['done'])  # to another folder this time
        self.assertEqual(os.listdir(self.target), [])
        with contextlib.closing(memdb.connect(self.new_db(other))) as conn:
            self.assertEqual(indexdir.status(conn, Where(self.new_db(other), other, False, None))['notes'], [t('index_old_copy', dir=self.home)])
        self.assertNotIn(indexdir.MOVING, os.listdir(self.home))

    def test_the_copies_of_runs_that_were_killed_go_with_the_old_copy(self):
        self.full_home()
        for name in ('index.db.cg-new', 'index.before-stage2.db.cg-new', 'index.db.cg-move'):
            self.write(os.path.join(self.home, name))
        self.move()
        self.assertEqual(sorted(os.listdir(self.home)), ['settings.json', 'settings.json.settings.lock'])

    def test_another_index_in_the_target_is_refused_and_nothing_changes(self):
        self.full_home()
        with open(self.src, 'rb') as f:
            mine = f.read()
        flipped = bytearray(mine)
        flipped[24] ^= 1  # the change counter of page 1: the same size, another first page
        target = self.new_db()
        for label, make in (
                ('another index', lambda: self.index(target, 'other', 'index', 'with', 'more')),
                ('the same size, another first page', lambda: self.write_bytes(target, bytes(flipped))),
                ('longer', lambda: self.write_bytes(target, mine + b'x')),
                ('only a backup', lambda: self.write_bytes(os.path.join(self.target, 'index.before-stage2.db'), b'other')),
                ('a folder', lambda: os.makedirs(target))):
            with self.subTest(label):
                shutil.rmtree(self.target, ignore_errors=True)
                make()
                before = self.tree(self.home, self.target)
                with self.assertRaises(ValueError) as e:
                    self.move()
                self.assertEqual(str(e.exception), t('index_dir_foreign', dir=self.target))
                self.assertEqual(self.tree(self.home, self.target), before)
                self.assertEqual((self.ui.asked, crypto.INDEX_DIRS, self.fields()), ([], set(), {'language': 'ru'}))
        shutil.rmtree(self.target, ignore_errors=True)
        os.remove(self.src)  # no index here and one there is not a half-done copy of anything
        os.remove(os.path.join(self.home, 'index.before-stage2.db'))
        self.index(target, 'other')
        with self.assertRaises(ValueError) as e:
            self.move()
        self.assertEqual(str(e.exception), t('index_dir_foreign', dir=self.target))

    def write_bytes(self, path, data):
        os.makedirs(os.path.dirname(path), exist_ok=True)
        with open(path, 'wb') as f:
            f.write(data)

    def test_a_refusal_comes_before_any_change(self):
        self.full_home()
        size = sum(os.path.getsize(os.path.join(self.home, n)) for n in ('index.db', 'index.before-stage2.db'))
        need = -(-(size + 200 * 2 ** 20) // 2 ** 20)  # the files and 200 MB to spare, in whole MB
        onedrive = lambda var: mock.patch.dict(os.environ, {var: os.path.join(self.root, 'OD')})
        od = lambda *parts: os.path.join(self.root, 'OD', *parts)
        cases = (
            ('not Windows', t('index_dir_windows_only'), self.target, lambda: mock.patch.object(encrypt, 'SUPPORTED', False)),
            ('a network drive', t('index_dir_not_local', dir=self.target), self.target, lambda: mock.patch.object(self, 'kind', 4)),
            ('a removable drive', t('index_dir_not_local', dir=self.target), self.target, lambda: mock.patch.object(self, 'kind', 2)),
            ('UNC', t('index_dir_not_local', dir='\\\\server\\share\\x'), '\\\\server\\share\\x', contextlib.nullcontext),
            ('UNC with slashes', t('index_dir_not_local', dir='\\\\server\\share\\y'), '//server/share/y', contextlib.nullcontext),
            ('not a full path', t('index_dir_not_local', dir=os.path.abspath('new')), 'new', contextlib.nullcontext),
            ('OneDrive', t('index_dir_cloud', dir=od('idx')), od('idx'), lambda: onedrive('OneDrive')),
            ('OneDrive itself', t('index_dir_cloud', dir=od()), od(), lambda: onedrive('OneDriveCommercial')),
            ('OneDrive of a person', t('index_dir_cloud', dir=od('a')), od('a'), lambda: onedrive('OneDriveConsumer')),
            ('no room', t('index_dir_no_space', dir=self.target, need=need, free=100), self.target, lambda: mock.patch.object(self, 'room', 100 * 2 ** 20)),
            ('an unencrypted copy beside', t('index_dir_plain_left', dir=self.home), self.target, self.plain_beside))
        for label, text, target, setup in cases:
            with self.subTest(label), setup():
                before = self.tree(self.home)
                with self.assertRaises(ValueError) as e:
                    self.move(target)
                self.assertEqual(str(e.exception), text)
                self.assertEqual(self.tree(self.home), before)
                self.assertFalse(os.path.exists(self.target))
                self.assertEqual((self.ui.asked, crypto.INDEX_DIRS), ([], set()))
        self.assertEqual(self.fields(), {'language': 'ru'})

    @contextlib.contextmanager
    def plain_beside(self):
        self.write(self.src + '.plain')
        try:
            yield
        finally:
            os.remove(self.src + '.plain')

    def test_a_folder_that_only_starts_like_the_onedrive_one_is_fine(self):
        self.full_home()
        with mock.patch.dict(os.environ, {'OneDrive': os.path.join(self.root, 'OD')}):
            out = self.move(os.path.join(self.root, 'OD2'))
        self.assertTrue(out['done'])

    def test_a_computer_without_an_index_gets_an_empty_one_in_the_target(self):
        crypto.set_fields(self.settings, {'language': 'ru'})
        out = self.move()
        self.assertEqual((out['done'], out['notes'], self.ui.asked, self.asked), (True, [], [], [self.root]))  # nothing to ask about, and the room is checked as for any
        self.assertEqual(os.listdir(self.target), ['index.db'])
        with contextlib.closing(memdb.connect(self.new_db())) as conn:
            self.assertEqual((texts_of(conn), memdb.meta(conn, 'old_copy')), ([], None))
        self.assertEqual(self.fields(), {'language': 'ru', 'indexDir': self.target})

    def test_that_empty_index_is_encrypted_when_a_key_is_set(self):  # the key is the home one, as the folder is registered first
        key = secrets.token_bytes(32)
        crypto.save_key(self.settings, key)
        self.move()
        self.assertTrue(crypto.is_encrypted(self.new_db()))
        crypto.open_db(self.new_db(), key, page=crypto.INDEX_PAGE).close()

    def test_back_to_the_standard_folder_takes_indexDir_out_and_keeps_the_rest(self):
        self.full_home()
        want = counts(self.src)
        self.move()  # Yes: the copy in the home folder goes
        out = self.move(self.home.replace('\\', '/') + '/', where=resolve(self.home, self.free), ui=FakeUI([False]))
        self.assertEqual((out['dir'], out['notes']), (self.home, [t('index_old_kept', dir=self.target)]))
        self.assertEqual(self.fields(), {'language': 'ru'})
        self.assertEqual(counts(self.src), want)
        self.assertEqual(self.old_copy(self.src), self.target)
        self.assertEqual(resolve(self.home, self.free), Where(self.src, None, False, None))

    def test_the_index_on_c_with_its_folder_gone_for_good_becomes_the_standard_one_and_nothing_is_copied(self):
        far = os.path.join(self.root, 'far')
        self.full_home()
        crypto.set_fields(self.settings, {'indexDir': far})
        self.write(self.mark, far)
        kept = {k: v for k, v in self.tree(self.home).items() if k not in (self.mark, self.settings)}
        out = self.move(self.home.upper(), where=Where(self.src, far, True, None))
        self.assertEqual((out['done'], out['notes'], self.ui.asked, self.asked), (True, [t('index_dir_permanent', dir=self.home.upper())], [], []))
        self.assertEqual(self.fields(), {'language': 'ru'})
        self.assertFalse(os.path.exists(self.mark))
        self.assertEqual({k: v for k, v in self.tree(self.home).items() if k != self.settings}, kept)  # not a byte else
        self.assertEqual(self.roots, [os.path.splitdrive(self.home.upper())[0] + '\\'])  # checked as any target is
        self.assertFalse(os.path.exists(far))

    def test_the_index_on_c_goes_to_its_old_folder_when_that_is_back_and_empty_as_to_any_other(self):
        far = os.path.join(self.root, 'far')
        os.makedirs(far)
        self.full_home()
        crypto.set_fields(self.settings, {'indexDir': far})
        self.write(self.mark, far)
        want = counts(self.src)
        out = self.move(far, where=Where(self.src, far, True, None))
        self.assertEqual((out['done'], out['notes']), (True, []))  # Yes: the copy on C: goes
        self.assertEqual(counts(self.new_db(far)), want)
        self.assertEqual(self.fields(), {'language': 'ru', 'indexDir': far})
        self.assertEqual(sorted(os.listdir(self.home)), ['settings.json', 'settings.json.settings.lock'])  # the index, the mark and the rest of the temporary copy
        self.assertIsNone(self.old_copy(self.new_db(far)))

    def test_a_temporary_copy_that_is_kept_is_only_an_old_copy_with_no_mark(self):
        far = os.path.join(self.root, 'far')
        self.full_home()
        crypto.set_fields(self.settings, {'indexDir': far})
        self.write(self.mark, far)
        self.move(far, where=Where(self.src, far, True, None), ui=FakeUI([False]))
        self.assertTrue(os.path.exists(self.src))
        self.assertFalse(os.path.exists(self.mark))
        self.assertEqual(self.old_copy(self.new_db(far)), self.home)

    def test_the_forgets_of_the_moved_index_are_kept_at_home_at_once_and_survive_the_deletion_of_the_old_copy(self):
        self.full_home()
        with contextlib.closing(memdb.connect(self.src)) as conn:
            self.assertEqual(memdb.forget(conn, 'S', 1), 1)
        self.move()  # Yes
        with open(os.path.join(self.home, indexdir.FORGETS), encoding='utf-8') as f:
            self.assertEqual(len(json.load(f)), 1)
        self.assertEqual(sorted(os.listdir(self.home)), [indexdir.FORGETS, 'settings.json', 'settings.json.settings.lock'])

    def test_a_mark_left_by_a_short_outage_does_not_turn_a_kept_old_copy_into_a_temporary_index(self):
        far1, far2 = (os.path.join(self.root, n) for n in ('far1', 'far2'))
        crypto.set_fields(self.settings, {'indexDir': far1})
        self.assertTrue(resolve(self.home, self.free).fallback)  # an outage in which no index was made (last-turn, compress): only the mark is left
        self.index(self.new_db(far1), 'alpha')  # far1 is back with its index
        self.move(self.home, where=resolve(self.home, self.free), ui=FakeUI([False]))  # to C:, and the copy in far1 is kept
        self.assertFalse(os.path.exists(self.mark))
        self.move(far2, where=resolve(self.home, self.free), ui=FakeUI([False]))  # on to far2, and the copy on C: is kept too
        where = resolve(self.home, self.free)
        self.assertEqual(where, Where(self.new_db(far2), far2, False, None))  # no mark: nothing to merge
        self.assertEqual(counts(self.src)['chunks'], 1)

    def test_a_source_that_changed_while_it_was_copied_is_busy_and_nothing_stays_behind(self):
        self.full_home()
        real, seen = encrypt._stamp, []

        def stamp(path):
            seen.append(path)
            return real(path) + (b'x' if seen.count(path) > 1 else b'')  # the second look at a source finds it changed

        before = self.tree(self.home)
        with mock.patch.object(encrypt, '_stamp', stamp), self.assertRaises(ValueError) as e:
            self.move()
        self.assertEqual(str(e.exception), t('index_dir_busy'))
        self.assertEqual(self.tree(self.home), before)
        self.assertEqual(os.listdir(self.target), [])  # no .cg-move, no index, and no handoffs or job.xml: "nothing was changed" is true
        self.assertEqual((self.fields(), self.ui.asked, crypto.INDEX_DIRS), ({'language': 'ru'}, [], set()))
        self.assertTrue(self.move()['done'])  # and a try that finds it quiet goes through

    def late(self, text):
        """A chat that began before the move saves `text` in the index in the home folder."""
        with contextlib.closing(memdb.connect(self.src)) as conn:
            put(conn, 'S', text, kind='lesson', pos=9)

    def has(self, db, text):
        with contextlib.closing(memdb.connect(db)) as conn:
            return text in texts_of(conn)

    def test_a_lesson_saved_while_the_handoffs_are_copied_stops_the_move_before_the_switch(self):
        self.full_home()
        real = indexdir._copy_extras
        with mock.patch.object(indexdir, '_copy_extras', lambda *a: (real(*a), self.late('late lesson'))), self.assertRaises(ValueError) as e:
            self.move()
        self.assertEqual(str(e.exception), t('index_dir_busy'))
        self.assertEqual((os.listdir(self.target), self.fields(), self.ui.asked), ([], {'language': 'ru'}, []))  # "nothing was changed" is true
        self.assertTrue(self.move()['done'])
        self.assertTrue(self.has(self.new_db(), 'late lesson'))

    def test_a_lesson_saved_after_the_last_look_keeps_the_old_copy_whatever_the_answer_and_says_so(self):
        for yes in (True, False):
            with self.subTest(yes=yes):
                self.make_home(os.path.join(self.root, 'home%d' % yes))
                target = os.path.join(self.root, 'new%d' % yes)
                self.full_home()
                real = crypto.set_fields
                with mock.patch.object(crypto, 'set_fields', lambda *a, **kw: (self.late('late lesson'), real(*a, **kw))):
                    out = self.move(target, ui=FakeUI([yes]))
                self.assertEqual((out['done'], out['notes']), (True, [t('index_old_changed', dir=self.home)]))
                self.assertEqual((self.has(self.src, 'late lesson'), self.has(self.new_db(target), 'late lesson')), (True, False))
                self.assertEqual(self.old_copy(self.new_db(target)), self.home)  # /al-health goes on naming it

    def test_a_handoff_written_after_the_copy_is_not_deleted_with_the_old_copy(self):
        self.full_home()
        ui = FakeUI()
        ui.confirm = lambda *a, **kw: self.write(os.path.join(self.home, 'handoffs', 'S2.md'), 'late') or True
        self.move(ui=ui)
        self.assertEqual(sorted(os.listdir(os.path.join(self.target, 'handoffs'))), ['S1.md', 'S2.md'])
        self.assertFalse(os.path.exists(os.path.join(self.home, 'handoffs')))

    def test_an_old_copy_on_a_disk_that_is_away_is_not_taken_for_deleted(self):
        self.full_home()
        old, far = os.path.join(self.root, 'old'), os.path.join(self.root, 'away')
        self.index(self.new_db(old), 'alpha')
        with contextlib.closing(memdb.connect(self.src)) as conn:
            conn.execute("INSERT INTO meta VALUES('old_copy', ?)", (old,))
        os.rename(old, far)  # the disk is unplugged
        out = self.move(self.home)
        self.assertEqual((out['notes'], self.ui.asked), ([t('index_dir_here', dir=self.home), t('index_old_away', dir=old)], []))
        self.assertEqual(self.old_copy(self.src), old)
        os.rename(far, old)
        ui = FakeUI()
        ui.confirm = lambda *a, **kw: os.rename(old, far) or True  # unplugged while the question stands
        self.assertEqual(self.move(self.home, ui=ui)['notes'][1:], [t('index_old_busy', dir=old)])
        os.rename(far, old)
        os.remove(self.new_db(old))  # deleted by hand: nothing to ask about, and the line goes
        self.assertEqual(self.move(self.home)['notes'], [t('index_dir_here', dir=self.home)])
        self.assertEqual((self.ui.asked, self.old_copy(self.src)), ([], None))

    def test_an_old_copy_deleted_by_hand_while_the_question_stands_is_no_failure(self):
        self.full_home()
        ui = FakeUI()
        ui.confirm = lambda *a, **kw: os.remove(self.src) or True
        self.assertEqual(self.move(ui=ui)['notes'], [])
        self.assertIsNone(self.old_copy(self.new_db()))

    def test_an_encrypted_index_moves_and_opens_in_the_target_with_the_key_of_the_home_settings(self):
        key = secrets.token_bytes(32)
        self.full_home(key)
        crypto.save_key(self.settings, key)
        want = {n: counts(os.path.join(self.home, n), key) for n in ('index.db', 'index.before-stage2.db')}
        out = self.move(key=key, ui=FakeUI([False]))
        self.assertTrue(out['done'])
        for name, rows in want.items():
            path = os.path.join(self.target, name)
            self.assertTrue(crypto.is_encrypted(path))
            self.assertEqual(counts(path, key), rows)
            with contextlib.closing(crypto.open_db(path, key, page=crypto.INDEX_PAGE)) as conn:
                self.assertEqual(conn.execute('PRAGMA cipher_page_size').fetchone(), ('16384',))
        self.assertEqual(crypto.settings_path(self.new_db()), self.settings)  # the folder is registered: the key is looked for at home
        self.assertEqual(self.old_copy(self.new_db()), self.home)  # and the mod opens it its own way
        self.assertEqual(crypto.load_key(self.settings), key)

    def test_an_encrypted_index_with_no_key_is_refused_and_nothing_changes(self):
        key = secrets.token_bytes(32)
        self.full_home(key)
        before = self.tree(self.home)
        with self.assertRaises(ValueError) as e:
            self.move()
        self.assertEqual(str(e.exception), t('key_missing'))
        self.assertEqual(self.tree(self.home), before)
        self.assertFalse(os.path.exists(self.target))

    def efs_home(self):
        """full_home in a home folder that EFS holds from the start (the files are born encrypted, as `/al-encrypt on` leaves them), with a key."""
        crypto.efs_encrypt(self.home)
        self.full_home()
        key = secrets.token_bytes(32)
        crypto.save_key(self.settings, key, 'cryptography', 'efs')
        return key

    def test_move_efs_index(self):  # the target folder is encrypted before anything is copied into it: only what is born there is under EFS
        key = self.efs_home()
        want = {n: counts(os.path.join(self.home, n)) for n in ('index.db', 'index.before-stage2.db')}
        self.assertTrue(all(crypto.efs_on(os.path.join(self.home, *p)) for p in (('index.db',), ('handoffs', 'S1.md'), ('job.xml',))))
        out = self.move(key=key, ui=FakeUI([False]))
        self.assertTrue(out['done'])
        for name, rows in want.items():
            self.assertEqual(counts(os.path.join(self.target, name)), rows)
        for p in ((), ('index.db',), ('index.before-stage2.db',), ('handoffs',), ('handoffs', 'S1.md'), ('job.xml',)):
            self.assertTrue(crypto.efs_on(os.path.join(self.target, *p)), p)
        self.assertEqual(sorted(os.listdir(self.target)), ['handoffs', 'index.before-stage2.db', 'index.db', 'job.xml'])  # no .cg-move
        self.assertEqual(self.fields()['indexDir'], self.target)

    def test_a_move_with_no_index_under_efs_makes_the_empty_one_in_an_encrypted_folder(self):  # EFS is told by the folder of the settings alone
        crypto.efs_encrypt(self.home)
        self.assertTrue(self.move()['done'])
        self.assertEqual([crypto.efs_on(p) for p in (self.target, self.new_db())], [True, True])
        self.assertFalse(crypto.is_encrypted(self.new_db()))

    def test_move_efs_to_volume_without_efs_refused(self):
        self.efs_home()
        before, was = self.tree(self.home), self.fields()
        no_drive = OSError(0, 'The device is not ready', None, 21)  # a drive that is not ready: told, never a traceback
        for patch, text in ((mock.patch.object(crypto, 'efs_supported', return_value=False), t('index_dir_no_efs', dir=self.target)),
                            (mock.patch.object(crypto, 'efs_supported', side_effect=no_drive), t('efs_failed', dir=self.target, e=no_drive))):
            with patch as supported, self.assertRaises(ValueError) as e:
                self.move()
            supported.assert_called_once_with(self.target)
            self.assertEqual(str(e.exception), text)
            self.assertFalse(os.path.exists(self.target))  # no folder, no copy
            self.assertEqual((self.tree(self.home), self.fields()), (before, was))  # indexDir is not there
            self.assertEqual(crypto.INDEX_DIRS, set())

    def test_move_efs_into_a_folder_with_files_of_the_owner_is_refused_before_anything_is_copied(self):  # `on` and `off` would walk and change them
        self.efs_home()
        report = os.path.join(self.target, 'report.txt')
        self.write(report, 'the owner\'s file')
        before, was = self.tree(self.home, self.target), self.fields()
        with self.assertRaises(ValueError) as e:
            self.move()
        self.assertEqual(str(e.exception), t('efs_foreign_files', dir=self.target))
        self.assertEqual((self.tree(self.home, self.target), self.fields()), (before, was))  # no .cg-move, no index, indexDir is not there
        self.assertEqual((crypto.efs_on(self.target), crypto.efs_on(report), crypto.INDEX_DIRS), (False, False, set()))
        os.remove(report)  # a folder of its own, with the names of the mod only, is no refusal
        self.write(os.path.join(self.target, 'handoffs', 'other.md'))
        self.write(os.path.join(self.target, 'job.xml'), '<Task/>')  # byte for byte what the move writes
        self.assertTrue(self.move(ui=FakeUI([False]))['done'])

    def test_move_efs_needs_no_volume_check_without_efs(self):  # a plain index moves to a volume that has no EFS, as it always did
        self.full_home()
        with mock.patch.object(crypto, 'efs_supported', side_effect=AssertionError) as supported:
            self.assertTrue(self.move(ui=FakeUI([False]))['done'])
        supported.assert_not_called()
        self.assertFalse(crypto.efs_on(self.target))

    def test_a_refusal_of_efs_on_the_target_is_told_and_leaves_nothing_behind(self):
        self.efs_home()
        before, was = self.tree(self.home), self.fields()
        err = OSError(0, 'The request is not supported', None, 50)
        nested = os.path.join(self.root, 'a', 'b', 'new')
        with mock.patch.object(crypto, 'efs_encrypt', side_effect=err), self.assertRaises(ValueError) as e:
            self.move(nested)
        self.assertEqual(str(e.exception), t('efs_failed', dir=nested, e=err))
        self.assertFalse(os.path.exists(os.path.join(self.root, 'a')))  # the folders this move made go again, up to the first that was there
        os.makedirs(self.target)
        with mock.patch.object(crypto, 'efs_encrypt', side_effect=err), self.assertRaises(ValueError):
            self.move()
        self.assertEqual(os.listdir(self.target), [])  # a folder that was there is not ours to remove, and no index is in it
        self.assertEqual((self.tree(self.home), self.fields()), (before, was))  # indexDir is not there

    def test_move_efs_into_a_target_with_plain_paths_encrypts_them_before_they_are_written(self):  # an old try, or the owner's own folder
        key = self.efs_home()
        old = [('handoffs', 'S1.md'), ('job.xml',), ('index.db.cg-move',)]  # what the move writes to, plain and there already
        for p, text in zip(old, ('handoff', '<Task/>', 'plain')):  # byte for byte ours, else the move is refused
            self.write(os.path.join(self.target, *p), text)
        self.write(os.path.join(self.target, 'handoffs', 'other.md'), 'not ours')
        self.assertFalse(any(crypto.efs_on(os.path.join(self.target, *p)) for p in [(), ('handoffs',), *old]))
        writes = []  # (file, whether it was there, whether EFS held it) at the moment the write begins

        def spy(real):
            def write(src, dest, *args, **kw):
                writes.append((os.path.relpath(dest, self.target), os.path.exists(dest), crypto.efs_on(dest)))
                return real(src, dest, *args, **kw)
            return write

        with mock.patch('shutil.copyfile', spy(shutil.copyfile)), mock.patch.object(indexdir, '_copyfile', spy(indexdir._copyfile)):
            self.assertTrue(self.move(key=key, ui=FakeUI([False]))['done'])
        self.assertEqual(sorted(writes), [('handoffs\\S1.md', True, True),('index.before-stage2.db.cg-move', False, False), ('index.db.cg-move', True, True), ('job.xml', True, True)])
        for p in [(), ('handoffs',), ('handoffs', 'S1.md'), ('job.xml',), ('index.db',), ('index.before-stage2.db',)]:
            self.assertTrue(crypto.efs_on(os.path.join(self.target, *p)), p)  # a file that is replaced or written over is not plain any more
        for name, text in (('handoffs\\S1.md', 'handoff'), ('job.xml', '<Task/>'), ('handoffs\\other.md', 'not ours')):
            with open(os.path.join(self.target, name), encoding='utf-8') as f:
                self.assertEqual(f.read(), text)
        self.assertFalse(crypto.efs_on(os.path.join(self.target, 'handoffs', 'other.md')))  # a file the move never writes is left as it is

    def test_a_target_inside_the_old_folder_is_not_hit_by_the_deletion(self):
        self.full_home()
        for name in ('notes.txt', 'other\\keep.txt'):
            self.write(os.path.join(self.home, name))
        inside = os.path.join(self.home, 'D-copy')
        self.move(inside)  # Yes
        self.assertEqual(sorted(os.listdir(self.home)), ['D-copy', 'notes.txt', 'other', 'settings.json', 'settings.json.settings.lock'])
        self.assertEqual(counts(self.new_db(inside))['chunks'], 2)
        self.assertIsNone(self.old_copy(self.new_db(inside)))

    def test_a_target_inside_the_handoffs_of_the_old_folder_keeps_its_index(self):  # the handoff files go, the folder they are in is not walked
        self.full_home()
        inside = os.path.join(self.home, 'handoffs')
        self.move(inside)
        self.assertEqual(counts(self.new_db(inside))['chunks'], 2)
        self.assertFalse(os.path.exists(os.path.join(inside, 'S1.md')))
        with open(os.path.join(inside, 'handoffs', 'S1.md'), encoding='utf-8') as f:  # its copy beside the new index
            self.assertEqual(f.read(), 'handoff')

    def test_the_old_folder_inside_the_target_loses_its_files_and_the_target_keeps_all_else(self):
        outer = os.path.join(self.root, 'outer')
        self.make_home(os.path.join(outer, 'home'))
        self.full_home()
        self.write(os.path.join(outer, 'mine.txt'))
        self.move(outer)
        self.assertEqual(sorted(os.listdir(outer)), ['handoffs', 'home', 'index.before-stage2.db', 'index.db', 'job.xml', 'mine.txt'])
        self.assertEqual(sorted(os.listdir(self.home)), ['settings.json', 'settings.json.settings.lock'])
        self.assertEqual(counts(self.new_db(outer))['chunks'], 2)

    def test_a_move_is_refused_where_it_would_write_over_a_file_of_the_owner(self):
        self.full_home()
        for name in (('job.xml',), ('handoffs', 'S1.md')):
            path = os.path.join(self.target, *name)
            self.write(path, 'OWNER')
            before = self.tree(self.home, self.target)
            with self.assertRaises(ValueError) as e:
                self.move()
            self.assertEqual(str(e.exception), t('index_dir_foreign', dir=self.target))
            self.assertEqual(self.tree(self.home, self.target), before)
            os.remove(path)

    def test_the_old_copy_is_deleted_without_the_owners_files_in_its_folder(self):
        self.full_home()
        os.remove(os.path.join(self.home, 'job.xml'))
        note, job = os.path.join(self.target, 'handoffs', 'to-anna.md'), os.path.join(self.target, 'job.xml')
        self.write(note, 'OWNER NOTE')
        self.write(job, 'OWNER JOB')
        self.move()
        sent = os.path.join(self.target, 'handoffs', '0f8fad5b-d9cb-469f-a165-70867728950e.sent')
        self.write(sent)
        other = os.path.join(self.root, 'third')
        self.move(other, where=resolve(self.home, self.free))  # Yes to "delete the old copy"
        self.assertEqual([os.path.exists(p) for p in (note, job, sent, os.path.join(self.target, 'index.db'))], [True, True, False, False])

    def test_the_old_copy_goes_with_the_job_file_of_the_mod(self):
        self.full_home()
        with open(os.path.join(self.home, 'job.xml'), 'w', encoding='utf-16') as f:
            f.write(jobs.task_xml('pythonw.exe', '"C:\\x\\cg.py" maintain', 30, datetime.datetime(2026, 1, 1)))
        self.move(ui=FakeUI([False]))
        self.move(os.path.join(self.root, 'third'), where=resolve(self.home, self.free))
        self.assertFalse(os.path.exists(os.path.join(self.target, 'job.xml')))

    def test_a_file_of_the_old_copy_in_use_stays_with_a_note_and_the_repeat_deletes_the_rest(self):
        self.full_home()
        job = os.path.join(self.home, 'job.xml')
        with open(job, encoding='utf-8'):  # a program that holds it: Windows will not delete it
            out = self.move()
            self.assertEqual(out['notes'], [t('index_old_busy', dir=self.home)])
            self.assertEqual(sorted(os.listdir(self.home)), ['job.xml', 'settings.json', 'settings.json.settings.lock'])
            self.assertEqual(self.old_copy(self.new_db()), self.home)  # the note stays while a file does
        out = self.move(where=resolve(self.home, self.free))
        self.assertEqual(out['notes'], [t('index_dir_here', dir=self.target)])
        self.assertEqual(sorted(os.listdir(self.home)), ['settings.json', 'settings.json.settings.lock'])
        self.assertIsNone(self.old_copy(self.new_db()))

    def test_the_locks_are_given_back_after_the_switch_and_on_a_refusal(self):
        self.full_home()
        take = lambda: [memdb.lock(self.src, name, 0) for name in indexdir.LOCKS]
        self.kind = 4
        with self.assertRaises(ValueError):
            self.move(locks=take())
        for lock in take():  # none is kept: all three can be taken again
            lock.close()
        self.kind = 3
        locks = take()
        self.move(locks=locks)
        for lock in locks:  # closed, so the lock files could be deleted
            with self.assertRaises(sqlite3.ProgrammingError):
                lock.execute('SELECT 1')
        self.assertFalse(any(os.path.exists('%s.%s.lock' % (self.src, name)) for name in indexdir.LOCKS))

    def test_the_locks_are_given_back_when_the_copy_fails_too(self):
        self.full_home()
        locks = [memdb.lock(self.src, name, 0) for name in indexdir.LOCKS]
        with mock.patch.object(crypto, 'set_fields', side_effect=OSError('cut')), self.assertRaises(OSError):
            self.move(locks=locks)
        for lock in locks:
            with self.assertRaises(sqlite3.ProgrammingError):
                lock.execute('SELECT 1')

    def test_a_move_waits_while_the_temporary_index_on_c_is_not_merged_and_changes_nothing(self):
        self.full_home()
        self.move(ui=FakeUI([False]))  # No: the old copy stays in home, and the index in the target notes it
        os.rename(self.target, self.target + '-away')  # the disk is away: the old copy stands in for the folder
        where = resolve(self.home, self.free)
        self.assertTrue(where.fallback)
        with contextlib.closing(memdb.connect(where.db)) as conn:
            put(conn, 'S', 'only on C', pos=9)
        self.write(os.path.join(self.home, 'handoffs', 'S2.md'), 'unmerged')
        os.rename(self.target + '-away', self.target)  # back, and its merge did not run (a lock was held) or failed
        where = resolve(self.home, self.free)
        self.assertEqual((where.configured, where.merge_from), (self.target, self.src))
        asked = list(self.asked)
        for target in (self.target, self.home, self.target.upper() + '\\'):  # "here", the home folder, "here" written another way
            with self.subTest(target):
                before = self.tree(self.home, self.target)
                with self.assertRaises(ValueError) as e:
                    self.move(target, where=where, ui=FakeUI([True]))
                self.assertEqual(str(e.exception), t('index_dir_merge_pending', dir=self.target, home=self.home))
                self.assertEqual((self.ui.asked, self.tree(self.home, self.target)), ([], before))  # no question, not a byte changed
                self.assertTrue(all(os.path.exists(p) for p in (self.src, self.mark, os.path.join(self.home, 'handoffs', 'S2.md'))))
        with contextlib.closing(memdb.connect(self.src)) as conn:
            self.assertIn('only on C', texts_of(conn))
        self.assertEqual(self.fields()['indexDir'], self.target)
        self.assertEqual(self.asked, asked)  # not even the free space was looked at
        self.assertTrue(merge_back(where, None))  # the next run merges them, and then the command goes through
        out = self.move(self.home, where=resolve(self.home, self.free), ui=FakeUI([False]))
        self.assertTrue(out['done'])
        with contextlib.closing(memdb.connect(self.src)) as conn:
            self.assertEqual(texts_of(conn), ['alpha', 'beta', 'only on C'])

    def test_the_lock_byte_page_is_the_size_the_connection_reports(self):  # 4096 for a plain index, the 16 KB of an encrypted one
        for key, page in ((None, 4096), (secrets.token_bytes(32), 16384)):
            with self.subTest(page):
                folder = os.path.join(self.root, 'k%d' % page)
                self.make_home(folder)
                self.full_home(key)
                if key:
                    crypto.save_key(self.settings, key)
                with mock.patch.object(indexdir, '_copyfile', wraps=indexdir._copyfile) as copyfile:
                    self.move(os.path.join(folder, 'new'), key=key)
                self.assertEqual([c[0][2] for c in copyfile.call_args_list], [page, page])

    def test_the_settings_are_read_before_anything_is_copied(self):
        self.full_home()
        with open(self.settings, 'w') as f:
            f.write('{ "indexDir": ')
        with self.assertRaises(crypto.SettingsBroken):
            self.move()
        self.assertFalse(os.path.exists(self.target))

    def test_a_journal_in_the_target_is_a_foreign_index_too(self):
        self.full_home()
        for name in ('index.db-journal', 'index.before-stage2.db-journal'):
            with self.subTest(name):
                shutil.rmtree(self.target, ignore_errors=True)
                self.write(os.path.join(self.target, name))
                before = self.tree(self.home, self.target)
                with self.assertRaises(ValueError) as e:
                    self.move()
                self.assertEqual(str(e.exception), t('index_dir_foreign', dir=self.target))
                self.assertEqual(self.tree(self.home, self.target), before)

    def test_a_copy_that_counts_differently_is_refused(self):
        self.full_home()
        with mock.patch.object(encrypt, '_counts', side_effect=[{'chunks': 2}, {'chunks': 1}]), self.assertRaises(ValueError) as e:
            indexdir._copy(self.src, self.src + '.cg-move', None)
        self.assertEqual(str(e.exception), t('encrypt_copy_differs', path=self.src))

    def test_a_locked_index_after_the_switch_is_not_called_busy(self):
        self.full_home()
        with mock.patch.object(indexdir, '_drop_old', side_effect=sqlite3.OperationalError('database is locked')), self.assertRaises(ValueError) as e:
            self.move()
        self.assertEqual(str(e.exception), t('index_dir_locked_after', dir=self.target))
        self.assertEqual(self.fields()['indexDir'], self.target)
        with mock.patch.object(indexdir, '_drop_old', side_effect=sqlite3.OperationalError('disk I/O error')), self.assertRaises(sqlite3.OperationalError):
            self.move(where=resolve(self.home, self.free))  # any other failure stays what it is

    def test_a_locked_index_between_the_setting_and_the_end_of_the_switch_is_not_called_busy(self):
        self.full_home()
        with mock.patch.object(indexdir, '_set_old', side_effect=sqlite3.OperationalError('database is locked')), self.assertRaises(ValueError) as e:
            self.move()
        self.assertEqual(str(e.exception), t('index_dir_locked_after', dir=self.target))
        self.assertEqual(self.fields()['indexDir'], self.target)
        self.move(where=Where(self.new_db(), None, False, None))  # a run with --db: the index at home may be the one in use, and is not offered
        self.assertEqual(self.ui.asked, [])
        where = resolve(self.home, self.free)  # the repeat asks, as that text says, though no line names the old copy
        self.assertEqual(self.move(where=where, ui=FakeUI([False]))['notes'], [t('index_dir_here', dir=self.target), t('index_old_kept', dir=self.home)])
        self.assertEqual((self.ui.asked, self.old_copy(self.new_db())), ([t('dlg_delete_old_index', dir=self.home)], self.home))
        self.assertEqual(self.move(where=where)['notes'], [t('index_dir_here', dir=self.target)])
        self.assertEqual((len(self.ui.asked), os.path.exists(self.src), self.old_copy(self.new_db())), (1, False, None))

    def test_a_locked_index_on_the_here_path_is_busy_because_nothing_moved(self):
        self.full_home()
        self.move(ui=FakeUI([False]))
        where = resolve(self.home, self.free)
        with mock.patch.object(memdb, 'connect', side_effect=sqlite3.OperationalError('database is locked')), self.assertRaises(sqlite3.OperationalError):
            self.move(where=where)  # not turned into "moved": cg.py makes it the true busy

    def test_a_journal_alone_in_the_folder_of_an_old_copy_is_a_foreign_index(self):
        self.full_home()
        self.move(ui=FakeUI([False]))
        self.write(os.path.join(self.home, 'index.db-journal'))
        os.remove(self.src)
        os.remove(os.path.join(self.home, 'index.before-stage2.db'))
        with self.assertRaises(ValueError) as e:
            self.move(self.home, where=resolve(self.home, self.free))
        self.assertEqual(str(e.exception), t('index_dir_foreign', dir=self.home))

    def test_the_box_about_the_old_copy_has_its_own_title(self):
        self.full_home()
        self.move(ui=FakeUI([False]))
        self.assertEqual(self.ui.titles, [t('dlg_title_index_dir')])
        with mock.patch.object(dialogs, '_box', return_value=dialogs.IDYES) as box:
            self.assertTrue(dialogs.WindowsUI().confirm('q', 'The title'))
        self.assertEqual(box.call_args.kwargs['title'], 'The title')

    def test_every_old_copy_left_is_kept_listed_and_asked_about(self):
        self.full_home()
        b, c = (os.path.join(self.root, n) for n in ('b', 'c'))
        self.move(b, ui=FakeUI([False]))
        self.move(c, where=resolve(self.home, self.free), ui=FakeUI([False]))  # b is left too, and the first old copy is not forgotten
        self.assertEqual(self.old_copy(self.new_db(c)).splitlines(), [self.home, b])
        with contextlib.closing(memdb.connect(self.new_db(c))) as conn:
            self.assertEqual(indexdir.status(conn, Where(self.new_db(c), c, False, None))['notes'], [t('index_old_copy', dir=self.home), t('index_old_copy', dir=b)])
        out = self.move(c, where=resolve(self.home, self.free), ui=FakeUI([True, False]))  # "here" asks about each: Yes to the first, No to the second
        self.assertEqual(self.ui.asked, [t('dlg_delete_old_index', dir=self.home), t('dlg_delete_old_index', dir=b)])
        self.assertEqual(out['notes'], [t('index_dir_here', dir=c), t('index_old_kept', dir=b)])
        self.assertEqual((os.path.exists(self.src), os.path.exists(self.new_db(b))), (False, True))
        self.assertEqual(self.old_copy(self.new_db(c)), b)

    def test_a_third_folder_while_c_stands_in_says_the_index_of_the_earlier_folder_is_left(self):
        far = os.path.join(self.root, 'far')
        self.full_home()
        crypto.set_fields(self.settings, {'indexDir': far})
        self.write(self.mark, far)
        out = self.move(where=Where(self.src, far, True, None))
        self.assertEqual(out['notes'], [t('index_dir_left_behind', dir=far)])

    def test_back_to_the_folder_of_an_old_copy_says_so_and_what_to_do(self):
        self.full_home()
        self.move(ui=FakeUI([False]))
        before = self.tree(self.home, self.target)
        with self.assertRaises(ValueError) as e:
            self.move(self.home.upper(), where=resolve(self.home, self.free))
        self.assertEqual(str(e.exception), t('index_dir_old_copy_there', dir=self.home.upper(), cur=self.target))
        self.assertEqual(self.tree(self.home, self.target), before)


class ForgetsFileTest(unittest.TestCase):
    """The file of forget keys in the home folder: written from the index in a folder, read by the index that stands in for it."""

    def setUp(self):
        use_lang(self, 'en')
        d = tempfile.TemporaryDirectory()
        self.addCleanup(d.cleanup)
        self.home, self.far = (os.path.join(d.name, n) for n in ('home', 'far'))
        os.makedirs(self.home)
        self.file, self.db, self.standin = os.path.join(self.home, indexdir.FORGETS), os.path.join(self.far, 'index.db'), os.path.join(self.home, 'index.db')
        patch = mock.patch.object(crypto, 'HOME_DIR', self.home)
        patch.start()
        self.addCleanup(patch.stop)

    def forget(self, db, *texts):
        """An index at `db` with these records, all forgotten; their keys."""
        with contextlib.closing(memdb.connect(db)) as conn:
            for i, text in enumerate(texts):
                put(conn, 'S', text, pos=i + 1)
            keys = [key_of(conn, text) for text in texts]
            for i in range(len(texts)):
                memdb.forget(conn, 'S', i + 1)
        return keys

    def kept(self):
        with open(self.file, 'rb') as f:
            return f.read()

    def test_the_keys_of_the_index_in_the_folder_are_kept_at_home_without_any_text_and_only_added_to(self):
        a = self.forget(self.db, 'secret one')
        indexdir.keep_forgets(self.db)
        self.assertEqual([tuple(k) for k in json.loads(self.kept())], a)
        self.assertNotIn(b'secret', self.kept())
        with mock.patch.object(crypto, 'atomic_write') as write:
            indexdir.keep_forgets(self.db)  # nothing new: nothing is written
        write.assert_not_called()
        other = self.forget(os.path.join(self.far, 'other', 'index.db'), 'secret two')
        indexdir.keep_forgets(os.path.join(self.far, 'other', 'index.db'))  # another index in a folder: its keys join, none goes
        self.assertEqual(sorted(tuple(k) for k in json.loads(self.kept())), sorted(a + other))
        self.assertFalse(os.path.exists(self.file + '.cg-tmp'))

    def test_an_index_that_forgot_nothing_makes_no_file(self):
        memdb.connect(self.db).close()
        indexdir.keep_forgets(self.db)
        self.assertFalse(os.path.exists(self.file))

    def test_the_stand_in_index_forgets_the_keys_whatever_it_has_or_lacks_and_sends_nothing(self):
        (key,) = self.forget(self.db, 'secret one')
        indexdir.keep_forgets(self.db)
        with contextlib.closing(memdb.connect(self.standin)) as conn:
            put(conn, 'S', 'secret one', vec=REAL)
            put(conn, 'S', 'other', pos=2)
        indexdir.apply_forgets(self.standin)
        indexdir.apply_forgets(self.standin)  # a second time changes nothing
        with contextlib.closing(memdb.connect(self.standin)) as conn:
            self.assertEqual(texts_of(conn), ['other'])
            self.assertEqual(conn.execute('SELECT count(*) FROM vecs').fetchone(), (0,))
            self.assertEqual(conn.execute('SELECT conv, cls, hash, n FROM forgotten').fetchall(), [key])
            self.assertEqual(conn.execute('SELECT count(*) FROM outbox').fetchone(), (0,))

    def test_the_stand_in_index_forgets_the_text_under_every_conv(self):
        self.forget(self.db, 'secret one')
        indexdir.keep_forgets(self.db)
        with contextlib.closing(memdb.connect(self.standin)) as conn:
            put(conn, 'T', 'secret one', pos=7)  # a conv the index in the folder never had
            put(conn, 'T', 'other', pos=8)
        indexdir.apply_forgets(self.standin)
        with contextlib.closing(memdb.connect(self.standin)) as conn:
            self.assertEqual((texts_of(conn), conn.execute('SELECT count(*) FROM forgotten').fetchone()), (['other'], (2,)))

    def test_a_file_that_is_missing_or_cannot_be_read_is_no_forget_and_no_error_and_makes_no_index(self):
        for raw in (None, b'', b'{', b'\xff\xfe', b'{"a": 1}', b'[1]', b'[["a", "b", "c"]]', b'[["a", ["b"], "c", 1]]', b'null'):
            with self.subTest(raw=raw):
                if raw is None:
                    if os.path.exists(self.file):
                        os.remove(self.file)
                else:
                    with open(self.file, 'wb') as f:
                        f.write(raw)
                indexdir.apply_forgets(self.standin)
                self.assertFalse(os.path.exists(self.standin))
        (key,) = self.forget(self.db, 'secret one')
        indexdir.keep_forgets(self.db)  # and the next run writes it anew
        self.assertEqual([tuple(k) for k in json.loads(self.kept())], [key])

    def test_a_forget_read_in_our_own_open_history_is_marked_and_never_taken_by_the_index_in_its_folder(self):
        (heard, own) = self.forget(self.db, 'planted maybe', 'secret one')
        with contextlib.closing(memdb.connect(self.db)) as conn:
            memdb.add_history_texts(conn, [heard[1:3]])
            conn.commit()
        indexdir.keep_forgets(self.db)
        self.assertEqual(sorted(json.loads(self.kept())), sorted([[*heard, indexdir.HEARD], list(own)]))
        main = os.path.join(self.far, 'main', 'index.db')
        with contextlib.closing(memdb.connect(main)) as conn:
            put(conn, 'S', 'planted maybe')
            put(conn, 'S', 'secret one', pos=2)
        indexdir.apply_forgets(main, push=True)
        with contextlib.closing(memdb.connect(main)) as conn:
            self.assertEqual((texts_of(conn), conn.execute('SELECT conv, cls, hash, n FROM forgotten').fetchall()), (['planted maybe'], [own]))
            self.assertEqual(memdb.history_texts(conn), set())
        indexdir.apply_forgets(self.standin)  # a stand-in forgets both, and keeps the mark
        with contextlib.closing(memdb.connect(self.standin)) as conn:
            self.assertEqual(sorted(conn.execute('SELECT conv, cls, hash, n FROM forgotten').fetchall()), sorted([heard, own]))
            self.assertEqual(memdb.history_texts(conn), {(c, heard[2]) for c in ('owner', 'task')})

    def test_a_marked_key_of_a_text_forgotten_before_leaves_that_forget_trusted(self):
        # the stand-in forgot the text itself, or the file holds an unmarked key of it too: the mark does not demote that forget
        (own,) = self.forget(self.db, 'secret one')
        (other,) = self.forget(os.path.join(self.far, 'other', 'index.db'), 'secret two')
        with open(self.file, 'w') as f:
            json.dump([['X', *own[1:], indexdir.HEARD], ['Y', *other[1:], indexdir.HEARD], ['Z', *other[1:]]], f)
        with contextlib.closing(memdb.connect(self.standin)) as conn:
            put(conn, 'S', 'secret one')
            memdb.forget(conn, 'S', 1)
        indexdir.apply_forgets(self.standin)
        with contextlib.closing(memdb.connect(self.standin)) as conn:
            self.assertEqual(conn.execute('SELECT count(*) FROM forgotten').fetchone(), (4,))
            self.assertEqual(memdb.history_texts(conn), set())

    def test_a_marked_key_leaves_the_forget_of_the_text_in_the_transcript_of_a_helper_trusted(self):  # there the owner's words are a task
        one, two = (memdb.text_hash(x) for x in ('secret one', 'secret two'))
        with open(self.file, 'w') as f:
            json.dump([['X', 'owner', one, 0, indexdir.HEARD], ['Y', 'owner', two, 0, indexdir.HEARD], ['agent-2', 'task', two, 0]], f)
        with contextlib.closing(memdb.connect(self.standin)) as conn:
            put(conn, 'agent-1', 'secret one', kind='task')
            memdb.forget(conn, 'agent-1', 1)
        indexdir.apply_forgets(self.standin)
        with contextlib.closing(memdb.connect(self.standin)) as conn:
            self.assertEqual(memdb.history_texts(conn), set())

    def test_a_file_that_cannot_be_written_stops_no_run(self):
        self.forget(self.db, 'secret one')
        with mock.patch.object(crypto, 'atomic_write', side_effect=OSError('disk full')):
            indexdir.keep_forgets(self.db)
        self.assertFalse(os.path.exists(self.file))


class OwnBatchTest(unittest.TestCase):
    """The batches the temporary index put out (as the same computer) are the next ones of the index in its folder: no error, no twin."""

    def test_the_index_in_its_folder_goes_on_with_the_batch_after_the_temporary_ones(self):
        use_lang(self, 'en')
        d = tempfile.TemporaryDirectory()
        self.addCleanup(d.cleanup)
        root, share = d.name, os.path.join(d.name, 'share')
        os.makedirs(share)
        digest = lambda m: None
        stack = contextlib.ExitStack()  # sync goes only through an encrypted folder: the test share's, as Computer.sync takes it
        self.addCleanup(stack.close)
        stack.enter_context(sealing())
        c = Computer(root, share, 'HOMEPC')  # the standard folder: its index is the temporary one
        self.addCleanup(c.close)
        far = os.path.join(root, 'far', 'index.db')
        c.say('conv-a', 'first question', 'first answer')
        d1 = memdb.connect(far, home=c.home)  # the index in its folder, before the disk went away: it put out batch 1
        memdb.update(d1, c.projects, home=c.home)
        self.assertEqual(cgsync.sync(d1, share, c.name, MODEL, 60, None, c.cwd, c.home, digest=digest, **SHARE)['own_batch'], 1)
        d1.close()
        c.say('conv-a', 'second question', 'second answer', mode='ab')  # the disk is away: the standard folder reads, takes batch 1 as its own, puts out batch 2
        c.index()
        out = c.sync(memory=False)
        self.assertEqual((out['errors'], out['pushed'], out['own_batch']), ([], 2, 2))
        c.close()
        with open(os.path.join(os.path.dirname(c.db), MARK), 'w') as f:
            f.write(os.path.dirname(far))
        self.assertEqual(merge_back(Where(far, os.path.dirname(far), False, c.db), None),
                         t('index_merged', dir=os.path.dirname(far), home=os.path.dirname(c.db), n=2))
        d2 = memdb.connect(far, home=c.home)
        self.addCleanup(d2.close)
        self.assertEqual(d2.execute('SELECT last_batch FROM peers WHERE machine = ?', (c.name,)).fetchone(), (2,))
        c.say('conv-a', 'third question', 'third answer', mode='ab')
        self.assertEqual(memdb.update(d2, c.projects, home=c.home)['rows'], 2)  # the new lines only
        out = cgsync.sync(d2, share, c.name, MODEL, 60, None, c.cwd, c.home, digest=digest, **SHARE)
        self.assertEqual((out['errors'], out['pushed'], out['pulled'], out['own_batch']), ([], 2, 0, 3))
        rows = d2.execute('SELECT text FROM chunks').fetchall()
        self.assertEqual((len(rows), len(set(rows))), (6, 6))
        b = Computer(root, share, 'NOTEBOOK')  # another computer reads all three batches: no record twice
        self.addCleanup(b.close)
        self.assertEqual(b.sync(memory=False)['errors'], [])
        self.assertEqual(b.texts(), sorted(r[0] for r in rows))

    def test_a_forget_made_on_the_temporary_index_still_cleans_the_sync_folder_after_the_merge(self):
        for state in ('1', 'old'):  # its restart not begun, or begun and not all out
            with self.subTest(state), tempfile.TemporaryDirectory() as root, sealing():
                share = os.path.join(root, 'share')
                os.makedirs(share)
                c = Computer(root, share, 'HOMEPC')  # the standard folder: its index is the temporary one
                far = os.path.join(root, 'far', 'index.db')
                go = lambda conn, **kw: cgsync.sync(conn, share, c.name, MODEL, 60, None, c.cwd, c.home, digest=lambda m: None, **SHARE)
                c.say('conv-a', *['line %d' % i for i in range(6)])
                with contextlib.closing(memdb.connect(far, home=c.home)) as main:
                    memdb.update(main, c.projects, home=c.home)
                    self.assertEqual(go(main)['errors'], [])
                c.say('conv-b', 'the secret', 'answer')  # the disk is away
                c.index()
                self.assertEqual(c.sync(memory=False)['errors'], [])
                memdb.forget(c.conn, 'conv-b', c.q("SELECT pos FROM chunks WHERE text = 'the secret'"))
                if state == 'old':
                    real, sent = cgsync._write, []

                    def write(*a):
                        if sent:
                            raise OSError('the share went away')
                        sent.append(real(*a) or 1)

                    with mock.patch.object(cgsync, 'BATCH_BYTES', 200), mock.patch.object(cgsync, '_write', write):
                        self.assertTrue(c.sync(memory=False)['errors'])
                self.assertEqual(memdb.meta(c.conn, 'restart_share'), state)
                c.close()
                self.assertGreater(indexdir.absorb(far, c.db, None)['records'], 0)
                with contextlib.closing(memdb.connect(far, home=c.home)) as main:
                    for _ in range(2):
                        self.assertEqual(go(main)['errors'], [])
                    left = sorted(r[0] for r in main.execute('SELECT text FROM chunks'))
                self.assertEqual(os.listdir(os.path.join(share, 'HOMEPC')), ['gen-0002' if state == '1' else 'gen-0003'])  # the batch with the secret is gone
                b = Computer(root, share, 'NOTEBOOK')
                self.assertEqual(b.sync(memory=False)['errors'], [])
                self.assertEqual((b.texts(), 'the secret' in left), (left, False))  # and all the rest is in what stayed
                b.close()


if __name__ == '__main__':
    unittest.main()
