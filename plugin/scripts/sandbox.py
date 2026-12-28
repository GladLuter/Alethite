"""A sandbox for each project: a copy of its files and of this Python, in which the engine runs programs inside a Windows AppContainer
(engine/src/sandbox.rs). It lies in <sandboxDir of the settings, else <mod folder>-sandbox>/<folder name>-<12 hex of the project's path>:
`scenarios` and `tools/python` stay, `repo`, `tmp` and `home` are made anew by each `new`, from the project as it is then. Its record
(the same name .json) lies beside it, out of the container's reach."""
import concurrent.futures
import contextlib
import ctypes
import errno
import glob
import hashlib
import io
import json
import msvcrt
import os
import re
import shutil
import site
import stat
import subprocess
import sys
import sysconfig
import tarfile
import time

import agents
import bg
import crypto
import handoff
import memdb
from texts import t

IDLE = 15 * 60  # seconds a run keeps its sandbox after its last command; longer than the longest command (600 s), so a running one counts
# `running` of a record: the tokens of its commands; each holds <pid>.<token>.lock, which Windows frees however its process ends
DAY = 86400
MONTH = 30 * DAY
MAX_REMOVED = 2  # old sandboxes removed by one `new`: each takes an engine call and seconds of deleting
MAX_PROJECT = 500 * 1024 * 1024
PLACES = 'sandbox-places.json'  # in the mod's folder: the earlier `sandboxDir`s
KEY = 'alethite-key.json'  # in tools/<kind>: what it was built from, swapped together with it
KINDS = ('node', 'php', 'rust')  # names `packages` takes beside Python's, in the order of PATH
TOOLS = ('python', *KINDS, 'crates')  # the folders of tools/
CRATES_IO = ('registry+https://github.com/rust-lang/crates.io-index', 'sparse+https://index.crates.io/')
MAX_TOOL = 1024 * 1024 * 1024
MAX_IGNORED = 500 * 1024 * 1024
MAX_IGNORED_FILES = 50_000
MIN_NODE = 10 * 1024 * 1024  # a smaller node.exe is a shim of a version manager
WRITE = ('repo', 'tmp', 'home', 'scenarios', 'old')  # what the container may write; the rest it only reads
ID = r'(?:[\w-]{1,40}-)?[0-9a-f]{12}'  # the folder name of the project, for the owner to read, and the hash of its path
COPY = '(%s)-([0-9a-f]{6})' % ID
# mkdir(0o700), as tempfile calls it, gives the folder an ACL of the user alone on Windows (Python 3.12.4 and later): not the container
SITECUSTOMIZE = '''import os

_mkdir = os.mkdir


def mkdir(path, mode=0o777, *, dir_fd=None):
    _mkdir(path, 0o777 if mode == 0o700 else mode, dir_fd=dir_fd)


os.mkdir = mkdir
'''
_now = time.time


class _No(Exception):
    """A refusal in words for the owner and the model."""


class _Others(_No):
    """Others have access to a sandbox folder, or can turn it elsewhere: the mod tells the owner too."""


def _default_dir(home):
    return os.path.normpath(home) + '-sandbox'


def _configured(home):
    """The `sandboxDir` of the mod's settings file, '' when it is empty, absent or the file cannot be read."""
    with contextlib.suppress(Exception):
        d = crypto._read(os.path.join(home, 'settings.json')).get('sandboxDir')
        if isinstance(d, str):
            return d.strip().strip('"')  # "Copy as path" puts quotes around it
    return ''


def base_dir(home):
    d = _configured(home)
    return os.path.normpath(d) if d else _default_dir(home)


def _check_dir(path, home):
    """Refuses a `sandboxDir` that is no place for copies of projects."""
    def no(why):
        raise _No(t('sandbox_dir_bad', path=path, why=t(why)))
    if not re.match(r'[A-Za-z]:[\\/]', path):
        no('sandbox_dir_local')
    kind = ctypes.windll.kernel32.GetDriveTypeW(path[:2] + '\\')
    if kind == 4:  # DRIVE_REMOTE
        no('sandbox_dir_local')
    if kind < 2 or not os.path.isdir(path[:2] + '\\'):
        no('sandbox_dir_away')
    real = os.path.realpath(path)
    folder = real
    while True:
        if os.path.exists(os.path.join(folder, '.git')):
            no('sandbox_dir_git')
        parent = os.path.dirname(folder)
        if parent == folder:
            break
        folder = parent
    claude = os.path.join(os.path.expanduser('~'), '.claude')
    if any(_within(real, f) for f in [claude, *_private(home)]) and not _within(real, _default_dir(home)):
        no('sandbox_dir_claude')
    drives = filter(None, (os.environ.get(n) for n in ('OneDrive', 'OneDriveConsumer', 'OneDriveCommercial')))
    if any(_within(real, f) for f in drives) or any(p.lower().startswith('onedrive') for p in real.split(os.sep)):
        no('sandbox_dir_onedrive')


def _system(program):
    return os.path.join(os.environ.get('SystemRoot', r'C:\Windows'), 'System32', program)


def _hidden():
    return {'capture_output': True, 'creationflags': getattr(subprocess, 'CREATE_NO_WINDOW', 0), 'timeout': 60}


def _user_sid():
    who = subprocess.run([_system('whoami.exe'), '/user', '/fo', 'csv', '/nh'], **_hidden())
    sid = re.search(rb'S-1-[0-9-]+', who.stdout)
    if not sid:
        raise _No(t('sandbox_failed', e='whoami: no SID'))
    return sid.group().decode()


def _grants(user):
    """The arguments of icacls that leave the folder to the owner, SYSTEM and Administrators alone."""
    return ['/inheritance:r', '/grant:r', *('*%s:(OI)(CI)F' % s for s in (user, 'S-1-5-18', 'S-1-5-32-544'))]


def _lock_down(folder):
    """The folder for the owner, SYSTEM and Administrators alone, nothing inherited: a folder on C: lets every user change what is in it."""
    grants = _grants(_user_sid())
    for args in (['/reset'], grants):  # the first takes away the rights given to the folder itself, the second the inherited ones
        done = subprocess.run([_system('icacls.exe'), folder, *args], **_hidden())
        if done.returncode:
            raise _No(t('sandbox_failed', e='icacls: exit %d' % done.returncode))


def _no_link(base):
    """The place of the sandboxes is a folder itself: a link or junction could be turned elsewhere."""
    if os.path.lexists(base) and _is_link(os.lstat(base)):
        raise _Others(t('sandbox_dir_bad', path=base, why=t('sandbox_dir_link')))


def _repair(path, root, owner):
    """The PowerShell lines that close `path` again. `root` is the sandbox of the project: what is inside it takes its rights from it
    (a list of its own would shut the container out), so there /reset alone."""
    quoted = "'%s'" % re.sub('([\'\u2018\u2019\u201a\u201b])', r'\1\1', _long(path) if len(path) >= 248 else path)  # PowerShell's quotes
    user = _user_sid()
    lines = [['/setowner', "'*%s'" % user]] if owner else []
    lines.append(['/reset'])
    if not (root and os.path.normcase(path).startswith(os.path.normcase(os.path.join(root, '')))):
        lines.append(["'%s'" % a if a.startswith('*') else a for a in _grants(user)])
    return '\n'.join(' '.join(['icacls', quoted, *args]) for args in lines)


def _checked(answer, root=None):
    """The engine's answer, or the refusal for rights that let others in."""
    rights = answer.get('rights')
    if not rights:
        return answer
    tools = os.path.join(root, 'tools') if root else None
    # the owner's lines may take the container's right from the kept Python, and others may have changed it: built anew. Not through a
    # junction in place of tools: what it points at is not ours
    if tools and not (os.path.lexists(tools) and _is_link(os.lstat(tools))):
        for name in ('python', *KINDS):
            with contextlib.suppress(OSError):
                os.remove(os.path.join(tools, name, KEY))
        with contextlib.suppress(OSError):
            _delete(os.path.join(tools, 'crates'))
    path = rights['path']
    raise _Others(t('sandbox_rights', path=path, who=', '.join(rights['who']), lines=_repair(path, root, rights.get('owner'))))


