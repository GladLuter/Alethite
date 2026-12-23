"""The commands behind /al-encrypt: encryption on, a key joined from another computer, encryption off, and its state. Each one can be run
again after any interruption and goes on from where it stopped: first the key, then the index files, then the sync folder. The key and the
recovery code are in no result, exception or output; the code goes only to the window (`ui.show_code`).
`ui` is the windows: show_code(code), confirm(text) -> bool, ask_code() -> str | None (None: cancelled)."""
import contextlib
import os
import secrets
import shutil
import time

import crypto
import memdb
import sync
from texts import t
from vectors import MODEL

SUPPORTED = os.name == 'nt'  # the key sits under Windows DPAPI
_TABLES = ('chunks', 'keys', 'vecs')


def _files(db):
    """The index and its backup from before stage 2, which holds the same text."""
    return [db, os.path.join(os.path.dirname(db), 'index.before-stage2.db')]


def _size(path):
    try:
        return os.path.getsize(path)
    except FileNotFoundError:
        return 0


def _can(db, index_cipher, cipher):
    """Before anything is touched: the system, and the packages this needs. SQLCipher is loaded for a cipher that is one, or an index that is."""
    if not SUPPORTED:
        raise ValueError(t('encrypt_unsupported'))
    if index_cipher == 'sqlcipher' or any(crypto.is_encrypted(p) for p in _files(db)):
        crypto.need('sqlcipher')
    crypto.need(cipher)


def _key(db):
    """(settings file, key or None) of this index. An encrypted index with no key is an error, never a new index over it."""
    settings = crypto.settings_path(db)
    key = crypto.load_key(settings)
    if key is None and any(crypto.is_encrypted(p) for p in _files(db)):
        raise ValueError(t('key_missing'))
    return settings, key


def _result(action, notes):
    return {'action': action, 'done': not notes, 'notes': notes}


def _shared(sync_dir):
    """{computer: its current generation} for the folders of the sync folder, ours too; none when there is no such folder."""
    if not sync_dir or not os.path.isdir(sync_dir):
        return {}
    return {d: sync.generation(os.path.join(sync_dir, d)) for d in sorted(os.listdir(sync_dir)) if os.path.isdir(os.path.join(sync_dir, d))}


# ---- the index files

def _open(path, key):
    """The database at `path` through SQLCipher, under `key`, or as it is when there is none (an open one)."""
    if key:
        return crypto.open_db(path, key, page=crypto.INDEX_PAGE)
    import sqlcipher3
    conn = sqlcipher3.connect(path, isolation_level=None, timeout=30)
    conn.execute('PRAGMA cipher_log_level = NONE')
    conn.execute('PRAGMA temp_store = MEMORY')  # as in crypto.plain_db, both
    conn.execute('PRAGMA secure_delete = ON')
    return conn


def _state(path):
    """How an index file lies on the disk: 'none', 'sqlcipher', 'efs' or 'plain'."""
    return 'none' if not _size(path) else 'sqlcipher' if crypto.is_encrypted(path) else 'efs' if crypto.efs_on(path) else 'plain'


def _old_copies(db, folders, state):
    """Those of the `folders` with an old copy of the index `db` (/al-index-dir, then No) where an index file is in that `_state`."""
    import indexdir
    out = []
    for d in folders:
        with contextlib.suppress(ValueError, OSError):  # one that cannot be looked at now is no reason for the command to fail
            if not indexdir._same_folder(d, os.path.dirname(db)) and state in map(_state, _files(os.path.join(d, 'index.db'))):
                out.append(d)
    return out


def _noted(conn):
    """The folders of the old copies the index keeps note of."""
    import indexdir
    return indexdir._old_copies(memdb.meta(conn, 'old_copy'))


def _counts(conn):
    """The rows of the tables that matter; an index from before stage 2 lacks some of them."""
    have = {n for (n,) in conn.execute("SELECT name FROM sqlite_master WHERE type = 'table'")}
    return {n: conn.execute('SELECT count(*) FROM ' + n).fetchone()[0] for n in _TABLES if n in have}


def _remove(path):
    """A file and the journal beside it, if they are there."""
    for p in (path, path + '-journal'):
        with contextlib.suppress(FileNotFoundError):
            os.remove(p)


