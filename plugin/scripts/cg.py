"""Command line of Alethite: every command prints one JSON object in UTF-8; an error is {"error": "<Type>: <text>"} with exit code 1."""
import argparse
import contextlib
import datetime
import json
import os
import re
import sqlite3
import sys
import time

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import crypto
import indexdir
import lessons
import memdb
import texts
import vectors
from compress import LEVELS, compress
from transcripts import defused, find_session, last_usage, project_key, project_keys, claude_dir


INDEX_FREE = ('last-turn', 'compress', 'handoff', 'handoff-sent', 'savings', 'agent-age', 'review-hint', 'settings-fill', 'bg-start', 'bg-alive', 'bg-resume', 'bg-queue', 'maintain-detached', 'agents-status', 'agents-check', 'agents-write', 'agents-run', 'agents-key', 'agents-external', 'agents-set', 'catalog-match', 'catalog-why', 'sandbox-new', 'sandbox-run', 'sandbox-state', 'sandbox-clear', 'sandbox-check', 'lesson-width')  # no merge waits for these and they still answer when the index cannot be used (savings reads the index only when it can)
SHORT = (*INDEX_FREE, 'lessons-match', 'lessons-suggest', 'lessons-suggest-no')  # the runs that do not merge, nor open the index again to keep forgets (lessons-match reads it and writes no forget)


def _index_free(a):
    return a.cmd in INDEX_FREE or a.cmd == 'job' and a.action == 'remove'  # taking the task off needs no index


def _short(a):
    """A run of SHORT, or the index of one chat after a turn (roadmap 25): a merge of the temporary index takes seconds, it waits for the
    session start and a full index."""
    return a.cmd in SHORT or (a.cmd == 'index' and bool(getattr(a, 'session', None)))


class _Help(Exception):
    pass


class _Parser(argparse.ArgumentParser):
    def error(self, message):  # a bad command line is a JSON error too, not usage text on stderr
        raise ValueError(message)

    def print_help(self, file=None):  # and --help is a JSON answer: {"help": "<usage>"}
        raise _Help(self.format_help())


def _session(s):
    """A session id goes into file paths: only letters, digits, - and _."""
    if not re.fullmatch(r'[\w-]+', s):
        raise ValueError(texts.t('bad_session', id=s))
    return s


def _index(a):
    if a.session:  # roadmap 25, after each turn: this chat's files only, no import sweep, no wait for a busy index
        return memdb.update_session(memdb.connect(a.db), a.projects, _session(a.session))
    import sync
    conn = memdb.connect(a.db)
    memdb.sweep_imports(conn, sync.machine_name())
    out = memdb.update(conn, a.projects, a.rebuild)
    memdb.optimize_fts(conn)  # a rebuild may have masked or forgotten rows
    return out


def _status(a):
    import cleanup, encrypt, sync
    conn = memdb.connect(a.db)
    out = memdb.status(conn)
    out['sync'] = sync.status(conn, a.machine)
    out['encryption'] = encrypt.status(a.db, encrypt._noted(conn))
    # sync goes only through an encrypted folder: with no key here, /al-health says once what to do (shown while a folder is set). Not
    # when there is one it cannot read, or an encrypted index without one: the encryption line says to join, and `on` would refuse
    out['sync']['notes'] = [] if out['encryption']['on'] else [texts.t('sync_needs_key')]
    note = {'pending': 'note_share_pending', 'old': 'note_old_share_kept'}.get(memdb.meta(conn, 'share_unfinished'))  # set by `encrypt`, in the index
    if note:
        out['encryption']['notes'].append(texts.t(note))
    out['job'] = json.loads(memdb.meta(conn, 'job_last') or 'null')  # the background job's last run (stage 4), for /al-health
    out['index_dir'] = indexdir.status(conn, a.where)
    out['cleanup'] = {'on': _cleanup_on(a), 'removed_total': cleanup.removed_total(conn, a.projects)}
    if os.name == 'nt':
        import sandbox
        made = sandbox.stats(_agents_home(a))
        if made['count']:
            out['sandboxes'] = made
    if a.cwd:  # the scope of «в этом проекте»: a key that matches no conversation makes the project search find nothing
        keys = project_keys(a.cwd, _aliases(a))
        out['project'] = {'key': keys[0], 'convs': conn.execute('SELECT count(*) FROM convs WHERE ' + memdb.IN_PROJECT, {'p': json.dumps(keys)}).fetchone()[0]}
    return out


def _hidden(k):
    """'conv:pos' as the mod's lessonKey writes it: (conv, pos). A bad value is a usage error before the index is touched."""
    conv, _, pos = k.rpartition(':')
    if not conv or not re.fullmatch(r'\d+', pos):
        raise ValueError(k)
    return conv, int(pos)


def _hidden_row(k):
    """'rowid:hash:conv' of one record the mod holds back: (rowid, hash, conv); the conv may hold ':' itself."""
    i, h, conv = (k.split(':', 2) + ['', ''])[:3]
    if not re.fullmatch(r'\d+', i) or not re.fullmatch(r'[0-9a-f]+', h) or not conv:
        raise ValueError(k)
    return int(i), h, conv


def _recall(a):
    conn = memdb.connect(a.db)
    upd = {'errors': []}
    try:
        if not a.no_update:  # the mod's re-run of a search: its first run brought the index up to date a moment ago
            upd = memdb.update(conn, a.projects)  # seconds when nothing is new
    except Exception as e:  # e.g. the index stays locked by another run: what it already holds is still searched
        upd = {'errors': [memdb._error(a.projects, e)]}
    embed = _no_vectors if a.words_only else vectors.ollama_embed  # a re-run after a first run without vectors: no second wait on Ollama
    live = [r for r in a.hide_row if vectors.open_row(conn, *r)]  # checked here once: what is hidden and what the mod forgets agree
    hits, vector = vectors.hybrid_search(conn, a.query, None if a.all else project_keys(a.cwd, _aliases(a)), a.limit, model=a.model, also=a.also,
                                          hide=a.hide, hide_rows=[r[0] for r in live], embed_fn=embed)
    gone = ['%d:%s:%s' % r for r in a.hide_row if r not in live]  # the mod forgets these: they hide nothing any more
    for h in hits:  # a lesson read from an open share is held until the owner's yes: the mod hides it by this
        if h['kind'] == 'lesson':
            o, h['hash'] = conn.execute('SELECT open, hash FROM keys WHERE id = ?', (h['id'],)).fetchone()
            h['open'] = bool(o)
    return {'hits': _squeeze(hits, 'snippet', a.compress), 'errors': upd['errors'], 'vector': vector, 'gone': gone}


def _no_vectors(*_a, **_k):
    raise RuntimeError(texts.t('words_only'))


EXACT = ('tool', 'error', 'lesson')  # a command, an error message and a lesson are read as they are: one squeezed word changes what they say


def _squeeze(items, field, level):
    """`items` with `field` compressed at `level` (stage 3): what the model reads of the memory. A tool call is a command, an error is the
    trace it is found by, a lesson its own words: as they are. In every kind a tag or a mark of ours is broken (`defused`)."""
    own = 'full' if level == 'ultra' else level  # the owner's words keep their punctuation
    return [dict(i, **{field: defused(i[field] if i.get('kind') in EXACT else compress(i[field], own if i.get('kind') == 'owner' else level))}) for i in items]


def _expand(a):
    return {'rows': _squeeze(memdb.expand(memdb.connect(a.db), a.conv, a.pos, project=None if a.all else project_keys(a.cwd, _aliases(a))), 'text', a.compress)}


def _compress(a):  # the owner's preview of a level: cg.py compress --level ultra --file text.txt (or the text on stdin)
    if a.file:
        with open(a.file, encoding='utf-8-sig') as f:  # Windows PowerShell 5.1 spoils non-ASCII it pipes into a program: a file is safer
            text = f.read()
    else:
        text = sys.stdin.read()
    out = compress(text, a.level)
    return {'text': out, 'chars_in': len(text), 'chars_out': len(out)}