def _old_engine(answer):
    return str(answer.get('error', '')).startswith('unknown command')


def check(home, plugin_dir):
    """Before the tester agent is started: whether the place of the sandboxes is closed to others. Changes nothing."""
    return _refusals(lambda: _check(home, plugin_dir))


def _check(home, plugin_dir):
    base = base_dir(home)
    _no_link(base)
    # no place or an empty one is closed by `new`; with no engine, or one of an earlier release, `new` refuses and says so
    if os.path.lexists(base) and os.listdir(base) and agents._spawn_cmd(plugin_dir, home):
        # the engine takes a sandbox: one that is not there has the place alone looked at
        answer = _checked(_engine(plugin_dir, home, 'sandbox-rights', {'work': os.path.join(base, '0' * 12)}))
        if not answer.get('ok') and not _old_engine(answer):
            raise _No(t('sandbox_failed', e=answer.get('error')))
    return {'ok': True}


def _places(home):
    """Every folder sandboxes were made in: today's first, then the one beside the mod's folder and the earlier `sandboxDir`s."""
    seen = []
    with contextlib.suppress(Exception), open(os.path.join(home, PLACES), encoding='utf-8') as f:
        seen = [p for p in json.load(f) if isinstance(p, str)]
    return list({os.path.normcase(p): p for p in [base_dir(home), _default_dir(home), *seen]}.values())


def _take_scenarios(old, pid, root):
    """Moves the project's scenarios from the sandbox of an earlier place: copy, then delete. Links stay where they are."""
    source = os.path.join(old, pid, 'scenarios')
    record = _record(old, pid)
    if not _our_record(record) or not _kept(os.path.join(old, pid)) or _running(old, pid, record):
        return
    folders = ['']
    while folders:
        sub_ = folders.pop()
        for name in os.listdir(_long(os.path.join(source, sub_))):
            rel = os.path.join(sub_, name)
            path, target = _long(os.path.join(source, rel)), _long(os.path.join(root, 'scenarios', rel))
            st = os.lstat(path)
            if _is_link(st):
                continue
            if stat.S_ISDIR(st.st_mode):
                folders.append(rel)
            elif not os.path.lexists(target):
                os.makedirs(os.path.dirname(target), exist_ok=True)
                shutil.copyfile(path, target)
                _delete(path)


# ---- files

def _is_link(st):
    """A symlink or junction. Other reparse points (a cloud file) are files like any."""
    return stat.S_ISLNK(st.st_mode) or bool(getattr(st, 'st_reparse_tag', 0) & 0x20000000)


def _long(path):
    """The \\\\?\\ form of a path: names of 260 characters and more, and the ones a program made, are reached only so."""
    path = os.path.abspath(path)
    if path.startswith('\\\\?\\'):
        return path
    return '\\\\?\\UNC\\' + path[2:] if path.startswith('\\\\') else '\\\\?\\' + path


def _delete(path):
    """Removes a file or tree; a link or junction goes itself and what it points at stays. Read-only files go too. With a list, not
    by recursion: a program can nest more folders than Python can call."""
    todo = [(_long(path), False)]
    while todo:
        p, emptied = todo.pop()
        try:
            attributes = os.lstat(p).st_file_attributes
        except FileNotFoundError:
            continue
        link, folder = attributes & 0x400, attributes & 0x10
        if folder and not link and not emptied:
            with os.scandir(p) as it:
                inside = [(e.path, False) for e in it]
            todo.append((p, True))
            todo.extend(inside)
            continue
        remove = os.rmdir if folder else os.remove
        try:
            remove(p)
        except PermissionError:  # read-only: cleared on `p` itself, never on what a link points at (chmod may reach it)
            ctypes.windll.kernel32.SetFileAttributesW(p, 0x80)  # FILE_ATTRIBUTE_NORMAL
            remove(p)


def _size(path):
    return sum(size for _, size in _walk(path))


# ---- the project

def _git(root, *args):
    p = handoff._run(root, '-c', 'core.longpaths=true', *args)
    if isinstance(p, str):
        raise _No(t('sandbox_no_git', e=p))
    if p.returncode:
        raise _No(t('sandbox_no_git', e=(p.stderr.decode('utf-8', errors='replace').strip().splitlines() or ['exit %d' % p.returncode])[0]))
    return p.stdout


def _top(project):
    """The top folder of the repository around `project`: one sandbox for it, whichever subfolder asks."""
    if not isinstance(project, str) or not os.path.isdir(project):
        raise _No(t('sandbox_no_git', e=project))
    return os.path.realpath(_git(project, 'rev-parse', '--show-toplevel').decode('utf-8').strip())


def _plain(top, name, seen):
    """The stat of the file `name` of the project, or None: it is gone, not a file, or reached through a link or junction."""
    path, st = _long(top), None
    for part in name.split('/'):
        path = os.path.join(path, part)
        st = seen.get(path)
        if st is None:
            try:
                st = seen[path] = os.lstat(path)
            except OSError:
                return None
        if _is_link(st):
            return None
    return st if stat.S_ISREG(st.st_mode) else None


def _link_on(top, name, seen):
    """The first part of `name` that `_plain` found to be a link or junction, as a path of the project, or None."""
    path, parts = _long(top), name.split('/')
    for i, part in enumerate(parts):
        path = os.path.join(path, part)
        if path in seen and _is_link(seen[path]):
            return '/'.join(parts[:i + 1])


def _private(home):
    """The folders of the mod's own data, which no copy holds: its home (settings and index) and the index folder when it is another."""
    folders = [home, crypto.HOME_DIR]
    with contextlib.suppress(Exception):  # no settings file or a broken one names no folder
        d = crypto._read(os.path.join(home, 'settings.json')).get('indexDir')
        if isinstance(d, str) and d.strip():
            folders.append(d)
    return folders


def _within(path, folder):
    return os.path.normcase(os.path.join(os.path.realpath(path), '')).startswith(os.path.normcase(os.path.join(os.path.realpath(folder), '')))


def _inside(top, folders):
    """Those of `folders` that lie in the project (a home folder that is a repository), as its paths."""
    return [os.path.relpath(os.path.realpath(f), top).replace('\\', '/') for f in folders if _within(f, top) and not _within(top, f)]


def _outside(top, away):
    """The pathspec that leaves `away` out."""
    found = _inside(top, away)
    return ['--', '.', *(':(exclude,literal,icase)' + f for f in found)] if found else []


def _files(top, away):
    """([(name, size)] of the working tree without the ignored files, the names of the submodules and nested repositories left out,
    the links and junctions that are not followed)."""
    # shortcut: a submodule and a nested repository are listed as a folder and only named; list them by their own git when one is tested
    out = _git(top, 'ls-files', '-co', '--exclude-standard', '-z', *_outside(top, away))
    seen, files, left, links = {}, [], [], {}
    names = dict.fromkeys(filter(None, out.decode('utf-8', errors='surrogateescape').split('\0')))
    folders = {n[:i] for n in names for i, c in enumerate(n) if c == '/'}  # a tracked file that is a folder now lists what is in it
    for name in names:
        st = _plain(top, name.rstrip('/'), seen)
        if st:
            files.append((name, st.st_size))
            continue
        link = _link_on(top, name.rstrip('/'), seen)
        if link:
            links[link] = None
            continue
        folder = seen.get(os.path.join(_long(top), *name.rstrip('/').split('/')))
        if folder and stat.S_ISDIR(folder.st_mode) and name not in folders:
            left.append(name.rstrip('/'))
    return files, left, list(links)