def _stamp(path):
    """The start of a database file as it is: every commit rewrites page 1 (the change counter of an open file, fresh ciphertext of an encrypted one)."""
    with open(path, 'rb') as f:
        return f.read(4096)


def _replace(new, path, stamp):
    """Windows will not replace a file another process has open: wait up to 10 s for it, then say it is busy. A chat takes none of our locks,
    so a commit may land in `path` after the copy was made (`stamp` is its start then): the copy lacks it, and the repeat copies again.
    A journal beside `path` is a write that has not ended, or whose process was killed: SQLite would play it back into the new file."""
    for _ in range(100):
        try:
            if _stamp(path) != stamp or os.path.exists(path + '-journal'):
                raise ValueError(t('encrypt_busy'))
            # shortcut: a commit between this compare and the replace (microseconds) still goes; only a lock held across the replace would stop it
            return os.replace(new, path)
        except PermissionError:
            time.sleep(0.1)
    raise ValueError(t('encrypt_busy'))


@contextlib.contextmanager
def _busy():
    """A database that another connection holds locked (a chat takes none of our locks) is no failure of ours: nothing was changed, try again.
    Used as a decorator."""
    try:
        yield
    except memdb.db_errors() as e:
        if 'locked' in str(e):
            raise ValueError(t('encrypt_busy')) from None
        raise


@_busy()
def _convert(path, was, now, keep=None, page=None):
    """The database at `path` under another key (`was` to `now`, None is open): a copy is made beside it under the write lock of the
    original, counted against it from a fresh open, and only then put in its place. `keep` is a hard link to the original made just
    before (a copy on a disk that has no links, exFAT), so the old file outlives the replacing. `page`: the page size of an open copy (an encrypted one always has the index's).
    A `.cg-new` of a run that died is cleared by the caller."""
    new, copied = path + '.cg-new', None
    try:
        src = _open(path, was)
        try:
            src.execute('ATTACH DATABASE ? AS target KEY ?', (new, "x'%s'" % now.hex() if now else ''))
            if now:
                src.execute('PRAGMA target.cipher_page_size = %d' % crypto.INDEX_PAGE)
            elif page:
                src.execute('PRAGMA target.page_size = %d' % page)
            src.execute('BEGIN IMMEDIATE')
            src.execute("SELECT sqlcipher_export('target')")
            want = _counts(src)
            stamp = _stamp(path)  # under the lock: what the copy holds is what this file was
            src.execute('COMMIT')
        finally:
            src.close()
        dst = _open(new, now)
        try:
            got = _counts(dst)
        finally:
            dst.close()
        if got != want:
            raise ValueError(t('encrypt_copy_differs', path=path))
        if keep:
            try:
                os.link(path, keep)
            except FileExistsError:
                raise
            except OSError:
                copied = keep
                shutil.copyfile(path, keep)  # a write meanwhile is seen by `_replace`
        _replace(new, path, stamp)
    except BaseException:
        _remove(new)
        if copied:  # a link is told from somebody's data by the caller, a copy is not
            _remove(copied)
        raise


def _drop_plain(plain, ui, notes):
    """The unencrypted copy deleted if the owner says so, else a note; whether it is gone."""
    if ui.confirm(t('dlg_delete_plain', path=plain)):
        os.remove(plain)
        return True
    notes.append(t('note_plain_kept', path=plain))
    return False


def _encrypt_file(path, key, ui, notes):
    """One index file encrypted, then its open copy deleted if the owner says so. A file that is encrypted already is not touched, only the
    question about a copy left from an earlier run is asked again. A `.plain` beside an open file that is not its link is somebody's data:
    it is asked about first, and with "No" the file is left as it is this time."""
    _remove(path + '.cg-new')  # a whole copy of a run that died, in whichever form: never the only one, os.replace is atomic
    if not _size(path):
        return
    plain = path + '.plain'
    if not crypto.is_encrypted(path):
        if os.path.exists(plain):
            if os.path.samefile(plain, path):
                os.remove(plain)  # the link of a replace that failed: the same file, no data goes with it
            elif not _drop_plain(plain, ui, notes):
                notes.append(t('note_file_plain', path=path))
                return
        _convert(path, None, key, keep=plain)
    if os.path.exists(plain):
        _drop_plain(plain, ui, notes)


# ---- the index under EFS: the files stay plain SQLite, the folders they lie in are encrypted by Windows