def _embed(a):
    import sync
    if a.on_mains:  # the mod's tick every 10 minutes (roadmap 25): a laptop on its battery waits, as the job does
        import job
        if job.on_battery():
            return {'done': 0, 'pending': None, 'model': a.model, 'seconds': 0, 'errors': [], 'skipped': 'battery'}
    conn = memdb.connect(a.db)  # first: it also makes the folder the lock file lies in
    try:
        lock = memdb.lock(a.db, 'embed', 0)  # noqa: F841 (held until the return)
    except sqlite3.OperationalError as e:  # another chat embeds the same records with the same one Ollama: nothing to add to it
        if 'locked' not in str(e):
            raise
        return {'done': 0, 'pending': None, 'model': a.model, 'seconds': 0, 'errors': [], 'busy': True}
    pieces, t0 = [0], time.monotonic()

    def embed(batch, model):  # one progress line per call, for a run from a terminal
        out = vectors.ollama_embed(batch, model)
        pieces[0] += len(batch)
        print(texts.t('embed_progress', n=pieces[0], s=int(time.monotonic() - t0)), file=sys.stderr, flush=True)
        return out

    return vectors.embed_pending(conn, a.model, embed, a.max_seconds, digest=sync.ollama_digest, again=a.again)


# ---- the background job (stage 4): what the scheduled task runs, and the task itself

def _settings(path):
    """The mod's own settings file (%USERPROFILE%\\.claude\\alethite\\settings.json): the job runs with what the mod runs with.
    (settings, None), or ({}, why) when the file is broken: the job goes on with the defaults and says so."""
    try:
        return crypto._read(path), None
    except crypto.SettingsBroken as e:  # its message names the path already
        return {}, str(e)
    except (ValueError, OSError) as e:  # a file that cannot be decoded, or one that an editor holds or the owner may not read
        # an OSError names the file in its own words too: without its strerror the path would be said twice
        return {}, '%s: %s' % (path, e.strerror if isinstance(e, OSError) and e.strerror else e)


def _aliases(a):
    """settings.projectAliases, {new folder: [old folders]}: a project reads the memory of its old folders too. Anything else than
    that shape is ignored whole, and so is a broken settings file: an alias is a help to the search, never a reason for it to fail. Blank paths are skipped."""
    s = _settings(crypto.settings_path(a.db))[0].get('projectAliases')
    if not (isinstance(s, dict) and all(isinstance(v, list) and all(isinstance(o, str) for o in v) for v in s.values())):
        return {}
    return {k: [o for o in v if o.strip()] for k, v in s.items() if k.strip()}  # project_key('') is the folder the process runs in: a blank path would widen the scope to it


def _sync_dir(s):
    """The sync folder of the settings file; "Copy as path" puts quotes around it."""
    return s['syncDir'].strip().strip('"') if isinstance(s.get('syncDir'), str) else ''


def _cipher(s, flag=None, index=False):
    """How the sync folder is sealed (`index`: how the index is encrypted): --share-cipher (--index-cipher), else shareCipher (indexCipher) of
    the settings file, else sqlcipher. A name no cipher has is an error that names the setting, not a KeyError of the cipher table."""
    c = flag or s.get('indexCipher' if index else 'shareCipher')
    if c is None:
        return 'sqlcipher'
    if c not in (crypto.INDEX_CIPHERS if index else crypto.CIPHERS):
        raise ValueError(texts.t('index_cipher_bad' if index else 'share_cipher_bad', value=c))
    return c


def _key(a):
    """The key in the settings file of the index (the home one for an index in its folder), None when there is none. A settings file that cannot be read shows none, as it does to memdb.connect: the
    index it opened is plain then, and with no key the job's sync does nothing (/al-sync says why itself, from `_settings`). The same
    for a file that cannot be opened (an editor holds it, no right to read it): `_settings` lives with that too. Not for an encrypted index:
    it was opened with the key a moment ago, and a file that fails now must not turn its records into an open sync."""
    try:
        return crypto.load_key(crypto.settings_path(a.db))
    except (crypto.SettingsBroken, OSError):
        if crypto.is_encrypted(a.db):
            raise
        return None


def _memory_dir(path):
    """The auto-memory folder when it is there: a project without one has no short memory to sync, and that is no failed sync."""
    return path if path and os.path.isdir(path) else None


def maintain(a, embed_fn=vectors.ollama_embed, battery=None, digest=None):
    """One run of the background job: the index, then the vectors (on mains power, while no chat embeds), then the sync (when a folder
    is set). Each step under the lock a chat takes for it, so a chat and the job never do one thing twice at a time; a step that fails
    does not stop the next. The result is kept in meta.job_last for /al-health. The short memory waits for a chat: only a chat knows its
    project's auto-memory folder."""
    import job, sync
    battery, digest = battery or job.on_battery, digest or sync.ollama_digest
    try:
        conn = memdb.connect(a.db)  # first: it also makes the folder the lock files lie in
    except ValueError as e:  # an encrypted index and no key that opens it: nowhere to keep the run, /al-health tells the same from `status`
        return {'errors': [{'where': 'index', 'error': '%s: %s' % (type(e).__name__, e)}]}
    try:
        lock = memdb.lock(a.db, 'maintain', 0)  # held until the return
    except sqlite3.OperationalError as e:
        if 'locked' not in str(e):
            raise
        return {'busy': True}
    try:
        return _maintain_steps(a, conn, embed_fn, battery, digest)
    finally:
        lock.close()  # not left to the garbage collector: a reference cycle would keep the lock past the return


def _maintain_steps(a, conn, embed_fn, battery, digest):
    import cleanup, sync
    s, broken = _settings(a.settings or crypto.settings_path(a.db))
    if isinstance(s.get('language'), str) and s['language'] in texts.TABLES:
        texts.lang = s['language']
    model = s.get('embedModel') if isinstance(s.get('embedModel'), str) and s['embedModel'].strip() else vectors.MODEL
    sync_dir = _sync_dir(s)
    stamp = datetime.datetime.now(datetime.timezone.utc).strftime('%Y-%m-%dT%H:%M:%SZ')
    out = {'at': stamp, 'index': None, 'embed': None, 'sync': None, 'cleanup': None, 'errors': []}
    fault = lambda where, e: out['errors'].append({'where': where, 'error': '%s: %s' % (type(e).__name__, e)})
    # a run cut off (the task's 30-minute limit) never gets to the end: /al-health must not show the run before it as all well
    conn.execute("INSERT OR REPLACE INTO meta VALUES('job_last', ?)", (json.dumps(dict(out, errors=[{'where': 'job', 'error': texts.t('job_unfinished')}]), ensure_ascii=False),))
    if broken:
        out['errors'].append({'where': 'settings', 'error': broken})
    try:
        memdb.sweep_imports(conn, sync.machine_name())
        u = memdb.update(conn, a.projects)
        out['index'] = {'rows': u['rows'], 'errors': len(u['errors'])}
        if u['errors']:  # the count alone is shown nowhere
            out['errors'].append({'where': 'index', 'error': '%s: %s' % (u['errors'][0]['path'], u['errors'][0]['error'])})
    except Exception as e:
        fault('index', e)
    if broken:  # the default model would replace every vector of the owner's one
        out['embed'] = {'skipped': 'settings'}
    elif battery():
        out['embed'] = {'skipped': 'battery'}
    else:
        try:
            held = memdb.lock(a.db, 'embed', 0)
        except sqlite3.OperationalError as e:
            if 'locked' in str(e):
                out['embed'] = {'skipped': 'busy'}  # a chat embeds right now
            else:
                fault('embed', e)
        else:
            try:
                r = vectors.embed_pending(conn, model, embed_fn, a.embed_seconds, digest=digest)
                out['embed'] = {'done': r['done'], 'pending': r['pending'], 'errors': len(r['errors'])}
                if r['errors']:
                    out['errors'].append({'where': 'embed', 'error': r['errors'][0]['error']})
            except Exception as e:
                fault('embed', e)
            finally:
                held.close()
    if sync_dir:
        try:
            key, cipher = _key(a), _cipher(s)  # a key that cannot be read or a cipher that is none fails the sync step only
            if key:  # with none the sync would do nothing with the folder: no step, and /al-health says once how to turn encryption on
                held = memdb.lock(a.db, 'sync', a.sync_seconds)
                try:
                    r = sync.sync(conn, sync_dir, None, model, a.sync_seconds, digest=digest, key=key, cipher=cipher)
                finally:
                    held.close()
                out['sync'] = {'pushed': r['pushed'], 'pulled': r['pulled'], 'errors': len(r['errors'])}
                if r['errors']:
                    out['errors'].append({'where': 'sync', 'error': r['errors'][0]['error']})
        except Exception as e:
            fault('sync', e)
    if s.get('deleteOldChats') is True:
        try:  # what the share does not hold yet is not removed: the chat's text must be on the other computers first
            r = cleanup.run(conn, a.projects, not (sync_dir and sync.pending(conn)), os.path.join(os.path.dirname(a.db), 'handoffs'))
            out['cleanup'] = dict(removed=r['removed'], mb=r['mb'], waiting=r['waiting'], errors=len(r['errors']))
            if r['waiting'] and sync_dir and sync.pending(conn) and not _key(a):  # no sync step ran: they would wait for ever, unexplained
                out['cleanup']['why'] = texts.t('cleanup_needs_key')
            elif r['damaged']:
                out['cleanup']['why'] = texts.t('cleanup_damaged', paths=', '.join(r['damaged']))
            if r['errors']:
                out['errors'].append({'where': 'cleanup', 'error': '%s: %s' % (r['errors'][0]['path'], r['errors'][0]['error'])})
        except Exception as e:
            fault('cleanup', e)
    if os.name == 'nt':  # the folders of background runs hold commands and output in clear: a start prunes them, and no start may come
        import bg
        with contextlib.suppress(OSError):
            bg._prune(os.path.dirname(a.db))
    try:  # the words of what the index, the sync or a merge forgot or masked go out of the file
        memdb.optimize_fts(conn)
        memdb.vacuum_forgotten(conn)  # once, for what an older version forgot
    except Exception as e:
        fault('index', e)
    conn.execute("INSERT OR REPLACE INTO meta VALUES('job_last', ?)", (json.dumps(out, ensure_ascii=False),))
    return out