def _state(top, away):
    """'<commit>', or '<commit>+<hash>' of the files that differ from it: the same code gives the same word, staged or not."""
    # shortcut: after `git rm --cached`, or a staged change undone in the working tree, the same code gives another word: it only costs
    # one recheck, comparing each file with its blob in HEAD is not worth it. So do a file with a git filter (as LFS has) whose time
    # changed (until the owner's `git status`) and a commit of the tested changes.
    head = handoff._run(top, 'rev-parse', '--short=12', 'HEAD')
    if isinstance(head, str):
        raise _No(t('sandbox_no_git', e=head))
    commit = head.stdout.decode('ascii').strip() if head.returncode == 0 else 'no-commit'
    off, why = handoff._filters_off(top)
    if why is not None:
        raise _No(t('sandbox_no_git', e=why))
    out = _git(top, *off, 'status', '--porcelain', '-z', '--no-renames', '-uall', '--ignore-submodules=all', *_outside(top, away))
    if not out:
        return commit
    h, seen = hashlib.sha256(), {}
    for name in sorted(e[3:] for e in out.split(b'\0') if e):
        h.update(name + b'\0')
        text = name.decode('utf-8', errors='surrogateescape')
        if _plain(top, text, seen):
            one = hashlib.sha256()
            try:
                with open(_long(os.path.join(top, text)), 'rb') as f:
                    for chunk in iter(lambda: f.read(1 << 20), b''):
                        one.update(chunk)
            except OSError:  # held by another program: `new` names it when it cannot be copied
                one.update(b'unreadable')
            h.update(one.digest())
    return '%s+%s' % (commit, h.hexdigest()[:8])


def _digest(repo):
    """One word for the files of `repo` by name, size and time; __pycache__ and cargo's target (CACHEDIR.TAG) are a run's own."""
    h, folders = hashlib.sha256(), [_long(repo)]
    while folders:
        folder = folders.pop()
        for name in sorted(os.listdir(folder)):
            path = os.path.join(folder, name)
            st = os.lstat(path)
            if stat.S_ISDIR(st.st_mode) and not _is_link(st):
                if name != '__pycache__' and not os.path.isfile(os.path.join(path, 'CACHEDIR.TAG')):
                    folders.append(path)
            else:
                h.update(('%s\0%d\0%d\0' % (path, st.st_size, st.st_mtime_ns)).encode('utf-8', errors='surrogatepass'))
    return h.hexdigest()[:16]


# ---- its own Python

def _site_dirs():
    return list(dict.fromkeys([sysconfig.get_paths()['purelib'], os.path.join(sys.base_prefix, 'Lib', 'site-packages'), site.getusersitepackages()]))


def _copy_compiled(source, target):
    """With the time of the source: the .pyc copied beside it stays good. Without them every import inside compiles again."""
    shutil.copyfile(source, target)
    st = os.stat(source)
    os.utime(target, ns=(st.st_atime_ns, st.st_mtime_ns))


def _found(package):
    """The folders and files of site-packages that are `package`, from one place only: two installed versions must not mix."""
    prefix = package.lower().replace('-', '_')
    for folder in filter(os.path.isdir, _site_dirs()):
        with os.scandir(folder) as it:
            found = []
            for e in it:
                name = e.name.lower().replace('-', '_')
                if (name.startswith(prefix) if e.is_dir() else  # a package of one file: six.py, or a compiled one
                        name.split('.')[0] == prefix and name.endswith(('.py', '.pyd'))):
                    found.append(e)
        if found:
            return found
    return []


def _copy_python(dest, packages):
    """The interpreter and the standard library of this Python, and of site-packages only the folders whose names start with a package."""
    with concurrent.futures.ThreadPoolExecutor(8) as pool:  # a virus scanner reads every new file: one at a time takes twice as long
        copies = []
        _copy_trees(dest, packages, lambda source, target: copies.append(pool.submit(_copy_compiled, source, target)))
        for c in copies:
            c.result()


def _copy_trees(dest, packages, copy):
    tag = '.%s.pyc' % sys.implementation.cache_tag  # this version's, not optimized

    def tree(source, target, left=()):
        def ignore(folder, names):
            if os.path.basename(folder) == '__pycache__':
                return [n for n in names if not n.endswith(tag)]
            return [n for n in names if n.lower() in left]
        shutil.copytree(source, target, ignore=ignore, copy_function=copy)

    os.makedirs(dest)
    with os.scandir(sys.base_prefix) as it:
        for e in it:
            if e.is_file() and e.name.lower().endswith(('.exe', '.dll')):
                shutil.copyfile(e.path, os.path.join(dest, e.name))
    tree(os.path.join(sys.base_prefix, 'DLLs'), os.path.join(dest, 'DLLs'))
    tree(os.path.join(sys.base_prefix, 'Lib'), os.path.join(dest, 'Lib'), {'site-packages', 'test', 'idlelib', 'tkinter', 'ensurepip'})
    packed = os.path.join(dest, 'Lib', 'site-packages')
    os.makedirs(packed)
    for package in packages:
        found = _found(package)
        if not found:
            raise _No(t('sandbox_no_package', name=package))
        if all(e.name.lower().endswith(('.dist-info', '.libs')) for e in found):  # pip's name, not the one the code is imported by
            raise _No(t('sandbox_import_name', name=package))
        for e in found:
            if not os.path.exists(os.path.join(packed, e.name)):  # two packages may share a folder
                (tree if e.is_dir() else copy)(e.path, os.path.join(packed, e.name))
    with open(os.path.join(packed, 'sitecustomize.py'), 'w', encoding='ascii') as f:
        f.write(SITECUSTOMIZE)


def _built_for(target):
    try:
        with open(os.path.join(target, KEY), encoding='utf-8') as f:
            return json.load(f)
    except (OSError, ValueError):
        return None


def _python(root, packages):
    """tools/python for these packages; a note or None."""
    key = [sys.version, sorted({p.lower() for p in packages}),  # the dist-info names hold the versions
           sorted({e.name for p in packages for e in _found(p) if e.name.endswith('.dist-info')})]
    return _swap(os.path.join(root, 'tools', 'python'), key, 'python.exe', lambda new: _copy_python(new, packages), 'Python')


def _swap(target, key, exe, copy, name):
    """`target` kept when it holds `exe` and was built for `key`, else built beside by `copy` and put in the place of the old whole;
    a note or None."""
    new, old = target + '.new', target + '.old'
    if os.path.isdir(old) and not os.path.exists(target):  # a run killed between the two renames: the only good one
        os.rename(old, target)
    if _built_for(target) == key and os.path.isfile(os.path.join(target, exe)):
        return None
    _delete(new)
    _delete(old)
    try:
        copy(new)
        with open(os.path.join(new, KEY), 'w', encoding='utf-8') as f:
            json.dump(key, f)
        if os.path.isdir(target):
            os.rename(target, old)
        os.rename(new, target)
    except (OSError, _No) as e:
        if os.path.isdir(old) and not os.path.exists(target):
            os.rename(old, target)
        _delete(new)
        if not os.path.isfile(os.path.join(target, exe)):
            raise
        return t('sandbox_kept', name=name, e=e)
    with contextlib.suppress(OSError):  # the new one is in place: the next build removes what stays
        _delete(old)
    return None


# ---- Node, PHP and Rust

def _walk(folder, left=(), skip=(), links=None):
    """(path below `folder`, size) of every file in it but the top ones named in `left` and, at any depth, those named in `skip`; links
    and junctions are not followed, their paths go into `links`."""
    todo = ['']
    while todo:
        below = todo.pop()
        with os.scandir(_long(os.path.join(folder, below))) as it:
            for e in it:
                st, name = e.stat(follow_symlinks=False), os.path.join(below, e.name)
                if name.lower() in left or e.name.lower() in skip:
                    continue
                if _is_link(st):
                    if links is not None:
                        links.append(name)
                    continue
                if stat.S_ISDIR(st.st_mode):
                    todo.append(name)
                else:
                    yield name, st.st_size


