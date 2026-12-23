import gc
import hashlib
import json
import os
import sqlite3
import sys
import tempfile
import unittest
from unittest import mock
import crypto
import memdb
from memdb import connect, cut, expand, owner_count, status, update, word_hits
from test_crypto import deny_read, hold
from texts import t
from transcripts import project_key

TS = '2026-10-13T10:00:00.000Z'
LEAK = 'ключ sk-abcdefghijklmnopqrstuvwx73 тут'  # a secret the import filter masks
KEY = bytes(range(32))
dpapi = unittest.skipUnless(os.name == 'nt', 'DPAPI is Windows only')


def search(conn, query, project=None, limit=8, budget=7000):  # what the recall does of the word hits: the rows beyond `limit` stand in for the repeats cut drops
    return cut(word_hits(conn, query, project, max(limit, 50)), budget, limit)


def owner_line(text, ts=TS, cwd='C:\\a'):
    return dict(type='user', timestamp=ts, cwd=cwd, message={'role': 'user', 'content': text})


def claude_line(text, ts=TS, cwd='C:\\a'):
    m = {'id': 'm1', 'model': 'claude-opus-5-5', 'role': 'assistant', 'content': [{'type': 'text', 'text': text}]}
    return dict(type='assistant', timestamp=ts, cwd=cwd, message=m)


def tool_line(name, ts=TS, **inp):
    m = {'id': 'm1', 'model': 'claude-opus-5-5', 'role': 'assistant', 'content': [{'type': 'tool_use', 'name': name, 'input': inp}]}
    return dict(type='assistant', timestamp=ts, cwd='C:\\a', message=m)


class LockTest(unittest.TestCase):
    def test_a_writer_waits_for_a_sync_up_to_30_seconds(self):  # a sync holds the write lock while it writes to the share
        with tempfile.TemporaryDirectory() as d:
            conn = connect(os.path.join(d, 'index.db'))
            self.assertEqual(conn.execute('PRAGMA busy_timeout').fetchone()[0], 30000)
            conn.close()

    def test_connect_without_a_path_follows_the_home_folder_at_the_call(self):  # move_home may change HOME_DIR after memdb is imported
        with tempfile.TemporaryDirectory() as d, mock.patch.object(crypto, 'HOME_DIR', d):
            connect().close()
            self.assertTrue(os.path.isfile(os.path.join(d, 'index.db')))

    def test_lock_is_one_per_name_and_index_and_ends_with_its_connection(self):
        with tempfile.TemporaryDirectory() as d:
            db = os.path.join(d, 'index.db')
            held = memdb.lock(db, 'sync', 0)
            with self.assertRaisesRegex(sqlite3.OperationalError, 'locked'):
                memdb.lock(db, 'sync', 0)
            memdb.lock(db, 'embed', 0).close()  # another name is another lock
            memdb.lock(os.path.join(d, 'other.db'), 'sync', 0).close()  # and another index
            held.close()
            gc.collect()  # the lock that did not open stays in the traceback of its error until collected, and Windows will not remove its file
            memdb.lock(db, 'sync', 0).close()

    def test_a_lock_that_was_busy_does_not_keep_its_file_open(self):  # a later task deletes the lock files, and Windows refuses an open one
        with tempfile.TemporaryDirectory() as d:
            db = os.path.join(d, 'index.db')
            held = memdb.lock(db, 'sync', 0)
            try:
                memdb.lock(db, 'sync', 0)
            except sqlite3.OperationalError as e:
                refused = e  # its traceback keeps the frame of lock(), and the connection in it, alive
            held.close()
            os.remove(db + '.sync.lock')
            self.assertTrue(refused)


class EncryptedIndexTest(unittest.TestCase):
    def setUp(self):
        d = tempfile.TemporaryDirectory()
        self.addCleanup(d.cleanup)
        self.projects = os.path.join(d.name, 'projects')
        self.db = os.path.join(d.name, 'db', 'index.db')
        self.settings = crypto.settings_path(self.db)
        os.makedirs(os.path.dirname(self.db))

    def raw(self):
        with open(self.db, 'rb') as f:
            return f.read()

    @dpapi
    def test_connect_encrypted_new(self):
        crypto.save_key(self.settings, KEY)
        os.makedirs(os.path.join(self.projects, 'P'))
        with open(os.path.join(self.projects, 'P', 'S.jsonl'), 'wb') as f:
            f.write((json.dumps(owner_line('зашифрованноеслово в тексте'), ensure_ascii=False) + '\n').encode('utf-8'))
        conn = connect(self.db)
        try:
            self.assertEqual(update(conn, self.projects)['rows'], 1)
            self.assertEqual(len(search(conn, 'зашифрованноеслово')), 1)
            self.assertEqual(len(search(conn, 'зашифрованноеслово', project=['c:\\нет', project_key('C:\\a')])), 1)  # json_each in SQLCipher
            self.assertEqual(search(conn, 'зашифрованноеслово', project=['c:\\нет']), [])
        finally:
            conn.close()
        self.assertTrue(crypto.is_encrypted(self.db))
        crypto.open_db(self.db, KEY, page=crypto.INDEX_PAGE).close()  # a new encrypted index is made with 16 KB pages
        with self.assertRaises(ValueError):
            crypto.open_db(self.db, KEY)
        self.assertNotIn('зашифрованноеслово'.encode('utf-8'), self.raw())
        conn = connect(self.db)  # an encrypted file opens again with the key
        try:
            self.assertEqual(conn.execute('SELECT count(*) FROM chunks').fetchone(), (1,))
        finally:
            conn.close()

    @dpapi
    def test_connect_missing_key(self):
        crypto.save_key(self.settings, KEY)
        connect(self.db).close()
        crypto.save_key(self.settings, None)
        before = hashlib.sha1(self.raw()).hexdigest()
        with self.assertRaises(ValueError) as cm:
            connect(self.db)
        self.assertEqual(str(cm.exception), t('key_missing'))
        self.assertEqual(hashlib.sha1(self.raw()).hexdigest(), before)
        self.assertEqual(sorted(os.listdir(os.path.dirname(self.db))), ['index.db', 'settings.json', 'settings.json.settings.lock'])  # the lock of save_key, not of connect

    def test_connect_no_key_no_db_is_plain(self):
        connect(self.db).close()
        self.assertEqual(self.raw()[:16], b'SQLite format 3\x00')

    def test_a_plain_index_never_reads_the_key(self):  # a broken settings file must not stop whoever has not turned encryption on
        connect(self.db).close()
        with open(self.settings, 'w') as f:
            f.write('{broken')
        with mock.patch.object(crypto, 'load_key', side_effect=AssertionError('the key was read')):
            connect(self.db).close()
        self.assertFalse(crypto.is_encrypted(self.db))

    def test_settings_that_cannot_give_a_key(self):
        with open(self.settings, 'w') as f:
            f.write('{broken')
        connect(self.db).close()  # no index yet and no key to be seen: a plain one, as before stage 5 (the job says the file is broken)
        self.assertFalse(crypto.is_encrypted(self.db))
        os.remove(self.db)
        with open(self.settings, 'w') as f:
            f.write('{"%s": "not a key"}' % crypto.KEY_FIELD)
        with self.assertRaises(ValueError) as cm:  # a key is set and unreadable: no plain index beside it
            connect(self.db)
        self.assertEqual(str(cm.exception), t('key_unreadable'))
        self.assertFalse(os.path.exists(self.db))
        c = crypto.open_db(self.db, KEY, page=crypto.INDEX_PAGE)
        c.execute('CREATE TABLE x(y)')  # the file is there only after a write
        c.close()
        with open(self.settings, 'w') as f:
            f.write('{broken')
        with self.assertRaises(ValueError) as cm:  # an encrypted index needs the key: the file that may hold it is no reason to guess
            connect(self.db)
        self.assertEqual(str(cm.exception), t('settings_broken', path=self.settings))

    def test_a_settings_file_that_cannot_be_opened_is_one_that_shows_no_key(self):
        os.mkdir(self.settings)  # a folder cannot be opened: the OSError of every system, as an editor's lock or a refused right
        connect(self.db).close()  # no index yet: a plain one, as before stage 5
        self.assertFalse(crypto.is_encrypted(self.db))
        os.remove(self.db)
        open(self.db, 'wb').close()  # an empty file is no index yet either
        connect(self.db).close()
        self.assertFalse(crypto.is_encrypted(self.db))
        os.remove(self.db)
        c = crypto.open_db(self.db, KEY, page=crypto.INDEX_PAGE)
        c.execute('CREATE TABLE x(y)')
        c.close()
        before =hashlib.sha1(self.raw()).hexdigest()
        with self.assertRaises(OSError):  # an encrypted index needs the key: it is refused, never guessed at
            connect(self.db)
        self.assertEqual(hashlib.sha1(self.raw()).hexdigest(), before)

    @dpapi
    def test_an_empty_file_is_a_new_index(self):  # sqlite makes the file only on the first write: a crash before it must not leave a plain index
        crypto.save_key(self.settings, KEY)
        open(self.db, 'wb').close()
        connect(self.db).close()
        self.assertTrue(crypto.is_encrypted(self.db))

    def pragma(self, name):
        conn = connect(self.db)
        try:
            return conn.execute('PRAGMA ' + name).fetchone()[0]
        finally:
            conn.close()

    @dpapi
    def test_connect_keeps_temp_in_memory(self):  # %TEMP% is not under EFS
        self.assertEqual(self.pragma('temp_store'), 2)  # a new index
        self.assertEqual(self.pragma('temp_store'), 2)  # an open one
        os.remove(self.db)
        crypto.save_key(self.settings, KEY)
        self.assertEqual(self.pragma('temp_store'), 2)  # a new encrypted one
        self.assertEqual(self.pragma('temp_store'), 2)  # an encrypted one again

    @dpapi
    def test_new_index_in_efs_folder_has_16k_pages(self):
        self.assertEqual(self.pragma('page_size'), 4096)  # an ordinary folder
        crypto.efs_encrypt(os.path.dirname(self.db))
        self.assertEqual(self.pragma('page_size'), 4096)  # an index that is there keeps its pages
        os.remove(self.db)
        self.assertEqual(self.pragma('page_size'), 16384)  # a new one
        self.assertTrue(crypto.efs_on(self.db))
        self.assertEqual(self.pragma('page_size'), 16384)

    @dpapi
    def test_an_empty_file_in_efs_folder_is_a_new_index(self):
        crypto.efs_encrypt(os.path.dirname(self.db))
        open(self.db, 'wb').close()
        self.assertEqual(self.pragma('page_size'), 16384)

    @dpapi
    def test_a_new_index_with_a_key_and_indexcipher_efs_is_plain_under_efs_and_loads_no_sqlcipher3(self):
        crypto.save_key(self.settings, KEY, 'cryptography', 'efs')
        crypto.efs_encrypt(os.path.dirname(self.db))
        with mock.patch.dict(sys.modules, {'sqlcipher3': None}):  # an import of it is an ImportError
            self.assertEqual(self.pragma('page_size'), 16384)
        self.assertEqual(self.raw()[:16], b'SQLite format 3\x00')
        self.assertTrue(crypto.efs_on(self.db))

    @dpapi
    def test_that_new_index_is_made_in_a_folder_that_EFS_holds_already(self):
        crypto.save_key(self.settings, KEY, 'cryptography', 'efs')
        folder, seen, real = os.path.dirname(self.db), [], crypto.plain_db

        def spy(path, *a, **kw):
            seen.append((crypto.efs_on(folder), os.path.exists(path)))
            return real(path, *a, **kw)

        self.assertFalse(crypto.efs_on(folder))
        with mock.patch.object(crypto, 'plain_db', spy), mock.patch.dict(sys.modules, {'sqlcipher3': None}):
            connect(self.db).close()
        self.assertEqual(seen, [(True, False)])  # the folder under EFS, the file not there yet
        self.assertTrue(crypto.efs_on(self.db))

    @dpapi
    def test_a_refusal_of_efs_on_the_folder_of_a_new_index_is_told(self):
        crypto.save_key(self.settings, KEY, 'cryptography', 'efs')
        err = OSError(0, 'The request is not supported', None, 50)  # what a Windows without EFS answers
        with mock.patch.object(crypto, 'efs_encrypt', side_effect=err), self.assertRaises(ValueError) as cm:
            connect(self.db)
        self.assertEqual(str(cm.exception), t('efs_failed', dir=os.path.dirname(self.db), e=err))
        self.assertFalse(os.path.exists(self.db))

    @dpapi
    def test_a_folder_of_a_new_index_that_is_in_use_is_waited_for_like_in_encrypt(self):  # Windows error 32, not a failure
        crypto.save_key(self.settings, KEY, 'cryptography', 'efs')
        real, calls = crypto.efs_encrypt, []

        def busy(path, times=2):
            calls.append(path)
            if len(calls) <= times:
                raise OSError(0, 'in use', None, 32)
            return real(path)

        with mock.patch.object(crypto, 'efs_encrypt', busy), mock.patch('time.sleep'):
            connect(self.db).close()
        self.assertEqual((len(calls), crypto.efs_on(self.db)), (3, True))
        os.remove(self.db)
        crypto.efs_decrypt(os.path.dirname(self.db))
        with mock.patch.object(crypto, 'efs_encrypt', lambda path: busy(path, 10 ** 6)), mock.patch('time.sleep'), self.assertRaises(ValueError) as cm:
            connect(self.db)
        self.assertEqual(str(cm.exception), t('encrypt_busy'))

    @dpapi
    def test_a_new_index_with_a_key_is_sqlcipher_unless_indexcipher_is_efs(self):
        for index_cipher in (None, 'sqlcipher'):
            crypto.save_key(self.settings, KEY, 'cryptography', index_cipher)
            connect(self.db).close()
            self.assertTrue(crypto.is_encrypted(self.db))
            self.assertFalse(crypto.efs_on(os.path.dirname(self.db)))
            os.remove(self.db)

    @dpapi
    def test_an_encrypted_index_opens_with_its_key_whatever_indexcipher_says(self):  # an `on` to efs that was cut before the conversion
        old = crypto.open_db(self.db, KEY, page=crypto.INDEX_PAGE)
        old.execute('CREATE TABLE x(y)')  # sqlite makes the file on the first write
        old.close()
        crypto.save_key(self.settings, KEY, 'cryptography', 'efs')
        connect(self.db).close()
        self.assertTrue(crypto.is_encrypted(self.db))

    def efs_index(self):
        crypto.efs_encrypt(os.path.dirname(self.db))
        connect(self.db).close()
        self.assertTrue(crypto.efs_on(self.db))
        return os.path.getsize(self.db), os.stat(self.db).st_mtime_ns

    def assert_untouched(self, before):
        self.assertEqual((os.path.getsize(self.db), os.stat(self.db).st_mtime_ns), before)
        self.assertEqual(os.listdir(os.path.dirname(self.db)), ['index.db'])  # no new index beside it

    @dpapi
    def test_efs_index_denied_is_an_error(self):  # "access denied" (5) of a file that EFS holds: never a new empty index in its place
        before = self.efs_index()
        deny_read(self, self.db)
        with self.assertRaises(ValueError) as cm:
            connect(self.db)
        self.assertEqual(str(cm.exception), t('index_efs_denied', path=self.db))
        self.assert_untouched(before)

    @dpapi
    def test_a_busy_efs_index_is_not_denied(self):  # in use (32): the owner would be told to remove a good index; the error stays what it was
        before = self.efs_index()
        hold(self, self.db)
        with self.assertRaises(PermissionError):
            connect(self.db)
        self.assert_untouched(before)

    def test_peers_gen_added(self):
        old = sqlite3.connect(self.db)
        old.execute("CREATE TABLE peers(machine TEXT PRIMARY KEY, last_batch INTEGER NOT NULL DEFAULT 0, skipped TEXT NOT NULL DEFAULT '[]', "
                    "model TEXT, digest TEXT, error TEXT)")
        old.execute("INSERT INTO peers(machine, last_batch) VALUES('M', 3)")
        old.commit()
        old.close()
        for _ in range(2):  # the second connect finds the column there
            conn = connect(self.db)
            try:
                self.assertEqual(conn.execute('SELECT machine, last_batch, gen FROM peers').fetchall(), [('M', 3, 0)])
            finally:
                conn.close()

    def test_a_new_index_has_peers_gen(self):
        conn = connect(self.db)
        try:
            self.assertEqual(conn.execute('SELECT gen FROM peers').fetchall(), [])
        finally:
            conn.close()

    def test_db_errors(self):
        with mock.patch.dict(sys.modules):
            sys.modules.pop('sqlcipher3', None)  # not imported unless an encrypted index was opened
            self.assertEqual(memdb.db_errors(), (sqlite3.OperationalError,))
        import sqlcipher3
        self.assertEqual(memdb.db_errors(), (sqlite3.OperationalError, sqlcipher3.OperationalError))


