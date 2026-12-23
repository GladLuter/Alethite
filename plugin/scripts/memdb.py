import datetime
import hashlib
import json
import os
import re
import sqlite3
import sys
import time
import crypto
from redact import redact
from texts import t
from transcripts import MOD_TOOL_PREFIXES, find_session, lp, project_key, read_records

_SCHEMA = """
CREATE TABLE IF NOT EXISTS files(path TEXT PRIMARY KEY, size INTEGER, offset INTEGER);
-- tail: hash of the last bytes before `offset`, mtime: of the file then; a longer or same-length rewrite changes both. Not columns of
-- `files`, which 0.14.0 writes by position. A row counts only while its offset is that of `files` (0.14.0 moves that one alone)
CREATE TABLE IF NOT EXISTS file_tails(path TEXT PRIMARY KEY, offset INTEGER, tail TEXT, mtime INTEGER);
CREATE TABLE IF NOT EXISTS convs(conv TEXT PRIMARY KEY, parent TEXT, first_ts TEXT, last_ts TEXT);
CREATE TABLE IF NOT EXISTS conv_projects(conv TEXT, project TEXT, PRIMARY KEY(conv, project));
CREATE TABLE IF NOT EXISTS meta(key TEXT PRIMARY KEY, value TEXT);
CREATE VIRTUAL TABLE IF NOT EXISTS chunks USING fts5(
  text, conv UNINDEXED, pos UNINDEXED, ts UNINDEXED, kind UNINDEXED,
  tokenize='unicode61 remove_diacritics 2');
CREATE TABLE IF NOT EXISTS vecs(chunk INTEGER, part INTEGER, conv TEXT, vec BLOB, PRIMARY KEY(chunk, part));
-- what a record is on every computer (FTS5 takes no new column): conv, class of kind, sha1 of the text, which occurrence of that text.
-- origin: NULL for a record of this computer's transcripts, else the computer it came from; pushed, vec_pushed: in our batches already
CREATE TABLE IF NOT EXISTS keys(id INTEGER PRIMARY KEY, conv TEXT NOT NULL, cls TEXT NOT NULL, hash TEXT NOT NULL, n INTEGER NOT NULL,
  origin TEXT, pushed INTEGER NOT NULL DEFAULT 0, vec_pushed INTEGER NOT NULL DEFAULT 0, UNIQUE(conv, cls, hash, n));
-- keys deleted on purpose (cg.py forget, a text the secret filter now hides): never added again, here or from a batch
CREATE TABLE IF NOT EXISTS forgotten(conv TEXT, cls TEXT, hash TEXT, n INTEGER, PRIMARY KEY(conv, cls, hash, n));
-- a forgotten text is out in every conv: looked up by (cls, hash)
CREATE INDEX IF NOT EXISTS forgotten_text ON forgotten(cls, hash);
CREATE INDEX IF NOT EXISTS keys_text ON keys(cls, hash);
-- the forgotten texts that a fix of the filter or the parser took (`_drop`), here or on another computer, and not their owner: our forget
-- lines of them say so (sync._collect). Not a column of `forgotten`, which 0.14 writes by position
CREATE TABLE IF NOT EXISTS masked(cls TEXT, hash TEXT, PRIMARY KEY(cls, hash));
-- a lesson of a project deleted in that project only (/al-lessons forget): its records saved up to `at` (ms, as their pos) stay out; the
-- same text stays wherever else it is and can be saved here again
CREATE TABLE IF NOT EXISTS dropped(conv TEXT, hash TEXT, at INTEGER, PRIMARY KEY(conv, hash));
-- forget lines for our next batch
CREATE TABLE IF NOT EXISTS outbox(seq INTEGER PRIMARY KEY, line TEXT NOT NULL);
-- every computer whose folder we read, ourselves included: the last batch taken in, the ones skipped by hand, what its batches said;
-- gen, created: the generation of its folder those batches belong to, by its number and the `created` of its label (an older index gets the columns in connect)
CREATE TABLE IF NOT EXISTS peers(machine TEXT PRIMARY KEY, last_batch INTEGER NOT NULL DEFAULT 0, skipped TEXT NOT NULL DEFAULT '[]',
  model TEXT, digest TEXT, error TEXT, gen INTEGER NOT NULL DEFAULT 0, created TEXT);
-- memory facts copied in from another computer: under which name here, from whom, and the hash they had when copied
CREATE TABLE IF NOT EXISTS mem_files(project TEXT, name TEXT, source TEXT NOT NULL, src_name TEXT NOT NULL, hash TEXT NOT NULL,
  PRIMARY KEY(project, name));
-- a chat removed from the disk (cleanup.py): the numbers of it the stats and the handoff savings still need; path relative to projects, JSON in the text fields
CREATE TABLE IF NOT EXISTS removed(conv TEXT PRIMARY KEY, path TEXT NOT NULL, at TEXT NOT NULL, last_usage TEXT, read_new TEXT, chains TEXT NOT NULL,
  agents TEXT);  -- agents: JSON {rel: start record} of the lean-agent savings (an index from before 0.8.0 gets the column in connect)
"""
# a table with a `conv` column and the parameter :p, json.dumps of None (every project) or of a list of project keys (a project and its
# aliases); a subagent belongs to its parent's project
IN_PROJECT = """(:p = 'null'
  OR conv IN (SELECT conv FROM conv_projects WHERE project IN (SELECT value FROM json_each(:p)))
  OR conv IN (SELECT c.conv FROM convs c JOIN conv_projects p ON p.conv = c.parent WHERE p.project IN (SELECT value FROM json_each(:p))))"""
# the mod's own tool calls are no memory; rows of them from before transcripts.py stopped emitting them are left out here
_SEARCH = """
SELECT conv, pos, ts, kind, snippet(chunks, 0, '«', '»', '…', 24),
       (SELECT parent FROM convs WHERE convs.conv = chunks.conv), rowid,
       (SELECT open FROM keys WHERE keys.id = chunks.rowid), (SELECT origin FROM keys WHERE keys.id = chunks.rowid)
FROM chunks WHERE chunks MATCH :q AND NOT (kind = 'tool' AND (""" + ' OR '.join("text GLOB '%s*'" % p for p in MOD_TOOL_PREFIXES) + """)) AND """ + IN_PROJECT + """
  AND (:k = 'null' OR kind IN (SELECT value FROM json_each(:k)))
ORDER BY bm25(chunks) * CASE WHEN kind IN ('sub', 'tool') THEN 0.5 ELSE 1.0 END LIMIT :n
"""


def parts(items, n=500):
    """`items` as lists of at most `n`: one query takes no more parameters than an old SQLite allows (999)."""
    items = list(items)
    return [items[i:i + n] for i in range(0, len(items), n)]


def meta(conn, key):
    return (conn.execute('SELECT value FROM meta WHERE key = ?', (key,)).fetchone() or (None,))[0]


