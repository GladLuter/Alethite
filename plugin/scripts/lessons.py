"""The lessons of stage 4: a past error and what it taught ("X fails because Y"), one record of kind 'lesson' in the index.
In the index, not in the auto-memory: the auto-memory goes into every request and grows with every pitfall, a lesson costs tokens only
when it fits, and the mod finds that out mechanically (the vectors of the owner's message, the trigger in a command), with no model call.
A lesson is a record like any other: it goes to the other computer in the batches, cg.py forget deletes it, it gets vectors, recall finds it."""
import datetime
import hashlib
import json
import os
import re
import time
import unicodedata

import memdb
import vectors
from redact import for_cut, redact
from texts import t
from transcripts import cwds, lp, project_key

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
        out[k] = v if len(v) <= FIELD_CHARS else for_cut(v, FIELD_CHARS - 1)
        if len(out[k]) > FIELD_CHARS:
            out[k] = out[k][:FIELD_CHARS - 1] + '…'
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


def forgotten(conn, fields):
    """Whether save would refuse these fields as forgotten."""
    return conn.execute('SELECT 1 FROM forgotten WHERE cls = ? AND hash = ?', (KIND, memdb.text_hash(saved_text(fields)))).fetchone() is not None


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
        gone = conn.execute('SELECT max(at) FROM dropped WHERE conv = ?', (conv,)).fetchone()[0] or 0
        pos = max(int(stamp.timestamp() * 1000), last + 1, gone + 1)  # past every drop, or the other computer would take it for the deleted one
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


# ---- the trigger in a command, and how wide a trigger is. `bare` and `stops` are the twins of lessons.ts (the mod's stop): one table of
# cases, plugin/tests/trigger-cases.ts, is read by the tests of both.
_RUNS_CODE = re.compile(r'(?:^|[\s;&|(/\\])(?:python[\d.]*|py|node|bash|sh|pwsh|powershell|perl|ruby)(?:\.exe)?["\']?(?=[\s;&|)<]|$)', re.I)
_CODE_FLAG = re.compile(r'\s-(?:c|lc|e|command)[ \t]+\Z', re.I)
_SSH = re.compile(r'(?:^|[\s/\\(])ssh(?:\.exe)?[ \t]+(?:.*[ \t])?[^-\s]\S*[ \t]+\Z', re.I)
_IS_PATH = re.compile(r'(?:[A-Za-z]:|[/\\~$.])')
_HEREDOC = re.compile(r'<<(-?)[ \t]*(["\']?)\\?([A-Za-z_][A-Za-z0-9_.-]*)\2')
_HERESTRING = re.compile(r'@(["\'])[ \t]*\r?\n')
_SUBSTITUTED = re.compile(r'"\$\([^"\n]{0,80}<<')  # "$(cat <<'EOF' …)": a commit message, no path for all its `$`
_SPECIAL = re.compile(r'[\\`#@<\n"\')]')  # between these a command is copied as it is: a long one must not be walked a character at a time


