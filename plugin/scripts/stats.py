"""The success metrics of the design (§9): cost and cache figures from the token audit, owner messages from the index; and what the
memory takes of the context (stage 3: measure before compressing more)."""
import math
import os
import time
from itertools import zip_longest
import cc_token_audit
import memdb
import savings
from texts import t
from transcripts import HANDOFF_BLOCK, MOD_TOOL_PREFIXES, lp

MOD_TOOLS = tuple(p + n for p in MOD_TOOL_PREFIXES for n in ('recall', 'recall_more'))
MOD_CATEGORIES = {cc_token_audit.tool_cat(n) for n in MOD_TOOLS}

# The author's numbers from 2026-10-13, counted before copies of forked chats were left out: part of a difference may come from the counting.
BASELINE = {'usd_per_owner_msg': 5.20, 'rewrite_share': 0.417, 'idle60_share': 0.319, 'median_main_context': 428000}  # weekly limit: t('stats_weekly_base')


def metrics(projects, conn, since, until=None, errors=None, machine=None, saved=None, gone=None, cache_path=None, now=None):
    """Figures for the API calls on/after `since` (and before `until`) in the transcripts under `projects`.
    What would make them wrong (unreadable transcripts, models without a price) is appended to the `errors` list, as the index reports its own."""
    errors = [] if errors is None else errors
    found = memdb.update(conn, projects)['errors']  # the owner count comes from the index
    load, visit, add = memory_load(since, until)
    kept = cc_token_audit.missing(projects, saved)  # once: the audit and the memory figures must agree on which chats are gone
    R = cc_token_audit.analyze(projects, since, until=until, visit=visit, saved=kept, once=True)
    for s in kept:  # a removed chat: its lines were counted when the snapshot was taken
        add([*e, i] for e, i in zip_longest(s['mem'], s.get('ids') or ()))  # a snapshot of 0.14.0 has no ids
    meta = R['meta']
    if meta['files_unreadable']:
        found.append({'path': 'audit', 'error': 'files_unreadable: %d' % meta['files_unreadable']})
    if meta['unpriced_model_calls']:
        found.append({'path': 'audit', 'error': 'unpriced_model_calls: ' + ', '.join('%s=%d' % kv for kv in meta['unpriced_model_calls'].items())})
    errors += [e for e in found if e not in errors]  # share measures two windows into one list: an error is told once
    cost = R['by_kind'].get('main', {}).get('cost_usd', 0)
    cost_all = R['totals']['cost_usd']  # the subagents too: the mod moves work to them, the main chats alone would look cheaper for that
    # the chats the audit read: on the disk now, or saved by cleanup before their removal (a conv is its transcript's name)
    convs = {f[:-len('.jsonl')] for _, _, fs in os.walk(lp(projects)) for f in fs if f.endswith('.jsonl')}
    convs |= {s['rel'].rsplit('/', 1)[-1][:-len('.jsonl')] for s in kept}
    n = memdb.owner_count(conn, since, until, machine, convs)
    main = R['stats']['main']  # {'chains': 0} when the period holds no main chat
    rw = R['cache_rewrites']
    # what the audit charges to the results of recall and recall_more: their tokens in the context of every later request
    tools = [c for c in R['categories'] if c['category'] in MOD_CATEGORIES]
    lean = savings.lean_stats(projects, since, until, gone, time.time() if now is None else now, cache_path)
    return {'since': cc_token_audit.local_day(since), 'until': until and cc_token_audit.local_day(until), 'days_with_calls': meta['days_with_calls'], 'subagents': lean['agents'], 'lean_agents': lean['lean'], 'lean_usd': lean['usd'],
            'lean_ref_tokens': lean['ref_tokens'], 'lean_ref_since': lean['ref_since'], 'cost_main': cost, 'owner_msgs': n, 'usd_per_owner_msg': cost / n if n else None,
            'usd_per_owner_msg_all': cost_all / n if n else None,
            'rewrite_share': rw['total']['share_of_all_cost'], 'idle60_share': rw['by_cause']['idle >= 60 min']['share_of_all_cost'],
            'median_main_context': main.get('prompt_total_median', 0), 'main_calls': main.get('calls', 0),
            'usd_per_main_call': cost / main['calls'] if main.get('calls') else None,
            'recall_calls': load['recall_calls'], 'recall_tokens': round(load['recall_chars'] / cc_token_audit.CHARS_PER_TOKEN),
            'recall_cost': sum(c['cost_usd'] for c in tools), 'recall_share': sum(c['share'] for c in tools),
            'handoffs': load['handoffs'], 'handoff_tokens': round(load['handoff_chars'] / cc_token_audit.CHARS_PER_TOKEN)}


def _mem_event(path, o, ours):
    """What one transcript line put into the context: [(kind, day, chars, id)], kind 'r' for the result of one of the mod's tools, 'h' for a
    handoff; id: the line's uuid and the place in it (a resumed chat holds the same line), None without one. A snapshot of before has no id.
    `ours` collects (transcript, tool_use id) of the mod's tools. A list, not one tuple: parallel results can share a line."""
    m = o.get('message')
    blocks = m.get('content') if isinstance(m, dict) else None
    blocks = [{'type': 'text', 'text': blocks}] if isinstance(blocks, str) else blocks if isinstance(blocks, list) else []
    day, uid = str(o.get('timestamp') or '')[:19], o.get('uuid')  # the time: the period may begin in the middle of a UTC date
    out = []
    for b in (b for b in blocks if isinstance(b, dict)):
        if o.get('type') == 'assistant' and b.get('type') == 'tool_use' and b.get('name') in MOD_TOOLS:
            ours.add((path, b.get('id')))
        elif o.get('type') == 'user' and b.get('type') == 'tool_result' and (path, b.get('tool_use_id')) in ours:
            out.append(['r', day, cc_token_audit.result_chars(b.get('content')), uid and '%s/%d' % (uid, len(out))])
        elif (o.get('type') == 'user' and b.get('type') == 'text' and isinstance(b.get('text'), str)
              and (block := HANDOFF_BLOCK.match(b['text'].lstrip()))):  # a message that only mentions the marker is no handoff
            out.append(['h', day, len(block.group()), uid and '%s/%d' % (uid, len(out))])
    return out


