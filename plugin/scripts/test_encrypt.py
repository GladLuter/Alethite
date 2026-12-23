"""Stage 5: encrypt on, join, off and status, each one safe to repeat. Two computers as in test_sync, a temporary folder for the share.
Every transcript here is synthetic; a window is a FakeUI that answers as told."""
import contextlib
import glob
import io
import json
import os
import secrets
import shutil
import sqlite3
import subprocess
import sys
import tempfile
import unittest
from unittest import mock
import crypto
import encrypt
import memdb
import sync as cgsync
from test_memdb import search
from test_sync import Computer
from texts import t


class FakeUI:
    """`answers`: what `confirm` says one after the other, "yes" when they run out; `code`: what the entry window gives back (None: cancelled);
    `folder`: what the folder window gives back (None: cancelled)."""

    def __init__(self, answers=(), code=None, folder=None):
        self.answers, self.code, self.folder, self.shown, self.asked, self.entries, self.titles = list(answers), code, folder, [], [], 0, []

    def show_code(self, code):
        self.shown.append(code)

    def confirm(self, text, title=None):
        self.asked.append(text)
        self.titles.append(title)
        return self.answers.pop(0) if self.answers else True

    def ask_code(self):
        self.entries += 1
        return self.code

    def pick_folder(self):
        return self.folder


