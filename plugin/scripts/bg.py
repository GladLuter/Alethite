"""Long background runs: a detached wrapper runs a chain of jobs from queue.json, keeps a lock while alive (Windows only)."""
import contextlib
import datetime
import json
import msvcrt
import os
import re
import shutil
import signal
import subprocess
import sys
import tempfile
import time

import crypto
import texts

DAYS = 7  # a run folder older than this is deleted by the next start
LOCK = 'alive.lock'
# Win32_Process.Create starts the process under WmiPrvSE, outside the Claude app's job object: an app update kills every process
# in that job (lost runs 2026-11-20, 2026-12-08), and the job forbids CREATE_BREAKAWAY_FROM_JOB (access denied)
_WMI = ('$si = New-CimInstance -ClassName Win32_ProcessStartup -ClientOnly -Property @{ ShowWindow = [uint16]0; CreateFlags = [uint32]$env:BG_FLAGS }; '
        '$r = Invoke-CimMethod -ClassName Win32_Process -MethodName Create -Arguments @{ CommandLine = $env:BG_CMD; CurrentDirectory = $env:BG_CWD; ProcessStartupInformation = $si }; '
        '"$($r.ReturnValue) $($r.ProcessId)"')


def _now():
    return datetime.datetime.now(datetime.timezone.utc).isoformat()


def spawn_detached(argv, cwd=None):
    """No console window, no parent pipes (with them `$.process.run` waits for the child), outside the app's job object (_WMI)."""
    # shortcut: the child gets the owner's default environment, not this process's (the app's own variables are gone); pass them in Win32_ProcessStartup.EnvironmentVariables if a job needs one
    flags = subprocess.DETACHED_PROCESS | subprocess.CREATE_NEW_PROCESS_GROUP
    ps = os.path.join(os.environ.get('SystemRoot', r'C:\Windows'), 'System32', 'WindowsPowerShell', 'v1.0', 'powershell.exe')
    env = dict(os.environ, BG_CMD=subprocess.list2cmdline(argv), BG_CWD=cwd or os.getcwd(), BG_FLAGS=str(flags))
    r = subprocess.run([ps, '-NoProfile', '-NonInteractive', '-Command', _WMI], env=env, stdin=subprocess.DEVNULL, capture_output=True,
                       text=True, errors='replace', creationflags=subprocess.CREATE_NO_WINDOW, timeout=20)  # the mod gives bg-start 60 s, 15 of them for the lock
    code, _, pid = r.stdout.strip().partition(' ')
    if r.returncode or code != '0' or not pid.isdigit():
        raise OSError('Win32_Process.Create failed: %s %s' % (r.stdout.strip(), r.stderr.strip()))
    return int(pid)


def alive(dir):
    """True while the wrapper holds the lock: we cannot take it ourselves."""
    try:
        fd = os.open(os.path.join(dir, LOCK), os.O_RDWR)
    except OSError:
        return False
    try:
        msvcrt.locking(fd, msvcrt.LK_NBLCK, 1)
        msvcrt.locking(fd, msvcrt.LK_UNLCK, 1)  # as _qlock: a starting wrapper need not wait for the OS to free it
    except OSError:
        return True
    finally:
        os.close(fd)
    return False


@contextlib.contextmanager
def _qlock(chain):
    """queue.lock around every read-modify-write of queue.json; waits 60 s for it."""
    fd = os.open(os.path.join(chain, 'queue.lock'), os.O_RDWR | os.O_CREAT)
    try:
        end = None
        while True:  # not LK_LOCK: that one looks again only once a second, and a new wrapper waits here for its first job
            try:
                msvcrt.locking(fd, msvcrt.LK_NBLCK, 1)
                break
            except OSError:
                end = end or time.monotonic() + 60
                if time.monotonic() > end:
                    raise
                time.sleep(0.02)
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
    # on disk before the replace: a power cut leaves the old queue or the new one
    crypto.atomic_write(os.path.join(chain, 'queue.json'), json.dumps(q, ensure_ascii=False).encode('utf-8'))


def _waiting(q):
    return [j for j in q['jobs'] if j['state'] == 'waiting']


def _busy(d):
    try:
        return any(j['state'] in ('waiting', 'running') for j in _read(d)['jobs'])
    except (OSError, ValueError, KeyError):
        return False


def ours(d):
    """A run folder that start() of any version made: its name, and in it queue.json, a job's log or nothing. The index may lie in a folder of
    the owner that has a `bg` of his own."""
    if not (re.search(r'-\d{8}-\d{6}(-\w+)?$', os.path.basename(d)) and os.path.isdir(d)):
        return False
    names = os.listdir(d)
    return not names or 'queue.json' in names or any(n.isdigit() and os.path.isfile(os.path.join(d, n, 'log.txt')) for n in names)


def _prune(base):
    root = os.path.join(base, 'bg')
    if not os.path.isdir(root):
        return
    old = time.time() - DAYS * 86400
    for n in os.listdir(root):
        d = os.path.join(root, n)
        try:
            if ours(d) and os.path.getmtime(d) < old and not alive(d) and not _busy(d):
                shutil.rmtree(d, ignore_errors=True)
        except OSError:  # another start pruned it just now
            continue