def _efs_dirs(db):
    """The mod's folder (the settings file lies there) and the index's, once each."""
    return list(dict.fromkeys((os.path.dirname(crypto.settings_path(db)), os.path.dirname(db))))


@contextlib.contextmanager
def _efs_probed(db, index_cipher):
    """`_efs_probe` for indexCipher efs. It puts the folder under EFS before any question, so whatever way the block is left before the key
    was saved (a return, any exception) takes it off again; a folder that was under EFS before stays so. The block calls what it is given
    once the key is saved."""
    saved = []
    if index_cipher != 'efs':
        yield lambda: None
        return
    folder = _efs_dirs(db)[0]
    was_plain = not crypto.efs_on(folder)
    _efs_probe(db)
    try:
        yield lambda: saved.append(True)
    finally:
        if was_plain and not saved:
            crypto.efs_do(crypto.efs_decrypt, folder)


def _own_only(folder):
    """EFS takes everything that lies in a folder, so an index folder that is not the mod's own one may hold only what the mod makes in it: the
    index files and their copies, journals and locks (index.*), `handoffs`, `bg` (the background runs) and job.xml. Else it is told, and nothing is changed."""
    try:
        names = [n.lower() for n in os.listdir(folder)]
    except OSError as e:
        _unlistable(e)  # a folder that is not there yet holds nothing
        return
    foreign = any(not (n.startswith('index.') or n in ('handoffs', 'bg', 'job.xml')) for n in names)
    if 'bg' in names and not foreign:
        import bg  # Windows only, as EFS is
        runs = os.path.join(folder, 'bg')
        try:
            foreign = not all(bg.ours(os.path.join(runs, n)) for n in os.listdir(runs))
        except OSError as e:
            _unlistable(e)
    if foreign:
        raise ValueError(t('efs_foreign_files', dir=folder))


def _efs_probe(db):
    """Before the key, the code or any file: the volumes of both folders have EFS, the index's folder holds nothing but the mod's files, and the
    first EncryptFileW (on the mod's folder) goes through. A Windows Home refuses it here."""
    dirs = _efs_dirs(db)
    for d in dirs:
        try:
            supported = crypto.efs_supported(d)
        except OSError as e:  # a drive that is not there or not ready
            raise ValueError(t('efs_failed', dir=d, e=e)) from None
        if not supported:
            raise ValueError(t('efs_unsupported', dir=d))
    if len(dirs) > 1 and crypto.norm(dirs[1]) != crypto.norm(dirs[0]):
        _own_only(dirs[1])
    crypto.efs_do(crypto.efs_encrypt, dirs[0])


def _unlistable(e):
    """The onerror of os.walk: a folder that cannot be listed is told (a walk that skipped it would leave its files in clear), one that is gone is not."""
    if not isinstance(e, FileNotFoundError):
        raise ValueError(t('efs_failed', dir=e.filename, e=e)) from None


def _efs_all(db, fn, want):
    """`fn` on every folder and file of both folders whose EFS bit is not `want` yet. Encrypting goes top-down, a folder before what lies in
    it (from then on a file made there is born encrypted); decrypting bottom-up, a folder after its files, so a cut leaves the top folder
    under EFS and a repeat of `off` still sees it. Not the lock files: they are empty, and the caller holds them open."""
    def one(p):
        try:
            fn(p)
        except OSError:
            if os.path.lexists(p):  # one that is gone between the listing and the call needs nothing (EncryptFileW tells it as "access denied")
                raise

    for top in _efs_dirs(db):
        for d, _, names in os.walk(top, topdown=want, onerror=_unlistable):
            items = [d] + [os.path.join(d, n) for n in names if not n.endswith('.lock')]
            for p in items if want else reversed(items):
                if crypto.efs_on(p) != want:
                    crypto.efs_do(one, p)


@_busy()
def _to_efs(path, key):
    """One index file, in a folder under EFS already, as a plain database with 16 KB pages: SQLCipher is converted (the copy is born
    encrypted in the same folder, so nothing plain lies outside EFS), a plain one with smaller pages is vacuumed into them."""
    _remove(path + '.cg-new')  # a whole copy of a run that died, in whichever form
    if not _size(path):
        return
    folder = os.path.dirname(path)
    if not crypto.efs_on(folder):  # never a plain copy outside EFS
        raise ValueError(t('efs_unsupported', dir=folder))
    if crypto.is_encrypted(path):
        _convert(path, key, None, page=crypto.INDEX_PAGE)
        return
    conn = crypto.plain_db(path)
    try:
        if conn.execute('PRAGMA page_size').fetchone()[0] < crypto.INDEX_PAGE:
            conn.execute('PRAGMA page_size = %d' % crypto.INDEX_PAGE)
            conn.execute('VACUUM')
    finally:
        conn.close()


