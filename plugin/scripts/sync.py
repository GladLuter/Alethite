"""Shared memory of the owner's computers through one folder (a network share), stage 2 design §5. Every computer writes only into its
own subfolder, in batches that never change once they have their name; the others only read them. No database file is ever shared:
SQLite locks do not hold on network file systems, and two writers would break the file. A computer that has to publish everything again
(in another format, or without a text of it that was forgotten) starts a new generation of its folder, gen-NNNN/; the others read it from
its first batch."""
import base64
import collections
import contextlib
import datetime
import gzip
import hashlib
import json
import os
import re
import shutil
import socket
import stat
import struct
import time

import crypto
import handoff
import memdb
from texts import t
from transcripts import project_key
from vectors import DIMS, MODEL, OLLAMA, local_open

FORMAT = 1
BATCH_FILE = 32 * 2 ** 20  # the largest batch file read; a real one is a few MiB
FACT_BYTES, FACTS_MAX, MEMORY_FILE = 2 ** 20, 1000, 16 * 2 ** 20  # the most read of one fact, facts of a project, a sealed memory file
INDEX_LINES, INDEX_BYTES = 200, 25_000  # what Claude Code loads of MEMORY.md: a pointer past that is never read
BATCH_BYTES = 8 * 2 ** 20  # of lines in one batch, about; the first push of a whole history is a few dozen batches
OPEN_TRIES = 8  # generations below ours a join reads one batch of to prove one (`own_unread_below`)
# the one spelling of a number, `%04d`: gen-00001 or a Unicode digit cannot alias another folder; not gen-0000, generation 0 is the folder itself
_GEN = re.compile(r'gen-(?!0000)([0-9]{4}|[1-9][0-9]{4,8})')
_BAD_NAME = re.compile(r'[\\/:*?"<>|\x00-\x1f]|^\.{1,2}$|[. ]$')
# a generation of a computer's folder: n 0 is the folder itself (plain, as before stage 5), else its gen-NNNN subfolder; `path` holds the batches
# `created` is that of its label: a folder made anew has the same numbers again, and only this tells its generation from the one read before
Gen = collections.namedtuple('Gen', 'n path cipher fingerprint created', defaults=(None,))


def machine_name():
    return os.environ.get('COMPUTERNAME') or socket.gethostname().split('.')[0]


def _now():
    return datetime.datetime.now(datetime.timezone.utc).strftime('%Y-%m-%dT%H:%M:%SZ')


def _dumps(o):
    return json.dumps(o, ensure_ascii=False, separators=(',', ':'))


def _real(path, want_dir):
    """Whether `path` is a plain folder (`want_dir`) or file and no link: the share is untrusted, and a symlink or a junction (reparse point,
    Windows only) would lead our reads and writes out of it. A path that is not there raises FileNotFoundError."""
    st = os.lstat(path)
    if getattr(st, 'st_file_attributes', 0) & stat.FILE_ATTRIBUTE_REPARSE_POINT or stat.S_ISLNK(st.st_mode):
        return False
    return stat.S_ISDIR(st.st_mode) if want_dir else stat.S_ISREG(st.st_mode)


def _away(e, path):
    """Whether the FileNotFoundError `e` at `path` tells of a share that is away and not of a path that is not there: Windows gives that class
    to a lost network path or name too (53, 67), and all under a lost drive letter is not found, the folder above as well."""
    return getattr(e, 'winerror', None) in (53, 67) or not os.path.isdir(os.path.dirname(path))


def _batches(folder, ext=crypto.EXT[None]):
    """{number: file name} of the finished batches in `folder` (`ext` is that of the cipher); a .tmp is a batch cut short and is no batch."""
    try:
        names = os.listdir(folder)
    except FileNotFoundError as e:
        if _away(e, folder):
            raise
        return {}
    pat = re.compile(r'batch-([0-9]{8})' + re.escape(ext))
    return {int(m.group(1)): n for n in names for m in [pat.fullmatch(n)] if m}


# ---- generations: a computer publishes everything again in a new format by starting a new one, which the others read from batch 1

def _gens(machine_dir):
    """{number: path} of the gen-NNNN folders of a computer, with a readable label or not."""
    try:
        names = os.listdir(machine_dir)
    except FileNotFoundError as e:
        if _away(e, machine_dir):
            raise
        return {}
    return {int(m.group(1)): os.path.join(machine_dir, n) for n in names for m in [_GEN.fullmatch(n)] if m}


def _label(path, n):
    """The generation in folder `path` numbered `n`, None unless its label is a readable one. The share is untrusted input: with no label or
    anything off in it the folder is ignored whole, and an older generation is the current one. Any other OSError is a share that hiccups,
    not a missing label, and is raised: taking it for one would send our new records into a superseded generation."""
    try:
        if not _real(path, True) or not _real(os.path.join(path, 'generation.json'), False):
            return None
        with open(os.path.join(path, 'generation.json'), encoding='utf-8') as f:
            o = json.loads(f.read(4096))
        cipher, fp = o['cipher'], o['fingerprint']
        ok = (o['format'] == FORMAT and o['gen'] == n and cipher in (None, *crypto.CIPHERS)
              and (cipher is None and fp is None or isinstance(fp, str) and re.fullmatch(r'[0-9a-f]{16}', fp)))
    except (FileNotFoundError, NotADirectoryError, ValueError, KeyError, TypeError, RecursionError) as e:
        if isinstance(e, FileNotFoundError) and _away(e, path):
            raise
        return None
    return Gen(n, path, cipher, fp, str(o['created']) if o.get('created') else None) if ok else None


def _above(machine_dir, gen):
    """What `generation` passed over above `gen`, (path, whether of a later version of the mod), or None: a gen-NNNN whose label has a higher
    format, or one that holds batches under no label we can read (a power cut). Neither is nothing: no older generation is read in its place,
    and none of ours starts over it. One with no label and no batch is a start cut short."""
    for n, path in sorted(_gens(machine_dir).items()):
        if n > gen.n:
            with contextlib.suppress(FileNotFoundError, ValueError, KeyError, TypeError, RecursionError):
                o = json.loads(_read(os.path.join(path, 'generation.json'), 4096))
                if o['gen'] == n and isinstance(o['format'], int) and o['format'] > FORMAT:
                    return path, True
            if any(_batches(path, ext) for ext in crypto.EXT.values()):
                return path, False
    return None


def generation(machine_dir):
    """The current generation of a computer's folder: the highest gen-NNNN with a readable label, else generation 0, the folder itself."""
    for n, path in sorted(_gens(machine_dir).items(), reverse=True):
        gen = _label(path, n)
        if gen:
            return gen
    return Gen(0, machine_dir, None, None)


def old_generations(machine_dir):
    """Paths of what in a computer's folder is not of its current generation, which nothing reads any more, for a cleanup once the new one
    is all out: the batches and memory of generation 0 that lie in the folder itself, and the folders of the generations before the current one."""
    cur = generation(machine_dir).n
    if not cur:
        return []  # generation 0 is the current one: nothing is old
    return ([os.path.join(machine_dir, n) for n in _zero(machine_dir)]
            + [p for n, p in sorted(_gens(machine_dir).items()) if n < cur])


def _zero(machine_dir):
    """The names of what generation 0 put into the folder itself."""
    return [n for n in sorted(os.listdir(machine_dir)) if n.startswith('batch-') or n == 'memory']


def delete(path):
    """A file, a folder or a link out of the share: a link goes by itself, never what it points to (the share is not to be trusted). A
    junction is told by its reparse point bit (Windows only), a symlink by lstat: nothing here needs Python above 3.8."""
    st = os.lstat(path)
    if stat.S_ISDIR(st.st_mode) and not getattr(st, 'st_file_attributes', 0) & stat.FILE_ATTRIBUTE_REPARSE_POINT:
        shutil.rmtree(path)
    else:
        os.remove(path)


def _restart(conn, machine, n):
    """Inside the caller's transaction: we are at generation `n` of our folder from its first batch, and everything of ours goes out again
    into it (records, vectors, and every forget, which the new readers never saw). A restart for a forgotten text of ours (meta.restart_share
    '1') leaves 'old': `sync` deletes the older generations once this one is all out. A forget of a text this index only read in the history of
    our own open folder (meta.history_forgets) goes as a `forget_open` line: anyone who can write the share could have put it there, so every
    reader takes it as from an open generation, sealed or not (only the copies that came from us), as those who read that folder took it;
    a computer that had not read it before the old generations went still gets it. An older version skips the line."""
    conn.execute("INSERT INTO peers(machine, gen) VALUES(?, ?) ON CONFLICT(machine) DO UPDATE SET gen = excluded.gen, last_batch = 0, "
                 "skipped = '[]', error = NULL, created = NULL", (machine, n))  # `_pull` takes `created` from the label
    conn.execute('UPDATE keys SET origin = NULL, pushed = 0, vec_pushed = 0 WHERE origin IS NULL OR origin = ?', (machine,))
    conn.execute('DELETE FROM outbox')  # every line in it is a forget, and each goes out once again below
    heard = memdb.history_texts(conn)
    for k in conn.execute('SELECT conv, cls, hash, n FROM forgotten').fetchall():
        if (k[1], k[2]) in heard:
            conn.execute('INSERT INTO outbox(line) VALUES(?)', (json.dumps({'type': 'forget_open', 'key': list(k)}, ensure_ascii=False),))
        else:
            memdb.forget_key(conn, *k)
    for row in conn.execute('SELECT conv, hash, at FROM dropped').fetchall():
        conn.execute('INSERT INTO outbox(line) VALUES(?)', (memdb.drop_line(*row),))
    conn.execute("DELETE FROM meta WHERE key = 'share_plain'")
    conn.execute("UPDATE meta SET value = 'old' WHERE key = 'restart_share'")


