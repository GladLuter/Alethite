"""/al-lessons suggest (roadmap 22): tool errors that came back in several conversations and that no lesson covers yet, grouped by their
text with paths, numbers and hashes taken out. Mechanical: SQL and regular expressions, no model and no network. The owner picks a group and
the agent of the chat writes the lesson with lesson_save; nothing is saved here but the keys of the groups the owner turned down.
/al-lessons share: one lesson as a block for the catalog form, printed only when it holds no path, project, computer or person."""
import collections
import hashlib
import json
import os
import re

import lessons
import memdb
from transcripts import MOD_TOOL_PREFIXES, project_key

KIND = 'error'
MIN_CONVS = 3
LIMIT = 10
KEY_CHARS = 160  # the end of an error decides its group: a traceback ends with the error itself
SIGNAL_CHARS = 40
SAMPLE_CHARS = 200
EXAMPLE_CHARS = 300
DISMISSED = 'suggest_dismissed'
DISMISSED_MAX = 500
FORM = 'https://github.com/GladLuter/Alethite/issues/new?template=lesson-suggestion.yml'

_HOLE = r'<(?:url|path|id|hash|time|n|s)>'
_PATH_RULES = (
    re.compile(r'(?:\b[A-Za-z]:[\\/]|\\\\)[^\s"\'<>|:*?]*'),  # C:\x, C:/x, \\host\share
    re.compile(r'~[\\/][^\s"\'<>|:*?]*'),
    re.compile(r'(?<![\w.<])[\w.-]+(?:\\[\w.-]+)+'),  # the rest of a Windows path after a space: Files\x\y.py
    re.compile(r'(?<![\w.<])/[\w.@+-]+(?:/[\w.@+-]*)+'),  # /usr/lib; a lone /tmp stays
    re.compile(r'(?<![\w.<])\.{1,2}/[\w.@+/-]*'),  # ./x, ../x/y
    re.compile(r'(?<![\w.<])[\w.@+-]+(?:/[\w.@+-]+){2,}|(?<![\w.<])[\w.@+-]+(?:/[\w.@+-]+)+\.[A-Za-z]\w{0,4}\b'),  # a/b/c, src/x.py; not and/or, HTTP/1.1
)
_CODE_BEFORE = re.compile(r'(?:HTTP(?:/[\d.]+)?|status|code|Error)[\s:=#]*$', re.I)


def _number(m):
    """A three-digit code after HTTP, status, code or Error stays (429 and 500 are two errors); any other number is a hole."""
    if len(m.group()) == 3 and m.group().isdigit() and _CODE_BEFORE.search(m.string, 0, m.start()):
        return m.group()
    return '<n>'


# in order: each later rule sees the holes of the earlier ones
RULES = (
    (re.compile(r'https?://\S+'), '<url>'),
    *((rx, '<path>') for rx in _PATH_RULES),
    (re.compile(r'\b[0-9a-fA-F]{8}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{12}\b'), '<id>'),
    (re.compile(r'\b\d{4}-\d{2}-\d{2}(?:[T ]\d{2}:\d{2}(?::\d{2}(?:\.\d+)?)?(?:Z|[+-]\d{2}:?\d{2})?)?\b'), '<time>'),
    (re.compile(r'\b(?=[0-9a-fA-F]*\d)(?=[0-9a-fA-F]*[a-fA-F])[0-9a-fA-F]{7,}\b'), '<hash>'),  # git, sha; a Windows 0x code has no word start and stays
    (re.compile(r'\'\\[uUx][0-9a-fA-F]{2,8}\'|"\\[uUx][0-9a-fA-F]{2,8}"'), '<s>'),  # the character a codec failed on: '\u2192'
    (re.compile(r'(?<!\w)"[^"\n]{41,}"(?!\w)|(?<!\w)\'[^\'\n]{41,}\'(?!\w)'), '<s>'),  # a short quoted name ('charmap', 'model') is what the error is about
    (re.compile(r'(?<![\w<.])(?<!0x)\d+(?:\.\d+)*(?![\w>])'), _number),
)
_SPACE = re.compile(r'\s+')
_HOLES = re.compile(_HOLE)
_WORDS = re.compile(r'\w+')
_KEY = re.compile(r'[0-9a-f]{16}')


def normalize(text):
    """The error as its group sees it: the tail of a cut one, paths, numbers, hashes, ids, times and long quoted strings as holes."""
    text = text.rsplit(' … ', 1)[-1]  # transcripts._error keeps the head and the tail of a long one
    for rx, hole in RULES:
        text = rx.sub(hole, text)
    return _SPACE.sub(' ', text).strip()


