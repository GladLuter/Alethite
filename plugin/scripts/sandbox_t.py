"""t.py in the root of a sandbox: reads, finds, writes and tries out from inside the container, where the tester has no other tool.

python t.py read <file> [first [last]] | find <regex> <file or folder> | write <file> (the text on stdin) | scenarios [part of a name]
python t.py traces <n 1..200> <program> [args] | cut <n 1..50> <do.py> <check.py> | twice <n 1..50> <do.py> <check.py>

A scenario is scenarios/<area>_<name>.py: run from the root of the sandbox, exit 0 means the promise holds. A .js, .mjs or .cjs one is
run by node, when there is one.

traces runs the program n times with no console, as a background job has none, and tells what it starts, what it leaves alive, which
windows it opens and which files of repo/, tmp/ and home/ pile up (exit 1: something stayed alive or a window was seen; 2: it could not
start or failed every time). cut ends do.py with all it started at n points of its run, timed on its second whole run, and runs
check.py after each. twice runs two do.py at once, then check.py, n times over.
do.py and check.py are run from the root of the sandbox. No program gets more than 60 s. These three need Windows."""
import collections
import ctypes
import os
import re
import shutil
import subprocess
import sys
import tempfile
import time
from ctypes import wintypes

SUSPENDED, DETACHED, NO_WINDOW = 0x4, 0x8, 0x08000000
NOT_STARTED = (0xC0000135, 0xC0000142, 0xC000007B)  # a DLL is missing, does not load, or is of the wrong kind: the program never ran


def lines(path):
    with open(path, 'rb') as f:
        data = f.read()
    if b'\0' in data[:4096]:  # a binary file holds no lines, but silence would read as "looked, not there"
        print('binary, skipped: %s' % path.replace('\\', '/'), file=sys.stderr)
        return []
    return data.decode('utf-8', errors='replace').splitlines()


def files(top):
    if os.path.isfile(top):
        yield top
    for folder, dirs, names in os.walk(top):
        dirs[:] = sorted(d for d in dirs if not getattr(os.lstat(os.path.join(folder, d)), 'st_reparse_tag', 0)  # a link may lead round
                         and not os.path.isfile(os.path.join(folder, d, 'CACHEDIR.TAG')))  # a build's cache, such as cargo's target
        for name in sorted(names):
            yield os.path.join(folder, name)


def last(out, otherwise=''):
    """The last line a program left in its output file."""
    out.seek(max(out.seek(0, os.SEEK_END) - 4096, 0))
    said = out.read().decode('utf-8', errors='replace').strip().splitlines() or [otherwise]
    if said[-1].startswith('Node.js v'):  # node ends an uncaught error with its version, not with the error
        said = [line for line in said if re.match(r'\w*Error\b', line)] or said
    return said[-1][-300:]


def scenarios(part, root, seconds=60):
    """Runs those whose name holds `part`; 1 when one is broken."""
    folder = os.path.join(root, 'scenarios')
    names = sorted(n for n in os.listdir(folder) if n.endswith(('.py', '.js', '.mjs', '.cjs')) and part in os.path.splitext(n)[0]) if os.path.isdir(folder) else []
    if not names:
        print('no scenarios')
        return 0
    broken = skipped = 0
    node = shutil.which('node')
    for name in names:
        short = os.path.splitext(name)[0]
        program = sys.executable if name.endswith('.py') else node
        if not program:
            skipped += 1
            print('NOT RUN %s: no node here, ask for a sandbox with packages: node' % short, flush=True)
            continue
        with tempfile.TemporaryFile() as out:  # not a pipe: a process the scenario leaves behind would hold it open past the limit
            try:
                code = subprocess.run([program, os.path.join('scenarios', name)], cwd=root, stdin=subprocess.DEVNULL, stdout=out,
                                      stderr=subprocess.STDOUT, timeout=seconds).returncode
                why = last(out, 'exit %d' % code)
            except subprocess.TimeoutExpired:
                code, why = 1, 'over %d s' % seconds
        broken += code != 0
        print('BROKEN %s: %s' % (short, why) if code else 'ok %s' % short, flush=True)
    print('%d ok, %d broken' % (len(names) - skipped - broken, broken) + (', %d not run' % skipped if skipped else ''))
    return 1 if broken else 0


class _Port(ctypes.Structure):
    _fields_ = [('key', ctypes.c_void_p), ('port', wintypes.HANDLE)]


class _Pids(ctypes.Structure):
    _fields_ = [('assigned', wintypes.DWORD), ('listed', wintypes.DWORD), ('ids', ctypes.c_size_t * 1024)]


_WINDOW = getattr(ctypes, 'WINFUNCTYPE', ctypes.CFUNCTYPE)(wintypes.BOOL, wintypes.HWND, wintypes.LPARAM)