def history_texts(conn, schema='main'):
    """The texts (cls, hash) of the forgets sync took in from the history of our own open folder (meta.history_forgets of `schema`): the
    forget of one goes for every copy of it (`forget_text`), so the text, not the key the line named, is what the main index is never told of
    and the others only as read in an open share (sync's `forget_open`). Under both classes a forget takes (`_kin`). An index of before kept
    whole keys [conv, cls, hash, n]."""
    row = conn.execute("SELECT value FROM %s.meta WHERE key = 'history_forgets'" % schema).fetchone()
    texts = (k[1:3] if len(k) == 4 else k for k in json.loads(row[0] if row else '[]'))
    return {(c, h) for cls, h in texts for c in _kin(cls)}


def add_history_texts(conn, texts):
    """Adds the texts (cls, hash) to meta.history_forgets. Inside the caller's transaction."""
    had = json.loads(meta(conn, 'history_forgets') or '[]')
    known = history_texts(conn)
    new = sorted({tuple(x) for x in texts} - known)
    if new:
        conn.execute("INSERT OR REPLACE INTO meta VALUES('history_forgets', ?)", (json.dumps(had + [list(x) for x in new]),))


def cls_of(kind):
    """The class of a kind in a record key: a report is a sub that turned out to be the last, and the last can change later."""
    return 'sub' if kind == 'report' else kind


_KIN = {'owner': ('owner', 'task'), 'claude': ('claude', 'sub')}
_KIN.update(task=_KIN['owner'], sub=_KIN['claude'])


def _kin(cls):
    """The two classes a forget takes a text of `cls` in: a helper's transcript can start with the history of the chat, and there the
    owner's words are a task and Claude's a reply of the helper. For any other class itself, twice."""
    return _KIN.get(cls, (cls, cls))


def text_hash(text):
    return hashlib.sha1(text.encode('utf-8')).hexdigest()


def _migrate(conn, home):
    """Stage 2, once: a key for every record indexed before keys existed (no rebuild, the vectors stay), and project keys from the home
    folder on as ~, the form they are compared in now."""
    conn.execute('BEGIN IMMEDIATE')
    with conn:
        if meta(conn, 'schema') == '2':  # another process got here first
            return
        taken = {(c, k, h): n for c, k, h, n in conn.execute('SELECT conv, cls, hash, max(n) FROM keys GROUP BY 1, 2, 3')}
        rows = conn.execute('SELECT rowid, conv, kind, text FROM chunks WHERE rowid NOT IN (SELECT id FROM keys) ORDER BY conv, pos, rowid').fetchall()
        new = []
        for rid, conv, kind, text in rows:
            k = (conv, cls_of(kind), text_hash(text))
            taken[k] = taken.get(k, -1) + 1
            new.append((rid, *k, taken[k]))
        conn.executemany('INSERT INTO keys(id, conv, cls, hash, n) VALUES(?, ?, ?, ?, ?)', new)
        pairs = conn.execute('SELECT conv, project FROM conv_projects').fetchall()
        conn.execute('DELETE FROM conv_projects')
        conn.executemany('INSERT OR IGNORE INTO conv_projects VALUES(?, ?)', {(c, p if p.startswith('~') else project_key(p, home)) for c, p in pairs})
        conn.execute("INSERT OR REPLACE INTO meta VALUES('schema', '2')")


def _add_column(conn, table, column, decl):
    """Once, on an index made before the column (peers.gen: stage 5, removed.agents: 0.8.0)."""
    def missing():
        return column not in [r[1] for r in conn.execute('PRAGMA table_info(%s)' % table)]
    if missing():
        conn.execute('BEGIN IMMEDIATE')
        with conn:
            if missing():  # another process got here first
                conn.execute('ALTER TABLE %s ADD COLUMN %s %s' % (table, column, decl))


def db_errors():
    """What a locked or busy index raises: sqlcipher3 has classes of its own, and is loaded only once an encrypted index was opened."""
    lib = sys.modules.get('sqlcipher3')
    return (sqlite3.OperationalError, lib.OperationalError) if lib else (sqlite3.OperationalError,)


def _open(path):
    """No implicit transactions: _file opens its own with BEGIN IMMEDIATE. A sync holds the write lock while it writes a batch to the
    share, so the others wait up to 30 s for it, not the 5 s by default."""
    # a plain index never costs a look at the key: a broken settings file must not stop whoever has not turned encryption on. An empty
    # file is no index yet (sqlite makes the file on the first write), so it is new like no file at all
    if os.path.exists(path) and os.path.getsize(path) and not crypto.is_encrypted(path):
        return crypto.plain_db(path)
    try:
        key = crypto.load_key(crypto.settings_path(path))
    except (crypto.SettingsBroken, OSError):
        # a broken settings file, or one that cannot be opened, shows no key: a new index is then what it was before stage 5 (the job reports
        # the file); an encrypted one needs the key. A key that is set but unreadable (key_unreadable) is no reason for a plain index either:
        # it is not caught
        if crypto.is_encrypted(path):
            raise
        key = None
    # an index there is SQLCipher; a new one with a key is, unless the settings say EFS: plain, in a folder under EFS (sqlcipher3 may not load)
    if key and (crypto.is_encrypted(path) or crypto._read(crypto.settings_path(path)).get('indexCipher') != 'efs'):
        return crypto.open_db(path, key, page=crypto.INDEX_PAGE)
    if crypto.is_encrypted(path):  # never a new index over the one that is there
        raise ValueError(t('key_missing'))
    folder = os.path.dirname(path)
    if key and not crypto.efs_on(folder):  # a new index of indexCipher efs: its folder is encrypted before the file is made
        crypto.efs_do(crypto.efs_encrypt, folder)
    conn = crypto.plain_db(path)
    if crypto.efs_on(folder):  # a new index under EFS: the 16 KB pages of the encrypted one, as the vector read is faster with them
        conn.execute('PRAGMA page_size = %d' % crypto.INDEX_PAGE)
    return conn


def lock(db, name, wait):
    """One `name` run per index at a time, whichever chat or terminal started it: an exclusive transaction on a lock file beside the
    index, which the OS drops with the process. Hold the result while the run lasts; sqlite3.OperationalError after `wait` seconds."""
    conn = sqlite3.connect('%s.%s.lock' % (db, name), timeout=wait, isolation_level=None)
    try:
        conn.execute('BEGIN EXCLUSIVE')
    except BaseException:  # a try that failed keeps no file open: Windows will not delete the lock file of a connection that lives on in a traceback
        conn.close()
        raise
    return conn


def connect(path=None, home=None):
    path = path or os.path.join(crypto.HOME_DIR, 'index.db')  # at the call: crypto.move_home may have changed HOME_DIR since the import
    os.makedirs(os.path.dirname(path), exist_ok=True)
    conn = _open(path)
    conn.executescript(_SCHEMA)
    _add_column(conn, 'peers', 'gen', 'INTEGER NOT NULL DEFAULT 0')
    _add_column(conn, 'peers', 'created', 'TEXT')
    _add_column(conn, 'removed', 'agents', 'TEXT')
    _add_column(conn, 'keys', 'open', 'INTEGER NOT NULL DEFAULT 0')  # taken from an open (unsealed) generation: held until the owner says yes
    if meta(conn, 'schema') != '2':
        _migrate(conn, home)
    if meta(conn, 'forget_sweep') != '1':
        _sweep_forgets(conn)
    return conn  # no sweep_imports here: index, maintain and sync run it