def start_generation(conn, machine_dir, machine, cipher, key):
    """Begin a new generation of our folder: the label, then in one transaction the marks of the old generation are cleared (`_restart`). The
    index is locked first: a busy one must not leave a labelled generation whose records were never sent again. A cipher goes with a key
    and no cipher with no key; anything else is the caller's error. No label goes out for a cipher whose package is missing here."""
    if bool(cipher) != bool(key) or cipher not in (None, *crypto.CIPHERS):
        raise ValueError('start_generation: a cipher of %r with %s key' % (cipher, 'a' if key else 'no'))
    if cipher:
        crypto.need(cipher)
    conn.execute('BEGIN IMMEDIATE')
    label = None  # set once this call has written one: only that is taken back on a failure
    try:
        # beyond every gen-NNNN folder there is, a readable one or not, and every number of ours the index knows: in a folder made anew or
        # restored from an older copy a reader of 0.14 takes the same number for the generation it has read; under the lock
        known = conn.execute("SELECT gen FROM peers WHERE machine = ? UNION SELECT CAST(value AS INTEGER) FROM meta WHERE key = 'own_gen'", (machine,))
        n = max([*_gens(machine_dir), *(g for g, in known)], default=0) + 1
        if n > 999999999:  # no name of a generation for any reader (`_GEN`)
            raise ValueError(t('number_taken', path=os.path.join(machine_dir, 'gen-%d' % (n - 1))))
        gen = Gen(n, os.path.join(machine_dir, 'gen-%04d' % n), cipher, crypto.fingerprint(key) if key else None, _now())
        os.makedirs(gen.path)
        path = os.path.join(gen.path, 'generation.json')
        crypto.atomic_write(path, _dumps({'format': FORMAT, 'gen': n, 'cipher': cipher, 'fingerprint': gen.fingerprint, 'created': gen.created}).encode('utf-8'))
        label = path
        _restart(conn, machine, n)
        conn.execute("INSERT OR REPLACE INTO meta VALUES('own_sealed', ?)", ('1' if cipher else '0',))
        conn.commit()
    except BaseException:
        conn.rollback()
        if label:
            with contextlib.suppress(OSError):  # without its label the folder is no generation, and the next start goes beyond it
                os.remove(label)
        raise
    return gen


def _forged(conn, machine_dir, gen, key):
    """Whether our current generation is an open one planted above a sealed one: with a key, an open generation of ours is genuine only
    until the first sealed one (the first `encrypt on` reads it). That is told by meta.own_sealed, which the index here keeps: the labels
    in the share are the attacker's to write. An index from before the mark falls back to them."""
    if gen.cipher or memdb.meta(conn, 'share_plain') == '1':
        return False
    mark = memdb.meta(conn, 'own_sealed')
    if mark is not None:  # the mark holds with no key too: a lost key must not make a planted open generation ours
        return mark == '1' and bool(gen.n or _batches(gen.path))  # a new, empty folder of ours (a moved share) is no forgery
    return any(g and g.cipher for n, p in _gens(machine_dir).items() if n < gen.n for g in [_label(p, n)])


def old_keys(conn):
    """The fingerprints of the keys the owner gave up for a new one (`encrypt on` after Yes): what is sealed under them nobody reads any more."""
    return set(json.loads(memdb.meta(conn, 'old_keys') or '[]'))


def give_up(conn, fingerprints):
    """Adds `fingerprints` to `old_keys` (`encrypt on` and `join` after Yes)."""
    conn.execute("INSERT OR REPLACE INTO meta VALUES('old_keys', ?)", (json.dumps(sorted(old_keys(conn) | set(fingerprints))),))


def unread_below(conn):
    """The names of our older generations the index here never read and cannot (another key, no package, a broken first batch, an open one; for
    generation 0 those of its entries): what is in them may be nowhere else, so only the owner deletes them, by hand."""
    return set(json.loads(memdb.meta(conn, 'own_unread_below') or '[]'))


def _note_unread(conn, names):
    if names:
        conn.execute("INSERT OR REPLACE INTO meta VALUES('own_unread_below', ?)", (json.dumps(sorted(unread_below(conn).union(names))),))


def _open_names(conn, own, gen, machine):
    """The names (`unread_below`) of our open generation `gen` when the index here has not read all of it, else none."""
    if gen.cipher or not own_unread(conn, gen, machine):
        return []
    return [os.path.basename(gen.path)] if gen.n else _zero(own)


def own_unread(conn, gen, machine):
    """Whether the index here (`conn`; None: there is none) has not read all the batches of our generation `gen`, or put them out itself."""
    row = conn.execute('SELECT gen, last_batch FROM peers WHERE machine = ?', (machine,)).fetchone() if conn else None
    return max(_batches(gen.path, crypto.EXT[gen.cipher]), default=0) > (row[1] if row and row[0] == gen.n else 0)


def own_unread_below(conn, machine_dir, gen, machine, key):
    """Whether our folder holds, below its current generation `gen`, a sealed one under `key` that the index here (`conn`; None: there is
    none) has not read all of. A label is anyone's to write, the fingerprint of a key too: such a generation counts only once its first
    batch opens with `key` as one of ours there (`_opened`), which nobody without the key can make. From both ends in turn (oldest, newest,
    next oldest...), so planted labels on one side do not hide it, and at most OPEN_TRIES
    batches read (up to BATCH_FILE each): labels anyone can write must not hold a join long, and past them nothing is proven, which only
    leaves the question of `join` as it was."""
    fingerprint = crypto.fingerprint(key)
    tries = 0
    below = sorted((n, p) for n, p in _gens(machine_dir).items() if n < gen.n)
    for n, p in [x for pair in zip(below, below[::-1]) for x in pair][:len(below)]:
        g = _label(p, n)
        if not (g and g.fingerprint == fingerprint and own_unread(conn, g, machine)):
            continue
        if tries == OPEN_TRIES:
            return False
        tries += 1
        if _opened(g, machine, key):
            return True
    return False


def _opened(gen, machine, key):
    """Whether the first batch in sealed generation `gen` of `machine` opens with `key` as it is read in `_pull`: under the place it is in
    (the aad and the header). None there, or one that does not open, proves nothing; a share that hiccups is raised, no verdict. Batch 0
    is not one: `_pull` reads from 1, and a file of that name anyone can add would hide batch 1 from this."""
    names = {n: name for n, name in _batches(gen.path, crypto.EXT[gen.cipher]).items() if n >= 1}
    if not names:
        return False
    n = min(names)
    try:
        _lines(_read(os.path.join(gen.path, names[n]), BATCH_FILE), machine, gen, n, key)
    except Exception as e:
        if _passing(e):
            raise
        return False
    return True


