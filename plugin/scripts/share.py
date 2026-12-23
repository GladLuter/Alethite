"""/al-stats share (roadmap 21): the owner's own "before" and "after" the mod as two windows of the /al-stats figures, in one block for the
savings report form. The block is built from numbers, dates and the mod's version only, never from a name, a folder or a project."""
import datetime
import json
import os
import re
from cc_token_audit import local_day
from stats import _int, _pct, _usd, _usd3
from transcripts import HANDOFF_BLOCK, HANDOFF_MARK, MOD_TOOL_PREFIXES, _blocks, lp

_HINT = re.compile('|'.join(map(re.escape, MOD_TOOL_PREFIXES)) + '|' + HANDOFF_MARK.pattern)  # a cheap look before json.loads: most lines hold neither
ROWS = (('$ per owner message, subagents included', 'usd_per_owner_msg_all', _usd), ('owner messages', 'owner_msgs', _int),
        ('API calls of main chats', 'main_calls', _int), ('$ per owner message, main chats only', 'usd_per_owner_msg', _usd),
        ('$ per API call of main chats', 'usd_per_main_call', _usd3),
        ('cache rewrites, share of all costs', 'rewrite_share', _pct), ('cache rewrites after a pause of 60 min or more, share of all costs', 'idle60_share', _pct),
        ('median context of a call in main chats', 'median_main_context', _int))


def _first_day(path):
    """The day of the first call of the mod's tools or the first handoff in one transcript, or None."""
    with open(path, encoding='utf-8', errors='replace') as f:
        for line in f:
            if not _HINT.search(line):
                continue
            try:
                o = json.loads(line)
            except ValueError:
                continue
            m = o.get('message') if isinstance(o, dict) else None
            for b in _blocks(m.get('content') if isinstance(m, dict) else None):
                tool = o.get('type') == 'assistant' and b.get('type') == 'tool_use' and str(b.get('name')).startswith(MOD_TOOL_PREFIXES)
                handoff = o.get('type') == 'user' and b.get('type') == 'text' and isinstance(b.get('text'), str) and HANDOFF_BLOCK.match(b['text'].lstrip())
                if (tool or handoff) and str(o.get('timestamp') or '')[:10]:
                    return local_day(str(o['timestamp']))
    return None


def install_day(projects, saved=()):
    """The first day the mod worked on this computer: its earliest tool call or handoff in the transcripts and in the saved chains of removed
    chats (cleanup.saved_chains). The birth time of the mod's files is not used: Linux has none, and a moved folder gets a new one on Windows."""
    days = [local_day(d) for s in saved or () for _, d, _ in s.get('mem') or () if d]
    for d, _, fs in os.walk(lp(projects)):
        for f in fs:
            if f.endswith('.jsonl'):
                try:
                    day = _first_day(os.path.join(d, f))
                except OSError:  # an unreadable transcript: /al-stats reports it with its figures
                    continue
                if day:
                    days.append(day)
    return min(days) if days else None


def windows(installed, today, days):
    """([since, until) before, [since, until) after): `days` full days before the install day, and the last `days` full days before today,
    never earlier than the install day. None for the after window when the mod came today."""
    i, t, n = datetime.date.fromisoformat(installed), datetime.date.fromisoformat(today), datetime.timedelta(days=days)
    after = (max(i, t - n), t)
    return (i - n, i), (after if after[0] < after[1] else None)


def version():
    with open(os.path.join(os.path.dirname(os.path.abspath(__file__)), '..', '.claude-plugin', 'plugin.json'), encoding='utf-8') as f:
        return json.load(f)['version']


def _span(w, m):
    return '%s .. %s (%d days, calls on %d of them)' % (w[0].isoformat(), (w[1] - datetime.timedelta(days=1)).isoformat(), (w[1] - w[0]).days,
                                                        m['days_with_calls'])


def block(ver, before_w, after_w, before, after, today):
    """The text for the form, in English whatever the mod's language: reports of different people read alike. `before` and `after` are
    stats.metrics results; only the numbers of ROWS are read from them."""
    empty = not before['main_calls']
    cell = lambda m, key, fmt: '—' if m[key] is None else fmt(m[key])
    rows = ['| %s | %s | %s |' % (label, '—' if empty else cell(before, key, fmt), cell(after, key, fmt)) for label, key, fmt in ROWS]
    notes = ['No chats from before the install are left on this computer.'] if empty else []
    if before_w[0] < today - datetime.timedelta(days=30):  # Claude Code deletes a chat untouched for 30 days: what is left are the long ones
        notes.insert(0, 'The "before" window begins more than 30 days ago: chats older than 30 days may be missing.')
    return '\n'.join(['Alethite %s /al-stats share' % ver, 'before: ' + _span(before_w, before), 'after:  ' + _span(after_w, after), '',
                      '| | before | after |', '|---|---|---|', *rows] + ([''] + notes if notes else []))