def _mask(conn, rid, text, new, mine):
    """Row `rid` of another computer masked in place, if it still holds `text`: its key, and so its forget, stay; its vectors go, made of
    the raw text. Inside the caller's transaction. False when it changed since the scan."""
    if not conn.execute('UPDATE chunks SET text = ? WHERE rowid = ? AND text = ? AND rowid IN '
                        '(SELECT id FROM keys WHERE origin IS NOT NULL AND origin IS NOT ?)', (new, rid, text, mine)).rowcount:
        return False
    conn.execute('DELETE FROM vecs WHERE chunk = ?', (rid,))
    fts_dirty(conn)
    return True


def sweep_imports(conn, machine):
    """0.11, once: text taken in from another computer before imports went through redact is masked in place. Keys and vectors stay, so the
    sender's forget still finds the row. Own rows (origin NULL, or our name when read back from our folder: meta.machine, which an index synced by 0.9.1 or older
    gets here from `machine`, the name of this computer) are never touched. The vectors
    of a masked row go (they were made from the raw text; embed_pending makes new ones). The scan runs before the write lock is taken."""
    conn.execute("INSERT OR IGNORE INTO meta VALUES('machine', ?)", (machine,))  # also when swept before: lessons.py and forget_key read the same name; a sync overwrites it
    if meta(conn, 'import_sweep') == '1':
        return
    masked = []
    for rid, text in conn.execute("SELECT c.rowid, c.text FROM chunks c JOIN keys k ON k.id = c.rowid WHERE k.origin IS NOT NULL "
                                  "AND k.origin IS NOT (SELECT value FROM meta WHERE key = 'machine')").fetchall():
        new = redact(text)
        if new != text:
            masked.append((new, rid, text))
    conn.execute('BEGIN IMMEDIATE')
    with conn:
        if meta(conn, 'import_sweep') == '1':  # another process got here first
            return
        mine, skipped = meta(conn, 'machine'), 0
        for new, rid, text in masked:
            skipped += not _mask(conn, rid, text, new, mine)
        if not skipped:  # else the next open scans again
            conn.execute("INSERT OR REPLACE INTO meta VALUES('import_sweep', '1')")


def _sweep_forgets(conn):
    """0.9.2, once: a forget of 0.9.1 or earlier took one conv only, so the copies of a forgotten text under other convs go now. Each computer
    sweeps its own index from its own `forgotten`, so nothing goes to the outbox; a swept copy out in our batches restarts the share."""
    conn.execute('BEGIN IMMEDIATE')
    with conn:
        if meta(conn, 'forget_sweep') == '1':  # another process got here first
            return
        for cls, h in conn.execute('SELECT DISTINCT f.cls, f.hash FROM forgotten f JOIN keys k ON k.cls = f.cls AND k.hash = f.hash').fetchall():
            forget_text(conn, cls, h, push=False)
        conn.execute("INSERT OR REPLACE INTO meta VALUES('forget_sweep', '1')")


def _delete(conn, rid):
    """Record `rid` out of every table that holds it, with its vectors. Inside the caller's transaction."""
    conn.execute('DELETE FROM chunks WHERE rowid = ?', (rid,))
    conn.execute('DELETE FROM vecs WHERE chunk = ?', (rid,))
    conn.execute('DELETE FROM keys WHERE id = ?', (rid,))
    fts_dirty(conn)


def forget_key(conn, conv, cls, h, n, push=True):
    """Delete the record of this key with its vectors, if it is here, and keep the key from ever coming back. Inside the caller's transaction.
    With `push` the forget goes into our next batch, for the other computers. A record in our batches already (ours, or read back from our
    own folder: origin the name sync keeps in meta.machine) sets meta.restart_share: a finished batch never changes, so only a new
    generation of our folder takes its text out of the share."""
    for rid, out in conn.execute("SELECT id, pushed = 1 AND (origin IS NULL OR origin = (SELECT value FROM meta WHERE key = 'machine')) "
                                 'FROM keys WHERE conv = ? AND cls = ? AND hash = ? AND n = ?', (conv, cls, h, n)).fetchall():
        _delete(conn, rid)
        if out:
            conn.execute("INSERT OR REPLACE INTO meta VALUES('restart_share', '1')")
    conn.execute('INSERT OR IGNORE INTO forgotten VALUES(?, ?, ?, ?)', (conv, cls, h, n))
    if push:
        conn.execute('INSERT INTO outbox(line) VALUES(?)', (json.dumps({'type': 'forget', 'key': [conv, cls, h, n]}, ensure_ascii=False),))


def _forgotten(conn, cls, h, *older):
    """Whether a text is forgotten: by its own hash, or by one of `older`, the hashes of what an older filter or parser made of its line. These
    do not count once the text itself is in the index, or when the old form is in `masked`: then a rebuild forgot it, not the owner."""
    def there(table, x):
        return conn.execute('SELECT 1 FROM %s WHERE cls IN (?, ?) AND hash = ?' % table, (*_kin(cls), x)).fetchone() is not None
    return there('forgotten', h) or any(there('forgotten', x) and not there('masked', x) for x in older) and not there('keys', h)


def _mark_masked(conn, cls, h):
    """Before a fix of the filter or the parser forgets a text: `masked` keeps that it was one. Not of a text forgotten already: it is
    marked, or its owner forgot it."""
    if not _forgotten(conn, cls, h):
        conn.executemany('INSERT OR IGNORE INTO masked VALUES(?, ?)', [(c, h) for c in _kin(cls)])


def forget_text(conn, cls, h, push=True, masked=False):
    """Forget every copy of a text (class, hash) in any conv and any occurrence, a helper's too (`_kin`), each key under its own class.
    Inside the caller's transaction. The number of keys taken. `masked`: a fix of the filter or the parser on another computer forgot it
    (`_drop`), not its owner: a row of ours that the filter changes here too is first masked as a rebuild here does it (`_mask_own`), as
    no other computer holds it; the rest goes. A forget with no such mark is of the owner, and ours of the text are from then on."""
    if masked:
        _mark_masked(conn, cls, h)
        mine, made = meta(conn, 'machine'), set()
        for rid, conv, c, n, text in conn.execute('SELECT k.id, k.conv, k.cls, k.n, c.text FROM keys k JOIN chunks c ON c.rowid = k.id WHERE k.cls IN (?, ?) '
                                                  'AND k.hash = ? AND (k.origin IS NULL OR k.origin = ?) ORDER BY k.id', (*_kin(cls), h, mine)).fetchall():
            new = redact(text)
            if new != text:
                _mask_own(conn, rid, conv, (c, h, n), text, new, mine, made)
    else:
        conn.execute('DELETE FROM masked WHERE cls IN (?, ?) AND hash = ?', (*_kin(cls), h))
    keys = conn.execute('SELECT conv, cls, n FROM keys WHERE cls IN (?, ?) AND hash = ? ORDER BY id', (*_kin(cls), h)).fetchall()
    for conv, c, n in keys:
        forget_key(conn, conv, c, h, n, push)
    return len(keys)


