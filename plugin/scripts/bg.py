"""Long background runs: a detached wrapper runs a chain of jobs from queue.json, keeps a lock while alive (Windows only)."""
import contextlib
import datetime
import json
import msvcrt
import os
import shutil
import signal
import subprocess
import sys
import tempfile
import time

import texts

DAYS = 7  # a run folder older than this is deleted by the next start
LOCK = 'alive.lock'


def _now():
    return datetime.datetime.now(datetime.timezone.utc).isoformat()


def spawn_detached(argv, cwd=None):
    """No console window, no parent pipes (with them `$.process.run` waits for the child); no job breakaway until it is needed."""
    flags = subprocess.DETACHED_PROCESS | subprocess.CREATE_NEW_PROCESS_GROUP
    return subprocess.Popen(argv, cwd=cwd, creationflags=flags, stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL,
                            stderr=subprocess.DEVNULL, close_fds=True).pid


def alive(dir):
    """True while the wrapper holds the lock: we cannot take it ourselves."""
    try:
        fd = os.open(os.path.join(dir, LOCK), os.O_RDWR)
    except OSError:
        return False
    try:
        msvcrt.locking(fd, msvcrt.LK_NBLCK, 1)
    except OSError:
        return True
    finally:
        os.close(fd)  # closing gives a lock we took back
    return False


@contextlib.contextmanager
def _qlock(chain):
    """queue.lock around every read-modify-write of queue.json; blocks (LK_LOCK gives up after 10 s, so it is retried)."""
    fd = os.open(os.path.join(chain, 'queue.lock'), os.O_RDWR | os.O_CREAT)
    try:
        for i in range(6):
            try:
                msvcrt.locking(fd, msvcrt.LK_LOCK, 1)
                break
            except OSError:
                if i == 5:
                    raise
        try:
            yield
        finally:
            msvcrt.locking(fd, msvcrt.LK_UNLCK, 1)  # unlock before closing: a waiter need not wait for the OS to free it
    finally:
        os.close(fd)


def _read(chain):
    for i in range(50):
        try:
            with open(os.path.join(chain, 'queue.json'), encoding='utf-8') as f:
                return json.load(f)
        except PermissionError:  # Windows: the file is being replaced just now
            if i == 49:
                raise
            time.sleep(0.05)


def _write(chain, q):
    q['rev'] += 1
    tmp = os.path.join(chain, 'queue.json.tmp')
    with open(tmp, 'w', encoding='utf-8') as f:
        json.dump(q, f, ensure_ascii=False)
    for i in range(50):
        try:
            return os.replace(tmp, os.path.join(chain, 'queue.json'))
        except PermissionError:  # Windows: a reader (the mod, a test) has the file open for a moment
            if i == 49:
                raise
            time.sleep(0.05)


def _waiting(q):
    return [j for j in q['jobs'] if j['state'] == 'waiting']


def _busy(d):
    try:
        return any(j['state'] in ('waiting', 'running') for j in _read(d)['jobs'])
    except (OSError, ValueError, KeyError):
        return False


def _prune(base):
    root = os.path.join(base, 'bg')
    if not os.path.isdir(root):
        return
    old = time.time() - DAYS * 86400
    for n in os.listdir(root):
        d = os.path.join(root, n)
        try:
            if os.path.getmtime(d) < old and not alive(d) and not _busy(d):
                shutil.rmtree(d, ignore_errors=True)
        except OSError:  # another start pruned it just now
            continue


def _launch(chain):
    """Start the wrapper and wait until it holds the lock (or has already run everything)."""
    pid = spawn_detached([sys.executable, os.path.abspath(__file__), 'wrap', chain])
    end = time.monotonic() + 15  # the wrapper takes its lock a moment after the start: wait, so alive() is True when we return
    while not alive(chain) and _waiting(_read(chain)) and time.monotonic() < end:
        time.sleep(0.02)
    if not alive(chain) and _waiting(_read(chain)):
        with contextlib.suppress(OSError):  # the first job starts only after the lock, so a wrapper that never held it ran nothing
            os.kill(pid, signal.SIGTERM)
        raise RuntimeError(texts.t('bg_not_started', dir=chain))
    return pid


def _resume(chain, q, auto):
    """Under queue.lock. Returns (result, pid of the new wrapper or None)."""
    r = {'resumed': False, 'alive': alive(chain), 'stopped': False}
    if r['alive']:
        return r, None
    for j in q['jobs']:
        if j['state'] == 'running':
            j['state'], j['ended'] = 'lost', _now()
    if not _waiting(q):
        q['closed'] = True
    elif auto and q['auto_restarted']:
        r['stopped'] = True
    else:
        q['auto_restarted'] = auto
        r['resumed'] = True
    _write(chain, q)
    return r, _launch(chain) if r['resumed'] else None


def resume(chain, auto):
    with _qlock(chain):
        return _resume(chain, _read(chain), auto)[0]