def _tail(s, n):
    """The last `n` characters of `s`, starting at a word."""
    if len(s) <= n:
        return s
    cut = s[-n:]
    return cut[cut.find(' ') + 1:] if ' ' in cut else cut


def key_of(norm):
    return hashlib.sha1(_tail(norm, KEY_CHARS).encode('utf-8')).hexdigest()[:16]


def signal_of(norm):
    """The longest piece without a hole, cut to its last SIGNAL_CHARS: None when no piece is long enough to tell this error from others."""
    pieces = [p.strip(' :;,.()[]{}=') for p in _HOLES.split(norm)]
    best = max(pieces, key=len, default='')
    best = _tail(best, SIGNAL_CHARS).strip(' :;,.()[]{}=')
    return best if len(best) >= lessons.TRIGGER_MIN and _WORDS.search(best) else None


def words(text):
    """As the index's tokenizer reads it (unicode61): words, any case. A phrase found here is a phrase FTS would find."""
    return [w.casefold() for w in _WORDS.findall(text)]


def has_phrase(text_words, phrase):
    p = words(phrase)
    n = len(p)
    return bool(n) and any(text_words[i:i + n] == p for i in range(len(text_words) - n + 1))


def dismissed(conn):
    try:
        out = json.loads(memdb.meta(conn, DISMISSED) or '[]')
    except ValueError:  # a broken value turns nothing down rather than stopping the list
        return []
    return [k for k in out if isinstance(k, str)] if isinstance(out, list) else []


def dismiss(conn, key):
    """Never suggest the group `key` again, on this computer (meta does not sync)."""
    if not _KEY.fullmatch(key or ''):
        raise ValueError(key)
    conn.execute('BEGIN IMMEDIATE')
    with conn:
        keys = [k for k in dismissed(conn) if k != key] + [key]
        conn.execute('INSERT OR REPLACE INTO meta VALUES(?, ?)', (DISMISSED, json.dumps(keys[-DISMISSED_MAX:])))
    return key


def _is_mod_tool(text):
    return text.startswith(MOD_TOOL_PREFIXES)


def _commands(conn, convs):
    """{conv: [(pos, text)]} of the tool calls of `convs`, by pos."""
    out = collections.defaultdict(list)
    convs = list(convs)
    for i in range(0, len(convs), 500):  # SQLite's limit on parameters
        part = convs[i:i + 500]
        for conv, pos, text in conn.execute("SELECT conv, pos, text FROM chunks WHERE kind = 'tool' AND conv IN (%s)" % ','.join('?' * len(part)), part):
            out[conv].append((pos, text))
    for v in out.values():
        v.sort()
    return out


def _before(calls, pos):
    """The last call before `pos`, or None."""
    best = None
    for p, text in calls:
        if p >= pos:
            break
        best = text
    return best


def catalog_added(entry, listed):
    """Is the catalog record among the saved lessons: a rule by its fix, a project lesson by its text (catalog-add saves both as they are)."""
    if entry['scope'] == 'all':
        return any(l['global'] and l['fix'] == entry['fix'] for l in listed)
    text = lessons.text_of({k: entry.get(k) for k in lessons.FIELDS})
    return any(l['text'] == text for l in listed)