def _own_generation(conn, own, machine, cipher, key, pull):
    """The generation of our folder we write into: the current one when it is of our (cipher, key) and holds no forgotten text of ours
    (meta.restart_share), else a new one. `sync` calls this only with a key.
    A sealed generation we leave is first all in the index here (a fresh index holds of our records only what it has read back, and the new
    generation sends everything of ours again): one we can read is taken in with `pull(gen)`. None: that is not all read yet (a broken
    batch, the time cap); nothing starts and nothing is written. One we cannot read (another key, no package) and have not all read is
    `own_share_unread`, unless its key is one the owner gave up for a new one (`old_keys`): then the new generation starts over it unread. An
    open one of ours is never read (`_refusal`): the new generation starts at once and holds what the index here has."""
    gen = generation(own)
    above = _above(own, gen)
    if above:
        raise ValueError(t('own_newer' if above[1] else 'own_label_broken', path=above[0]))
    if _forged(conn, own, gen, key):
        raise ValueError(t('own_plain_forged', machine=machine, path=gen.path))
    row = conn.execute('SELECT gen, last_batch, created FROM peers WHERE machine = ?', (machine,)).fetchone()
    top = max(_batches(gen.path, crypto.EXT[gen.cipher]), default=0)
    if row and (row[0] > gen.n or row[0] == gen.n and (row[1] > top or row[2] not in (None, gen.created))):
        # our mark is ahead of the folder, or of another one: it was made anew, or restored from an older copy. What is marked out is not all
        # there, and the others may have read past its end: everything goes again into a new generation, once what is there is read. The number
        # is kept, as that read moves our mark back to `gen`
        conn.execute("INSERT OR REPLACE INTO meta VALUES('own_gen', ?), ('restart_share', '1')", (str(row[0]),))
    below = []
    if gen.fingerprint == crypto.fingerprint(key) and (not row or row[0] < gen.n):
        # a new index, or one whose mark is in an older generation: `gen` may never have been all out, and then only an older one is whole.
        # Those are read first, the oldest first; the mark of our folder stays in the one that is not all read, and the next sync goes on there
        older = [g for n, p in sorted(_gens(own).items()) if (row[0] if row else 1) <= n < gen.n for g in [_label(p, n)]
                 if g and g.cipher and g.fingerprint not in old_keys(conn) and own_unread(conn, g, machine)]
        below = [g for g in older[-OPEN_TRIES:] if g.fingerprint == gen.fingerprint and _opened(g, machine, key)]
        closed = [os.path.basename(g.path) for g in older if g not in below]
        if not row:  # a new index: an open one below was never read either (else it was noted when the sealed one started over it)
            closed += [name for n, p in [(0, own), *_gens(own).items()] if n < gen.n
                       for g in [_label(p, n) if n else Gen(0, own, None, None)] if g for name in _open_names(conn, own, g, machine)]
        _note_unread(conn, closed)
        for g in below:
            pull(g)
            if own_unread(conn, g, machine):
                return None
        if below:
            pull(gen)  # before the reset: a forget there finds its text, read from an older one, marked as sent, so the older ones are to go
            if own_unread(conn, gen, machine):  # nothing tells the next sync what was read from the older ones: all goes out anew, once this is read
                conn.execute("INSERT OR REPLACE INTO meta VALUES('restart_share', '1')")
                return None
    if (gen.cipher, gen.fingerprint) == (cipher, crypto.fingerprint(key)):
        if row and row[0] < gen.n or not row and below:  # what is marked out is not in this generation (also a start killed after its label, before its reset)
            conn.execute('BEGIN IMMEDIATE')
            with conn:
                _restart(conn, machine, gen.n)
        if memdb.meta(conn, 'restart_share') != '1':
            conn.execute("INSERT OR REPLACE INTO meta VALUES('own_sealed', '1')")  # an index from before the mark learns it here
            return gen
    unreadable = _refusal(gen, key, machine)
    if not unreadable:
        pull(gen)
    elif not gen.cipher:  # our own open history is never read either: the new generation holds what the index here has
        _note_unread(conn, _open_names(conn, own, gen, machine))  # a new index did not write it: it may be the only copy
        return start_generation(conn, own, machine, cipher, key)
    elif gen.fingerprint in old_keys(conn):  # a key the owner gave up for a new one (`encrypt on` or `join`): nobody reads it any more
        return start_generation(conn, own, machine, cipher, key)
    if own_unread(conn, gen, machine):
        if unreadable:
            raise ValueError(t('own_share_unread', machine=machine, path=gen.path))
        return None
    return start_generation(conn, own, machine, cipher, key)


def ollama_digest(model, url=OLLAMA, timeout=5):
    """The digest Ollama gives the model, for the batch header and the warning when two computers run different builds; None if unknown."""
    try:
        with local_open(url + '/api/tags', timeout) as r:
            models = json.load(r).get('models') or []
    except (OSError, ValueError):
        return None
    return next((m.get('digest') for m in models if m.get('name') in (model, model + ':latest') or m.get('model') in (model, model + ':latest')), None)


# ---- push: what this computer's transcripts added since its last batch

# of a record of ours: a vector that is not out yet (of the right length; the empty one of a record that failed to embed is none)
_VEC_OUT = 'k.vec_pushed = 0 AND EXISTS (SELECT 1 FROM vecs v WHERE v.chunk = k.id AND length(v.vec) = ?)'


def pending(conn):
    """Whether something of ours is not out yet: a forget, a record, or a vector."""
    return bool(conn.execute('SELECT EXISTS(SELECT 1 FROM outbox) OR EXISTS(SELECT 1 FROM keys k WHERE k.origin IS NULL AND (k.pushed = 0 OR '
                             + _VEC_OUT + '))', (4 * DIMS,)).fetchone()[0])


def _collect(conn):
    """The lines of our next batch, by plain reads: forgets, then conversations, records and vectors of ours that are not out yet, about
    BATCH_BYTES of them, and what to mark once the file is written: (id, hash) of the records, (id, hash) of the vectors, outbox seqs. The
    vectors of the records of this batch may come with it."""
    lines, size, seqs, ids = [], 0, [], []
    masked = set(conn.execute('SELECT cls, hash FROM masked'))
    for seq, line in conn.execute('SELECT seq, line FROM outbox ORDER BY seq').fetchall():
        if size > BATCH_BYTES:
            break
        o = json.loads(line)
        # told by the text at the send, not kept in the line: `_restart` writes the lines anew, and a forget of the owner since then ends the mark
        if o['type'] == 'forget' and tuple(o['key'][1:3]) in masked:
            line = _dumps({**o, 'masked': 1})  # 0.14 reads only `key`
        lines.append(line)
        seqs.append(seq)
        size += len(line)
    chunks, convs = [], {}
    cur = conn.execute('SELECT k.id, k.conv, k.cls, k.hash, k.n, c.pos, c.ts, c.kind, c.text, k.open FROM keys k CROSS JOIN chunks c ON c.rowid = k.id '
                       'WHERE k.origin IS NULL AND k.pushed = 0 ORDER BY k.id')
    while size <= BATCH_BYTES:
        rows = cur.fetchmany(500)
        if not rows:
            break
        for rid, conv, cls, h, n, pos, ts, kind, text, opened in rows:
            # `open`: read from an open generation, not accepted yet; inside a sealed generation only key holders write, so the mark is trusted there
            line = _dumps({'type': 'chunk', 'key': [conv, cls, h, n], 'pos': pos, 'ts': ts, 'kind': kind, 'text': text, **({'open': 1} if opened else {})})
            chunks.append(line)
            ids.append((rid, h))
            convs[conv] = None
            size += len(line)
            if size > BATCH_BYTES:
                break
    cur.close()
    for conv in convs:
        row = conn.execute('SELECT parent, first_ts, last_ts FROM convs WHERE conv = ?', (conv,)).fetchone()
        if row:
            lines.append(_dumps({'type': 'conv', 'conv': conv, 'parent': row[0], 'first_ts': row[1], 'last_ts': row[2]}))
        lines += [_dumps({'type': 'project', 'conv': conv, 'project': p}) for (p,) in conn.execute('SELECT project FROM conv_projects WHERE conv = ?', (conv,))]
    lines += chunks
    vec_ids, going = [], dict(ids)
    cur = conn.execute('SELECT k.id, k.conv, k.cls, k.hash, k.n, k.pushed FROM keys k WHERE k.origin IS NULL AND ' + _VEC_OUT
                       + ' ORDER BY k.id', (4 * DIMS,))
    for rid, conv, cls, h, n, pushed in cur.fetchall():
        if size > BATCH_BYTES:
            break
        if not (pushed or rid in going) or going.get(rid, h) != h:  # a record rebuilt since its chunk was read: its vector waits too
            continue
        for part, vec in conn.execute('SELECT part, vec FROM vecs WHERE chunk = ? AND length(vec) = ? ORDER BY part', (rid, 4 * DIMS)):
            line = _dumps({'type': 'vec', 'key': [conv, cls, h, n], 'part': part, 'vec': base64.b64encode(vec).decode('ascii')})
            lines.append(line)
            size += len(line)
        vec_ids.append((rid, h))
    return lines, ids, vec_ids, seqs


def _aad(machine, gen, n):
    """What ties a sealed batch to its place: a copy under another name, generation or computer does not open."""
    return '%s/%d/batch-%08d' % (machine, gen.n, n)


def _write(gen, n, lines, machine, key):
    """Batch `n` of generation `gen` as a whole or not at all: written to a .tmp beside it (a cut leaves only that, and the next run writes
    it anew), then renamed. A finished batch is never overwritten."""
    final = os.path.join(gen.path, 'batch-%08d%s' % (n, crypto.EXT[gen.cipher]))
    tmp = final + '.tmp'
    with contextlib.suppress(FileNotFoundError):  # a planted name must not be written through: 'xb' below refuses whatever is left
        os.remove(tmp)
    data = crypto.seal(lines, gen.cipher, key, _aad(machine, gen, n))  # we write only into a sealed generation (`_own_generation`)
    with open(tmp, 'xb') as raw:
        raw.write(data)
        raw.flush()
        os.fsync(raw.fileno())
    if os.path.exists(final):  # os.rename replaces a file on POSIX; on Windows it refuses by itself
        raise FileExistsError(final)
    os.rename(tmp, final)


