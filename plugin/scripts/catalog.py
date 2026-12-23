"""The catalog of recommended lessons (roadmap 20): plugin/catalog/lessons.json, checked, the price of each record as the chat counts it,
the pages CATALOG.md built from it, and how often its signals show up in this computer's index. Nothing here goes to the model: a lesson
reaches a chat only through /al-lessons add, which the owner types (or says Yes to).
`python catalog.py page` writes CATALOG.md, CATALOG.ru.md and CATALOG.uk.md into the repository root."""
import json
import math
import os
import re
import sys

import lessons
from redact import redact

PATH = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), 'catalog', 'lessons.json')
CATEGORIES = ('all', 'python', 'js', 'rust', 'ml', 'windows', 'git', 'docs')
SCOPES = ('all', 'project')
LANGS = ('en', 'ru', 'uk')
SIGNALS_MAX = 3
RULE_CHARS = 300  # as in lessons.ts: one rule of the system prompt section
LESSON_CHARS = 600  # as in lessons.ts: one lesson in the hidden context
_MARKS = re.compile(r'\[/?(?:al|cg)-lessons\]')
_WORD = re.compile(r'[^\W_]')


def _plain(text):
    """lessons.ts `plain`: one line, the marks the index cuts out removed until none is left."""
    t, u = ' | '.join(text.split('\n')), None
    while u != t:
        u, t = t, _MARKS.sub('', t)
    return t


def _clip(s, n):
    return s if len(s) <= n else s[:n - 1] + '…'


def tokens_of(chars):
    """lessons.ts `tokensOf`: Math.round, not Python's round half to even."""
    return max(1, math.floor(chars / 3.5 + 0.5))


def text_of(e):
    """What the mod shows the model for this record: the rule (fix), or the lesson text lessons.save keeps (without redact: the catalog holds no secrets)."""
    return e['fix'] if e['scope'] == 'all' else lessons.text_of(e)


def tokens(e):
    """Its price as the chat counts it: ruleTokens for a rule, the `- ` line of lessonContext for a project lesson. lessons.test.ts pins the same prices."""
    return tokens_of(len('- ' + _clip(_plain(text_of(e)), RULE_CHARS if e['scope'] == 'all' else LESSON_CHARS)))


def _check(e, seen):
    """Why the record is wrong, or None."""
    rid = e.get('id')
    if not isinstance(rid, str) or not re.fullmatch(r'[a-z0-9]+(?:-[a-z0-9]+)*', rid):
        return 'bad id %r' % (rid,)
    if rid in seen:
        return 'id used twice'
    if e.get('category') not in CATEGORIES:
        return 'unknown category %r' % (e.get('category'),)
    if e.get('scope') not in SCOPES:
        return 'unknown scope %r' % (e.get('scope'),)
    need = ('fix',) if e['scope'] == 'all' else lessons.REQUIRED
    missing = [k for k in need if not (isinstance(e.get(k), str) and e[k].strip())]
    if missing:
        return 'missing ' + ', '.join(missing)
    for k in lessons.FIELDS:
        v = e.get(k)
        if v is None:
            continue
        if not isinstance(v, str) or len(v) > lessons.FIELD_CHARS or v != ' '.join(v.split()):
            return '%s: one line of at most %d characters' % (k, lessons.FIELD_CHARS)
        if not v.isascii():  # the model reads English; and Python and TS count the length the same only for ASCII
            return '%s: not ASCII' % k
    if redact(lessons.text_of(e)) != lessons.text_of(e):  # a record of the catalog is the text that is kept
        return 'saving would mask part of its text'
    if e['scope'] == 'all' and any(e.get(k) for k in ('action', 'symptom', 'cause', 'trigger')):
        return 'a rule keeps only fix'
    if e.get('trigger') is not None and len(e['trigger']) < lessons.TRIGGER_MIN:
        return 'trigger shorter than %d characters' % lessons.TRIGGER_MIN
    why = e.get('why')
    if not isinstance(why, dict) or set(why) != set(LANGS) or not all(isinstance(why[l], str) and why[l].strip() and '\n' not in why[l] for l in LANGS):
        return 'why needs one line in each of %s' % ', '.join(LANGS)
    if any('—' in why[l] for l in LANGS):
        return 'why: no long dash'
    sig = e.get('signals')
    if not isinstance(sig, list) or not 1 <= len(sig) <= SIGNALS_MAX:
        return '1 to %d signals' % SIGNALS_MAX
    for s in sig:
        if not isinstance(s, str) or len(s) < lessons.TRIGGER_MIN or not _WORD.search(s):
            return 'signal %r: at least %d characters with a word in it' % (s, lessons.TRIGGER_MIN)
    extra = set(e) - {'id', 'category', 'scope', 'why', 'signals', *lessons.FIELDS}
    if extra:
        return 'unknown keys ' + ', '.join(sorted(extra))
    return None