def _job(a):
    import job
    folder = os.path.dirname(a.db)
    if a.action == 'install':
        return job.install(folder, job.MINUTES if a.minutes is None else a.minutes, projects=a.projects, timeout=job.OWNER_TIMEOUT)
    if a.action == 'remove':
        return job.remove(timeout=job.OWNER_TIMEOUT)
    with contextlib.closing(memdb.connect(a.db)) as conn:
        last = memdb.meta(conn, 'job_last')
    minutes = job.installed()
    return {'supported': job.is_supported(), 'minutes': minutes, 'off': bool(minutes) and job.switched_off(), 'last': json.loads(last or 'null')}


def _last_turn(a):
    main, _ = find_session(a.projects, _session(a.session))
    return (main and last_usage(main)) or {'tokens': None, 'at': None, 'model': None}


def _gone(conn):
    """The removed chats the index knows; None when they cannot be read: the chats on the disk still count."""
    import cleanup
    try:
        return cleanup.gone(conn)
    except Exception:
        return None


def _savings(a):
    import savings
    convs = gone = conn = None  # no index to open (or its place unknown): the project's figure is left out
    try:
        try:
            conn = memdb.connect(a.db) if os.path.isfile(a.db) else None
            if conn:
                convs = [r[0] for r in conn.execute(
                    "SELECT DISTINCT p.conv FROM conv_projects p JOIN convs c ON c.conv = p.conv WHERE COALESCE(c.parent, '') = '' AND p.project IN (SELECT value FROM json_each(?))",
                    (json.dumps(project_keys(a.cwd, _aliases(a))),))]
        except Exception:
            convs = None
        gone = _gone(conn) if conn else None
    finally:
        if conn:
            conn.close()
    return savings.savings(a.projects, _session(a.session), convs, _savings_cache(a), gone)


def _agent_age(a):
    import savings
    return savings.agent_age(a.projects, _session(a.session), a.agent, a.ended, time.time())


def _review_hint(a):
    import review
    if not review.ponytail(claude_dir()):  # nobody to hint for: no transcript is read
        return {'ponytail': False, 'edits': 0}
    main, subs = find_session(a.projects, _session(a.session))
    return {'ponytail': True, 'edits': review.edits([main, *subs] if main else subs)}


def _cleanup_on(a):
    return _settings(crypto.settings_path(a.db))[0].get('deleteOldChats') is True


def _cleanup(a):
    """/al-cleanup: `on` and `off` write deleteOldChats; the answer says what is set and what `on` would remove at the first pass."""
    import cleanup
    if a.action != 'status':
        crypto.set_fields(crypto.settings_path(a.db), {'deleteOldChats': True if a.action == 'on' else None})
    try:
        with contextlib.closing(memdb.connect(a.db)) as conn:
            preview = cleanup.preview(conn, a.projects, os.path.join(os.path.dirname(a.db), 'handoffs'))
    except Exception:  # the setting is written: the answer says so and leaves the number out
        preview = None
    return {'on': _cleanup_on(a), 'preview': preview}


def _settings_fill(a):
    """The mod gives the values of /config for the keys its file lacks: the job reads the file only, and gets what the chats use."""
    values = json.loads(a.values)
    if not isinstance(values, dict):
        raise ValueError('--values: not an object')
    return {'added': crypto.set_fields(crypto.settings_path(a.db), values, fill=True)}


def _handoff(a):
    from handoff import build_handoff
    from redact import redact
    text = redact(build_handoff(a.projects, _session(a.session), a.today, a.memory_dir, a.compress, _cleanup_on(a), a.note))
    folder = os.path.join(os.path.dirname(a.db), 'handoffs')  # next to the index: ~/.claude/alethite/handoffs by default
    os.makedirs(folder, exist_ok=True)
    path = os.path.join(folder, a.session + '.md')
    with open(path, 'w', encoding='utf-8', newline='\n') as f:  # written before the answer: the owner's insurance if clear/submit fails
        f.write(text)
    return {'text': text, 'path': path}


def _handoff_sent(a):
    """The mod's /clear and first message went through: the old chat is handed off and /al-cleanup may remove it."""
    import cleanup
    sid = _session(a.session)
    return {'sent': cleanup.mark_sent(os.path.join(os.path.dirname(a.db), 'handoffs'), sid, find_session(a.projects, sid)[0])}


def _sync(a):
    import sync
    # a second sync waits its turn within its own time and then takes in only what is still new
    t0 = time.monotonic()
    # the key lies in the settings file: one that cannot be read is its own error, before anything is opened. As "no key" (`_key`) it would
    # send the owner to `encrypt on`, which fails on the same file
    s, broken = _settings(crypto.settings_path(a.db))
    if broken:
        raise ValueError(broken)
    conn = memdb.connect(a.db)  # first: it also makes the folder the lock file lies in
    lock = memdb.lock(a.db, 'sync', a.max_seconds)  # noqa: F841 (held until the return)
    if a.skip_batch:
        machine, n = a.skip_batch
        sync.skip_batch(conn, machine, int(n) if n.isdigit() else -1)
    cipher = _cipher(s, a.share_cipher)
    out = sync.sync(conn, a.sync_dir, a.machine, a.model, max(1, a.max_seconds - (time.monotonic() - t0)), _memory_dir(a.memory_dir), a.project_cwd,
                    key=_key(a), cipher=cipher, ask_facts=s.get('askSyncedFacts') is True)
    memdb.optimize_fts(conn)  # a forget taken in from a batch
    return out


_WAITS = {'maintain': 120, 'embed': 10, 'sync': 60}  # how long encrypt and index-dir wait for each lock of the background job
ENCRYPT_WAITS = {name: _WAITS[name] for name in indexdir.LOCKS}  # the names and their order are indexdir's; a lock without a wait is a KeyError at import
# How long encrypt pushes to the sync folder. The mod gives the whole command 600 s at most (the host's cap on a process); the locks (190 s at
# worst) and this leave about 290 s for the owner in the windows. What a big push leaves undone ends as note_share_pending: a repeat or the job
# finishes it.
ENCRYPT_PUSH_SECONDS = 120