def _windows_api():
    """kernel32, user32, ntdll with the types set: a handle passed as a plain int is cut in half."""
    k, u, nt = ctypes.WinDLL('kernel32', use_last_error=True), ctypes.WinDLL('user32'), ctypes.WinDLL('ntdll')
    h, dword, p = wintypes.HANDLE, wintypes.DWORD, ctypes.c_void_p
    for f, result, args in ((k.CreateJobObjectW, h, [p, wintypes.LPCWSTR]),
                            (k.CreateIoCompletionPort, h, [h, h, ctypes.c_size_t, dword]),
                            (k.SetInformationJobObject, wintypes.BOOL, [h, ctypes.c_int, p, dword]),
                            (k.QueryInformationJobObject, wintypes.BOOL, [h, ctypes.c_int, p, dword, p]),
                            (k.AssignProcessToJobObject, wintypes.BOOL, [h, h]),
                            (k.TerminateJobObject, wintypes.BOOL, [h, wintypes.UINT]),
                            (k.GetQueuedCompletionStatus, wintypes.BOOL, [h, p, p, p, dword]),
                            (k.OpenProcess, h, [dword, wintypes.BOOL, dword]),
                            (k.QueryFullProcessImageNameW, wintypes.BOOL, [h, dword, wintypes.LPWSTR, p]),
                            (k.CloseHandle, wintypes.BOOL, [h]),
                            (u.EnumWindows, wintypes.BOOL, [_WINDOW, wintypes.LPARAM]),
                            (u.GetWindowThreadProcessId, dword, [wintypes.HWND, p]),
                            (u.IsWindowVisible, wintypes.BOOL, [wintypes.HWND]),
                            (u.GetClassNameW, ctypes.c_int, [wintypes.HWND, wintypes.LPWSTR, ctypes.c_int]),
                            (nt.NtResumeProcess, ctypes.c_long, [h])):
        f.restype, f.argtypes = result, args
    return k, u, nt


def desktop():
    """Whether windows can be seen from here: a service, such as a build server, has a window station of its own that shows none."""
    u, flags = ctypes.WinDLL('user32'), (wintypes.DWORD * 3)()  # USEROBJECTFLAGS: the third is dwFlags
    u.GetProcessWindowStation.restype = wintypes.HANDLE
    u.GetUserObjectInformationW.argtypes = [wintypes.HANDLE, ctypes.c_int, ctypes.c_void_p, wintypes.DWORD, ctypes.c_void_p]
    return bool(u.GetUserObjectInformationW(u.GetProcessWindowStation(), 1, flags, ctypes.sizeof(flags), None) and flags[2] & 1)


class Tree:
    """A program and all it starts, held in a job object whose completion port tells of every new process. Leaving ends them all."""

    def __init__(self, args, out, cwd=None, flags=NO_WINDOW, go=True):
        self.k, self.u, self.nt = _windows_api()
        self.names, self.process = {}, None
        self.port = self.k.CreateIoCompletionPort(wintypes.HANDLE(-1), None, 0, 1)
        self.job = self.k.CreateJobObjectW(None, None)
        link = _Port(None, self.port)
        if not self.k.SetInformationJobObject(self.job, 7, ctypes.byref(link), ctypes.sizeof(link)):
            raise ctypes.WinError(ctypes.get_last_error())
        # suspended until it is in the job: else a quick child is born outside it
        self.process = subprocess.Popen(args, cwd=cwd, stdin=subprocess.DEVNULL, stdout=out, stderr=subprocess.STDOUT, creationflags=flags | SUSPENDED)
        if not self.k.AssignProcessToJobObject(self.job, int(self.process._handle)):
            error = ctypes.WinError(ctypes.get_last_error())
            self.process.kill()
            raise error
        if go:
            self.go()

    def go(self):
        self.nt.NtResumeProcess(int(self.process._handle))

    def name(self, pid):
        if pid not in self.names:
            handle = self.k.OpenProcess(0x1000, False, pid)  # PROCESS_QUERY_LIMITED_INFORMATION
            path, size = ctypes.create_unicode_buffer(600), wintypes.DWORD(600)
            found = handle and self.k.QueryFullProcessImageNameW(handle, 0, path, ctypes.byref(size))
            if handle:
                self.k.CloseHandle(handle)
            self.names[pid] = os.path.basename(path.value) if found else '?'
        return self.names[pid]

    def look(self, seconds, windows=None):
        """Waits up to `seconds` for news of the job; adds (class, program) of its visible windows to `windows`."""
        message, key, pid = wintypes.DWORD(), ctypes.c_size_t(), ctypes.c_void_p()
        wait = int(seconds * 1000)
        while self.k.GetQueuedCompletionStatus(self.port, ctypes.byref(message), ctypes.byref(key), ctypes.byref(pid), wait):
            if message.value == 6:  # JOB_OBJECT_MSG_NEW_PROCESS
                self.name(pid.value)
            wait = 0
        if windows is None:
            return

        def each(window, _):
            owner = wintypes.DWORD()
            self.u.GetWindowThreadProcessId(window, ctypes.byref(owner))
            if owner.value in self.names and self.u.IsWindowVisible(window):
                kind = ctypes.create_unicode_buffer(256)
                self.u.GetClassNameW(window, kind, 256)
                windows.add((kind.value, self.names[owner.value]))
            return True
        self.u.EnumWindows(_WINDOW(each), 0)

    def wait(self, seconds, windows=None):
        """The exit code of the program, None when it still runs after `seconds`."""
        end = time.monotonic() + seconds
        while self.process.poll() is None and time.monotonic() < end:
            self.look(min(max(end - time.monotonic(), 0), 0.05), windows)
        return self.process.poll()

    def alive(self):
        pids = _Pids()
        if not self.k.QueryInformationJobObject(self.job, 3, ctypes.byref(pids), ctypes.sizeof(pids), None) and ctypes.get_last_error() != 234:
            raise ctypes.WinError(ctypes.get_last_error())  # an empty list would read as "nothing left"; 234: more than fit, those are told
        return list(pids.ids[:pids.listed])

    def end(self):
        self.k.TerminateJobObject(self.job, 1)
        limit = time.monotonic() + 5
        while self.alive() and time.monotonic() < limit:  # their files stay locked until they are gone
            time.sleep(0.01)
        if self.process:
            self.process.wait(5)

    def __enter__(self):
        return self

    def __exit__(self, *_):
        self.end()
        self.k.CloseHandle(self.job)
        self.k.CloseHandle(self.port)