def memory_load(since, until=None):
    """What the mod put into the context over the period: the calls of recall and recall_more and the characters they returned, the handoffs
    sent to new workers and their characters. Returns (counts, visit, add): the audit calls visit(path, line) for every line of every transcript
    it reads, so the transcripts are read once; add(events) counts the events kept in the index for a removed chat."""
    out = {'recall_calls': 0, 'recall_chars': 0, 'handoffs': 0, 'handoff_chars': 0}
    ours, seen = set(), set()

    def add(events):
        for kind, day, chars, *uid in events:
            if uid and uid[0]:
                if uid[0] in seen:
                    continue
                seen.add(uid[0])
            # a snapshot of 0.14 has the date alone: then the dates are compared
            if day and day[:len(since)] >= since[:len(day)] and (until is None or day[:len(until)] < until[:len(day)]):
                out['recall_calls' if kind == 'r' else 'handoffs'] += 1
                out['recall_chars' if kind == 'r' else 'handoff_chars'] += chars

    return out, lambda path, o: add(_mem_event(path, o, ours)), add


def _usd(x):
    return '—' if x is None else '$%.2f' % x


def _usd3(x):  # a call costs cents: two digits would hide a half
    return '—' if x is None else '$%.3f' % x


def _pct(x):
    return '%.1f%%' % (100 * x)


def _int(x):
    return '{:,.0f}'.format(x).replace(',', ' ')


def _memory_rows(m, rule, memory_tokens, compression):
    """The section of the note on the memory in the context (stage 3)."""
    each = t('stats_mem_each', calls=m['main_calls'])
    rows = [(t('stats_mem_rule'), each, _int(rule), '—'), (t('stats_mem_index'), each, _int(memory_tokens) if memory_tokens else '—', '—'),
            (t('stats_mem_recall'), t('stats_mem_calls', n=m['recall_calls']), _int(m['recall_tokens']),
             t('stats_mem_cost', usd=_usd(m['recall_cost']), share=_pct(m['recall_share']))),
            (t('stats_mem_handoff'), t('stats_mem_times', n=m['handoffs']), _int(m['handoff_tokens']), '—')]
    return (['', t('stats_mem_title'), '', t('stats_mem_columns'), '|---|---|---|---|'] + ['| %s | %s | %s | %s |' % r for r in rows] +
            ['', t('stats_mem_compression', level=compression)])


def note_markdown(m, host, today, limits, rule_chars, memory_tokens=0, compression='off'):
    """One computer's note for one date: the figures in the frontmatter (the summary reads them), the comparison with the baseline below."""
    front = {'host': host, 'date': today, **m, 'memory_index_tokens': memory_tokens, 'compression': compression}
    week = next((l['percentUsed'] for l in limits if l.get('kind') == 'seven_day'), None)
    b = BASELINE
    rows = [(t('stats_usd_all'), '—', _usd(m['usd_per_owner_msg_all'])),
            (t('stats_usd'), _usd(b['usd_per_owner_msg']), _usd(m['usd_per_owner_msg'])),
            (t('stats_usd_call'), '—', _usd3(m['usd_per_main_call'])),
            (t('stats_rewrite'), _pct(b['rewrite_share']), _pct(m['rewrite_share'])),
            (t('stats_idle'), _pct(b['idle60_share']), _pct(m['idle60_share'])),
            (t('stats_context'), _int(b['median_main_context']), _int(m['median_main_context'])),
            (t('stats_weekly'), t('stats_weekly_base'), '—' if week is None else '%s%%' % week)]
    rule = math.ceil(rule_chars / cc_token_audit.CHARS_PER_TOKEN)
    return '\n'.join(
        ['---'] + ['%s: %s' % (k, 'null' if v is None else round(v, 4) if isinstance(v, float) else v) for k, v in front.items()] + ['---', '',
         t('stats_title', today=today, host=host), '',
         t('stats_period', since=m['since'], until=m['until'] or today, owner=m['owner_msgs'], calls=m['main_calls'], cost=_usd(m['cost_main'])), '',
         t('stats_columns'), '|---|---|---|'] + ['| %s | %s | %s |' % r for r in rows] +
        ([''] + [t('stats_limits') + ', '.join('%s %s%%' % (l['kind'], l['percentUsed']) for l in limits)] if limits else []) +
        ['', t('stats_rule', rule=rule, calls=m['main_calls'], total=_int(rule * m['main_calls'])), '',
         t('stats_lean_dearer' if m['lean_usd'] < 0 else 'stats_lean', total=m['subagents'], lean=m['lean_agents'], share='%d%%' % round(100 * m['lean_agents'] / m['subagents']),
           usd=_usd(abs(m['lean_usd'])),
           ref='—' if m['lean_ref_tokens'] is None else _int(m['lean_ref_tokens']), since=m['lean_ref_since'] or '—')
         if m['subagents'] else t('stats_lean_none')] +
        _memory_rows(m, rule, memory_tokens, compression)) + '\n'