def _copy_files(source, dest, names, failed=None):
    """The files `names` of `source` into `dest`. One that is gone, locked or refused raises, or with a list `failed` goes into it."""
    def one(name):
        path, target = _long(os.path.join(source, name)), _long(os.path.join(dest, name))
        try:
            os.makedirs(os.path.dirname(target), exist_ok=True)
            shutil.copyfile(path, target)
        except (FileNotFoundError, PermissionError):  # anything else (a full disk) fails `new`
            if failed is None:
                raise
            if os.path.lexists(path):  # else deleted since it was listed
                failed.append(name)
                with contextlib.suppress(OSError):
                    _delete(target)  # an empty or cut file would be read as the real one
    with concurrent.futures.ThreadPoolExecutor(8) as pool:
        list(pool.map(one, names))


def _program(kind):
    """The <kind>.exe of PATH. Not shutil.which: it looks in the current folder first, which may be the project."""
    for folder in os.environ.get('PATH', '').split(os.pathsep):
        path = os.path.join(folder.strip('"'), kind + '.exe')
        if os.path.isabs(path) and os.path.isfile(path):
            return os.path.realpath(path)
    raise _No(t('sandbox_no_tool', name=kind))


def _read(path):
    try:
        with open(_long(path), encoding='utf-8-sig', errors='replace') as f:
            return f.read()
    except FileNotFoundError:
        return ''


def _toolchain(repo, files):
    """The folder of the installed Rust toolchain the project names, else of the default one. Read as text: rustup is never started."""
    home = os.environ.get('RUSTUP_HOME') or os.path.join(os.path.expanduser('~'), '.rustup')
    folder = os.path.join(home, 'toolchains')
    installed = os.listdir(folder) if os.path.isdir(folder) else []
    default = re.search(r'^default_toolchain\s*=\s*"([^"]+)"', _read(os.path.join(home, 'settings.toml')), re.M)
    default = default.group(1) if default else None
    named = sorted((n.count('/'), not n.endswith('rust-toolchain'), n) for n, _ in files
                   if n.rpartition('/')[2] in ('rust-toolchain', 'rust-toolchain.toml'))  # the topmost one
    channel = None
    if named:
        text = re.sub(r'#.*', '', _read(os.path.join(repo, named[0][2]))).strip()
        if re.search(r'\bpath\s*=', text):
            raise _No(t('sandbox_path_toolchain'))
        found = re.search(r'\bchannel\s*=\s*["\']([^"\']+)["\']', text)
        channel = found.group(1) if found else text if re.fullmatch(r'[\w.-]+', text) else None
    if channel:  # `nightly` is not `nightly-2024-01-01`
        match = re.compile(re.escape(channel) + r'(-(?!\d{4}-).*)?')
        ours = sorted(filter(match.fullmatch, installed), key=lambda n: (n != channel, n != default, 'msvc' not in n, n))
    else:
        ours = [n for n in installed if n == default]
    if not ours or not os.path.isfile(os.path.join(folder, ours[0], 'bin', 'rustc.exe')):
        raise _No(t('sandbox_no_tool', name='rust %s' % channel if channel else 'rust'))
    return os.path.realpath(os.path.join(folder, ours[0]))


def _tool(root, kind, repo, files):
    """tools/<kind>; a note or None."""
    if kind == 'rust':
        source, exe = _toolchain(repo, files), os.path.join('bin', 'rustc.exe')
    else:
        path = _program(kind)
        source, exe = os.path.dirname(path), kind + '.exe'
        if (kind == 'node' and os.path.getsize(path) < MIN_NODE
                or kind == 'php' and not glob.glob(os.path.join(glob.escape(source), 'php*.dll'))):
            raise _No(t('sandbox_shim', name=kind, path=path))
    names = [exe] if kind == 'node' else [n for n, _ in _walk(source, ('share',) if kind == 'rust' else ())]
    stats = [os.stat(_long(os.path.join(source, n))) for n in names]
    size = sum(s.st_size for s in stats)

    def copy(new):
        if size > MAX_TOOL:
            raise _No(t('sandbox_tool_big', name=kind, mb=MAX_TOOL >> 20))
        _copy_files(source, new, names)
    key = [source, len(stats), size, max(s.st_mtime_ns for s in stats)]  # of all that is copied: php.ini, `rustup component add`
    return _swap(os.path.join(root, 'tools', kind), key, exe, copy, kind)


def _safe(parts):
    """Whether the parts of a path from an archive or a git tree stay below the folder they are joined to."""
    return all(p not in ('', '.', '..') and not re.search(r'[\\:\0]', p) for p in parts)


def _locked(repo, files):
    """({'<name>-<version>': sha256} of the crates.io packages of every Cargo.lock, [the packages from elsewhere])."""
    wanted, other = {}, []
    for name, _ in files:
        if name.rpartition('/')[2] != 'Cargo.lock':
            continue
        # at every table: the last package must not take the lines of a [[patch.unused]] after it
        for block in re.split(r'^\[\[', _read(os.path.join(repo, name)), flags=re.M)[1:]:
            if not block.startswith('package]]'):
                continue
            f = dict(re.findall(r'^(name|version|source|checksum) = "([^"]*)"', block, re.M))
            if 'source' not in f:
                continue
            crate = '%s-%s' % (f.get('name'), f.get('version'))
            if f['source'] in CRATES_IO and re.fullmatch(r'[\w-]+-[\w.+-]+', crate) and re.fullmatch('[0-9a-f]{64}', f.get('checksum', '')):
                wanted[crate] = f['checksum']
            else:
                other.append(crate)
    return wanted, other


def _unpack(data, dest, crate, sha):
    """The regular files of a .crate into dest/<crate>, by hand: the archive may be hostile. The checksum file last: it says it is whole."""
    folder = _long(os.path.join(dest, crate))
    os.makedirs(folder, exist_ok=True)
    with tarfile.open(fileobj=io.BytesIO(data), mode='r:gz') as archive:
        for member in archive:
            parts = member.name.split('/')
            if not (member.isreg() and len(parts) > 1 and parts[0] == crate and _safe(parts)):
                continue
            path = os.path.join(folder, *parts[1:])  # joined to the \\?\ form and not normalized: CON and `x.` are plain names
            os.makedirs(os.path.dirname(path), exist_ok=True)
            with open(path, 'wb') as f:
                shutil.copyfileobj(archive.extractfile(member), f)
    with open(os.path.join(folder, '.cargo-checksum.json'), 'w', encoding='ascii') as f:
        json.dump({'files': {}, 'package': sha}, f)


def _crates(root, repo, files):
    """tools/crates as the directory source of the project's Cargo.lock files, and the config that points cargo at it; the notes."""
    wanted, missing = _locked(repo, files)
    dest = os.path.join(root, 'tools', 'crates')
    os.makedirs(dest, exist_ok=True)
    for name in os.listdir(dest):
        try:
            sha = json.loads(_read(os.path.join(dest, name, '.cargo-checksum.json')))['package']
        except (OSError, ValueError, KeyError, TypeError):
            sha = None
        if not sha or wanted.get(name) != sha:
            _delete(os.path.join(dest, name))
    cache = os.path.join(os.environ.get('CARGO_HOME') or os.path.join(os.path.expanduser('~'), '.cargo'), 'registry', 'cache')
    indexes = os.listdir(cache) if os.path.isdir(cache) else []

    def one(crate):
        for index in indexes:
            try:
                with open(_long(os.path.join(cache, index, crate + '.crate')), 'rb') as f:
                    data = f.read()
            except OSError:
                continue
            if hashlib.sha256(data).hexdigest() == wanted[crate]:
                try:
                    _unpack(data, dest, crate, wanted[crate])
                    return None
                except (tarfile.TarError, EOFError):
                    _delete(os.path.join(dest, crate))
        return crate
    with concurrent.futures.ThreadPoolExecutor(8) as pool:
        missing += filter(None, pool.map(one, [c for c in wanted if not os.path.isdir(os.path.join(dest, c))]))
    config = os.path.join(root, 'home', '.cargo', 'config.toml')
    os.makedirs(os.path.dirname(config), exist_ok=True)
    with open(config, 'w', encoding='utf-8') as f:
        f.write('[source.crates-io]\nreplace-with = "sandbox"\n\n[source.sandbox]\ndirectory = %s\n\n[net]\noffline = true\n'
                % json.dumps(dest, ensure_ascii=False))
    return [t('sandbox_no_crates', names=', '.join(sorted(set(missing))[:5]))] if missing else []