@contextlib.contextmanager
def _all_locks(a, busy):
    """The three locks of the background job on the index in `a.db`, held for the block (a list of them, for a block that gives them back
    early). A lock held by another process is the ValueError `busy`; any other database error is not."""
    os.makedirs(os.path.dirname(a.db), exist_ok=True)  # the lock files lie there; memdb.connect would open the index (and refuse an encrypted one)
    locks = []
    try:
        for name, wait in ENCRYPT_WAITS.items():
            locks.append(memdb.lock(a.db, name, wait))
        yield locks
    except memdb.db_errors() as e:  # a locked lock file, or an index another process holds: nothing was lost
        if 'locked' not in str(e):
            raise
        raise ValueError(texts.t(busy)) from None
    finally:
        for lock in locks:
            lock.close()


def _encrypt(a):
    """/al-encrypt: on, join, off (windows ask the owner; the code is shown there and nowhere else) and status. No connection to the index
    is held meanwhile: Windows cannot replace a file that is open. The sync folder and the cipher come from the settings file unless given."""
    import dialogs, encrypt
    if a.action == 'status':
        return encrypt.status(a.db)  # from the files alone: no lock, no connection
    if a.where:
        indexdir.refuse_unread(a.where)
    # it would turn one of two indexes (and `off` would take the key from the other); but for the command the merge itself waits for (indexdir.absorb)
    if a.where and (a.where.fallback or a.where.merge_from and not (
            indexdir.mixed(a.where.db, a.where.merge_from) and a.action == ('on' if _key(a) else 'join'))):
        raise ValueError(texts.t('encrypt_index_away', dir=a.where.configured, home=os.path.dirname(a.where.merge_from or a.where.db)))
    s, _ = _settings(crypto.settings_path(a.db))
    sync_dir = _sync_dir(s) if a.sync_dir is None else a.sync_dir
    with _all_locks(a, 'encrypt_busy'):
        if a.action == 'off':
            return encrypt.off(a.db)
        ui = dialogs.WindowsUI()
        return getattr(encrypt, a.action)(a.db, sync_dir, _cipher(s, a.share_cipher), None, ui, index_cipher=_cipher(s, a.index_cipher, True),
                                          model=a.model, seconds=ENCRYPT_PUSH_SECONDS)  # the facts of the short memory wait for the next /al-sync


def _index_dir(a):
    """/al-index-dir: the index moves to the folder of --path, or of the window that asks when there is none. Alone like encrypt: the locks of
    the background job are held until `move` has switched over, and given back there (the old copy could not be deleted with them open)."""
    import dialogs
    ui = dialogs.WindowsUI()
    where = a.where or indexdir.Where(a.db, None, False, None)  # a run with --db: that index is the one that moves
    indexdir.refuse(where)  # what changes nothing is refused before the window opens and before any lock is waited for
    path = a.path or ui.pick_folder()  # before the locks: nobody waits while the owner looks for a folder
    if path is None:
        return {'done': False, 'notes': [texts.t('index_dir_cancelled')]}
    indexdir.refuse(where, path)
    with _all_locks(a, 'index_dir_busy') as locks:
        out = indexdir.move(where, path, _key(a), ui, locks=locks)
        a.where = None  # `main` adds the notice of where the index was before the command: stale now
        return out


def _forget(a):
    import encrypt
    conn = memdb.connect(a.db)
    if a.here:  # a lesson of a project, deleted in that project only (/al-lessons forget)
        return {'forgotten': memdb.drop_lesson(conn, a.conv, a.pos)}
    found = memdb.forget_preview(conn, a.conv, a.pos)
    convs, folder = found.pop('convs'), os.path.dirname(a.db)
    # by the files that are there: a conv read from a share is no name to delete by. They quote the chats; the .sent mark stays, the cleanup goes by it
    handoffs = [p for p in indexdir._handoffs_in(folder) if p.endswith('.md') and os.path.basename(p)[:-len('.md')] in convs]
    if a.dry_run:
        return dict(found, handoffs=len(handoffs))
    out = {'forgotten': memdb.forget(conn, a.conv, a.pos)}
    if not out['forgotten']:
        return out
    chats = [p[4:] if p.startswith('\\\\?\\') else p for (p,) in conn.execute('SELECT path FROM files ORDER BY path') if os.path.basename(p)[:-len('.jsonl')] in convs and os.path.exists(p)]
    for p in handoffs:
        try:
            os.remove(p)
        except OSError:
            chats.append(p)
    # forget does not reach into the backup of stage 2, a copy `encrypt` left beside either of them, nor one left by /al-index-dir
    db, backup = encrypt._files(a.db)
    copies = [p for p in (backup, *(f + end for f in (db, backup) for end in ('.plain', '.cg-new'))) if os.path.exists(p)]
    copies += [d for d in indexdir._old_copies(memdb.meta(conn, 'old_copy')) if not indexdir._same_folder(d, folder) and indexdir._left(d)]
    notes = [texts.t('forget_backup', path=p) for p in copies] + ([texts.t('forget_chats', paths=', '.join(chats))] if chats else [])
    if notes:
        out['note'] = ' '.join(notes)
    return out


# ---- lessons (stage 4): the model saves one with lesson_save; the mod lists them and asks which fit the owner's message

def _in_project(conn, a, fields):
    """The same lesson under the project's folder or an old one of it (projectAliases), or None: a renamed project gets no second copy."""
    return next(filter(None, (lessons.find(conn, k, fields) for k in project_keys(a.cwd, _aliases(a)))), None)


def _lesson_save(a):
    conn = memdb.connect(a.db)
    fields = {k: getattr(a, k) for k in lessons.FIELDS}
    if a.scope == 'all':
        out = lessons.save(conn, lessons.GLOBAL, fields)
    else:
        out = _in_project(conn, a, fields) or lessons.save(conn, project_key(a.cwd), fields)
    out['vector'] = lessons.embed_one(conn, out['id'], a.model) if out['new'] else 'ok'
    return out


def _lesson_width(a):
    """How many commands of late the lesson's trigger would have stopped: the mod asks before it saves. {} with no trigger to count."""
    trigger = lessons.trigger_of({k: getattr(a, k) for k in lessons.FIELDS})
    if trigger is None:
        return {}
    return lessons.width(a.projects, None if a.scope == 'all' else project_keys(a.cwd, _aliases(a)), trigger)


def _lessons(a):
    import sync
    conn = memdb.connect(a.db)
    return {'lessons': lessons.listing(conn, None if a.all else [*project_keys(a.cwd, _aliases(a)), lessons.GLOBAL]), 'facts': sync.held_facts(conn)}


def _facts_decide(a):
    import sync
    sync.decide_facts(memdb.connect(a.db), a.ids, a.answer == 'yes')
    return {}


def _lessons_match(a):
    down = []  # Ollama did not answer: the mod leaves it alone for a while

    def embed(*args, **kw):
        try:
            return vectors.ollama_embed(*args, **kw)
        except vectors.OllamaDown:
            down.append(True)
            raise

    found, state = lessons.match(memdb.connect(a.db), a.text, project_keys(a.cwd, _aliases(a)), a.model, a.min_score, a.limit, embed_fn=embed, timeout=a.timeout)
    return {'lessons': found, 'vector': state, **({'down': True} if down else {})}


def _lessons_suggest(a):
    """/al-lessons suggest: the groups of repeated errors with no lesson yet; across projects with --all, then without the raw errors."""
    import catalog
    import suggest
    conn = memdb.connect(a.db)
    keys = None if a.all else project_keys(a.cwd, _aliases(a))
    listed = [l for l in lessons.listing(conn, None if a.all else [*keys, lessons.GLOBAL])
              if not (l['open'] or l['global'] and l['from']) or l['id'] in a.accepted]  # a rule held or declined here covers nothing
    return {'groups': suggest.groups(conn, keys, catalog.load(), listed, limit=a.limit, examples=not a.all, aliases=_aliases(a)), 'all': a.all}


def _lessons_suggest_no(a):
    import suggest
    try:
        return {'dismissed': suggest.dismiss(memdb.connect(a.db), a.key)}
    except ValueError:
        raise ValueError(texts.t('suggest_bad_key', group=a.key)) from None


