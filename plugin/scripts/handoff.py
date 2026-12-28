"""Mechanical handoff for a new worker chat: the owner's last words, Claude's last reply, git state. No model calls."""
import functools
import glob
import os
import subprocess
import sys

from compress import compress
from redact import redact  # before every cut: a half of a secret would not be known for one
from texts import t
from transcripts import HANDOFF_END, HANDOFF_START, defused, find_session, read_records

_CAP = 10500  # the whole text
_STOPPED_CAP = 7000  # the "where we stopped" section
# English errors for the "not a repository" check; status must not write to the owner's repo; no git here may go online or start the program
# the repository's config names for it: a partial clone fetches what it misses with `remote.<n>.uploadpack`
_ENV = dict(os.environ, LC_ALL='C', GIT_OPTIONAL_LOCKS='0', GIT_ALLOW_PROTOCOL='none', GIT_NO_LAZY_FETCH='1')
_GIT_SECONDS = 10
_LINE = 160  # a line of git output: a commit subject or a path


def _clip(s, n):
    return s if len(s) <= n else s[:n] + '…'


# A read of someone's repository must not run its code: no fsmonitor hook, no signature program for log. Its filter programs
# (clean, smudge, process) run on status too, for a file whose stat changed: _status switches each one off by its name.
_SAFE = ('-c', 'core.quotepath=off', '-c', 'core.fsmonitor=false', '-c', 'log.showSignature=false')


@functools.lru_cache(maxsize=1)
def _git_exe():
    """git.exe (git off Windows) from PATH's absolute folders only, by its full path. Not shutil.which: on Windows it looks in the current
    folder, the project's, before any `path` it is given, and takes a git.bat, git.cmd or git.com there as well."""
    name = 'git.exe' if sys.platform == 'win32' else 'git'
    for d in os.environ.get('PATH', '').split(os.pathsep):
        d = d.strip('"') if sys.platform == 'win32' else d  # Windows allows a quoted folder in PATH
        if d and os.path.isabs(d):
            exe = os.path.join(d, name)
            if os.path.isfile(exe) and os.access(exe, os.X_OK):
                return exe
    return None


@functools.lru_cache(maxsize=1)
def _console():
    """creationflags for git: a hidden console only where this process has none to share (pythonw of the background job, a detached run),
    or Windows opens a window for each git. Elsewhere none: a console made for every git doubles its time."""
    if sys.platform != 'win32':
        return 0
    import ctypes  # here, not on top: only a run that calls git pays for it
    return 0 if ctypes.windll.kernel32.GetConsoleCP() else subprocess.CREATE_NO_WINDOW


def _finish(argv, seconds, data=None, creationflags=0):
    """subprocess.run for git with `data` on its input, but at its time the whole tree ends: git.exe of PATH may be a launcher (Git\\cmd), and
    the git it started would hold the pipes, which run then waits for without a limit."""
    p = subprocess.Popen(argv, stdin=subprocess.DEVNULL if data is None else subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.PIPE,
                         env=_ENV, creationflags=creationflags)
    try:
        out, err = p.communicate(data, seconds)
    except BaseException:
        import agents  # here, not on top: only a git that hangs pays for it
        agents._kill(p)
        raise
    return subprocess.CompletedProcess(argv, p.returncode, out, err)


def _run(root, *args):
    """The finished git, or the first line of why it did not run."""
    exe = _git_exe()
    if exe is None:
        return 'git is not on PATH'
    try:
        return _finish([exe, '-C', root, *_SAFE, *args], _GIT_SECONDS, creationflags=_console())
    except subprocess.TimeoutExpired:  # its text is the whole command line, a different one for every folder
        return t('handoff_git_timeout', s=_GIT_SECONDS)
    except (OSError, subprocess.SubprocessError) as e:
        return str(e)


def _git(root, *args):
    """(ok, stdout lines) or (False, [first line of the error])."""
    p = _run(root, *args)
    if isinstance(p, str):
        return False, [p]
    lines = (p.stdout if p.returncode == 0 else p.stderr).decode('utf-8', errors='replace').splitlines()
    return p.returncode == 0, lines if p.returncode == 0 else (lines[:1] or ['exit %d' % p.returncode])