def load(path=PATH):
    """The records, checked: ValueError names the first wrong one."""
    with open(path, encoding='utf-8') as f:
        entries = json.load(f)['lessons']
    seen = set()
    for i, e in enumerate(entries):
        why = _check(e, seen) if isinstance(e, dict) else 'not an object'
        if why:
            raise ValueError('lessons.json, record %d (%s): %s' % (i + 1, e.get('id') if isinstance(e, dict) else '?', why))
        seen.add(e['id'])
    return entries


def find(entries, rid):
    return next((e for e in entries if e['id'] == rid), None)


# Both counts, the exact one and the one by meaning, read the same records: what went wrong (tool errors) and what the owner said about it.
# Claude's own words would count its own guesses; a saved lesson would count itself; a tool call is no memory.
COUNT_KINDS = ('error', 'owner')
# a forked or resumed chat holds a copy of the old lines: the records of one time and text are one, the first one's chat
_FIRST = "GROUP BY ts, text, CASE WHEN ts = '' THEN rowid END"
# A record that names the catalog record's id is talk about the catalog, not the problem (an id often holds its own signal).
_MATCH = ("SELECT DISTINCT COALESCE(NULLIF(c.parent, ''), m.conv), p.project FROM "
          "(SELECT DISTINCT conv FROM (SELECT conv, MIN(rowid) FROM chunks WHERE chunks MATCH :q AND kind IN %s AND instr(lower(text), :id) = 0 " + _FIRST + ")) m "
          "LEFT JOIN convs c ON c.conv = m.conv "
          "LEFT JOIN conv_projects p ON p.conv = COALESCE(NULLIF(c.parent, ''), m.conv)") % (COUNT_KINDS,)


def match_query(signals):
    """One FTS5 query: each signal as a phrase (the index's tokenizer splits it), any of them."""
    return ' OR '.join('"%s"' % s.replace('"', '""') for s in signals)


def matched(conn, entries):
    """{id: set of conversations}: the main chats (a subagent counts as its main chat) whose records hold one of the record's signals.
    Mechanical: words of the index, no model, no network, nothing written."""
    return {e['id']: {row[0] for row in conn.execute(_MATCH, {'q': match_query(e['signals']), 'id': e['id']})} for e in entries}


def _projects(conn, convs):
    """How many projects the conversations of the set belong to."""
    convs, found = list(convs), set()
    for i in range(0, len(convs), 500):
        part = convs[i:i + 500]
        found.update(r[0] for r in conn.execute('SELECT DISTINCT project FROM conv_projects WHERE conv IN (%s)' % ','.join('?' * len(part)), part))
    return len(found)


def match(conn, entries, sets=None):
    """{id: {'convs', 'projects'}}: how many conversations and projects hold one of the record's signals. `sets`: what matched() gave."""
    sets = matched(conn, entries) if sets is None else sets
    return {e['id']: {'convs': len(sets[e['id']]), 'projects': _projects(conn, sets[e['id']])} for e in entries}


# ---- the fuzzy count (roadmap 23): records whose meaning is close to the record's, beside the exact words

FUZZY_MIN = 0.55  # cosine of embeddinggemma at 256 numbers; a guess until it is measured on a real index
FUZZY_BLOCK = 50000  # vectors read at a time: a large index must not sit in memory at once
_FUZZY_ROWS = ("SELECT v.vec, COALESCE(NULLIF(c.parent, ''), v.conv), ch.text FROM vecs v JOIN chunks ch ON ch.rowid = v.chunk "
               "LEFT JOIN convs c ON c.conv = v.conv WHERE ch.kind IN %s AND length(v.vec) = :n "
               "AND ch.rowid IN (SELECT MIN(rowid) FROM chunks WHERE kind IN %s " + _FIRST + ")") % (COUNT_KINDS, COUNT_KINDS)


def queries_of(e):
    """The texts a record is looked for by: what goes wrong (a rule has only its fix), then why it matters in each language."""
    return [e.get('symptom') or e['fix']] + [e['why'][l] for l in LANGS]