def _msvc():
    """(folders for PATH, variables) of Microsoft's compiler, linker and Windows kit, the newest of each, or None."""
    def newest(paths):
        return max(paths, key=lambda p: [int(n) for n in re.findall(r'\d+', os.path.basename(p))], default=None)
    programs = [os.environ.get(n) for n in ('ProgramFiles', 'ProgramFiles(x86)')]
    vc = newest([p for folder in programs if folder
                 for p in glob.glob(os.path.join(glob.escape(folder), 'Microsoft Visual Studio', '*', '*', 'VC', 'Tools', 'MSVC', '*'))
                 if os.path.isfile(os.path.join(p, 'bin', 'Hostx64', 'x64', 'link.exe'))])
    kit = os.path.join(programs[1] or programs[0] or '', 'Windows Kits', '10')
    version = newest([os.path.basename(p) for p in glob.glob(os.path.join(glob.escape(kit), 'Lib', '*'))
                      if os.path.isfile(os.path.join(p, 'um', 'x64', 'kernel32.lib'))])
    if not vc or not version:
        return None
    lib, include = os.path.join(kit, 'Lib', version), os.path.join(kit, 'Include', version)
    return ([os.path.join(vc, 'bin', 'Hostx64', 'x64'), os.path.join(kit, 'bin', version, 'x64')],
            {'LIB': ';'.join([os.path.join(vc, 'lib', 'x64'), os.path.join(lib, 'ucrt', 'x64'), os.path.join(lib, 'um', 'x64')]),
             'INCLUDE': ';'.join([os.path.join(vc, 'include'), *(os.path.join(include, n) for n in ('ucrt', 'um', 'shared'))]),
             'VCINSTALLDIR': os.path.dirname(os.path.dirname(os.path.dirname(vc))) + '\\'})


def _environment(root, kinds):
    """(folders for PATH, variables) a command of the sandbox `root` gets."""
    # git cannot stat the parents of the sandbox with its usual refs, and outside a repository it walks up into them
    env = {'GIT_DEFAULT_REF_FORMAT': 'reftable', 'GIT_CEILING_DIRECTORIES': root,
           'NODE_OPTIONS': '--preserve-symlinks --preserve-symlinks-main'}
    path = [os.path.join(root, 'tools', k, *(['bin'] if k == 'rust' else [])) for k in KINDS if k in kinds]
    if 'rust' in kinds:
        env['CARGO_BUILD_JOBS'] = '4'  # no CARGO_TARGET_DIR: one for repo/ and old/ would give one the build of the other
        found = _msvc()
        if found:
            path += found[0]
            env.update(found[1])
    return path, env


# ---- what else is copied

def _ignored(top, files, kinds, links):
    """[(name, size)] of the installed packages the tests of these kinds need and git ignores: `vendor` beside each composer.json,
    `node_modules` beside each package.json, without `.git`. No other ignored file. The links left out go into `links`."""
    wanted = dict((('composer.json', 'vendor') if k == 'php' else ('package.json', 'node_modules')) for k in kinds if k != 'rust')
    found, total = [], 0
    for name, _ in files:
        head, slash, leaf = name.rpartition('/')
        if leaf not in wanted:
            continue
        folder = head + slash + wanted[leaf]
        try:
            st = os.lstat(_long(os.path.join(top, folder)))
        except OSError:
            continue
        if not stat.S_ISDIR(st.st_mode) or _is_link(st):
            continue
        # a name inside it: `vendor/` and `vendor/*` both match. One that is not ignored is in the copy already
        ignored = handoff._run(top, 'check-ignore', '-q', '--no-index', '--', folder + '/_')
        if isinstance(ignored, str):
            raise _No(t('sandbox_no_git', e=ignored))
        if ignored.returncode:
            continue
        skipped = []
        for inside, size in _walk(os.path.join(top, folder), skip=('.git',), links=skipped):
            total += size
            found.append((folder + '/' + inside.replace('\\', '/'), size))
            if total > MAX_IGNORED or len(found) > MAX_IGNORED_FILES:
                raise _No(t('sandbox_ignored_big', mb=MAX_IGNORED >> 20, files=MAX_IGNORED_FILES))
        links += [folder + '/' + p.replace('\\', '/') for p in skipped]
    return found


def _lock_file(top, files):
    """([(name, size)] of the ignored Cargo.lock to take along, notes): libraries ignore it, and without one no crate can be chosen."""
    tomls = sorted((n.count('/'), n) for n, _ in files if n.rpartition('/')[2] == 'Cargo.toml')
    if not tomls or any(n.rpartition('/')[2] == 'Cargo.lock' for n, _ in files):
        return [], []
    name = tomls[0][1][:-len('toml')] + 'lock'  # beside the topmost one
    st = _plain(top, name, {})
    return ([(name, st.st_size)], []) if st else ([], [t('sandbox_no_lock')])


def _commit(top, since):
    p = handoff._run(top, 'rev-parse', '--verify', '-q', '--end-of-options', since + '^{commit}') if isinstance(since, str) else None
    if isinstance(p, str):
        raise _No(t('sandbox_no_git', e=p))
    if p is None or p.returncode:
        raise _No(t('sandbox_bad_base', base=since))
    return p.stdout.decode('ascii').split()[-1]


def _copy_commit(top, commit, old, away):
    """The files of `commit` into `old`, as git stores them: no filters, hooks or export-ignore. Symlinks and submodules are left out.
    What there is to say about it."""
    left = [f.lower() + '/' for f in _inside(top, away)]
    blobs, total = [], 0
    for entry in filter(None, _git(top, 'ls-tree', '-r', '-z', '-l', '--full-tree', commit).split(b'\0')):
        meta, name = entry.split(b'\t', 1)
        mode, kind, sha, size = meta.split()
        name = name.decode('utf-8', errors='surrogateescape')
        if kind != b'blob' or mode == b'120000' or not _safe(name.split('/')) or (name.lower() + '/').startswith(tuple(left)):
            continue
        if not size.isdigit():  # a partial clone does not hold it, and nothing is fetched
            raise _No(t('sandbox_base_missing', commit=commit[:12]))
        total += int(size)
        blobs.append((sha, name))
    if total > MAX_PROJECT:
        raise _No(t('sandbox_too_big', mb=MAX_PROJECT >> 20))
    # shortcut: the whole commit is held in memory, at most MAX_PROJECT; stream it when that is too much
    try:
        p = subprocess.run([handoff._git_exe(), '-C', top, *handoff._SAFE, 'cat-file', '--batch'], input=b''.join(s + b'\n' for s, _ in blobs),
                           capture_output=True, timeout=600, env=handoff._ENV, creationflags=handoff._console())
    except subprocess.TimeoutExpired:
        raise _No(t('sandbox_no_git', e='cat-file: over 600 s'))
    if p.returncode:
        raise _No(t('sandbox_no_git', e='cat-file: exit %d' % p.returncode))
    out, at, failed = p.stdout, 0, []
    for sha, name in blobs:
        end = out.index(b'\n', at)
        head = out[at:end].split()
        if len(head) != 3:
            raise _No(t('sandbox_no_git', e=out[at:end].decode('ascii', errors='replace')))
        at, size = end + 1, int(head[2])
        path = os.path.join(_long(old), *name.split('/'))
        try:
            os.makedirs(os.path.dirname(path), exist_ok=True)
            with open(path, 'wb') as f:
                f.write(out[at:at + size])
        except OSError as e:
            if e.errno == errno.ENOSPC:
                raise
            failed.append(name)
        at += size + 1
    return [t('sandbox_old_commit', commit=commit[:12])] + ([t('sandbox_not_copied', n=len(failed), name=failed[0])] if failed else [])


