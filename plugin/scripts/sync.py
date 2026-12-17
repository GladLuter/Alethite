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
import io
import json
import math
import os
import re
import shutil
import socket
import stat
import struct
import time

import crypto
import memdb
from texts import t
from transcripts import project_key
from vectors import DIMS, MODEL, OLLAMA, local_open

FORMAT = 1
BATCH_FILE = 32 * 2 ** 20  # the largest batch file read; a real one is a few MiB
FACT_BYTES, FACTS_MAX, MEMORY_FILE = 2 ** 20, 1000, 16 * 2 ** 20  # the most read of one fact, facts of a project, a sealed memory file
BATCH_BYTES = 8 * 2 ** 20  # of lines in one batch, about; the first push of a whole history is a few dozen batches
OPEN_TRIES = 8  # generations below ours a join reads one batch of to prove one (`own_unread_below`)
# the one spelling of a number, `%04d`: gen-00001 or a Unicode digit cannot alias another folder; not gen-0000, generation 0 is the folder itself
_GEN = re.compile(r'gen-(?!0000)([0-9]{4}|[1-9][0-9]{4,8})')
_BAD_NAME = re.compile(r'[\\/:*?"<>|\x00-\x1f]|^\.{1,2}$|[. ]$')
# a generation of a computer's folder: n 0 is the folder itself (plain, as before stage 5), else its gen-NNNN subfolder; `path` holds the batches
Gen = collections.namedtuple('Gen', 'n path cipher fingerprint')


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


def _batches(folder, ext=crypto.EXT[None]):
    """{number: file name} of the finished batches in `folder` (`ext` is that of the cipher); a .tmp is a batch cut short and is no batch."""
    try:
        names = os.listdir(folder)
    except FileNotFoundError:
        return {}
    pat = re.compile(r'batch-([0-9]{8})' + re.escape(ext))
    return {int(m.group(1)): n for n in names for m in [pat.fullmatch(n)] if m}


# ---- generations: a computer publishes everything again in a new format by starting a new one, which the others read from batch 1

def _gens(machine_dir):
    """{number: path} of the gen-NNNN folders of a computer, with a readable label or not."""
    try:
        names = os.listdir(machine_dir)
    except FileNotFoundError:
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
    except (FileNotFoundError, NotADirectoryError, ValueError, KeyError, TypeError, RecursionError):
        return None
    return Gen(n, path, cipher, fp) if ok else None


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
    return ([os.path.join(machine_dir, n) for n in sorted(os.listdir(machine_dir)) if n.startswith('batch-') or n == 'memory']
            + [p for n, p in sorted(_gens(machine_dir).items()) if n < cur])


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
                 "skipped = '[]', error = NULL", (machine, n))
    conn.execute('UPDATE keys SET origin = NULL, pushed = 0, vec_pushed = 0 WHERE origin IS NULL OR origin = ?', (machine,))
    conn.execute('DELETE FROM outbox')  # every line in it is a forget, and each goes out once again below
    heard = memdb.history_texts(conn)
    for k in conn.execute('SELECT conv, cls, hash, n FROM forgotten').fetchall():
        if (k[1], k[2]) in heard:
            conn.execute('INSERT INTO outbox(line) VALUES(?)', (json.dumps({'type': 'forget_open', 'key': list(k)}, ensure_ascii=False),))
        else:
            memdb.forget_key(conn, *k)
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
        n = max(_gens(machine_dir), default=0) + 1  # beyond every gen-NNNN folder there is, a readable one or not; under the lock
        # kept before the label is out: a start killed after its label is told by it from a generation anyone put into an open share
        conn.execute("INSERT OR REPLACE INTO meta VALUES('own_started', ?)", (str(n),))
        conn.commit()
        conn.execute('BEGIN IMMEDIATE')
        gen = Gen(n, os.path.join(machine_dir, 'gen-%04d' % n), cipher, crypto.fingerprint(key) if key else None)
        os.makedirs(gen.path)
        path = os.path.join(gen.path, 'generation.json')
        crypto.atomic_write(path, _dumps({'format': FORMAT, 'gen': n, 'cipher': cipher, 'fingerprint': gen.fingerprint, 'created': _now()}).encode('utf-8'))
        label = path
        _restart(conn, machine, n)
        _set_notes(conn, gen, 0, {})  # its batches are all to come from here: one planted before our first push is no history of ours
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
    return bool(key) and any(g and g.cipher for n, p in _gens(machine_dir).items() if n < gen.n for g in [_label(p, n)])