def _lessons_share(a):
    """/al-lessons share: one lesson of this project or for all projects as a block for the catalog form, or what in it must not go public."""
    import suggest
    conn = memdb.connect(a.db)
    lesson = next((l for l in lessons.listing(conn, [*project_keys(a.cwd, _aliases(a)), lessons.GLOBAL]) if l['pos'] == a.pos), None)
    if lesson is None:
        raise ValueError(texts.t('lesson_share_none', pos=a.pos))
    block = suggest.share_block(lesson)
    leaks = suggest.leaks(conn, block)
    return {'block': None if leaks else block, 'leaks': leaks, 'form': suggest.FORM}


def _catalog_match(a):
    import catalog
    entries = catalog.load()
    counts, error, fuzzy, fuzzy_error = None, None, None, None
    try:
        conn = memdb.connect(a.db) if os.path.isfile(a.db) else None  # no index (or its place unknown): the list without counts, never a new empty index
        if conn:
            sets = catalog.matched(conn, entries)
            counts = catalog.match(conn, entries, sets)
            if a.model:  # roadmap 23: the count by meaning comes beside the exact one and never instead of it
                fuzzy, fuzzy_error = catalog.fuzzy(conn, entries, a.model, sets)
        else:
            error = texts.t('catalog_no_index')
    except Exception as e:
        error = str(e) or type(e).__name__
    none = {'convs': None, 'projects': None}
    return {'entries': [{'id': e['id'], 'category': e['category'], 'scope': e['scope'], 'why': e['why'], 'text': catalog.text_of(e), 'fix': e.get('fix'),
                         'trigger': e.get('trigger'), 'lesson': lessons.saved_text(_catalog_fields(e)), **((counts or {}).get(e['id']) or none),
                         **{'fuzzy_' + k: v for k, v in ((fuzzy or {}).get(e['id']) or none).items()}} for e in entries],
            'counts_error': error, 'fuzzy_error': fuzzy_error if a.model and not error else None}  # not 'error': the mod reads that key as a failed call


WHY_HITS, WHY_CHARS = 2, 120


def _catalog_why(a):
    """/al-lessons catalog why: the records of this computer that come closest to a catalog record, so the owner sees why it was counted.
    Only errors and the owner's own words, a few lines each; nothing leaves the computer."""
    import catalog
    e = catalog.find(catalog.load(), a.id)
    if e is None:
        raise ValueError(texts.t('catalog_unknown', id=a.id))
    if not os.path.isfile(a.db):
        return {'hits': [], 'state': texts.t('catalog_no_index')}
    conn = memdb.connect(a.db)
    first, *why = catalog.queries_of(e)
    found, state = vectors.hybrid_search(conn, first, None, limit=20, budget=10 ** 6, model=a.model, also=why, kinds=catalog.COUNT_KINDS)
    hits = []
    for h in found:
        row = conn.execute('SELECT project FROM conv_projects WHERE conv = ? LIMIT 1', (h.get('parent') or h['conv'],)).fetchone()
        name = re.split(r'[\\/]', row[0].rstrip('\\/'))[-1] if row else ''
        hits.append({'ts': (h['ts'] or '')[:10], 'project': name, 'kind': h['kind'], 'text': ' '.join(h['snippet'].split())[:WHY_CHARS],
                     'own': h['origin'] is None and not h['open']})  # the mod shows which records it did not get from this computer
        if len(hits) == WHY_HITS:
            break
    return {'hits': hits, 'state': state}


def _catalog_fields(e):
    """The fields catalog-add saves for catalog record `e`, and whose text catalog-match gives as `lesson`."""
    if e['scope'] == 'all':  # lessons.save asks every lesson for the three fields; the chat reads only fix, and no caption that may be reworded goes in
        return {'action': 'Rule %s from the Alethite lessons catalog' % e['id'], 'symptom': 'Catalog rule %s' % e['id'], 'cause': 'A standing rule the owner chose from the catalog', 'fix': e['fix']}
    return {k: e.get(k) for k in lessons.FIELDS}


def _catalog_add(a):
    """/al-lessons add: a catalog record saved as lesson-save saves one; the mod passes only the id, the text comes from the catalog file."""
    import catalog
    e = catalog.find(catalog.load(), a.id)
    if e is None:
        raise ValueError(texts.t('catalog_unknown', id=a.id))
    fields = _catalog_fields(e)
    conn = memdb.connect(a.db)
    rule, out = e['scope'] == 'all', None
    if rule:  # the chat reads the fix alone: a rule with it, saved by words or by an earlier caption, is this one
        out = next(({**{k: l[k] for k in ('id', 'conv', 'pos', 'text')}, 'new': False}
                    for l in lessons.listing(conn, [lessons.GLOBAL]) if l['fix'] == e['fix']), None)
    if not out:
        # a forgotten text is barred for good on every computer: the owner asking again gets other bytes, the same ones everywhere
        n, action = 1, fields['action']
        while lessons.forgotten(conn, fields):
            n += 1
            fields['action'] = '%s (added again %d)' % (action[:lessons.FIELD_CHARS - 30], n)  # cut first: _clean would cut the number off
        out = lessons.save(conn, lessons.GLOBAL, fields) if rule else _in_project(conn, a, fields) or lessons.save(conn, project_key(a.cwd), fields)
    out['vector'] = lessons.embed_one(conn, out['id'], a.model) if out['new'] else 'ok'
    return {**out, 'scope': e['scope'], 'fix': e.get('fix')}


def _day(s):  # argparse reports a ValueError from a type function as a bad argument
    return datetime.date.fromisoformat(s).isoformat()


def _since(s):  # a date, or the start of the owner's day as a full UTC time
    return datetime.datetime.strptime(s, '%Y-%m-%dT%H:%M:%S').isoformat() if 'T' in s else _day(s)


def _savings_cache(a):  # one place, so /al-stats, /al-stats share and the savings line read one cache
    return os.path.join(_agents_home(a), 'savings-cache.json')


def _stats_inputs(a):
    """The index and the removed chats it knows, for _stats and _stats_share."""
    conn = memdb.connect(a.db)
    return conn, _gone(conn)


def _stats(a):
    import cleanup, stats, sync
    errors = []
    conn, gone = _stats_inputs(a)
    m = stats.metrics(a.projects, conn, a.since, a.until, errors, a.machine or sync.machine_name(), cleanup.saved_chains(conn), gone,
                      _savings_cache(a))
    return {'metrics': m, 'note': stats.note_markdown(m, a.host, a.today, json.loads(a.limits), a.rule_chars, a.memory_tokens, a.compression),
            'errors': errors}


def _stats_share(a):
    """/al-stats share: the same figures as /al-stats for `days` before the install day and the last `days` days, as one block for the form."""
    import cc_token_audit, cleanup, share, stats, sync
    errors = []
    conn, gone = _stats_inputs(a)
    saved = cleanup.saved_chains(conn)
    installed = a.installed
    if installed is None:  # the day found is kept: its chat is deleted one day, and the next earliest would be weeks later
        kept = memdb.meta(conn, 'mod_install_day')
        installed = min(filter(None, (kept, share.install_day(a.projects, saved))), default=None)
        if installed != kept:
            with conn:
                conn.execute("INSERT OR REPLACE INTO meta VALUES('mod_install_day', ?)", (installed,))
    if installed is None:
        raise ValueError(texts.t('share_no_install'))
    before_w, after_w = share.windows(installed, a.today, a.days)
    if after_w is None:
        raise ValueError(texts.t('share_too_soon', day=installed))
    m = [stats.metrics(a.projects, conn, cc_token_audit.utc_start(w[0].isoformat()), cc_token_audit.utc_start(w[1].isoformat()), errors, a.machine or sync.machine_name(), saved, gone, _savings_cache(a))
         for w in (before_w, after_w)]
    today = datetime.date.fromisoformat(a.today)
    return {'block': share.block(share.version(), before_w, after_w, *m, today), 'installed': installed, 'errors': errors}