def _push(conn, gen, machine, key, digest, deadline, now, report):
    # the caller holds the sync lock, which keeps a second sync of this computer from taking the same batch number; the share is written
    # with no database lock held, and the write lock is taken only to mark what went out
    while now() < deadline:
        lines, ids, vec_ids, seqs = _collect(conn)
        if not lines:
            return
        names = _batches(gen.path, crypto.EXT[gen.cipher])
        n = max(names, default=0) + 1
        if n > 99999999:  # nine digits: no reader takes it for a batch, and its records would count as sent
            report['errors'].append({'where': 'sync', 'error': t('number_taken', path=os.path.join(gen.path, names[n - 1]))})
            return
        model = memdb.meta(conn, 'embed_model')
        header = {'type': 'header', 'format': FORMAT, 'machine': machine, 'gen': gen.n, 'batch': n, 'model': model, 'dims': DIMS,
                  'digest': digest(model) if vec_ids and model else None, 'created': _now()}
        _write(gen, n, [_dumps(header)] + lines, machine, key)
        conn.execute('BEGIN IMMEDIATE')
        try:
            # a record rebuilt since the collect (same id, other hash) was not what we sent: it stays unmarked and goes out again. Its text
            # of before, or one forgotten since the collect, is in the batch now, and that forget did not know it: out with a new generation
            if conn.executemany('UPDATE keys SET pushed = 1 WHERE id = ? AND hash = ?', ids).rowcount < len(ids):
                conn.execute("INSERT OR REPLACE INTO meta VALUES('restart_share', '1')")
            conn.executemany('UPDATE keys SET vec_pushed = 1 WHERE id = ? AND hash = ?', vec_ids)
            conn.executemany('DELETE FROM outbox WHERE seq = ?', [(s,) for s in seqs])
            # our mark moves on only from the batch before: when our own folder stopped at a broken batch, the batches after it
            # must still be read once it is skipped
            conn.execute('INSERT INTO peers(machine, last_batch, gen) VALUES(?, ?, ?) ON CONFLICT(machine) DO UPDATE SET last_batch = excluded.last_batch '
                         'WHERE last_batch = excluded.last_batch - 1', (machine, n, gen.n))
            conn.commit()  # if this fails the batch is out and its records go out again next time: a repeat changes nothing anywhere
        except BaseException:
            conn.rollback()
            raise
        report['pushed'] += len(ids)
        report['vectors']['pushed'] += len(vec_ids)
        report['batches']['pushed'] += 1


# ---- pull: what the other computers pushed, and our own batches when the index here is new

def _sound(vec):
    """A vector as vectors.pack makes it: finite numbers of unit length, or all zeros. Another one (inf, NaN, 1e30) from a share would put
    its record first in every vector search."""
    n = sum(x * x for x in struct.unpack('<%df' % DIMS, vec))  # inf or NaN anywhere makes it inf or NaN, which neither test below passes
    return n == 0 or abs(n - 1) < 1e-3


class _Newer(Exception):
    """A batch of a later format: its unknown lines would be passed over and the batch never read again, so it waits for an update here."""


def _lines(data, peer, gen, n, key):
    """The lines and the header of batch `n` (its bytes `data`) of generation `gen` of `peer`, opened where it lies: a sealed one only with
    the key and the aad of that place, and the header must name the same. Raises on anything else."""
    # no sync comes here, in `_import` or in `start_generation` with an open generation (`_refusal`): kept for the tests, which make by it the
    # indexes that an older version left with records of one
    lines = crypto.unseal(data, gen.cipher, key, _aad(peer, gen, n)) if gen.cipher else crypto.bounded_gunzip(data).decode('utf-8').split('\n')
    head = json.loads(lines[0])
    # a batch of before stage 5 has no `gen`: it is generation 0
    if not (isinstance(head, dict) and head.get('type') == 'header' and head.get('machine') == peer and head.get('batch') == n
            and head.get('gen', 0) == gen.n):
        raise ValueError(t('batch_header', machine=peer, n=n))
    return lines, head


def _import(conn, path, peer, gen, n, own, key, model, digest, report):
    """Take in one batch of generation `gen` in one transaction: a record, a vector or a forget that is here already changes nothing. Raises
    on anything broken, and then nothing of the batch is kept. `own`: of our folder, so its records are ours and in our batches already. A
    `forget_open` line (a forget of a text we only read in our own open history, sent again by `_restart` or `memdb._drop`) takes, from
    another computer, only what came from it; in a batch of ours it is taken in here, so that the text does not come back into a fresh index
    from its transcripts, and the text (cls, hash) kept in meta.history_forgets: `indexdir.absorb` takes no forget of such a text into the
    main index (by the text: `forget_text` puts the keys of every copy into `forgotten`, under convs the line never named). A text forgotten
    here before that line is not marked so. A `forget` line with `masked` is of a fix of the filter or the parser there (`memdb._drop`): our
    own record of the text stays, masked, when the filter here changes it too (`memdb.forget_text`)."""
    data = _read(path, BATCH_FILE)  # whole before the write lock: a slow share must not hold the index
    heard = []  # texts of forget_open lines of ours
    lines, head = _lines(data, peer, gen, n, key)
    if isinstance(head.get('format'), int) and head['format'] > FORMAT:
        raise _Newer
    counts = {'chunks': 0, 'forgets': 0}
    skipped, unsound = set(), set()
    conn.execute('BEGIN IMMEDIATE')
    try:
        have = memdb.meta(conn, 'embed_model')
        theirs = head.get('model')
        # vectors of another model cannot be compared with ours; an index that has none yet takes the model it is set to use anyway
        vec_ok = bool(theirs) and head.get('dims') == DIMS and (have == theirs or (not have and theirs == model))
        adopt = vec_ok and not have
        taking, refused = set(), set()
        for i, line in enumerate(lines[1:], 2):
            if not line:
                continue
            try:
                o = json.loads(line)
                kind = o['type']
                if kind == 'conv':
                    conn.execute('INSERT INTO convs VALUES(?, ?, ?, ?) ON CONFLICT(conv) DO UPDATE SET '
                                 'first_ts = min(first_ts, excluded.first_ts), last_ts = max(last_ts, excluded.last_ts)',
                                 (o['conv'], o.get('parent') or '', o.get('first_ts') or '', o.get('last_ts') or ''))
                elif kind == 'project':
                    conn.execute('INSERT OR IGNORE INTO conv_projects VALUES(?, ?)', (o['conv'], o['project']))
                elif kind == 'chunk':
                    conv, cls, h, k = o['key']
                    if memdb.text_hash(o['text']) != h:
                        raise ValueError(t('bad_hash'))
                    if memdb._forgotten(conn, cls, h):
                        if own:  # forgotten when the mark of this batch was lost, so that forget did not take it out of the share
                            conn.execute("INSERT OR REPLACE INTO meta VALUES('restart_share', '1')")
                        continue
                    if memdb.is_dropped(conn, conv, h, o['pos']):
                        continue
                    row = conn.execute('SELECT id FROM keys WHERE conv = ? AND cls = ? AND hash = ? AND n = ?', (conv, cls, h, k)).fetchone()
                    if row:
                        if own:  # ours, and in our batches already
                            conn.execute('UPDATE keys SET pushed = 1 WHERE id = ?', row)
                        continue
                    # of our folder the text as it is: a masked one would not match its hash when it goes out again in a new generation
                    rid = conn.execute('INSERT INTO chunks(text, conv, pos, ts, kind) VALUES(?, ?, ?, ?, ?)',
                                       (o['text'] if own else memdb.redact(o['text']), conv, o['pos'], o['ts'], o['kind'])).lastrowid
                    conn.execute('INSERT INTO keys(id, conv, cls, hash, n, origin, pushed, vec_pushed, open) VALUES(?, ?, ?, ?, ?, ?, 1, 1, ?)',
                                 (rid, conv, cls, h, k, peer, int(not gen.cipher or bool(o.get('open')))))
                    if o['kind'] == 'report':
                        memdb.set_report(conn, conv, rid)
                    counts['chunks'] += 1
                elif kind == 'vec':
                    if not vec_ok:
                        skipped.add(tuple(o['key']))
                        continue
                    row = conn.execute('SELECT id FROM keys WHERE conv = ? AND cls = ? AND hash = ? AND n = ?', tuple(o['key'])).fetchone()
                    if not row or row[0] in refused:
                        continue
                    rid = row[0]
                    text = conn.execute('SELECT text FROM chunks WHERE rowid = ?', (rid,)).fetchone()
                    if text and memdb.text_hash(text[0]) != o['key'][2]:
                        continue  # a masked row: the vector is of the raw text; the local embedder makes one of the masked
                    vec = base64.b64decode(o['vec'], validate=True)
                    if len(vec) != 4 * DIMS:
                        raise ValueError(t('bad_vector', n=len(vec), want=4 * DIMS))
                    if rid not in taking:
                        lens = [l for (l,) in conn.execute('SELECT length(vec) FROM vecs WHERE chunk = ?', (rid,))]
                        if any(lens):  # computed here already; the same model gives the same vector
                            refused.add(rid)
                            if own:
                                conn.execute('UPDATE keys SET vec_pushed = 1 WHERE id = ?', (rid,))
                            continue
                        conn.execute('DELETE FROM vecs WHERE chunk = ?', (rid,))  # a sentinel: the record failed to embed here
                        taking.add(rid)
                        if own:
                            conn.execute('UPDATE keys SET vec_pushed = 1 WHERE id = ?', (rid,))
                    if not _sound(vec):  # the whole record goes to the embedder here, its sound parts too
                        conn.execute('DELETE FROM vecs WHERE chunk = ?', (rid,))
                        if own:
                            conn.execute('UPDATE keys SET vec_pushed = 0 WHERE id = ?', (rid,))
                        taking.discard(rid)
                        refused.add(rid)
                        unsound.add(rid)
                        continue
                    conn.execute('INSERT OR REPLACE INTO vecs VALUES(?, ?, ?, ?)', (rid, o['part'], o['key'][0], vec))
                elif kind in ('forget', 'forget_open'):
                    conv, cls, h, k = o['key']
                    # forget_open: one we only read in our own open history and sent again; as from an open generation
                    if own or gen.cipher and kind == 'forget':
                        # a text forgotten here before (the owner, the main index, a sealed computer) stays as trusted as it was
                        if kind == 'forget_open' and not memdb._forgotten(conn, cls, h):
                            heard.append((cls, h))
                        # our copies under other convs too; first, as with `masked` a row of ours under this very key stays, masked
                        memdb.forget_text(conn, cls, h, push=False, masked=bool(o.get('masked')))
                        memdb.forget_key(conn, conv, cls, h, k, push=False)
                    else:  # an open generation, or a forget_open: whoever can write to the share could have written it, so it takes only what came from there
                        memdb.forget_from(conn, peer, cls, h)
                    counts['forgets'] += 1
                elif kind == 'drop' and gen.cipher:  # an open generation: whoever can write to the share could have written it
                    memdb.drop(conn, o['conv'], o['hash'], int(o['at']))
                    counts['forgets'] += 1
                # another type is of a later format: left for the version that knows it
            except (ValueError, KeyError, TypeError) as e:
                raise ValueError(t('bad_line', line=i, e='%s: %s' % (type(e).__name__, e))) from None
        if adopt and taking:
            conn.execute("INSERT OR REPLACE INTO meta VALUES('embed_model', ?)", (theirs,))
        memdb.add_history_texts(conn, heard)
        conn.execute('INSERT INTO peers(machine, last_batch, model, digest) VALUES(?, ?, ?, ?) ON CONFLICT(machine) DO UPDATE SET '
                     'last_batch = excluded.last_batch, model = excluded.model, digest = excluded.digest', (peer, n, theirs, head.get('digest')))
        conn.commit()
    except BaseException:
        conn.rollback()
        raise
    if unsound:
        report['warnings'].append(t('unsound_vectors', machine=peer, n=len(unsound)))
    if taking:
        mine = digest(theirs)
        if head.get('digest') and mine and mine != head['digest']:
            report['warnings'].append(t('digest_differs', machine=peer, model=theirs, theirs=head['digest'][:19], ours=mine[:19]))
    report['pulled'] += counts['chunks']
    report['vectors']['pulled'] += len(taking)
    report['forgotten'] += counts['forgets']
    report['skipped_vectors'] += len(skipped)
    report['batches']['pulled'] += 1