def old_keys(conn):
    """The fingerprints of the keys the owner gave up for a new one (`encrypt on` after Yes): what is sealed under them nobody reads any more."""
    return set(json.loads(memdb.meta(conn, 'old_keys') or '[]'))


def own_unread(conn, gen, machine):
    """Whether the index here (`conn`; None: there is none) has not read all the batches of our sealed generation `gen`."""
    row = conn.execute('SELECT gen, last_batch FROM peers WHERE machine = ?', (machine,)).fetchone() if conn else None
    return max(_batches(gen.path, crypto.EXT[gen.cipher]), default=0) > (row[1] if row and row[0] == gen.n else 0)


def own_unread_below(conn, machine_dir, gen, machine, key):
    """Whether our folder holds, below its current generation `gen`, a sealed one under `key` that the index here (`conn`; None: there is
    none) has not read all of. A label is anyone's to write, the fingerprint of a key too: such a generation counts only once its first
    batch opens with `key` as one of ours there (`_opened`), which nobody without the key can make. Oldest first, and at most OPEN_TRIES
    batches read (up to BATCH_FILE each): labels anyone can write must not hold a join long, and past them nothing is proven, which only
    leaves the question of `join` as it was."""
    fingerprint = crypto.fingerprint(key)
    tries = 0
    for n, p in sorted(_gens(machine_dir).items()):
        g = _label(p, n) if n < gen.n else None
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
    (meta.restart_share), else a new one. `sync` calls this only with a key (the branches for none, meta.share_plain among them, are of
    an index from before sync needed encryption).
    A sealed generation we leave is first all in the index here (a fresh index holds of our records only what it has read back, and the new
    generation sends everything of ours again): one we can read is taken in with `pull(gen)`. None: that is not all read yet (a broken
    batch, the time cap); nothing starts. One we cannot read (another key, no package) and have not all read is `own_share_unread`, unless
    its key is one the owner gave up for a new one (`old_keys`): then the new generation starts over it unread. An open
    one of ours is never read (`_refusal`): the new generation starts at once and holds what the index here has."""
    gen = generation(own)
    if _forged(conn, own, gen, key):
        raise ValueError(t('own_plain_forged', machine=machine, path=gen.path))
    row = conn.execute('SELECT gen FROM peers WHERE machine = ?', (machine,)).fetchone()
    # an open generation above the one the index here is at, which it did not start: anyone who can write the share could have put it there.
    # A fresh index (no row of ours) has nothing to tell it by and reads it as its history
    if row and gen.n > row[0] and not gen.cipher and memdb.meta(conn, 'own_started') != str(gen.n):
        raise ValueError(t('own_gen_unknown', machine=machine, path=gen.path))
    if (gen.cipher, gen.fingerprint) == (cipher, crypto.fingerprint(key) if key else None):
        if row and row[0] != gen.n:  # a start killed after its label, before its reset: what is marked out is not in this generation
            conn.execute('BEGIN IMMEDIATE')
            with conn:
                _restart(conn, machine, gen.n)
                _set_notes(conn, gen, 0, {})  # nothing in it is ours yet: whatever is there was put in by someone else
        if memdb.meta(conn, 'restart_share') != '1':
            if cipher:
                conn.execute("INSERT OR REPLACE INTO meta VALUES('own_sealed', '1')")  # an index from before the mark learns it here
            return gen
    if not key and gen.cipher and memdb.meta(conn, 'share_plain') != '1':
        raise ValueError(t('share_needs_join', machine=machine))
    unreadable = _refusal(gen, key, machine)
    if not unreadable:
        pull(gen)
    elif not gen.cipher:  # our own open history is never read either: the new generation holds what the index here has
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
    for seq, line in conn.execute('SELECT seq, line FROM outbox ORDER BY seq').fetchall():
        if size > BATCH_BYTES:
            break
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


def _write(gen, n, lines, machine, key, note=None):
    """Batch `n` of generation `gen` as a whole or not at all: written to a .tmp beside it (a cut leaves only that, and the next run writes
    it anew), then renamed. A finished batch is never overwritten. `note` gets the sha256 of the file before any of it is written."""
    final = os.path.join(gen.path, 'batch-%08d%s' % (n, crypto.EXT[gen.cipher]))
    tmp = final + '.tmp'
    with contextlib.suppress(FileNotFoundError):  # a planted name must not be written through: 'xb' below refuses whatever is left
        os.remove(tmp)
    if gen.cipher:  # by the generation, never by what came back: no gzip of plain lines under a sealed name
        data = crypto.seal(lines, gen.cipher, key, _aad(machine, gen, n))
    else:
        buf = io.BytesIO()
        with gzip.GzipFile(filename='', fileobj=buf, mode='wb', mtime=0) as gz:
            for line in lines:
                gz.write(line.encode('utf-8') + b'\n')
        data = buf.getvalue()
    if note:
        note(hashlib.sha256(data).hexdigest())
    with open(tmp, 'xb') as raw:
        raw.write(data)
        raw.flush()
        os.fsync(raw.fileno())
    if os.path.exists(final):  # os.rename replaces a file on POSIX; on Windows it refuses by itself
        raise FileExistsError(final)
    os.rename(tmp, final)


def _own_notes(conn, gen):
    """(base, {number: sha256}) of what this index wrote into generation `gen` of our folder, None when it noted nothing there yet. Anyone
    who can write an open share can put a batch into our folder too: only a batch noted here, or one of the history that was there before
    this index first read or wrote it (base and below), is ours to take in as ours."""
    o = json.loads(memdb.meta(conn, 'own_written') or 'null')
    return (o['base'], o['batches']) if isinstance(o, dict) and o.get('gen') == gen.n else None


def _set_notes(conn, gen, base, batches):
    conn.execute("INSERT OR REPLACE INTO meta VALUES('own_written', ?)", (json.dumps({'gen': gen.n, 'base': base, 'batches': batches}),))


def _note(conn, gen, machine, n, h):
    """Batch `n` of ours, sha256 `h`, is about to go out: noted before the file is there, so a run that dies before its mark still knows it
    on the next read of our folder. What our folder was read up to needs no note any more."""
    base, batches = _own_notes(conn, gen) or (n - 1, {})
    row = conn.execute('SELECT last_batch FROM peers WHERE machine = ? AND gen = ?', (machine, gen.n)).fetchone()
    batches = {k: v for k, v in batches.items() if int(k) > (row[0] if row else 0)}
    batches[str(n)] = h
    _set_notes(conn, gen, base, batches)


def _push(conn, gen, machine, key, digest, deadline, now, report):
    # the caller holds the sync lock, which keeps a second sync of this computer from taking the same batch number; the share is written
    # with no database lock held, and the write lock is taken only to mark what went out
    while now() < deadline:
        lines, ids, vec_ids, seqs = _collect(conn)
        if not lines:
            return
        n = max(_batches(gen.path, crypto.EXT[gen.cipher]), default=0) + 1
        model = memdb.meta(conn, 'embed_model')
        header = {'type': 'header', 'format': FORMAT, 'machine': machine, 'gen': gen.n, 'batch': n, 'model': model, 'dims': DIMS,
                  'digest': digest(model) if vec_ids and model else None, 'created': _now()}
        _write(gen, n, [_dumps(header)] + lines, machine, key, note=lambda h: _note(conn, gen, machine, n, h))
        conn.execute('BEGIN IMMEDIATE')
        try:
            # a record rebuilt since the collect (same id, other hash) was not what we sent: it stays unmarked and goes out again
            conn.executemany('UPDATE keys SET pushed = 1 WHERE id = ? AND hash = ?', ids)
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
    v = struct.unpack('<%df' % DIMS, vec)
    if not all(map(math.isfinite, v)):
        return False
    n = math.fsum(x * x for x in v)
    return n == 0 or abs(n - 1) < 1e-3

WROTE, HISTORY = 'wrote', 'history'  # what `_import` is told of a batch of our open folder


def _lines(data, peer, gen, n, key):
    """The lines and the header of batch `n` (its bytes `data`) of generation `gen` of `peer`, opened where it lies: a sealed one only with
    the key and the aad of that place, and the header must name the same. Raises on anything else."""
    lines = crypto.unseal(data, gen.cipher, key, _aad(peer, gen, n)) if gen.cipher else crypto.bounded_gunzip(data).decode('utf-8').split('\n')
    head = json.loads(lines[0])
    # a batch of before stage 5 has no `gen`: it is generation 0
    if not (isinstance(head, dict) and head.get('type') == 'header' and head.get('machine') == peer and head.get('batch') == n
            and head.get('gen', 0) == gen.n):
        raise ValueError(t('batch_header', machine=peer, n=n))
    return lines, head


def _import(conn, path, peer, gen, n, own, key, model, digest, report, check=None):
    """Take in one batch of generation `gen` in one transaction: a record, a vector or a forget that is here already changes nothing. Raises
    on anything broken, and then nothing of the batch is kept. `own`: of our folder; `check(n, data)`: whether a batch of our open folder is
    one we wrote (`_own_notes`): WROTE for one noted here, HISTORY for one of what was there before this index first read it. One of
    neither is taken in as another computer's would be: its forgets take only what came from our folder, and it marks nothing of ours as
    out. A forget of HISTORY is taken in here, so that a forgotten text does not come back into a fresh index from its transcripts, and its
    text (cls, hash) kept in meta.history_forgets: a fresh index (the temporary one too) cannot tell one planted there, and `indexdir.absorb`
    takes no forget of such a text into the main index, which read that history itself (by the text: `forget_text` puts the keys of every
    copy into `forgotten`, under convs the line never named). A text forgotten here before that line is not marked so: the owner's forget in a
    temporary index, or one the main index left in the home forgets file, still goes to the main index and out in a new generation. A
    `forget_open` line (such a forget sent again by `_restart`) is taken as from an open generation, sealed or not, and in a batch of ours
    as one of HISTORY."""
    data = _read(path, BATCH_FILE)  # whole before the write lock: a slow share must not hold the index
    verdict = WROTE if check is None else check(n, data)
    mine = own and bool(verdict)
    heard = []  # forgets of HISTORY
    lines, head = _lines(data, peer, gen, n, key)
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
                    if conn.execute('SELECT 1 FROM forgotten WHERE cls = ? AND hash = ?', (cls, h)).fetchone():
                        continue
                    row = conn.execute('SELECT id FROM keys WHERE conv = ? AND cls = ? AND hash = ? AND n = ?', (conv, cls, h, k)).fetchone()
                    if row:
                        if mine:  # ours, and in our batches already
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
                            if mine:
                                conn.execute('UPDATE keys SET vec_pushed = 1 WHERE id = ?', (rid,))
                            continue
                        conn.execute('DELETE FROM vecs WHERE chunk = ?', (rid,))  # a sentinel: the record failed to embed here
                        taking.add(rid)
                        if mine:
                            conn.execute('UPDATE keys SET vec_pushed = 1 WHERE id = ?', (rid,))
                    if not _sound(vec):  # the whole record goes to the embedder here, its sound parts too
                        conn.execute('DELETE FROM vecs WHERE chunk = ?', (rid,))
                        if mine:
                            conn.execute('UPDATE keys SET vec_pushed = 0 WHERE id = ?', (rid,))
                        taking.discard(rid)
                        refused.add(rid)
                        unsound.add(rid)
                        continue
                    conn.execute('INSERT OR REPLACE INTO vecs VALUES(?, ?, ?, ?)', (rid, o['part'], o['key'][0], vec))
                elif kind in ('forget', 'forget_open'):
                    conv, cls, h, k = o['key']
                    # forget_open: one we only read in our own open history and sent again (`_restart`); as from an open generation
                    if mine or gen.cipher and kind == 'forget':
                        # a text forgotten here before (the owner, the main index, a sealed computer) stays as trusted as it was
                        if (verdict == HISTORY or kind == 'forget_open') and not conn.execute(
                                'SELECT 1 FROM forgotten WHERE cls = ? AND hash = ?', (cls, h)).fetchone():
                            heard.append((cls, h))
                        memdb.forget_key(conn, conv, cls, h, k, push=False)
                        memdb.forget_text(conn, cls, h, push=False)  # our copies under other convs too
                    else:  # an open generation, or a forget_open: whoever can write to the share could have written it, so it takes only what came from there
                        memdb.forget_from(conn, peer, cls, h)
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
    if own and not mine:
        report['warnings'].append(t('own_batch_unconfirmed', machine=peer, n=n))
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
    if not key:
        return t('peer_needs_key', machine=peer)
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
        gen = gen or generation(machine_dir)
    except OSError as e:  # a share that hiccups: nothing is reset, the next sync tries again
        if not conn.execute('SELECT 1 FROM peers WHERE machine = ?', (peer,)).fetchone():
            return  # a folder we cannot list and never took in is no computer to show
        return _refuse(conn, peer, t('generation_unreadable', machine=peer, e='%s: %s' % (type(e).__name__, e)), report)
    names = _batches(gen.path, crypto.EXT[gen.cipher])
    prior = conn.execute('SELECT gen, last_batch FROM peers WHERE machine = ?', (peer,)).fetchone()
    error = _refusal(gen, key, peer)
    if error and not gen.cipher:  # never read, and nothing of it is marked here; named when another computer still writes it
        if names and not own:
            _refuse(conn, peer, error, report)
        return
    if own and not gen.cipher and _own_notes(conn, gen) is None:  # a sealed generation is written only by holders of the key
        # nothing noted for this generation (an index from before the notes, or one that read our folder but never wrote into it): what
        # this index read there is ours. Only a fresh one (no row of ours) takes what is there now as its history: it has nothing else to go by
        # (its forgets of that history stay in this index: `_import`)
        _set_notes(conn, gen, (prior[1] if prior[0] == gen.n else 0) if prior else max(names, default=0), {})
    if not names and not prior:
        return  # a folder of something else, or a computer that has pushed nothing yet: no computer to show
    if error:
        return _refuse(conn, peer, error, report)
    # a generation not read yet is read from its first batch, and the marks of the one before mean nothing in it
    conn.execute("INSERT INTO peers(machine, gen) VALUES(?, ?) ON CONFLICT(machine) DO UPDATE SET gen = excluded.gen, last_batch = 0, "
                 "skipped = '[]', error = NULL WHERE gen != excluded.gen", (peer, gen.n))
    last, skipped = conn.execute('SELECT last_batch, skipped FROM peers WHERE machine = ?', (peer,)).fetchone()
    skipped = set(json.loads(skipped))
    notes = _own_notes(conn, gen) if own and not gen.cipher else None
    check = notes and (lambda k, data: WROTE if notes[1].get(str(k)) == hashlib.sha256(data).hexdigest() else HISTORY if k <= notes[0] else None)
    error, n = None, last + 1
    while now() < deadline:
        if n in skipped:
            conn.execute('UPDATE peers SET last_batch = ? WHERE machine = ?', (n, peer))
        elif n in names:
            try:
                _import(conn, os.path.join(gen.path, names[n]), peer, gen, n, own, key, model, digest, report, check)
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
    known here (its name in any case) and only the batch it is stuck at: a typo must not skip a sound batch or invent a computer."""
    if not isinstance(n, int) or n < 1:
        raise ValueError(t('skip_batch_bad'))
    rows = conn.execute('SELECT machine, last_batch, skipped FROM peers').fetchall()
    row = next((r for r in rows if r[0].lower() == machine.lower()), None)
    if not row:
        raise ValueError(t('skip_batch_unknown', machine=machine, known=', '.join(sorted(r[0] for r in rows)) or '—'))
    machine, last, skipped = row[0], row[1] or 0, set(json.loads(row[2]) if row[2] else [])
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