def _show(root, *args):
    ok, out = _git(root, *args)
    return out if ok else ['(git: %s)' % out[0]]


def _filters_off(root):
    """(args, None): -c arguments that switch off every filter driver the config names, or (None, why that cannot be done). An empty
    program is no program, and one that is not required lets status read the file as it is. Reading the config runs nothing. A name
    with '=' cannot be given to -c (git splits there), nor one that is not UTF-8 (Git for Windows reads its arguments as UTF-8, so it
    would be another name), so such a repository gets no status."""
    p = _run(root, 'config', '-z', '--name-only', '--get-regexp', r'^filter\..*\.(clean|smudge|process|required)$')
    if isinstance(p, str):
        return None, p
    if p.returncode not in (0, 1):  # 1: no such key
        return None, (p.stderr.decode('utf-8', errors='replace').splitlines() or ['exit %d' % p.returncode])[0]
    try:
        keys = p.stdout.decode('utf-8').split('\0')
    except UnicodeDecodeError:
        return None, t('handoff_filter_name')
    names = {k[len('filter.'):k.rindex('.')] for k in keys if k.count('.') >= 2}
    if any('=' in n for n in names):
        return None, t('handoff_filter_name')
    return [a for n in sorted(names) for v in ('clean=', 'smudge=', 'process=', 'required=false') for a in ('-c', 'filter.%s.%s' % (n, v))], None


def _status(root):
    """`status --short` with the filters off; submodules are left out, since status runs a git of its own in each."""
    off, why = _filters_off(root)
    if why is not None:
        return ['(git: %s)' % why]
    return _show(root, *off, 'status', '--short', '--ignore-submodules=all')


def _repos(dirs):
    """Text blocks for the git repositories around `dirs`, 3 at most; a git failure is a block of its own, once."""
    roots, blocks, seen = set(), [], set()
    for d in dirs:
        if len(roots) == 3:
            break
        if not d or d in seen or not os.path.isdir(d):
            continue
        seen.add(d)
        ok, out = _git(d, 'rev-parse', '--show-toplevel')
        if ok:
            root = os.path.normpath(out[0])
            if os.path.normcase(root) not in roots:
                roots.add(os.path.normcase(root))
                blocks.append('\n'.join(['### ' + root, *_status(root)[:30], t('handoff_commits'), *_show(root, 'log', '--oneline', '-5')]))
        elif 'not a git repository' not in out[0] and '(git: %s)' % out[0] not in blocks:
            blocks.append('(git: %s)' % out[0])
        if blocks and t('handoff_git_timeout', s=_GIT_SECONDS) in blocks[-1] + ''.join(out):
            break  # every further folder would wait as long
    return blocks


def changed_files(recs, subs):
    """Files edited in the main chat and its subagents, newest first, 30 at most."""
    edits = sorted((r for r in recs + [x for p in subs for x in read_records(p, only=b'tool_use')[0]] if 'edit' in r), key=lambda r: r['ts'])
    return list(dict.fromkeys(r['edit'] for r in reversed(edits)))[:30]