def forget_from(conn, origin, cls, h):
    """A forget read from an open generation of `origin`: anyone who can write to the share can write one, and the hash is in our own open
    batches. It takes only the copies of the text that came from `origin`, in any conv; never ours or another computer's, and no line in
    `forgotten`, which would keep the text out of our own index too. Inside the caller's transaction. The number of records taken."""
    ids = [rid for (rid,) in conn.execute('SELECT id FROM keys WHERE cls = ? AND hash = ? AND origin = ?', (cls, h, origin))]
    for rid in ids:
        _delete(conn, rid)
    return len(ids)


def forget(conn, conv, pos):
    """The one way to delete from the index (a secret the filter missed): every record at `pos` of `conv` and every copy of its text in any
    conv (a resumed session copies its history into a new transcript), here and, through our next batch, on the other computers. From an
    open share they take only the copies that came from here (sync._import). The number of records forgotten."""
    conn.execute('BEGIN IMMEDIATE')
    with conn:
        texts = conn.execute('SELECT DISTINCT k.cls, k.hash FROM keys k JOIN chunks c ON c.rowid = k.id WHERE k.conv = ? AND c.pos = ?',
                             (conv, pos)).fetchall()
        n = sum(forget_text(conn, *x) for x in texts)
    optimize_fts(conn)  # the words of the text out of the file now, not at the next background run
    return n


def drop(conn, conv, h, at):
    """The records of the lesson (conv, hash) saved up to `at` go, and none of them comes in again. Inside the caller's transaction."""
    for (rid,) in conn.execute('SELECT k.id FROM keys k JOIN chunks c ON c.rowid = k.id WHERE k.conv = ? AND k.hash = ? AND c.pos <= ?', (conv, h, at)).fetchall():
        _delete(conn, rid)
    conn.execute('INSERT INTO dropped VALUES(?, ?, ?) ON CONFLICT(conv, hash) DO UPDATE SET at = max(at, excluded.at)', (conv, h, at))


def is_dropped(conn, conv, h, pos):
    return conn.execute('SELECT 1 FROM dropped WHERE conv = ? AND hash = ? AND at >= ?', (conv, h, pos)).fetchone() is not None


def drop_line(conv, h, at):
    """The batch line of a drop. 0.14 skips a type it does not know."""
    return json.dumps({'type': 'drop', 'conv': conv, 'hash': h, 'at': at})


def drop_lesson(conn, conv, pos, now=None):
    """The owner deletes a lesson of one project: every record at `pos` of its conv, here and through our next batch on the other
    computers. Unlike `forget` the text is barred nowhere and stays in other projects. The number of records dropped."""
    now = int((time.time() if now is None else now) * 1000)
    conn.execute('BEGIN IMMEDIATE')
    with conn:
        rows = conn.execute('SELECT k.hash FROM keys k JOIN chunks c ON c.rowid = k.id WHERE k.conv = ? AND c.pos = ?', (conv, pos)).fetchall()
        for h in {r[0] for r in rows}:
            at = max(now, conn.execute('SELECT max(c.pos) FROM keys k JOIN chunks c ON c.rowid = k.id WHERE k.conv = ? AND k.hash = ?', (conv, h)).fetchone()[0])
            drop(conn, conv, h, at)
            conn.execute('INSERT INTO outbox(line) VALUES(?)', (drop_line(conv, h, at),))
    optimize_fts(conn)
    return len(rows)


def fts_dirty(conn):
    """Inside the caller's transaction: a row of chunks went or its text changed (a forget, a mask). FTS5 keeps the old words in its
    segments (chunks_data) until they are merged, whatever secure_delete says, so the next optimize_fts merges them."""
    conn.execute("INSERT OR REPLACE INTO meta VALUES('fts_optimize', '1')")


def optimize_fts(conn):
    """After a forget or a mask (meta.fts_optimize): FTS5 'optimize' merges every segment of chunks into one, so no word of a deleted or
    changed text stays in chunks_data, and with secure_delete (crypto.plain_db, open_db) the pages it lay in are zeroed. It rewrites the
    whole word index, so it runs only when a row went: forget, and the index, sync and maintain runs, never on the path of every message.
    A busy or locked index is no error: the mark stays and the next run merges. True when it merged."""
    if meta(conn, 'fts_optimize') != '1':
        return False
    try:
        conn.execute('BEGIN IMMEDIATE')
        with conn:
            if meta(conn, 'fts_optimize') != '1':  # another process got here first
                return False
            conn.execute("INSERT INTO chunks(chunks) VALUES('optimize')")
            conn.execute("DELETE FROM meta WHERE key = 'fts_optimize'")
    except db_errors():
        if conn.in_transaction:
            conn.rollback()
        return False
    return True


def vacuum_forgotten(conn):
    """Once per index: what 0.13 (no secure_delete) forgot still lies in free pages and FTS segments of the file, so both are rewritten
    (VACUUM cannot run inside a transaction). With nothing forgotten only the mark is set: a later forget zeroes what it deletes. Busy,
    locked, a full disk or too little memory is no error: no mark, and the next run tries again. True when it rewrote the file."""
    if meta(conn, 'vacuumed') == '1':
        return False
    try:
        dirty = conn.execute('SELECT 1 FROM forgotten LIMIT 1').fetchone() is not None
        if dirty:
            conn.execute("INSERT INTO chunks(chunks) VALUES('optimize')")
            conn.execute('VACUUM')
        conn.execute("INSERT OR REPLACE INTO meta VALUES('vacuumed', '1')")
    except (*db_errors(), MemoryError):
        return False
    return dirty


def forget_preview(conn, conv, pos):
    """What `forget` would remove at (conv, pos), nothing deleted: the texts there, the number of other copies of them (other convs or
    occurrences) that go with them, and every conv that holds one."""
    rows = conn.execute('SELECT c.text, k.cls, k.hash, k.id FROM keys k JOIN chunks c ON c.rowid = k.id WHERE k.conv = ? AND c.pos = ? ORDER BY c.rowid',
                        (conv, pos)).fetchall()
    ids = {r[3] for r in rows}
    copies = dict(x for cls, h in {(r[1], r[2]) for r in rows} for x in conn.execute('SELECT id, conv FROM keys WHERE cls IN (?, ?) AND hash = ?', (*_kin(cls), h)))
    return {'texts': [r[0] for r in rows], 'copies': len(copies.keys() - ids), 'convs': set(copies.values())}