def bare(s, depth=0, quotes=False, lost=None):
    """The command as a shell runs it: comments, here-document bodies and quoted texts out. What an interpreter reads (a body, the string
    after -c, a command for ssh) is code and stays.
    `quotes`: every quoted string stays, as written; else `lost` (a list) is given an entry when one is dropped."""
    out, pending, substitutions, i, n = [], [], 0, 0, len(s)
    line = [0, -1, False]  # start, end, does it run an interpreter

    def body(text):
        return bare(text, depth + 1, quotes, lost) if depth < 3 else text

    def runs(i):
        if i > line[1]:
            end = s.find('\n', i)
            line[:] = s.rfind('\n', 0, i) + 1, n if end < 0 else end, False
            line[2] = bool(_RUNS_CODE.search(s[line[0]:line[1]]))
        return line[2]

    def is_code(i):  # shortcut: 300 characters back are looked at, a longer call before its quote is not taken for one
        before = s[max(0, i - 300):i]
        flag = _CODE_FLAG.search(before[-20:])
        if not flag and 'ssh' not in before:
            return False
        part = before[max(before.rfind(c) for c in ';&|\n') + 1:]
        return bool((_RUNS_CODE if flag else _SSH).search(part))

    while i < n:
        special = _SPECIAL.search(s, i)
        if not special:
            out.append(s[i:])
            break
        out.append(s[i:special.start()])
        i = special.start()
        c, nxt = s[i], s[i + 1:i + 2]
        if c in '\\`' and nxt and nxt in (c, '"', "'", '#', '<'):
            out.append(c + nxt)
            i += 2
        elif c == '#' and (i == 0 or s[i - 1].isspace() or s[i - 1] in ';&|(\ufeff'):
            end = s.find('\n', i)
            i = n if end < 0 else end
        elif c == '@' and (m := _HERESTRING.match(s, i)):
            quote, start = m.group(1), m.end()
            found = s.find('\n%s@' % quote, start - 1)
            end = n if found < 0 else found
            after = n if found < 0 else s.find('\n', found + 1)
            keep = runs(i) or _RUNS_CODE.search(s[end + 3:n if after < 0 else after])  # `'@ | python -` runs it too
            out.append('@%s\n%s%s' % (quote, body(s[start:end]) if keep else '', '' if found < 0 else '\n%s@' % quote))
            i = n if found < 0 else found + 3
        elif s.startswith('<<<', i):
            out.append('<<<')
            i += 3
        elif c == '<' and (m := _HEREDOC.match(s, i)):
            pending.append((m.group(1) == '-', m.group(3), runs(i)))
            out.append(m.group() if quotes else m.group().replace('"', '').replace("'", ''))
            i = m.end()
        elif c == '\n' and pending:
            out.append(c)
            i += 1
            for dash, word, keep in pending:
                start, end = i, n
                while i < n:
                    stop = s.find('\n', i)
                    stop = n if stop < 0 else stop
                    text = s[i:stop]
                    if (text.lstrip('\t') if dash else text).rstrip() == word:
                        end, i = i, stop + 1
                        break
                    i = stop + 1
                if keep:
                    out.append(body(s[start:end]))
            pending = []
        elif c == '"' and _SUBSTITUTED.match(s, i):
            substitutions += 1
            if quotes:
                out.append(c)
            i += 1
        elif c == ')' and nxt == '"' and substitutions:
            substitutions -= 1
            out.append(')"' if quotes else c)
            i += 2
        elif c in '"\'':
            if c == "'":
                j = s.find(c, i + 1)
            else:
                j = i + 1
                while j < n and s[j] != c:
                    j += 2 if s[j] in '\\`' else 1
            if j < 0 or j >= n:
                out.append(s[i:])  # never closed: a doubt, the rest stays as it is
                break
            text = s[i + 1:j]
            if is_code(i):
                out.append(c + body(text) + c if quotes else body(re.sub(r'[\\`]"', '"', text) if c == '"' else text))
            elif quotes:
                out.append(s[i:j + 1])
            elif not re.search(r'\s', text) or _IS_PATH.match(text):
                out.append(text)
            elif lost is not None:
                lost.append(True)
            i = j + 1
        else:
            out.append(c)
            i += 1
    return ''.join(out)


def _matcher(trigger):
    """f(command) -> does `trigger` stop it, and the plain words of the trigger, longest first, to look for in raw bytes before a line is parsed ([b''] when it has none)."""
    lost = []
    t = bare(trigger, lost=lost).strip()
    cleaned = bool(lost) or len(t) >= TRIGGER_MIN  # a lost quoted text: as written, against the command with its quotes
    t = (t if cleaned and not lost else trigger).lower()
    words = sorted(set(re.findall(r'[a-z0-9_-]+', t)), key=len, reverse=True) or ['']  # these stand in a transcript's JSON as they are
    return lambda command: t in (bare(command, quotes=bool(lost)) if cleaned else command).lower(), [w.encode('ascii') for w in words]


def stops(command, trigger):
    return _matcher(trigger)[0](command)


WIDE_CHATS = 5  # a trigger that would have stopped commands in more chats than this is not saved
WIDTH_DAYS = 14
WIDTH_SECONDS = 5