# ---- the sync folder

def _flag(conn, value):
    """meta.share_unfinished for /al-health: 'pending' (the new generation is not all out), 'old' (the old data is still in the folder)."""
    if value:
        conn.execute("INSERT OR REPLACE INTO meta VALUES('share_unfinished', ?)", (value,))
    else:
        conn.execute("DELETE FROM meta WHERE key = 'share_unfinished'")


def _generations(old):
    """How many generations the paths of `old_generations` make: the entries of generation 0 lie in the folder itself and count as one."""
    names = [os.path.basename(p) for p in old]
    return sum(n.startswith('gen-') for n in names) + any(not n.startswith('gen-') for n in names)


def _share(conn, sync_dir, machine, key, cipher, ui, notes, **kw):
    """Moves the sync folder to the sealed form of `key`: our new generation out, then the old ones gone once the owner agrees.
    The flag is set before each step and cleared only when the last one is done, so a failure or a kill in between leaves it for /al-health.
    Whether the new generation is out is read from the folder after the sync, not taken from the sync having returned: it may stop at the
    time cap, or an own batch that cannot be read may keep the new generation from starting."""
    _flag(conn, 'pending')
    report = sync.sync(conn, sync_dir, machine, key=key, cipher=cipher, **kw)
    own = os.path.join(sync_dir, machine)
    stop = ('sync', 'cleanup')  # cleanup: facts that lie only in the older data, or a file in use
    gen = None if any(e['where'] in stop for e in report['errors']) else sync.generation(own)
    old = sync.old_generations(own) if gen else []
    # our mark is at the end of the new one: else an older one, or a broken batch of ours, is not all read, and the new one is not known to be whole
    whole = gen and (conn.execute('SELECT gen, last_batch FROM peers WHERE machine = ?', (machine,)).fetchone() or (gen.n, 0)) == (
        gen.n, max(sync._batches(gen.path, crypto.EXT[gen.cipher]), default=0))
    if not gen or (gen.cipher, gen.fingerprint) != (cipher, crypto.fingerprint(key)) or sync.pending(conn) or old and not whole:
        notes.append(t('note_share_pending'))
        notes += [e['error'] for e in report['errors'] if e['where'] in stop or e.get('machine') == machine]
        return
    unread = [p for p in old if os.path.basename(p) in sync.unread_below(conn)]
    if unread:  # generation 0 may have hundreds of batches: one name for all of them
        paths = [p if not os.path.basename(p).startswith('batch-') else os.path.join(own, 'batch-*') for p in unread]
        notes.append(t('note_old_share_unread', paths=', '.join(dict.fromkeys(paths))))
        old = [p for p in old if p not in unread]
    if old:
        _flag(conn, 'old')
        if not ui.confirm(t('dlg_delete_old_share', n=_generations(old))):
            notes.append(t('note_old_share_kept'))
            return
        for path in old:
            sync.delete(path)
    _flag(conn, None)


def _encrypt(action, db, sync_dir, cipher, machine, ui, key, index_cipher, **kw):
    """What `on` and `join` do once the key is in the settings: the index files, then the sync folder."""
    notes = []
    if sync_dir and _size(db):  # before the first step: a run cut in the index files has not touched the sync folder either
        with _busy(), contextlib.closing(memdb.connect(db)) as conn:
            _flag(conn, 'pending')
    if index_cipher == 'efs':
        _efs_all(db, crypto.efs_encrypt, True)  # all of it first: what _to_efs writes beside a file is born encrypted
        for path in _files(db):
            _to_efs(path, key)
            if os.path.exists(path + '.plain'):  # of an earlier `on` whose question was answered No
                _drop_plain(path + '.plain', ui, notes)
    else:
        for path in _files(db):
            _encrypt_file(path, key, ui, notes)
    if sync_dir:
        with contextlib.closing(memdb.connect(db)) as conn:
            _share(conn, sync_dir, machine, key, cipher, ui, notes, **kw)
    if _size(db):
        with contextlib.closing(memdb.connect(db)) as conn:
            noted = _noted(conn)
        notes += [t('note_old_copy_open', dir=d, cur=os.path.dirname(db)) for d in _old_copies(db, noted, 'plain')]
        notes += [t('note_old_copy_away', dir=d, cur=os.path.dirname(db)) for d in noted if os.path.isabs(d) and not os.path.isdir(d)]
    return _result(action, notes)