def project_folder(key):
    """A folder name for a project key: readable, and unique by the hash at its end."""
    return (re.sub(r'[^0-9A-Za-z]+', '-', key).strip('-')[-60:] or 'home') + '-' + hashlib.sha1(key.encode('utf-8')).hexdigest()[:8]


def _facts(folder):
    try:
        return sorted(n for n in os.listdir(folder) if n.endswith('.md') and n.lower() != 'memory.md' and _real(os.path.join(folder, n), False))
    except FileNotFoundError:
        return []


def _memory_file(gen, machine, project, secret):
    """Path and aad of the one sealed memory file of `project` in an encrypted generation: its name says nothing, and the aad ties what is
    in it to that place, so a file moved under another project's name does not open."""
    name = crypto.opaque(secret, project)
    return os.path.join(gen.path, 'memory', name + crypto.EXT[gen.cipher]), '%s/%d/memory/%s' % (machine, gen.n, name)


def _read_facts(gen, machine, project, secret):
    """{name: bytes} of the facts `machine` shares for `project` in generation `gen`: a file per fact in an open one, a single sealed file in
    an encrypted one. The share is untrusted: a sealed file that is not what it says, or holds a name that is no fact file (one that leads
    out of the memory folder, MEMORY.md), is a ValueError and none of it is used."""
    if not gen.cipher:
        folder = os.path.join(gen.path, 'memory', project_folder(project))
        names = [] if _linked(folder) else _facts(folder)
        if len(names) > FACTS_MAX:
            raise ValueError(t('batch_too_big'))
        return {n: _read(os.path.join(folder, n)) for n in names}
    path, aad = _memory_file(gen, machine, project, secret)
    try:
        data = _read(path, MEMORY_FILE)
    except FileNotFoundError:
        return {}
    lines = crypto.unseal(data, gen.cipher, secret, aad)
    if len(lines) > FACTS_MAX + 1:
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
    """Whether the project `folder` of a computer's open memory, or its `memory` folder, is a link: it is not read, and `_write_facts` refuses it."""
    return any(os.path.lexists(p) and not _real(p, True) for p in (os.path.dirname(folder), folder))