def start(base, session, name, command, cwd, status_file, if_cold, report='end', expected_minutes=None, chain=None):
    bad_minutes = expected_minutes is not None and (isinstance(expected_minutes, bool) or not isinstance(expected_minutes, (int, float)) or not expected_minutes > 0)
    for bad, key in ((not os.path.isdir(cwd), 'bg_bad_cwd'), (if_cold not in ('show', 'new_worker'), 'bg_bad_if_cold'),
                     (not name.strip() or not command.strip(), 'bg_empty'),
                     (status_file is not None and not os.path.isabs(status_file), 'bg_bad_status_file'),
                     (report not in ('now', 'end'), 'bg_bad_report'), (bad_minutes, 'bg_bad_expected')):
        if bad:
            raise ValueError(texts.t(key))

    def add(q, d):
        n = max((j['id'] for j in q['jobs']), default=0) + 1  # not len(): a remove leaves a gap
        jd = os.path.join(d, str(n))
        os.makedirs(jd, exist_ok=True)
        q['jobs'].append(dict(id=n, name=name, command=command, cwd=cwd, status_file=status_file, if_cold=if_cold, report=report,
                              expected_minutes=expected_minutes, state='waiting', dir=jd, log=os.path.join(jd, 'log.txt'),
                              started=None, ended=None, code=None, error=None))
        return q['jobs'][-1]

    if chain and os.path.exists(os.path.join(chain, 'queue.json')):
        with _qlock(chain):
            q = _read(chain)
            if not q['closed']:  # the wrapper sets closed under this same lock: a job is either seen by it or goes to a new chain
                j = add(q, chain)
                _write(chain, q)
                try:
                    pid = _resume(chain, q, False)[1]  # a dead wrapper: this is the owner continuing by hand
                except RuntimeError:  # the launch failed: take the job back, or a retry would run it twice
                    q['jobs'] = [x for x in q['jobs'] if x['id'] != j['id']]
                    _write(chain, q)
                    shutil.rmtree(j['dir'], ignore_errors=True)
                    raise
                return {'queued': True, 'position': len(_waiting(q)), 'chain': chain, 'job': j['id'], 'log': j['log'], 'pid': pid}
    _prune(base)
    now = datetime.datetime.now(datetime.timezone.utc)
    os.makedirs(os.path.join(base, 'bg'), exist_ok=True)
    d = tempfile.mkdtemp(prefix='%s-%s-' % (session, now.strftime('%Y%m%d-%H%M%S')), dir=os.path.join(base, 'bg'))
    q = {'rev': 0, 'closed': False, 'auto_restarted': False, 'jobs': []}
    j = add(q, d)
    _write(d, q)
    try:
        pid = _launch(d)
    except RuntimeError:  # nobody knows this folder: do not leave a waiting job behind
        shutil.rmtree(d, ignore_errors=True)
        raise
    return {'queued': False, 'position': 0, 'chain': d, 'job': j['id'], 'log': j['log'], 'pid': pid}


def queue_edit(chain, action, rev=None, ids=None, id=None):
    with _qlock(chain):
        q = _read(chain)
        w = _waiting(q)
        stale = action != 'list' and rev != q['rev']
        if not stale and action == 'order':
            if sorted(ids or []) != sorted(j['id'] for j in w):
                raise ValueError(texts.t('bg_bad_order'))
            by = {j['id']: j for j in w}
            it = iter(ids or [])
            q['jobs'] = [by[next(it)] if j['state'] == 'waiting' else j for j in q['jobs']]
            _write(chain, q)
        elif not stale and action == 'remove':
            gone = [j for j in w if j['id'] == id]
            if not gone:
                raise ValueError(texts.t('bg_bad_remove'))
            q['jobs'].remove(gone[0])
            shutil.rmtree(gone[0]['dir'], ignore_errors=True)
            _write(chain, q)
        return {'rev': q['rev'], 'stale': stale,
                'waiting': [{k: j[k] for k in ('id', 'name', 'report', 'expected_minutes')} for j in _waiting(q)]}


def _take(chain):
    """The first waiting job becomes running; none left closes the chain, under the lock start() queues under."""
    with _qlock(chain):
        q = _read(chain)
        w = _waiting(q)
        if w:
            w[0]['state'], w[0]['started'] = 'running', _now()
        else:
            q['closed'] = True
        _write(chain, q)
        return w[0] if w else None


def _finish(chain, id, code, error):
    with _qlock(chain):
        q = _read(chain)
        for j in q['jobs']:
            if j['id'] == id:
                j.update(state='done', code=code, error=error, ended=_now())
        if error is None:
            q['auto_restarted'] = False
        _write(chain, q)


def wrap(chain):
    fd = os.open(os.path.join(chain, LOCK), os.O_RDWR | os.O_CREAT)
    try:
        msvcrt.locking(fd, msvcrt.LK_LOCK, 1)  # retries for a while: alive() holds the same byte for a moment
        while True:
            j = _take(chain)
            if j is None:
                return 0
            code = error = None
            try:
                # shortcut: cmd's own echo of non-ASCII into log.txt goes through the OEM code page; the mod shows only the log's path
                with open(j['log'], 'wb') as log:  # the raw bytes of the command
                    code = subprocess.run(j['command'], shell=True, cwd=j['cwd'], stdin=subprocess.DEVNULL, stdout=log,
                                          stderr=subprocess.STDOUT, creationflags=subprocess.CREATE_NO_WINDOW).returncode
            except Exception as e:
                error = '%s: %s' % (type(e).__name__, e)
                with contextlib.suppress(OSError), open(j['log'], 'a', encoding='utf-8') as log:  # the file the model and the owner are sent to
                    log.write(error + '\n')
            _finish(chain, j['id'], code, error)
    finally:
        os.close(fd)  # the lock goes with the process anyway; closing helps callers that run wrap in-process


if __name__ == '__main__':
    if len(sys.argv) == 3 and sys.argv[1] == 'wrap':
        sys.exit(wrap(sys.argv[2]))
    sys.exit('usage: bg.py wrap <chain dir>')