def groups(conn, project, entries=(), listed=(), min_convs=MIN_CONVS, limit=LIMIT, examples=True, aliases=None):
    """The groups of errors of `project` (a list of project keys; None: every project) seen in `min_convs` conversations or more (a subagent
    is its main chat), not covered by a lesson in `listed` and not turned down, most conversations first: [{'key', 'sample', 'convs',
    'projects', 'last', 'command', 'catalog', 'examples'}]. `catalog` names a record of `entries` that covers the group and is not added yet;
    a group a record covers that is added is left out. With `project` None a lesson of one project covers only the chats of that project
    (and of a folder that reads it by `aliases`), and `min_convs` counts the chats left; a general lesson covers all. `examples`: two raw errors as the index keeps them (never across projects)."""
    rows = conn.execute("SELECT conv, pos, ts, text FROM chunks WHERE kind = 'error' AND " + memdb.IN_PROJECT, {'p': json.dumps(project)}).fetchall()
    parent = {c: p for c, p in conn.execute('SELECT conv, parent FROM convs')}
    projects = collections.defaultdict(set)
    for c, p in conn.execute('SELECT conv, project FROM conv_projects'):
        projects[c].add(p)
    found, seen = collections.defaultdict(list), set()
    for conv, pos, ts, text in rows:
        if (ts, text) in seen:  # a forked or resumed chat holds a copy of the old lines: it happened once
            continue
        if ts:
            seen.add((ts, text))
        norm = normalize(text)
        found[key_of(norm)].append((parent.get(conv) or conv, conv, pos, ts or '', text, norm))
    turned_down = set(dismissed(conn))
    picked = {k: v for k, v in found.items() if k not in turned_down and len({r[0] for r in v}) >= min_convs}
    calls = _commands(conn, {r[1] for v in picked.values() for r in v})
    texts = {l['id']: words(l['text']) for l in listed}
    readers = collections.defaultdict(set)  # {old folder: the folders that read its lessons too}
    for new, olds in (aliases or {}).items():
        for old in olds:
            readers[project_key(old)].add(project_key(new))
    out = []
    for key, recs in picked.items():
        cmds = [_before(calls.get(r[1], ()), r[2]) for r in recs]
        keep = [(r, c) for r, c in zip(recs, cmds) if not (c and _is_mod_tool(c))]  # an error of the mod's own tool is no lesson of the owner's
        mains = {r[0] for r, _ in keep}
        if len(mains) < min_convs:
            continue
        sample = collections.Counter(r[5] for r, _ in keep).most_common(1)[0][0]
        signal = signal_of(sample)
        if signal is None:
            continue
        common = collections.Counter(normalize(c) for _, c in keep if c).most_common(1)
        command = common[0][0] if common else None
        raw = next((c for _, c in keep if c and normalize(c) == command), None)
        errs = [words(r[4]) for r, _ in keep]
        cat = next((e for e in entries if any(has_phrase(w, s) for s in e['signals'] for w in errs)), None)
        cover = [l for l in listed if has_phrase(texts[l['id']], signal) or cat is not None and catalog_added(cat, [l])
                 or raw and len(l.get('trigger') or '') >= lessons.TRIGGER_MIN and l['trigger'].casefold() in raw.casefold()]
        if cover:
            if project is not None or any(l['global'] for l in cover):  # `listed` is then the lessons of this project and the general ones
                continue
            covered = {k for l in cover for p in projects.get(l['conv'], ()) for k in (p, *readers.get(p, ()))}
            keep = [(r, c) for r, c in keep if not projects.get(r[0], set()) & covered]
            mains = {r[0] for r, _ in keep}
            if len(mains) < min_convs:
                continue
        newest = sorted(keep, key=lambda rc: rc[0][3], reverse=True)
        out.append({'key': key, 'sample': sample[-SAMPLE_CHARS:], 'convs': len(mains),
                    'projects': len(set().union(*(projects.get(m, set()) for m in mains))), 'last': newest[0][0][3][:10],
                    'command': command[-SAMPLE_CHARS:] if command else None, 'catalog': cat['id'] if cat else None,
                    'examples': [r[4][:EXAMPLE_CHARS] for r, _ in newest[:2]] if examples else []})
    out.sort(key=lambda g: (g['convs'], g['last']), reverse=True)
    return out[:limit]


# ---- /al-lessons share

_EMAIL = re.compile(r'[\w.+-]+@[\w-]+\.[\w.-]+')


def leaks(conn, text, home=None):
    """What in `text` must not go to a public form: 'path', 'email', 'project', 'machine', 'user', 'hidden' (a secret the index hid)."""
    found = []
    if any(rx.search(text) for rx in _PATH_RULES):
        found.append('path')
    if _EMAIL.search(text):
        found.append('email')
    tw = words(text)
    names = {re.split(r'[\\/]', p.rstrip('\\/'))[-1] for (p,) in conn.execute('SELECT DISTINCT project FROM conv_projects') if p != lessons.GLOBAL}
    if any(len(n) >= 4 and has_phrase(tw, n) for n in names):
        found.append('project')
    machine = memdb.meta(conn, 'machine') or os.environ.get('COMPUTERNAME')
    machines = [machine, *(m for (m,) in conn.execute('SELECT machine FROM peers'))]  # the owner's other computers too
    if any(m and has_phrase(tw, m) for m in machines):
        found.append('machine')
    user = os.path.basename(os.path.normpath(home or os.path.expanduser('~')))
    if len(user) >= 3 and has_phrase(tw, user):
        found.append('user')
    if '[скрыто]' in text:
        found.append('hidden')
    return found


def share_block(lesson):
    """The block for the lesson form, English as the catalog is: kind, the text, what goes wrong without it."""
    f = lessons.fields_of(lesson['text'])
    kind = 'Rule for all projects (in every chat)' if lesson['global'] else 'Lesson of a project (when it fits a message)'
    text = f.get('fix', lesson['text']) if lesson['global'] else lesson['text']
    return '\n'.join(['Kind: ' + kind, '', 'The lesson:', text, '', 'What goes wrong without it:', f.get('symptom', '')]).rstrip() + '\n'