def _bg_start(a):
    import bg
    return bg.start(os.path.dirname(a.db), a.session, a.name, a.command, a.cwd, a.status_file, a.if_cold, a.report, a.expected_minutes, a.chain)


def _maintain_detached(a):
    import bg
    if not _cleanup_on(a):
        return {'started': False}
    bg.spawn_detached([sys.executable, os.path.abspath(__file__), '--projects', a.projects, 'maintain'])  # maintain's own lock (wait 0) turns away a second run
    return {'started': True}


def _bg_resume(a):
    import bg
    return bg.resume(a.chain, a.auto)


def _bg_queue(a):
    import bg
    return bg.queue_edit(a.chain, a.action, a.rev, a.ids, a.id)


def _bg_alive(a):
    import bg
    return {'alive': bg.alive(a.dir)}


def _agents_home(a):  # the folder of the settings file: the key, the usage count and the downloaded engine live beside it
    return os.path.dirname(crypto.settings_path(a.db))


def _plugin_dir():
    return os.path.dirname(os.path.dirname(os.path.abspath(__file__)))


def _agents_cfg(a):
    import agents
    return agents.config(_settings(crypto.settings_path(a.db))[0])


def _agents_edit(a, fn):
    """fn(cfg) changes the normalized agents settings in place; read, change and write all happen under the settings lock."""
    import agents

    def update(raw):
        cfg = agents.config({'agents': raw})
        fn(cfg)
        box.append(cfg)
        return cfg
    box = []
    crypto.set_fields(crypto.settings_path(a.db), {'agents': update})
    return box[-1]


def _agents_status(a):
    import agents
    home, plug = _agents_home(a), _plugin_dir()
    cfg, project, key = _agents_cfg(a), project_key(a.cwd), agents.load_key(home)
    path = agents.engine_path(plug, home)
    role = lambda r: not isinstance(agents.pick(r, 'auto', cfg, project, bool(key)), agents.Refusal)
    return {'engine': {'path': path, 'source': 'none' if not path else 'local' if path == agents.local_engine(plug) else 'bin', 'version': agents.engine_version(plug, path) if path else ''},
            'ollama': cfg['ollama'],
            'openrouter': {**cfg['openrouter'], 'hasKey': bool(key), 'today': agents.usage_today(home),
                           'paid': {r: bool(cfg['openrouter'][r]) and not agents.is_free(cfg['openrouter'][r], home, cfg['recheckDays']) for r in agents.ROLES}},
            'external': agents.allowed(project, cfg), 'roles': {'scout': role('scout'), 'coder': role('coder')}, 'maxMinutes': cfg['maxMinutes'],
            'recheck': agents.recheck(cfg, home), 'unsafe': agents.unsafe(home)}


def _agents_check(a):
    import agents
    return agents.check(a.cwd, _agents_cfg(a), _agents_home(a), _plugin_dir())


def _agents_write(a):  # exactly the models the owner was shown, no engine run
    import agents
    try:
        rec = json.loads(a.rec)
    except ValueError:
        rec = None
    if not agents.valid_rec(rec):
        raise ValueError(texts.t('agents_bad_rec'))
    _agents_edit(a, lambda cfg: [cfg[kind].update({r: m for r, m in rec[kind].items() if m}) for kind in rec])
    return {'written': True}


def _agents_run(a):
    import agents
    task = _stdin_task()
    return agents.run(task, a.cwd, _agents_cfg(a), _agents_home(a), _plugin_dir(), sys.stdout)


def _stdin_task():
    task = json.loads(sys.stdin.read().lstrip('\ufeff'))
    if not isinstance(task, dict):
        raise ValueError('stdin: not an object')
    return task


def _sandbox_new(a):  # {"project", "packages"?, "take"?, "allow"?: the owner said yes to the place, "base"?} on stdin
    import sandbox
    task = _stdin_task()
    return sandbox.new(task.get('project'), task.get('packages'), _agents_home(a), _plugin_dir(), task.get('take'), task.get('allow') is True, task.get('base'))


def _sandbox_run(a):  # {"copy", "command", "stdin"?, "seconds"?, "cwd"?} on stdin
    import sandbox
    task = _stdin_task()
    return sandbox.run(task.get('copy'), task.get('command'), task.get('stdin'), task.get('seconds'), _agents_home(a), _plugin_dir(), task.get('cwd'))


def _sandbox_state(a):  # {"project", "copy"?} on stdin
    import sandbox
    task = _stdin_task()
    return sandbox.state(task.get('project'), _agents_home(a), task.get('copy'))


def _sandbox_check(a):  # before alethite:tester is started; changes nothing
    import sandbox
    return sandbox.check(_agents_home(a), _plugin_dir())


def _sandbox_clear(a):  # by hand, from a console: INSTALL.md, "Removing Alethite"
    import sandbox
    return sandbox.clear(_agents_home(a), _plugin_dir())


def _agents_key(a):
    import agents, dialogs
    key = dialogs.WindowsUI().ask_code(texts.t('agents_key_prompt'))
    key = key.strip() if key else ''
    if key:
        agents.save_key(_agents_home(a), key)
    return {'saved': bool(key)}  # the key itself is never in an answer


def _agents_external(a):
    project = project_key(a.cwd)

    def change(cfg):
        keep = [p for p in cfg['externalProjects'] if p != project]
        cfg['externalProjects'] = keep + [project] if a.on else keep
    _agents_edit(a, change)
    return {'external': bool(a.on)}


def _agents_set(a):
    import agents
    out, change = {}, {}
    if a.minutes is not None:
        if not re.fullmatch(r'\d{1,4}', a.minutes) or not 1 <= int(a.minutes) <= 1440:
            raise ValueError(texts.t('agents_bad_minutes', value=a.minutes))
        change['maxMinutes'] = int(a.minutes)
        cool = agents.SHORT_COOL_MINUTES if a.short_cache else agents.COOL_MINUTES
        if change['maxMinutes'] > cool:  # the main chat's cache is cold after that wait
            out['warning'] = texts.t('agents_cool_warning', minutes=cool)
    if a.recheck is not None:
        if not re.fullmatch(r'\d{1,3}', a.recheck) or not 0 <= int(a.recheck) <= 365:
            raise ValueError(texts.t('agents_bad_recheck', value=a.recheck))
        change['recheckDays'] = int(a.recheck)
    if a.url is not None:
        if not re.match(r'https?://[^\s/]', a.url) or agents.odd_url(a.url):
            raise ValueError(texts.t('agents_bad_url', value=a.url))
        change['url'] = a.url

    def apply(cfg):
        if 'maxMinutes' in change:
            cfg['maxMinutes'] = change['maxMinutes']
        if 'recheckDays' in change:
            cfg['recheckDays'] = change['recheckDays']
        if 'url' in change:
            cfg['ollama']['url'] = change['url']
        for kind in ('ollama', 'openrouter'):
            v = getattr(a, kind)
            if v:
                cfg[kind]['on'] = v == 'on'
    cfg = _agents_edit(a, apply)
    return {**out, 'maxMinutes': cfg['maxMinutes'], 'recheckDays': cfg['recheckDays'], 'ollama': cfg['ollama'], 'openrouter': cfg['openrouter']}