# ---- the commands

def on(db, sync_dir, cipher, machine, ui, index_cipher='sqlcipher', model=MODEL, seconds=600):
    """Encryption on: a key (shown once as a recovery code), the index files encrypted by `index_cipher` ('efs': their folders are, and the
    files become plain SQLite with 16 KB pages), the sync folder switched to `cipher`; both go into the settings file beside the key (the
    background job reads them there) on every run. With the key in the settings already the code is not shown again. With none, and a sync
    folder already encrypted under a key this computer does not have, the new key is made only after the owner says Yes: the data there
    under the old key is then lost to every computer, ours included (our own generation under it is left unread, and goes after Yes like
    any older one). With a key, another computer under another key is refused, unless that key was given up so. `seconds`: how long to
    push to the sync folder. A key in the settings that this Windows account cannot open counts as none once no index file is encrypted,
    after a Yes: with the code lost too there is no other way on."""
    _can(db, index_cipher, cipher)
    with _efs_probed(db, index_cipher) as key_saved:
        lost = False
        try:
            settings, key = _key(db)
        except crypto.SettingsBroken:
            raise
        except ValueError:
            if any(crypto.is_encrypted(p) for p in _files(db)):
                raise
            settings, key, lost = crypto.settings_path(db), None, True
        machine = machine or sync.machine_name()
        sealed = {peer: gen for peer, gen in _shared(sync_dir).items() if gen.cipher}

        if key is not None:
            # no second key is made here: a computer under another key holds the one key of all, or is to join ours, so it is refused; not under
            # a key the owner gave up for this one (below): that computer is still to join this key, and our own folder under it sync starts over
            other = {peer: gen for peer, gen in sealed.items() if gen.fingerprint != crypto.fingerprint(key)}
            if other and _size(db):
                with contextlib.closing(memdb.connect(db)) as conn:
                    gone = sync.old_keys(conn)
                other = {peer: gen for peer, gen in other.items() if gen.fingerprint not in gone}
            if other:
                raise ValueError(t('encrypt_use_join', machine=min(other)))
        else:
            if sync_dir and not os.path.isdir(sync_dir):  # _shared saw nothing: another key may be in there
                raise ValueError(t('encrypt_share_unreachable', dir=sync_dir))
            # a computer is encrypted already, this one too after a reinstall: its key is to be joined, unless nobody has it or its code any more
            # (`off` on every computer, or the key and the code both lost). Only the owner knows that, so a new key over it waits for Yes. The
            # question counts the folders and does not name them: the names are whatever anyone who can write the folder made
            if (sealed or lost) and not ui.confirm(t('dlg_new_key', n=len(sealed)) if sealed else t('dlg_lost_key')):
                return _result('on', [t('new_key_declined')])
            key = secrets.token_bytes(32)
            ui.show_code(crypto.make_code(key))
            if not ui.confirm(t('dlg_code_saved')):
                return _result('on', [t('code_not_saved')])
            if lost:  # memdb makes no new index beside a key that cannot be opened
                crypto.save_key(settings, None)
            if sealed:  # before the key: a run cut between the two asks again, one cut after it is not refused for them
                with contextlib.closing(memdb.connect(db)) as conn:
                    sync.give_up(conn, {gen.fingerprint for gen in sealed.values()})
        crypto.save_key(settings, key, cipher, index_cipher)  # a new key and the ciphers in one write; a key that is there is written again (same key, new blob)
        key_saved()
    return _encrypt('on', db, sync_dir, cipher, machine, ui, key, index_cipher, model=model, max_seconds=seconds)