def _transcripts(projects, since):
    """(mtime, chat id, path) of the transcripts written since `since`, subagents' too, newest first."""
    found = []
    for root, _, names in os.walk(lp(projects)):
        parts = os.path.relpath(root, lp(projects)).split(os.sep)  # <project> or <project>/<chat>/subagents/...
        for name in names:
            if not name.endswith('.jsonl'):
                continue
            path = os.path.join(root, name)
            try:
                mtime = os.path.getmtime(path)
            except OSError:
                continue
            if mtime >= since:
                found.append((mtime, parts[1] if len(parts) > 1 else name[:-6], path))
    return sorted(found, reverse=True)


def _lines_with(path, words):
    """The lines of a transcript that hold every one of `words` (lower case bytes) in any case: a jump from hit to hit, far quicker than a read by lines."""
    try:
        with open(path, 'rb') as f:
            data = f.read()  # shortcut: the whole file at once, fine for transcripts of hundreds of MB; read in blocks if they outgrow memory
    except OSError:
        return
    low = data.lower()
    i = low.find(words[0])
    while 0 <= i < len(data):
        end = low.find(b'\n', i)
        end = len(data) if end < 0 else end
        start = low.rfind(b'\n', 0, i) + 1
        if all(low.find(w, start, end) >= 0 for w in words[1:]):
            yield data[start:end]
        i = low.find(words[0], end + 1)


def width(projects, keys, trigger, seconds=WIDTH_SECONDS, now=None):
    """How many Bash and PowerShell commands of the last WIDTH_DAYS days `trigger` would have stopped, of the project `keys` (None: all),
    as the transcripts on disk tell: {'commands', 'chats', 'wide', 'partial' (the time ran out: at least so many), 'example'}."""
    deadline = time.monotonic() + seconds
    now = time.time() if now is None else now
    since = now - WIDTH_DAYS * 86400
    day = datetime.datetime.fromtimestamp(since, datetime.timezone.utc).strftime('%Y-%m-%dT%H:%M:%S')
    matches, words = _matcher(trigger)
    seen, chats, example, partial, in_keys, of_chat = set(), set(), None, False, {}, {}

    def ours(cwd):
        if cwd not in in_keys:
            in_keys[cwd] = bool(cwd) and project_key(cwd) in keys
        return in_keys[cwd]

    def ours_chat(chat, path):  # the chat's project, as the index has it: any folder its main transcript was in
        if chat not in of_chat:
            main = os.path.join(lp(projects), os.path.relpath(path, lp(projects)).split(os.sep)[0], chat + '.jsonl')
            of_chat[chat] = any(ours(c) for c in cwds(main))
        return of_chat[chat]

    for _, chat, path in _transcripts(projects, since):
        for raw in _lines_with(path, words):
            if time.monotonic() > deadline:
                break
            if b'"tool_use"' not in raw:
                continue
            try:
                o = json.loads(raw)
                if (o.get('timestamp') or day) < day:
                    continue
                if keys is not None and not (ours(o.get('cwd') or '') or ours_chat(chat, path)):
                    continue
                for block in o['message']['content']:
                    if not (isinstance(block, dict) and block.get('type') == 'tool_use' and block.get('name') in ('Bash', 'PowerShell')):
                        continue
                    command = block['input'].get('command')
                    if block['id'] in seen or not isinstance(command, str) or not matches(command):  # a resumed chat holds copies
                        continue
                    seen.add(block['id'])
                    chats.add(chat)
                    example = example or command
            except (ValueError, KeyError, TypeError, AttributeError):
                continue
        if time.monotonic() > deadline:
            partial = True
            break
    if example is not None:
        example = redact(' '.join(example.split()))  # before the cut: a half of a secret would not be known for one
        example = example if len(example) <= 160 else example[:159] + '…'
    return {'commands': len(seen), 'chats': len(chats), 'wide': len(chats) > WIDE_CHATS, 'partial': partial, 'example': example}


def trigger_of(fields):
    """The trigger as save would keep it, or None."""
    try:
        return fields_of(saved_text(fields)).get('trigger')
    except ValueError:  # lesson-save says what is wrong with the fields
        return None