def _write_facts(gen, machine, project, secret, facts):
    """Add `facts` ({name: bytes}) to those of `machine` for `project` in `gen`; the others stay. An encrypted generation has one file: it is
    read, extended and put back whole (tmp + replace), and only when that changes it."""
    if not gen.cipher:
        folder = os.path.join(gen.path, 'memory', project_folder(project))
        if _linked(folder):
            raise ValueError(t('share_link', path=folder))
        os.makedirs(folder, exist_ok=True)
        for name, data in facts.items():
            crypto.atomic_write(os.path.join(folder, name), data)
        return
    have = _read_facts(gen, machine, project, secret)
    merged = {**have, **facts}
    if merged == have:
        return
    path, aad = _memory_file(gen, machine, project, secret)
    if _linked(os.path.dirname(path)):
        raise ValueError(t('share_link', path=os.path.dirname(path)))
    os.makedirs(os.path.dirname(path), exist_ok=True)
    head = _dumps({'type': 'memory', 'machine': machine, 'gen': gen.n})
    crypto.atomic_write(path, crypto.seal([head] + [_dumps({'name': n, 'data': base64.b64encode(d).decode('ascii')}) for n, d in sorted(merged.items())],
                           gen.cipher, secret, aad))


def _pointer(name, data):
    """The line of MEMORY.md that points to a fact, in the form of Claude Code's auto-memory: its name and description from the frontmatter."""
    m = re.match(r'---\r?\n(.*?)\r?\n---', data.decode('utf-8', errors='replace'), re.S)
    front = dict(re.findall(r'^(\w+):[ \t]*(.*?)[ \t]*$', m.group(1), re.M)) if m else {}
    title = front.get('name') or name[:-3]
    return '- [%s](%s)' % (title, name) + (' — ' + front['description'] if front.get('description') else '')