def build_handoff(projects, session_id, today, memory_dir=None, level='off', cleanup=False, note=None):
    """The handoff text; the quotes of the conversation are compressed at `level` (stage 3), the rest is left as it is. With `cleanup`
    the old chat is going to be removed from the disk: the text says so instead of how to resume it."""
    main, subs = find_session(projects, session_id)
    if not main:
        raise ValueError(t('session_not_found', id=session_id, dir=projects))
    recs = read_records(main)[0]
    owner = [r for r in recs if r['kind'] == 'owner']
    turns, fresh = [], True  # Claude's replies: all its texts from one owner message to the next
    for r in recs:
        if r['kind'] == 'owner':
            fresh = True
        elif r['kind'] == 'claude':
            if fresh:
                turns.append((r['pos'], []))
            turns[-1][1].append(r['text'])
            fresh = False

    def stopped(items):
        # by pos: the order of the conversation; the parts of one message share its pos and keep their own order (a stable sort)
        return t('handoff_stopped') + '\n' + t('handoff_old_yes') + '\n' + '\n\n'.join(s for _, s in sorted(items, key=lambda i: i[0]))

    own = 'full' if level == 'ultra' else level  # the owner's words keep their punctuation: "Yes, but don't push" needs its commas

    def said(r):  # head and tail, as for the reply: the request often stands under a pasted log
        s = compress(redact(r['text']), own)
        return r['pos'], t('handoff_owner') + (s if len(s) <= 1500 else s[:700] + '\n…\n' + s[-700:])

    fixed = [said(r) for r in owner[-4:]]
    if turns and (not owner or turns[-1][0] > owner[-1]['pos']):
        pos, parts = turns.pop()
        s = compress(redact('\n\n'.join(parts)), level)  # the tail is kept: the probe lost the decisive last paragraph by clipping the head only
        fixed.append((pos, t('handoff_claude') + (s if len(s) <= 2400 else s[:1200] + '\n…\n' + s[-1000:])))
    # the older messages of both, newest first: a task must not drop out behind four short answers
    older = sorted([(r['pos'], r, None) for r in owner[:-4]] + [(pos, None, parts) for pos, parts in turns], key=lambda i: i[0], reverse=True)
    early = []  # newest first
    for pos, r, parts in older:
        item = said(r) if r else (pos, t('handoff_claude') + _clip(compress(redact('\n\n'.join(parts)), level), 800))
        if len(stopped(fixed + early + [item])) > _STOPPED_CAP:
            break
        early.append(item)

    # the edited files only lead to their repositories: a list of them is no task for the next chat, which may well be about something
    # else (the owner, stage 4); recall finds them when it is not
    files = changed_files(recs, subs)
    cwd = next((r['cwd'] for r in reversed(recs) if r['cwd']), '')
    git = _repos([cwd] + [os.path.dirname(f) for f in files])  # the work may have happened outside the chat's folder

    head = [t('handoff_head', id=session_id, today=today)]
    if memory_dir:
        n = sum(os.path.basename(f) != 'MEMORY.md' for f in glob.glob(os.path.join(glob.escape(memory_dir), '*.md')))
        head.append(t('handoff_memory' if n else 'handoff_no_memory', dir=memory_dir, n=n))
    head += [t('handoff_recall', id=session_id),
             t('handoff_removed') if cleanup else t('handoff_resume', cwd=next((r['cwd'] for r in recs if r['cwd']), ''), id=session_id)]

    # what git prints comes from the repository (a commit subject, a file name), not from the owner, and this block is the owner's first
    # message of the next chat: it goes in as quoted data, each line cut short, under a line that says so
    state = t('handoff_git_data') + '\n' + '\n>\n'.join('\n'.join('> ' + _clip(line, _LINE) for line in redact(b).splitlines()) for b in git)

    def left_out():  # one line where the messages dropped for size would stand
        n = len(older) - len(early)
        return [(older[len(early)][0], t('handoff_left_out', n=n))] if n else []

    def render():
        parts = ['\n'.join(head)] + ([t('handoff_note') + '\n' + note] if note else []) + [stopped(fixed + early + left_out())] + ([t('handoff_state') + '\n' + state] if git else [])
        # a marker quoted inside the text, of either name, would end the block early for strip_handoff; a quoted tag would read as Claude Code's
        body = defused(redact('\n\n'.join(parts)))  # masked before the cap below cuts it
        return HANDOFF_START + '\n' + body + '\n' + HANDOFF_END

    out = render()
    while len(out) > _CAP and early:
        early.pop()  # the oldest early message first
        out = render()
    # shortcut: if the owner's messages, the last reply and git alone exceed the cap, the end of the text is cut; the state is last, so it goes first (the note sits right after the head and survives)
    return out if len(out) <= _CAP else out[:_CAP - len(HANDOFF_END) - 2] + '…\n' + HANDOFF_END