def _peer_error(conn, peer, error):
    conn.execute('INSERT INTO peers(machine, error) VALUES(?, ?) ON CONFLICT(machine) DO UPDATE SET error = excluded.error', (peer, error))


def _refuse(conn, peer, error, report):
    _peer_error(conn, peer, error)
    report['errors'].append({'where': 'pull', 'machine': peer, 'error': error})


def _refusal(gen, key, peer):
    """Why we do not read the current generation of `peer` at all, in words for the owner, else None. The one gate of what is read from the
    share, batches and facts alike: sync goes only through an encrypted folder, so an open generation (of another computer or our own) is
    never read, for anyone who can write the folder could have written it, and nothing turns that off. A sealed one is read only with the
    key it was written under and, for SQLCipher, with its package here."""
    if not gen.cipher:
        return t('peer_plain', machine=peer)
    if gen.fingerprint != crypto.fingerprint(key):
        return t('peer_other_key', machine=peer)
    try:
        crypto.need(gen.cipher)  # only SQLCipher has a package to miss; the line tells the owner what to do on the other computer
    except ValueError:
        return t('peer_sqlcipher_unreadable', machine=peer)


def _passing(e):
    """A share that hiccups or an index held by another run: no verdict on what was being read, so nothing is called broken for it."""
    return isinstance(e, memdb.db_errors()) or (isinstance(e, OSError) and not isinstance(e, gzip.BadGzipFile))


def _pull(conn, machine_dir, peer, own, key, model, digest, deadline, now, report, gen=None):
    """Take in the batches of `peer` (in its current generation, `gen` when the caller has it) that are new here, in number order. A broken
    or missing one stops that computer: its later batches wait, and the error is reported on every sync until it is fixed or skipped by hand
    (cg.py sync --skip-batch). A generation we may not read (`_refusal`) is told before anything of it is read or reset."""
    try:
        above = None
        if not gen:
            gen = generation(machine_dir)
            above = _above(machine_dir, gen)
        names = _batches(gen.path, crypto.EXT[gen.cipher])
    except OSError as e:  # a share that hiccups: nothing is reset, the next sync tries again
        if not (gen and gen.n) and not conn.execute('SELECT 1 FROM peers WHERE machine = ?', (peer,)).fetchone():
            return  # a folder we cannot list and never took in is no computer to show
        return _refuse(conn, peer, t('generation_unreadable', machine=peer, e='%s: %s' % (type(e).__name__, e)), report)
    if above:
        return _refuse(conn, peer, t('batch_newer', n=1, machine=peer) if above[1]
                       else t('generation_unreadable', machine=peer, e=t('label_broken', path=above[0])), report)
    prior = conn.execute('SELECT 1 FROM peers WHERE machine = ?', (peer,)).fetchone()
    error = _refusal(gen, key, peer)
    if error and not gen.cipher:  # never read, and nothing of it is marked here; named when another computer still writes it
        if names and not own:
            _refuse(conn, peer, error, report)
        return
    if not names and not prior:
        return  # a folder of something else, or a computer that has pushed nothing yet: no computer to show
    if error:
        return _refuse(conn, peer, error, report)
    # a generation not read yet is read from its first batch, and the marks of the one before mean nothing in it. Another one can have the
    # same number (a folder made anew: another `created`), or lack what was read of it (restored from an older copy: it ends before our mark)
    conn.execute("INSERT INTO peers(machine, gen, created) VALUES(?, ?, ?) ON CONFLICT(machine) DO UPDATE SET gen = excluded.gen, last_batch = 0, "
                 "skipped = '[]', error = NULL, created = excluded.created WHERE gen != excluded.gen OR created != excluded.created OR last_batch > ?",
                 (peer, gen.n, gen.created, max(names, default=0)))
    conn.execute('UPDATE peers SET created = ? WHERE machine = ? AND created IS NULL', (gen.created, peer))  # a mark of an index of before
    last, skipped = conn.execute('SELECT last_batch, skipped FROM peers WHERE machine = ?', (peer,)).fetchone()
    skipped = set(json.loads(skipped))
    error, n = None, last + 1
    while now() < deadline:
        if n in skipped:
            conn.execute('UPDATE peers SET last_batch = ? WHERE machine = ?', (n, peer))
        elif n in names:
            try:
                _import(conn, os.path.join(gen.path, names[n]), peer, gen, n, own, key, model, digest, report)
            except _Newer:  # no skip is offered: what is in it would be lost
                error = t('batch_newer', n=n, machine=peer)
                break
            except Exception as e:
                # a share that hiccups or an index held by another run is no broken batch: no skip is offered, the next sync tries again
                error = t('batch_unreadable' if _passing(e) else 'batch_broken', n=n, machine=peer, e='%s: %s' % (type(e).__name__, e))
                break
        elif any(k > n for k in names):
            error = t('batch_missing', n=n, machine=peer)
            break
        else:
            break
        n += 1
    _peer_error(conn, peer, error)
    if error:
        report['errors'].append({'where': 'pull', 'machine': peer, 'batch': n, 'error': error})


def skip_batch(conn, machine, n):
    """Go on past batch `n` of `machine` without it: the owner's way out of a broken batch. Kept, and shown in /al-health. Only a computer
    known here (its name in any case) and only the batch it is stuck at, one the last sync offered to skip: a typo must not skip a sound batch
    (one not there yet, or that waits for an update or the network, is lost silently when it comes) or invent a computer."""
    if not isinstance(n, int) or n < 1:
        raise ValueError(t('skip_batch_bad'))
    rows = conn.execute('SELECT machine, last_batch, skipped, error FROM peers').fetchall()
    row = next((r for r in rows if r[0].lower() == machine.lower()), None)
    if not row:
        raise ValueError(t('skip_batch_unknown', machine=machine, known=', '.join(sorted(r[0] for r in rows)) or '—'))
    machine, last, skipped = row[0], row[1] or 0, set(json.loads(row[2]) if row[2] else [])
    offer = '/al-sync skip %s ' % machine  # the command as `batch_broken` and `batch_missing` name it, in every language
    if offer not in (row[3] or ''):
        raise ValueError(t('skip_batch_not_stuck', machine=machine, n=n))
    if n != last + 1:
        raise ValueError(t('skip_batch_not_next', machine=machine, n=n, want=last + 1))
    conn.execute('UPDATE peers SET skipped = ? WHERE machine = ?', (json.dumps(sorted(skipped | {n})), machine))