def _parser():
    p = _Parser(prog='cg.py')
    p.add_argument('--db')  # the index file; without it `main` asks indexdir.resolve (the home settings), with it they are not read at all
    p.set_defaults(where=None)  # the answer of resolve, once `main` has one
    p.add_argument('--projects', default=os.path.join(claude_dir(), 'projects'))
    p.add_argument('--lang', default='en')  # of the texts the owner and the model read: errors, the handoff, the note
    p.add_argument('--follow-job', action='store_true')  # the mod's calls only: the background job is made again to run this cg.py (job.follow)
    sub = p.add_subparsers(dest='cmd', required=True)

    def add(name, fn):
        s = sub.add_parser(name)
        s.set_defaults(fn=fn)
        return s

    one = add('index', _index).add_mutually_exclusive_group()
    one.add_argument('--rebuild', action='store_true')
    one.add_argument('--session')  # one chat's transcripts only, a short run (the mod after each turn)
    s = add('status', _status)
    s.add_argument('--cwd')
    s.add_argument('--machine')  # the name of this computer's folder in the sync folder; COMPUTERNAME by default
    s = add('recall', _recall)
    s.add_argument('--query', required=True)
    s.add_argument('--also', action='append', default=[])  # other wordings of the same search (stage 4), one item each
    s.add_argument('--hide', action='append', default=[], type=_hidden)  # conv:pos of a lesson the mod holds back: it takes no place of the limit
    s.add_argument('--hide-row', action='append', default=[], type=_hidden_row)  # rowid:hash:conv of one such record (a lesson of an open share)
    s.add_argument('--no-update', action='store_true')  # the mod's re-run: the index is not read again
    s.add_argument('--words-only', action='store_true')  # the mod's re-run after a first run without vectors
    s.add_argument('--limit', type=int, default=8)
    s.add_argument('--model', default=vectors.MODEL)
    s.add_argument('--compress', choices=LEVELS, default='off')  # what the model reads of the memory (stage 3); the mod passes its setting
    scope = s.add_mutually_exclusive_group()
    scope.add_argument('--cwd', default=os.getcwd())
    scope.add_argument('--all', action='store_true')
    s = add('expand', _expand)
    s.add_argument('--conv', required=True)
    s.add_argument('--pos', type=int, required=True)
    s.add_argument('--compress', choices=LEVELS, default='off')
    scope = s.add_mutually_exclusive_group()
    scope.add_argument('--cwd', default=os.getcwd())
    scope.add_argument('--all', action='store_true')
    s = add('compress', _compress)
    s.add_argument('--level', choices=LEVELS, default='ultra')
    s.add_argument('--file')
    s = add('embed', _embed)
    s.add_argument('--model', default=vectors.MODEL)
    s.add_argument('--max-seconds', type=float, default=120)
    s.add_argument('--on-mains', action='store_true')  # nothing on a battery
    s.add_argument('--again', action='store_true')  # every vector anew, after /al-health told of another build of the model
    add('last-turn', _last_turn).add_argument('--session', required=True)
    s = add('handoff', _handoff)
    s.add_argument('--session', required=True)
    s.add_argument('--today', required=True)
    s.add_argument('--memory-dir')
    s.add_argument('--compress', choices=LEVELS, default='off')
    s.add_argument('--note')  # a background run goes on in this chat: its own section at the end
    add('handoff-sent', _handoff_sent).add_argument('--session', required=True)
    s = add('savings', _savings)
    s.add_argument('--session', required=True)
    s.add_argument('--cwd', required=True)
    s = add('agent-age', _agent_age)
    s.add_argument('--session', required=True)
    s.add_argument('--agent', required=True)
    s.add_argument('--ended')  # the mod's own record of when the agent finished (ISO time); its last call without it
    s = add('review-hint', _review_hint)
    s.add_argument('--session', required=True)
    s = add('sync', _sync)
    s.add_argument('--sync-dir', required=True)
    s.add_argument('--machine')
    s.add_argument('--model', default=vectors.MODEL)  # the model this computer embeds with: vectors of another are not taken in
    s.add_argument('--max-seconds', type=float, default=60)
    s.add_argument('--memory-dir')  # the auto-memory folder of the current project, and its root: the short memory is synced for it
    s.add_argument('--project-cwd')
    s.add_argument('--skip-batch', nargs=2, metavar=('MACHINE', 'N'))
    s.add_argument('--share-cipher', choices=crypto.CIPHERS)  # of the sync folder when the index has a key; the settings file's by default
    s = add('encrypt', _encrypt)
    s.add_argument('action', choices=('on', 'join', 'off', 'status'))
    s.add_argument('--sync-dir')  # the settings file's by default; '' leaves the sync folder alone
    s.add_argument('--share-cipher', choices=crypto.CIPHERS)
    s.add_argument('--index-cipher', choices=crypto.INDEX_CIPHERS)  # of the index files; the settings file's by default
    s.add_argument('--model', default=vectors.MODEL)
    add('index-dir', _index_dir).add_argument('--path')  # a window chooses the folder without it
    for name, fn in (('lesson-save', _lesson_save), ('lesson-width', _lesson_width)):  # one set of flags: the mod builds both alike
        s = add(name, fn)
        s.add_argument('--cwd', default=os.getcwd())
        s.add_argument('--model', default=vectors.MODEL)
        s.add_argument('--scope', choices=('project', 'all'), default='project')
        for k in lessons.FIELDS:
            s.add_argument('--' + k, required=k in lessons.REQUIRED)
    s = add('lessons', _lessons)
    scope = s.add_mutually_exclusive_group()
    scope.add_argument('--cwd', default=os.getcwd())
    scope.add_argument('--all', action='store_true')
    s = add('facts-decide', _facts_decide)  # the owner's answer for held facts (askSyncedFacts); the next sync places the accepted ones
    s.add_argument('answer', choices=('yes', 'no'))
    s.add_argument('ids', nargs='+')
    s = add('lessons-match', _lessons_match)
    s.add_argument('--cwd', default=os.getcwd())
    s.add_argument('--text', required=True)
    s.add_argument('--model', default=vectors.MODEL)
    s.add_argument('--min-score', type=float, default=0.45)
    s.add_argument('--limit', type=int, default=2)
    s.add_argument('--timeout', type=float, default=5)  # the owner waits for this one: a cold Ollama is skipped, not waited for
    s = add('lessons-suggest', _lessons_suggest)
    scope = s.add_mutually_exclusive_group()
    scope.add_argument('--cwd', default=os.getcwd())
    scope.add_argument('--all', action='store_true')
    s.add_argument('--limit', type=int, default=10)
    s.add_argument('--accepted', type=int, action='append', default=[])  # the ids held back that the owner said Yes to
    add('lessons-suggest-no', _lessons_suggest_no).add_argument('--key', required=True)
    s = add('lessons-share', _lessons_share)
    s.add_argument('--pos', type=int, required=True)
    s.add_argument('--cwd', default=os.getcwd())
    add('catalog-match', _catalog_match).add_argument('--model')
    s = add('catalog-why', _catalog_why)
    s.add_argument('--id', required=True)
    s.add_argument('--model', default=vectors.MODEL)
    s = add('catalog-add', _catalog_add)
    s.add_argument('--id', required=True)
    s.add_argument('--cwd', default=os.getcwd())
    s.add_argument('--model', default=vectors.MODEL)
    s = add('maintain', maintain)
    s.add_argument('--settings')  # the mod's settings file; the index's own by default (the home one for an index in its folder)
    s.add_argument('--embed-seconds', type=float, default=300)
    s.add_argument('--sync-seconds', type=float, default=60)
    s = add('job', _job)
    s.add_argument('action', choices=('install', 'remove', 'status'))
    s.add_argument('--minutes', type=int, default=None)  # job.MINUTES
    add('cleanup', _cleanup).add_argument('action', choices=('on', 'off', 'status'))
    add('settings-fill', _settings_fill).add_argument('--values', required=True)  # JSON object
    s = add('bg-start', _bg_start)
    for flag in ('session', 'name', 'cwd', 'if-cold', 'command'):
        s.add_argument('--' + flag, required=True)
    s.add_argument('--status-file')
    s.add_argument('--report', default='end')
    s.add_argument('--expected-minutes', type=float)
    s.add_argument('--chain')
    s = add('bg-resume', _bg_resume)
    s.add_argument('--chain', required=True)
    s.add_argument('--auto', action='store_true')
    s = add('bg-queue', _bg_queue)
    s.add_argument('--chain', required=True)
    s.add_argument('action', choices=('list', 'order', 'remove'))
    s.add_argument('--rev', type=int)
    s.add_argument('--ids', type=lambda v: [int(x) for x in v.split(',') if x])
    s.add_argument('--id', type=int)
    add('bg-alive', _bg_alive).add_argument('--dir', required=True)
    add('maintain-detached', _maintain_detached)
    s = add('forget', _forget)
    s.add_argument('--conv', required=True)
    s.add_argument('--pos', type=int, required=True)
    s.add_argument('--dry-run', action='store_true')  # list the texts, delete nothing
    s.add_argument('--here', action='store_true')  # a lesson of one project: the same text stays elsewhere and can be saved again
    s = add('agents-status', _agents_status)
    s.add_argument('--cwd', required=True)
    s = add('agents-check', _agents_check)
    s.add_argument('--cwd', required=True)
    s = add('agents-write', _agents_write)
    s.add_argument('--rec', required=True)  # JSON: the recommendations the check showed
    add('agents-run', _agents_run).add_argument('--cwd', required=True)  # the task is JSON on stdin; progress lines come before the answer
    add('agents-key', _agents_key)
    add('sandbox-new', _sandbox_new)
    add('sandbox-run', _sandbox_run)
    add('sandbox-state', _sandbox_state)
    add('sandbox-clear', _sandbox_clear)
    add('sandbox-check', _sandbox_check)
    s = add('agents-external', _agents_external)
    s.add_argument('--cwd', required=True)
    g = s.add_mutually_exclusive_group(required=True)
    g.add_argument('--on', action='store_true')
    g.add_argument('--off', action='store_true')
    s = add('agents-set', _agents_set)
    s.add_argument('--short-cache', action='store_true')  # the mod's: the main chat's last request wrote a 5-minute cache
    s.add_argument('--ollama', choices=('on', 'off'))
    s.add_argument('--openrouter', choices=('on', 'off'))
    s.add_argument('--url')
    s.add_argument('--minutes')  # checked by hand: argparse's own error would not name the range
    s.add_argument('--recheck')  # days between checks the mod reminds of, 0 to 365 (0: no reminder); checked by hand as --minutes
    s = add('stats', _stats)
    s.add_argument('--since', type=_since, required=True)
    s.add_argument('--until', type=_since)
    s.add_argument('--machine')  # as for sync, whose owner messages are counted. COMPUTERNAME by default
    s.add_argument('--host', required=True)
    s.add_argument('--today', type=_day, required=True)
    s.add_argument('--limits', required=True)  # JSON: [{"kind", "percentUsed"}, ...]
    s.add_argument('--rule-chars', type=int, required=True)
    s.add_argument('--memory-tokens', type=int, default=0)  # MEMORY.md in the context now, as the engine counts it
    s.add_argument('--compression', choices=LEVELS, default='off')
    s = add('stats-share', _stats_share)
    s.add_argument('--today', type=_day, required=True)
    s.add_argument('--days', type=int, default=7)
    s.add_argument('--installed', type=_day)  # the owner's own install day, over the one found in the transcripts
    s.add_argument('--machine')
    return p