def _records(conn, conv, recs, whole, mark, clean):
    """Insert the records of one read of a transcript that the index lacks, by key; rows added or replaced. Inside the caller's transaction.
    `whole`: the read starts at the beginning of the file, so the occurrences count from 0 and every record already here is matched, not
    added again. A row whose key this read makes is the transcript's, in any read (`_ours`): it takes the place, time and kind the
    transcript gives. `mark`: the same file read again (rebuild), up to this byte read before, else None: every other row of this conv is looked
    at, whatever becomes of the records of the read (new, here already or forgotten), and the ones that are an old line of the transcript processed anew (a fix of the
    secret filter or the parser, `_olds`) are forgotten here and on the other computers (`_drop`), a new record taking the first one's id:
    its text is replaced in place and its vectors go. Any other row of ours that the filter now changes is masked anew once every file is
    read (`_remask`). Nothing is ever deleted otherwise. `clean` takes the rowids that now hold a redacted text of the read."""
    have, top = {}, {}
    for rid, c, h, n, pos in conn.execute('SELECT k.id, k.cls, k.hash, k.n, c.pos FROM keys k JOIN chunks c ON c.rowid = k.id WHERE k.conv = ?', (conv,)):
        have[(c, h, n)] = (rid, pos)
        top[(c, h)] = max(top.get((c, h), 0), n + 1)
    for c, h, n in conn.execute('SELECT cls, hash, n FROM forgotten WHERE conv = ?', (conv,)):
        top[(c, h)] = max(top.get((c, h), 0), n + 1)
    # the last sub text of a subagent is its report; a newer one demotes the previous report
    last = max((i for i, r in enumerate(recs) if r['kind'] == 'sub'), default=None)
    seen, plan = {}, []
    for i, r in enumerate(recs):
        kind = 'report' if i == last else r['kind']
        text = redact(r['text'])
        c, h = cls_of(kind), text_hash(text)
        k = seen.get((c, h), 0)
        seen[(c, h)] = k + 1
        was = {r['text'], *((r['was'], redact(r['was'])) if 'was' in r else ())} - {text}
        # a forgotten text stays out under any conv (a resumed session copies its history into a new transcript); asked before this read forgets anything
        out = _forgotten(conn, c, h, *map(text_hash, was))
        plan.append((r, kind, text, out, (c, h, k if whole else top.get((c, h), 0) + k)))
    mine = meta(conn, 'machine')
    olds = _olds(conn, have, plan, mine, mark) if mark is not None else {}
    added, report = 0, None
    for i, (r, kind, text, out, key) in enumerate(plan):
        found = olds.get(i)
        for _, old, ours in found or ():
            _drop(conn, conv, old, ours)
        if out:
            continue
        if key in have:
            rid = have[key][0]
            _ours(conn, rid, r, kind, text, mine)
        elif found:
            rid = found[0][0]
            conn.execute('INSERT INTO chunks(rowid, text, conv, pos, ts, kind) VALUES(?, ?, ?, ?, ?, ?)', (rid, text, conv, r['pos'], r['ts'], kind))
            conn.execute('INSERT INTO keys(id, conv, cls, hash, n) VALUES(?, ?, ?, ?, ?)', (rid, conv, *key))
            added += 1
        else:
            rid = conn.execute('INSERT INTO chunks(text, conv, pos, ts, kind) VALUES(?, ?, ?, ?, ?)', (text, conv, r['pos'], r['ts'], kind)).lastrowid
            conn.execute('INSERT INTO keys(id, conv, cls, hash, n) VALUES(?, ?, ?, ?, ?)', (rid, conv, *key))
            added += 1
        clean.add(rid)
        if i == last:
            report = rid
    if report is not None:
        set_report(conn, conv, report)
    return added


def _ours(conn, rid, r, kind, text, mine):
    """Row `rid` has the key of record `r` (`kind`, `text`) of our transcript, whoever put it here first: the transcript is the truth for
    it. Its text is ours, so it counts as never read from an open share (keys.open 0), and it takes its place, time and kind (and text)
    from the transcript: whoever can write an open share could have put our own line there at another place, where a rebuild would never
    look for it. One read from an open share or back from our own folder (`mine`: meta.machine) becomes a record of this computer (origin
    NULL): from an open share, a forget of that computer would else take our own record; one of another computer's goes out in our batches
    then, as ours do. A row of a sealed generation of another computer keeps its origin: only the key holders write there, and it is that
    computer's record of the same conversation too."""
    old = conn.execute('SELECT text, pos, ts, kind FROM chunks WHERE rowid = ?', (rid,)).fetchone()
    if old != (text, r['pos'], r['ts'], kind):
        conn.execute('UPDATE chunks SET text = ?, pos = ?, ts = ?, kind = ? WHERE rowid = ?', (text, r['pos'], r['ts'], kind, rid))
        if old[0] != text:  # a row taken in masked: its vectors are of that text
            conn.execute('DELETE FROM vecs WHERE chunk = ?', (rid,))
            fts_dirty(conn)
    origin, opened = conn.execute('SELECT origin, open FROM keys WHERE id = ?', (rid,)).fetchone()
    if origin is not None and (opened or origin == mine):
        if origin == mine:  # in our batches already
            conn.execute('UPDATE keys SET origin = NULL WHERE id = ?', (rid,))
        else:
            conn.execute('UPDATE keys SET origin = NULL, pushed = 0, vec_pushed = 0 WHERE id = ?', (rid,))
    if opened:
        conn.execute('UPDATE keys SET open = 0 WHERE id = ?', (rid,))


def _olds(conn, have, plan, mine, mark):
    """The rows of a conv that a rebuild's read (`plan`) did not make (orphans) and that are an old line of the transcript processed anew,
    by record of the read: {index in `plan`: [(id, key, ours), ...]}, oldest first; a new record takes the first one's id. `ours`: the old
    key goes as our forget. One rule for every record, new, here already or forgotten: a forget of what the new filter or parser makes of
    our line, planted in an open share, must not keep the old line from going. Never a row of a text the read makes: a copy of a record
    under another occurrence holds nothing more, and its forget would take the text of the record too (a forget goes by the text). Nor one
    that holds such a text under another key, or one of another computer that the filter now makes into such a text: another computer's
    record of a line of a chat we share (one projects folder), masked by our filter when it came in (sync._import), or by an older one;
    its forget would take that computer's own record.
    - Every orphan of this computer (origin NULL or `mine`) of the class, at any place, whose text the filter now makes into the text of the
      record is that line before a fix of the filter, and ours: whoever can write an open share could have put a copy of our old row there
      under another occurrence, or our own line at another place, and ours would keep the very secret the filter now hides. One of
      another computer is its record, and stays: it was masked when it came in (sync._import), never goes out from here, may hold what
      our transcript lacks, and a forget of it would take that computer's own record.
    - Else, for a record whose key is not here (a fix of the parser: the text tells nothing), the orphan of its (pos, class) never
      read from an open share (keys.open 0: our transcript, or a sealed generation, where only the key holders write), one of this computer
      (origin NULL or `mine`) before another's; it is ours too. Else one read from there, whose key goes only as one read in our own open history:
      whoever can write an open share could have put a row there, under our conv, at our place and with another computer's text, and after
      a new generation (sync._restart) a row read from our own folder has origin NULL like one of our transcript. Not for a record whose
      text a trusted forget took (the owner, a sealed computer, a rebuild): what stands at its place may be what replaced it. One forgotten
      only as read in our own open history (meta.history_forgets) is no such forget: anyone who can write an open share could have put it
      there. Nor for another occurrence of a text the filter tied old rows to: the first one took them all, and this is no fix of the parser.
      Nor for a line from the old read mark (`mark`) on: read for the first time, it has no old row, and what stands at its byte is a line the
      transcript lost. Of two orphans of the best kind none: one of them may be such a line too, and the only copy of it.
    Any other orphan of ours whose text the filter now changes is masked anew after the reads (`_remask`)."""
    made = {key for *_, key in plan}
    texts = {key[:2] for key in made}
    by_text, by_place = {}, {}
    for key, (rid, pos) in sorted(have.items(), key=lambda kv: kv[1][0]):
        if key in made or key[:2] in texts:
            continue
        old, opened, origin = conn.execute('SELECT c.text, k.open, k.origin FROM chunks c JOIN keys k ON k.id = c.rowid WHERE c.rowid = ?',
                                           (rid,)).fetchone()
        if (key[0], text_hash(old)) in texts:  # another computer's record of a line we make too, masked when it came in
            continue
        ours = origin is None or origin == mine
        if not ours and (key[0], text_hash(redact(old))) in texts:  # the same, masked by an older filter of ours: `_remask` masks it in place
            continue
        row = (rid, key, not opened, ours)
        if row[3]:
            by_text.setdefault((key[0], redact(old)), []).append(row)
        by_place.setdefault((pos, key[0]), []).append(row)
    picks, taken, tied, heard = {}, set(), set(), history_texts(conn)
    for i, (r, kind, text, out, key) in enumerate(plan):
        same = by_text.pop((key[0], text), None)
        if same:
            picks[i] = [(rid, old, True) for rid, old, *_ in same]
            taken.update(x[0] for x in same)
            tied.add(key[:2])
    for i, (r, kind, text, out, key) in enumerate(plan):
        place = [x for x in by_place.get((r['pos'], key[0]), ()) if x[0] not in taken]
        if i in picks or r['pos'] >= mark or key in have or key[:2] in tied or not place or out and key[:2] not in heard:
            continue
        best = max(x[2:] for x in place)
        place = [x for x in place if x[2:] == best]
        if len(place) > 1:
            continue
        rid, old, ours, _ = place[0]
        picks[i] = [(rid, old, ours)]
        taken.add(rid)
    return picks


