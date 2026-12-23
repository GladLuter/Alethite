"""A chat removed from the disk keeps its numbers in the index: the token audit's chains (no conversation text) and the two reads the handoff
savings take from a transcript. `removed` is written right before the removal; stats and savings read it back."""
import datetime
import json
import os
import shutil
import time
from collections import Counter

import cc_token_audit
import memdb
import savings
import stats
from transcripts import _load as _record, last_usage, lp


def _ids(c):
    return {e[1]['id'] for e in c['ev'] if e[0] == 'c'}


def snapshot(conn, projects, path):
    """Write (or rewrite) the row of the main transcript `path` (absolute) with the chains of every .jsonl of its folder (nested workflow agents too)."""
    root = lp(projects)
    conv = os.path.basename(path)[:-6]
    chains, agents = [], {}
    for p in (q for q in _files(path) if q.endswith('.jsonl')):  # the same list the gate checks, the main transcript first
        mem, ours = [], set()
        ev, ch = cc_token_audit.read_chain(p, Counter(), lambda q, o: mem.extend(stats._mem_event(q, o, ours)))
        chains.append({'rel': os.path.relpath(p, root).replace(os.sep, '/'), 'mtime': os.path.getmtime(p), 'ev': ev, 'ch': dict(ch), 'mem': [e[:3] for e in mem],
                       'ids': [e[3] for e in mem]})  # a key of their own: 0.14.0 unpacks exactly three values of `mem`
        if p != lp(path) and (a := savings.agent_start(p)):  # a subagent's start: the lean-agent savings outlive the file
            agents[chains[-1]['rel']] = a
    row = conn.execute('SELECT chains, read_new, agents FROM removed WHERE conv = ?', (conv,)).fetchone()
    read_new = savings.read_new(path)
    if row:
        fresh = set().union(*map(_ids, chains))
        saved = _load(row[0])
        for c in saved if isinstance(saved, list) else ():
            if not os.path.exists(lp(os.path.join(projects, c['rel']))):  # a pass that failed half-way left files gone: their chains are only in the old row
                chains.append(c)
            elif not _ids(c) <= fresh:  # the transcript came back holding only new lines: the old chain stays under a name no file has
                chains.append(dict(c, rel='%s#%d' % (c['rel'], c['mtime'])))
        read_new = read_new or _load(row[1] or 'null')
        old = _load(row[2] or 'null')
        for rel, a in (old.items() if isinstance(old, dict) else ()):
            if not os.path.exists(lp(os.path.join(projects, rel))):  # the same half-failed pass: a file gone keeps its start
                agents.setdefault(rel, a)
    conn.execute('INSERT OR REPLACE INTO removed(conv, path, at, last_usage, read_new, chains, agents) VALUES(?,?,?,?,?,?,?)',
                 (conv, chains[0]['rel'], datetime.datetime.now(datetime.timezone.utc).isoformat(timespec='seconds'),
                  json.dumps(last_usage(path)), json.dumps(read_new), json.dumps(chains), json.dumps(agents)))
    conn.commit()


def _load(s):
    try:
        return json.loads(s)
    except ValueError:  # a damaged row is skipped, the other chats still count
        return None


def saved_chains(conn):
    return [c for (s,) in conn.execute('SELECT chains FROM removed ORDER BY conv') for c in _load(s) or ()]


def gone(conn):
    """{conv: {last_usage, read_new, agents}} of the removed chats; a NULL or damaged agents column reads as none."""
    out = {}
    for conv, u, n, a in conn.execute('SELECT conv, last_usage, read_new, agents FROM removed'):
        a = _load(a or 'null')
        out[conv] = {'last_usage': _load(u), 'read_new': _load(n), 'agents': list(a.values()) if isinstance(a, dict) else []}
    return out


def _old(path):
    try:
        return savings.old_of(path)
    except OSError:  # removed or locked meanwhile: not a handoff for now
        return None


SENT = '.sent'  # beside the handoff text <conv>.md: the handoff went through, the chat may be removed


