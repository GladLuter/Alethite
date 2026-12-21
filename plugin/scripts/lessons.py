"""The lessons of stage 4: a past error and what it taught ("X fails because Y"), one record of kind 'lesson' in the index.
In the index, not in the auto-memory: the auto-memory goes into every request and grows with every pitfall, a lesson costs tokens only
when it fits, and the mod finds that out mechanically (the vectors of the owner's message, the trigger in a command), with no model call.
A lesson is a record like any other: it goes to the other computer in the batches, cg.py forget deletes it, it gets vectors, recall finds it."""
import datetime
import hashlib
import json
import re
import unicodedata

import memdb
import vectors
from redact import redact
from texts import t

KIND = 'lesson'
GLOBAL = '*'  # the project key of a lesson for every project; no real key looks like this
FIELDS = ('action', 'symptom', 'cause', 'fix', 'trigger')
_LABELS = {'action': 'Action', 'symptom': 'Symptom', 'cause': 'Cause', 'fix': 'Fix', 'trigger': 'Trigger'}  # one language on every computer
_LINE = re.compile(r'^(%s): (.*)$' % '|'.join(_LABELS.values()), re.M)
REQUIRED = ('action', 'symptom', 'cause')
FIELD_CHARS = 300
TRIGGER_MIN = 8  # a shorter one ("git", "rm") would stop every other command
# Anyone who can write an unencrypted share can plant a rule in our folder that reads back as ours. Such a rule still comes with keys.open = 1 (sync.py
# marks every item of a generation without a cipher), so the mod holds it until the owner's Yes (needsYes in register.tsx). With encryption the
# own_plain_forged check in sync.py closes it; shortcut: one key trusts every computer that holds it.
_SELECT = ("SELECT rowid, conv, pos, ts, text, (SELECT NULLIF(origin, (SELECT value FROM meta WHERE key = 'machine')) FROM keys WHERE id = chunks.rowid), (SELECT open FROM keys WHERE id = chunks.rowid), (SELECT hash FROM keys WHERE id = chunks.rowid) FROM chunks "  # our own batch read back is ours
           "WHERE rowid IN (SELECT id FROM keys WHERE cls = 'lesson' AND " + memdb.IN_PROJECT + ')')  # conv_projects, not conv_of: the project key may have been migrated


def conv_of(project):
    """One conversation of lessons per project, the same on every computer: the project key is the same there (stage 2)."""
    return 'lessons-' + hashlib.sha1(project.encode('utf-8')).hexdigest()[:12]


def text_of(fields):
    return '\n'.join('%s: %s' % (_LABELS[k], ' '.join(str(fields[k]).split())) for k in FIELDS if fields.get(k))


def fields_of(text):
    names = {v: k for k, v in _LABELS.items()}
    return {names[m.group(1)]: m.group(2) for m in _LINE.finditer(text)}


def _hidden(c):
    """A character that shows nothing: a format character (zero width, the BOM, a direction mark, a tag that can spell a hidden text) or a
    variation selector. A lesson goes back to the model in every chat it fits, and the owner who said yes to it could not see these; the
    mod's preview (lessons.ts, quote.HIDDEN) drops the same."""
    return unicodedata.category(c) == 'Cf' or '\ufe00' <= c <= '\ufe0f' or '\U000e0100' <= c <= '\U000e01ef'


def _clean(fields):
    """The fields as they are kept, or ValueError with what is wrong: the three that make a lesson, each at most FIELD_CHARS, and a trigger
    long enough to name one command and not every one."""
    out = {}
    for k in FIELDS:
        v = fields.get(k)
        if v is None or (isinstance(v, str) and not v.strip()):
            continue
        if not isinstance(v, str):
            raise ValueError(t('lesson_field_type', field=k))
        v = ' '.join(''.join(c for c in v if not _hidden(c)).split())
        out[k] = v if len(v) <= FIELD_CHARS else v[:FIELD_CHARS - 1] + '…'
    missing = [k for k in REQUIRED if k not in out]
    if missing:
        raise ValueError(t('lesson_missing', fields=', '.join(missing)))
    if 'trigger' in out and len(out['trigger']) < TRIGGER_MIN:
        raise ValueError(t('lesson_trigger_short', n=TRIGGER_MIN))
    return out


def _found(conn, conv, text):
    """The lesson of `conv` with exactly this text, as save returns one it already has (new: False), or None."""
    row = conn.execute('SELECT c.rowid, c.pos FROM keys k JOIN chunks c ON c.rowid = k.id WHERE k.conv = ? AND k.cls = ? AND k.hash = ? AND c.text = ?',
                       (conv, KIND, memdb.text_hash(text), text)).fetchone()
    return row and {'id': row[0], 'conv': conv, 'pos': row[1], 'text': text, 'new': False}


def saved_text(fields):
    """The text save keeps for these fields; ValueError as save gives it."""
    return redact(text_of(_clean(fields)))


def find(conn, project, fields):
    """The lesson of `project` that save would find for these fields (new: False), or None; nothing is written."""
    return _found(conn, conv_of(project), saved_text(fields))