def _drop(conn, conv, old, ours):
    """Forget the old key `old` of a row of `conv` that a rebuild found processed anew. Inside the caller's transaction. `ours`: as our
    forget, marked as one of a fix (`masked`): another computer then masks its own records of the text (`forget_text`). Else as one read in
    our own open history: a `forget_open` line, which takes only the copies that came from us, and the text in meta.history_forgets; never
    our forget, which would take another computer's own copies of the text."""
    if ours:
        _mark_masked(conn, *old[:2])
    else:
        if not _forgotten(conn, *old[:2]):
            add_history_texts(conn, [old[:2]])  # a text forgotten here before stays as trusted as it was
        conn.execute('INSERT INTO outbox(line) VALUES(?)', (json.dumps({'type': 'forget_open', 'key': [conv, *old]}, ensure_ascii=False),))
    forget_key(conn, conv, *old, push=ours)


def _mask_own(conn, rid, conv, key, text, new, mine, made, read=False):
    """One row of ours of `_remask`, which tells the rules: its old `key` goes and `new`, what the filter makes of its `text`, stays at its
    place as a record of ours. `made`: the rows this pass made or took. `read`: a transcript of the chat was read in this rebuild. Inside the
    caller's transaction. The number of records added."""
    row = conn.execute('SELECT c.pos, c.ts, c.kind, k.open FROM keys k JOIN chunks c ON c.rowid = k.id WHERE k.id = ? AND k.conv = ? '
                       'AND k.cls = ? AND k.hash = ? AND k.n = ? AND c.text = ? AND (k.origin IS NULL OR k.origin = ?)',
                       (rid, conv, *key, text, mine)).fetchone()
    if not row:  # changed since the scan
        return 0
    pos, ts, kind, opened = row
    _drop(conn, conv, key, not opened)
    h = text_hash(new)
    if _forgotten(conn, key[0], h):
        return 0
    have = conn.execute('SELECT id, n, open, (origin IS NULL OR origin IS ?) AND open <= ? FROM keys WHERE conv = ? AND cls = ? AND hash = ? '
                        'ORDER BY n', (mine, opened, conv, key[0], h)).fetchall()
    if read and any((not held or ok) and i not in made for i, _, held, ok in have):
        return 0
    took = next((i for i, _, held, ok in have if held and not ok and i not in made), None)
    if took is not None:  # its text is ours: no second record of the line, and no forget of whoever put it there takes it
        conn.execute('UPDATE chunks SET text = ?, pos = ?, ts = ?, kind = ? WHERE rowid = ?', (new, pos, ts, kind, took))
        conn.execute('DELETE FROM vecs WHERE chunk = ?', (took,))
        fts_dirty(conn)
        conn.execute('UPDATE keys SET origin = NULL, pushed = 0, vec_pushed = 0, open = ? WHERE id = ?', (opened, took))
        made.add(took)
        return 1
    used = {n for _, n, _, _ in have}
    n = next(n for n in range(len(used) + 1) if n not in used)
    conn.execute('INSERT INTO chunks(rowid, text, conv, pos, ts, kind) VALUES(?, ?, ?, ?, ?, ?)', (rid, new, conv, pos, ts, kind))
    conn.execute('INSERT INTO keys(id, conv, cls, hash, n, open) VALUES(?, ?, ?, ?, ?, ?)', (rid, conv, key[0], h, n, opened))
    made.add(rid)
    return 1


def _remask(conn, read=(), clean=()):
    """A rebuild, once every file is read: a row of ours (origin NULL or meta.machine) whose text the filter now changes holds what the
    filter hides, and no line of a transcript made it in this rebuild (what the filter makes it leaves as it is). It is a line of a chat
    whose transcript is gone (Claude Code deletes old chats, /al-cleanup after a handoff), one that an older or shorter copy of the
    transcript lacks or that a first read of a file did not tie to its record, an old parse, or our line moved by whoever can write an open
    share. Its old key goes as `_drop` takes it (as ours when never read from an open share, else as one read there), and the masked text
    stays at its place as a record of ours with a new key, as held as the row was (keys.open), unless it is forgotten or a transcript of
    the chat read in this rebuild (`read`: its convs) gave it already: the chat stays in memory, the secret goes. A row of the text never
    read from an open share counts for that whoever wrote it (a sealed one of another computer is its record of the same line, and `_ours`
    keeps it so), and a row of ours never more held than this one, but not one this pass made or took. Any other row of the text is held:
    whoever can write an open share could have put the masked text under our conv, and a forget of their own would take it then. So the
    first such row this pass has not made or taken becomes the record instead, as `_ours` takes one (origin NULL, our place, time, kind
    and hold, its vectors gone): where another computer's record of a line of a chat we share came first, its key is the one ours would
    get, and no second record of the line stays here or goes out. In a chat whose transcript is gone no row counts: every row of ours
    stays, as the held row it takes or under the first free occurrence of its text. A lesson of ours goes the same way (its save filtered
    it with the filter of that day): same rowid and pos, so the owner's order of rules still finds it, and a held one stays held. A row of
    another computer is never forgotten, which would take that computer's own record: it is masked in place, as sweep_imports did once
    (its key, and so its forget, stay; its vectors go, made of the raw text). It never goes out from here, but it may be a copy of our old
    line planted in that computer's open folder, or one taken in before the fix, and recall shows it. The scan runs before the write lock
    is taken. `clean`: the rows this rebuild just redacted, not redacted again (on a big index that doubled the run past the mod's 600 s).
    The number of records added."""
    mine = meta(conn, 'machine')
    todo = []
    rows = conn.execute('SELECT k.id, k.conv, k.cls, k.hash, k.n, c.text, k.origin IS NULL OR k.origin IS ? FROM keys k '
                        'JOIN chunks c ON c.rowid = k.id ORDER BY k.id', (mine,))
    for rid, conv, cls, h, n, text, own in rows:  # one at a time: the texts of the whole index need not be held at once
        if rid in clean:
            continue
        new = redact(text)
        if new != text:
            todo.append((rid, conv, (cls, h, n), text, new, own))
    if not todo:
        return 0
    added, made = 0, set()
    conn.execute('BEGIN IMMEDIATE')
    try:
        for rid, conv, key, text, new, own in todo:
            if own:
                added += _mask_own(conn, rid, conv, key, text, new, mine, made, conv in read)
            else:
                _mask(conn, rid, text, new, mine)
        conn.commit()
    except BaseException:
        conn.rollback()
        raise
    return added