def mark_sent(handoffs_dir, conv, transcript=None):
    """Mark `conv` as handed off, when the mod wrote its handoff text there: True when marked. The first line of the mark is the time, the
    second the size of its main `transcript`: what lies past it came after the handoff (0.14.0 only looks whether the mark exists)."""
    if not os.path.isfile(os.path.join(handoffs_dir, conv + '.md')):  # no handoff of the mod: nothing to mark
        return False
    with open(os.path.join(handoffs_dir, conv + SENT), 'w', encoding='utf-8') as f:
        f.write(datetime.datetime.now(datetime.timezone.utc).isoformat(timespec='seconds'))
        if transcript:
            f.write('\n%d' % os.path.getsize(lp(transcript)))
    return True


def _untouched(handoffs_dir, conv, path):
    """`conv` has its mark and no message after it: an owner who resumed the chat keeps it until the next handoff. Unreadable: no. A mark
    with a size goes by the bytes past it, not by the clock, and a damaged line there keeps the chat too."""
    try:
        with open(os.path.join(handoffs_dir, conv + SENT), encoding='utf-8') as f:
            first, *size = f.read().split()
        mark = datetime.datetime.fromisoformat(first)
        with open(lp(path), 'rb') as f:
            if size:
                if os.fstat(f.fileno()).st_size < int(size[0]):  # written anew since: what is new in it cannot be told
                    return False
                f.seek(int(size[0]))
                return not any(raw.strip() and ((o := _record(raw)) is None or o.get('type') in ('user', 'assistant')) for raw in f)
            for raw in f:
                o = _record(raw)
                if o and o.get('type') in ('user', 'assistant') and o.get('timestamp'):
                    at = datetime.datetime.fromisoformat(o['timestamp'].replace('Z', '+00:00'))
                    if at.replace(microsecond=0) > mark:  # the mark holds whole seconds
                        return False
        return True
    except (OSError, ValueError, TypeError, AttributeError):  # TypeError: a time without a zone
        return False


def candidates(conn, projects, handoffs_dir=None):
    """Main transcripts on disk that a handoff names as its old chat: the transcripts that are on the disk now and the removed rows
    (a removed chat names its old one too). The current chat is none of them: nothing hands off from it yet.
    With `handoffs_dir`, only a chat the mod marked there as handed off (`<conv>.sent`, written once /clear and the first message went
    through) counts: a handoff block pasted by hand, or the saved text of a handoff that failed, names a chat that never handed off, and
    that chat must not be removed. A chat with only the older `<conv>.md` (handed off before the mark existed) stays too,
    and so does one with a message later than its mark."""
    paths = savings._paths(projects)
    olds = {o for p in paths.values() if (o := _old(p))}
    olds |= {r['old'] for (s,) in conn.execute('SELECT read_new FROM removed') if (r := _load(s or 'null'))}
    if handoffs_dir is not None:
        olds = {o for o in olds if o in paths and _untouched(handoffs_dir, o, paths[o])}
    return [paths[c] for c in sorted(olds) if c in paths]


def _files(path):
    """Every file of the chat: its transcript and what lies in its folder (subagents)."""
    folder = lp(path[:-6])
    # an unlistable subfolder raises: the chat is reported and waits, it is not taken for emptier than it is
    return [lp(path)] + ([os.path.join(d, n) for d, _, names in os.walk(folder, onerror=_raise) for n in names] if os.path.isdir(folder) else [])


def _raise(e):
    raise e


def _gone_rows(conn, projects):
    """(conv, path) of the removed rows whose transcript is really gone: snapshot writes the row before the removal."""
    return [(c, p) for c, p in conn.execute('SELECT conv, path FROM removed ORDER BY conv') if not os.path.exists(lp(os.path.join(projects, p)))]


def removed_total(conn, projects):
    return len(_gone_rows(conn, projects))


def _mb(path):
    return sum(os.path.getsize(p) for p in _files(path)) / 2 ** 20


def _cold(path, now):
    return all(now - os.path.getmtime(p) >= savings.COLD_AFTER for p in _files(path))