# ---- the records and the engine

def _pid(top):
    name = re.sub(r'[^\w-]+', '_', os.path.basename(top)).strip('_-')[:40]
    digest = hashlib.sha256(os.path.normcase(top).encode('utf-8', errors='surrogatepass')).hexdigest()[:12]
    return '%s-%s' % (name, digest) if name else digest


def _main_clone(top):
    """The folder of the clone whose worktree `top` is; `top` itself for a clone."""
    common = os.path.realpath(os.path.join(top, _git(top, 'rev-parse', '--git-common-dir').decode('utf-8').strip()))
    return os.path.dirname(common) if os.path.basename(common).lower() == '.git' else top


def _allowed(base, top):
    """Whether the owner said yes for this project, or for the clone it is a worktree of: one question per project."""
    if _record(base, _pid(top)).get('allowed'):
        return True
    main = _main_clone(top)
    if main == top or not _record(base, _pid(main)).get('allowed'):
        return False
    # the clone itself must list it: any folder can hold a `.git` file that points at an allowed project
    listed = _git(main, 'worktree', 'list', '--porcelain').decode('utf-8', errors='surrogateescape').splitlines()
    return any(os.path.normcase(os.path.realpath(line[9:])) == os.path.normcase(top) for line in listed if line.startswith('worktree '))


def _kept(root):
    """Whether the sandbox holds scenarios: a real folder with something in it."""
    folder = os.path.join(root, 'scenarios')
    return os.path.isdir(folder) and not _is_link(os.lstat(folder)) and bool(os.listdir(folder))

def _record(base, pid):
    try:
        with open(os.path.join(base, pid + '.json'), encoding='utf-8') as f:
            r = json.load(f)
        return r if isinstance(r, dict) else {}
    except (OSError, ValueError):
        return {}


def _our_record(record):
    """A record of the mod. A file of the owner may have such a name too: a cloud key is downloaded under one."""
    return 'run' in record and bool(record.get('project'))


def _foreign(path):
    """Whether the file can be read and is no record of the mod. One that cannot be read may be ours, half written."""
    try:
        with open(path, encoding='utf-8-sig') as f:
            record = json.load(f)
    except (OSError, ValueError):
        return False
    return not (isinstance(record, dict) and _our_record(record))


def _write(base, pid, record):
    crypto.atomic_write(os.path.join(base, pid + '.json'), json.dumps(record).encode('utf-8'))


def _lock_path(base, pid, token):
    return os.path.join(base, '%s.%s.lock' % (pid, token))


@contextlib.contextmanager
def _holding(path):
    fd = os.open(path, os.O_RDWR | os.O_CREAT)
    try:
        msvcrt.locking(fd, msvcrt.LK_NBLCK, 1)
        yield
        msvcrt.locking(fd, msvcrt.LK_UNLCK, 1)
    finally:
        os.close(fd)
        with contextlib.suppress(OSError):
            os.remove(path)


def _held(path):
    """True while the command that made the lock file runs: we cannot take it ourselves."""
    try:
        fd = os.open(path, os.O_RDWR)
    except FileNotFoundError:
        return False
    except OSError:
        return True
    try:
        msvcrt.locking(fd, msvcrt.LK_NBLCK, 1)
        msvcrt.locking(fd, msvcrt.LK_UNLCK, 1)
    except OSError:
        return True
    finally:
        os.close(fd)
    return False


def _running(base, pid, record):
    return [k for k in record.get('running', ()) if _held(_lock_path(base, pid, k))]


def _touch(base, pid, run, command=None, **changes):
    """Changes the record while it is still this run's: under the lock, False when it is not. `command` is (token, whether it starts)."""
    with bg._qlock(base):
        record = _record(base, pid)
        if record.get('run') != run:
            return False
        if command:
            token, starts = command
            changes['running'] = [k for k in _running(base, pid, record) if k != token] + ([token] if starts else [])
        _write(base, pid, dict(record, **changes))
    return True


def _engine(plugin_dir, home, command, task, seconds=120):
    cmd = agents._spawn_cmd(plugin_dir, home)
    if not cmd:
        return {'ok': False, 'error': t('sandbox_no_engine')}
    return agents._exec(cmd + [command], task, None, seconds, None)


def _remove(base, pid, home, plugin_dir):
    """The sandbox `pid` with its profile and record; scenarios, when there are any, stay with their record. It stays whole for a later
    try when the engine cannot drop the profile."""
    if not re.fullmatch(ID, pid):
        return
    root = os.path.join(base, pid)
    # the profile is the project's, whatever the place: a sandbox of it elsewhere still needs it
    elsewhere = [_record(p, pid) for p in _places(home) if os.path.normcase(p) != os.path.normcase(base)]
    if any(_our_record(r) and not r.get('bare') for r in elsewhere) or _engine(plugin_dir, home, 'sandbox-drop', {'work': root}).get('ok'):
        for name in TOOLS:
            _delete(root + '.' + name)
        for name in os.listdir(base):
            if name.startswith(pid + '.') and name.endswith('.lock'):
                with contextlib.suppress(OSError):
                    os.remove(os.path.join(base, name))
        record = _record(base, pid)
        kept = _kept(root)
        if kept:
            for name in os.listdir(root):
                if name != 'scenarios':
                    _delete(os.path.join(root, name))
        else:
            _delete(root)
        # the record stays with scenarios, and with the owner's answer while the project is there
        if kept or record.get('allowed') and os.path.isdir(record.get('project') or ''):
            _write(base, pid, dict(record, run=None, bare=True, bytes=_size(_long(root)) if kept else 0))
        else:
            _delete(root + '.json')


def _removing(record):
    """Whether the record is marked as being removed. A mark in the future is none: a clock set back after a cut-off removal."""
    return 0 <= _now() - record.get('removing', 0) < IDLE


def _busy(base, pid, record, take):
    """Whether another run holds the sandbox, or it is being removed just now. `take` is the copy of a run that has ended: it holds no
    longer. A command that still runs holds it whatever the time says (a computer may sleep in the middle of one)."""
    if not record:
        try:  # a record that is there and cannot be read may be a running one's
            return _now() - os.path.getmtime(os.path.join(base, pid + '.json')) < IDLE
        except FileNotFoundError:
            return False
        except OSError:
            return True
    if _removing(record) or _running(base, pid, record):
        return True
    if record.get('free') or not 0 <= _now() - record.get('used', 0) < IDLE:  # a time ahead: the clock was set back
        return False
    return take != '%s-%s' % (pid, record.get('run'))


def _victims(base, own, most):
    """Up to `most` sandboxes of this place to remove, marked as being removed. Called under the lock. A record that cannot be read is no reason."""
    old = []
    found = (re.fullmatch('(%s)(\\.json)?' % ID, n) for n in os.listdir(base))
    for pid in {m.group(1) for m in found if m} - {own}:
        with contextlib.suppress(Exception):  # another project's record must not stop this run
            record = _record(base, pid)
            project, idle = record.get('project'), _now() - record.get('used', 0)
            # a project on a drive that is away cannot be seen: nothing says it is gone
            if not _our_record(record) or record.get('bare') or _removing(record) or not os.path.isdir(os.path.splitdrive(project)[0] + os.sep):
                continue
            gone = not os.path.isdir(project) and os.path.isdir(os.path.dirname(project))
            if idle > MONTH or gone and idle > DAY:
                old.append((record.get('tried', 0), pid, record))
    victims = []
    for _, pid, record in sorted(old, key=lambda v: v[:2])[:most]:  # the longest not tried first
        _write(base, pid, dict(record, run=None, removing=_now()))
        victims.append((base, pid))
    return victims


