"""The background job of stage 4: a scheduled task of this computer that keeps the long memory up to date with no chat open, every N
minutes: the index, the vectors (on mains power only), the sync with the other computers. It runs `cg.py maintain`, which reads the mod's
own settings file. Windows first (the Task Scheduler); the other systems later, as Claude_DelayedMessage does them (cron, systemd, launchd)."""
import datetime
import hashlib
import os
import re
import subprocess
import sys

from texts import t

TASK = 'Alethite'
OLD_TASK = 'CacheGuard'  # the task of the name before the rename: cg.py takes it off once, when it finds the old mod folder
CG = os.path.join(os.path.dirname(os.path.abspath(__file__)), 'cg.py')
MINUTES = 30


def is_supported():
    return os.name == 'nt'


def own_home():
    """Whether the home folder of this run is the logged-on user's own: the task is one per user whatever the home, and a copy of the mod run
    with another home (a test, a temp copy) must not take it over. The profile is asked of the process token, not of the environment."""
    if os.name != 'nt':
        return True
    import ctypes  # here, not on top: see task_xml
    from ctypes import wintypes
    kernel32, advapi32, userenv = ctypes.WinDLL('kernel32'), ctypes.WinDLL('advapi32'), ctypes.WinDLL('userenv')
    kernel32.GetCurrentProcess.restype = wintypes.HANDLE
    kernel32.CloseHandle.argtypes = [wintypes.HANDLE]
    advapi32.OpenProcessToken.argtypes = [wintypes.HANDLE, wintypes.DWORD, ctypes.POINTER(wintypes.HANDLE)]
    userenv.GetUserProfileDirectoryW.argtypes = [wintypes.HANDLE, wintypes.LPWSTR, ctypes.POINTER(wintypes.DWORD)]
    token, buf, size = wintypes.HANDLE(), ctypes.create_unicode_buffer(1024), wintypes.DWORD(1024)
    if not advapi32.OpenProcessToken(kernel32.GetCurrentProcess(), 8, ctypes.byref(token)):  # TOKEN_QUERY
        return False
    try:
        if not userenv.GetUserProfileDirectoryW(token, buf, ctypes.byref(size)):
            return False
    finally:
        kernel32.CloseHandle(token)
    return os.path.normcase(os.path.abspath(os.path.expanduser('~'))) == os.path.normcase(os.path.abspath(buf.value))


def pythonw(python):
    """The windowless twin of `python` (pythonw.exe beside python.exe): a task that opens a console every N minutes steals the focus."""
    head, tail = os.path.split(python)
    if tail.lower() == 'python.exe':
        twin = os.path.join(head, 'pythonw.exe')
        if os.path.exists(twin):
            return twin
    return python


def _mark(arguments):
    """The arguments in ASCII, kept in the task's description: schtasks prints in the console code page, which may lack a letter of a path."""
    return hashlib.sha256(os.path.normcase(arguments).encode('utf-8', 'surrogatepass')).hexdigest()[:16]