def _ready(conn, path, now):
    """The chat is read into the index to its last byte (the transcript and every .jsonl of its folder) and untouched for COLD_AFTER."""
    if not _cold(path, now):
        return False
    for p in (p for p in _files(path) if p.endswith('.jsonl')):
        row = conn.execute('SELECT size, offset FROM files WHERE path = ?', (p,)).fetchone()
        if not row or not row[0] == row[1] == os.path.getsize(p):
            return False
    return True


def _damaged(path):
    """A line of the chat does not parse (a write cut off): the index passed it over, so its words are nowhere else."""
    for p in (p for p in _files(path) if p.endswith('.jsonl')):
        with open(p, 'rb') as f:
            if any(raw.strip() and _record(raw) is None for raw in f):
                return True
    return False


def _reread(conn, projects, path):
    """Every .jsonl of the chat is read once more from its start: 0.14 passed over text that today's parser takes (what was typed after a
    slash command) and marked the file read. True when the chat has a new record: the share does not hold it yet. What was forgotten stays out."""
    files = [p for p in _files(path) if p.endswith('.jsonl')]
    convs = [os.path.basename(p)[:-6] for p in files]

    def count():  # not what _file answers: another process may read the file first, and its new record counts too
        return sum(conn.execute('SELECT count(*) FROM keys WHERE conv = ?', (c,)).fetchone()[0] for c in set(convs))

    before = count()
    for p, conv in zip(files, convs):
        conn.execute('DELETE FROM files WHERE path = ?', (p,))  # a kill here leaves the file not read: the chat waits, the next update reads it whole
        memdb._file(conn, p, conv, memdb.parent_of(os.path.dirname(p)[len(lp(projects)):]), False, None)
    return count() > before


def run(conn, projects, synced, handoffs_dir=None, now=time.time):
    """Remove the handed-off chats that are indexed, `synced` (the caller says whether the share holds all of ours) and cold: the numbers
    first (snapshot), then the transcript, its folder and, in `handoffs_dir`, its handoff text and mark. What cannot be removed is in 'errors' and tried again.
    A chat with a damaged line waits for the owner: it is in 'damaged' too."""
    out = {'removed': 0, 'mb': 0.0, 'waiting': 0, 'damaged': [], 'errors': []}
    t = now()
    for path in candidates(conn, projects, handoffs_dir):
        try:
            if not (synced and _cold(path, t)):
                out['waiting'] += 1
                continue
            if _damaged(path):  # asked before _ready: a last line cut off is never read, the chat would wait with no reason given
                out['waiting'] += 1
                out['damaged'].append(path)
                continue
            # a new record: removed by the next pass, after the sync has sent it
            if not _ready(conn, path, t) or _reread(conn, projects, path):
                out['waiting'] += 1
                continue
            mb = _mb(path)
            snapshot(conn, projects, path)
            # asked again: the snapshot reads the whole chat and waits for the index, and the owner may have written meanwhile
            if not (_ready(conn, path, t) and (handoffs_dir is None or _untouched(handoffs_dir, os.path.basename(path)[:-6], path))):
                out['waiting'] += 1
                continue
            if os.path.isdir(lp(path[:-6])):
                shutil.rmtree(lp(path[:-6]))  # first: a folder that fails to go keeps the transcript, so the next pass is a candidate again
            os.remove(lp(path))
            out['removed'], out['mb'] = out['removed'] + 1, out['mb'] + mb
        except Exception as e:  # one chat must not stop the pass: an odd transcript or a busy index keeps it for the next one
            out['errors'].append({'path': path, 'error': '%s: %s' % (type(e).__name__, e)})
    for conv, _ in _gone_rows(conn, projects) if handoffs_dir else []:  # also the retry of a handoff text that could not be removed with its chat
        for md in (os.path.join(handoffs_dir, conv + end) for end in ('.md', SENT)):
            try:
                os.remove(md)
            except FileNotFoundError:
                pass
            except OSError as e:
                out['errors'].append({'path': md, 'error': '%s: %s' % (type(e).__name__, e)})
    return out


def preview(conn, projects, handoffs_dir=None):
    """What `run` would remove without the conditions of the sync and the cold hour: {chats, mb}."""
    found = candidates(conn, projects, handoffs_dir)
    return {'chats': len(found), 'mb': sum(_mb(p) for p in found)}