def set_report(conn, conv, rid):
    """`rid` is the report of subagent `conv`; any other report of it becomes a sub."""
    for (other,) in conn.execute("SELECT k.id FROM keys k JOIN chunks c ON c.rowid = k.id WHERE k.conv = ? AND k.cls = 'sub' AND c.kind = 'report'", (conv,)).fetchall():
        if other != rid:
            conn.execute("UPDATE chunks SET kind = 'sub' WHERE rowid = ?", (other,))
    conn.execute("UPDATE chunks SET kind = 'report' WHERE rowid = ? AND kind != 'report'", (rid,))


TAIL_BYTES = 4096


def _tail_hash(path, offset):
    with open(lp(path), 'rb') as f:
        f.seek(max(0, offset - TAIL_BYTES))
        return hashlib.sha1(f.read(min(offset, TAIL_BYTES))).hexdigest()


def _keep_tail(conn, path, offset, mtime):
    conn.execute('INSERT OR REPLACE INTO file_tails VALUES(?, ?, ?, ?)', (path, offset, _tail_hash(path, offset), mtime))


def _file(conn, path, conv, parent, rebuild, home, clean=None):
    """Index the new lines of one transcript in one transaction. Rows added, or None if there is nothing to read.
    Text that once got into the index never leaves it this way: a rewritten file (shorter, or other bytes before the read mark) and a
    rebuild are read again from the start and only the records the index lacks are added."""
    # an unchanged file is told without the write lock: a search must not wait on every transcript while a sync or an embed writes
    old = conn.execute('SELECT f.size, t.mtime FROM files f LEFT JOIN file_tails t ON t.path = f.path AND t.offset = f.offset WHERE f.path = ?',
                       (path,)).fetchone()
    if old and not rebuild:
        st = os.stat(path)
        if (st.st_size, st.st_mtime_ns) == old:
            return None
    conn.execute('BEGIN IMMEDIATE')  # the write lock comes before the offset is read, so overlapping updates cannot both insert the same lines
    try:
        st = os.stat(path)
        size, mtime = st.st_size, st.st_mtime_ns
        old = conn.execute('SELECT f.size, f.offset, t.tail FROM files f LEFT JOIN file_tails t ON t.path = f.path AND t.offset = f.offset '
                           'WHERE f.path = ?', (path,)).fetchone()
        # a mark with no hash of its own (tail NULL) is trusted as it was, and gets its hash below
        rewritten = bool(old) and (size < old[0] or old[2] is not None and _tail_hash(path, old[1]) != old[2])
        if old and size == old[0] and not rewritten and not rebuild:
            _keep_tail(conn, path, old[1], mtime)
            conn.commit()
            return None
        whole = rebuild or not old or rewritten
        recs, off = read_records(path, 0 if whole else old[1])
        rids = set()
        added = _records(conn, conv, recs, whole, old[1] if rebuild and old and not rewritten else None, rids)
        conn.executemany('INSERT OR IGNORE INTO conv_projects VALUES(?, ?)', {(conv, project_key(r['cwd'], home)) for r in recs if r['cwd']})
        ts = [r['ts'] for r in recs if r['ts']]
        if recs:
            conn.execute('INSERT INTO convs VALUES(?, ?, ?, ?) ON CONFLICT(conv) DO UPDATE SET '
                         'first_ts = min(first_ts, excluded.first_ts), last_ts = max(last_ts, excluded.last_ts)',
                         (conv, parent, min(ts, default=''), max(ts, default='')))
        conn.execute('INSERT OR REPLACE INTO files VALUES(?, ?, ?)', (path, size, off))
        _keep_tail(conn, path, off, mtime)
        conn.commit()
        if clean is not None:  # after the commit: a file rolled back keeps its old texts
            clean.update(rids)
        return added
    except BaseException:  # no half-written file is ever left in an open transaction
        conn.rollback()
        raise


def _error(path, e):
    return {'path': path, 'error': '%s: %s' % (type(e).__name__, e)}


def parent_of(folder):
    """The session a transcript in `folder` (the part below projects) belongs to: a subagent file lies under
    <session id>\\subagents\\ (nested workflow agents deeper). A main transcript has none: ''."""
    rel = folder.split(os.sep)
    return rel[rel.index('subagents') - 1] if 'subagents' in rel else ''


def update(conn, projects, rebuild=False, home=None):
    """Index what is new in the transcripts under `projects`; with `rebuild`, re-read every file found there from the start.
    Project keys are made against `home` (this computer's home folder by default).
    A missing or unreadable `projects` raises. Files that could not be read are listed in the result's 'errors' and retried next time."""
    t0, files, rows, errors, read, clean = time.perf_counter(), 0, 0, [], set(), set()
    top = lp(projects)

    def walk_error(e):
        if e.filename == top:
            raise e
        errors.append(_error(e.filename, e))

    for dp, _, names in os.walk(top, onerror=walk_error):
        parent = parent_of(dp[len(top):])
        for n in names:
            if n.endswith('.jsonl'):
                path, conv = os.path.join(dp, n), n[:-len('.jsonl')]
                try:
                    added = _file(conn, path, conv, parent, rebuild, home, clean)
                except FileNotFoundError:  # vanished between the walk and the open
                    continue
                except Exception as e:
                    errors.append(_error(path, e))
                    continue
                if added is not None:
                    files, rows = files + 1, rows + added
                    read.add(conv)
    if rebuild:  # what the filter now hides in a row no line made in this rebuild, a chat whose transcript is gone among them
        rows += _remask(conn, read, clean)
    conn.execute("INSERT OR REPLACE INTO meta VALUES('last_update', ?)", (datetime.datetime.now(datetime.timezone.utc).strftime('%Y-%m-%dT%H:%M:%SZ'),))
    return {'files': files, 'rows': rows, 'convs': conn.execute('SELECT count(*) FROM convs').fetchone()[0],
            'seconds': time.perf_counter() - t0, 'errors': errors}