def sizes(root):
    found = {}
    for top in ('repo', 'tmp', 'home'):
        if os.path.isdir(os.path.join(root, top)):
            for path in files(os.path.join(root, top)):
                try:
                    found[os.path.relpath(path, root).replace('\\', '/')] = os.lstat(path).st_size
                except OSError:  # gone since it was listed
                    pass
    return found


def traces(n, args, root, seconds=60):
    started, left, left_runs, windows, codes = (collections.Counter() for _ in range(5))
    shots = [sizes(root)]
    for _ in range(n):
        seen = set()
        with tempfile.TemporaryFile() as out, Tree(args, out, flags=DETACHED) as tree:
            code = tree.wait(seconds, seen)
            if code is not None:
                grace = time.monotonic() + 2
                while tree.alive() and time.monotonic() < grace:
                    tree.look(0.05, seen)
            stayed = collections.Counter(tree.name(pid) for pid in tree.alive())
            tree.look(0, seen)
            started.update(tree.names.values())
        left.update(stayed)
        left_runs.update(stayed.keys())
        windows.update(seen)
        codes[code] += 1
        shots.append(sizes(root))
    print('%d runs; started per run: %s' % (n, ', '.join('%s %g' % (name, round(count / n, 2)) for name, count in sorted(started.items()))))
    for code, runs in sorted(codes.items(), key=str):
        if code != 0:
            print('%s in %d of %d runs' % ('over %d s' % seconds if code is None else 'exit %d' % code, runs, n))
    for name, count in sorted(left.items()):
        print('STILL ALIVE %s: %d, in %d of %d runs' % (name, count, left_runs[name], n))
    for (kind, name), runs in sorted(windows.items()):
        print('WINDOW %s of %s, in %d of %d runs' % (kind, name, runs, n))
    if not desktop():
        print('NO DESKTOP here: windows were not looked at')
    added = sorted(set(shots[-1]) - set(shots[0]))
    if added:
        print('GROWS: %d files added: %s' % (len(added), ', '.join(added[:5])))
    for path in sorted(shots[-1]):
        each = [shot.get(path, 0) for shot in shots]
        if (n > 1 or path in shots[0]) and all(a < b for a, b in zip(each, each[1:])):
            print('GROWS: %s, %g bytes per run' % (path, round((each[-1] - each[0]) / n, 1)))
    if left or windows or codes[None]:
        return 1
    if any(codes[code] for code in NOT_STARTED):
        print('could not start, so nothing was looked at')
        return 2
    if not codes[0]:
        print('every run ended with an error, so what a good one leaves was not seen')
        return 2
    return 0


def script(path, root, seconds):
    """(exit code, None when over the limit; the last line said) of a Python script and all it starts."""
    with tempfile.TemporaryFile() as out:
        with Tree([sys.executable, path], out, cwd=root) as tree:
            code = tree.wait(seconds)
        return code, last(out)