def _job_step(notes, key, fn, *args):
    """A step of the background job's move to the new name: an error is the note `key` in the answer (None comes back), it never stops the command."""
    try:
        return fn(*args)
    except Exception as e:
        notes.append(texts.t(key, e=e))


def _old_task_off():
    """The background job of the old name is taken off before its folder moves (its code would make the old folder again). Its interval, 0 if none."""
    import job
    minutes = job.installed(task=job.OLD_TASK)
    if minutes:
        job.remove(task=job.OLD_TASK, end=True)  # a running old `maintain` would keep the old index open and the folder could not move
    return minutes or 0


def _new_task_on(folder, minutes, projects):
    import job
    if not job.installed():
        job.install(folder, minutes, projects=projects)


def main(argv):
    for stream in (sys.stdout, sys.stderr, sys.stdin):  # stderr: the progress line of embed; stdin: the text cg.py compress reads
        if stream is not None:  # pythonw, the background job's, has none of them
            stream.reconfigure(encoding='utf-8')
    problem = merged = a = None  # problem: why the index cannot be used, every answer says so, an error answer too
    home_notes = []  # of the one-time move of the mod folder (crypto.move_home), told in every answer as well
    try:
        a = _parser().parse_args(argv)
        texts.lang = a.lang
        if a.db is not None:
            a.db = os.path.abspath(a.db)  # a bare name has no folder: the settings and locks lie beside the index
        else:
            # job is imported (it costs time) only when the old folder or --follow-job asks for it; the flag finds an old task that outlived the move
            minutes = (os.path.isdir(crypto.OLD_HOME_DIR) or a.follow_job) and _job_step(home_notes, 'home_old_task_failed', _old_task_off)
            if minutes is None and os.path.isdir(crypto.OLD_HOME_DIR) and not os.path.exists(crypto.HOME_DIR):  # None: the old task stays
                home_notes.append(texts.t('home_move_waits', old=crypto.OLD_HOME_DIR, new=crypto.HOME_DIR))  # only here does a move wait for the task
                crypto.HOME_DIR = crypto.OLD_HOME_DIR  # it and the mod share one index (its next run would build a second in a folder made again); a later run removes it and moves
            else:
                home_notes += crypto.move_home(wait=not _short(a))  # the settings and the index are read from the new folder, a run with --db leaves the old one alone
            a.db = os.path.join(crypto.HOME_DIR, 'index.db')  # a place for files beside it (the handoff, the job's task file) when no index can be used: it is never opened then
            try:
                a.where = indexdir.resolve()
            except (ValueError, OSError) as e:
                problem = str(e)
                if not _index_free(a):
                    raise
            else:
                a.db = a.where.db
                if a.where.configured:  # the settings of an index in that folder are still the home ones
                    crypto.INDEX_DIRS.add(crypto.norm(a.where.configured))
            finally:
                if minutes:  # the job of the old name comes back under the new one, whatever resolve said
                    _job_step(home_notes, 'home_job_failed', _new_task_on, os.path.dirname(a.db), minutes, a.projects)
        if a.follow_job:
            import job
            home_notes += job.follow(os.path.dirname(a.db), projects=a.projects)
        # the folder is back and the home folder has a temporary index: it is merged first, and its locks are given back before the command
        # a plain pair never reads the key (memdb._open): a key that cannot be read must not stop it
        # a merge of a big index takes seconds: not in a run that needs no index, nor in the prompt hook's lessons-match, which has eight
        pending = not _short(a) and a.where and a.where.merge_from  # the path of the temporary index, or nothing
        enc = pending and (crypto.is_encrypted(a.where.db) or crypto.is_encrypted(a.where.merge_from))
        merged = pending and indexdir.merge_back(a.where, crypto.load_key(crypto.settings_path(a.db)) if enc else None)
        if pending and not os.path.exists(pending):  # merged and deleted just now: the command is not to see it as still to merge
            a.where = a.where._replace(merge_from=None)
        if a.where and (a.where.fallback or a.where.settings_error) and not _index_free(a):  # before anything is read from a transcript
            indexdir.apply_forgets(a.db)
        elif a.where and a.where.configured and not _short(a):
            # forgets made on C: while the settings were unreadable; never on the per-prompt path, and a busy index takes them on the next run
            with contextlib.suppress(Exception):
                # shortcut: may re-send forget lines the other computer already has (a new or older folder index, or a home index synced while settings were broken); it ignores a forget it has, upgrade if duplicate lines ever cost a real amount
                indexdir.apply_forgets(a.db, push=True)  # that home index is never merged: its outbox line would stay there
        try:
            out, code = a.fn(a), 0
        finally:
            if a.where:
                with contextlib.suppress(OSError):  # it must not replace the command's own exception, nor stop keep_forgets
                    indexdir.remark(a.where)
                # this run, or the merge before it, may have made forgets or taken some in; the home index of unreadable settings keeps its own too
                if (a.where.configured and not a.where.fallback or a.where.settings_error) and not _short(a):
                    indexdir.keep_forgets(a.db)
        note = merged or indexdir.notice(a.where)
        if note and isinstance(out, dict):
            out['index_notice'] = note
    except _Help as h:
        out, code = {'help': str(h)}, 0
    except Exception as e:
        out, code = {'error': '%s: %s' % (type(e).__name__, e)}, 1
        note = a and (merged or indexdir.notice(a.where))  # an error answer tells where the index is as well
        if note:
            out['index_notice'] = note
    if problem:
        out['index_problem'] = problem
    if home_notes:
        out['home_notes'] = home_notes
    print(json.dumps(out, ensure_ascii=False))
    return code


if __name__ == '__main__':
    sys.exit(main(sys.argv[1:]))