def join(db, sync_dir, cipher, machine, ui, index_cipher='sqlcipher', model=MODEL, seconds=600):
    """The key of another computer entered from its recovery code, after it was checked against what it must open (the encrypted data in the
    sync folder, the encrypted index here), then the same as `on`. Also the way back when the key here was lost. Our own generation sealed
    under another key, which the index here has not all read (it was made anew), would stop every sync here: after the owner says Yes that
    key is given up for ours as `on` gives one up (`meta.old_keys`), so a new generation starts over it unread and the old one goes after
    Yes like any older one. Only our own folder is so: another computer's under another key is never given up here."""
    _can(db, index_cipher, cipher)
    with _efs_probed(db, index_cipher) as key_saved:
        code = ui.ask_code()
        if code is None:
            return {'action': 'join', 'done': False, 'notes': []}
        key = crypto.parse_code(code)
        settings = crypto.settings_path(db)
        machine = machine or sync.machine_name()
        shared = _shared(sync_dir)
        fingerprints = {g.fingerprint for g in shared.values() if g.cipher}
        if fingerprints and crypto.fingerprint(key) not in fingerprints:  # first: a stale code is wrong, whatever key this computer has
            # unless this computer is alone under a key and its newest label lies over a generation of its own the code opens: anyone who
            # can write the share could have put that label there, and only the code was checked against it
            if not any(g.cipher for d, g in shared.items() if d != machine) and _opens(db, key):
                _own_other_key(db, sync_dir, machine, key)
            raise ValueError(t('code_other_key'))
        try:
            have = crypto.load_key(settings)
        except crypto.SettingsBroken:
            raise
        except ValueError:  # a key that cannot be opened: the code replaces it
            have = None
        if have and crypto.fingerprint(have) != crypto.fingerprint(key):
            raise ValueError(t('join_other_key_here'))
        if crypto.is_encrypted(db):
            crypto.open_db(db, key, page=crypto.INDEX_PAGE).close()
        elif not fingerprints:
            raise ValueError(t('code_unverifiable'))
        gone = _own_other_key(db, sync_dir, machine, key)
        if gone and not ui.confirm(t('dlg_own_other_key', path=gone.path)):
            return {'action': 'join', 'done': False, 'notes': [t('own_other_key_kept', path=gone.path)]}
        crypto.save_key(settings, key, cipher, index_cipher)
        key_saved()
    if gone:  # after the key: the index is then opened as the sync opens it (a new one made encrypted); a run cut before this asks again
        with contextlib.closing(memdb.connect(db)) as conn:
            sync.give_up(conn, [gone.fingerprint])
    return _encrypt('join', db, sync_dir, cipher, machine, ui, key, index_cipher, model=model, max_seconds=seconds)


def _opens(db, key):
    """Whether the index here is none, an open one, or an encrypted one `key` opens."""
    try:
        if crypto.is_encrypted(db):
            crypto.open_db(db, key, page=crypto.INDEX_PAGE).close()
    except ValueError:  # another key, no package, or an index EFS holds for another user
        return False
    return True


def _own_other_key(db, sync_dir, machine, key):
    """Our own current generation when it is sealed under another key than `key`, not one given up already, and the index here has not
    read all of it: the sync under `key` would stop on it (`own_share_unread`). Else None. The index is only read: an encrypted one through
    `key` (it was checked to open), a plain one as it is, with no schema or migration of memdb.connect (No leaves it as it was), none at all
    has read nothing. Below it a generation of ours under `key`, proven by its first batch, that the index has not read all of is refused:
    the label above it is then most likely put there by anyone who can write the share, and Yes would give up what this code reads."""
    gen = _shared(sync_dir).get(machine)
    if not gen or not gen.cipher or gen.fingerprint == crypto.fingerprint(key):
        return None
    if not _size(db):
        return _own_unread_gen(None, gen, machine, key)
    conn = crypto.open_db(db, key, page=crypto.INDEX_PAGE) if crypto.is_encrypted(db) else crypto.plain_db(db)
    with contextlib.closing(conn):
        conn.execute('PRAGMA query_only = ON')
        try:
            return _own_unread_gen(conn, gen, machine, key)
        except memdb.db_errors() as e:
            if 'no such' not in str(e):
                raise
            # an index of an older version, not brought up to date, lacks a table or column read here: it has read no sealed generation
            return _own_unread_gen(None, gen, machine, key)