def _fact_id(project, peer, name, h):
    return hashlib.sha1('\0'.join((project, peer, name, h)).encode('utf-8')).hexdigest()


def _accepted(conn, project, peer, name, h, data, sealed=False):
    """Whether the owner said yes to this version of a fact (from an open generation, or any with askSyncedFacts); one not asked about yet is noted as held."""
    k = 'fact:' + _fact_id(project, peer, name, h)
    row = conn.execute('SELECT value FROM meta WHERE key = ?', (k,)).fetchone()
    if not row:
        o = {'state': 'held', 'project': project, 'peer': peer, 'name': name, 'line': _pointer(name, data)[:300], 'sealed': sealed}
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


def sync_memory(conn, sync_dir, machine, peers, memory_dir, key, gens, secret, errors=None, ask_all=False):
    """Facts made on this computer go into its folder; facts of the other computers come into `memory_dir` when it lacks them. A file here
    is never overwritten unless it is a copy taken in earlier and left as it was; a fact the owner deleted after it came does not come back.
    `key` is the project's; `gens` holds the current generation of this computer and of each of `peers`, `secret` the encryption key or None.
    A computer whose generation we may not read (`_refusal`) is passed over, its batch pull told why; a memory file that cannot be read is an
    entry in `errors`, and none of its facts come in (ours is then not written over). `ask_all` (settings.askSyncedFacts): a fact from an
    encrypted generation waits for the owner's yes too, so a second computer that someone took over cannot write the first one's memory."""
    if not os.path.isdir(memory_dir):
        raise FileNotFoundError(t('memory_dir_missing', dir=memory_dir))
    errors = [] if errors is None else errors
    out = {'pushed': 0, 'pulled': 0, 'conflicts': 0}
    taken = {name: (src, src_name, h) for name, src, src_name, h in conn.execute(
        'SELECT name, source, src_name, hash FROM mem_files WHERE project = ?', (key,))}

    def read(gen, who):
        try:
            return _read_facts(gen, who, key, secret)
        except Exception as e:
            if _passing(e):
                raise
            errors.append({'where': 'memory', 'machine': who, 'error': t('memory_broken', machine=who, e='%s: %s' % (type(e).__name__, e))})

    def same(path, h):  # a local file too big to read is none of the text that came
        try:
            return _hash(_read(path)) == h
        except ValueError:
            return False

    mine, new = read(gens[machine], machine), {}
    if mine is not None:
        for name in _facts(memory_dir):
            # a copy from another computer is not ours to push: it would come back to where it came from
            if name in taken or any(name[:-3].endswith('--' + p) for p in peers):
                continue
            try:
                data = _read(os.path.join(memory_dir, name))
            except ValueError:  # one file over its limit is left out, not the whole memory sync
                errors.append({'where': 'memory', 'machine': machine, 'error': t('fact_too_big', path=os.path.join(memory_dir, name))})
                continue
            if mine.get(name) != data:
                new[name] = data
        if new:
            _write_facts(gens[machine], machine, key, secret, new)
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

                def held():  # from an open generation (any, with ask_all): waits in the share for the owner's yes; asked only for what would be written
                    return (ask_all or not gens[peer].cipher) and not _accepted(conn, key, peer, name, h, data, bool(gens[peer].cipher))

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
                    elif same(path, h):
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

                got = place(name)
                if got == 'busy':  # the same name holds other text here: the other computer's version goes beside it
                    out['conflicts'] += 1
                    got = place(name[:-3] + '--' + peer + '.md')
                out['pulled'] += got == 'written'
    if added:
        index = os.path.join(memory_dir, 'MEMORY.md')
        try:
            old = _read(index).decode('utf-8') if os.path.isfile(index) else ''
        except ValueError:
            errors.append({'where': 'memory', 'machine': machine, 'error': t('fact_too_big', path=index)})
            return out
        new = [_pointer(n, d) for n, d in added if '](%s)' % n not in old]
        if new:
            crypto.atomic_write(index, (old + ('\n' if old and not old.endswith('\n') else '') + '\n'.join(new) + '\n').encode('utf-8'))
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
        # mark was lost is marked now, and nothing that is out already goes out again; a batch we did not write counts as nobody's own
        pull = lambda g: _pull(conn, own, machine, True, key, model, digest_once, deadline, now, report, g)
        gen = _own_generation(conn, own, machine, cipher if key else None, key, pull)  # the one we write into, looked at once for pull and push
        if gen:
            pull(gen)
            _push(conn, gen, machine, key, digest_once, deadline, now, report)
        for peer in peers:
            _pull(conn, os.path.join(sync_dir, peer), peer, False, key, model, digest_once, deadline, now, report)
        if gen:  # after the pulls: a delete that fails (a file open on the other computer) must not stop them
            try:
                # a forget is an erase: once the new generation holds all of ours, the older ones (never read again) leave the share
                if memdb.meta(conn, 'restart_share') == 'old' and not pending(conn) and generation(own).n == gen.n:
                    for path in old_generations(own):
                        delete(path)
                    # only the value acted on: a forget during the deletes set '1', and its restart still has to come
                    conn.execute("DELETE FROM meta WHERE key = 'restart_share' AND value = 'old'")
                    conn.execute("DELETE FROM meta WHERE key = 'share_unfinished' AND value = 'old'")
            except (OSError, ValueError) as e:
                report['errors'].append({'where': 'cleanup', 'error': t('share_cleanup_failed', e='%s: %s' % (type(e).__name__, e))})
        if memory_dir and gen:  # none of it while our own new generation is blocked: where our facts would go is not decided yet
            gens = {machine: gen}
            for p in peers:
                with contextlib.suppress(OSError):  # a share that hiccups: the pull told, and that computer's facts wait for the next sync
                    gens[p] = generation(os.path.join(sync_dir, p))
            report['memory'] = sync_memory(conn, sync_dir, machine, peers, memory_dir, project_key(project_cwd or os.getcwd(), home), gens, key,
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