def _sweep(victims, home, plugin_dir):
    """Removes the marked ones outside the lock. One that stays is unmarked and waits for a later `new`."""
    for base, pid in victims:
        with contextlib.suppress(Exception):  # another project's leftovers must not stop this run
            _remove(base, pid, home, plugin_dir)
        with contextlib.suppress(Exception), bg._qlock(base):
            record = _record(base, pid)
            if record:
                _write(base, pid, dict(record, removing=0, tried=_now()))


# ---- the commands

def _refusals(fn):
    try:
        return fn()
    except _No as e:
        return {'ok': False, 'error': str(e), **({'warn': True} if isinstance(e, _Others) else {})}
    except (OSError, ValueError) as e:
        return {'ok': False, 'error': t('sandbox_failed', e=e)}


def new(project, packages, home, plugin_dir, take=None, allow=None, base=None):
    """The sandbox of the project made ready from the project as it is now, and taken for one run: `copy` names both.
    `packages` are Python's and the names of KINDS. `base`, a commit, branch or tag, puts its files into old/.
    With `allow` False and no `sandboxDir`, a project the owner has not allowed yet gives {'ask': the place, 'project'} and nothing is made."""
    return _refusals(lambda: _new(project, [] if packages is None else packages, home, plugin_dir, take, allow, base))


def _new(project, packages, home, plugin_dir, take, allow, since):
    if not isinstance(packages, list) or not all(isinstance(p, str) and re.fullmatch(r'[A-Za-z0-9][\w.-]*', p) for p in packages):
        raise _No(t('sandbox_bad_packages'))
    if not agents._spawn_cmd(plugin_dir, home):
        raise _No(t('sandbox_no_engine'))
    top = _top(project)
    commit = None if since is None else _commit(top, since)
    if 'windowsapps' in os.path.normcase(sys.base_prefix).split(os.sep):  # the Store's Python: its files cannot be copied to run
        raise _No(t('sandbox_store_python'))
    base = base_dir(home)
    configured = _configured(home)
    if configured:
        _check_dir(configured, home)
    private = _private(home)
    if any(_within(top, f) for f in private):
        raise _No(t('sandbox_own_folder'))
    if sum(size for _, size in _files(top, [*_places(home), *private])[0]) > MAX_PROJECT:
        raise _No(t('sandbox_too_big', mb=MAX_PROJECT >> 20))
    # an engine of an earlier release: asked before anything is removed (an empty task is refused by one that knows the command)
    if _old_engine(_engine(plugin_dir, home, 'sandbox-rights', {})):
        if agents.engine_path(plugin_dir, home) == agents.local_engine(plugin_dir):  # a local build wins: a download would change nothing
            raise _No(agents.build_again(plugin_dir))
        raise _No(t('sandbox_no_engine'))
    pid = _pid(top)
    if allow is False and not configured and not _allowed(base, top):
        return {'ok': True, 'ask': base, 'project': top}
    root = os.path.join(base, pid)
    if os.path.lexists(root) and not os.path.lexists(root + '.json') or _foreign(root + '.json'):  # not made by us: never touched
        raise _No(t('sandbox_not_ours', path=root))
    run = os.urandom(3).hex()
    _no_link(base)
    os.makedirs(base, exist_ok=True)
    places = os.path.join(home, PLACES)
    os.makedirs(home, exist_ok=True)
    with contextlib.closing(memdb.lock(places, 'write', 60)):  # several `new` at once: one closes the place, one writes the list
        if not os.listdir(base):  # the records and locks lie in it as they are; one that holds something else keeps its rights or is refused
            _lock_down(base)
            open(os.path.join(base, 'queue.lock'), 'a').close()  # not empty any more: the next one's /reset would open it for a moment
        if configured:
            data, old = json.dumps([p for p in _places(home) if p != _default_dir(home)]).encode('utf-8'), None
            with contextlib.suppress(OSError), open(places, 'rb') as f:
                old = f.read()
            if old != data:
                crypto.atomic_write(places, data)
    # before anything in it is removed or copied, and before this run holds the sandbox
    answer = _checked(_engine(plugin_dir, home, 'sandbox-rights', {'work': root}), root)
    if not answer.get('ok'):
        raise _No(answer.get('error'))
    with bg._qlock(base):
        record = _record(base, pid)
        if _busy(base, pid, record, take):
            raise _No(t('sandbox_busy'))
        _write(base, pid, dict(record, project=top, run=run, used=_now(), free=False, removing=0, running=[], bare=False,
                                allowed=bool(record.get('allowed') or allow and not configured)))
        victims = []
        with contextlib.suppress(Exception):
            victims = _victims(base, pid, MAX_REMOVED)
    for other in _places(home)[1:]:  # an earlier `sandboxDir`: its sandboxes age too
        with contextlib.suppress(Exception):
            if os.path.isdir(other):
                with bg._qlock(other):
                    victims += _victims(other, pid, MAX_REMOVED - len(victims))
    try:
        _sweep(victims, home, plugin_dir)
        return _build(os.path.join(base, pid), top, packages, run, home, plugin_dir, commit)
    except BaseException:
        _touch(base, pid, run, free=True)
        raise


@contextlib.contextmanager
def _aside(root):
    """The folders of tools/ stand outside the sandbox while the rights are given: they keep the ones they inherited (the SID comes from
    the name of the sandbox), and giving them again over their thousands of files takes seconds."""
    moved = []
    for name in TOOLS:
        path, aside = os.path.join(root, 'tools', name), root + '.' + name
        if os.path.isdir(aside):  # a run cut off between the two renames
            if os.path.isdir(path):
                _delete(aside)
            else:
                os.rename(aside, path)
        with contextlib.suppress(OSError):  # none yet, or a scanner holds it: the rights go over it then
            os.rename(path, aside)
            moved.append((aside, path))
    try:
        yield
    finally:
        for aside, path in moved:
            os.rename(aside, path)


def _copy_project(top, repo, files):
    """(how many files went into `repo`, what there is to say about it). The content alone: no ACL, attributes or EFS of the source."""
    # shortcut: the whole project is copied each time; compare by content once that takes more than 10 s
    names, failed = [name for name, _ in files], []
    _copy_files(top, repo, names, failed)
    copied = [name for name in names if os.path.isfile(_long(os.path.join(repo, name)))]
    long = sum(len(os.path.join(repo, name)) >= 260 for name in copied)
    failed.sort(key=names.index)  # the threads end in any order
    notes = [t('sandbox_not_copied', n=len(failed), name=failed[0])] if failed else []
    return len(copied), notes + ([t('sandbox_long_paths', n=long)] if long else [])