# ---- short memory: the fact files of the auto-memory folder of one project

def _hash(data):
    return hashlib.sha1(data).hexdigest()


def _read(path, limit=FACT_BYTES):
    if not _real(path, False):
        raise ValueError(t('share_link', path=path))
    with open(path, 'rb') as f:
        st = os.fstat(f.fileno())
        if not stat.S_ISREG(st.st_mode) or not os.path.samestat(st, os.lstat(path)):  # swapped for a link, a device or a pipe since the first look
            raise ValueError(t('share_link', path=path))
        data = f.read(limit + 1)
    if len(data) > limit:
        raise ValueError(t('batch_too_big'))
    return data


def _facts(folder, vanished=None):
    """The fact files in `folder`. One that goes between the listing and the look at it is left out alone and joins the set `vanished`."""
    try:
        names = os.listdir(folder)
    except FileNotFoundError:
        return []
    out = []
    for n in names:
        if n.endswith('.md') and n.lower() != 'memory.md':
            try:
                if _real(os.path.join(folder, n), False):
                    out.append(n)
            except FileNotFoundError:
                if vanished is not None:
                    vanished.add(n)
    return sorted(out)


def _memory_at(gen, machine, name):
    """Path and aad of the sealed memory file `name` of an encrypted generation."""
    return os.path.join(gen.path, 'memory', name + crypto.EXT[gen.cipher]), '%s/%d/memory/%s' % (machine, gen.n, name)


def _memory_file(gen, machine, project, secret):
    """Path and aad of the one sealed memory file of `project` in an encrypted generation: its name says nothing, and the aad ties what is
    in it to that place, so a file moved under another project's name does not open."""
    return _memory_at(gen, machine, crypto.opaque(secret, project))


def _read_facts(gen, machine, project, secret, most=FACTS_MAX):
    """{name: bytes} of the facts `machine` shares for `project` in sealed generation `gen`, from its single sealed file. The share is
    untrusted: a file that is not what it says, holds more than `most` facts (None: our own, where 0.14 wrote any number), or a name that is
    no fact file (one that leads out of the memory folder, MEMORY.md), is a ValueError and none of it is used."""
    path, aad = _memory_file(gen, machine, project, secret)
    try:
        data = _read(path, MEMORY_FILE)
    except FileNotFoundError as e:
        if _away(e, gen.path):
            raise
        return {}
    lines = crypto.unseal(data, gen.cipher, secret, aad)
    if most and len(lines) > most + 1:
        raise ValueError(t('batch_too_big'))
    head = json.loads(lines[0])
    if not (isinstance(head, dict) and head.get('type') == 'memory' and head.get('machine') == machine and head.get('gen') == gen.n):
        raise ValueError(t('memory_bad', machine=machine))
    facts = {}
    for line in lines[1:]:
        if line:
            o = json.loads(line)
            if not (o['name'].endswith('.md') and o['name'].lower() != 'memory.md' and not _BAD_NAME.search(o['name'])):
                raise ValueError(t('memory_bad', machine=machine))
            facts[o['name']] = base64.b64decode(o['data'], validate=True)
    return facts


def _linked(folder):
    """Whether the `memory` folder of a generation, or the generation's folder, is a link: `_write_facts` refuses it."""
    return any(os.path.lexists(p) and not _real(p, True) for p in (os.path.dirname(folder), folder))


def _write_facts(gen, machine, project, secret, facts, gone=()):
    """Add `facts` ({name: bytes}) to those of `machine` for `project` in sealed generation `gen` and take the names in `gone` out; the others
    stay. Its one file is read, changed and put back whole (tmp + replace), and only when that changes it."""
    have = _read_facts(gen, machine, project, secret, None)
    merged = {n: d for n, d in {**have, **facts}.items() if n not in gone}
    if merged == have:
        return
    _put_memory(gen, machine, crypto.opaque(secret, project), secret,
                [_dumps({'name': n, 'data': base64.b64encode(d).decode('ascii')}) for n, d in sorted(merged.items())])


def _put_memory(gen, machine, name, secret, lines):
    """The sealed memory file `name` of generation `gen`, whole, of the `lines` of its facts."""
    path, aad = _memory_at(gen, machine, name)
    if _linked(os.path.dirname(path)):
        raise ValueError(t('share_link', path=os.path.dirname(path)))
    os.makedirs(os.path.dirname(path), exist_ok=True)
    head = _dumps({'type': 'memory', 'machine': machine, 'gen': gen.n})
    crypto.atomic_write(path, crypto.seal([head] + lines, gen.cipher, secret, aad))


def _memories(gen):
    """The names of the sealed memory files of a generation."""
    ext = crypto.EXT[gen.cipher]
    try:
        return {n[:-len(ext)] for n in os.listdir(os.path.join(gen.path, 'memory')) if n.endswith(ext)}
    except FileNotFoundError as e:
        if _away(e, gen.path):
            raise
        return set()


def _carry_facts(own, machine, gen, key):
    """The memory files that our generation `gen` lacks and an older one of ours under its key has go on into it, sealed anew: `sync_memory`
    writes the facts of the project of the open chat only, and the older generations are deleted, with what may be the last copy. One that
    cannot be read is a ValueError once the others are in. A generation under a key the owner gave up is not looked at: nobody reads it."""
    bad = None
    for n, p in sorted(_gens(own).items(), reverse=True):  # the newest first: it has the newest facts
        old = _label(p, n) if n < gen.n else None
        if not (old and old.cipher and old.fingerprint == gen.fingerprint):
            continue
        for name in sorted(_memories(old) - _memories(gen)):
            path, aad = _memory_at(old, machine, name)
            try:
                lines = crypto.unseal(_read(path, MEMORY_FILE), old.cipher, key, aad)
            except ValueError as e:
                bad = bad or ValueError(t('memory_not_carried', path=path, e=e))
                continue
            _put_memory(gen, machine, name, key, lines[1:])
    if bad:
        raise bad


def _masked(data):
    """A fact as it goes out: what the secret filter hides is hidden, bytes that are no UTF-8 stay as they are."""
    return memdb.redact(data.decode('utf-8', 'surrogateescape')).encode('utf-8', 'surrogateescape')


def _pointer(name, data):
    """The line of MEMORY.md that points to a fact, in the form of Claude Code's auto-memory: its name and description from the frontmatter."""
    m = re.match(r'---\r?\n(.*?)\r?\n---', data.decode('utf-8', errors='replace'), re.S)
    front = dict(re.findall(r'^(\w+):[ \t]*(.*?)[ \t\r]*$', m.group(1), re.M)) if m else {}
    title = front.get('name') or name[:-3]
    return '- [%s](%s)' % (title, name) + (' — ' + front['description'] if front.get('description') else '')


def _fact_id(project, peer, name, h):
    return hashlib.sha1('\0'.join((project, peer, name, h)).encode('utf-8')).hexdigest()


def _accepted(conn, project, peer, name, h, data):
    """Whether the owner said yes to this version of a fact (askSyncedFacts); one not asked about yet is noted as held."""
    k = 'fact:' + _fact_id(project, peer, name, h)
    row = conn.execute('SELECT value FROM meta WHERE key = ?', (k,)).fetchone()
    if not row:
        o = {'state': 'held', 'project': project, 'peer': peer, 'name': name, 'line': memdb.redact(_pointer(name, data))[:300], 'sealed': True}
        conn.execute('INSERT INTO meta VALUES(?, ?)', (k, json.dumps(o, ensure_ascii=False)))
    return bool(row) and json.loads(row[0])['state'] == 'yes'


def held_facts(conn):
    """The facts that wait for the owner's yes: [{'id', 'project', 'peer', 'name', 'line', 'sealed'}]. Only those of an encrypted generation
    (held with askSyncedFacts): one an older version held from an open generation can never be placed now (open ones are not read), and
    `sync_memory` drops it. Not one whose version is in the memory folder already (it came again otherwise, or sealed). `sealed` stays for
    the dialog, which does not call the folder unencrypted for these."""
    placed = {_fact_id(*r) for r in conn.execute('SELECT project, source, src_name, hash FROM mem_files')}
    return [{'id': k, **{f: o[f] for f in ('project', 'peer', 'name', 'line')}, 'sealed': True} for k, v in conn.execute(
        "SELECT substr(key, 6), value FROM meta WHERE key LIKE 'fact:%' AND json_extract(value, '$.state') = 'held'")
        for o in (json.loads(v),) if o.get('sealed') is True and k not in placed]


def decide_facts(conn, ids, yes):
    """The owner's answer for the held facts `ids`: yes lets the next sync place them, no leaves them in the share and is not asked again."""
    conn.execute('BEGIN IMMEDIATE')
    with conn:  # only a fact still held: an answer from another window is not overwritten
        conn.executemany("UPDATE meta SET value = json_set(value, '$.state', ?) WHERE key = ? AND json_extract(value, '$.state') = 'held'",
                         [('yes' if yes else 'no', 'fact:' + i) for i in ids])