def fuzzy(conn, entries, model, exact, embed_fn=None, timeout=10):
    """({id: {'convs', 'projects'}}, None) or (None, why): the conversations with an error or an owner message close in meaning to one of
    the record's texts, less those the exact count already has (`exact`: what matched() gave). One call to Ollama for every record.
    Whatever goes wrong (no numpy, Ollama down, vectors of another model) leaves the exact count alone and says why."""
    import memdb
    import vectors
    from texts import t
    try:
        np = vectors._np()
        have = memdb.meta(conn, 'embed_model')
        if have != model:
            raise LookupError(t('no_model_vectors', model=model, have=have or t('nothing')))
        texts = [vectors.QUERY_PREFIX + q for e in entries for q in queries_of(e)]
        got = (embed_fn or vectors.ollama_embed)(texts, model, timeout=timeout)
        if len(got) != len(texts):
            raise RuntimeError(t('wrong_count', got=len(got), want=len(texts)))
        qs = np.frombuffer(b''.join(vectors.pack(v) for v in got), dtype='float32').reshape(len(texts), vectors.DIMS)
        n = len(queries_of(entries[0])) if entries else 0
        found = [set() for _ in entries]
        cur = conn.execute(_FUZZY_ROWS, {'n': 4 * vectors.DIMS})
        while True:
            rows = cur.fetchmany(FUZZY_BLOCK)
            if not rows:
                break
            m = np.frombuffer(b''.join(r[0] for r in rows), dtype='float32').reshape(len(rows), vectors.DIMS)
            best = (m @ qs.T).reshape(len(rows), len(entries), n).max(axis=2)  # a record's score: its closest text
            for i, j in zip(*np.nonzero(best >= FUZZY_MIN)):
                if entries[j]['id'] not in rows[i][2].lower():
                    found[j].add(rows[i][1])
    except Exception as e:
        return None, str(e) or type(e).__name__
    out = {}
    for e, convs in zip(entries, found):
        convs -= exact.get(e['id'], set())
        out[e['id']] = {'convs': len(convs), 'projects': _projects(conn, convs)}
    return out, None


# ---- the pages

PAGE = {
    'en': {
        'switch': '**English** · [Русский](CATALOG.ru.md) · [Українська](CATALOG.uk.md)',
        'title': '# Alethite lessons catalog',
        'intro': ['Ready lessons for Claude Code with Alethite. A lesson comes back to the agent only where it fits, so a mistake from one chat does not repeat in the next. Pick the ones you miss.',
                  'In Claude Code, `/al-lessons catalog` shows this list with how often each problem came up in your own chats (counted on your computer, nothing is sent). `/al-lessons catalog why <number>` shows where. `/al-lessons add <name>` adds a lesson and tells its price.',
                  'Have a lesson that saved you time? `/al-lessons share <pos>` prints it ready for the form. Send it with the [lesson form](https://github.com/GladLuter/Alethite/issues/new?template=lesson-suggestion.yml).'],
        'categories': {'all': 'For all projects', 'python': 'Python', 'js': 'JavaScript', 'rust': 'Rust', 'ml': 'Machine learning and numbers', 'windows': 'Windows', 'git': 'Git and GitHub', 'docs': 'Documents'},
        'rule': 'rule for all projects', 'lesson': 'project lesson',
        'rule_cost': '≈{n} {tokens} in every chat', 'lesson_cost': '≈{n} {tokens} when it fits', 'tokens': ('token', 'tokens', 'tokens'),
        'without': 'Without it', 'text': 'Text', 'trigger': 'Stops a command that holds', 'add': 'Add',
        'agent': 'Or ask your agent', 'agent_rule': 'Save a rule for all projects: {text}', 'agent_lesson': 'Save a lesson for this project: {text}',
        'tool_rule': '(lesson_save, scope all)', 'tool_lesson': '(lesson_save)', 'quotes': ('"', '"'),
    },
    'ru': {
        'switch': '[English](CATALOG.md) · **Русский** · [Українська](CATALOG.uk.md)',
        'title': '# Каталог уроков Alethite',
        'intro': ['Готовые уроки для Claude Code с Alethite. Урок возвращается к агенту только там, где он к месту, и ошибка из одного чата не повторяется в следующем. Возьмите те, которых вам не хватает.',
                  'В Claude Code `/al-lessons catalog` показывает этот список и сколько раз каждая проблема была в ваших чатах (считается на вашем компьютере, ничего не отправляется). `/al-lessons catalog why <номер>` показывает где. `/al-lessons add <имя>` добавляет урок и называет его цену.',
                  'Есть урок, который сэкономил вам время? `/al-lessons share <pos>` напечатает его готовым для формы. Пришлите его через [форму урока](https://github.com/GladLuter/Alethite/issues/new?template=lesson-suggestion.yml).'],
        'categories': {'all': 'Для всех проектов', 'python': 'Python', 'js': 'JavaScript', 'rust': 'Rust', 'ml': 'Машинное обучение и числа', 'windows': 'Windows', 'git': 'Git и GitHub', 'docs': 'Документы'},
        'rule': 'правило для всех проектов', 'lesson': 'урок проекта',
        'rule_cost': '≈{n} {tokens} в каждом чате', 'lesson_cost': '≈{n} {tokens}, когда к месту', 'tokens': ('токен', 'токена', 'токенов'),
        'without': 'Без него', 'text': 'Текст', 'trigger': 'Останавливает команду, в которой есть', 'add': 'Добавить',
        'agent': 'Или попросите агента', 'agent_rule': 'Сохрани правило для всех проектов: {text}', 'agent_lesson': 'Сохрани урок для этого проекта: {text}',
        'tool_rule': '(lesson_save, scope all)', 'tool_lesson': '(lesson_save)', 'quotes': ('«', '»'),
    },
    'uk': {
        'switch': '[English](CATALOG.md) · [Русский](CATALOG.ru.md) · **Українська**',
        'title': '# Каталог уроків Alethite',
        'intro': ['Готові уроки для Claude Code з Alethite. Урок повертається до агента лише там, де він доречний, і помилка з одного чату не повторюється в наступному. Візьміть ті, яких вам бракує.',
                  'У Claude Code `/al-lessons catalog` показує цей список і скільки разів кожна проблема траплялася у ваших чатах (рахується на вашому комп\'ютері, нічого не надсилається). `/al-lessons catalog why <номер>` показує де. `/al-lessons add <ім\'я>` додає урок і називає його ціну.',
                  'Маєте урок, який заощадив вам час? `/al-lessons share <pos>` надрукує його готовим для форми. Надішліть його через [форму уроку](https://github.com/GladLuter/Alethite/issues/new?template=lesson-suggestion.yml).'],
        'categories': {'all': 'Для всіх проєктів', 'python': 'Python', 'js': 'JavaScript', 'rust': 'Rust', 'ml': 'Машинне навчання і числа', 'windows': 'Windows', 'git': 'Git і GitHub', 'docs': 'Документи'},
        'rule': 'правило для всіх проєктів', 'lesson': 'урок проєкту',
        'rule_cost': '≈{n} {tokens} у кожному чаті', 'lesson_cost': '≈{n} {tokens}, коли доречний', 'tokens': ('токен', 'токени', 'токенів'),
        'without': 'Без нього', 'text': 'Текст', 'trigger': 'Зупиняє команду, у якій є', 'add': 'Додати',
        'agent': 'Або попросіть агента', 'agent_rule': 'Збережи правило для всіх проєктів: {text}', 'agent_lesson': 'Збережи урок для цього проєкту: {text}',
        'tool_rule': '(lesson_save, scope all)', 'tool_lesson': '(lesson_save)', 'quotes': ('«', '»'),
    },
}