def _build(root, top, packages, run, home, plugin_dir, commit):
    if not os.path.isdir(root):
        os.makedirs(root)
        try:
            _lock_down(root)
        except BaseException:
            os.rmdir(root)
            raise
    for name in ('repo', 'tmp', 'home', 'old'):  # what an earlier run left there would give false findings
        _delete(os.path.join(root, name))
    for name in ('scenarios', 'tools'):
        path = os.path.join(root, name)
        if os.path.lexists(path) and _is_link(os.lstat(path)):  # the container may have turned an empty one into a junction
            _delete(path)
    for name in (*WRITE, 'tools'):
        os.makedirs(os.path.join(root, name), exist_ok=True)
    # the rights first: what is copied in afterwards inherits them
    with _aside(root):
        granted = _engine(plugin_dir, home, 'sandbox-grant', {'work': root, 'write': list(WRITE)})
    if not _checked(granted, root).get('ok'):
        raise _No(granted.get('error'))
    base, pid = os.path.split(root)
    for old in _places(home)[1:]:
        with contextlib.suppress(OSError):  # what could not be moved stays there for the next `new`
            _take_scenarios(old, pid, root)
    kinds = [k for k in KINDS if k in {p.lower() for p in packages}]
    note = _python(root, [p for p in packages if p.lower() not in KINDS])
    shutil.copyfile(os.path.join(os.path.dirname(os.path.abspath(__file__)), 'sandbox_t.py'), os.path.join(root, 't.py'))
    repo = os.path.join(root, 'repo')
    private = _private(home)
    away = [*_places(home), *private]
    for _ in range(2):  # the project may be edited meanwhile: once more, then say so
        for name in os.listdir(repo):  # the folder itself stays: it holds the container's right to write
            _delete(os.path.join(repo, name))
        state = _state(top, away)
        files, left, links = _files(top, away)  # listed right beside the state, so both speak of the same files
        count, notes = _copy_project(top, repo, files)
        if _state(top, away) == state:
            break
    else:
        notes.append(t('sandbox_changed'))
    notes += _copy_project(top, repo, _ignored(top, files, kinds, links))[1]
    if 'rust' in kinds:
        lock, said = _lock_file(top, files)
        notes += said + _copy_project(top, repo, lock)[1]
        files += lock
    notes += [n for n in (_tool(root, kind, repo, files) for kind in kinds) if n]
    if 'rust' in kinds:
        notes += _crates(root, repo, files)
        if not _msvc():
            notes.append(t('sandbox_no_msvc'))
    if commit:
        notes += _copy_commit(top, commit, os.path.join(root, 'old'), away)
    if left:
        notes.append(t('sandbox_left_out', names=', '.join(left)))
    if links:
        notes.append(t('sandbox_links', names=', '.join(links[:5]) + (' (+%d)' % (len(links) - 5) if len(links) > 5 else '')))
    held = _inside(top, list(filter(os.path.isdir, private)))
    if held:
        notes.append(t('sandbox_own_left', names=', '.join(dict.fromkeys(held))))
    main = _main_clone(top)
    theirs = os.path.join(base, _pid(main))
    if main != top and _kept(theirs):
        notes.append(t('sandbox_main_scenarios', path=os.path.join(theirs, 'scenarios')))
    if note:
        notes.insert(0, note)
    _touch(base, pid, run, used=_now(), bytes=_size(_long(root)), repo=_digest(repo), state=state, made=_now(), kinds=kinds)
    return {'ok': True, 'copy': '%s-%s' % (pid, run), 'state': state, 'files': count, **({'note': ' '.join(notes)} if notes else {})}


def run(copy, command, stdin, seconds, home, plugin_dir, cwd=None):
    """One command in the sandbox of `copy`; the answer is the engine's."""
    return _refusals(lambda: _run(copy, command, stdin, seconds, home, plugin_dir, cwd))


def _run(copy, command, stdin, seconds, home, plugin_dir, cwd):
    m = re.fullmatch(COPY, copy) if isinstance(copy, str) else None
    base = base_dir(home)
    _no_link(base)
    if not m or not os.path.isdir(os.path.join(base, m.group(1))) or not os.path.isfile(os.path.join(base, m.group(1) + '.json')):
        raise _No(t('sandbox_no_copy'))
    pid, this = m.groups()
    try:
        limit = min(max(int(seconds), 1), 600)
    except (TypeError, ValueError, OverflowError):
        limit = 120
    token = os.urandom(3).hex()
    age = int((_now() - _record(base, pid).get('made', _now())) // DAY)
    with _holding(_lock_path(base, pid, token)):
        if not _touch(base, pid, this, (token, True), used=_now(), free=False):
            raise _No(t('sandbox_stale' if _record(base, pid) else 'sandbox_no_copy'))
        try:
            root = os.path.join(base, pid)
            path, env = _environment(root, _record(base, pid).get('kinds') or [])
            out = _engine(plugin_dir, home, 'sandbox', {'work': root, 'command': command, 'cwd': cwd, 'stdin': stdin,
                                                        'seconds': limit, 'resultChars': None, 'path': path, 'env': env}, limit + agents.GRACE)
        finally:
            # shortcut: the size is measured after a run, nothing limits what a program writes; a quota when a disk fills up
            size = {}
            with contextlib.suppress(OSError):
                size['bytes'] = _size(_long(os.path.join(base, pid)))
            ours = _touch(base, pid, this, (token, False), used=_now(), **size)
    if out.get('rights'):
        _touch(base, pid, this, free=True)  # nothing ran: the next `new` need not wait
        _checked(out, os.path.join(base, pid))
    if not ours:  # made anew meanwhile: the command ran on who knows what
        raise _No(t('sandbox_stale'))
    return dict(out, note=t('sandbox_old_copy', days=age)) if age > 0 and out.get('ok') else out


def state(project, home, copy=None):
    """The state of the project as it is now, to set beside the `state` that `new` gave; `touched` when `repo` of `copy` is no longer
    what was copied into it."""
    return _refusals(lambda: _state_of(project, home, copy))


def _state_of(project, home, copy):
    base = base_dir(home)
    out = {'ok': True, 'state': _state(_top(project), [*_places(home), *_private(home)])}
    m = re.fullmatch(COPY, copy) if isinstance(copy, str) else None
    if m:
        record = _record(base, m.group(1))
        if record.get('run') == m.group(2) and 'repo' in record and _digest(os.path.join(base, m.group(1), 'repo')) != record['repo']:
            out['touched'] = True
    return out


def clear(home, plugin_dir):
    """Before the mod is removed: every sandbox of every place goes with its Windows profile, its scenarios and its record.
    {'removed': how many, 'kept': [{'path', 'why'}] of what stays}. A place left empty goes too, unless it is the owner's own folder."""
    removed, kept = 0, []
    for base in _places(home):
        try:
            names = os.listdir(base)
        except FileNotFoundError:
            continue
        except OSError as e:
            kept.append({'path': base, 'why': str(e)})
            continue
        for pid in [n[:-5] for n in names if re.fullmatch(ID + r'\.json', n)]:
            root, record = os.path.join(base, pid), _record(base, pid)
            if not _our_record(record):
                continue
            try:
                if _running(base, pid, record):
                    why = t('sandbox_running')
                else:
                    answer = _engine(plugin_dir, home, 'sandbox-drop', {'work': root})
                    why = None if answer.get('ok') else str(answer.get('error'))
                if why is None:
                    locks = [os.path.join(base, n) for n in names if n.startswith(pid + '.') and n.endswith('.lock')]
                    for path in (*locks, *(root + '.' + n for n in TOOLS), root, root + '.json'):  # the record last: a later run finds the rest by it
                        _delete(path)
                    removed += 1
                    continue
            except OSError as e:
                why = str(e)
            kept.append({'path': root, 'why': why})
        with contextlib.suppress(OSError):
            if all(n == 'queue.lock' for n in os.listdir(base)):
                _delete(os.path.join(base, 'queue.lock'))
                if os.path.normcase(base) == os.path.normcase(_default_dir(home)):
                    os.rmdir(base)
    return {'ok': True, 'removed': removed, 'kept': kept}


def stats(home):
    """How many sandboxes there are and their size at the last `new` of each, for /al-health; `places`, today's folder and the earlier
    ones, while an earlier one still holds a sandbox."""
    found = []
    for base in _places(home):
        try:
            names = os.listdir(base)
        except OSError:
            continue
        pids = [n[:-5] for n in names if re.fullmatch(ID + r'\.json', n)]
        records = [r for r in (_record(base, p) for p in pids if os.path.isdir(os.path.join(base, p))) if _our_record(r)]
        if records:
            found.append((base, records))
    today = base_dir(home)
    old = [b for b, _ in found if os.path.normcase(b) != os.path.normcase(today)]
    records = [r for _, rs in found for r in rs]
    out = {'count': len(records), 'mb': round(sum(r.get('bytes', 0) for r in records) / (1 << 20))}
    return dict(out, places=[today, *old]) if old else out