def main_folder(cwd):
    """The main folder of the repository `cwd` lies in (a worktree beside it, a subfolder), else `cwd`: Claude Code gives all of them
    one memory folder, so they are one project of the short memory."""
    ok, out = handoff._git(cwd, 'rev-parse', '--git-common-dir')
    d = os.path.normpath(os.path.join(cwd, out[0])) if ok and out else ''
    return os.path.dirname(d) if os.path.basename(d).lower() == '.git' else cwd


def sync_memory(conn, sync_dir, machine, peers, memory_dir, key, gens, secret, errors=None, ask_all=False):
    """Facts made on this computer go into its folder, the newest FACTS_MAX of them, and one the owner deleted here goes out of it; facts of
    the other computers come into `memory_dir` when it lacks them. A file here is never overwritten unless it is a copy taken in earlier and
    left as it was; a fact the owner deleted after it came does not come back.
    `key` is the project's; `gens` holds the current generation of this computer and of each of `peers`, `secret` the encryption key or None.
    A computer whose generation we may not read (`_refusal`) is passed over, its batch pull told why; a memory file that cannot be read is an
    entry in `errors`, and none of its facts come in (ours is then not written over). `ask_all` (settings.askSyncedFacts): a fact from an
    encrypted generation waits for the owner's yes, so a second computer that someone took over cannot write the first one's memory."""
    if not os.path.isdir(memory_dir):
        raise FileNotFoundError(t('memory_dir_missing', dir=memory_dir))
    errors = [] if errors is None else errors
    out = {'pushed': 0, 'pulled': 0, 'conflicts': 0}
    # what came into this very folder under another key (0.14 keyed a worktree or a subfolder by itself) is known too: it does not go back
    place = os.stat(memory_dir).st_ino
    others = [k[7:] for k, v in conn.execute("SELECT key, value FROM meta WHERE key LIKE 'shared:%'") if json.loads(v).get('place') == place]
    taken = {name: (src, src_name, h) for project in [*others, key] for name, src, src_name, h in conn.execute(
        'SELECT name, source, src_name, hash FROM mem_files WHERE project = ?', (project,))}  # `key` last: its own record wins

    def read(gen, who):
        try:
            return _read_facts(gen, who, key, secret, None if who == machine else FACTS_MAX)
        except Exception as e:
            if _passing(e):
                raise
            errors.append({'where': 'memory', 'machine': who, 'error': t('memory_broken', machine=who, e='%s: %s' % (type(e).__name__, e))})

    def same(path, h, sent=False):  # a local file too big to read is none of the text that came; `sent`: or is it as it would go out from here
        try:
            data = _read(path)
            return _hash(data) == h or sent and _hash(_masked(data)) == h
        except ValueError:
            return False

    mine, new = read(gens[machine], machine), {}
    if mine is not None:
        # a copy from another computer is not ours to push: it would come back to where it came from
        vanished = set()  # no deletion, whatever it was: the next sync looks again
        ours = [n for n in _facts(memory_dir, vanished) if n not in taken and not any(n[:-3].endswith('--' + p) for p in peers)]
        many = len(ours)
        if many > FACTS_MAX:  # no computer reads a file of more
            ours = sorted(ours, key=lambda n: os.stat(os.path.join(memory_dir, n)).st_mtime, reverse=True)[:FACTS_MAX]
        # deleted here: it was in this very folder at an earlier sync. Another folder at that place (Windows reinstalled, the chats deleted) or
        # a new index tells of no deletion, and what is in the share may be the last copy
        k = 'shared:' + key
        was = json.loads(memdb.meta(conn, k) or '{}')
        before = set(was['names']) if was.get('place') == place else set()
        gone = before - set(ours) - vanished
        rest = [n for n in mine if n not in gone and n not in ours]  # only in the share
        over = rest[max(FACTS_MAX - len(ours), 0):]
        here = set(_facts(memory_dir))
        last = [n for n in over if n not in here and n not in vanished]  # may be the last copy: then our file of the share stays as it is
        gone |= set(over)
        for name in ours:
            try:
                data = _masked(_read(os.path.join(memory_dir, name)))  # the file here stays as it is
            except ValueError:  # one file over its limit is left out, not the whole memory sync
                errors.append({'where': 'memory', 'machine': machine, 'error': t('fact_too_big', path=os.path.join(memory_dir, name))})
                continue
            if mine.get(name) != data:
                new[name] = data
        if last:
            new = {}
        elif new or gone & set(mine):
            _write_facts(gens[machine], machine, key, secret, new, gone)
        # nothing written: the names deleted here stay noted, for the sync that writes
        now = {'place': place, 'names': sorted({*ours, *(before if last else before & vanished)}), 'over': many > FACTS_MAX or bool(last)}
        if now['over'] and not was.get('over'):  # once, not at every sync
            errors.append({'where': 'memory', 'machine': machine, 'error': t('facts_over', dir=memory_dir, n=many + len([n for n in rest if n not in here]), most=FACTS_MAX)})
        if now != was:
            conn.execute('INSERT OR REPLACE INTO meta VALUES(?, ?)', (k, json.dumps(now, ensure_ascii=False)))
    out['pushed'] = len(new)
    read_of = {peer: read(gens[peer], peer) or {} for peer in peers if peer in gens and not _refusal(gens[peer], secret, peer)}
    added = []
    conn.execute('BEGIN IMMEDIATE')  # the share is read; from here only the index and the memory folder
    with conn:
        # facts an older version held from an open generation: no answer can place them (open ones are not read), so nobody is asked
        # about them; one that the other computer now shares sealed comes as any other
        conn.execute("DELETE FROM meta WHERE key LIKE 'fact:%' AND json_extract(value, '$.state') = 'held' "
                     "AND json_extract(value, '$.sealed') IS NOT 1")
        for peer in read_of:
            theirs = read_of[peer]
            for name in sorted(theirs):
                data = theirs[name]
                h = _hash(data)
                if any(r[0] == peer and r[1] == name and r[2] == h for r in taken.values()):
                    continue  # this version came in already, wherever it went since

                def held():  # with ask_all: waits in the share for the owner's yes; asked only for what would be written
                    return ask_all and not _accepted(conn, key, peer, name, h, data)

                def place(local):
                    path, rec = os.path.join(memory_dir, local), taken.get(local)
                    if not os.path.exists(path):
                        if rec:
                            return 'deleted'  # the owner deleted it after it came: it stays deleted
                        if held():
                            return 'held'
                        crypto.atomic_write(path, data)
                        added.append((local, data))
                        got = 'written'
                    elif same(path, h, not rec):
                        if not rec:  # the same text got here otherwise (by hand, a run that died before its record): still ours to push
                            added.append((local, data))
                            return 'same'
                        got = 'same'
                    elif rec and rec[:2] == (peer, name) and same(path, rec[2]):
                        if held():
                            return 'held'
                        crypto.atomic_write(path, data)  # our copy is as it came, and its source has a newer version
                        got = 'written'
                    else:
                        return 'busy'  # the owner's own text, or a copy the owner changed
                    taken[local] = (peer, name, h)
                    conn.execute('INSERT OR REPLACE INTO mem_files VALUES(?, ?, ?, ?, ?)', (key, local, peer, name, h))
                    return got

                local = name
                try:
                    got = place(local)
                    if got == 'busy':  # the same name holds other text here: the other computer's version goes beside it
                        out['conflicts'] += 1
                        local = name[:-3] + '--' + peer + '.md'
                        got = place(local)
                    out['pulled'] += got == 'written'
                except OSError as e:  # a file in use, a name too long here: this fact only, or the marks of those written before it go with the transaction
                    errors.append({'where': 'memory', 'machine': peer, 'error': t('fact_unwritten', path=os.path.join(memory_dir, local),
                                                                                  e='%s: %s' % (type(e).__name__, e))})
        # a file is taken in once: its name waits here until MEMORY.md has its pointer
        k = 'unlisted:' + key
        names = list(dict.fromkeys(json.loads(memdb.meta(conn, k) or '[]') + [n for n, _ in added]))
        if names:
            conn.execute('INSERT OR REPLACE INTO meta VALUES(?, ?)', (k, json.dumps(names, ensure_ascii=False)))
    if names:
        index = os.path.join(memory_dir, 'MEMORY.md')
        try:
            old = _read(index).decode('utf-8') if os.path.isfile(index) else ''
        except ValueError as e:
            why = 'memory_index_not_utf8' if isinstance(e, UnicodeDecodeError) else 'fact_too_big'
            errors.append({'where': 'memory', 'machine': machine, 'error': t(why, path=index)})
            return out
        new = []
        for n in names:
            if '](%s)' % n not in old:
                with contextlib.suppress(FileNotFoundError, ValueError):  # deleted by the owner since: nothing to point to
                    new.append((n, _pointer(n, _read(os.path.join(memory_dir, n)))))
        text, fit = old + ('\n' if old and not old.endswith('\n') else ''), 0
        for _, line in new:
            longer = text + line + '\n'
            if len(longer.splitlines()) > INDEX_LINES or len(longer.encode('utf-8')) > INDEX_BYTES:
                break
            text, fit = longer, fit + 1
        if fit:
            crypto.atomic_write(index, text.encode('utf-8'))
        left = [n for n, _ in new[fit:]]
        conn.execute('INSERT OR REPLACE INTO meta VALUES(?, ?)', (k, json.dumps(left, ensure_ascii=False)))
        if left:  # an error and not a warning: the sync at a session start shows errors only
            out['unlisted'] = len(left)
            errors.append({'where': 'memory', 'machine': machine, 'error': t('memory_index_full', n=len(left), path=index, names=', '.join(left))})
    return out