def task_xml(command, arguments, minutes, start, user=None):
    """The task: every `minutes` from `start`, only while the owner is logged on (no password kept), hidden, one at a time, stopped after
    30 minutes, at the priority below normal. A run missed while the computer slept starts when it wakes. It starts on batteries too:
    `maintain` itself leaves the vectors for the mains, and a sync costs little."""
    from xml.sax.saxutils import escape  # here, not on top: cg.py imports job on every run and this import alone costs 0.2 s
    user_id = '\n      <UserId>%s</UserId>' % escape(user) if user else ''
    return '''<?xml version="1.0" encoding="UTF-16"?>
<Task version="1.2" xmlns="http://schemas.microsoft.com/windows/2004/02/mit/task">
  <RegistrationInfo>
    <Description>Alethite: the index, the vectors and the sync of the long memory, with no chat open [%s]</Description>
  </RegistrationInfo>
  <Triggers>
    <TimeTrigger>
      <Repetition>
        <Interval>PT%dM</Interval>
      </Repetition>
      <StartBoundary>%s</StartBoundary>
      <Enabled>true</Enabled>
    </TimeTrigger>
  </Triggers>
  <Principals>
    <Principal id="Author">%s
      <LogonType>InteractiveToken</LogonType>
      <RunLevel>LeastPrivilege</RunLevel>
    </Principal>
  </Principals>
  <Settings>
    <MultipleInstancesPolicy>IgnoreNew</MultipleInstancesPolicy>
    <DisallowStartIfOnBatteries>false</DisallowStartIfOnBatteries>
    <StopIfGoingOnBatteries>false</StopIfGoingOnBatteries>
    <StartWhenAvailable>true</StartWhenAvailable>
    <ExecutionTimeLimit>PT30M</ExecutionTimeLimit>
    <Hidden>true</Hidden>
    <Priority>7</Priority>
    <Enabled>true</Enabled>
  </Settings>
  <Actions Context="Author">
    <Exec>
      <Command>%s</Command>
      <Arguments>%s</Arguments>
      <WorkingDirectory>%s</WorkingDirectory>
    </Exec>
  </Actions>
</Task>
''' % (_mark(arguments), minutes, start.strftime('%Y-%m-%dT%H:%M:%S'), user_id, escape(command), escape(arguments), escape(os.path.dirname(CG)))


def schtasks_exe():
    """schtasks.exe of System32 by its full path: by its bare name Windows looks in the current folder (a project's) before System32."""
    return os.path.join(os.environ.get('SystemRoot', r'C:\Windows'), 'System32', 'schtasks.exe')


_RUN = subprocess.run  # the default `run` of the functions below


def _schtasks(args, run):
    if run is _RUN and args[0] != '/Query' and 'unittest' in sys.modules:  # a test that gave no `run` of its own: it twice changed the owner's real task
        raise RuntimeError('a test reached the real Task Scheduler: give it run=')
    r = run([schtasks_exe(), *args], capture_output=True, timeout=3)  # a hung scheduler must not hold the 8 s hooks: a step that waits twice (old task, new task) still ends under it
    out = (r.stdout or b'') + (r.stderr or b'')
    return r.returncode, out.decode('oem' if os.name == 'nt' else 'utf-8', errors='replace') if isinstance(out, bytes) else out  # schtasks speaks the OEM code page; the codec is Windows-only


def _arguments(projects):
    """What the task passes to python. The task has no CLAUDE_CONFIG_DIR of the chat that made it, so another transcript folder than the
    default one is named in it."""
    home = os.path.join(os.path.expanduser('~'), '.claude', 'projects')
    other = projects and os.path.normcase(os.path.abspath(projects)) != os.path.normcase(home)
    return '"%s"%s maintain' % (CG, ' --projects "%s"' % os.path.abspath(projects) if other else '')


def install(folder, minutes=MINUTES, python=sys.executable, run=subprocess.run, now=datetime.datetime.now, supported=is_supported, projects=None):
    """Create or replace the task. The task file is kept beside the index, for the owner to look at."""
    if not supported():
        raise ValueError(t('job_windows_only'))
    if not own_home():
        raise ValueError(t('job_other_home'))
    if not 5 <= minutes <= 24 * 60:
        raise ValueError(t('job_minutes'))
    command = pythonw(python)
    user = '%s\\%s' % (os.environ['USERDOMAIN'], os.environ['USERNAME']) if os.environ.get('USERDOMAIN') and os.environ.get('USERNAME') else None
    path = os.path.join(folder, 'job.xml')
    os.makedirs(folder, exist_ok=True)
    with open(path, 'w', encoding='utf-16') as f:  # schtasks /XML reads UTF-16
        f.write(task_xml(command, _arguments(projects), minutes, now().replace(microsecond=0) + datetime.timedelta(minutes=1), user))
    code, out = _schtasks(['/Create', '/TN', TASK, '/XML', path, '/F'], run)
    if code:
        raise RuntimeError(t('job_schtasks', e=' '.join(out.split())))
    return {'installed': True, 'minutes': minutes, 'command': command, 'file': path}