@unittest.skipUnless(os.name == 'nt', 'DPAPI is Windows only')
class EncryptTest(unittest.TestCase):
    def setUp(self):
        d = tempfile.TemporaryDirectory()
        self.addCleanup(d.cleanup)
        self.root = d.name
        self.share = os.path.join(d.name, 'share')
        os.makedirs(self.share)
        p = mock.patch('urllib.request.build_opener', side_effect=OSError)  # no Ollama to ask for a digest
        p.start()
        self.addCleanup(p.stop)
        self.a, self.b = self.computer('HOMEPC'), self.computer('NOTEBOOK')
        self.a.say('conv-a', 'ёжик в тумане на i3', 'ответ про ёжика')
        self.b.say('conv-b', 'кэш протух на ноутбуке', 'ответ про кэш')
        for c in (self.a, self.b):
            c.index()
            c.embed()

    def computer(self, name):
        c = Computer(self.root, self.share, name)
        self.addCleanup(c.close)
        return c

    def cmd(self, fn, c, ui, *cipher, share=None, **kw):
        """`fn` as the command line runs it for computer `c`: its connection is shut meanwhile (Windows will not replace an open file)."""
        c.close()
        try:
            return fn(c.db, share or c.share, *cipher, c.name, ui, **kw)
        finally:
            with contextlib.suppress(ValueError):  # an encrypted index with no key does not open, and that is the test
                c.open()

    def on(self, c, ui=None, **kw):
        return self.cmd(encrypt.on, c, ui or FakeUI(), 'sqlcipher', **kw)

    def off(self, c):
        """`off` as the command line runs it: the index alone, no window and no sync folder."""
        c.close()
        try:
            return encrypt.off(c.db)
        finally:
            with contextlib.suppress(ValueError):
                c.open()

    def join(self, c, code, ui=None, **kw):
        ui = ui or FakeUI()
        ui.code = code
        return self.cmd(encrypt.join, c, ui, 'sqlcipher', **kw)

    def key(self, c):
        return crypto.load_key(crypto.settings_path(c.db))

    def counts(self, conn):
        return {n: conn.execute('SELECT count(*) FROM ' + n).fetchone()[0] for n in ('chunks', 'keys', 'vecs')}

    def assert_index_pages(self, path, key):
        """The encrypted index file has 16 KB pages: it opens with them and does not open with the default 4096 (so it really has them)."""
        conn = crypto.open_db(path, key, page=crypto.INDEX_PAGE)
        self.assertEqual(conn.execute('PRAGMA cipher_page_size').fetchone(), ('16384',))
        conn.close()
        with self.assertRaises(ValueError) as cm:
            crypto.open_db(path, key)
        self.assertEqual(str(cm.exception), t('key_wrong'))

    def own(self, c):
        return os.path.join(self.share, c.name)

    def flag(self, c):
        return (c.conn.execute("SELECT value FROM meta WHERE key = 'share_unfinished'").fetchone() or (None,))[0]

    def open_history(self, c):
        """C's records in its own folder, open (generation 0), as a version from before sync needed encryption wrote them."""
        c.old = True
        try:
            self.assertEqual(c.sync()['errors'], [])
        finally:
            c.old = False

    def reinstall(self, c):
        """Windows installed anew: the index and the key of `c` are gone, its own history in the sync folder is not."""
        c.close()
        os.remove(c.db)
        crypto.save_key(crypto.settings_path(c.db), None)

    def assert_own_history_left(self, c, res, code):
        """`res` of an `off` while the index here does not hold the own encrypted generation: the folder is not touched, and the recovery
        code brings it all back."""
        path = os.path.join(self.own(c), 'gen-0001')
        self.assertEqual((res['done'], res['notes']), (True, []))
        self.assertEqual(sorted(os.listdir(self.own(c))), ['gen-0001'])
        self.assertIn('batch-00000001.sqlcipher', os.listdir(path))
        self.assertTrue(self.join(c, code)['done'])
        self.assertEqual(c.rows(), 2)

    # on
    def test_on(self):
        a = self.a
        self.open_history(a)  # an open history in the share first
        before = self.counts(a.conn)
        self.assertTrue(all(before.values()))
        ui, out, err = FakeUI(), io.StringIO(), io.StringIO()
        with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
            res = self.on(a, ui)
        self.assertEqual((res['action'], res['done'], res['notes']), ('on', True, []))
        self.assertTrue(crypto.is_encrypted(a.db))
        self.assertEqual(self.counts(a.conn), before)
        self.assert_index_pages(a.db, self.key(a))
        self.assertEqual([h['conv'] for h in search(a.conn, 'ёжик')], ['conv-a'])  # the full-text index came over too
        self.assertFalse(os.path.exists(a.db + '.plain'))
        self.assertFalse(os.path.exists(a.db + '.cg-new'))
        self.assertEqual(len(ui.shown), 1)
        key = self.key(a)
        self.assertEqual(crypto.parse_code(ui.shown[0]), key)
        for secret in (ui.shown[0], key.hex()):
            for text in (json.dumps(res), out.getvalue(), err.getvalue(), *ui.asked):
                self.assertNotIn(secret, text)
        self.assertEqual(ui.asked, [t('dlg_code_saved'), t('dlg_delete_plain', path=a.db + '.plain'), t('dlg_delete_old_share', n=1)])
        gen = cgsync.generation(self.own(a))
        self.assertEqual((gen.n, gen.cipher, gen.fingerprint), (1, 'sqlcipher', crypto.fingerprint(key)))
        self.assertEqual([n for n in os.listdir(self.own(a)) if n.startswith('batch-')], [])
        self.assertEqual(sorted(os.listdir(gen.path)), ['batch-00000001.sqlcipher', 'generation.json'])

    def test_on_keep_plain_then_repeat(self):
        a = self.a
        ui = FakeUI([True, False])  # the code is saved; the open copy is not to go yet
        res = self.on(a, ui)
        plain = a.db + '.plain'
        self.assertEqual((res['done'], res['notes']), (False, [t('note_plain_kept', path=plain)]))
        self.assertTrue(os.path.exists(plain))
        self.assertTrue(crypto.is_encrypted(a.db))
        self.assertIn(t('note_plain_kept', path=plain), encrypt.status(a.db)['notes'])
        again = FakeUI()
        self.assertTrue(self.on(a, again)['done'])
        self.assertFalse(os.path.exists(plain))
        self.assertEqual((len(ui.shown), again.shown), (1, []))
        self.assertEqual(again.asked, [t('dlg_delete_plain', path=plain)])
        self.assertEqual(encrypt.status(a.db)['notes'], [])

    def test_on_code_not_saved(self):
        a = self.a
        before = self.counts(a.conn)
        res = self.on(a, FakeUI([False]))
        self.assertEqual((res['done'], res['notes']), (False, [t('code_not_saved')]))
        self.assertIsNone(self.key(a))
        self.assertFalse(crypto.is_encrypted(a.db))
        self.assertEqual((self.counts(a.conn), os.listdir(self.share)), (before, []))

    def old_backup(self, c):
        """An index of before stage 2 beside the index of `c`: no keys and no vecs in it."""
        backup = os.path.join(os.path.dirname(c.db), 'index.before-stage2.db')
        old = sqlite3.connect(backup)
        old.execute('CREATE VIRTUAL TABLE chunks USING fts5(text, conv UNINDEXED, pos UNINDEXED, ts UNINDEXED, kind UNINDEXED)')
        old.execute("INSERT INTO chunks VALUES('старый ёж', 'c', 1, 't', 'owner')")
        old.commit()
        old.close()
        return backup

    def test_on_backup(self):
        a = self.a
        backup = self.old_backup(a)
        ui = FakeUI()
        self.assertTrue(self.on(a, ui)['done'])
        self.assertTrue(crypto.is_encrypted(a.db) and crypto.is_encrypted(backup))
        self.assertFalse(os.path.exists(backup + '.plain'))
        self.assert_index_pages(backup, self.key(a))
        conn = crypto.open_db(backup, self.key(a), page=crypto.INDEX_PAGE)
        self.assertEqual(conn.execute('SELECT text FROM chunks').fetchall(), [('старый ёж',)])
        conn.close()
        self.assertIn(t('dlg_delete_plain', path=backup + '.plain'), ui.asked)

    def test_on_refuses_other_encrypted(self):  # with a key here no second one is made: the one key of all is joined
        self.assertTrue(self.on(self.b)['done'])
        a, ui = self.a, FakeUI()
        crypto.save_key(crypto.settings_path(a.db), secrets.token_bytes(32))
        with self.assertRaises(ValueError) as cm:
            self.on(a, ui)
        self.assertEqual(str(cm.exception), t('encrypt_use_join', machine='NOTEBOOK'))
        self.assertEqual((ui.shown, ui.asked, crypto.is_encrypted(a.db), os.path.exists(self.own(a))), ([], [], False, False))

    def test_on_over_another_key_asks_and_with_no_changes_nothing(self):  # NOTEBOOK may still have its key: its code joins
        self.assertTrue(self.on(self.b)['done'])
        a, ui = self.a, FakeUI([False])
        self.assertEqual(self.on(a, ui), {'action': 'on', 'done': False, 'notes': [t('new_key_declined')]})
        self.assertEqual(ui.asked, [t('dlg_new_key', n=1)])
        self.assertEqual((ui.shown, self.key(a), crypto.is_encrypted(a.db), os.path.exists(self.own(a))), ([], None, False, False))
        self.assertIsNone(a.conn.execute("SELECT value FROM meta WHERE key = 'old_keys'").fetchone())

    def test_on_refuses_key_missing(self):
        a = self.a
        self.assertTrue(self.on(a)['done'])
        crypto.save_key(crypto.settings_path(a.db), None)
        ui = FakeUI()
        with self.assertRaises(ValueError) as cm:
            self.on(a, ui)
        self.assertEqual(str(cm.exception), t('key_missing'))
        self.assertEqual((ui.shown, ui.asked), ([], []))
        self.assertTrue(crypto.is_encrypted(a.db))

    def test_on_after_a_reinstall_is_no_second_key(self):  # the own history in the share is under the old key: its code joins, a new key would orphan it
        a = self.a
        ui = FakeUI()
        self.assertTrue(self.on(a, ui)['done'])
        code = ui.shown[0]
        self.reinstall(a)
        again = FakeUI([False])
        self.assertEqual(self.on(a, again)['notes'], [t('new_key_declined')])
        self.assertEqual((again.shown, again.asked, self.key(a), sorted(os.listdir(self.own(a)))),
                         ([], [t('dlg_new_key', n=1)], None, ['gen-0001']))
        self.assertTrue(self.join(a, code)['done'])
        self.assertEqual(a.rows(), 2)

    def test_on_after_off_on_every_computer_makes_a_new_key_after_yes(self):
        a, b = self.a, self.b
        self.assertTrue(self.on(a)['done'])
        old = self.key(a)
        self.assertTrue(self.join(b, crypto.make_code(old))['done'])
        for c in (a, b):
            self.assertTrue(self.off(c)['done'])
        no = FakeUI([False])
        self.assertFalse(self.on(a, no)['done'])  # No: nothing changes
        self.assertEqual((no.shown, self.key(a), crypto.is_encrypted(a.db), sorted(os.listdir(self.own(a)))), ([], None, False, ['gen-0001']))
        ui = FakeUI()
        self.assertTrue(self.on(a, ui)['done'])
        self.assertEqual(ui.asked[:2], [t('dlg_new_key', n=2), t('dlg_code_saved')])
        self.assertNotEqual(crypto.fingerprint(self.key(a)), crypto.fingerprint(old))
        self.assertEqual(sorted(os.listdir(self.own(a))), ['gen-0002'])  # its own generation under the old key went after Yes
        self.assertEqual(encrypt._shared(self.share)['HOMEPC'].fingerprint, crypto.fingerprint(self.key(a)))
        self.assertTrue(self.on(a, FakeUI())['done'])  # a repeat is not refused for NOTEBOOK, still under the key given up
        self.assertTrue(self.join(b, ui.shown[0])['done'])  # the other computer joins with the new code
        self.assertEqual(a.sync(key=self.key(a))['errors'], [])
        self.assertEqual((a.rows(), b.rows()), (4, 4))

    def lost_key_and_code(self, by_hand):
        """NOTEBOOK is reinstalled and nobody has the code: `off` on HOMEPC, NOTEBOOK's own folder left as it is or deleted by hand, then `on`
        on NOTEBOOK. Yes makes a new key, and HOMEPC joins with its code."""
        a, b = self.a, self.b
        self.assertTrue(self.on(a)['done'])
        self.assertTrue(self.join(b, crypto.make_code(self.key(a)))['done'])
        self.reinstall(b)
        self.assertTrue(self.off(a)['done'])
        if by_hand:
            shutil.rmtree(self.own(b))
        b.open()
        b.index()
        b.embed()
        ui = FakeUI()
        r = self.on(b, ui)
        self.assertTrue(r['done'], r)
        self.assertEqual(ui.asked[0], t('dlg_new_key', n=1 if by_hand else 2))
        self.assertEqual(encrypt._shared(self.share)['NOTEBOOK'].fingerprint, crypto.fingerprint(self.key(b)))
        ja = FakeUI()
        self.assertTrue(self.join(a, ui.shown[0], ja)['done'])
        self.assertNotIn(t('dlg_own_other_key', path=os.path.join(self.own(a), 'gen-0001')), ja.asked)  # its index holds all of its own: no question
        self.assertEqual(b.sync(key=self.key(b))['errors'], [])
        self.assertEqual((a.rows(), b.rows()), (4, 4))
        return sorted(os.listdir(self.own(b)))

    def test_lost_key_and_code_make_a_new_key_after_yes(self):  # its own generation under the old key goes after Yes, unread
        self.assertEqual(self.lost_key_and_code(False), ['gen-0002'])

    def test_lost_key_and_code_with_the_folder_deleted_by_hand(self):
        self.assertEqual(self.lost_key_and_code(True), ['gen-0001'])

    def lost(self, c):
        """The index of `c` is deleted, and its settings hold a key this Windows account cannot open: the settings as they are then."""
        settings = crypto.settings_path(c.db)
        with open(settings, encoding='utf-8') as f:
            fields = {**json.load(f), 'encryptionKey': 'dpapi:AAAA', 'language': 'uk'}
        self.write_settings(settings, fields)
        c.close()
        os.remove(c.db)
        return settings, fields

    def test_an_unreadable_key_with_the_code_lost_gives_way_to_a_new_key_after_yes(self):  # INSTALL: delete the encrypted index, then `on`
        a = self.a
        self.assertTrue(self.on(a)['done'])
        settings = crypto.settings_path(a.db)
        self.write_settings(settings, {'encryptionKey': 'dpapi:AAAA'})
        ui = FakeUI()
        with self.assertRaises(ValueError) as cm:  # an index under the key is still there: the code is asked for
            self.on(a, ui)
        self.assertEqual((str(cm.exception), ui.asked, ui.shown), (t('key_unreadable'), [], []))
        settings, fields = self.lost(a)
        for answers, note in (([False], 'new_key_declined'), ([True, False], 'code_not_saved')):
            self.assertEqual(self.on(a, FakeUI(answers))['notes'], [t(note)])
            with open(settings, encoding='utf-8') as f:
                self.assertEqual(json.load(f), fields)  # nothing was changed
        ui = FakeUI()
        self.assertTrue(self.on(a, ui)['done'])
        self.assertEqual(ui.asked[:2], [t('dlg_new_key', n=1), t('dlg_code_saved')])
        self.assertEqual(crypto.parse_code(ui.shown[0]), self.key(a))
        self.assertTrue(crypto.is_encrypted(a.db))
        a.index()
        self.assertEqual(a.rows(), 2)

    def test_an_unreadable_key_that_nothing_is_encrypted_under_is_asked_about_in_words_of_its_own(self):
        a = self.a
        self.assertTrue(self.on(a)['done'])
        settings, fields = self.lost(a)
        shutil.rmtree(self.own(a))
        no = FakeUI([False])
        self.assertEqual(self.on(a, no)['notes'], [t('new_key_declined')])
        self.assertEqual((no.asked, no.shown), ([t('dlg_lost_key')], []))
        self.assertTrue(self.on(a)['done'])
        self.write_settings(settings, ['broken'])  # a file that is no settings at all is still told, and not written over
        with self.assertRaises(crypto.SettingsBroken):
            self.on(a)

    def both_reinstalled(self):
        """HOMEPC and NOTEBOOK both reinstalled and the code lost: HOMEPC makes a new key after Yes. Its code, for NOTEBOOK to join."""
        a, b = self.a, self.b
        self.assertTrue(self.on(a)['done'])
        self.assertTrue(self.join(b, crypto.make_code(self.key(a)))['done'])
        for c in (a, b):
            self.reinstall(c)
            c.open()
            c.index()
            c.embed()
        ui = FakeUI()
        self.assertTrue(self.on(a, ui)['done'])
        return ui.shown[0]

    def test_a_second_reinstalled_computer_joins_the_new_key_after_yes(self):  # its own folder under the old key goes, not by hand
        a, b = self.a, self.b
        code = self.both_reinstalled()
        old = encrypt._shared(self.share)['NOTEBOOK'].fingerprint
        before_a = sorted(os.listdir(self.own(a)))
        ui = FakeUI()
        r = self.join(b, code, ui)
        self.assertEqual((r['done'], r['notes']), (True, []))
        self.assertEqual(ui.asked, [t('dlg_own_other_key', path=os.path.join(self.own(b), 'gen-0001')), t('dlg_delete_plain', path=b.db + '.plain'),
                                    t('dlg_delete_old_share', n=1)])
        self.assertEqual(sorted(os.listdir(self.own(b))), ['gen-0002'])
        self.assertEqual(encrypt._shared(self.share)['NOTEBOOK'].fingerprint, crypto.fingerprint(self.key(a)))
        self.assertIn(old, cgsync.old_keys(b.conn))
        self.assertEqual(sorted(os.listdir(self.own(a))), before_a)  # the other computer's folder is not touched
        self.assertEqual(a.sync(key=self.key(a))['errors'], [])
        self.assertEqual(b.sync(key=self.key(b))['errors'], [])
        self.assertEqual((a.rows(), b.rows()), (4, 4))
        again = FakeUI()
        self.assertTrue(self.join(b, code, again)['done'])  # a repeat does not ask again
        self.assertEqual(again.asked, [])

    def test_a_second_reinstalled_computer_answering_no_at_join_changes_nothing(self):
        b = self.b
        code = self.both_reinstalled()
        b.conn.execute("DELETE FROM meta WHERE key = 'forget_sweep'")  # as an index of an older version: it is only read, not brought up to date
        b.close()

        def files():
            out = {}
            for d, _, fs in os.walk(self.root):
                for f in fs:
                    with open(os.path.join(d, f), 'rb') as h:
                        out[os.path.relpath(os.path.join(d, f), self.root)] = h.read()
            return out
        before = files()
        ui = FakeUI([False], code=code)
        r = encrypt.join(b.db, b.share, 'sqlcipher', b.name, ui)  # `cmd` would open the index after it
        path = os.path.join(self.own(b), 'gen-0001')
        self.assertEqual(r, {'action': 'join', 'done': False, 'notes': [t('own_other_key_kept', path=path)]})
        self.assertEqual((ui.asked, self.key(b)), ([t('dlg_own_other_key', path=path)], None))
        self.assertEqual(files(), before)

    def test_an_index_of_an_older_version_has_read_nothing_of_the_own_folder_at_join(self):  # it lacks peers.gen: no error, the question
        a, b = self.a, self.b
        code = self.both_reinstalled()
        b.conn.execute('ALTER TABLE peers RENAME TO peers_new')  # peers as before the column gen
        b.conn.execute("CREATE TABLE peers(machine TEXT PRIMARY KEY, last_batch INTEGER NOT NULL DEFAULT 0, skipped TEXT NOT NULL DEFAULT '[]', "
                       "model TEXT, digest TEXT, error TEXT)")
        b.conn.execute('INSERT INTO peers SELECT machine, last_batch, skipped, model, digest, error FROM peers_new')
        b.conn.execute('DROP TABLE peers_new')
        b.close()
        with open(b.db, 'rb') as f:
            before = f.read()
        ui = FakeUI([False], code=code)
        r = encrypt.join(b.db, b.share, 'sqlcipher', b.name, ui)  # `cmd` would open the index after it
        path = os.path.join(self.own(b), 'gen-0001')
        self.assertEqual(r, {'action': 'join', 'done': False, 'notes': [t('own_other_key_kept', path=path)]})
        self.assertEqual(ui.asked, [t('dlg_own_other_key', path=path)])
        with open(b.db, 'rb') as f:
            self.assertEqual(f.read(), before)  # only read
        self.assertTrue(self.join(b, code)['done'])  # Yes brings it up to date as the sync opens it
        self.assertEqual((b.sync(key=self.key(b))['errors'], a.sync(key=self.key(a))['errors'], b.rows(), a.rows()), ([], [], 4, 4))

    def test_join_refuses_an_own_generation_under_another_key_planted_above_one_of_the_code(self):  # Yes would give up what the code reads
        a, b = self.a, self.b
        self.assertTrue(self.on(a)['done'])
        code = crypto.make_code(self.key(a))
        self.assertTrue(self.join(b, code)['done'])
        self.reinstall(b)
        os.remove(os.path.join(b.projects, 'C--work-proj', 'conv-b.jsonl'))  # its own history is then only in its folder of the share
        real = os.path.join(self.own(b), 'gen-0001')
        planted = os.path.join(self.own(b), 'gen-0002')  # by anyone who can write the share: no key, a made-up fingerprint
        shutil.copytree(real, planted)
        with open(os.path.join(planted, 'generation.json'), 'w') as f:
            json.dump({'format': cgsync.FORMAT, 'gen': 2, 'cipher': 'sqlcipher', 'fingerprint': 'de' * 8}, f)

        def files():
            out = {}
            for d, _, fs in os.walk(self.root):
                for f in fs:
                    with open(os.path.join(d, f), 'rb') as h:
                        out[os.path.relpath(os.path.join(d, f), self.root)] = h.read()
            return out
        # a file anyone can add to the genuine generation proves nothing either way: batch 0 nobody reads, a later batch that does not
        # open leaves batch 1, which does
        for junk in (None, 'batch-00000000.sqlcipher', 'batch-%08d.sqlcipher' % (max(cgsync._batches(real, crypto.EXT['sqlcipher'])) + 1)):
            if junk:
                with open(os.path.join(real, junk), 'wb') as f:
                    f.write(os.urandom(4096))
            before = files()
            ui = FakeUI(code=code)
            with self.assertRaises(ValueError) as cm:  # called as the command line calls it: `cmd` would open an index after it
                encrypt.join(b.db, b.share, 'sqlcipher', b.name, ui)
            self.assertEqual(str(cm.exception), t('own_other_key_planted', path=planted), junk)
            self.assertEqual((ui.asked, self.key(b), files()), ([], None, before))  # no question, nothing written, no index made
            if junk:
                os.remove(os.path.join(real, junk))
        shutil.rmtree(planted)  # by hand, as the refusal says
        again = FakeUI()
        self.assertTrue(self.join(b, code, again)['done'])
        self.assertNotIn(t('dlg_own_other_key', path=real), again.asked)
        self.assertEqual(sorted(os.listdir(self.own(b))), ['gen-0001'])
        self.assertEqual((b.rows(), a.sync(key=self.key(a))['errors'], a.rows()), (4, [], 4))  # its own history is read back

    def test_join_alone_under_the_key_refuses_a_planted_newest_generation_over_one_the_code_opens(self):  # not "check the code"
        a = self.a
        self.assertTrue(self.on(a)['done'])
        code = crypto.make_code(self.key(a))
        self.reinstall(a)
        os.remove(os.path.join(a.projects, 'C--work-proj', 'conv-a.jsonl'))  # its history is then only in its folder of the share
        planted = os.path.join(self.own(a), 'gen-0002')  # no key, a made-up fingerprint: the only label the code is checked against
        shutil.copytree(os.path.join(self.own(a), 'gen-0001'), planted)
        with open(os.path.join(planted, 'generation.json'), 'w') as f:
            json.dump({'format': cgsync.FORMAT, 'gen': 2, 'cipher': 'sqlcipher', 'fingerprint': 'de' * 8}, f)

        def files():
            out = {}
            for d, _, fs in os.walk(self.root):
                for f in fs:
                    with open(os.path.join(d, f), 'rb') as h:
                        out[os.path.relpath(os.path.join(d, f), self.root)] = h.read()
            return out
        before = files()
        for other, text in ((crypto.make_code(secrets.token_bytes(32)), t('code_other_key')),
                            (code, t('own_other_key_planted', path=planted))):
            ui = FakeUI(code=other)
            with self.assertRaises(ValueError) as cm:  # as the command line calls it: `cmd` would open an index after it
                encrypt.join(a.db, a.share, 'sqlcipher', a.name, ui)
            self.assertEqual(str(cm.exception), text)
            self.assertEqual((ui.asked, self.key(a), files()), ([], None, before))  # no question, nothing written, no index made
        shutil.rmtree(planted)  # by hand, as the refusal says
        again = FakeUI()
        self.assertTrue(self.join(a, code, again)['done'])
        self.assertEqual(sorted(os.listdir(self.own(a))), ['gen-0001'])
        self.assertEqual((a.sync(key=self.key(a))['errors'], a.rows()), ([], 2))  # its own history is read back

    def test_join_alone_under_the_key_with_a_wrong_code_says_so_and_leaves_the_encrypted_index(self):  # not "the key is wrong" of the index
        a = self.a
        self.assertTrue(self.on(a)['done'])
        key = self.key(a)
        a.close()
        with open(a.db, 'rb') as f:
            before = f.read()
        ui = FakeUI(code=crypto.make_code(secrets.token_bytes(32)))
        with self.assertRaises(ValueError) as cm:  # as the command line calls it
            encrypt.join(a.db, a.share, 'sqlcipher', a.name, ui)
        self.assertEqual(str(cm.exception), t('code_other_key'))
        self.assertEqual((ui.asked, self.key(a)), ([], key))
        with open(a.db, 'rb') as f:
            self.assertEqual(f.read(), before)

    def test_a_generation_is_proven_only_by_a_batch_that_opens_there_and_a_share_that_hiccups_is_no_verdict(self):
        a = self.a
        self.assertTrue(self.on(a)['done'])
        key, gen = self.key(a), cgsync.generation(self.own(a))
        self.assertTrue(cgsync._opened(gen, a.name, key))
        self.assertFalse(cgsync._opened(gen, a.name, secrets.token_bytes(32)))
        self.assertFalse(cgsync._opened(gen, 'NOTEBOOK', key))  # HOMEPC's batch opens with the key, but not as NOTEBOOK's
        with mock.patch.object(cgsync, '_read', side_effect=PermissionError(13, 'denied')):
            with self.assertRaises(PermissionError):  # raised: join stops before it writes, rather than take the batch as broken
                cgsync._opened(gen, a.name, key)

    def test_generations_below_are_tried_from_both_ends_and_only_so_many(self):  # labels anyone can write must not hold a join long
        a = self.a
        self.assertTrue(self.on(a)['done'])
        key, real = self.key(a), os.path.join(self.own(a), 'gen-0001')
        for n in range(2, cgsync.OPEN_TRIES + 4):  # under the fingerprint of the key, with a batch that does not open
            path = os.path.join(self.own(a), 'gen-%04d' % n)
            os.makedirs(path)
            with open(os.path.join(path, 'generation.json'), 'w') as f:
                json.dump({'format': cgsync.FORMAT, 'gen': n, 'cipher': 'sqlcipher', 'fingerprint': crypto.fingerprint(key)}, f)
            with open(os.path.join(path, 'batch-00000001.sqlcipher'), 'wb') as f:
                f.write(os.urandom(4096))
        with open(os.path.join(path, 'generation.json'), 'w') as f:  # the newest under another key
            json.dump({'format': cgsync.FORMAT, 'gen': n, 'cipher': 'sqlcipher', 'fingerprint': 'de' * 8}, f)
        top = cgsync._label(path, n)
        for kept, proven, tries in ((True, True, 1), (False, False, cgsync.OPEN_TRIES)):
            if not kept:
                shutil.rmtree(real)
            with mock.patch.object(cgsync, '_opened', wraps=cgsync._opened) as opened:
                self.assertEqual(cgsync.own_unread_below(None, self.own(a), top, a.name, key), proven)
            self.assertEqual(opened.call_count, tries)
        newest = lambda g, *a: g.n == top.n - 1  # the real one with a full cap of planted labels under it
        with mock.patch.object(cgsync, '_opened', side_effect=newest):
            self.assertTrue(cgsync.own_unread_below(None, self.own(a), top, a.name, key))

    def test_join_asks_as_before_when_a_generation_below_only_has_the_label_of_the_code(self):  # a label is anyone's to copy
        a, b = self.a, self.b
        self.assertTrue(self.on(a)['done'])
        self.assertTrue(self.join(b, crypto.make_code(self.key(a)))['done'])
        real = os.path.join(self.own(b), 'gen-0002')  # its genuine one under the old key, as after an earlier new generation
        os.rename(os.path.join(self.own(b), 'gen-0001'), real)
        with open(os.path.join(real, 'generation.json')) as f:
            label = json.load(f)
        with open(os.path.join(real, 'generation.json'), 'w') as f:
            json.dump(dict(label, gen=2), f)
        for c in (a, b):  # then both reinstalled with the code lost: HOMEPC makes a new key after Yes
            self.reinstall(c)
            c.open()
            c.index()
            c.embed()
        ui = FakeUI()
        self.assertTrue(self.on(a, ui)['done'])
        code, theirs = ui.shown[0], cgsync.generation(self.own(a)).path
        b.close()
        planted = os.path.join(self.own(b), 'gen-0001')  # by anyone who can write the share, under the fingerprint of HOMEPC's label
        for batches in ('garbage', 'copied'):
            shutil.rmtree(planted, ignore_errors=True)
            os.makedirs(planted)
            with open(os.path.join(planted, 'generation.json'), 'w') as f:
                json.dump({'format': cgsync.FORMAT, 'gen': 1, 'cipher': 'sqlcipher', 'fingerprint': crypto.fingerprint(self.key(a))}, f)
            if batches == 'garbage':
                with open(os.path.join(planted, 'batch-00000001.sqlcipher'), 'wb') as f:
                    f.write(os.urandom(4096))
            else:  # HOMEPC's own batches open with the key, but not as NOTEBOOK's
                for name in os.listdir(theirs):
                    if name.startswith('batch-'):
                        shutil.copy(os.path.join(theirs, name), planted)
            ui = FakeUI([False], code=code)
            r = encrypt.join(b.db, b.share, 'sqlcipher', b.name, ui)
            self.assertEqual(r, {'action': 'join', 'done': False, 'notes': [t('own_other_key_kept', path=real)]})
            self.assertEqual((ui.asked, self.key(b)), ([t('dlg_own_other_key', path=real)], None))  # no refusal: the question, as before
        ui = FakeUI()
        self.assertTrue(self.join(b, code, ui)['done'])  # Yes: a new generation over both, which go after Yes
        self.assertEqual(ui.asked[0], t('dlg_own_other_key', path=real))
        self.assertEqual(sorted(os.listdir(self.own(b))), ['gen-0003'])
        self.assertEqual((b.sync(key=self.key(b))['errors'], a.sync(key=self.key(a))['errors'], b.rows(), a.rows()), ([], [], 4, 4))

    def test_a_new_key_cut_before_the_folder_goes_on_over_its_own_old_generation(self):  # a repeat does not ask again, and is not refused
        a, b = self.a, self.b
        self.assertTrue(self.on(a)['done'])
        self.assertTrue(self.join(b, crypto.make_code(self.key(a)))['done'])
        self.reinstall(b)
        b.open()
        with mock.patch.object(encrypt, '_encrypt', side_effect=KeyboardInterrupt), self.assertRaises(KeyboardInterrupt):
            self.on(b, FakeUI())  # killed once the new key is in the settings
        self.assertIsNotNone(self.key(b))
        ui = FakeUI()
        self.assertTrue(self.on(b, ui)['done'])
        self.assertNotIn(t('dlg_new_key', n=2), ui.asked)
        self.assertEqual(sorted(os.listdir(self.own(b))), ['gen-0002'])
        self.assertEqual(encrypt._shared(self.share)['NOTEBOOK'].fingerprint, crypto.fingerprint(self.key(b)))

    def test_on_share_unfinished(self):
        a = self.a
        self.open_history(a)
        ui = FakeUI()
        res = self.on(a, ui, seconds=0)  # the new generation starts, nothing of it goes out
        self.assertEqual((res['done'], res['notes']), (False, [t('note_share_pending')]))
        self.assertEqual(self.flag(a), 'pending')
        self.assertEqual(ui.asked, [t('dlg_code_saved'), t('dlg_delete_plain', path=a.db + '.plain')])  # the old generation stays: nothing replaces it yet
        self.assertEqual(cgsync.generation(self.own(a)).n, 1)
        self.assertTrue(os.path.exists(os.path.join(self.own(a), 'batch-00000001.jsonl.gz')))
        again = FakeUI()
        res = self.on(a, again)
        self.assertEqual((res['done'], res['notes'], self.flag(a)), (True, [], None))
        self.assertEqual(again.asked, [t('dlg_delete_old_share', n=1)])
        self.assertEqual(sorted(os.listdir(cgsync.generation(self.own(a)).path)), ['batch-00000001.sqlcipher', 'generation.json'])

    def test_on_share_missing_is_pending_too(self):
        a = self.a
        nowhere = os.path.join(self.root, 'nowhere')
        self.assertTrue(self.on(a)['done'])  # the key is here: a folder that is gone now only leaves the switch pending
        res = self.on(a, share=nowhere)
        self.assertFalse(res['done'])
        self.assertEqual(res['notes'][0], t('note_share_pending'))
        self.assertTrue(res['notes'][1].startswith('the sync folder is unavailable: ' + nowhere), res['notes'])
        self.assertTrue(crypto.is_encrypted(a.db))
        self.assertEqual(self.flag(a), 'pending')

    def test_on_makes_no_key_while_the_sync_folder_cannot_be_seen(self):  # it may hold another computer's key: a second one would split the share
        a = self.a
        nowhere = os.path.join(self.root, 'nowhere')
        ui = FakeUI()
        with self.assertRaises(ValueError) as cm:
            self.on(a, ui, share=nowhere)
        self.assertEqual(str(cm.exception), t('encrypt_share_unreachable', dir=nowhere))
        self.assertEqual((ui.shown, ui.asked, self.key(a), crypto.is_encrypted(a.db)), ([], [], None, False))
        self.assertTrue(self.on(a)['done'])  # once the folder is back

    def test_on_is_not_held_by_a_broken_batch_of_the_own_open_history(self):  # it is never read: the new generation holds what the index here has
        a = self.a
        self.open_history(a)
        with open(os.path.join(self.own(a), 'batch-00000002.jsonl.gz'), 'wb') as f:
            f.write(b'garbage')
        ui = FakeUI()
        res = self.on(a, ui)
        # the code and the open copy; the old data of the folder is not asked about, as the index here did not write that batch
        self.assertEqual((res['notes'], len(ui.asked)), ([t('note_old_share_unread', paths=os.path.join(self.own(a), 'batch-*'))], 2))
        self.assertEqual(sorted(os.listdir(self.own(a))), ['batch-00000001.jsonl.gz', 'batch-00000002.jsonl.gz', 'gen-0001'])
        self.assertFalse(cgsync.pending(a.conn))
        self.assertEqual(sum(l['type'] == 'chunk' for l in a.batch_lines(1, self.key(a))), 2)

    def test_on_share_blocked_by_an_own_batch_that_is_broken(self):  # a sealed one is read to its end before a new generation starts
        a = self.a
        self.assertTrue(self.on(a)['done'])
        with open(os.path.join(self.own(a), 'gen-0001', 'batch-00000002.sqlcipher'), 'wb') as f:
            f.write(b'garbage')
        ui = FakeUI()
        res = self.cmd(encrypt.on, a, ui, 'cryptography')  # another cipher: a new generation, once ours is all in the index here
        self.assertFalse(res['done'])
        self.assertEqual(res['notes'][0], t('note_share_pending'))
        self.assertTrue(res['notes'][1].startswith('batch 2 is broken'), res['notes'])
        self.assertEqual((self.flag(a), cgsync.generation(self.own(a)).n, ui.asked), ('pending', 1, []))

    def test_on_interrupted_swap(self):
        a = self.a
        before, real, calls = self.counts(a.conn), os.replace, []

        def boom(src, dst):
            if src.endswith('.cg-new') and not calls:
                calls.append(src)
                raise OSError('boom')
            return real(src, dst)

        with mock.patch('os.replace', boom), self.assertRaises(OSError):
            self.on(a)
        self.assertFalse(crypto.is_encrypted(a.db))
        self.assertEqual(self.counts(a.conn), before)
        self.assertFalse(os.path.exists(a.db + '.cg-new'))
        ui = FakeUI()
        self.assertTrue(self.on(a, ui)['done'])
        self.assertEqual((ui.shown, crypto.is_encrypted(a.db), os.path.exists(a.db + '.plain')), ([], True, False))
        self.assertEqual(ui.asked, [t('dlg_delete_plain', path=a.db + '.plain')])  # the link of the failed run was no question
        self.assertEqual(self.counts(a.conn), before)

    def test_on_swap_busy(self):
        a = self.a
        before, real = self.counts(a.conn), os.replace

        def deny(src, dst):
            if src.endswith('.cg-new'):
                raise PermissionError(13, 'in use')
            return real(src, dst)

        with mock.patch('os.replace', deny), mock.patch('time.sleep'), self.assertRaises(ValueError) as cm:
            self.on(a)
        self.assertEqual(str(cm.exception), t('encrypt_busy'))
        self.assertFalse(crypto.is_encrypted(a.db))
        self.assertEqual(self.counts(a.conn), before)
        self.assertFalse(os.path.exists(a.db + '.cg-new'))
        self.assertIsNotNone(self.key(a))  # the key is kept: the next run goes on from here
        self.assertTrue(self.on(a)['done'])

    def test_a_write_that_lands_after_the_export_stops_the_swap(self):  # a chat takes none of encrypt's locks: its forget must not be lost
        a = self.a
        real_link, writer = os.link, {}

        def link(src, dst):  # right after the export a chat opens the plain index
            real_link(src, dst)
            w = sqlite3.connect(src, isolation_level=None)
            w.execute('SELECT count(*) FROM forgotten').fetchone()
            writer['conn'] = w

        def sleep(seconds):  # the swap waits for the file; the chat commits its forget and lets go
            w = writer.pop('conn', None)
            if w:
                w.execute("INSERT INTO forgotten VALUES('conv-x', 'owner', 'h', 1)")
                w.close()

        forgotten = lambda: a.conn.execute("SELECT count(*) FROM forgotten WHERE conv = 'conv-x'").fetchone()[0]
        with mock.patch('os.link', link), mock.patch('time.sleep', sleep), self.assertRaises(ValueError) as cm:
            self.on(a)
        self.assertEqual(str(cm.exception), t('encrypt_busy'))
        self.assertEqual((crypto.is_encrypted(a.db), os.path.exists(a.db + '.cg-new'), forgotten()), (False, False, 1))
        self.assertTrue(self.on(a)['done'])  # the repeat exports again, with the forget
        self.assertEqual((crypto.is_encrypted(a.db), forgotten()), (True, 1))

    def test_a_writer_killed_in_a_long_write_stops_the_swap(self):  # its pages are in the file, page 1 is not: the journal tells it
        a = self.a
        before, real_link = self.counts(a.conn), os.link
        writer = ("import os, sqlite3, sys\n"
                  "c = sqlite3.connect(sys.argv[1], isolation_level=None)\n"
                  "c.execute('PRAGMA cache_size = 1')\n"
                  "c.execute('BEGIN')\n"
                  "c.execute('CREATE TABLE half(x)')\n"
                  "c.executemany('INSERT INTO half VALUES(?)', [('y' * 4000,)] * 100)\n"
                  "os._exit(0)\n")

        def link(src, dst):  # right after the export a chat starts a long write and is killed
            real_link(src, dst)
            subprocess.run([sys.executable, '-c', writer, src], check=True)

        with mock.patch('os.link', link), self.assertRaises(ValueError) as cm:
            self.on(a)
        self.assertEqual(str(cm.exception), t('encrypt_busy'))
        self.assertEqual((crypto.is_encrypted(a.db), self.counts(a.conn)), (False, before))  # the read rolls the write back
        self.assertEqual(a.conn.execute('PRAGMA integrity_check').fetchone(), ('ok',))
        self.assertTrue(self.on(a)['done'])

    def test_on_works_on_a_disk_without_hard_links(self):  # exFAT
        a, plain = self.a, self.a.db + '.plain'
        no_links = mock.patch('os.link', side_effect=OSError(0, 'Incorrect function', None, 1))
        with no_links, mock.patch.object(encrypt, '_replace', side_effect=ValueError(t('encrypt_busy'))), self.assertRaises(ValueError):
            self.on(a)
        self.assertEqual((os.path.exists(plain), crypto.is_encrypted(a.db)), (False, False))  # the repeat finds nobody's data to ask about
        ui = FakeUI([False])
        with no_links:
            self.assertEqual(self.on(a, ui)['notes'], [t('note_plain_kept', path=plain)])
        self.assertEqual((crypto.is_encrypted(a.db), crypto.is_encrypted(plain), a.rows()), (True, False, 2))
        with contextlib.closing(sqlite3.connect(plain)) as conn:
            self.assertEqual(conn.execute('SELECT count(*) FROM chunks').fetchone(), (2,))

    def test_on_waits_for_a_file_that_is_in_use(self):
        a = self.a
        real, calls = os.replace, []

        def busy_twice(src, dst):
            if src.endswith('.cg-new') and len(calls) < 2:
                calls.append(src)
                raise PermissionError(13, 'in use')
            return real(src, dst)

        with mock.patch('os.replace', busy_twice), mock.patch('time.sleep'):
            self.assertTrue(self.on(a)['done'])
        self.assertEqual((len(calls), crypto.is_encrypted(a.db)), (2, True))

    def test_on_refuses_a_copy_that_differs(self):
        a = self.a
        before = self.counts(a.conn)
        with mock.patch.object(encrypt, '_counts', side_effect=[{'chunks': 2}, {'chunks': 1}]), self.assertRaises(ValueError) as cm:
            self.on(a)
        self.assertEqual(str(cm.exception), t('encrypt_copy_differs', path=a.db))
        self.assertEqual((crypto.is_encrypted(a.db), self.counts(a.conn)), (False, before))
        self.assertEqual([os.path.exists(a.db + s) for s in ('.cg-new', '.plain')], [False, False])  # no copy, and nothing linked yet

    def test_on_asks_about_a_plain_copy_that_is_another_file(self):
        a = self.a
        plain = a.db + '.plain'
        a.close()
        shutil.copyfile(a.db, plain)  # an older copy, not the link of a replace that failed
        with open(plain, 'rb') as f:
            stale = f.read()
        ui = FakeUI([True, False])  # the code is saved; the older copy stays
        res = self.on(a, ui)
        self.assertEqual((res['done'], res['notes']), (False, [t('note_plain_kept', path=plain), t('note_file_plain', path=a.db)]))
        self.assertEqual((ui.asked[1:], crypto.is_encrypted(a.db)), ([t('dlg_delete_plain', path=plain)], False))  # asked before, not converted
        with open(plain, 'rb') as f:
            self.assertEqual(f.read(), stale)
        again = FakeUI()
        self.assertTrue(self.on(a, again)['done'])
        self.assertEqual(again.asked, [t('dlg_delete_plain', path=plain)] * 2)  # the older copy, then the copy of this run
        self.assertEqual((os.path.exists(plain), crypto.is_encrypted(a.db)), (False, True))

    def test_leftover_copies_of_a_killed_run_go_in_either_direction(self):
        a = self.a
        left = [a.db + '.cg-new', a.db + '.cg-new-journal']

        def leave():
            for p in left:
                with open(p, 'wb') as f:
                    f.write(b'plain text of the index')

        leave()
        self.assertTrue(self.on(a)['done'])
        self.assertEqual([os.path.exists(p) for p in left], [False, False])
        leave()  # the index is encrypted already: nothing to convert, the leftover still goes
        self.assertTrue(self.on(a)['done'])
        self.assertEqual([os.path.exists(p) for p in left], [False, False])
        self.assertTrue(self.off(a)['done'])
        leave()  # and the same when it is open already
        self.assertTrue(self.off(a)['done'])
        self.assertEqual([os.path.exists(p) for p in left], [False, False])

    def test_the_state_names_the_open_copy_of_an_off_that_was_killed(self):
        a = self.a
        self.assertTrue(self.on(a)['done'])
        new = a.db + '.cg-new'
        with mock.patch.object(encrypt, '_replace', side_effect=KeyboardInterrupt), mock.patch.object(encrypt, '_remove'), self.assertRaises(KeyboardInterrupt):
            self.off(a)  # a kill cleans nothing up
        self.assertEqual((crypto.is_encrypted(a.db), crypto.is_encrypted(new), os.path.exists(new)), (True, False, True))
        self.assertEqual(encrypt.status(a.db)['notes'], [t('note_cut_copy', path=new)])
        self.assertTrue(self.on(a)['done'])
        self.assertEqual((os.path.exists(new), encrypt.status(a.db)['notes']), (False, []))
        self.off(a)
        crypto.open_db(new, secrets.token_bytes(32)).close()  # of a killed `on`: encrypted, and the state says "off" anyway
        self.assertEqual(encrypt.status(a.db)['notes'], [])

    def test_old_share_dialog_counts_generations(self):
        a = self.a
        self.open_history(a)
        a.say('conv-a2', 'третье сообщение', 'ответ на третье')
        a.index()
        self.open_history(a)  # two batches of generation 0 lie in the folder itself
        res = self.on(a, FakeUI([True, True, False]))  # the code, the open copy, and the old data of the folder stays
        self.assertEqual(res['notes'], [t('note_old_share_kept')])
        ui = FakeUI()
        self.assertTrue(self.cmd(encrypt.on, a, ui, 'cryptography')['done'])  # another cipher: a new generation, and gen-0001 is old too
        self.assertEqual(ui.asked, [t('dlg_delete_old_share', n=2)])  # generation 0 with its two batches, and gen-0001: three paths
        self.assertEqual(sorted(os.listdir(self.own(a))), ['gen-0002'])

    def test_join_does_not_offer_the_only_whole_copy_for_deletion(self):  # a new generation half sent, then the index lost
        a = self.a
        self.assertTrue(self.on(a)['done'])
        a.say('conv-long', *['запись номер %d' % i for i in range(12)])
        a.index()
        a.sync(key=self.key(a))
        code, key, real, out = crypto.make_code(self.key(a)), self.key(a), cgsync._write, []

        def write(*args):
            if out:
                raise OSError('the share went away')
            out.append(real(*args))

        with mock.patch.object(cgsync, 'BATCH_BYTES', 300), mock.patch.object(cgsync, '_write', write):
            ui = FakeUI()
            self.assertFalse(self.cmd(encrypt.on, a, ui, 'cryptography')['done'])  # another cipher
        self.assertEqual((ui.asked, sorted(os.listdir(self.own(a)))), ([], ['gen-0001', 'gen-0002']))
        left = a.texts()
        self.reinstall(a)
        for path in glob.glob(os.path.join(a.projects, '*', '*.jsonl')):
            os.remove(path)
        ui = FakeUI(code=code)
        with mock.patch.object(cgsync, '_write', side_effect=OSError('the share went away')):
            self.assertFalse(self.cmd(encrypt.join, a, ui, 'cryptography')['done'])
        self.assertEqual((ui.asked, a.texts()), ([], left))  # read back, but not out yet: no question
        self.assertTrue(self.cmd(encrypt.join, a, ui, 'cryptography')['done'])
        self.assertEqual((ui.asked, os.listdir(self.own(a))), ([t('dlg_delete_old_share', n=1)], ['gen-0002']))
        self.reinstall(a)
        self.assertTrue(self.cmd(encrypt.join, a, ui, 'cryptography')['done'])
        self.assertEqual(a.texts(), left)  # all of it is in what stayed

    def test_older_data_the_new_index_could_not_read_is_named_and_not_offered_for_deletion(self):
        a, b = self.a, self.b
        for c in (a, b):  # each under a key of its own
            c.share = os.path.join(self.root, 'share-' + c.name)
            os.makedirs(c.share)
            self.assertTrue(self.on(c)['done'])
        code = crypto.make_code(self.key(b))
        self.off(a)
        a.share = b.share
        shutil.copytree(os.path.join(self.root, 'share-HOMEPC', 'HOMEPC'), os.path.join(a.share, 'HOMEPC'))
        self.assertEqual(self.join(a, code, FakeUI([True, False]))['notes'], [t('note_old_share_kept')])  # known to be all out: asked, and kept
        self.reinstall(a)
        ui, old = FakeUI(), os.path.join(a.share, 'HOMEPC', 'gen-0001')
        for _ in range(2):
            self.assertEqual((self.join(a, code, ui)['notes'], ui.asked), ([t('note_old_share_unread', paths=old)], []))
        a.say('conv-new', 'новый секрет', 'ответ')
        a.index()
        a.sync(key=self.key(a))
        memdb.forget(a.conn, 'conv-new', a.q("SELECT pos FROM chunks WHERE text = 'новый секрет'"))
        self.assertEqual(a.sync(key=self.key(a))['errors'], [])
        self.assertEqual(os.listdir(os.path.join(a.share, 'HOMEPC')), ['gen-0001', 'gen-0003'])  # a forget takes what was read, not this

    def test_the_own_open_history_a_new_index_never_read_is_named_and_not_deleted(self):  # reinstalled before encryption: it may be the only copy
        a = self.a
        self.open_history(a)
        os.makedirs(os.path.join(self.own(a), 'memory'), exist_ok=True)
        was = sorted(os.listdir(self.own(a)))
        self.assertIn('batch-00000001.jsonl.gz', was)
        self.reinstall(a)
        ui = FakeUI()
        note = t('note_old_share_unread', paths=', '.join(os.path.join(self.own(a), n) for n in ('batch-*', 'memory')))
        self.assertEqual((self.on(a, ui)['notes'], ui.asked), ([note], [t('dlg_code_saved')]))
        code = ui.shown[0]
        a.say('conv-new', 'новый секрет', 'ответ')
        a.index()
        a.sync(key=self.key(a))
        memdb.forget(a.conn, 'conv-new', a.q("SELECT pos FROM chunks WHERE text = 'новый секрет'"))
        self.assertEqual(a.sync(key=self.key(a))['errors'], [])
        self.assertEqual(sorted(os.listdir(self.own(a))), sorted([*was, 'gen-0002']))  # a forget takes our older sealed one, not this
        self.reinstall(a)  # and another new index, which finds it below the sealed generation
        ui = FakeUI()
        self.assertEqual((self.join(a, code, ui)['notes'], ui.asked), ([note], []))

    def test_the_old_data_is_not_offered_for_deletion_while_facts_lie_only_there(self):
        a = self.a
        self.assertTrue(self.on(a)['done'])
        memory = os.path.join(self.own(a), 'gen-0001', 'memory')
        os.makedirs(memory, exist_ok=True)
        path = os.path.join(memory, 'ab' * 16 + '.sqlcipher')  # the facts of another project, unreadable now
        with open(path, 'wb') as f:
            f.write(b'junk')
        ui = FakeUI()
        res = self.cmd(encrypt.on, a, ui, 'cryptography')
        self.assertEqual((res['done'], res['notes'][0], ui.asked, self.flag(a)), (False, t('note_share_pending'), [], 'pending'))
        self.assertIn(path, res['notes'][1])
        os.remove(path)  # by hand, as it says
        self.assertTrue(self.cmd(encrypt.on, a, ui, 'cryptography')['done'])
        self.assertEqual((ui.asked, os.listdir(self.own(a))), ([t('dlg_delete_old_share', n=1)], ['gen-0002']))

    def test_flag_stays_when_the_cleanup_fails_midway(self):
        a = self.a
        self.open_history(a)
        with mock.patch.object(cgsync, 'delete', side_effect=OSError('boom')), self.assertRaises(OSError):
            self.on(a)
        self.assertEqual(self.flag(a), 'old')
        self.assertTrue(os.path.exists(os.path.join(self.own(a), 'batch-00000001.jsonl.gz')))
        self.assertTrue(self.on(a)['done'])
        self.assertEqual((self.flag(a), sorted(os.listdir(self.own(a)))), (None, ['gen-0001']))

    def test_flag_is_set_before_the_sync(self):
        a = self.a
        self.open_history(a)
        with mock.patch.object(cgsync, 'sync', side_effect=OSError('hiccup')), self.assertRaises(OSError):
            self.on(a)  # the sync of the folder fails as a whole
        self.assertEqual(self.flag(a), 'pending')
        self.assertTrue(self.on(a)['done'])
        self.assertEqual((self.flag(a), sorted(os.listdir(self.own(a)))), (None, ['gen-0001']))

    def test_off_leaves_the_share_and_what_an_on_left_unfinished_is_no_more_to_finish(self):
        a = self.a
        self.open_history(a)
        self.assertEqual(self.on(a, seconds=0)['notes'], [t('note_share_pending')])
        listing = lambda: sorted((d, sorted(fs)) for d, _, fs in os.walk(self.share))
        before = listing()
        res = self.off(a)
        self.assertEqual((res['done'], res['notes'], self.flag(a), listing()), (True, [], None, before))

    def test_delete_needs_nothing_newer_than_python_3_8(self):  # the project documents 3.8
        d = os.path.join(self.root, 'folder')
        os.makedirs(os.path.join(d, 'sub'))
        with mock.patch.object(os.path, 'isjunction', create=True, side_effect=AttributeError):
            cgsync.delete(d)
        self.assertFalse(os.path.exists(d))

    def test_on_old_share_is_cleaned_without_following_links(self):
        a = self.a
        self.open_history(a)
        target = os.path.join(self.root, 'precious')
        os.makedirs(target)
        with open(os.path.join(target, 'keep.txt'), 'w') as f:
            f.write('x')
        link = os.path.join(self.own(a), 'memory')
        if subprocess.run(['cmd', '/c', 'mklink', '/J', link, target], capture_output=True).returncode:
            self.skipTest('no junction here')
        self.assertTrue(self.on(a)['done'])
        self.assertFalse(os.path.lexists(link))
        self.assertEqual(os.listdir(target), ['keep.txt'])
        self.assertEqual(sorted(os.listdir(self.own(a))), ['gen-0001'])

    # join
    def test_join(self):
        a, b = self.a, self.b
        self.assertTrue(self.on(a)['done'])
        key = self.key(a)
        code = crypto.make_code(key)
        self.assertEqual(self.join(b, code.lower().replace('-', ' '))['done'], True)
        self.assertEqual((self.key(b), crypto.is_encrypted(b.db)), (key, True))
        self.assert_index_pages(b.db, key)
        gen = cgsync.generation(self.own(b))
        self.assertEqual((gen.cipher, gen.fingerprint), ('sqlcipher', crypto.fingerprint(key)))
        self.assertEqual(b.rows(), 4)  # B took A's records in
        self.assertEqual(a.sync(key=key)['errors'], [])
        self.assertEqual((a.rows(), a.texts()), (4, b.texts()))  # and A reads B's
        with self.assertRaises(ValueError) as cm:  # a stale code on a computer that has the right key: the code is wrong, not the key here
            self.join(b, crypto.make_code(secrets.token_bytes(32)))
        self.assertEqual(str(cm.exception), t('code_other_key'))
        self.assertEqual(self.key(b), key)

    def test_join_refuses_what_it_cannot_check(self):
        a, b = self.a, self.b
        self.assertTrue(self.on(a)['done'])
        good = crypto.make_code(self.key(a))
        for code, text in ((crypto.make_code(secrets.token_bytes(32)), t('code_other_key')),
                           (good[:4] + ('B' if good[4] == 'A' else 'A') + good[5:], t('code_bad'))):
            ui = FakeUI(code=code)
            with self.assertRaises(ValueError) as cm:
                self.cmd(encrypt.join, b, ui, 'sqlcipher')
            self.assertEqual(str(cm.exception), text)
        with self.assertRaises(ValueError) as cm:  # no encrypted index here and nothing encrypted in the folder to hold the code against
            self.join(b, good, share=os.path.join(self.root, 'nowhere'))
        self.assertEqual(str(cm.exception), t('code_unverifiable'))
        self.assertEqual((self.key(b), crypto.is_encrypted(b.db), os.path.exists(self.own(b))), (None, False, False))

    def test_join_cancelled(self):
        ui = FakeUI()
        res = self.cmd(encrypt.join, self.b, ui, 'sqlcipher')
        self.assertEqual((res, ui.entries, ui.asked, self.key(self.b)), ({'action': 'join', 'done': False, 'notes': []}, 1, [], None))

    def test_join_refuses_to_replace_another_key(self):  # a code that fits the folder, on a computer that has a key of its own
        a, b = self.a, self.b
        self.assertTrue(self.on(a)['done'])
        other = secrets.token_bytes(32)
        cgsync.start_generation(b.conn, self.own(b), 'NOTEBOOK', 'sqlcipher', other)
        with self.assertRaises(ValueError) as cm:
            self.join(a, crypto.make_code(other))
        self.assertEqual(str(cm.exception), t('join_other_key_here'))
        self.assertEqual(crypto.fingerprint(self.key(a)), cgsync.generation(self.own(a)).fingerprint)

    def test_join_checks_the_index_too(self):  # a code that fits the folder but not the index here is not saved
        a, b = self.a, self.b
        self.assertTrue(self.on(a)['done'])
        other = secrets.token_bytes(32)
        cgsync.start_generation(b.conn, self.own(b), 'NOTEBOOK', 'sqlcipher', other)
        crypto.save_key(crypto.settings_path(a.db), None)
        with self.assertRaises(ValueError) as cm:
            self.join(a, crypto.make_code(other))
        self.assertEqual(str(cm.exception), t('key_wrong'))
        self.assertIsNone(self.key(a))

    def test_join_restores_lost_key(self):
        a = self.a
        self.assertTrue(self.on(a)['done'])
        key, settings = self.key(a), crypto.settings_path(a.db)
        code = crypto.make_code(key)
        for damage, text in ((lambda: crypto.save_key(settings, None), t('key_missing')),
                             (lambda: self.write_settings(settings, {'encryptionKey': 'dpapi:AAAA'}), t('key_unreadable'))):
            damage()
            a.close()
            with self.assertRaises(ValueError) as cm:
                memdb.connect(a.db)
            self.assertEqual(str(cm.exception), text)
            self.assertTrue(self.join(a, code)['done'])
            self.assertEqual(self.key(a), key)
            a.open()
            self.assertEqual(a.rows(), 2)

    def write_settings(self, path, obj):
        with open(path, 'w', encoding='utf-8') as f:
            json.dump(obj, f)

    # off
    def test_off(self):
        a, b = self.a, self.b
        self.assertTrue(self.on(a)['done'])
        key = self.key(a)
        self.assertTrue(self.join(b, crypto.make_code(key))['done'])
        self.assertEqual(a.sync(key=key)['errors'], [])
        before = self.counts(a.conn)
        res = self.off(a)
        self.assertEqual((res['action'], res['done'], res['notes']), ('off', True, []))
        self.assertFalse(crypto.is_encrypted(a.db))
        self.assertIsNone(self.key(a))
        self.assertEqual(self.counts(a.conn), before)
        plain = sqlite3.connect(a.db)  # the 16 KB pages of the encrypted file are gone: a plain file that sqlite3 itself opens
        self.assertEqual(self.counts(plain), before)
        plain.close()
        self.assertFalse(os.path.exists(a.db + '.cg-new'))
        gen = cgsync.generation(self.own(a))
        self.assertEqual((gen.n, gen.cipher, gen.fingerprint), (1, 'sqlcipher', crypto.fingerprint(key)))  # the folder is left as it was: nothing goes out open
        self.assertEqual(sorted(os.listdir(self.own(a))), ['gen-0001'])
        listing = lambda: sorted((d, sorted(fs)) for d, _, fs in os.walk(self.share))
        before = listing()
        self.assertEqual(a.sync(key=None)['errors'], [{'where': 'sync', 'error': t('sync_needs_key'), 'needs_key': True}])  # and sync stops here
        self.assertEqual(listing(), before)
        self.assertEqual((b.sync(key=key)['errors'], b.rows()), ([], 4))  # B still reads what A sealed
        self.assertEqual(encrypt.status(a.db), {'on': False, 'db': 'plain', 'key': 'missing', 'notes': []})

    def old_copies(self, c, **keys):
        """Old copies of the index of `c`, left by /al-index-dir and noted in it: {name: folder}, each with one record, open or under its key."""
        out = {}
        for name, key in keys.items():
            out[name] = os.path.join(self.root, name)
            os.makedirs(out[name])
            path = os.path.join(out[name], 'index.db')
            with contextlib.closing(crypto.open_db(path, key, page=crypto.INDEX_PAGE) if key else sqlite3.connect(path)) as conn:
                conn.execute('CREATE TABLE x(y)')
        c.conn.execute("INSERT OR REPLACE INTO meta VALUES('old_copy', ?)", ('\n'.join([*out.values(), os.path.join(self.root, 'gone')]),))
        return out

    def test_the_state_names_an_open_backup_beside_an_encrypted_index(self):  # an `on` that was ended after the first file
        a = self.a
        backup = self.old_backup(a)
        with mock.patch.object(encrypt, '_encrypt_file', self.one_file(encrypt._encrypt_file)), self.assertRaises(KeyboardInterrupt):
                self.on(a)
        self.assertEqual(encrypt.status(a.db)['notes'], [t('note_backup_plain', path=backup)])
        self.assertTrue(self.on(a, FakeUI())['done'])
        self.assertEqual(encrypt.status(a.db)['notes'], [])

    def one_file(self, real):
        calls = []

        def fn(*args):
            calls.append(args)
            if len(calls) > 1:
                raise KeyboardInterrupt
            return real(*args)

        return fn

    def test_on_names_the_old_copies_that_stay_open_and_the_state_does_too(self):
        a, cur = self.a, os.path.dirname(self.a.db)
        old = self.old_copies(a, sealed=secrets.token_bytes(32), plain=None)
        note = t('note_old_copy_open', dir=old['plain'], cur=cur)
        away = t('note_old_copy_away', dir=os.path.join(self.root, 'gone'), cur=cur)  # its disk may be unplugged, with the text in clear on it
        res = self.on(a)
        self.assertEqual((res['done'], res['notes']), (False, [note, away]))
        self.assertEqual(encrypt.status(a.db, old.values())['notes'], [note])
        path = os.path.join(old['plain'], 'index.db')
        os.rename(path, os.path.join(old['plain'], 'index.before-stage2.db'))  # the backup alone holds the text too
        self.assertEqual(self.on(a)['notes'], [note, away])
        os.remove(os.path.join(old['plain'], 'index.before-stage2.db'))
        self.assertEqual((self.on(a)['notes'], encrypt.status(a.db, old.values())['notes']), ([away], []))

    def test_off_names_the_old_copies_that_stay_encrypted(self):  # one of them may stand in for the folder later, with no key to open it
        a = self.a
        self.assertTrue(self.on(a)['done'])
        old = self.old_copies(a, sealed=self.key(a), plain=None)
        res = self.off(a)
        self.assertEqual((res['done'], res['notes']), (True, [t('note_old_copy_encrypted', dir=old['sealed'], cur=os.path.dirname(a.db))]))
        self.assertFalse(crypto.is_encrypted(a.db))

    def test_off_names_the_open_copy_an_on_left_and_says_to_delete_it_by_hand(self):  # `on` would make a new key to delete one file
        a = self.a
        plain = a.db + '.plain'
        self.assertEqual(self.on(a, FakeUI([True, False, True]))['notes'], [t('note_plain_kept', path=plain)])
        res = self.off(a)
        self.assertEqual((res['done'], res['notes']), (True, [t('note_plain_left', path=plain)]))
        self.assertEqual(encrypt.status(a.db)['notes'], [t('note_plain_left', path=plain)])

    def test_off_keeps_the_old_share_when_told_to(self):  # the owner kept the open data at `on`: `off` deletes nothing of it either
        a = self.a
        self.open_history(a)
        res = self.on(a, FakeUI([True, True, False]))
        self.assertEqual((res['notes'], self.flag(a)), ([t('note_old_share_kept')], 'old'))
        self.assertTrue(self.off(a)['done'])
        self.assertEqual((sorted(os.listdir(self.own(a))), self.flag(a)), (['batch-00000001.jsonl.gz', 'gen-0001'], None))

    def test_off_refuses_when_the_key_is_gone(self):
        a = self.a
        self.assertTrue(self.on(a)['done'])
        crypto.save_key(crypto.settings_path(a.db), None)
        with self.assertRaises(ValueError) as cm:
            self.off(a)
        self.assertEqual(str(cm.exception), t('key_missing'))
        self.assertEqual((crypto.is_encrypted(a.db), cgsync.generation(self.own(a)).cipher), (True, 'sqlcipher'))

    def test_off_after_a_reinstall_leaves_the_own_history_in_the_share(self):
        a = self.a
        ui = FakeUI()
        self.assertTrue(self.on(a, ui)['done'])
        self.reinstall(a)
        res = self.off(a)  # no question about deleting the old data (`off` has no window): it is not old data yet
        self.assert_own_history_left(a, res, ui.shown[0])

    def test_off_before_the_join_has_read_the_own_history_back_leaves_it(self):
        a = self.a
        ui = FakeUI()
        self.assertTrue(self.on(a, ui)['done'])
        self.reinstall(a)
        self.assertTrue(self.join(a, ui.shown[0], seconds=0)['done'])  # no time to read: the new index holds nothing of its history yet
        self.assertEqual(a.rows(), 0)
        res = self.off(a)
        self.assert_own_history_left(a, res, ui.shown[0])

    def test_off_converts_the_backup_too(self):
        a = self.a
        backup = self.old_backup(a)
        self.assertTrue(self.on(a)['done'])
        self.assertTrue(crypto.is_encrypted(backup))
        self.assertTrue(self.off(a)['done'])
        self.assertFalse(crypto.is_encrypted(backup))
        conn = sqlite3.connect(backup)
        self.assertEqual(conn.execute('SELECT text FROM chunks').fetchall(), [('старый ёж',)])
        conn.close()

    def test_the_cipher_is_written_beside_the_key_on_every_run_and_off_leaves_it(self):  # the job reads the file only: it must seal as on and join did
        a, b = self.a, self.b

        def fields(c=a):
            with open(crypto.settings_path(c.db), encoding='utf-8-sig') as f:
                return json.load(f)

        self.write_settings(crypto.settings_path(a.db), {'language': 'ru', 'shareCipher': 'sqlcipher'})
        self.assertTrue(self.cmd(encrypt.on, a, FakeUI(), 'cryptography')['done'])
        key = self.key(a)
        self.assertEqual((fields()['shareCipher'], fields()['language']), ('cryptography', 'ru'))  # a key made in this run: one write
        self.assertEqual(cgsync.generation(self.own(a)).cipher, 'cryptography')
        self.assertTrue(self.cmd(encrypt.on, a, FakeUI(), 'sqlcipher')['done'])  # the key is there: the field is written all the same
        self.assertEqual((fields()['shareCipher'], fields()['language'], self.key(a)), ('sqlcipher', 'ru', key))
        self.assertTrue(self.cmd(encrypt.join, b, FakeUI(code=crypto.make_code(key)), 'cryptography')['done'])
        self.assertEqual(fields(b)['shareCipher'], 'cryptography')
        self.assertTrue(self.off(a)['done'])
        self.assertEqual((fields(), self.key(a)), ({'language': 'ru', 'shareCipher': 'sqlcipher', 'indexCipher': 'sqlcipher'}, None))  # off takes the key out and nothing else

    # the index under EFS
    def efs(self, c, ui=None, cipher='cryptography', **kw):
        return self.cmd(encrypt.on, c, ui or FakeUI(), cipher, index_cipher='efs', **kw)

    def alone(self, c):
        """A sync folder for `c` alone: two computers that each start with a key of their own would refuse each other's."""
        path = os.path.join(self.root, 'share-' + c.name)
        os.makedirs(path)
        return path

    def efs_files(self, c):
        """What EFS is to hold beside the index of `c`: the backup of before stage 2, a handoff, and an empty lock file, which it leaves out."""
        folder = os.path.dirname(c.db)
        backup = self.old_backup(c)
        handoff = os.path.join(folder, 'handoffs', 'S1.md')
        os.makedirs(os.path.dirname(handoff))
        with open(handoff, 'w', encoding='utf-8') as f:
            f.write('передача дел')
        lock = c.db + '.sync.lock'
        open(lock, 'wb').close()
        return folder, backup, handoff, lock

    def assert_plain_16k(self, path, counts=None):
        """An open SQLite file with 16 KB pages that the standard sqlite3 opens, holding `counts` of the index tables when given."""
        self.assertFalse(crypto.is_encrypted(path))
        conn = crypto.plain_db(path)
        try:
            self.assertEqual(conn.execute('PRAGMA page_size').fetchone(), (crypto.INDEX_PAGE,))
            if counts:
                self.assertEqual(self.counts(conn), counts)
        finally:
            conn.close()

    def test_efs_on_from_plain(self):
        a = self.a
        folder, backup, handoff, lock = self.efs_files(a)
        before = self.counts(a.conn)
        self.assertEqual(a.conn.execute('PRAGMA page_size').fetchone(), (4096,))
        ui = FakeUI()
        res = self.efs(a, ui)
        self.assertEqual((res['action'], res['done'], res['notes']), ('on', True, []))
        settings = crypto.settings_path(a.db)
        for p in (folder, a.db, backup, os.path.dirname(handoff), handoff, settings):
            self.assertTrue(crypto.efs_on(p), p)
        self.assertFalse(crypto.efs_on(lock))
        self.assertEqual(ui.asked, [t('dlg_code_saved')])  # no open copy to delete: outside EFS there is none
        self.assertEqual(len(ui.shown), 1)
        self.assert_plain_16k(a.db, before)
        self.assert_plain_16k(backup)
        self.assertEqual([h['conv'] for h in search(a.conn, 'ёжик')], ['conv-a'])
        with open(settings, encoding='utf-8') as f:
            fields = json.load(f)
        self.assertEqual((fields['indexCipher'], fields['shareCipher']), ('efs', 'cryptography'))
        self.assertEqual([os.path.exists(a.db + s) for s in ('.plain', '.cg-new')], [False, False])
        self.assertEqual(encrypt.status(a.db), {'on': True, 'db': 'efs', 'key': 'ok', 'notes': []})
        self.assertEqual(cgsync.generation(self.own(a)).cipher, 'cryptography')

    def test_efs_on_from_sqlcipher(self):
        a = self.a
        self.assertTrue(self.on(a)['done'])
        before = self.counts(a.conn)
        self.assertTrue(all(before.values()))
        ui = FakeUI()
        self.assertTrue(self.efs(a, ui, 'sqlcipher')['done'])
        self.assertEqual((ui.shown, ui.asked), ([], []))  # the key is there; no open copy to ask about
        self.assertTrue(crypto.efs_on(a.db) and crypto.efs_on(os.path.dirname(a.db)))
        self.assert_plain_16k(a.db, before)
        self.assertEqual([os.path.exists(a.db + s) for s in ('.plain', '.cg-new')], [False, False])
        self.assertEqual(encrypt.status(a.db)['db'], 'efs')

    def test_efs_on_asks_about_the_open_copy_an_earlier_on_left(self):  # "No" to the question, then EFS: /al-health says to repeat on, so on must be able to delete it
        a = self.a
        plain = a.db + '.plain'
        self.assertEqual(self.on(a, FakeUI([True, False]))['notes'], [t('note_plain_kept', path=plain)])
        ui = FakeUI([False])
        res = self.efs(a, ui, 'sqlcipher')
        self.assertEqual((res['done'], res['notes'], ui.asked), (False, [t('note_plain_kept', path=plain)], [t('dlg_delete_plain', path=plain)]))
        self.assertEqual((os.path.exists(plain), encrypt.status(a.db)['notes']), (True, [t('note_plain_kept', path=plain)]))
        again = FakeUI()
        self.assertTrue(self.efs(a, again, 'sqlcipher')['done'])
        self.assertEqual((os.path.exists(plain), again.asked), (False, [t('dlg_delete_plain', path=plain)]))
        self.assertEqual(encrypt.status(a.db), {'on': True, 'db': 'efs', 'key': 'ok', 'notes': []})

    def test_efs_on_that_the_owner_stops_at_the_question_leaves_the_folder_as_it_was(self):
        a = self.a
        folder = os.path.dirname(a.db)
        res = self.cmd(encrypt.on, a, FakeUI([False]), 'cryptography', index_cipher='efs')
        self.assertEqual((res['done'], res['notes']), (False, [t('code_not_saved')]))
        self.assertFalse(crypto.efs_on(folder))

    def test_efs_on_and_join_that_stop_before_any_question_leave_the_folder_as_it_was(self):
        a = self.a
        folder = os.path.dirname(a.db)
        with self.assertRaises(ValueError):
            self.cmd(encrypt.on, a, FakeUI(), 'cryptography', index_cipher='efs', share=os.path.join(self.root, 'nowhere'))
        self.assertFalse(crypto.efs_on(folder))
        self.assertFalse(self.cmd(encrypt.join, a, FakeUI(), 'cryptography', index_cipher='efs')['done'])  # the code window cancelled
        self.assertFalse(crypto.efs_on(folder))
        crypto.efs_encrypt(folder)  # a folder the owner had under EFS stays so
        self.cmd(encrypt.join, a, FakeUI(), 'cryptography', index_cipher='efs')
        self.assertTrue(crypto.efs_on(folder))

    def test_efs_is_off_again_on_every_way_out_before_the_key_is_saved(self):
        a = self.a
        folder = os.path.dirname(a.db)
        for under in (False, True):  # a folder the owner had under EFS stays so
            if under:
                crypto.efs_encrypt(folder)
            with self.assertRaises(ValueError):  # a mistyped code
                self.cmd(encrypt.join, a, FakeUI(code='CG1-mistyped'), 'cryptography', index_cipher='efs')
            self.assertEqual(crypto.efs_on(folder), under)
            for fn in (encrypt.on, encrypt.join):
                with mock.patch.object(encrypt, '_shared', side_effect=OSError('gone')), self.assertRaises(OSError):
                    self.cmd(fn, a, FakeUI(code=crypto.make_code(bytes(32))), 'cryptography', index_cipher='efs')
                self.assertEqual(crypto.efs_on(folder), under, fn.__name__)

    def test_efs_is_off_again_after_no_at_the_last_question_of_join(self):
        b = self.b
        code = self.both_reinstalled()
        b.close()
        ui = FakeUI([False], code=code)
        r = encrypt.join(b.db, b.share, 'cryptography', b.name, ui, index_cipher='efs')
        self.assertEqual((r['done'], len(ui.asked), crypto.efs_on(os.path.dirname(b.db))), (False, 1, False))

    def fake_efs(self):
        """EFS as a set of paths: what is made in a folder of the set is in it too."""
        held = set()
        for name, fn in (('efs_encrypt', lambda p: held.add(crypto.norm(p))), ('efs_decrypt', lambda p: held.discard(crypto.norm(p))),
                         ('efs_on', lambda p: os.path.exists(p) and crypto.norm(p) in held), ('efs_supported', lambda p: True)):
            p = mock.patch.object(crypto, name, fn)
            p.start()
            self.addCleanup(p.stop)
        return held

    def test_a_run_with_efs_cut_in_the_walk_is_seen_in_the_state(self):
        a = self.a
        folder, backup, handoff, lock = self.efs_files(a)
        self.fake_efs()
        real = crypto.efs_encrypt

        def cut(path):
            if os.path.basename(path) == 'handoffs':
                raise KeyboardInterrupt
            real(path)

        with mock.patch.object(crypto, 'efs_encrypt', cut), self.assertRaises(KeyboardInterrupt):
            self.efs(a)
        self.assertEqual(self.flag(a), 'pending')  # the sync folder was not touched yet: /al-health says so
        state = encrypt.status(a.db)
        self.assertEqual((state['db'], state['notes']), ('efs', [t('note_efs_unfinished', dir=os.path.dirname(handoff))]))
        self.assertTrue(self.efs(a)['done'])
        self.assertEqual((self.flag(a), encrypt.status(a.db)['notes']), (None, []))
        crypto.efs_decrypt(handoff)  # cut between the folder and the files in it
        self.assertEqual(encrypt.status(a.db)['notes'], [t('note_efs_unfinished', dir=os.path.dirname(handoff))])

    def test_a_folder_left_under_efs_with_no_key_is_named(self):  # killed while the code was on the screen
        a = self.a
        folder = os.path.dirname(a.db)
        self.fake_efs()
        crypto.efs_encrypt(folder)
        self.assertEqual(encrypt.status(a.db), {'on': False, 'db': 'plain', 'key': 'missing', 'notes': [t('note_efs_no_key', dir=folder)]})
        self.assertTrue(self.off(a)['done'])
        self.assertEqual(encrypt.status(a.db)['notes'], [])

    def test_efs_on_unsupported_changes_nothing(self):
        a = self.a
        folder = os.path.dirname(a.db)
        err = OSError(0, 'The request is not supported', None, 50)  # what a Windows without EFS answers
        no_drive = OSError(0, 'The device is not ready', None, 21)  # a drive that is not there or not ready: told, never a traceback
        refusals = [(mock.patch.object(crypto, 'efs_supported', return_value=False), t('efs_unsupported', dir=folder)),
                    (mock.patch.object(crypto, 'efs_supported', side_effect=no_drive), t('efs_failed', dir=folder, e=no_drive)),
                    (mock.patch.object(crypto, 'efs_encrypt', side_effect=err), t('efs_failed', dir=folder, e=err))]
        for patch, text in refusals:
            for fn in (encrypt.on, encrypt.join):
                ui = FakeUI(code=crypto.make_code(secrets.token_bytes(32)))
                with patch, self.assertRaises(ValueError) as cm:
                    self.cmd(fn, a, ui, 'cryptography', index_cipher='efs')
                self.assertEqual(str(cm.exception), text)
                self.assertEqual((ui.shown, ui.asked, ui.entries), ([], [], 0))
                self.assertEqual((os.path.exists(crypto.settings_path(a.db)), os.listdir(self.share)), (False, []))
                self.assertEqual([crypto.efs_on(p) for p in (folder, a.db)], [False, False])

    def apart(self, c):
        """The mod's home folder is one of its own and the index of `c` lies in another folder, as after /al-index-dir: (home, that folder)."""
        home, folder = os.path.join(self.root, 'home-' + c.name), os.path.dirname(c.db)
        os.makedirs(home)
        for p in (mock.patch.object(crypto, 'HOME_DIR', home), mock.patch.object(crypto, 'INDEX_DIRS', {crypto.norm(folder)})):
            p.start()
            self.addCleanup(p.stop)
        return home, folder

    def test_efs_refuses_an_index_folder_that_holds_files_of_the_owner(self):  # EFS walks the whole folder: on would encrypt them, off take EFS off
        a = self.a
        home, folder = self.apart(a)
        report = os.path.join(folder, 'project', 'report.txt')
        os.makedirs(os.path.dirname(report))
        with open(report, 'w', encoding='utf-8') as f:
            f.write('the owner\'s file')
        for fn in (encrypt.on, encrypt.join):
            ui = FakeUI(code=crypto.make_code(secrets.token_bytes(32)))
            with self.assertRaises(ValueError) as cm:
                self.cmd(fn, a, ui, 'cryptography', index_cipher='efs')
            self.assertEqual(str(cm.exception), t('efs_foreign_files', dir=folder))
            self.assertEqual((ui.shown, ui.asked, ui.entries), ([], [], 0))  # before the code window
            self.assertEqual((os.path.exists(crypto.settings_path(a.db)), os.listdir(self.share)), (False, []))  # no key, no ciphers
            self.assertEqual([crypto.efs_on(p) for p in (home, folder, os.path.dirname(report), report, a.db)], [False] * 5)
            with open(report, encoding='utf-8') as f:
                self.assertEqual(f.read(), 'the owner\'s file')

    def test_efs_refuses_a_bg_folder_of_the_owner(self):
        a = self.a
        home, folder = self.apart(a)
        os.makedirs(os.path.join(folder, 'bg', 'photos 2019'))
        with open(os.path.join(folder, 'bg', 'photos 2019', 'a.jpg'), 'w') as f:
            f.write('x')
        with self.assertRaises(ValueError) as cm:
            self.cmd(encrypt.on, a, FakeUI(), 'cryptography', index_cipher='efs')
        self.assertEqual(str(cm.exception), t('efs_foreign_files', dir=folder))

    def test_efs_in_an_index_folder_of_its_own_beside_a_home_folder(self):  # the names the mod makes there are no foreign files
        a = self.a
        home, folder = self.apart(a)
        folder, backup, handoff, lock = self.efs_files(a)
        job = os.path.join(folder, 'job.xml')
        log = os.path.join(folder, 'bg', 'S1-20261201-120000-ab12', '1', 'log.txt')  # of a background run
        os.makedirs(os.path.dirname(log))
        for path in (job, log):
            with open(path, 'w', encoding='utf-8') as f:
                f.write('<Task/>')
        self.assertTrue(self.efs(a)['done'])
        paths = (home, crypto.settings_path(a.db), folder, a.db, backup, os.path.dirname(handoff), handoff, job, log)
        self.assertEqual([crypto.efs_on(p) for p in paths], [True] * len(paths))
        self.assertTrue(self.off(a)['done'])
        self.assertEqual([crypto.efs_on(p) for p in paths], [False] * len(paths))

    def busy(self, times):
        """An efs_encrypt that finds the index in use `times` times (a sharing violation, 32); `.calls` counts them."""
        real = crypto.efs_encrypt

        def fn(path):
            if os.path.basename(path) == 'index.db' and len(fn.calls) < times:
                fn.calls.append(path)
                raise OSError(0, 'in use', None, 32)
            return real(path)

        fn.calls = []
        return fn

    def test_efs_on_file_busy(self):
        a = self.a
        before, ui = self.counts(a.conn), FakeUI()
        forever = self.busy(10 ** 6)
        with mock.patch.object(crypto, 'efs_encrypt', forever), mock.patch('time.sleep'), self.assertRaises(ValueError) as cm:
            self.efs(a, ui)
        self.assertEqual(str(cm.exception), t('encrypt_busy'))
        self.assertEqual(len(forever.calls), 100)  # 10 s of waiting at 0.1 s
        self.assertEqual((crypto.is_encrypted(a.db), crypto.efs_on(a.db), self.counts(a.conn), len(ui.shown)), (False, False, before, 1))
        self.assertIsNotNone(self.key(a))  # the key is kept: the repeat goes on from here, with no second code
        waits, again = self.busy(3), FakeUI()
        with mock.patch.object(crypto, 'efs_encrypt', waits), mock.patch('time.sleep'):
            self.assertTrue(self.efs(a, again)['done'])  # and a file that is let go of in time is no failure
        self.assertEqual((len(waits.calls), again.shown, crypto.efs_on(a.db)), (3, [], True))
        self.assert_plain_16k(a.db, before)

    def test_efs_on_repeat_after_cut(self):  # the folder is under EFS, the index is still SQLCipher, a half-made copy lies beside it
        a = self.a
        self.assertTrue(self.on(a)['done'])
        before = self.counts(a.conn)
        a.close()
        crypto.efs_encrypt(os.path.dirname(a.db))
        left = [a.db + '.cg-new', a.db + '.cg-new-journal']
        for p in left:
            with open(p, 'wb') as f:
                f.write(b'plain text of the index')
        self.assertTrue(self.efs(a, cipher='sqlcipher')['done'])
        self.assertEqual([os.path.exists(p) for p in left], [False, False])
        self.assert_plain_16k(a.db, before)
        self.assertTrue(crypto.efs_on(a.db))

    def test_efs_join_never_imports_sqlcipher3(self):  # Smart App Control: the package is there and cannot be loaded
        a, b = self.a, self.b
        with mock.patch.dict(sys.modules, {'sqlcipher3': None}):  # an import of it is an ImportError
            ui = FakeUI()
            self.assertTrue(self.efs(a, ui)['done'])
            key = self.key(a)
            self.assertTrue(self.cmd(encrypt.join, b, FakeUI(code=ui.shown[0]), 'cryptography', index_cipher='efs')['done'])
            self.assertEqual((self.key(b), crypto.efs_on(b.db)), (key, True))
            self.assert_plain_16k(b.db)
            self.assertEqual(b.rows(), 4)  # B took A's records in
            self.assertEqual(b.sync(key=key, cipher='cryptography')['errors'], [])
            memdb.connect(b.db).close()
        self.assertEqual(cgsync.generation(self.own(b)).cipher, 'cryptography')

    def test_efs_off(self):
        a = self.a
        folder, backup, handoff, lock = self.efs_files(a)
        self.assertTrue(self.efs(a)['done'])
        before = self.counts(a.conn)
        res = self.off(a)
        self.assertEqual((res['action'], res['done'], res['notes']), ('off', True, []))
        for p in (folder, a.db, backup, os.path.dirname(handoff), handoff, crypto.settings_path(a.db)):
            self.assertFalse(crypto.efs_on(p), p)
        self.assertIsNone(self.key(a))
        conn = sqlite3.connect(a.db)
        self.assertEqual(self.counts(conn), before)
        conn.close()
        self.assertEqual(self.counts(a.conn), before)
        self.assertEqual(encrypt.status(a.db), {'on': False, 'db': 'plain', 'key': 'missing', 'notes': []})

    def efs_paths(self, c, folder, backup, handoff):
        return (folder, c.db, backup, os.path.dirname(handoff), handoff, crypto.settings_path(c.db))

    def page_size(self, path):
        conn = sqlite3.connect(path)
        try:
            return conn.execute('PRAGMA page_size').fetchone()[0]
        finally:
            conn.close()

    def test_efs_off_cut_in_the_walk_is_finished_by_a_repeat(self):  # the top folder is the last to go: while anything is left, a repeat still sees EFS
        a = self.a
        folder, backup, handoff, lock = self.efs_files(a)
        paths = self.efs_paths(a, folder, backup, handoff)
        self.assertTrue(self.efs(a)['done'])
        real = crypto.efs_decrypt

        def busy(path):
            if os.path.basename(path) == 'index.db':
                raise OSError(0, 'in use', None, 32)
            return real(path)

        with mock.patch.object(crypto, 'efs_decrypt', busy), mock.patch('time.sleep'), self.assertRaises(ValueError) as cm:
            self.off(a)
        self.assertEqual(str(cm.exception), t('encrypt_busy'))
        self.assertTrue(crypto.efs_on(folder) and crypto.efs_on(a.db))
        self.assertIsNotNone(self.key(a))  # the key goes last: the repeat is an `off` like the first
        self.assertTrue(self.off(a)['done'])
        self.assertEqual([crypto.efs_on(p) for p in paths], [False] * len(paths))
        self.assertIsNone(self.key(a))

    def test_efs_off_finds_an_encrypted_file_in_a_plain_folder(self):  # the folder was decrypted by hand
        a = self.a
        self.assertTrue(self.efs(a)['done'])
        crypto.efs_decrypt(os.path.dirname(a.db))
        self.assertTrue(crypto.efs_on(a.db))
        self.assertTrue(self.off(a)['done'])
        self.assertFalse(crypto.efs_on(a.db))

    def test_efs_off_with_no_index_makes_no_new_one_under_efs(self):  # the connect of off sees the key and indexCipher efs of the settings
        a = self.a
        folder, backup, handoff, lock = self.efs_files(a)
        self.assertTrue(self.efs(a)['done'])
        a.close()
        os.remove(a.db)
        res = encrypt.off(a.db)
        self.assertEqual((res['done'], self.key(a)), (True, None))
        for p in self.efs_paths(a, folder, backup, handoff):
            self.assertFalse(crypto.efs_on(p), p)
        self.assertEqual(encrypt.status(a.db), {'on': False, 'db': 'none', 'key': 'missing', 'notes': []})

    def test_off_with_no_index_makes_none(self):  # sync stops with the key: nothing is left to flag for it, and an index made now would hold nothing
        for c, share, how in ((self.a, self.alone(self.a), self.efs), (self.b, self.alone(self.b), self.on)):
            self.assertTrue(how(c, share=share)['done'])
            c.close()
            os.remove(c.db)
            res = encrypt.off(c.db)
            self.assertEqual((res['done'], self.key(c), os.path.exists(c.db)), (True, None, False), c.name)
            self.assertEqual([crypto.efs_on(p) for p in (os.path.dirname(c.db), c.db)], [False, False], c.name)

    def test_efs_a_folder_that_cannot_be_listed_is_told_and_nothing_is_converted(self):
        a = self.a
        folder, backup, handoff, lock = self.efs_files(a)
        sub, real = os.path.dirname(handoff), os.scandir
        err = PermissionError(13, 'Access is denied', sub, 5)

        def scandir(path):
            if os.path.basename(os.fspath(path)) == 'handoffs':
                raise err
            return real(path)

        with mock.patch('os.scandir', scandir), self.assertRaises(ValueError) as cm:
            self.efs(a)
        self.assertEqual(str(cm.exception), t('efs_failed', dir=sub, e=err))
        self.assertEqual(self.page_size(a.db), 4096)

    def test_efs_a_folder_that_is_not_there_is_nothing_to_walk(self):
        db = os.path.join(self.root, 'nowhere', 'index.db')
        encrypt._efs_all(db, crypto.efs_encrypt, True)
        self.assertFalse(os.path.exists(os.path.dirname(db)))

    def test_efs_a_file_that_is_gone_between_the_walk_and_the_call_is_skipped(self):  # a chat's journal, say
        a = self.a
        folder, backup, handoff, lock = self.efs_files(a)
        real = crypto.efs_encrypt

        def encrypt_file(path):
            if os.path.basename(path) == 'S1.md':
                os.remove(path)
            return real(path)

        with mock.patch.object(crypto, 'efs_encrypt', encrypt_file):
            self.assertTrue(self.efs(a)['done'])
        self.assertFalse(os.path.exists(handoff))
        self.assertTrue(crypto.efs_on(backup))
        self.assert_plain_16k(a.db)

    def test_nothing_plain_is_written_while_the_folder_is_not_under_efs(self):
        a = self.a
        with self.assertRaises(ValueError) as cm:
            encrypt._to_efs(a.db, None)
        self.assertEqual(str(cm.exception), t('efs_unsupported', dir=os.path.dirname(a.db)))
        self.assertEqual(self.page_size(a.db), 4096)

    def test_a_vacuum_against_a_busy_index_is_told_as_busy(self):
        a = self.a
        crypto.efs_encrypt(os.path.dirname(a.db))  # _to_efs works in a folder that EFS holds
        real = crypto.plain_db
        holder = sqlite3.connect(a.db, isolation_level=None)
        holder.execute('BEGIN IMMEDIATE')  # a chat takes none of our locks: it can hold the write lock
        try:
            with mock.patch.object(crypto, 'plain_db', lambda p: real(p, timeout=0.05)), self.assertRaises(ValueError) as cm:
                encrypt._to_efs(a.db, None)
        finally:
            holder.close()
        self.assertEqual(str(cm.exception), t('encrypt_busy'))
        self.assertEqual(self.page_size(a.db), 4096)

    def test_a_sqlcipher_index_held_by_a_writer_is_told_as_busy_when_it_goes_to_efs(self):
        a = self.a
        self.assertTrue(self.on(a)['done'])
        before, key = self.counts(a.conn), self.key(a)
        a.close()
        encrypt._efs_all(a.db, crypto.efs_encrypt, True)  # the cut of an earlier run: all of it under EFS, the index still SQLCipher
        real = crypto.open_db
        holder = crypto.open_db(a.db, key, page=crypto.INDEX_PAGE)
        holder.execute('BEGIN IMMEDIATE')  # a chat takes none of our locks: it can hold the write lock
        try:
            with mock.patch.object(crypto, 'open_db', lambda p, k, **kw: real(p, k, **dict(kw, timeout=0.05))), self.assertRaises(ValueError) as cm:
                self.efs(a, cipher='sqlcipher')
        finally:
            holder.close()
        self.assertEqual(str(cm.exception), t('encrypt_busy'))
        self.assertEqual((crypto.is_encrypted(a.db), os.path.exists(a.db + '.cg-new'), self.counts(a.conn)), (True, False, before))
        self.assertTrue(self.efs(a, cipher='sqlcipher')['done'])  # the repeat goes on from here
        self.assert_plain_16k(a.db, before)

    def test_off_without_efs_leaves_the_folders_alone(self):
        a = self.a
        self.assertTrue(self.on(a)['done'])
        with mock.patch.object(encrypt, '_efs_all', side_effect=AssertionError):
            self.assertTrue(self.off(a)['done'])

    def test_efs_to_sqlcipher(self):
        a = self.a
        self.assertTrue(self.efs(a, cipher='sqlcipher')['done'])
        before, key = self.counts(a.conn), self.key(a)
        ui = FakeUI()
        self.assertTrue(self.on(a, ui)['done'])  # sqlcipher for the index too
        self.assertTrue(crypto.is_encrypted(a.db))
        self.assert_index_pages(a.db, key)
        self.assertEqual(self.counts(a.conn), before)
        self.assertTrue(crypto.efs_on(os.path.dirname(a.db)))  # the folder stays under EFS: it does no harm
        self.assertEqual(ui.asked, [t('dlg_delete_plain', path=a.db + '.plain')])
        with open(crypto.settings_path(a.db), encoding='utf-8') as f:
            self.assertEqual(json.load(f)['indexCipher'], 'sqlcipher')
        self.assertEqual(encrypt.status(a.db)['db'], 'sqlcipher')

    def test_a_plain_file_opened_through_sqlcipher_keeps_temp_in_memory(self):
        conn = encrypt._open(self.a.db, None)
        try:
            self.assertEqual(conn.execute('PRAGMA temp_store').fetchone()[0], 2)
        finally:
            conn.close()

    def test_only_sqlcipher_asks_for_its_package(self):
        a, b = self.a, self.b
        alone = self.alone(b)
        self.assertTrue(self.on(b, share=alone)['done'])
        for c, share, want in ((a, None, False), (b, alone, True)):  # the index of b is SQLCipher: it is read to be converted
            needed = []
            with mock.patch.object(crypto, 'need', side_effect=needed.append):
                self.assertTrue(self.efs(c, share=share)['done'])
            self.assertEqual('sqlcipher' in needed, want, c.name)

    def test_status_methods(self):
        a, b = self.a, self.b
        settings = crypto.settings_path(a.db)
        self.assertEqual(encrypt.status(os.path.join(self.root, 'none', 'index.db'))['db'], 'none')
        self.assertEqual(encrypt.status(a.db), {'on': False, 'db': 'plain', 'key': 'missing', 'notes': []})
        crypto.save_key(settings, secrets.token_bytes(32))  # a key and an index that EFS does not hold
        self.assertEqual(encrypt.status(a.db), {'on': True, 'db': 'plain', 'key': 'ok', 'notes': [t('note_index_plain')]})
        crypto.save_key(settings, None)
        self.assertTrue(self.efs(a)['done'])
        self.assertEqual(encrypt.status(a.db), {'on': True, 'db': 'efs', 'key': 'ok', 'notes': []})
        crypto.save_key(settings, None)
        self.assertEqual(encrypt.status(a.db), {'on': False, 'db': 'efs', 'key': 'missing', 'notes': [t('note_efs_no_key', dir=os.path.dirname(a.db))]})  # EFS alone
        self.assertTrue(self.on(b, share=self.alone(b))['done'])
        self.assertEqual(encrypt.status(b.db), {'on': True, 'db': 'sqlcipher', 'key': 'ok', 'notes': []})

    # status and refusals
    def test_status(self):
        a = self.a
        self.assertEqual(encrypt.status(os.path.join(self.root, 'none', 'index.db')), {'on': False, 'db': 'none', 'key': 'missing', 'notes': []})
        settings = crypto.settings_path(a.db)
        with mock.patch('sqlite3.connect', side_effect=AssertionError), mock.patch('crypto.open_db', side_effect=AssertionError):
            self.assertEqual(encrypt.status(a.db), {'on': False, 'db': 'plain', 'key': 'missing', 'notes': []})
        crypto.save_key(settings, secrets.token_bytes(32))  # the settings lock is a sqlite file: outside the patch
        with mock.patch('sqlite3.connect', side_effect=AssertionError), mock.patch('crypto.open_db', side_effect=AssertionError):
            self.assertEqual(encrypt.status(a.db), {'on': True, 'db': 'plain', 'key': 'ok', 'notes': [t('note_index_plain')]})
            self.write_settings(settings, {'encryptionKey': 'dpapi:AAAA'})
            self.assertEqual(encrypt.status(a.db), {'on': True, 'db': 'plain', 'key': 'unreadable', 'notes': [t('key_unreadable')]})
            self.write_settings(settings, ['not an object'])
            self.assertEqual(encrypt.status(a.db)['notes'], [t('settings_broken', path=settings)])
        self.write_settings(settings, {})
        self.assertTrue(self.on(a)['done'])
        self.assertEqual(encrypt.status(a.db), {'on': True, 'db': 'sqlcipher', 'key': 'ok', 'notes': []})
        crypto.save_key(settings, None)
        self.assertEqual(encrypt.status(a.db), {'on': True, 'db': 'sqlcipher', 'key': 'missing', 'notes': [t('key_missing')]})

    def test_unsupported_and_missing_package(self):
        a = self.a
        ui = FakeUI(code=crypto.make_code(secrets.token_bytes(32)))
        refusals = [(mock.patch.object(encrypt, 'SUPPORTED', False), t('encrypt_unsupported')),
                    (mock.patch('crypto.need', side_effect=ValueError('no package')), 'no package')]
        for patch, text in refusals:
            for fn in (encrypt.on, encrypt.join):
                with patch, self.assertRaises(ValueError) as cm:
                    self.cmd(fn, a, ui, 'sqlcipher')
                self.assertEqual(str(cm.exception), text)
        self.assertEqual((ui.shown, ui.asked, ui.entries), ([], [], 0))
        self.assertEqual((self.key(a), crypto.is_encrypted(a.db), os.listdir(self.share)), (None, False, []))


if __name__ == '__main__':
    unittest.main()