def _plural(n, forms, lang):
    """forms: (one, few, many) as Russian and Ukrainian count; English has one only for 1."""
    if lang == 'en':
        return forms[0 if n == 1 else 2]
    if n % 10 == 1 and n % 100 != 11:
        return forms[0]
    return forms[1] if 2 <= n % 10 <= 4 and not 12 <= n % 100 <= 14 else forms[2]


FILES = {'en': 'CATALOG.md', 'ru': 'CATALOG.ru.md', 'uk': 'CATALOG.uk.md'}


def _card(e, lang):
    p = PAGE[lang]
    rule = e['scope'] == 'all'
    text = _plain(text_of(e))
    lines = ['### %s · %s · %s' % (e['id'], p['rule' if rule else 'lesson'], p['rule_cost' if rule else 'lesson_cost'].format(n=tokens(e), tokens=_plural(tokens(e), p['tokens'], lang))), '',
             '- **%s:** %s' % (p['without'], e['why'][lang]),
             '- **%s:** `%s`' % (p['text'], text.replace('`', "'"))]
    if e.get('trigger'):
        lines.append('- **%s:** `%s`' % (p['trigger'], e['trigger']))
    lines += ['- **%s:** `/al-lessons add %s`' % (p['add'], e['id']),
              '- **%s:** %s%s%s %s' % (p['agent'], p['quotes'][0], p['agent_rule' if rule else 'agent_lesson'].format(text=text), p['quotes'][1], p['tool_rule' if rule else 'tool_lesson'])]
    return lines


def page(entries, lang):
    """The page in `lang`, categories in their order, records in file order within each."""
    p = PAGE[lang]
    out = [p['switch'], '', p['title'], '']
    for para in p['intro']:
        out += [para, '']
    for cat in CATEGORIES:
        group = [e for e in entries if e['category'] == cat]
        if not group:
            continue
        out += ['## ' + p['categories'][cat], '']
        for e in group:
            out += _card(e, lang) + ['']
    return '\n'.join(out).rstrip('\n') + '\n'


def write_pages(root, entries):
    for lang, name in FILES.items():
        with open(os.path.join(root, name), 'w', encoding='utf-8', newline='\n') as f:
            f.write(page(entries, lang))


if __name__ == '__main__':
    if sys.argv[1:] != ['page']:
        sys.exit('use: python catalog.py page')
    write_pages(os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__)))), load())