# ---- one sync

class NeedsKey(ValueError):
    """No key here, so the sync did nothing with the folder: its error carries `needs_key`, for /al-health says it already as a note."""


def _need_key(key):
    """Sync goes only through an encrypted folder: with no key nothing of the folder is read, and nothing goes out open for nobody to read
    (a batch there is a leak, and no reader of this version takes it in). The error says how to turn encryption on."""
    if not key:
        raise NeedsKey(t('sync_needs_key'))


def sync(conn, sync_dir, machine=None, model=MODEL, max_seconds=60, memory_dir=None, project_cwd=None, home=None, digest=ollama_digest,
         now=time.monotonic, key=None, cipher='sqlcipher', ask_facts=False):
    """Push our batches, take in those of the other computers, then the memory facts of the current project. Nothing here stops the local
    index: an unavailable folder or a broken batch is an entry in 'errors', and the next sync goes on from where this one stopped. Only an
    encrypted folder is synced: with no `key` nothing is read or written there (the error says how to turn encryption on), with one the
    batches are sealed by `cipher`, and a generation of another cipher or key, or an open one, is not read (`_refusal`)."""
    start = now()
    deadline = start + max_seconds
    machine = machine or machine_name()
    report = {'machine': machine, 'pushed': 0, 'pulled': 0, 'vectors': {'pushed': 0, 'pulled': 0}, 'batches': {'pushed': 0, 'pulled': 0},
              'forgotten': 0, 'skipped_vectors': 0, 'peers': {}, 'own_batch': None, 'memory': None, 'warnings': [], 'errors': []}
    seen = {}

    def digest_once(m):
        if m not in seen:
            seen[m] = digest(m)
        return seen[m]

    try:
        if _BAD_NAME.search(machine) or not machine:
            raise ValueError(t('sync_bad_machine', name=machine))
        # for memdb.forget_key: a record read back from our own folder (origin our name) is in our batches as well
        if memdb.meta(conn, 'machine') != machine:
            conn.execute("INSERT OR REPLACE INTO meta VALUES('machine', ?)", (machine,))
        memdb.sweep_imports(conn, machine)  # only a syncing computer has imported rows; here, not in connect(): a short caller could be killed mid-scan
        if memdb.meta(conn, 'open_backfill') != '1':
            # once, at the first sync after the upgrade whatever the key (a run without it later must not backfill an index that synced with it):
            # lessons and rules imported before they were held came from an open share (the key, not own_sealed, tells: that mark may be unset on an index from before it)
            conn.execute('BEGIN IMMEDIATE')
            with conn:
                if not key:
                    conn.execute("UPDATE keys SET open = 1 WHERE cls = 'lesson' AND origin IS NOT NULL")
                conn.execute("INSERT OR REPLACE INTO meta VALUES('open_backfill', '1')")
        if memdb.meta(conn, 'record_backfill') != '1':
            # once too, at the first sync of this version (a new index finds nothing to mark): a rebuild takes an old row with open 0 for
            # ours (memdb._olds), and the other records imported before the hold came with open 0 as well. Those cannot be told from the
            # rest, so with no key and no sealed generation of our own every record taken from a folder (origin set; lessons above) counts
            # as read from an open share: one read from a sealed generation while this index had a key (before an `encrypt off`) only
            # becomes less trusted. With a key, or once this index started a sealed generation of its own, its rows are as it took them
            conn.execute('BEGIN IMMEDIATE')
            with conn:
                if not key and memdb.meta(conn, 'own_sealed') != '1':
                    conn.execute("UPDATE keys SET open = 1 WHERE origin IS NOT NULL AND cls != 'lesson' AND open = 0")
                conn.execute("INSERT OR REPLACE INTO meta VALUES('record_backfill', '1')")
        _need_key(key)
        try:
            peers = sorted(d for d in os.listdir(sync_dir) if d != machine and _real(os.path.join(sync_dir, d), True))
        except OSError as e:
            raise OSError(t('sync_dir_missing', dir=sync_dir, e='%s: %s' % (type(e).__name__, e))) from None
        own = os.path.join(sync_dir, machine)
        os.makedirs(own, exist_ok=True)
        if not _real(own, True):
            raise ValueError(t('share_link', path=own))
        # first what is new in our own folder: of a new or restored index our records and their vectors come back, a batch of ours whose
        # mark was lost is marked now, and nothing that is out already goes out again
        pull = lambda g: _pull(conn, own, machine, True, key, model, digest_once, deadline, now, report, g)
        gen = _own_generation(conn, own, machine, cipher, key, pull)  # the one we write into, looked at once for pull and push
        if gen:
            pull(gen)
            _push(conn, gen, machine, key, digest_once, deadline, now, report)
        for peer in peers:
            _pull(conn, os.path.join(sync_dir, peer), peer, False, key, model, digest_once, deadline, now, report)
        if gen:  # after the pulls: a delete that fails (a file open on the other computer) must not stop them
            try:
                _carry_facts(own, machine, gen, key)  # before anything of the older generations goes, and the others read only this one
                # a forget is an erase: once the new generation holds all of ours, the older ones (never read again) leave the share
                if memdb.meta(conn, 'restart_share') == 'old' and not pending(conn) and generation(own).n == gen.n:
                    for path in old_generations(own):
                        if os.path.basename(path) not in unread_below(conn):
                            delete(path)
                    # only the value acted on: a forget during the deletes set '1', and its restart still has to come
                    conn.execute("DELETE FROM meta WHERE key = 'restart_share' AND value = 'old'")
                    conn.execute("DELETE FROM meta WHERE key = 'share_unfinished' AND value = 'old'")
            except (OSError, ValueError) as e:
                report['errors'].append({'where': 'cleanup', 'error': t('share_cleanup_failed', e='%s: %s' % (type(e).__name__, e))})
        report['memory_waits'] = bool(memory_dir and not gen)  # why `memory` is None, for the reply of /al-sync
        if memory_dir and gen:  # none of it while our own new generation is blocked: where our facts would go is not decided yet
            gens = {machine: gen}
            for p in peers:
                with contextlib.suppress(OSError):  # a share that hiccups: the pull told, and that computer's facts wait for the next sync
                    g = generation(os.path.join(sync_dir, p))
                    if not _above(os.path.join(sync_dir, p), g):  # told by the pull too: the facts of an older one are not its facts now
                        gens[p] = g
            report['memory'] = sync_memory(conn, sync_dir, machine, peers, memory_dir, project_key(main_folder(project_cwd or os.getcwd()), home), gens, key,
                                           report['errors'], ask_facts)
    except Exception as e:
        report['errors'].append({'where': 'sync', 'error': str(e) if isinstance(e, (OSError, ValueError)) and str(e) else '%s: %s' % (type(e).__name__, e),
                                 **({'needs_key': True} if isinstance(e, NeedsKey) else {})})
    report['peers'] = {m: last for m, last in conn.execute('SELECT machine, last_batch FROM peers WHERE machine != ? ORDER BY machine', (machine,))}
    report['own_batch'] = (conn.execute('SELECT last_batch FROM peers WHERE machine = ?', (machine,)).fetchone() or (None,))[0]
    report['seconds'] = round(now() - start, 2)
    last = {'at': _now(), 'dir': sync_dir, 'pushed': report['pushed'], 'pulled': report['pulled'], 'memory': report['memory'],
            'errors': len(report['errors']), 'error': report['errors'][0]['error'] if report['errors'] else None}
    conn.execute("INSERT OR REPLACE INTO meta VALUES('sync_last', ?)", (json.dumps(last, ensure_ascii=False),))
    return report


def status(conn, machine=None):
    """What /al-health shows of the sync: the last run, every computer read and how far, the records by the computer they came from."""
    machine = machine or machine_name()
    last = memdb.meta(conn, 'sync_last')
    peers = [{'machine': m, 'last_batch': b, 'skipped': json.loads(s), 'model': mo, 'error': e}
             for m, b, s, mo, e in conn.execute('SELECT machine, last_batch, skipped, model, error FROM peers ORDER BY machine != ?, machine', (machine,))]
    origins = {}
    for m, c in conn.execute('SELECT origin, count(*) FROM keys GROUP BY origin'):  # records taken back from our own folder are ours too
        origins[m or machine] = origins.get(m or machine, 0) + c
    return {'machine': machine, 'last': json.loads(last) if last else None, 'peers': peers, 'origins': origins}
