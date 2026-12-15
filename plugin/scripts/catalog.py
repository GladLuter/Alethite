"""The catalog of recommended lessons (roadmap 20): plugin/catalog/lessons.json, checked, and the price of each record as the chat counts it.
Nothing here goes to the model: a lesson reaches a chat only through /al-lessons add, which the owner types (or says Yes to)."""
import json
import math
import os
import re

import lessons

PATH = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), 'catalog', 'lessons.json')
CATEGORIES = ('all', 'python', 'js', 'ml', 'windows', 'git', 'docs')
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
    """Its price as the chat counts it: ruleTokens for a rule, the `- ` line of lessonContext for a project lesson. catalog.test.ts checks the same."""
    if e['scope'] == 'all':
        return tokens_of(len('- ' + _clip(_plain(e['fix']), RULE_CHARS)))
    return tokens_of(len('- ' + _clip(_plain(text_of(e)), LESSON_CHARS)))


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