def told(what, result, seconds):
    code, line = result
    how = '%s over %d s' % (what, seconds) if code is None else '%s exit %d' % (what, code)
    return how + (': ' + line if code != 0 and line else '')


def cut(n, do, check, root, seconds=60):
    for _ in range(2):  # the first run may build a cache: the second one is timed
        began = time.monotonic()
        whole = script(do, root, seconds)
        took = time.monotonic() - began
        for what, result in (('do', whole), ('check', script(check, root, seconds) if whole[0] == 0 else None)):
            if result and result[0] != 0:
                print('not cut, the whole run already fails: ' + told(what, result, seconds))
                return 2
    print('whole run: %.2f s' % took)
    cuts = failed = 0
    for i in range(1, n + 1):
        at = took * i / (n + 1)
        with tempfile.TemporaryFile() as out, Tree([sys.executable, do], out, cwd=root) as tree:
            code = tree.wait(at)
            # what it started and left running is still there to cut; a console host only lingers
            ended = code is not None and all(pid == tree.process.pid or tree.name(pid) == 'conhost.exe' for pid in tree.alive())
            said = last(out)
        if ended:
            failed += code != 0  # it broke by itself on what an earlier cut left
            print('at %.2f s: do.py had already ended, not cut' % at + ('' if code == 0 else ': ' + told('do', (code, said), seconds)), flush=True)
            continue
        cuts += 1
        result = script(check, root, seconds)
        failed += result[0] != 0
        print('cut at %.2f s: %s' % (at, told('check', result, seconds)), flush=True)
    print('%d cuts, %d failed' % (cuts, failed))
    if not cuts and not failed:
        print('nothing was cut: do.py ended before every point')
    return 1 if failed else 0 if cuts else 2


def twice(n, do, check, root, seconds=60):
    failed = 0
    for i in range(1, n + 1):
        with tempfile.TemporaryFile() as out1, tempfile.TemporaryFile() as out2:
            with Tree([sys.executable, do], out1, cwd=root, go=False) as one, Tree([sys.executable, do], out2, cwd=root, go=False) as two:
                one.go()  # both stand ready: started one after the other, a quick do.py would have ended before the second came
                two.go()
                end = time.monotonic() + seconds
                codes = [tree.wait(max(end - time.monotonic(), 0)) for tree in (one, two)]
            said = [told('do', (code, last(out)), seconds) for code, out in zip(codes, (out1, out2))]
        result = script(check, root, seconds)
        bad = codes != [0, 0] or result[0] != 0
        failed += bad
        print('round %d: %s' % (i, '; '.join(said + [told('check', result, seconds)]) if bad else 'ok'), flush=True)
    print('%d rounds, %d failed' % (n, failed))
    return 1 if failed else 0


def main(args):
    if not args:
        sys.exit(__doc__)
    cmd, rest = args[0], args[1:]
    root = os.path.dirname(os.path.abspath(__file__))
    if cmd == 'read':
        all_ = lines(rest[0])
        first = int(rest[1]) if len(rest) > 1 else 1
        last = int(rest[2]) if len(rest) > 2 else len(all_)
        for n in range(max(first, 1), min(last, len(all_)) + 1):
            print('%d: %s' % (n, all_[n - 1]))
    elif cmd == 'find':
        pattern = re.compile(rest[0])
        where = rest[1] if len(rest) > 1 else '.'
        if not os.path.exists(where):
            sys.exit('no such file or folder: %s' % where)
        for path in files(where):
            try:
                for n, line in enumerate(lines(path), 1):
                    if pattern.search(line):
                        print('%s:%d: %s' % (path.replace('\\', '/'), n, line))
            except OSError as e:
                print('%s: %s' % (path, e), file=sys.stderr)
    elif cmd == 'write':
        os.makedirs(os.path.dirname(os.path.abspath(rest[0])), exist_ok=True)
        with open(rest[0], 'wb') as f:
            f.write(sys.stdin.buffer.read())
    elif cmd == 'scenarios':
        sys.exit(scenarios(rest[0] if rest else '', root))
    elif cmd in ('traces', 'cut', 'twice'):
        most = 200 if cmd == 'traces' else 50
        n = int(rest[0]) if rest and rest[0].isdigit() else 0
        if not 1 <= n <= most or (len(rest) < 2 if cmd == 'traces' else len(rest) != 3):
            print(__doc__, file=sys.stderr)
            sys.exit(2)  # 1 means "found something"
        try:
            sys.exit(traces(n, rest[1:], root) if cmd == 'traces' else (cut if cmd == 'cut' else twice)(n, rest[1], rest[2], root))
        except OSError as e:
            print('cannot run: %s' % e, file=sys.stderr)
            sys.exit(2)
    else:
        sys.exit(__doc__)


if __name__ == '__main__':
    main(sys.argv[1:])