def save(conn, project, fields, now=None):
    """Keep a lesson of `project`: {'id', 'conv', 'pos', 'text', 'new'}. The same text again changes nothing (new: False)."""
    fields = _clean(fields)
    if project == GLOBAL and 'fix' not in fields:
        raise ValueError(t('lesson_global_fix'))  # the mod shows its fix line as a rule, with no model call
    text = redact(text_of(fields))
    conv = conv_of(project)
    stamp = now or datetime.datetime.now(datetime.timezone.utc)
    ts = stamp.strftime('%Y-%m-%dT%H:%M:%S.') + '%03dZ' % (stamp.microsecond // 1000)
    conn.execute('BEGIN IMMEDIATE')
    with conn:
        h = memdb.text_hash(text)
        if conn.execute('SELECT 1 FROM forgotten WHERE cls = ? AND hash = ?', (KIND, h)).fetchone():  # every other computer would skip it
            raise ValueError(t('lesson_forgotten'))
        found = _found(conn, conv, text)
        if found:
            return found
        # milliseconds, not a counter: two computers that each save a lesson must not give two different lessons one pos (forget takes a pos)
        last = conn.execute('SELECT max(c.pos) FROM keys k JOIN chunks c ON c.rowid = k.id WHERE k.conv = ?', (conv,)).fetchone()[0] or 0
        pos = max(int(stamp.timestamp() * 1000), last + 1)
        conn.execute('INSERT INTO convs VALUES(?, ?, ?, ?) ON CONFLICT(conv) DO UPDATE SET last_ts = max(last_ts, excluded.last_ts)', (conv, '', ts, ts))
        conn.execute('INSERT OR IGNORE INTO conv_projects VALUES(?, ?)', (conv, project))
        n = conn.execute('SELECT count(*) FROM keys WHERE conv = ? AND cls = ? AND hash = ?', (conv, KIND, h)).fetchone()[0]
        rid = conn.execute('INSERT INTO chunks(text, conv, pos, ts, kind) VALUES(?, ?, ?, ?, ?)', (text, conv, pos, ts, KIND)).lastrowid
        conn.execute('INSERT INTO keys(id, conv, cls, hash, n) VALUES(?, ?, ?, ?, ?)', (rid, conv, KIND, h, n))
    return {'id': rid, 'conv': conv, 'pos': pos, 'text': text, 'new': True}


def listing(conn, project):
    """The lessons of `project` (None: all; else a list of project keys), newest first: {'id', 'conv', 'pos', 'ts', 'text', 'trigger', 'fix', 'global', 'from', 'open', 'hash'}."""
    rows = conn.execute(_SELECT + ' ORDER BY pos DESC', {'p': json.dumps(project)}).fetchall()  # not ts: two lessons of one millisecond tie
    return [{'id': rid, 'conv': conv, 'pos': pos, 'ts': ts, 'text': text, 'trigger': f.get('trigger'), 'fix': f.get('fix'),
             'global': conv == conv_of(GLOBAL), 'from': origin, 'open': bool(opened), 'hash': h}  # open: read from an open generation, held until yes; the answer is kept by conv and hash
            for rid, conv, pos, ts, text, origin, opened, h in rows for f in (fields_of(text),)]


def embed_one(conn, rowid, model, embed_fn=vectors.ollama_embed):
    """Vectors for one new lesson at once, so the next message can find it; nothing when the index holds another model's vectors
    (the next embed run takes it) or Ollama does not answer (the same). 'ok' or why not."""
    try:
        vectors._np()
        if memdb.meta(conn, 'embed_model') != model:
            return t('no_model_vectors', model=model, have=memdb.meta(conn, 'embed_model') or t('nothing'))
        row = conn.execute('SELECT rowid, text FROM chunks WHERE rowid = ?', (rowid,)).fetchone()
        stored = vectors._embed([row], model, lambda texts, m: embed_fn(texts, m, timeout=10), 16)
        conn.execute('BEGIN IMMEDIATE')
        with conn:
            conn.executemany(vectors._STORE, stored)
        return 'ok'
    except Exception as e:
        return str(e) or type(e).__name__


def match(conn, text, project, model, min_score, limit=2, embed_fn=vectors.ollama_embed, timeout=5):
    """The lessons of `project` whose vectors are closest to `text` (the owner's message), at least `min_score` (cosine), best first:
    ([{'id', 'conv', 'pos', 'text', 'open', 'hash', 'score'}], 'ok' or why there was no looking). No lessons with vectors, no call to Ollama at all."""
    known = {r['id']: r for r in listing(conn, project)}
    if not known:
        return [], 'ok'
    try:
        np = vectors._np()
        if memdb.meta(conn, 'embed_model') != model:
            return [], t('no_model_vectors', model=model, have=memdb.meta(conn, 'embed_model') or t('nothing'))
        rows = [r for part in memdb.parts(known) for r in conn.execute(
            'SELECT chunk, vec FROM vecs WHERE length(vec) = ? AND chunk IN (%s)' % ','.join('?' * len(part)), [4 * vectors.DIMS, *part])]
        if not rows:
            return [], 'ok'
        q = np.frombuffer(vectors.pack(embed_fn([vectors.QUERY_PREFIX + text[:2000]], model, timeout=timeout)[0]), dtype='float32')
    except Exception as e:
        return [], str(e) or type(e).__name__
    best = {}
    for rid, vec in rows:
        best[rid] = max(best.get(rid, -1.0), float(np.frombuffer(vec, dtype='float32') @ q))
    found = sorted((rid for rid in best if best[rid] >= min_score), key=best.__getitem__, reverse=True)[:limit]
    return [{**{k: known[rid][k] for k in ('id', 'conv', 'pos', 'text', 'open', 'hash')}, 'score': round(best[rid], 3)} for rid in found], 'ok'