class MemdbTest(unittest.TestCase):
    def setUp(self):
        d = tempfile.TemporaryDirectory()
        self.addCleanup(d.cleanup)
        self.projects = os.path.join(d.name, 'projects')
        self.db = os.path.join(d.name, 'db', 'index.db')
        self.conn = connect(self.db)  # connect creates the folder
        self.addCleanup(self.conn.close)

    def write(self, name, objs, mode='wb'):
        path = os.path.join(self.projects, *name.split('/'))
        os.makedirs(os.path.dirname(path), exist_ok=True)
        with open(path, mode) as f:
            f.write(''.join(json.dumps(o, ensure_ascii=False) + '\n' for o in objs).encode('utf-8'))
        return path

    def update(self, **kw):
        return update(self.conn, self.projects, **kw)

    def rows_of(self, conv):
        return self.conn.execute('SELECT count(*) FROM chunks WHERE conv = ?', (conv,)).fetchone()[0]

    def kinds_of(self, conv):
        return [r[0] for r in self.conn.execute('SELECT kind FROM chunks WHERE conv = ? ORDER BY pos, rowid', (conv,))]

    def test_incremental(self):
        self.assertIsNone(status(self.conn)['last_update'])
        self.write('P/S.jsonl', [owner_line('первая'), claude_line('ответ')])
        s = self.update()
        self.assertGreater(s['rows'], 0)
        self.assertEqual((s['files'], s['rows'], s['convs'], s['errors']), (1, 2, 1, []))
        self.write('P/S.jsonl', [owner_line('добавка')], 'ab')
        s2 = self.update()
        self.assertEqual((s2['files'], s2['rows']), (1, 1))
        self.assertEqual(self.update()['files'], 0)
        st = status(self.conn)
        self.assertEqual((st['convs'], st['rows']), (1, 3))
        self.assertTrue(st['last_update'] and os.path.isfile(st['db']) and st['size_mb'] > 0)
        s3 = self.update(rebuild=True)  # re-reads the file from the start; only what the index lacks is added, and it lacks nothing
        self.assertEqual((s3['files'], s3['rows'], s3['errors']), (1, 0, []))
        self.assertEqual(status(self.conn)['rows'], 3)

    def test_rebuild_keeps_deleted_transcripts(self):
        self.write('P/A.jsonl', [owner_line('альфа здесь'), owner_line('и ещё альфа')])
        b = self.write('P/B.jsonl', [owner_line('бета здесь')])
        self.update()
        os.remove(b)  # Claude Code cleaned it up; the index must remember it
        s = self.update(rebuild=True)
        self.assertEqual((s['files'], s['rows'], s['convs']), (1, 0, 2))
        self.assertEqual((self.rows_of('A'), self.rows_of('B')), (2, 1))
        self.assertEqual(search(self.conn, 'бета')[0]['conv'], 'B')
        with self.assertRaises(OSError):  # a wrong folder must not wipe anything
            update(self.conn, os.path.join(self.projects, 'нет'), rebuild=True)
        self.assertEqual(status(self.conn)['rows'], 3)

    def test_missing_root_raises_and_keeps_last_update(self):
        with self.assertRaises(OSError):
            update(self.conn, os.path.join(self.projects, 'нет'))
        self.assertIsNone(status(self.conn)['last_update'])

    def test_unreadable_file_is_reported_and_retried(self):
        for n in ('good', 'bad', 'gone'):
            self.write('P/%s.jsonl' % n, [owner_line('текст ' + n)])
        real = memdb.read_records

        def fake(path, start=0):
            if os.path.basename(path) == 'bad.jsonl':
                raise PermissionError(13, 'нет доступа')
            if os.path.basename(path) == 'gone.jsonl':
                raise FileNotFoundError(2, 'исчез')  # vanished after the walk: not an error
            return real(path, start)

        with mock.patch.object(memdb, 'read_records', fake):
            s = self.update()
        self.assertEqual((s['files'], s['rows']), (1, 1))
        self.assertEqual([(os.path.basename(e['path']), e['error'].split(':')[0]) for e in s['errors']], [('bad.jsonl', 'PermissionError')])
        self.assertEqual((self.rows_of('good'), self.rows_of('bad'), self.rows_of('gone')), (1, 0, 0))
        s2 = self.update()
        self.assertEqual((s2['files'], s2['rows'], s2['errors']), (2, 2, []))

        def walk(top, onerror=None):  # a subfolder that cannot be listed
            onerror(PermissionError(13, 'нет доступа', os.path.join(top, 'sub')))
            yield top, [], []

        with mock.patch.object(os, 'walk', walk):
            s3 = self.update()
        self.assertEqual([(os.path.basename(e['path']), e['error'].split(':')[0]) for e in s3['errors']], [('sub', 'PermissionError')])

    def test_failure_mid_file_rolls_back(self):
        self.write('P/bad.jsonl', [owner_line('раз', cwd='C:\bad'), owner_line('два', cwd='C:\bad')])
        self.write('P/good.jsonl', [owner_line('три')])
        real = memdb.project_key

        def key(cwd, *a):  # runs after the file's chunks are inserted
            if cwd == 'C:\bad':
                raise ValueError('сбой')
            return real(cwd, *a)

        with mock.patch.object(memdb, 'project_key', key):
            s = self.update()
        self.assertEqual([(os.path.basename(e['path']), e['error']) for e in s['errors']], [('bad.jsonl', 'ValueError: сбой')])
        self.assertEqual((self.rows_of('bad'), self.rows_of('good')), (0, 1))
        self.assertFalse(self.conn.in_transaction)

    def test_overlapping_updates_do_not_duplicate(self):
        self.write('P/S.jsonl', [owner_line('раз'), owner_line('два')])
        other = connect(self.db)  # the owner's second chat
        self.addCleanup(other.close)
        other.execute('PRAGMA busy_timeout = 0')  # the lock is held by this very thread: fail at once instead of waiting
        real, nested = memdb.read_records, []

        def racing(path, start=0):
            if not nested:  # the other update runs between this one reading the offset and inserting
                try:
                    nested.append(update(other, self.projects))
                except sqlite3.OperationalError as e:  # locked out, which is the point
                    nested.append(str(e))
            return real(path, start)

        with mock.patch.object(memdb, 'read_records', racing):
            self.update()
        self.assertEqual(len(nested), 1)
        self.assertEqual(self.rows_of('S'), 2)
        self.assertEqual(update(other, self.projects)['files'], 0)

    def test_an_unchanged_file_is_told_without_the_write_lock(self):  # a search must not wait on every transcript while a sync writes
        self.write('P/S.jsonl', [owner_line('раз')])
        self.update()
        path = self.conn.execute('SELECT path FROM files').fetchone()[0]  # the key as update stored it
        other = connect(self.db)
        self.addCleanup(other.close)
        other.execute('BEGIN IMMEDIATE')  # the sync's write lock
        self.conn.execute('PRAGMA busy_timeout = 200')  # connect waits 30 s
        self.assertIsNone(memdb._file(self.conn, path, 'S', '', False, None))  # update itself still ends with a write of last_update

    def test_a_file_rewritten_to_the_same_or_a_greater_length_is_read_again_from_the_start(self):
        for new in (['три', 'два'], ['четыре', 'пять', 'шесть']):
            path = self.write('P/S.jsonl', [owner_line('раз'), owner_line('два')])
            self.update()
            self.write('P/S.jsonl', [owner_line(t) for t in new])
            os.utime(path, ns=(0, os.stat(path).st_mtime_ns + 10 ** 9))  # two writes within one tick of the clock would look alike
            self.update()
            texts = {r[0] for r in self.conn.execute('SELECT text FROM chunks')}
            self.assertTrue({'раз', 'два', *new} <= texts, texts)

    def test_a_rebuild_that_meets_a_rewritten_file_first_keeps_the_old_text_and_forgets_nothing(self):
        path = self.write('P/S.jsonl', [owner_line('вопрос'), claude_line('старый ответ')])
        self.update()
        self.write('P/S.jsonl', [owner_line('вопрос'), claude_line('новый ответ подлиннее'), owner_line('ещё')])
        os.utime(path, ns=(0, os.stat(path).st_mtime_ns + 10 ** 9))
        for _ in range(2):
            self.update(rebuild=True)
            texts = {r[0] for r in self.conn.execute('SELECT text FROM chunks')}
            self.assertTrue({'старый ответ', 'новый ответ подлиннее', 'ещё'} <= texts, texts)
            self.assertEqual([self.conn.execute('SELECT count(*) FROM ' + n).fetchone()[0] for n in ('forgotten', 'outbox')], [0, 0])

    def test_a_rebuild_that_is_the_first_to_read_a_line_ties_it_to_no_old_row_of_its_place(self):
        # the transcript came back from an older copy, and its first new line starts at the byte where the first lost one stood
        self.write('P/S.jsonl', [owner_line('вопрос'), claude_line('ответ'), owner_line('решение: выпускаем во вторник')])
        self.update()
        self.write('P/S.jsonl', [owner_line('вопрос'), claude_line('ответ')])
        self.update()
        self.write('P/S.jsonl', [owner_line('новая строка')], 'ab')
        self.assertEqual(self.update(rebuild=True)['rows'], 1)
        self.assertEqual(sorted(r[0] for r in self.conn.execute("SELECT text FROM chunks WHERE kind = 'owner'")),
                         ['вопрос', 'новая строка', 'решение: выпускаем во вторник'])
        self.assertEqual([self.conn.execute('SELECT count(*) FROM ' + n).fetchone()[0] for n in ('forgotten', 'outbox')], [0, 0])

    def test_a_rebuild_ties_a_line_to_none_of_two_old_rows_of_its_place(self):
        # one of them is of a line no longer on the disk: which one cannot be told
        for text in ('единственная копия плана', 'старый разбор'):
            self.write('P/S.jsonl', [owner_line(text)])
            self.update()
        self.write('P/S.jsonl', [owner_line('новый разбор той же строки')])
        self.conn.execute('DELETE FROM file_tails')  # it is the parser that changed: no sign of a rewritten file
        self.assertEqual(self.update(rebuild=True)['rows'], 1)
        self.assertEqual(self.rows_of('S'), 3)
        self.assertEqual([self.conn.execute('SELECT count(*) FROM ' + n).fetchone()[0] for n in ('forgotten', 'outbox')], [0, 0])

    def test_a_read_mark_without_a_hash_gets_one_and_the_file_is_not_read_again(self):
        self.write('P/S.jsonl', [owner_line('раз')])
        self.update()
        mark = self.conn.execute('SELECT tail, mtime FROM file_tails').fetchone()
        self.conn.execute('DELETE FROM file_tails')
        with mock.patch.object(memdb, 'read_records', side_effect=AssertionError('read again')):
            self.assertEqual(self.update()['errors'], [])
        self.assertEqual(self.conn.execute('SELECT tail, mtime FROM file_tails').fetchone(), mark)
        os.utime(self.conn.execute('SELECT path FROM files').fetchone()[0], ns=(0, mark[1] + 10 ** 9))  # touched, not rewritten
        with mock.patch.object(memdb, 'read_records', side_effect=AssertionError('read again')):
            self.assertEqual(self.update()['errors'], [])

    def test_a_read_mark_moved_by_0_14_0_leaves_the_hash_out_of_account(self):
        path = self.write('P/S.jsonl', [owner_line('раз')])
        self.update()
        key = self.conn.execute('SELECT path FROM files').fetchone()[0]
        self.write('P/S.jsonl', [claude_line('ответ')], 'ab')
        size = os.path.getsize(path)
        # 0.14.0 reads the new line and writes its mark by position, knowing nothing of file_tails
        self.conn.execute('INSERT OR REPLACE INTO files VALUES(?, ?, ?)', (key, size, size))
        with mock.patch.object(memdb, 'read_records', side_effect=AssertionError('read again')):
            self.assertEqual(self.update()['errors'], [])
        self.assertEqual(self.conn.execute('SELECT offset FROM file_tails').fetchone(), (size,))
        self.conn.execute('UPDATE file_tails SET offset = 1')  # stale, and the file grows: read on from the mark, not from the start
        self.write('P/S.jsonl', [owner_line('два')], 'ab')
        with mock.patch.object(memdb, 'read_records', wraps=memdb.read_records) as read:
            self.update()
        self.assertEqual(read.call_args.args[1], size)

    def test_shorter_file_keeps_what_was_indexed(self):  # stage 2 §6: text that got into the index never leaves it
        self.write('P/S.jsonl', [owner_line('одна'), owner_line('две'), owner_line('три')])
        self.update()
        self.write('P/S.jsonl', [owner_line('одна'), owner_line('четыре')])  # the file got shorter: read again from the start
        s = self.update()
        self.assertEqual((s['files'], s['rows']), (1, 1))  # only what is new
        self.assertEqual(sorted(r[0] for r in self.conn.execute("SELECT text FROM chunks WHERE conv = 'S'")), ['две', 'одна', 'три', 'четыре'])
        self.assertEqual(search(self.conn, 'три')[0]['conv'], 'S')
        self.write('P/S.jsonl', [owner_line('пять')], 'ab')  # and it goes on growing as before
        self.assertEqual(self.update()['rows'], 1)
        self.assertEqual(self.rows_of('S'), 5)

    def keys_of(self, conv):
        return [tuple(r) for r in self.conn.execute(
            'SELECT c.text, k.cls, k.hash, k.n, k.origin, k.pushed FROM keys k JOIN chunks c ON c.rowid = k.id WHERE k.conv = ? ORDER BY c.pos, k.id', (conv,))]

    def test_keys_count_the_occurrences_of_a_text(self):
        self.write('P/S.jsonl', [owner_line('да'), claude_line('да'), owner_line('да')])
        self.update()
        self.write('P/S.jsonl', [owner_line('да')], 'ab')
        self.update()
        h = memdb.text_hash('да')
        self.assertEqual(self.keys_of('S'), [('да', 'owner', h, 0, None, 0), ('да', 'claude', h, 0, None, 0), ('да', 'owner', h, 1, None, 0),
                                             ('да', 'owner', h, 2, None, 0)])
        self.update(rebuild=True)  # the same keys from a read that starts at the beginning
        self.assertEqual(self.rows_of('S'), 4)

    def test_a_report_keeps_its_key_when_a_newer_one_demotes_it(self):
        self.write('P/S/subagents/agent-a1.jsonl', [owner_line('сделай'), claude_line('итог1')])
        self.update()
        before = self.keys_of('agent-a1')
        self.write('P/S/subagents/agent-a1.jsonl', [claude_line('итог2')], 'ab')
        self.update()
        self.assertEqual(self.kinds_of('agent-a1'), ['task', 'sub', 'report'])
        self.assertEqual(self.keys_of('agent-a1')[:2], before)  # report and sub are one class: the key does not move
        self.update(rebuild=True)
        self.assertEqual(self.kinds_of('agent-a1'), ['task', 'sub', 'report'])

    def session(self, sid='S', **kw):
        return memdb.update_session(self.conn, self.projects, sid, **kw)

    def test_a_session_run_reads_that_chat_and_its_subagents_only(self):  # roadmap 25: after each turn, not a walk of every project
        self.write('P/S.jsonl', [owner_line('первая'), claude_line('ответ')])
        self.write('P/S/subagents/agent-a1.jsonl', [owner_line('сделай'), claude_line('итог')])
        self.write('P/S/subagents/workflows/wf_1/agent-a2.jsonl', [owner_line('найди')])  # nested workflow agents too
        self.write('P/OTHER.jsonl', [owner_line('чужой чат')])
        s = self.session()
        self.assertEqual((s['files'], s['rows'], s['errors'], s['busy']), (3, 5, [], False))
        self.assertEqual((self.rows_of('S'), self.rows_of('agent-a1'), self.rows_of('agent-a2'), self.rows_of('OTHER')), (2, 2, 1, 0))
        self.assertEqual(self.conn.execute("SELECT parent FROM convs WHERE conv = 'agent-a2'").fetchone()[0], 'S')
        self.assertIsNone(status(self.conn)['last_update'])  # one chat is not the whole folder
        self.assertEqual((self.update()['files'], self.rows_of('OTHER')), (1, 1))  # the full walk takes the rest, nothing twice

    def test_a_session_run_keys_its_files_as_the_walk_does(self):  # the walk reads under \\?\ on Windows: one file, one row of files
        with mock.patch.object(memdb, 'lp', lambda p: os.path.join(os.path.abspath(p), '.')):  # another spelling of the same folder, as there
            self.test_a_session_run_reads_that_chat_and_its_subagents_only()
            self.assertEqual(self.conn.execute('SELECT count(*) FROM files').fetchone()[0], 4)

    def test_a_session_run_takes_only_the_new_whole_lines(self):
        path = self.write('P/S.jsonl', [owner_line('первая')])
        self.assertEqual(self.session()['rows'], 1)
        self.assertEqual(self.session()['files'], 0)  # nothing new: no file read
        with open(path, 'ab') as f:  # a line Claude Code is still writing: its half waits for the next turn
            f.write(json.dumps(claude_line('ответ'), ensure_ascii=False).encode('utf-8') + b'\n' + b'{"type": "user", "timest')
        self.assertEqual(self.session()['rows'], 1)
        with open(path, 'ab') as f:
            f.write(json.dumps(owner_line('вторая'), ensure_ascii=False)[len('{"type": "user", "timest'):].encode('utf-8') + b'\n')
        self.assertEqual(self.session()['rows'], 1)
        self.assertEqual(self.kinds_of('S'), ['owner', 'claude', 'owner'])
        self.assertEqual(self.update(rebuild=True)['rows'], 0)  # the same records as a read from the start

    def test_a_session_with_no_transcript_yet_is_nothing_to_do(self):
        self.assertEqual({k: v for k, v in self.session('NEW').items() if k != 'seconds'}, {'files': 0, 'rows': 0, 'errors': [], 'busy': False})

    def test_a_session_run_on_a_busy_index_is_busy_and_the_next_one_catches_up(self):
        self.write('P/S.jsonl', [owner_line('первая'), claude_line('ответ')])
        other = memdb._open(self.db)
        self.addCleanup(other.close)
        other.execute('BEGIN IMMEDIATE')  # a sync or the job holds the write lock
        s = self.session(wait=0.1)
        self.assertEqual((s['busy'], s['rows'], self.rows_of('S')), (True, 0, 0))
        other.rollback()
        self.assertEqual((self.session()['rows'], self.rows_of('S')), (2, 2))

    def test_an_unreadable_file_of_the_session_is_reported_and_the_rest_read(self):
        self.write('P/S.jsonl', [owner_line('главный')])
        self.write('P/S/subagents/agent-a1.jsonl', [owner_line('субагент')])
        real = memdb.read_records

        def fake(path, start=0):
            if os.path.basename(path) == 'S.jsonl':
                raise PermissionError(13, 'нет доступа')
            return real(path, start)

        with mock.patch.object(memdb, 'read_records', fake):
            s = self.session()
        self.assertEqual((s['files'], s['busy'], [os.path.basename(e['path']) for e in s['errors']]), (1, False, ['S.jsonl']))
        self.assertEqual(self.session()['rows'], 1)  # retried the next turn

    def test_rebuild_keeps_the_vectors(self):  # stage 2 §6: a rebuild used to drop them, 5.5 hours of embedding on the i3
        self.write('P/S.jsonl', [owner_line('ёжик'), claude_line('ответ')])
        self.update()
        self.conn.executemany("INSERT INTO vecs SELECT rowid, 0, conv, X'01020304' FROM chunks WHERE rowid = ?", [(r,) for (r,) in self.conn.execute('SELECT rowid FROM chunks')])
        vecs = self.conn.execute('SELECT * FROM vecs ORDER BY chunk').fetchall()
        s = self.update(rebuild=True)
        self.assertEqual((s['files'], s['rows'], self.rows_of('S')), (1, 0, 2))
        self.assertEqual(self.conn.execute('SELECT * FROM vecs ORDER BY chunk').fetchall(), vecs)

    def test_rebuild_redacts_each_row_of_a_transcript_once(self):  # _remask redacted them all again
        self.write('P/A.jsonl', [owner_line('альфа zq-1'), claude_line('ответ')])
        b = self.write('P/B.jsonl', [owner_line('бета zq-2')])
        self.update()
        os.remove(b)
        seen = []
        with mock.patch.object(memdb, 'redact', lambda t: seen.append(t) or t.replace('zq-2', '[скрыто]')):
            self.update(rebuild=True)
        self.assertEqual([seen.count(x) for x in ('альфа zq-1', 'ответ', 'бета zq-2')], [1, 1, 1])
        self.assertEqual(self.conn.execute("SELECT text FROM chunks WHERE conv = 'B'").fetchone(), ('бета [скрыто]',))  # a deleted chat is masked still

    def test_rebuild_replaces_a_text_the_filter_now_hides(self):  # stage 2 §5.7.2: a fix of redact.py reaches the index and the batches
        self.write('P/S.jsonl', [owner_line('ключ zq-0123456789 и всё'), claude_line('ответ')])
        self.update()
        (rid, old), = self.conn.execute("SELECT rowid, text FROM chunks WHERE kind = 'owner'").fetchall()
        self.conn.execute("INSERT INTO vecs VALUES(?, 0, 'S', X'01')", (rid,))
        self.conn.execute('UPDATE keys SET pushed = 1, vec_pushed = 1')
        with mock.patch.object(memdb, 'redact', lambda t: t.replace('zq-0123456789', '[скрыто]')):
            s = self.update(rebuild=True)
        self.assertEqual((s['rows'], self.rows_of('S')), (1, 2))  # replaced in place, not added
        self.assertEqual(self.conn.execute('SELECT text FROM chunks WHERE rowid = ?', (rid,)).fetchone(), ('ключ [скрыто] и всё',))
        self.assertEqual(search(self.conn, 'zq'), [])
        self.assertEqual(self.conn.execute('SELECT count(*) FROM vecs WHERE chunk = ?', (rid,)).fetchone(), (0,))  # to be embedded again
        self.assertEqual(self.conn.execute('SELECT hash, pushed, vec_pushed FROM keys WHERE id = ?', (rid,)).fetchone(), (memdb.text_hash('ключ [скрыто] и всё'), 0, 0))
        gone = ['S', 'owner', memdb.text_hash(old), 0]
        self.assertEqual(self.conn.execute('SELECT * FROM forgotten').fetchall(), [tuple(gone)])
        self.assertEqual([json.loads(l) for (l,) in self.conn.execute('SELECT line FROM outbox')], [{'type': 'forget', 'key': gone}])
        self.assertEqual(self.update(rebuild=True)['rows'], 0)  # once done, done
        self.assertEqual(self.rows_of('S'), 2)

    def test_a_fixed_filter_forgets_every_old_row_of_its_place_it_turns_into_the_new_record(self):
        # a copy of our old row under another occurrence, before ours, as anyone who can write an open share could put it there: ours
        # must not keep the secret
        self.write('P/S.jsonl', [owner_line('ключ zq-0123456789 и всё'), claude_line('ответ')])
        self.update()
        old = 'ключ zq-0123456789 и всё'
        pos = self.conn.execute("SELECT pos FROM chunks WHERE kind = 'owner'").fetchone()[0]
        self.conn.execute('UPDATE keys SET pushed = 1')
        self.conn.execute("INSERT INTO chunks(rowid, text, conv, pos, ts, kind) VALUES(0, ?, 'S', ?, ?, 'owner')", (old, pos, TS))
        self.conn.execute("INSERT INTO keys(id, conv, cls, hash, n, origin, pushed, vec_pushed, open) VALUES(0, 'S', 'owner', ?, 7, NULL, 1, 1, 1)",
                          (memdb.text_hash(old),))
        with mock.patch.object(memdb, 'redact', lambda t: t.replace('zq-0123456789', '[скрыто]')):
            self.assertEqual(self.update(rebuild=True)['rows'], 1)
        self.assertEqual((self.kinds_of('S'), search(self.conn, 'zq')), (['owner', 'claude'], []))
        self.assertEqual(self.conn.execute("SELECT text FROM chunks WHERE kind = 'owner'").fetchall(), [('ключ [скрыто] и всё',)])
        keys = [['S', 'owner', memdb.text_hash(old), n] for n in (7, 0)]
        self.assertEqual(sorted(self.conn.execute('SELECT conv, cls, hash, n FROM forgotten').fetchall()), sorted(map(tuple, keys)))
        self.assertEqual([json.loads(l) for (l,) in self.conn.execute('SELECT line FROM outbox')], [{'type': 'forget', 'key': k} for k in keys])

    def test_a_fixed_filter_forgets_the_old_rows_of_its_place_when_the_key_of_the_new_record_is_here_already(self):
        # what the new filter makes of our row, under our occurrence, as anyone who can write an open share could put it there before the
        # rebuild: the record finds its key, and our old row must not keep the secret; a row that is the new text itself stays
        old, new = 'ключ zq-0123456789 и всё', 'ключ [скрыто] и всё'
        self.write('P/S.jsonl', [owner_line(old), claude_line('ответ')])
        self.update()
        pos = self.conn.execute("SELECT pos FROM chunks WHERE kind = 'owner'").fetchone()[0]
        self.conn.execute('UPDATE keys SET pushed = 1')
        for rid, n in ((0, 0), (-1, 5)):
            self.conn.execute("INSERT INTO chunks(rowid, text, conv, pos, ts, kind) VALUES(?, ?, 'S', ?, ?, 'owner')", (rid, new, pos, TS))
            self.conn.execute("INSERT INTO keys(id, conv, cls, hash, n, origin, pushed, vec_pushed, open) VALUES(?, 'S', 'owner', ?, ?, NULL, 1, 1, 1)",
                              (rid, memdb.text_hash(new), n))
        with mock.patch.object(memdb, 'redact', lambda t: t.replace('zq-0123456789', '[скрыто]')):
            self.assertEqual(self.update(rebuild=True)['rows'], 0)
        self.assertEqual(search(self.conn, 'zq'), [])
        self.assertEqual(sorted(self.conn.execute("SELECT text FROM chunks WHERE kind = 'owner'").fetchall()), [(new,), (new,)])
        gone = ['S', 'owner', memdb.text_hash(old), 0]
        self.assertEqual(self.conn.execute('SELECT conv, cls, hash, n FROM forgotten').fetchall(), [tuple(gone)])
        self.assertEqual([json.loads(l) for (l,) in self.conn.execute('SELECT line FROM outbox')], [{'type': 'forget', 'key': gone}])

    def parser_fix(self, origin, opened=0):
        """A record of ours whose line a fixed parser reads as other text (same place, the file a little longer), its key `origin` as if
        read back from our sync folder (None: from the transcript), `opened` as if from an open generation; the rebuild after it. The old
        key and the outbox lines."""
        self.write('P/S.jsonl', [owner_line('старый разбор'), claude_line('ответ')])
        self.update()
        old = self.conn.execute("SELECT k.conv, k.cls, k.hash, k.n FROM keys k JOIN chunks c ON c.rowid = k.id WHERE c.kind = 'owner'").fetchone()
        self.conn.execute('UPDATE keys SET origin = ?, open = ?, pushed = 1', (origin, opened))
        self.write('P/S.jsonl', [owner_line('новый разбор строки'), claude_line('ответ')])
        self.conn.execute('DELETE FROM file_tails')  # it is the parser that changed: no sign of a rewritten file
        self.assertEqual(self.update(rebuild=True)['rows'], 1)  # replaced in place, not added
        self.assertEqual((self.rows_of('S'), search(self.conn, 'старый')), (2, []))
        self.assertEqual(self.conn.execute('SELECT conv, cls, hash, n FROM forgotten').fetchall(), [old])
        return list(old), [json.loads(l) for (l,) in self.conn.execute('SELECT line FROM outbox')]

    def test_rebuild_after_a_fix_of_the_parser_forgets_the_old_key_of_our_transcript_as_our_forget(self):
        # a row never read from an open share is ours: nobody could have put it there, and a temporary index must hand its forget on
        old, out = self.parser_fix(None)
        self.assertEqual((out, memdb.history_texts(self.conn)), ([{'type': 'forget', 'key': old}], set()))

    def test_rebuild_forgets_an_old_row_read_from_our_sealed_folder_as_our_forget(self):
        # only the key holders write a sealed generation
        old, out = self.parser_fix('THIS-PC')
        self.assertEqual((out, memdb.history_texts(self.conn)), ([{'type': 'forget', 'key': old}], set()))

    def test_rebuild_forgets_an_old_row_read_from_our_open_sync_folder_whose_text_it_cannot_tell_only_as_one_read_there(self):
        # anyone who can write an open share could have put that row there, with another computer's text: no forget of ours for it
        old, out = self.parser_fix('THIS-PC', 1)
        self.assertEqual((out, memdb.history_texts(self.conn)), ([{'type': 'forget_open', 'key': old}], {(c, old[2]) for c in ('owner', 'task')}))

    def test_a_fix_of_the_parser_replaces_the_oldest_row_of_its_place_never_read_from_an_open_share(self):
        # an older row at our place, read from our open folder (open 1) and of origin NULL as after a new generation: a planted one
        self.write('P/S.jsonl', [owner_line('старый разбор'), claude_line('ответ')])
        self.update()
        *old, pos = self.conn.execute("SELECT k.conv, k.cls, k.hash, k.n, c.pos FROM keys k JOIN chunks c ON c.rowid = k.id WHERE c.kind = 'owner'").fetchone()
        self.conn.execute('UPDATE keys SET pushed = 1')
        self.conn.execute("INSERT INTO chunks(rowid, text, conv, pos, ts, kind) VALUES(0, 'чужой текст', 'S', ?, ?, 'owner')", (pos, TS))
        self.conn.execute("INSERT INTO keys(id, conv, cls, hash, n, origin, pushed, vec_pushed, open) VALUES(0, 'S', 'owner', ?, 0, NULL, 1, 1, 1)",
                          (memdb.text_hash('чужой текст'),))
        self.write('P/S.jsonl', [owner_line('новый разбор строки'), claude_line('ответ')])
        self.conn.execute('DELETE FROM file_tails')  # it is the parser that changed: no sign of a rewritten file
        self.assertEqual(self.update(rebuild=True)['rows'], 1)
        texts = [r[0] for r in self.conn.execute("SELECT text FROM chunks WHERE kind = 'owner' ORDER BY rowid")]
        self.assertEqual(texts, ['чужой текст', 'новый разбор строки'])
        self.assertEqual(self.conn.execute('SELECT conv, cls, hash, n FROM forgotten').fetchall(), [tuple(old)])
        self.assertEqual([json.loads(l) for (l,) in self.conn.execute('SELECT line FROM outbox')], [{'type': 'forget', 'key': old}])  # ours

    def forgotten_new(self, parser, heard=True):
        """Our record whose line a fixed filter (`parser`: a fixed parser) reads as other text, and that new text forgotten here before the
        rebuild (`heard`: only as read in our own open history, as a forget anyone can plant there; else by the owner). Whether the old
        text is still here, the texts of the conv and the outbox lines."""
        old = 'ключ zq-0123456789 и всё'
        new = 'новый разбор строки' if parser else 'ключ [скрыто] и всё'
        self.write('P/S.jsonl', [owner_line(old), claude_line('ответ')])
        self.update()
        self.conn.execute('UPDATE keys SET pushed = 1')
        self.conn.execute("INSERT INTO forgotten VALUES('S', 'owner', ?, 0)", (memdb.text_hash(new),))
        if heard:
            memdb.add_history_texts(self.conn, [('owner', memdb.text_hash(new))])
        if parser:
            self.write('P/S.jsonl', [owner_line(new), claude_line('ответ')])
            self.conn.execute('DELETE FROM file_tails')  # it is the parser that changed: no sign of a rewritten file
            self.update(rebuild=True)
        else:
            with mock.patch.object(memdb, 'redact', lambda t: t.replace('zq-0123456789', '[скрыто]')):
                self.update(rebuild=True)
        texts = sorted(t for (t,) in self.conn.execute("SELECT text FROM chunks WHERE conv = 'S'"))
        return old in texts, texts, [json.loads(l) for (l,) in self.conn.execute('SELECT line FROM outbox')]

    def test_a_forget_of_what_the_fixed_filter_makes_of_our_row_does_not_keep_the_old_row_from_going(self):
        # anyone who can write an open share can plant there a forget of the new text: the record stays out, the old line goes all the same
        kept, texts, out = self.forgotten_new(False)
        self.assertEqual((kept, texts), (False, ['ответ']))
        self.assertEqual(out, [{'type': 'forget', 'key': ['S', 'owner', memdb.text_hash('ключ zq-0123456789 и всё'), 0]}])

    def test_a_forget_of_what_the_fixed_parser_makes_of_our_line_read_in_our_open_history_does_not_keep_the_old_parse(self):
        kept, texts, out = self.forgotten_new(True)
        self.assertEqual((kept, texts), (False, ['ответ']))
        self.assertEqual(out, [{'type': 'forget', 'key': ['S', 'owner', memdb.text_hash('ключ zq-0123456789 и всё'), 0]}])

    def test_a_text_the_owner_forgot_takes_nothing_of_its_place_that_the_filter_does_not_tie_to_it(self):
        # what stands at the place of a text forgotten for good may be what replaced it (a rebuild of an older version)
        kept, texts, out = self.forgotten_new(True, heard=False)
        self.assertEqual((kept, texts, out), (True, ['ключ zq-0123456789 и всё', 'ответ'], []))

    def test_a_text_forgotten_as_an_older_version_read_it_stays_out(self):
        key = 'ghp_' + 'A1b2C3d4E5f6' * 3
        command = 'ssh ann@10.0.0.7 ' + 'x' * 265 + ' ' + key
        trace = 'x' * 180 + ' ' + key + ' ' + 'y' * 900
        lines = [owner_line('мой ключ ' + key), tool_line('Bash', command=command),
                 dict(owner_line(''), message={'role': 'user', 'content': [{'type': 'tool_result', 'tool_use_id': 't', 'is_error': True, 'content': trace}]})]
        # as 0.14 kept them: the filter missed the first, the other two were cut before they were masked
        olds = [('owner', 'мой ключ ' + key), ('tool', 'Bash: ' + command[:300]), ('error', trace[:200] + ' … ' + trace[-300:])]
        half = [('tool', 'Bash: ' + 'echo password=hunter22 ' + 'x' * 260 + ' ' + key[:16])]  # and what it masked in the cut piece
        lines.append(tool_line('Bash', command='echo password=hunter22 ' + 'x' * 260 + ' ' + key))
        for cls, text in olds + [(c, memdb.redact(t)) for c, t in half]:
            self.conn.execute("INSERT INTO forgotten VALUES('S', ?, ?, 0)", (cls, memdb.text_hash(text)))
        self.write('P/S.jsonl', [*lines, owner_line('остаётся')])
        self.write('P/T.jsonl', lines)  # a resumed copy
        for rebuild in (False, True):
            self.update(rebuild=rebuild)
            self.assertEqual([r[0] for r in self.conn.execute('SELECT text FROM chunks')], ['остаётся'])

    def test_what_stands_at_the_place_of_a_text_forgotten_as_an_older_version_read_it_stays(self):
        # the line of a text is forgotten: a row there is of a line the transcript lost, not of this one
        self.write('P/S.jsonl', [owner_line('единственная копия плана')])
        self.update()
        self.write('P/S.jsonl', [owner_line('ключ sk-abcdefghijklmnopqrstuvwx73')])
        self.conn.execute('DELETE FROM file_tails')  # a mark of 0.14 has no hash
        self.conn.execute("INSERT INTO forgotten VALUES('S', 'owner', ?, 0)", (memdb.text_hash('ключ sk-abcdefghijklmnopqrstuvwx73'),))
        self.update(rebuild=True)
        self.assertEqual([r[0] for r in self.conn.execute('SELECT text FROM chunks')], ['единственная копия плана'])

    def test_a_copy_of_a_line_a_rebuild_masked_still_comes_in(self):
        # the rebuild forgot the line as it was, not the line: its masked text is in the index
        old = 'ключ zq-0123456789 и всё'
        for conv in 'AB':
            self.write('P/%s.jsonl' % conv, [owner_line(old), claude_line('ответ ' + conv)])
        self.update()
        with mock.patch.object(memdb, 'redact', lambda t: t.replace('zq-0123456789', '[скрыто]')):
            self.assertEqual(self.update(rebuild=True)['rows'], 2)
            self.write('P/C.jsonl', [owner_line(old), owner_line(old)])  # a resumed chat
            self.assertEqual(self.update()['rows'], 2)
            self.assertEqual(self.update(rebuild=True)['rows'], 0)
        self.assertEqual(self.conn.execute("SELECT conv, text FROM chunks WHERE kind = 'owner' ORDER BY conv").fetchall(),
                         [(c, 'ключ [скрыто] и всё') for c in 'ABCC'])

    def test_a_fixed_filter_forgets_our_old_row_wherever_it_stands(self):
        # a fresh index of the new version never read the old row from its transcript: it stands where our open history put it
        old = 'ключ zq-0123456789 и всё'
        self.write('P/S.jsonl', [owner_line(old), claude_line('ответ')])
        self.update()
        self.conn.execute("UPDATE chunks SET pos = pos + 1000 WHERE kind = 'owner'")
        self.conn.execute('UPDATE keys SET pushed = 1, open = 1')
        with mock.patch.object(memdb, 'redact', lambda t: t.replace('zq-0123456789', '[скрыто]')):
            self.assertEqual(self.update(rebuild=True)['rows'], 1)
        self.assertEqual(search(self.conn, 'zq'), [])
        self.assertEqual([json.loads(l) for (l,) in self.conn.execute('SELECT line FROM outbox')],
                         [{'type': 'forget', 'key': ['S', 'owner', memdb.text_hash(old), 0]}])

    def test_a_fixed_filter_takes_nothing_else_at_the_place_of_another_occurrence_of_the_same_text(self):
        # the first occurrence takes every old row the filter ties to its text; the second is no fix of the parser, so a row of another
        # text at its place, as anyone who can write an open share could put it there, stays
        old = 'ключ zq-0123456789 и всё'
        self.write('P/S.jsonl', [owner_line(old), claude_line('ответ'), owner_line(old)])
        self.update()
        pos = self.conn.execute("SELECT max(pos) FROM chunks WHERE kind = 'owner'").fetchone()[0]
        self.conn.execute('UPDATE keys SET pushed = 1')
        self.conn.execute("INSERT INTO chunks(rowid, text, conv, pos, ts, kind) VALUES(0, 'чужой текст', 'S', ?, ?, 'owner')", (pos, TS))
        self.conn.execute("INSERT INTO keys(id, conv, cls, hash, n, origin, pushed, vec_pushed, open) VALUES(0, 'S', 'owner', ?, 0, NULL, 1, 1, 1)",
                          (memdb.text_hash('чужой текст'),))
        with mock.patch.object(memdb, 'redact', lambda t: t.replace('zq-0123456789', '[скрыто]')):
            self.assertEqual(self.update(rebuild=True)['rows'], 2)
        self.assertEqual(sorted(t for (t,) in self.conn.execute("SELECT text FROM chunks WHERE kind = 'owner'")),
                         ['ключ [скрыто] и всё', 'ключ [скрыто] и всё', 'чужой текст'])
        self.assertEqual([json.loads(l) for (l,) in self.conn.execute('SELECT line FROM outbox')],
                         [{'type': 'forget', 'key': ['S', 'owner', memdb.text_hash(old), n]} for n in (0, 1)])

    def test_a_copy_of_the_new_record_at_its_place_is_never_forgotten_with_the_old_row(self):
        # the old rule of a new record took every row of its place the new filter makes into it, the record's own text too: a forget goes
        # by the text, so the new record would go with it
        old, new = 'ключ zq-0123456789 и всё', 'ключ [скрыто] и всё'
        self.write('P/S.jsonl', [owner_line(old), claude_line('ответ')])
        self.update()
        pos = self.conn.execute("SELECT pos FROM chunks WHERE kind = 'owner'").fetchone()[0]
        self.conn.execute('UPDATE keys SET pushed = 1')
        self.conn.execute("INSERT INTO chunks(rowid, text, conv, pos, ts, kind) VALUES(0, ?, 'S', ?, ?, 'owner')", (new, pos, TS))
        self.conn.execute("INSERT INTO keys(id, conv, cls, hash, n, origin, pushed, vec_pushed, open) VALUES(0, 'S', 'owner', ?, 5, NULL, 1, 1, 1)",
                          (memdb.text_hash(new),))
        with mock.patch.object(memdb, 'redact', lambda t: t.replace('zq-0123456789', '[скрыто]')):
            self.assertEqual(self.update(rebuild=True)['rows'], 1)
        self.assertEqual(sorted(t for (t,) in self.conn.execute("SELECT text FROM chunks WHERE kind = 'owner'")), [new, new])
        gone = ['S', 'owner', memdb.text_hash(old), 0]
        self.assertEqual(self.conn.execute('SELECT conv, cls, hash, n FROM forgotten').fetchall(), [tuple(gone)])
        self.assertEqual([json.loads(l) for (l,) in self.conn.execute('SELECT line FROM outbox')], [{'type': 'forget', 'key': gone}])

    def test_a_rebuild_masks_anew_any_other_row_of_ours_in_the_chat_that_the_filter_now_changes(self):
        # rows of the chat no line of the transcript makes any more (an older copy of the chat restored): one that holds what the filter
        # now hides loses its old key, as ours or as one read in an open share, and stays masked at its place; one that holds nothing of it
        # stays as it is; another computer's keeps its key, masked in place
        self.conn.execute("INSERT OR REPLACE INTO meta VALUES('machine', 'THIS-PC')")
        self.write('P/S.jsonl', [owner_line('начало'), claude_line('ответ')])
        self.update()
        made = memdb.redact('token=abc pass: all green')  # what the filter made: one pass of it would leave `pass: all` for the next
        rows = {'ключ zq-0123456789 наш': (None, 0), 'ключ zq-0123456789 из шары': ('THIS-PC', 1), 'ключ zq-0123456789 с i3': ('HOMEPC', 0),
                'просто конец разговора': (None, 0), made: (None, 0)}
        for i, (text, (origin, opened)) in enumerate(rows.items()):
            self.conn.execute("INSERT INTO chunks(rowid, text, conv, pos, ts, kind) VALUES(?, ?, 'S', ?, ?, 'claude')", (100 + i, text, 5000 + i, TS))
            self.conn.execute("INSERT INTO keys(id, conv, cls, hash, n, origin, pushed, vec_pushed, open) VALUES(?, 'S', 'claude', ?, 0, ?, 1, 1, ?)",
                              (100 + i, memdb.text_hash(text), origin, opened))
        self.conn.execute("INSERT INTO vecs VALUES(100, 0, 'S', X'01')")
        with mock.patch.object(memdb, 'redact', lambda t: t.replace('zq-0123456789', '[скрыто]')):
            self.assertEqual(self.update(rebuild=True)['rows'], 2)
        self.assertEqual(self.conn.execute("SELECT c.rowid, c.text, c.pos, k.origin, k.open, k.pushed FROM chunks c JOIN keys k ON k.id = c.rowid "
                                           "WHERE c.conv = 'S' AND c.rowid >= 100 ORDER BY c.rowid").fetchall(),
                         [(100, 'ключ [скрыто] наш', 5000, None, 0, 0), (101, 'ключ [скрыто] из шары', 5001, None, 1, 0),
                          (102, 'ключ [скрыто] с i3', 5002, 'HOMEPC', 0, 1), (103, 'просто конец разговора', 5003, None, 0, 1),
                          (104, made, 5004, None, 0, 1)])
        self.assertEqual(self.conn.execute('SELECT count(*) FROM vecs').fetchone()[0], 0)  # of the text with the secret
        key = lambda t: ['S', 'claude', memdb.text_hash(t), 0]
        self.assertEqual([json.loads(l) for (l,) in self.conn.execute('SELECT line FROM outbox')],
                         [{'type': 'forget', 'key': key('ключ zq-0123456789 наш')}, {'type': 'forget_open', 'key': key('ключ zq-0123456789 из шары')}])
        self.assertEqual(memdb.history_texts(self.conn), {(c, memdb.text_hash('ключ zq-0123456789 из шары')) for c in ('claude', 'sub')})
        self.assertEqual(self.update(rebuild=True)['rows'], 0)  # without a fix of the filter, a rebuild takes nothing
        self.assertEqual(self.rows_of('S'), 7)
        self.assertEqual(self.conn.execute('SELECT count(*) FROM outbox').fetchone()[0], 2)

    def test_a_row_of_ours_that_one_pass_of_the_filter_made_stays_masked_as_the_filter_makes_it_now(self):
        # a version whose filter made one pass kept `pass: all` for the next; the line is in no transcript any more (the file got shorter)
        self.write('P/S.jsonl', [owner_line('начало')])
        self.update()
        once = 'token=[скрыто] pass: all green'
        self.conn.execute("INSERT INTO chunks(rowid, text, conv, pos, ts, kind) VALUES(100, ?, 'S', 5000, ?, 'owner')", (once, TS))
        self.conn.execute("INSERT INTO keys(id, conv, cls, hash, n) VALUES(100, 'S', 'owner', ?, 0)", (memdb.text_hash(once),))
        self.assertEqual(self.update(rebuild=True)['rows'], 1)
        self.assertEqual(self.conn.execute('SELECT text, pos FROM chunks WHERE rowid = 100').fetchone(), ('token=[скрыто] pass: [скрыто] green', 5000))
        self.assertEqual(self.update(rebuild=True)['rows'], 0)

    def test_a_rebuild_masks_anew_the_rows_of_ours_of_a_chat_whose_transcript_is_gone(self):
        # Claude Code deletes old chats, /al-cleanup after a handoff: the index keeps them, and a fixed filter must still reach their rows
        self.conn.execute("INSERT OR REPLACE INTO meta VALUES('machine', 'THIS-PC')")
        leak = 'ключ zq-0123456789 старый'
        gone = self.write('P/G.jsonl', [owner_line(leak), claude_line('ответ'), owner_line('ключ zq-0123456789 забытый'),
                                        owner_line('ключ zq-0123456789 дважды'), owner_line('ключ [скрыто] дважды')])
        self.write('P/R.jsonl', [owner_line(leak), claude_line('дальше')])  # a resumed session copies the history into a new transcript
        self.update()
        self.conn.execute('UPDATE keys SET pushed = 1')
        self.conn.execute("INSERT INTO forgotten VALUES('X', 'owner', ?, 0)", (memdb.text_hash('ключ [скрыто] забытый'),))
        self.conn.execute("INSERT INTO chunks(rowid, text, conv, pos, ts, kind) VALUES(100, ?, 'G', 9000, ?, 'owner')", (leak + ' с i3', TS))
        self.conn.execute("INSERT INTO keys(id, conv, cls, hash, n, origin, pushed, vec_pushed) VALUES(100, 'G', 'owner', ?, 0, 'HOMEPC', 1, 1)",
                          (memdb.text_hash(leak + ' с i3'),))
        lesson = 'Action: ключ zq-0123456789\nSymptom: s\nCause: c'
        self.conn.execute("INSERT INTO chunks(rowid, text, conv, pos, ts, kind) VALUES(101, ?, 'lessons-x', 1, ?, 'lesson')", (lesson, TS))
        self.conn.execute("INSERT INTO keys(id, conv, cls, hash, n) VALUES(101, 'lessons-x', 'lesson', ?, 0)", (memdb.text_hash(lesson),))
        pos = [r['pos'] for r in memdb.read_records(gone)[0]]
        os.remove(gone)
        with mock.patch.object(memdb, 'redact', lambda t: t.replace('zq-0123456789', '[скрыто]')):
            s = self.update(rebuild=True)
        self.assertEqual((s['files'], s['rows']), (1, 4))  # R's copy is replaced in place, G's leaks and our lesson masked anew
        rows = self.conn.execute("SELECT c.text, c.pos, c.kind, k.n, k.origin, k.pushed FROM chunks c JOIN keys k ON k.id = c.rowid "
                                 "WHERE c.conv = 'G' ORDER BY c.pos, c.rowid").fetchall()
        self.assertEqual(rows, [('ключ [скрыто] старый', pos[0], 'owner', 0, None, 0), ('ответ', pos[1], 'claude', 0, None, 1),
                                ('ключ [скрыто] дважды', pos[3], 'owner', 1, None, 0),  # no transcript gives it: both lines stay
                                ('ключ [скрыто] дважды', pos[4], 'owner', 0, None, 1),
                                ('ключ [скрыто] старый с i3', 9000, 'owner', 0, 'HOMEPC', 1)])  # another computer's record: masked in place
        self.assertEqual(self.conn.execute("SELECT text FROM chunks WHERE conv = 'R' ORDER BY pos").fetchall(), [('ключ [скрыто] старый',), ('дальше',)])
        self.assertEqual(self.conn.execute("SELECT c.rowid, c.text, c.pos, k.pushed FROM chunks c JOIN keys k ON k.id = c.rowid WHERE c.conv = 'lessons-x'")
                         .fetchall(), [(101, lesson.replace('zq-0123456789', '[скрыто]'), 1, 0)])  # its place stays, for the order of the rules
        key = lambda c, t: [c, 'owner', memdb.text_hash(t), 0]
        self.assertEqual([json.loads(l)['key'] for (l,) in self.conn.execute('SELECT line FROM outbox')],
                         [key('R', leak), key('G', leak), key('G', 'ключ zq-0123456789 забытый'), key('G', 'ключ zq-0123456789 дважды'), ['lessons-x', 'lesson', memdb.text_hash(lesson), 0]])
        self.assertEqual(memdb.meta(self.conn, 'restart_share'), '1')  # they were out in our batches
        self.assertEqual(search(self.conn, 'старый')[0]['conv'], 'G')  # the chat stays in memory
        self.assertEqual(self.update(rebuild=True)['rows'], 0)

    def test_a_rebuild_masks_a_held_lesson_of_ours_and_it_stays_held(self):
        lesson = 'Action: ключ zq-0123456789\nSymptom: s\nCause: c'
        self.write('P/S.jsonl', [owner_line('x')])
        self.conn.execute("INSERT INTO chunks(rowid, text, conv, pos, ts, kind) VALUES(101, ?, 'lessons-x', 1, ?, 'lesson')", (lesson, TS))
        self.conn.execute("INSERT INTO keys(id, conv, cls, hash, n, open) VALUES(101, 'lessons-x', 'lesson', ?, 0, 1)", (memdb.text_hash(lesson),))
        with mock.patch.object(memdb, 'redact', lambda t: t.replace('zq-0123456789', '[скрыто]')):
            self.update(rebuild=True)
        self.assertEqual(self.conn.execute("SELECT c.text, c.pos, k.open FROM chunks c JOIN keys k ON k.id = c.rowid WHERE c.conv = 'lessons-x'").fetchall(),
                         [(lesson.replace('zq-0123456789', '[скрыто]'), 1, 1)])

    def test_a_lone_surrogate_in_the_folder_of_a_line_does_not_fail_the_file(self):
        with open(self.write('P/S.jsonl', []), 'w') as f:  # ASCII: the surrogate as the escape a transcript holds
            f.write(json.dumps(owner_line('привет', cwd='C:\\work\\cut \ud83d')) + '\n')
        s = self.update()
        self.assertEqual((s['errors'], s['rows']), ([], 1))

    def test_two_lines_of_one_masked_text_an_older_copy_of_the_chat_lacks_both_stay_after_a_rebuild(self):
        # the chat is read in the rebuild, but the copy lacks both lines: the record made for the first one is no line of the transcript
        raw = 'ключ zq-0123456789 дважды'
        self.write('P/S.jsonl', [owner_line('начало'), claude_line('ответ'), owner_line(raw), claude_line('ещё'), owner_line(raw)])
        self.update()
        pos = [p for (p,) in self.conn.execute('SELECT pos FROM chunks WHERE text = ? ORDER BY pos', (raw,))]
        self.write('P/S.jsonl', [owner_line('начало'), claude_line('ответ')])
        with mock.patch.object(memdb, 'redact', lambda t: t.replace('zq-0123456789', '[скрыто]')):
            self.assertEqual(self.update(rebuild=True)['rows'], 2)
        self.assertEqual(self.conn.execute("SELECT c.pos, k.n, k.origin FROM chunks c JOIN keys k ON k.id = c.rowid WHERE c.text = 'ключ [скрыто] дважды' "
                                           "ORDER BY c.pos").fetchall(), [(pos[0], 0, None), (pos[1], 1, None)])

    def gone_rows(self, rows):
        """Rows (rowid, text, pos, n, origin, open) of chat G, whose transcript is gone, a rebuild after a fix of the filter, and the
        rows of what it makes of 'ключ zq-0123456789': (rowid, pos, n, origin, open)."""
        self.conn.execute("INSERT OR REPLACE INTO meta VALUES('machine', 'THIS-PC')")
        for rid, text, pos, n, origin, opened in rows:
            self.conn.execute("INSERT INTO chunks(rowid, text, conv, pos, ts, kind) VALUES(?, ?, 'G', ?, ?, 'owner')", (rid, text, pos, TS))
            self.conn.execute("INSERT INTO keys(id, conv, cls, hash, n, origin, pushed, vec_pushed, open) VALUES(?, 'G', 'owner', ?, ?, ?, 1, 1, ?)",
                              (rid, memdb.text_hash(text), n, origin, opened))
        self.write('P/S.jsonl', [owner_line('начало')])
        with mock.patch.object(memdb, 'redact', lambda t: t.replace('zq-0123456789', '[скрыто]')):
            self.update(rebuild=True)
        return self.conn.execute("SELECT k.id, c.pos, k.n, k.origin, k.open FROM chunks c JOIN keys k ON k.id = c.rowid WHERE c.text = 'ключ [скрыто]' "
                                 "ORDER BY c.pos").fetchall()

    def test_a_held_row_of_ours_of_a_chat_whose_transcript_is_gone_is_no_row_for_a_row_of_ours_as_held_to_take(self):
        # both came from our open history: two lines of one masked text, and both stay
        self.assertEqual(self.gone_rows([(100, 'ключ [скрыто]', 10, 0, 'THIS-PC', 1), (101, 'ключ zq-0123456789', 20, 0, 'THIS-PC', 1)]),
                         [(100, 10, 0, 'THIS-PC', 1), (101, 20, 1, None, 1)])

    def test_a_held_row_a_rebuild_took_as_ours_is_taken_for_no_other_row_of_ours(self):
        # the first row of ours (from our open history) takes another computer's held record; the second makes one of its own
        self.assertEqual(self.gone_rows([(100, 'ключ zq-0123456789', 10, 0, 'THIS-PC', 1), (101, 'ключ zq-0123456789', 20, 1, None, 0),
                                         (102, 'ключ [скрыто]', 30, 0, 'HOMEPC', 1)]),
                         [(102, 10, 0, None, 1), (101, 20, 1, None, 0)])

    def test_only_a_record_of_ours_a_transcript_gives_in_the_rebuild_keeps_a_rebuild_from_masking_our_row_anew(self):
        # whoever can write an open share could put what the fixed filter makes of our line under our conv, held or from another computer,
        # and take it with a forget of their own then; such a row does not hold the line, it is taken as ours (one, the first of its text);
        # a record of the transcript read in the rebuild is the same line, and holds it
        self.conn.execute("INSERT OR REPLACE INTO meta VALUES('machine', 'THIS-PC')")
        tail, kept = 'ключ zq-0123456789 хвост', 'ключ zq-0123456789 есть'
        self.write('P/S.jsonl', [owner_line('начало'), owner_line(tail), claude_line('ответ')])
        self.write('P/T.jsonl', [owner_line(kept), claude_line('ответ')])
        self.update()
        pos = self.conn.execute('SELECT pos FROM chunks WHERE text = ?', (tail,)).fetchone()[0]
        masked = 'ключ [скрыто] хвост'
        for rid, (n, origin) in enumerate([(0, 'HOMEPC'), (1, 'THIS-PC')], 100):
            self.conn.execute("INSERT INTO chunks(rowid, text, conv, pos, ts, kind) VALUES(?, ?, 'S', 1, ?, 'owner')", (rid, masked, TS))
            self.conn.execute("INSERT INTO keys(id, conv, cls, hash, n, origin, pushed, vec_pushed, open) VALUES(?, 'S', 'owner', ?, ?, ?, 1, 1, 1)",
                              (rid, memdb.text_hash(masked), n, origin))
            self.conn.execute("INSERT INTO vecs VALUES(?, 0, 'S', X'01')", (rid,))
        self.write('P/S.jsonl', [owner_line('начало')])  # both files get shorter: a whole read, and no old line taken by the filter
        self.write('P/T.jsonl', [owner_line(kept)])
        with mock.patch.object(memdb, 'redact', lambda t: t.replace('zq-0123456789', '[скрыто]')):
            self.assertEqual(self.update(rebuild=True)['rows'], 2)  # T's line read anew, S's tail masked anew
        self.assertEqual(self.conn.execute("SELECT k.id, c.pos, k.n, k.origin, k.open, k.pushed FROM chunks c JOIN keys k ON k.id = c.rowid "
                                           "WHERE c.text = ? ORDER BY k.n", (masked,)).fetchall(), [(100, pos, 0, None, 0, 0), (101, 1, 1, 'THIS-PC', 1, 1)])
        self.assertEqual(self.conn.execute('SELECT chunk FROM vecs WHERE chunk >= 100').fetchall(), [(101,)])  # whoever put it there made them
        self.assertEqual(self.conn.execute("SELECT text FROM chunks WHERE conv = 'T' ORDER BY pos").fetchall(),
                         [('ключ [скрыто] есть',), ('ответ',)])  # the read gave it: no second copy
        with self.conn:
            for origin in ('HOMEPC', 'THIS-PC'):
                memdb.forget_from(self.conn, origin, 'owner', memdb.text_hash(masked))
        self.assertEqual(self.conn.execute("SELECT text FROM chunks WHERE conv = 'S' ORDER BY pos").fetchall(), [('начало',), (masked,), ('ответ',)])

    def test_a_rebuild_never_takes_another_computers_record_of_a_line_of_a_chat_we_share(self):
        # one projects folder on two computers: the other one's record of the line, under the key of its text, came in masked by our
        # filter, and its text is our record's; a forget of its key would take that computer's own record
        raw = 'ключ zq-0123456789 общий'
        fix = mock.patch.object(memdb, 'redact', lambda t: t.replace('zq-0123456789', '[скрыто]'))
        self.write('P/S.jsonl', [owner_line(raw), claude_line('ответ')])
        with fix:
            self.update()
        masked = 'ключ [скрыто] общий'
        pos = self.conn.execute('SELECT pos FROM chunks WHERE text = ?', (masked,)).fetchone()[0]
        self.conn.execute("INSERT INTO chunks(rowid, text, conv, pos, ts, kind) VALUES(100, ?, 'S', ?, ?, 'owner')", (masked, pos, TS))
        self.conn.execute("INSERT INTO keys(id, conv, cls, hash, n, origin, pushed, vec_pushed, open) VALUES(100, 'S', 'owner', ?, 0, 'HOMEPC', 1, 1, 0)",
                          (memdb.text_hash(raw),))
        with fix:
            self.assertEqual(self.update(rebuild=True)['rows'], 0)
        self.assertEqual(self.conn.execute("SELECT k.origin FROM keys k JOIN chunks c ON c.rowid = k.id WHERE c.text = ? ORDER BY k.id",
                                           (masked,)).fetchall(), [(None,), ('HOMEPC',)])
        self.assertEqual(self.conn.execute('SELECT count(*) FROM outbox').fetchone()[0], 0)
        self.assertEqual(self.conn.execute('SELECT count(*) FROM forgotten').fetchone()[0], 0)

    def test_a_rebuild_never_takes_at_its_place_another_computers_record_of_a_line_of_a_chat_we_share_masked_by_an_older_filter(self):
        # its record of a new line came in before our copy of the folder had the line, masked by our filter of then; our record of the
        # line is new in the rebuild after the fix, and the record at its place is that computer's own: masked in place, never forgotten
        raw = 'ключ zq-0123456789 общий'
        self.write('P/S.jsonl', [owner_line('начало')])
        self.update()
        path = self.write('P/S.jsonl', [owner_line('начало'), owner_line(raw)])
        pos = memdb.read_records(path)[0][1]['pos']
        self.conn.execute("INSERT INTO chunks(rowid, text, conv, pos, ts, kind) VALUES(100, ?, 'S', ?, ?, 'owner')", (raw, pos, TS))
        self.conn.execute("INSERT INTO keys(id, conv, cls, hash, n, origin, pushed, vec_pushed, open) VALUES(100, 'S', 'owner', ?, 0, 'HOMEPC', 1, 1, 0)",
                          (memdb.text_hash(raw),))
        with mock.patch.object(memdb, 'redact', lambda t: t.replace('zq-0123456789', '[скрыто]')):
            self.assertEqual(self.update(rebuild=True)['rows'], 1)
        self.assertEqual(self.conn.execute("SELECT c.text, k.hash, k.origin FROM chunks c JOIN keys k ON k.id = c.rowid WHERE c.pos = ? ORDER BY k.id",
                                           (pos,)).fetchall(),
                         [('ключ [скрыто] общий', memdb.text_hash(raw), 'HOMEPC'), ('ключ [скрыто] общий', memdb.text_hash('ключ [скрыто] общий'), None)])
        self.assertEqual(self.conn.execute('SELECT count(*) FROM outbox').fetchone()[0], 0)
        self.assertEqual(self.conn.execute('SELECT count(*) FROM forgotten').fetchone()[0], 0)

    def test_a_rebuild_masks_in_place_what_the_filter_now_hides_in_a_row_of_another_computer(self):
        # taken in before the fix: a copy of our old line planted in its open folder under another occurrence, its own record of a chat we
        # share, its lesson. Masked here alone: key and origin stay, so its forget still finds the row, and no forget goes out for it
        self.conn.execute("INSERT OR REPLACE INTO meta VALUES('machine', 'THIS-PC')")
        raw = 'ключ zq-0123456789 тут'
        self.write('P/S.jsonl', [owner_line(raw), claude_line('ответ')])
        self.update()
        lesson = 'Action: ключ zq-0123456789\nSymptom: s\nCause: c'
        for rid, (text, conv, cls, n, opened) in enumerate([(raw, 'S', 'owner', 1, 1), (raw + ' и там', 'S', 'owner', 0, 0),
                                                           (lesson, 'lessons-x', 'lesson', 0, 0)], 100):
            self.conn.execute("INSERT INTO chunks(rowid, text, conv, pos, ts, kind) VALUES(?, ?, ?, 7, ?, ?)", (rid, text, conv, TS, cls))
            self.conn.execute("INSERT INTO keys(id, conv, cls, hash, n, origin, pushed, vec_pushed, open) VALUES(?, ?, ?, ?, ?, 'HOMEPC', 1, 1, ?)",
                              (rid, conv, cls, memdb.text_hash(text), n, opened))
            self.conn.execute("INSERT INTO vecs VALUES(?, 0, ?, X'01')", (rid, conv))
        with mock.patch.object(memdb, 'redact', lambda t: t.replace('zq-0123456789', '[скрыто]')):
            self.update(rebuild=True)
        self.assertEqual(self.conn.execute("SELECT c.rowid, c.text, k.hash, k.origin FROM chunks c JOIN keys k ON k.id = c.rowid WHERE c.rowid >= 100 "
                                           "ORDER BY c.rowid").fetchall(),
                         [(100, 'ключ [скрыто] тут', memdb.text_hash(raw), 'HOMEPC'), (101, 'ключ [скрыто] тут и там', memdb.text_hash(raw + ' и там'), 'HOMEPC'),
                          (102, lesson.replace('zq-0123456789', '[скрыто]'), memdb.text_hash(lesson), 'HOMEPC')])
        self.assertEqual(self.conn.execute('SELECT count(*) FROM vecs WHERE chunk >= 100').fetchone()[0], 0)  # of the raw text
        self.assertEqual([json.loads(l)['key'][2] for (l,) in self.conn.execute('SELECT line FROM outbox')], [memdb.text_hash(raw)])  # ours
        self.assertEqual(self.conn.execute("SELECT count(*) FROM forgotten WHERE conv != 'S' OR n != 0").fetchone()[0], 0)

    def test_a_row_with_the_key_of_our_record_takes_its_place_time_and_kind_from_the_transcript(self):
        # whoever can write an open share could have put our own line there at another place, and a rebuild looks for an old row of ours
        # only where the transcript has it; a row read from an open share or back from our folder becomes ours, one of a sealed
        # generation of another computer keeps its origin
        self.conn.execute("INSERT OR REPLACE INTO meta VALUES('machine', 'THIS-PC')")
        texts = {'с открытой шары': ('HOMEPC', 1), 'из нашей папки': ('THIS-PC', 1), 'из запечатанной': ('HOMEPC', 0)}
        for i, (text, (origin, opened)) in enumerate(texts.items()):
            self.conn.execute("INSERT INTO chunks(rowid, text, conv, pos, ts, kind) VALUES(?, ?, 'S', ?, '2020-01-01', 'claude')", (i + 1, text, 9000 + i))
            self.conn.execute("INSERT INTO keys(id, conv, cls, hash, n, origin, pushed, vec_pushed, open) VALUES(?, 'S', 'owner', ?, 0, ?, 1, 1, ?)",
                              (i + 1, memdb.text_hash(text), origin, opened))
        self.write('P/S.jsonl', [owner_line(t) for t in texts])
        self.assertEqual(self.update()['rows'], 0)  # all three are here already
        pos = [r['pos'] for r in memdb.read_records(os.path.join(self.projects, 'P', 'S.jsonl'))[0]]
        rows = self.conn.execute('SELECT c.pos, c.ts, c.kind, k.origin, k.open, k.pushed, k.vec_pushed FROM chunks c JOIN keys k ON k.id = c.rowid '
                                 'ORDER BY c.rowid').fetchall()
        self.assertEqual(rows, [(pos[0], TS, 'owner', None, 0, 0, 0),  # another computer's copy of our record: out in our batches as ours
                                (pos[1], TS, 'owner', None, 0, 1, 1),
                                (pos[2], TS, 'owner', 'HOMEPC', 0, 1, 1)])

    def test_forget_deletes_here_for_good_and_tells_the_others(self):
        self.write('P/S.jsonl', [owner_line('секрет 42'), claude_line('ответ')])
        self.update()
        pos = self.conn.execute("SELECT pos FROM chunks WHERE kind = 'owner'").fetchone()[0]
        self.conn.execute("INSERT INTO vecs SELECT rowid, 0, conv, X'01' FROM chunks")
        self.assertEqual(memdb.forget(self.conn, 'S', pos), 1)
        self.assertEqual((self.kinds_of('S'), search(self.conn, 'секрет')), (['claude'], []))
        self.assertEqual(self.conn.execute('SELECT count(*) FROM vecs').fetchone(), (1,))
        self.assertEqual(self.conn.execute('SELECT count(*) FROM outbox').fetchone(), (1,))
        self.update(rebuild=True)  # the transcript still holds it: it does not come back
        self.write('P/S.jsonl', [owner_line('секрет 42')])  # nor when the file is rewritten
        self.update()
        self.assertEqual(self.kinds_of('S'), ['claude'])
        self.assertEqual(memdb.forget(self.conn, 'S', pos), 0)
        self.assertFalse(self.conn.in_transaction)

    def test_forget_takes_every_copy(self):  # a resumed session copies its history into a new transcript: one text under several convs
        for conv in ('S1', 'S2', 'S3'):
            self.write('P/%s.jsonl' % conv, [owner_line('секрет 42'), claude_line('ответ')])
        self.update()
        h = memdb.text_hash('секрет 42')
        memdb.forget_key(self.conn, 'S3', 'owner', h, 0)  # one copy forgotten earlier (0.9.1 forgot one conv only)
        pos = self.conn.execute("SELECT pos FROM chunks WHERE conv = 'S1' AND kind = 'owner'").fetchone()[0]
        self.assertEqual(memdb.forget(self.conn, 'S1', pos), 2)
        self.assertEqual(search(self.conn, 'секрет'), [])
        self.assertEqual([self.kinds_of(c) for c in ('S1', 'S2', 'S3')], [['claude']] * 3)  # 'ответ' is another record at another pos: it stays
        self.assertEqual(sorted(json.loads(l)['key'][0] for (l,) in self.conn.execute('SELECT line FROM outbox')), ['S1', 'S2', 'S3'])
        self.assertFalse(self.conn.in_transaction)

    def test_forget_takes_the_copy_in_the_transcript_of_a_helper(self):
        # it starts with the history of the chat: the words of the owner are a task there, Claude's a reply of the helper
        history = [owner_line('секрет 42'), claude_line('ответ про секрет')]
        self.write('P/S1.jsonl', history)
        self.write('P/S1/subagents/agent-a1.jsonl', history + [owner_line('сделай'), claude_line('готово')])
        self.update()
        key = lambda conv, cls, text: [conv, cls, memdb.text_hash(text), 0]
        for text, main, helper in (('секрет 42', 'owner', 'task'), ('ответ про секрет', 'claude', 'sub')):
            pos = self.conn.execute("SELECT pos FROM chunks WHERE conv = 'S1' AND kind = ?", (main,)).fetchone()[0]
            self.assertEqual(memdb.forget_preview(self.conn, 'S1', pos)['copies'], 1)
            self.assertEqual(memdb.forget(self.conn, 'S1', pos), 2)
            self.assertEqual([json.loads(l)['key'] for (l,) in self.conn.execute('SELECT line FROM outbox ORDER BY seq DESC LIMIT 2')][::-1],
                             [key('S1', main, text), key('agent-a1', helper, text)])  # each under its own class, as 0.14 knows it
        self.assertEqual(search(self.conn, 'секрет'), [])
        self.assertEqual(self.kinds_of('agent-a1'), ['task', 'report'])
        self.write('P/S1/subagents/agent-a2.jsonl', history)  # and a helper started later
        self.update()
        self.update(rebuild=True)
        self.assertEqual((search(self.conn, 'секрет'), self.rows_of('agent-a2')), ([], 0))
        self.write('P/S2/subagents/agent-a3.jsonl', [owner_line('план 7'), claude_line('ок')])  # the other way round
        self.update()
        self.assertEqual(memdb.forget(self.conn, 'agent-a3', 0), 1)
        self.write('P/S2.jsonl', [owner_line('план 7')])
        self.update()
        self.assertEqual(self.rows_of('S2'), 0)

    def test_a_row_of_a_helper_dropped_as_read_in_our_open_folder_leaves_the_owners_forget_of_its_text_trusted(self):
        h = memdb.text_hash('секрет 42')
        memdb.forget_key(self.conn, 'S1', 'owner', h, 0)
        memdb._drop(self.conn, 'agent-a1', ('task', h, 0), False)
        self.assertEqual(memdb.history_texts(self.conn), set())

    def test_forget_takes_both_records_of_one_pos_in_every_copy(self):  # a text block and a tool call in one assistant line
        line = claude_line('секрет 42')
        line['message']['content'].append(tool_line('Bash', command='echo секрет-77')['message']['content'][0])
        for conv in ('S1', 'S2'):
            self.write('P/%s.jsonl' % conv, [owner_line('вопрос'), line])
        self.update()
        pos = self.conn.execute("SELECT pos FROM chunks WHERE conv = 'S1' AND kind = 'claude'").fetchone()[0]
        self.assertEqual(self.conn.execute("SELECT count(*) FROM chunks WHERE conv = 'S1' AND pos = ?", (pos,)).fetchone(), (2,))
        self.assertEqual(memdb.forget(self.conn, 'S1', pos), 4)
        self.assertEqual([self.kinds_of(c) for c in ('S1', 'S2')], [['owner']] * 2)

    def test_connect_sweeps_the_copies_an_old_forget_left_once(self):  # 0.9.1 and earlier forgot one conv only
        for conv in ('S1', 'S2'):
            self.write('P/%s.jsonl' % conv, [owner_line('секрет 42'), claude_line('ответ')])
        self.update()
        memdb.forget_key(self.conn, 'S1', 'owner', memdb.text_hash('секрет 42'), 0)
        self.conn.execute('UPDATE keys SET pushed = 1')
        self.conn.execute("DELETE FROM meta WHERE key IN ('forget_sweep', 'restart_share')")  # as a 0.9.1 index has it
        self.conn.close()
        self.conn = connect(self.db)
        self.addCleanup(self.conn.close)
        self.assertEqual([self.kinds_of(c) for c in ('S1', 'S2')], [['claude']] * 2)
        self.assertEqual([memdb.meta(self.conn, k) for k in ('forget_sweep', 'restart_share')], ['1', '1'])  # the S2 copy was out: the share starts anew
        self.assertEqual(self.conn.execute('SELECT count(*) FROM outbox').fetchone(), (1,))  # the 0.9.1 line only: every computer sweeps its own
        with mock.patch.object(memdb, 'forget_text') as sweep:
            connect(self.db).close()
        sweep.assert_not_called()

    def test_forget_takes_other_occurrences_and_keeps_the_text_out_under_a_new_conv(self):
        self.write('P/S.jsonl', [owner_line('секрет 42'), claude_line('ответ'), owner_line('секрет 42')])  # n = 0 and 1 of one text
        self.update()
        pos = self.conn.execute("SELECT min(pos) FROM chunks WHERE kind = 'owner'").fetchone()[0]
        self.assertEqual(memdb.forget(self.conn, 'S', pos), 2)
        self.assertEqual(self.kinds_of('S'), ['claude'])
        self.write('P/S2.jsonl', [owner_line('секрет 42'), claude_line('ответ')])  # a resumed session: the same text under a new conv
        self.update()
        self.assertEqual((self.kinds_of('S2'), search(self.conn, 'секрет')), (['claude'], []))

    def test_stage_1_index_gets_keys_and_home_projects_once(self):
        path = os.path.join(os.path.dirname(self.db), 'old.db')
        old = sqlite3.connect(path)
        old.executescript(memdb._SCHEMA.split('-- what a record is')[0])  # the tables of stage 1
        old.executemany('INSERT INTO chunks(text, conv, pos, ts, kind) VALUES(?, ?, ?, ?, ?)',
                        [('да', 'S', 1, TS, 'owner'), ('да', 'S', 2, TS, 'owner'), ('итог', 'A', 1, TS, 'report')])
        old.execute("INSERT INTO vecs VALUES(1, 0, 'S', X'01')")
        old.executemany('INSERT INTO conv_projects VALUES(?, ?)', [('S', 'c:\\users\\ann\\proj'), ('A', 'c:\\_git\\x')])
        old.commit()
        old.close()
        conn = connect(path, home='C:\\Users\\Ann')
        self.addCleanup(conn.close)
        self.assertEqual(conn.execute('SELECT id, conv, cls, n, origin, pushed FROM keys ORDER BY id').fetchall(),
                         [(1, 'S', 'owner', 0, None, 0), (2, 'S', 'owner', 1, None, 0), (3, 'A', 'sub', 0, None, 0)])
        self.assertEqual(sorted(conn.execute('SELECT * FROM conv_projects')), [('A', 'c:\\_git\\x'), ('S', '~\\proj')])
        self.assertEqual(conn.execute('SELECT count(*) FROM vecs').fetchone(), (1,))
        conn.close()
        again = connect(path, home='C:\\Users\\other')  # once: a second home does not touch the keys again
        self.addCleanup(again.close)
        self.assertEqual(sorted(again.execute('SELECT * FROM conv_projects')), [('A', 'c:\\_git\\x'), ('S', '~\\proj')])

    def test_secret_not_searchable(self):
        self.write('P/S.jsonl', [owner_line('вот password=hunter22 для теста')])
        self.update()
        self.assertEqual(search(self.conn, 'hunter22'), [])
        self.assertIn('[скрыто]', search(self.conn, 'теста')[0]['snippet'])

    def test_project_scope_and_subagent_inherits(self):
        wt = 'C:\\a\\.claude\\worktrees\\w1\\src'  # a worktree of C:\a is the same project
        self.write('P1/S1.jsonl', [owner_line('ёжик в тумане', cwd=wt)])
        self.write('P1/S1/subagents/workflows/wf_1/agent-a1.jsonl', [owner_line('найди ёжик', cwd='')])  # no cwd: the project comes from the parent
        self.write('P2/S2.jsonl', [owner_line('ёжик в другом проекте', cwd='C:\\b')])
        self.update()
        hits = search(self.conn, 'ёжик', project=[project_key('C:\\a')])
        self.assertEqual({h['conv'] for h in hits}, {'S1', 'agent-a1'})
        self.assertEqual({h['parent'] for h in hits}, {'', 'S1'})
        self.assertEqual(len(search(self.conn, 'ёжик')), 3)
        # several keys (a project and its aliases): the conversations of all of them, a subagent still with its parent's
        both = search(self.conn, 'ёжик', project=[project_key('C:\\b'), project_key('C:\\a')])
        self.assertEqual({h['conv'] for h in both}, {'S1', 'agent-a1', 'S2'})
        self.assertEqual({h['conv'] for h in search(self.conn, 'ёжик', project=[project_key('C:\\b'), project_key('C:\\нет')])}, {'S2'})
        self.assertEqual(search(self.conn, 'ёжик', project=[]), [])

    def test_hit_carries_the_chunk_rowid(self):
        self.write('P/S.jsonl', [owner_line('первое'), owner_line('второе ёжик')])
        self.update()
        hit = search(self.conn, 'ёжик')[0]
        self.assertEqual(self.conn.execute('SELECT pos, text FROM chunks WHERE rowid = ?', (hit['id'],)).fetchone(), (hit['pos'], 'второе ёжик'))

    def test_fts_syntax_never_raises(self):
        self.write('P/S.jsonl', [owner_line('C++ и foo bar')])
        self.update()
        for q in ['C++', '"', 'a AND', '-x', 'foo:bar', '*', 'NEAR(', '', '___']:
            search(self.conn, q)  # без исключения
        self.assertEqual(search(self.conn, ''), [])
        self.assertEqual(len(search(self.conn, 'foo zzz')), 1)  # all words missing -> any word

    def test_owner_ranks_above_subagent_chatter(self):
        filler = [owner_line('разговор %d про другое' % i) for i in range(6)]
        self.write('P/S.jsonl', filler + [owner_line('редкослово и ещё пара слов')])
        self.write('P/S/subagents/agent-a1.jsonl', [claude_line('редкослово'), claude_line('итог')])  # shorter, so it would win on bm25 alone; the last sub text is a report, not chatter
        self.update()
        self.assertEqual([h['kind'] for h in search(self.conn, 'редкослово')], ['owner', 'sub'])

    def test_budget_and_limit(self):
        self.write('P/S.jsonl', [owner_line('бюджет ' + 'слово ' * 200 + str(i), ts='2026-10-13T10:00:%02d.000Z' % i) for i in range(50)])  # one timestamp each: a same snippet at one time is a repeat
        self.update()
        hits = search(self.conn, 'бюджет')
        self.assertLessEqual(len(hits), 8)
        self.assertLessEqual(sum(len(h['snippet']) for h in hits), 7000)
        self.assertEqual(len(search(self.conn, 'бюджет', limit=3)), 3)
        small = search(self.conn, 'бюджет', budget=300)
        self.assertTrue(0 < len(small) < len(hits) and sum(len(h['snippet']) for h in small) <= 300)

    def test_the_mods_own_calls_are_not_hits(self):
        self.write('P/S.jsonl', [owner_line('проба кнопки'), tool_line('Bash', command='проба кнопки'), tool_line('mcp__cacheguard__recall', query='проба кнопки')])
        self.update()
        self.assertEqual(self.kinds_of('S'), ['owner', 'tool'])  # index time: the mod's own call gets no row
        # an index built before that holds such rows, and a person may quote one
        ins = "INSERT INTO chunks(text, conv, pos, ts, kind) VALUES('mcp__cacheguard__recall: проба кнопки', 'S', ?, ?, ?)"
        self.conn.execute(ins, (1, TS, 'tool'))
        self.conn.execute(ins, (2, TS, 'owner'))
        found = [self.conn.execute('SELECT kind, text FROM chunks WHERE rowid = ?', (h['id'],)).fetchone() for h in search(self.conn, 'проба кнопки')]
        self.assertEqual(sorted(found), [('owner', 'mcp__cacheguard__recall: проба кнопки'), ('owner', 'проба кнопки'), ('tool', 'Bash: проба кнопки')])

    def test_word_hits_skip_tool_chunks_of_both_names(self):
        ins = "INSERT INTO chunks(text, conv, pos, ts, kind) VALUES(?, 'S', ?, ?, 'tool')"
        for i, text in enumerate(('mcp__cacheguard__recall: проба кнопки', 'mcp__alethite__recall: проба кнопки', 'Bash: проба кнопки')):
            self.conn.execute(ins, (text, i, TS))
        self.assertEqual([self.conn.execute('SELECT text FROM chunks WHERE rowid = ?', (h['id'],)).fetchone()[0] for h in search(self.conn, 'проба кнопки')],
                         ['Bash: проба кнопки'])

    def test_resumed_session_copy_is_one_hit(self):
        # Claude Code copies the history of a resumed session into the new transcript: the same message under two convs
        later = '2026-10-14T10:00:00.000Z'
        self.write('P/S1.jsonl', [owner_line('ёжик в тумане'), owner_line('второй ёжик', ts=later)])
        self.write('P/S2.jsonl', [owner_line('ёжик в тумане'), owner_line('второй ёжик', ts=later), owner_line('новый ёжик', ts=later)])
        self.update()
        hits = search(self.conn, 'ёжик')
        self.assertEqual(len(hits), 3)
        self.assertEqual(len({(h['kind'], h['ts'], h['snippet']) for h in hits}), 3)
        self.assertEqual(search(self.conn, 'ёжик', limit=3), hits)  # the limit counts kept hits: 5 rows match, 3 messages are shown
        self.assertEqual(search(self.conn, 'ёжик', budget=sum(len(h['snippet']) for h in hits)), hits)  # and so does the budget
        self.assertEqual(len(search(self.conn, 'ёжик', limit=2)), 2)

    def test_same_text_at_another_time_is_not_a_repeat(self):
        self.write('P/S1.jsonl', [owner_line('ёжик в тумане')])
        self.write('P/S2.jsonl', [owner_line('ёжик в тумане', ts='2026-10-14T10:00:00.000Z')])
        self.update()
        self.assertEqual(len(search(self.conn, 'ёжик')), 2)

    def test_last_subagent_text_is_report(self):
        self.write('P/S/subagents/agent-a1.jsonl', [owner_line('сделай'), claude_line('шаг1'), claude_line('итог1')])
        self.update()
        self.assertEqual(self.kinds_of('agent-a1'), ['task', 'sub', 'report'])
        self.write('P/S/subagents/agent-a1.jsonl', [claude_line('итог2')], 'ab')
        self.update()
        self.assertEqual(self.kinds_of('agent-a1'), ['task', 'sub', 'sub', 'report'])
        self.assertEqual(self.conn.execute("SELECT text FROM chunks WHERE kind = 'report'").fetchall(), [('итог2',)])

    def test_expand_and_owner_count(self):
        self.write('P/S.jsonl', [
            owner_line('раз', ts='2026-10-12T23:00:00.000Z'), claude_line('два'), owner_line('три'),
            claude_line('четыре'), owner_line('пять'), claude_line('x' * 3000)])
        self.update()
        pos = [r[0] for r in self.conn.execute('SELECT pos FROM chunks ORDER BY pos')]
        self.assertEqual([r['pos'] for r in expand(self.conn, 'S', pos[2], radius=1)], pos[1:4])
        self.assertEqual([r['pos'] for r in expand(self.conn, 'S', pos[0], radius=1)], pos[:2])
        self.assertEqual(expand(self.conn, 'S', 1), [])
        rows = expand(self.conn, 'S', pos[5], radius=5)
        self.assertEqual((len(rows), rows[-1]['text']), (6, 'x' * 3000))  # the hit whole
        self.assertEqual(expand(self.conn, 'S', pos[4], radius=1)[-1]['text'], 'x' * 1499 + '…')  # a neighbour cut, and it says so
        rows = expand(self.conn, 'S', pos[5], radius=5, budget=3004)  # 3000 for the hit + 4 for 'пять': only the nearest neighbour fits
        self.assertEqual([r['pos'] for r in rows], [pos[4], pos[5]])
        self.assertEqual([r['text'] for r in expand(self.conn, 'S', pos[5], radius=5, budget=2000)], ['x' * 1999 + '…'])
        self.assertEqual(owner_count(self.conn, '2026-10-13'), 2)
        self.assertEqual(owner_count(self.conn, '2026-10-12', '2026-10-13'), 1)

    def test_expand_shows_every_record_of_a_long_message_and_no_more_of_a_lesson_than_the_owner_saw(self):
        line = claude_line('x' * 9000)
        line['message']['content'] += [{'type': 'text', 'text': 'y' * 9000}, tool_line('Bash', command='ls')['message']['content'][0]]
        self.write('P/S.jsonl', [owner_line('вопрос'), line])
        self.update()
        self.assertEqual([(r['text'][0], len(r['text']), r['text'][-1]) for r in expand(self.conn, 'S', len(json.dumps(owner_line('вопрос'), ensure_ascii=False).encode()) + 1)],
                         [('x', 7000 - 1500 - 8, '…'), ('y', 1500, '…'), ('B', 8, 's')])
        self.conn.execute("INSERT INTO chunks(rowid, text, conv, pos, ts, kind) VALUES(99, ?, 'L', 5, ?, 'lesson')", ('z' * 3000, TS))
        self.conn.execute("INSERT INTO keys(id, conv, cls, hash, n) VALUES(99, 'L', 'lesson', 'h', 0)")
        self.assertEqual(expand(self.conn, 'L', 5)[0]['text'], 'z' * 1499 + '…')  # SHOWN_CHARS of lessons.ts: the owner's dialog shows as much

    def test_expand_is_scoped_to_the_project_unless_all(self):
        self.write('P1/S1.jsonl', [owner_line('свой ёжик', cwd='C:\a'), claude_line('ответ')])
        self.write('P2/S2.jsonl', [owner_line('чужой ёжик', cwd='C:\b'), claude_line('ответ')])
        self.update()
        mine = [project_key('C:\a')]
        pos = lambda c: self.conn.execute('SELECT min(pos) FROM chunks WHERE conv = ?', (c,)).fetchone()[0]
        self.assertEqual(expand(self.conn, 'S2', pos('S2'), project=mine), [])
        self.assertEqual(len(expand(self.conn, 'S2', pos('S2'))), 2)  # no project: all
        self.assertEqual(len(expand(self.conn, 'S1', pos('S1'), project=mine)), 2)

    def test_expand_same_rows_via_keys(self):
        self.write('P/S.jsonl', [owner_line('раз'), claude_line('два'), owner_line('три'), claude_line('четыре')])
        self.update()
        for i in (5, 1, 3):  # imported rows of the same conversation, out of order, one sharing a pos
            rid = self.conn.execute("INSERT INTO chunks(text, conv, pos, ts, kind) VALUES(?, 'S', ?, '2026-10-14T10:00:00.000Z', 'owner')",
                                    ('чужое%d' % i, 100 + i % 2)).lastrowid
            self.conn.execute("INSERT INTO keys(id, conv, cls, hash, n, origin) VALUES(?, 'S', 'owner', ?, 0, 'A')", (rid, 'h%d' % i))
        old = self.conn.execute('SELECT pos, ts, kind, substr(text, 1, 1500) FROM chunks WHERE conv = ? ORDER BY pos, rowid', ('S',)).fetchall()
        pos = old[len(old) // 2][0]
        want = [dict(zip(('pos', 'ts', 'kind', 'text'), r)) for r in old]
        self.assertEqual([{k: r[k] for k in ('pos', 'ts', 'kind', 'text')} for r in expand(self.conn, 'S', pos, radius=50)], want)
        got = expand(self.conn, 'S', pos, radius=50)
        self.assertEqual([r['origin'] for r in got], ['A' if r['text'].startswith('чужое') else None for r in got])  # whose each row is, for the mod's mark

    def test_owner_count_leaves_out_what_the_mod_sent(self):  # the results of background runs go out as the owner's message
        sent = ['[al-bg] Background process "a" finished: exit code 0, ended 10:00, ran 1 min.',
                'Background process "a" finished: exit code 0, ended 10:00, ran 1 min.',  # the three texts of 0.14, without the mark
                'Фоновый процесс «a» закончился: код 0, конец 10:00, шёл 1 мин.',
                'Фоновий процес «a» завершився: код 0, кінець 10:00, тривав 1 хв.']
        mine = ['раз', 'что пишет [al-bg] в начале?', 'Background process "a" hangs, why?']
        self.write('P/S.jsonl', [owner_line(x, ts='2026-10-14T10:00:%02d.000Z' % i) for i, x in enumerate(sent + mine)])
        self.update()
        self.assertEqual(owner_count(self.conn, '2026-10-01'), len(mine))
        self.assertEqual(self.conn.execute("SELECT count(*) FROM chunks WHERE kind = 'owner'").fetchone()[0], len(sent + mine))  # search has them all

    def test_owner_count_skips_other_computers(self):
        self.write('P/S.jsonl', [owner_line('раз'), owner_line('два'), owner_line('три')])
        self.update()
        for i in range(3):  # imported from computer A
            self.add_imported('A', i)
        self.assertEqual(owner_count(self.conn, '2026-10-01', machine='B'), 3)
        self.add_imported('B', 9)  # taken back from our own folder: ours too
        self.assertEqual(owner_count(self.conn, '2026-10-01', machine='B'), 4)

    def test_sweep_imports_takes_this_computers_name_when_the_index_has_none(self):  # an index synced by 0.9.1 or older, sync off
        self.add_imported('NOTEBOOK', 0, LEAK)
        self.add_imported('HOMEPC', 1, LEAK)  # ours, read back from our own folder
        memdb.sweep_imports(self.conn, 'HOMEPC')
        self.assertEqual(self.conn.execute('SELECT pos FROM chunks WHERE text = ?', (LEAK,)).fetchall(), [(101,)])
        self.assertEqual(memdb.meta(self.conn, 'import_sweep'), '1')
        self.assertEqual(memdb.meta(self.conn, 'machine'), 'HOMEPC')

    def test_sweep_imports_names_this_computer_also_when_the_sweep_ran_before(self):  # swept by 0.11.0, still without meta.machine
        memdb.sweep_imports(self.conn, 'HOMEPC')
        self.conn.execute("DELETE FROM meta WHERE key = 'machine'")
        self.add_imported('HOMEPC', 2)  # our own rule read back from our folder
        memdb.sweep_imports(self.conn, 'HOMEPC')
        self.assertEqual(memdb.meta(self.conn, 'machine'), 'HOMEPC')
        self.assertIsNone(self.conn.execute("SELECT NULLIF(origin, (SELECT value FROM meta WHERE key = 'machine')) FROM keys WHERE hash = 'h2'").fetchone()[0])

    # the forgotten text must leave the bytes of the index file, not only the answers of a search: FTS5 keeps the words of a deleted row in
    # its segments until they are merged, and SQLite built without SECURE_DELETE (python.org on Windows, as said) leaves the row in a free page
    SECRET = 'deploy with token zzqxmarkeralpha99 now'
    TERM = b'zzqxmarkeralpha99'  # the word as FTS5 keeps it; the filler below has no word in z, so none shares its first bytes
    VEC = bytes(range(200, 216)) * 4

    def index_bytes(self):
        """Every file of the index as it lies on disk: the database and any journal or WAL beside it."""
        out = b''
        for p in (self.db, self.db + '-journal', self.db + '-wal'):
            if os.path.exists(p):
                with open(p, 'rb') as f:  # closed at once: Windows will not delete a temp folder with a file open in it
                    out += f.read()
        return out

    def big_index(self):
        """A few hundred pages, the secret and its vector in the middle, as in a real index. The rowid of the secret."""
        rnd = __import__('random').Random(1)
        words = lambda: ' '.join(''.join(rnd.choice('abcdefghijklmnop') for _ in range(rnd.randint(3, 9))) for _ in range(30))
        self.write('P/S.jsonl', [owner_line(words()) for _ in range(600)] + [owner_line(self.SECRET)] + [owner_line(words()) for _ in range(200)])
        self.update()
        rid = self.conn.execute('SELECT rowid FROM chunks WHERE text = ?', (self.SECRET,)).fetchone()[0]
        self.conn.execute('INSERT INTO vecs VALUES(?, 0, ?, ?)', (rid, 'S', self.VEC))
        b = self.index_bytes()  # else the checks below prove nothing (counts: a failed assertIn would print the whole file)
        self.assertTrue(b.count(self.TERM) and b.count(self.SECRET.encode()) and b.count(self.VEC))
        return rid

    def assert_gone(self):
        b = self.index_bytes()
        self.assertEqual((b.count(self.TERM), b.count(self.SECRET.encode()), b.count(self.VEC)), (0, 0, 0))
        self.assertEqual(self.conn.execute("SELECT count(*) FROM chunks WHERE chunks MATCH 'zzqxmarkeralpha99'").fetchone(), (0,))

    def test_every_index_connection_zeroes_what_it_deletes(self):
        self.assertEqual(self.conn.execute('PRAGMA secure_delete').fetchone(), (1,))

    def test_forget_leaves_no_byte_of_the_text_in_the_index_file(self):
        rid = self.big_index()
        pos = self.conn.execute('SELECT pos FROM chunks WHERE rowid = ?', (rid,)).fetchone()[0]
        self.assertEqual(memdb.forget(self.conn, 'S', pos), 1)
        self.assert_gone()
        self.assertIsNone(memdb.meta(self.conn, 'fts_optimize'))
        self.assertFalse(self.conn.in_transaction)

    def test_a_forget_inside_a_run_marks_the_index_and_the_next_merge_takes_the_words(self):  # a batch, a merge, apply_forgets
        rid = self.big_index()
        cls, h = self.conn.execute('SELECT cls, hash FROM keys WHERE id = ?', (rid,)).fetchone()
        self.conn.execute('BEGIN IMMEDIATE')
        with self.conn:
            memdb.forget_text(self.conn, cls, h, push=False)
        self.assertEqual(memdb.meta(self.conn, 'fts_optimize'), '1')
        self.assertGreater(self.index_bytes().count(self.TERM), 0)  # the row is gone, its words are not: only the merge takes them
        self.assertTrue(memdb.optimize_fts(self.conn))
        self.assert_gone()
        self.assertIsNone(memdb.meta(self.conn, 'fts_optimize'))
        self.assertFalse(memdb.optimize_fts(self.conn))  # nothing went since: no second rewrite of the word index

    def test_vacuum_takes_the_bytes_an_older_version_forgot_once(self):  # 0.13 had no secure_delete
        self.conn.execute('PRAGMA secure_delete = OFF')
        rid = self.big_index()
        cls, h = self.conn.execute('SELECT cls, hash FROM keys WHERE id = ?', (rid,)).fetchone()
        self.conn.execute('BEGIN IMMEDIATE')
        with self.conn:
            memdb.forget_text(self.conn, cls, h, push=False)
        self.assertGreater(self.index_bytes().count(self.SECRET.encode()), 0)
        self.conn.execute('PRAGMA secure_delete = ON')
        reader = sqlite3.connect(self.db, isolation_level=None)
        self.addCleanup(reader.close)
        reader.execute('BEGIN')
        reader.execute('SELECT count(*) FROM meta').fetchone()
        self.conn.execute('PRAGMA busy_timeout = 0')
        self.assertFalse(memdb.vacuum_forgotten(self.conn))  # busy: no error and no mark, the next run tries again
        self.assertIsNone(memdb.meta(self.conn, 'vacuumed'))
        reader.execute('ROLLBACK')

        def small(sql, *a):  # the rewrite is done in memory (PRAGMA temp_store): a big index on a small computer
            if sql == 'VACUUM':
                raise MemoryError
            return self.conn.execute(sql, *a)
        self.assertFalse(memdb.vacuum_forgotten(mock.Mock(execute=small)))
        self.assertIsNone(memdb.meta(self.conn, 'vacuumed'))
        self.assertTrue(memdb.vacuum_forgotten(self.conn))
        self.assert_gone()
        self.assertFalse(memdb.vacuum_forgotten(self.conn))
        self.assertFalse(self.conn.in_transaction)

    def test_a_forget_from_an_open_share_marks_the_index_too(self):
        rid = self.add_imported('A', 0, self.SECRET)
        self.conn.execute("INSERT INTO vecs VALUES(?, 0, 'X', ?)", (rid, self.VEC))
        self.conn.execute('BEGIN IMMEDIATE')
        with self.conn:
            self.assertEqual(memdb.forget_from(self.conn, 'A', 'owner', 'h0'), 1)
        self.assertEqual([self.conn.execute('SELECT count(*) FROM %s' % tb).fetchone()[0] for tb in ('chunks', 'vecs', 'keys')], [0, 0, 0])
        self.assertEqual(memdb.meta(self.conn, 'fts_optimize'), '1')
        self.assertTrue(memdb.optimize_fts(self.conn))
        self.assertEqual(self.index_bytes().count(self.TERM), 0)

    def test_a_masked_row_leaves_no_byte_of_the_secret_once_merged(self):  # sweep_imports changes the text in place
        self.add_imported('NOTEBOOK', 0, LEAK)
        memdb.sweep_imports(self.conn, 'HOMEPC')
        self.assertEqual(memdb.meta(self.conn, 'fts_optimize'), '1')
        self.assertTrue(memdb.optimize_fts(self.conn))
        self.assertEqual(self.index_bytes().count(b'abcdefghijklmnopqrstuvwx73'), 0)

    def test_a_busy_index_keeps_the_mark_for_the_next_run(self):
        self.add_imported('A', 0, self.SECRET)
        self.conn.execute('BEGIN IMMEDIATE')
        with self.conn:
            memdb.forget_from(self.conn, 'A', 'owner', 'h0')
        other = sqlite3.connect(self.db, isolation_level=None)
        self.addCleanup(other.close)
        other.execute('BEGIN IMMEDIATE')
        self.conn.execute('PRAGMA busy_timeout = 0')
        self.assertFalse(memdb.optimize_fts(self.conn))
        self.assertFalse(self.conn.in_transaction)
        other.execute('ROLLBACK')
        self.assertEqual(memdb.meta(self.conn, 'fts_optimize'), '1')
        self.assertTrue(memdb.optimize_fts(self.conn))

    def add_imported(self, origin, i, text=None):
        rid = self.conn.execute("INSERT INTO chunks(text, conv, pos, ts, kind) VALUES(?, 'X', ?, '2026-10-14T10:00:00.000Z', 'owner')",
                                (text or 'чужое%d' % i, 100 + i)).lastrowid
        self.conn.execute('INSERT INTO keys(id, conv, cls, hash, n, origin) VALUES(?, ?, ?, ?, 0, ?)', (rid, 'X', 'owner', 'h%d' % i, origin))
        return rid


if __name__ == '__main__':
    unittest.main()