def update_session(conn, projects, session_id, wait=2, home=None):
    """Index what is new in one chat only: its main transcript and its subagents' (nested workflow agents too), not a walk of every
    project. The mod runs it after each turn (roadmap 25). The write lock is waited for `wait` seconds at most: an index that a sync,
    the job or a move holds is {'busy': True}, and the next turn takes up the lines left, since the offset only moves on a commit.
    No last_update: one chat is not the whole folder, /al-health must not show it as fresh."""
    t0, files, rows, errors = time.perf_counter(), 0, 0, []
    main, subs = find_session(lp(projects), session_id)  # update's spelling (\\?\ on Windows): the files row is keyed by the path
    # a subagent lies under <session id>\subagents\: its parent is the session, as in update
    todo = ([(main, session_id, '')] if main else []) + [(p, os.path.basename(p)[:-len('.jsonl')], session_id) for p in subs]
    conn.execute('PRAGMA busy_timeout = %d' % int(wait * 1000))
    for path, conv, parent in todo:
        try:
            added = _file(conn, path, conv, parent, False, home)
        except FileNotFoundError:
            continue
        except db_errors() as e:
            if 'locked' in str(e) or 'busy' in str(e):
                return {'files': files, 'rows': rows, 'seconds': time.perf_counter() - t0, 'errors': errors, 'busy': True}
            errors.append(_error(path, e))
            continue
        except Exception as e:
            errors.append(_error(path, e))
            continue
        if added is not None:
            files, rows = files + 1, rows + added
    return {'files': files, 'rows': rows, 'seconds': time.perf_counter() - t0, 'errors': errors, 'busy': False}


def status(conn):
    from vectors import vector_status  # vectors imports memdb
    db = conn.execute('PRAGMA database_list').fetchone()[2]
    last = conn.execute("SELECT value FROM meta WHERE key = 'last_update'").fetchone()
    return {'db': db, 'convs': conn.execute('SELECT count(*) FROM convs').fetchone()[0],
            'rows': conn.execute('SELECT count(*) FROM chunks').fetchone()[0],
            'last_update': last[0] if last else None, 'size_mb': round(os.path.getsize(db) / 2 ** 20, 2),
            'vectors': vector_status(conn)}


def source(conn, open_, origin):
    """Where a record came from, for a hit: {'origin': the computer that sent it, None for ours (no origin, or our own name read back from
    our folder), 'open': True when it came from an open share, where anyone who can write there could have put it}. A record read back
    from our own open folder could be planted there just the same: it is named as of this computer, and open."""
    mine = meta(conn, 'machine')
    if origin is None or origin == mine:
        return {'origin': mine, 'open': True} if open_ and mine else {'origin': None, 'open': False}
    return {'origin': origin, 'open': bool(open_)}


def word_hits(conn, query, project=None, n=50, kinds=None):
    """At most `n` hits containing all the words of the query, else any of them; best first, repeats still in. `project`: None (every
    project) or a list of project keys. `kinds`: only records of these kinds, chosen before the `n` best."""
    terms = ['"%s"' % w for w in re.findall(r'\w+', query)]
    rows = []
    for q in ((' '.join(terms), ' OR '.join(terms)) if terms else ()):
        rows = conn.execute(_SEARCH, {'q': q, 'p': json.dumps(project), 'n': n, 'k': json.dumps(kinds)}).fetchall()
        if rows:
            break
    return [{'conv': conv, 'parent': parent or '', 'ts': ts, 'kind': kind, 'pos': pos, 'snippet': snippet, 'id': rowid, **source(conn, o, origin)}
            for conv, pos, ts, kind, snippet, parent, rowid, o, origin in rows]


def cut(hits, budget, limit=None):
    """The leading hits that fit in `budget` snippet characters and `limit` hits. A hit that repeats an earlier one is dropped and counts
    for nothing: Claude Code copies the history of a resumed session into the new transcript, so one message sits under two convs."""
    out, seen, used = [], set(), 0
    for h in hits:
        key = (h['kind'], h['ts'], h['snippet'])
        if key in seen:
            continue
        used += len(h['snippet'])
        if used > budget or len(out) == limit:
            break
        seen.add(key)
        out.append(h)
    return out


def expand(conn, conv, pos, radius=6, budget=7000, project=None):
    """The records around `pos` (±radius), in order; when over budget the ones farthest from `pos` are dropped first. `project` as in search:
    a conversation outside those project keys gives nothing (None: every project). A record is cut at 1500 characters, the ones at `pos` only
    at the budget: the words that were found may stand at the end. A cut shows …. A lesson is cut at 1500 there too: the owner's dialog
    shows him no more of it (SHOWN_CHARS of lessons.ts)."""
    if not conn.execute('SELECT 1 FROM (SELECT :c AS conv) WHERE ' + IN_PROJECT, {'c': conv, 'p': json.dumps(project)}).fetchone():
        return []
    rows = conn.execute('SELECT c.pos, c.ts, c.kind, substr(c.text, 1, CASE WHEN c.pos = ? THEN ? ELSE 1501 END), k.open, k.hash, k.origin '
                        'FROM keys k JOIN chunks c ON c.rowid = k.id WHERE k.conv = ? ORDER BY c.pos, c.rowid', (pos, max(budget, 1500) + 1, conv)).fetchall()
    hit = [i for i, r in enumerate(rows) if r[0] == pos]
    if not hit:
        return []
    lo, hi = hit[0], hit[-1]
    keep, used = {}, 0
    for i in sorted(range(max(0, lo - radius), min(len(rows), hi + radius + 1)), key=lambda i: max(lo - i, i - hi, 0)):
        text, size = rows[i][3], 1500
        if lo <= i <= hi and rows[i][2] != 'lesson':  # the other records of the same message keep their share
            size = max(size, budget - used - sum(min(len(r[3]), 1500) for r in rows[i + 1:hi + 1]))
        text = text if len(text) <= size else text[:size - 1] + '…'
        used += len(text)
        if used > budget:
            break
        keep[i] = text
    # open, hash: for the mod to hide a held lesson; origin: the computer the record came from (None for ours), which the mod shows beside it
    return [dict(zip(('pos', 'ts', 'kind', 'text', 'open', 'hash'), rows[i][:6]), text=keep[i], open=bool(rows[i][4]), origin=source(conn, rows[i][4], rows[i][6])['origin'])
            for i in sorted(keep)]


# How the messages the mod sends as the owner's begin, as LIKE patterns: the mark of `batchText` (bg.ts), and its three texts of 0.14
SENT_BY_MOD = ('[al-bg] %', 'Background process "%" finished: exit code %', 'Фоновый процесс «%» закончился: код %', 'Фоновий процес «%» завершився: код %')


def owner_count(conn, since, until=None, machine=None, convs=None):
    """Counts this computer's owner messages only, because the cost it is divided by comes from this computer's transcripts. origin is NULL for our own rows, or our name when a peer sent them back.
    `convs`: only these chats, the ones whose cost is counted; the index keeps the messages of a chat deleted from the disk.
    One time and text is one message: a resumed or forked chat holds a copy of the old lines."""
    return conn.execute("SELECT count(DISTINCT chunks.ts || k.hash) FROM chunks JOIN keys k ON k.id = chunks.rowid WHERE chunks.kind = 'owner' AND chunks.ts >= ? "
                        "AND (? IS NULL OR chunks.ts < ?) AND (k.origin IS NULL OR k.origin = ?) "
                        "AND (? IS NULL OR chunks.conv IN (SELECT value FROM json_each(?)))" + " AND chunks.text NOT LIKE ?" * len(SENT_BY_MOD),
                        (since, until, until, machine, convs is not None or None, json.dumps(sorted(convs or ())), *SENT_BY_MOD)).fetchone()[0]