def remove(run=subprocess.run, supported=is_supported, task=TASK, end=False):
    if not supported():
        raise ValueError(t('job_windows_only'))
    if not own_home():
        raise ValueError(t('job_other_home'))
    if end:
        _schtasks(['/End', '/TN', task], run)  # a delete leaves a running instance up; with none running /End is refused, and that is fine
    code, out = _schtasks(['/Delete', '/TN', task, '/F'], run)
    if code and installed(run, supported, task):  # no such task is what was asked for, a refusal (Access is denied) is not
        raise RuntimeError(t('job_schtasks', e=' '.join(out.split())))
    return {'installed': False}


def installed(run=subprocess.run, supported=is_supported, task=TASK):
    """None where there is no scheduler yet, else the interval of the task in minutes, or 0 when there is no task."""
    if not supported():
        return None
    code, out = _schtasks(['/Query', '/TN', task, '/XML'], run)  # the XML, not the list: that one speaks the language of Windows
    m = re.search(r'<Interval>P(?:(\d+)D)?(?:T(?:(\d+)H)?(?:(\d+)M)?)?</Interval>', out) if code == 0 else None  # Windows may write PT1H or P1D
    return sum(int(n or 0) * k for n, k in zip(m.groups(), (1440, 60, 1))) if m else (MINUTES if code == 0 else 0)  # a task with no interval in its XML has the default one


def target(run=subprocess.run, supported=is_supported, task=TASK):
    """The cg.py the task runs (the path in its Arguments); None where there is no scheduler or no such task."""
    m = re.match(r'"([^"]+)"', _arguments_in(_query(run, supported, task)) or '')
    return m.group(1) if m else None


def _query(run, supported, task):
    """The XML of the task, '' where there is no scheduler or no such task."""
    if not supported():
        return ''
    code, out = _schtasks(['/Query', '/TN', task, '/XML'], run)
    return out if code == 0 else ''


def _arguments_in(xml, tag='Arguments'):
    from xml.sax.saxutils import unescape  # here, not on top: see task_xml
    m = re.search(r'<%s>([^<]+)</%s>' % (tag, tag), xml)
    return unescape(m.group(1)) if m else None


def _off(xml):
    """The owner switched the task off in the Task Scheduler (a trigger has an Enabled of its own, so only <Settings> is read)."""
    settings = re.search(r'<Settings>.*?</Settings>', xml, re.S)
    return bool(settings) and '<Enabled>false</Enabled>' in settings.group()


def switched_off(run=subprocess.run, supported=is_supported, task=TASK):
    return _off(_query(run, supported, task))


def follow(folder, python=sys.executable, run=subprocess.run, supported=is_supported, projects=None):
    """Make the task run the cg.py of the mod that calls (on its transcript folder), with the interval it had: a task made from a plugin cache keeps running that version after
    an update. The notes for `home_notes` (none when all went well): a step that fails never stops the command."""
    try:
        if not own_home():
            return []
        xml = _query(run, supported, TASK)
        there, wanted = _arguments_in(xml), _arguments(projects)
        command = _arguments_in(xml, 'Command')  # a removed Python leaves a task that starts nothing; '?' is a letter the console cannot print
        gone = command and '?' not in command and not os.path.exists(command)
        if there and not _off(xml) and (gone or os.path.normcase(there) != os.path.normcase(wanted) and '[%s]' % _mark(wanted) not in xml):
            install(folder, installed(run, supported) or MINUTES, python, run, supported=supported, projects=projects)
    except Exception as e:
        return [t('home_job_failed', e=e)]
    return []


def on_battery():
    """True when a laptop runs on its battery: the vectors wait for the mains. False where it cannot be told."""
    if os.name != 'nt':
        return False
    import ctypes  # here, not on top: see task_xml

    class _Status(ctypes.Structure):
        _fields_ = [('ac', ctypes.c_ubyte), ('flag', ctypes.c_ubyte), ('percent', ctypes.c_ubyte), ('saver', ctypes.c_ubyte),
                    ('life', ctypes.c_ulong), ('full', ctypes.c_ulong)]

    s = _Status()
    return bool(ctypes.windll.kernel32.GetSystemPowerStatus(ctypes.byref(s))) and s.ac == 0