def _own_unread_gen(conn, gen, machine, key):
    """`gen` (ours, under another key than `key`) when it is not given up and the index (`conn`; None: there is none) has not read all of it."""
    if (conn and gen.fingerprint in sync.old_keys(conn)) or not sync.own_unread(conn, gen, machine):
        return None
    if sync.own_unread_below(conn, os.path.dirname(gen.path), gen, machine, key):
        raise ValueError(t('own_other_key_planted', path=gen.path))
    return gen


def off(db):
    """Encryption off: the index files open again (the encrypted ones are replaced, no copy is kept), EFS taken off the folders that hold it
    and what lies in them, the key gone from the settings. The sync folder is left as it is: sync goes only through an encrypted folder, so
    it stops here until a `join` with the recovery code, and nothing of ours goes out open (the other computers keep reading what we sealed).
    What an `on` left unfinished there is no more to finish. An old copy of the index that stays encrypted is named: the key that opens it goes."""
    settings, key = _key(db)
    notes = _plain_left(db)
    for path in _files(db):
        _remove(path + '.cg-new')  # of a run that died: a plain copy of the encrypted index
        if crypto.is_encrypted(path):
            _convert(path, key, None)
    if any(map(crypto.efs_on, _efs_dirs(db) + _files(db))):  # no walk through folders and files that EFS does not hold
        _efs_all(db, crypto.efs_decrypt, False)
    if key:
        crypto.save_key(settings, None)
    if _size(db):  # no index, nothing to clear; one is not made for it (with the key gone it would be an open one for nothing)
        with contextlib.closing(memdb.connect(db)) as conn:
            _flag(conn, None)
            notes += [t('note_old_copy_encrypted', dir=d, cur=os.path.dirname(db)) for d in _old_copies(db, _noted(conn), 'sqlcipher')]
    return dict(_result('off', notes), done=True)


def _plain_left(db):
    """The open copies an `on` left beside the index, for whom encryption is off: `on` only to delete them would make a new key."""
    return [t('note_plain_left', path=p + '.plain') for p in _files(db) if os.path.exists(p + '.plain')]


def status(db, old=()):
    """Where encryption stands, from the files alone (the index is not opened): on or off, the index ('none', 'sqlcipher', 'efs' or 'plain'),
    the key, and what is left to finish. `old`: the folders of old copies of the index, from a caller that has it open; without them only the
    mod's own folder is looked at."""
    import indexdir
    notes = []
    try:
        key = 'ok' if crypto.load_key(crypto.settings_path(db)) else 'missing'
    except (ValueError, OSError) as e:  # a key that cannot be opened, a settings file that is broken or cannot be opened; the text says which
        key = 'unreadable'
        notes.append(str(e))
    state = _state(db)
    if state == 'sqlcipher' and key == 'missing':
        notes.append(t('key_missing'))
    if state == 'plain' and key == 'ok':
        notes.append(t('note_index_plain'))
    if state == 'sqlcipher' and _state(_files(db)[1]) == 'plain':  # an `on` that was killed between the two files
        notes.append(t('note_backup_plain', path=_files(db)[1]))
    on = key != 'missing' or state == 'sqlcipher'
    notes += [t('note_plain_kept', path=p + '.plain') for p in _files(db) if os.path.exists(p + '.plain')] if on else _plain_left(db)
    if state == 'sqlcipher':  # an `off` that was killed: the state would say "on" beside the whole index in the clear
        notes += [t('note_cut_copy', path=p + '.cg-new') for p in _files(db) if _state(p + '.cg-new') == 'plain']
    home = os.path.dirname(crypto.settings_path(db))
    if key == 'missing' and crypto.efs_on(home):
        notes.append(t('note_efs_no_key', dir=home))
    if key != 'missing' and state == 'efs':  # the walk of `_efs_all` goes from the top: a run cut in it leaves the folders below
        folder = os.path.join(os.path.dirname(db), 'handoffs')
        if os.path.isdir(folder) and not all(map(crypto.efs_on, [folder, *indexdir._handoffs_in(os.path.dirname(db))])):
            notes.append(t('note_efs_unfinished', dir=folder))
    if on and state in ('sqlcipher', 'efs'):
        if not os.path.exists(os.path.join(home, indexdir.MARK)):  # the index there is an old copy, not one that waits to be merged
            old = dict.fromkeys([home, *old])
        notes += [t('note_old_copy_open', dir=d, cur=os.path.dirname(db)) for d in _old_copies(db, old, 'plain')]
    return {'on': on, 'db': state, 'key': key, 'notes': notes}