def _launch(chain):
    """Start the wrapper and wait until it holds the lock (or has already run everything)."""
    try:
        pid = spawn_detached([sys.executable, os.path.abspath(__file__), 'wrap', chain])
    except (OSError, subprocess.SubprocessError) as e:  # as RuntimeError, so start() takes the job back
        raise RuntimeError('%s (%s)' % (texts.t('bg_not_started', dir=chain), e)) from e
    end = time.monotonic() + 15  # the wrapper takes its lock a moment after the start: wait, so alive() is True when we return
    while not alive(chain) and _waiting(_read(chain)):
        if time.monotonic() > end:
            with contextlib.suppress(OSError):  # the first job starts only after the lock, so a wrapper that never held it ran nothing
                os.kill(pid, signal.SIGTERM)
            raise RuntimeError(texts.t('bg_not_started', dir=chain))
        time.sleep(0.02)
    return pid


def _resume(chain, q, auto):
    """Under queue.lock. Returns (result, pid of the new wrapper or None)."""
    r = {'resumed': False, 'alive': alive(chain), 'stopped': False}
    if r['alive']:
        return r, None
    lost = [j for j in q['jobs'] if j['state'] == 'running']
    for j in lost:
        j['state'], j['ended'] = 'lost', _now()
    if not _waiting(q):
        q['closed'] = True
    elif auto and q['auto_restarted']:
        r['stopped'] = True
    else:
        q['auto_restarted'] = auto
        r['resumed'] = True
    if lost or not r['stopped']:  # a stopped queue does not change: its rev is what the owner's numbers are checked by
        _write(chain, q)
    return r, _launch(chain) if r['resumed'] else None


def resume(chain, auto):
    with _qlock(chain):
        return _resume(chain, _read(chain), auto)[0]


def start(base, session, name, command, cwd, status_file, if_cold, report='end', expected_minutes=None, chain=None):
    bad_minutes = expected_minutes is not None and (isinstance(expected_minutes, bool) or not isinstance(expected_minutes, (int, float)) or not 0 < expected_minutes < float('inf'))
    command = command.strip()
    for bad, key in ((cwd[:2].replace('/', '\\') == '\\\\', 'bg_unc'), ('\n' in command or '\r' in command, 'bg_one_line'),
                     (not os.path.isdir(cwd), 'bg_bad_cwd'), (if_cold not in ('show', 'new_worker'), 'bg_bad_if_cold'),
                     (not name.strip() or not command, 'bg_empty'),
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
            try:
                q = _read(chain)
            except ValueError:  # a queue.json cut by a power loss: that chain is over, the run starts a chain of its own
                q = {'closed': True}
            if not q['closed']:  # the wrapper sets closed under this same lock: a job is either seen by it or goes to a new chain
                j = add(q, chain)
                _write(chain, q)
                try:
                    pid = None if q['auto_restarted'] and not alive(chain) else _resume(chain, q, False)[1]  # a stopped queue waits for the owner (the play button, /al-bg resume); a dead wrapper otherwise restarts
                except RuntimeError:  # the launch failed: take the job back, or a retry would run it twice
                    q['jobs'] = [x for x in q['jobs'] if x['id'] != j['id']]
                    _write(chain, q)
                    shutil.rmtree(j['dir'], ignore_errors=True)
                    raise
                stopped = bool(q['auto_restarted']) and pid is None and not alive(chain)
                return {'queued': True, 'stopped': stopped, 'position': len(_waiting(q)), 'chain': chain, 'job': j['id'], 'log': j['log'], 'pid': pid}
    _prune(base)
    now = datetime.datetime.now(datetime.timezone.utc)
    os.makedirs(os.path.join(base, 'bg'), exist_ok=True)
    d = tempfile.mkdtemp(prefix='%s-%s-' % (session, now.strftime('%Y%m%d-%H%M%S')), dir=os.path.join(base, 'bg'))
    q = {'rev': 0, 'closed': False, 'auto_restarted': False, 'jobs': []}
    j = add(q, d)
    _write(d, q)
    try:
        with _qlock(d):  # a wrapper that did start takes no job until we know it did
            try:
                pid = _launch(d)
            except RuntimeError:  # nobody knows this folder: it may be running after all, so nothing is left for it to run
                q['jobs'] = []
                _write(d, q)
                raise
    except RuntimeError:
        shutil.rmtree(d, ignore_errors=True)
        raise
    for _ in range(100):  # the wrapper takes its job now the queue is free: wait, so that a run added next is told its true place
        if not alive(d) or _read(d)['jobs'][0]['state'] != 'waiting':
            break
        time.sleep(0.02)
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


def _env():
    """The wrapper's environment for a command, with cmd.exe told not to look for a bare program name in the run's folder before PATH:
    a coder agent may write `git.cmd` or `npm.cmd` into a project folder, and an approved `git pull` there must not run it. Any spelling of
    the name already set goes, since a block with the name twice is ambiguous."""
    env = {k: v for k, v in os.environ.items() if k.upper() != 'NODEFAULTCURRENTDIRECTORYINEXEPATH'}
    env['NoDefaultCurrentDirectoryInExePath'] = '1'
    return env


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
                    code = subprocess.run(j['command'], shell=True, cwd=j['cwd'], env=_env(), stdin=subprocess.DEVNULL, stdout=log,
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
