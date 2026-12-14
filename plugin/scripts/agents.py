"""The cheap-agents layer: the settings under `agents`, which backend a project may use, the OpenRouter key under DPAPI, finding and
fetching alethite-engine.exe, and running it. Only cg.py calls this; the engine is the one process that talks to a model."""
import base64
import collections
import datetime
import hashlib
import ipaddress
import json
import os
import socket
import subprocess
import sys
import tempfile
import threading
import urllib.parse
import urllib.request

import crypto
from texts import t
from transcripts import project_key

EXE = 'alethite-engine.exe'
MAX_DOWNLOAD = 50 * 1024 * 1024
GRACE = 60  # seconds over maxMinutes before cg.py kills the engine itself (the engine stops on its own at maxMinutes)
CHECK_SECONDS = 900
DEFAULT_MINUTES = 45
COOL_MINUTES = 55  # a wait longer than this and the main chat's cache has gone cold
Refusal = collections.namedtuple('Refusal', 'text_key')


def _str(v, default=''):
    return v.strip() if isinstance(v, str) else default


def config(settings):
    """settings['agents'] with every missing or malformed field replaced by its default."""
    a = settings.get('agents') if isinstance(settings, dict) else None
    a = a if isinstance(a, dict) else {}
    ol, orr = (a.get(k) if isinstance(a.get(k), dict) else {} for k in ('ollama', 'openrouter'))
    m = a.get('maxMinutes')
    ext = a.get('externalProjects')
    return {
        'ollama': {'on': ol.get('on') is True, 'url': _str(ol.get('url')) or 'http://localhost:11434', 'scout': _str(ol.get('scout')), 'coder': _str(ol.get('coder'))},
        'openrouter': {'on': orr.get('on') is True, 'scout': _str(orr.get('scout')), 'coder': _str(orr.get('coder'))},
        'externalProjects': [p for p in ext if isinstance(p, str)] if isinstance(ext, list) else [],
        'maxMinutes': m if isinstance(m, int) and not isinstance(m, bool) and 1 <= m <= 1440 else DEFAULT_MINUTES,
    }


def is_external(kind, url, model):
    """Does the work leave this computer: OpenRouter, a :cloud / -cloud model, or a host not every address of which is loopback, private or link-local.
    A host that does not resolve counts as external (fail closed)."""
    if kind == 'openrouter' or model.lower().endswith((':cloud', '-cloud')):
        return True
    try:
        host = urllib.parse.urlparse(url).hostname
        infos = socket.getaddrinfo(host, None)
        ips = [ipaddress.ip_address(i[4][0].split('%')[0]) for i in infos]
    except (ValueError, OSError, TypeError):
        return True
    return not ips or not all(ip.is_loopback or ip.is_private or ip.is_link_local for ip in ips)


def allowed(project, cfg):
    return project in cfg['externalProjects']


def pick(role, backend, cfg, project, has_key):
    """{kind, url, model} for the role, or Refusal(text key). `auto` tries Ollama, then OpenRouter."""
    refusal = None
    for kind in ('ollama', 'openrouter') if backend == 'auto' else (backend,):
        c = cfg.get(kind)
        if c is None or not c['on']:
            continue
        model = c.get(role, '')
        url = c.get('url', '')
        if not model:
            refusal = refusal or Refusal('agents_no_model')
        elif kind == 'openrouter' and not has_key:
            refusal = refusal or Refusal('agents_no_key')
        elif is_external(kind, url, model) and not allowed(project, cfg):
            refusal = refusal or Refusal('agents_not_allowed')
        else:
            return {'kind': kind, 'url': url, 'model': model}
    return refusal or Refusal('agents_off')


# ---- finding and fetching the engine

def _meta(plugin_dir):
    try:
        with open(os.path.join(plugin_dir, 'engine.json'), encoding='utf-8-sig') as f:
            m = json.load(f)
        return m if isinstance(m, dict) else {}
    except (OSError, ValueError):
        return {}


def local_engine(plugin_dir):
    return os.path.normpath(os.path.join(plugin_dir, '..', 'engine', 'target', 'release', EXE))


def engine_path(plugin_dir, home):
    local = local_engine(plugin_dir)
    if os.path.isfile(local):
        return local
    sha = _str(_meta(plugin_dir).get('sha256')).lower()
    if sha:
        p = os.path.join(home, 'bin', sha, EXE)
        if os.path.isfile(p):
            return p
    return None


def fetch_engine(plugin_dir, home, urlopen=urllib.request.urlopen):
    """Downloads engine.json's url into home/bin/<sha256>/, up to 50 MB, checks the sum, renames atomically. Any failure: no partial file, ValueError."""
    m = _meta(plugin_dir)
    url, sha = _str(m.get('url')), _str(m.get('sha256')).lower()
    if not url.startswith('https://') or len(sha) != 64:
        raise ValueError(t('agents_fetch_no_source'))
    folder = os.path.join(home, 'bin', sha)
    dest = os.path.join(folder, EXE)
    tmp = None
    try:
        os.makedirs(folder, exist_ok=True)
        fd, tmp = tempfile.mkstemp(dir=folder, suffix='.part')
        h, n = hashlib.sha256(), 0
        with os.fdopen(fd, 'wb') as f, urlopen(url, timeout=60) as r:
            while True:
                chunk = r.read(65536)
                if not chunk:
                    break
                n += len(chunk)
                if n > MAX_DOWNLOAD:
                    raise ValueError(t('agents_fetch_too_big', mb=MAX_DOWNLOAD // 1048576))
                h.update(chunk)
                f.write(chunk)
        if h.hexdigest() != sha:
            raise ValueError(t('agents_fetch_sum'))
        os.replace(tmp, dest)
        return dest
    except Exception as e:
        if tmp:
            try:
                os.remove(tmp)
            except OSError:
                pass
        raise ValueError(str(e) if isinstance(e, ValueError) else t('agents_fetch_failed', e=e)) from None


# ---- the OpenRouter key

def save_key(home, key):
    crypto.atomic_write(os.path.join(home, 'openrouter.key'), base64.b64encode(crypto.protect(key.encode('utf-8'))))


def load_key(home):
    try:
        with open(os.path.join(home, 'openrouter.key'), 'rb') as f:
            return crypto.unprotect(base64.b64decode(f.read())).decode('utf-8') or None
    except (OSError, ValueError):
        return None


# ---- settings and usage

def read_settings(home):
    try:
        return crypto._read(os.path.join(home, 'settings.json'))
    except (ValueError, OSError):
        return {}


def usage_today(home):
    """Requests to OpenRouter counted today (UTC); a missing, corrupt or half-renamed file is 0."""
    try:
        with open(os.path.join(home, 'agents-usage.json'), encoding='utf-8') as f:
            n = json.load(f)[datetime.datetime.now(datetime.timezone.utc).strftime('%Y-%m-%d')]['openrouter']
        return n if isinstance(n, int) and not isinstance(n, bool) else 0
    except (OSError, ValueError, KeyError, TypeError):
        return 0


# ---- running the engine

def _spawn_cmd(plugin_dir, home):  # the one seam: tests return [sys.executable, stub.py]
    p = engine_path(plugin_dir, home)
    return [p] if p else None


def _kill(proc):
    if os.name == 'nt':
        subprocess.run(['taskkill', '/T', '/F', '/PID', str(proc.pid)], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    try:
        proc.kill()
    except OSError:
        pass


def _exec(cmd, task, key, seconds, out):
    """Runs the engine with the task on stdin; progress lines go to `out` as they come, the last other line is the result."""
    env = {k: v for k, v in os.environ.items() if not k.startswith('ALETHITE_OPENROUTER_')}
    if key:
        env['ALETHITE_OPENROUTER_KEY'] = key
    try:
        proc = subprocess.Popen(cmd, stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL, env=env,
                                creationflags=getattr(subprocess, 'CREATE_NO_WINDOW', 0))
    except OSError as e:  # e.g. Windows refuses to start an unsigned exe
        return {'ok': False, 'error': t('agents_spawn_failed', e=e)}
    timed_out = []
    timer = threading.Timer(seconds, lambda: (timed_out.append(1), _kill(proc)))
    timer.daemon = True
    timer.start()
    try:
        try:
            proc.stdin.write(json.dumps(task).encode('utf-8'))
            proc.stdin.close()
        except OSError:
            pass  # it exited early: its output says why
        last = ''
        for raw in proc.stdout:
            line = raw.decode('utf-8', errors='replace').strip()
            if not line:
                continue
            try:
                j = json.loads(line)
                is_progress = isinstance(j, dict) and 'progress' in j
            except ValueError:
                is_progress = False
            if is_progress:
                if out is not None:
                    out.write(line + '\n')
                    out.flush()
            else:
                last = line
        proc.wait()
    finally:
        timer.cancel()
        proc.stdout.close()
        if proc.poll() is None:
            _kill(proc)
    if timed_out:
        return {'ok': False, 'error': t('agents_timeout', s=int(seconds))}
    try:
        res = json.loads(last)
        if not isinstance(res, dict):
            raise ValueError
        return res
    except ValueError:
        return {'ok': False, 'error': t('agents_bad_output', code=proc.returncode)}


def run(task, cwd, home, plugin_dir, out=sys.stdout):
    cfg = config(read_settings(home))
    key = load_key(home)
    backend = task.get('backend') if isinstance(task.get('backend'), str) else 'auto'
    b = pick(task.get('role'), backend, cfg, project_key(cwd), bool(key))
    if isinstance(b, Refusal):
        return {'ok': False, 'error': t(b.text_key)}
    cmd = _spawn_cmd(plugin_dir, home)
    if not cmd:
        return {'ok': False, 'error': t('agents_no_engine')}
    minutes = cfg['maxMinutes']
    seconds = int(minutes * 60)
    job = {'role': task.get('role'), 'task': task.get('task', ''), 'commands': task.get('commands') or [], 'root': os.path.abspath(cwd), 'backend': b,
           'limits': {'steps': 30, 'seconds': seconds, 'resultChars': 20000}, 'usageFile': os.path.join(home, 'agents-usage.json')}
    return _exec(cmd, job, key if b['kind'] == 'openrouter' else None, minutes * 60 + GRACE, out)


def recommendations(report):
    """{'ollama': {scout, coder}, 'openrouter': {scout, coder}} from a CheckReport; ok:false does not hide them."""
    o = {'scout': '', 'coder': ''}
    for m in ((report.get('ollama') or {}).get('models') or []):
        for role in o:
            if not o[role] and m.get(role):
                o[role] = m.get('name', '')
    r = (report.get('openrouter') or {}).get('recommend')
    r = r if isinstance(r, dict) else {}
    return {'ollama': o, 'openrouter': {k: _str(r.get(k)) for k in ('scout', 'coder')}}


def _report_text(rep):
    hw = rep.get('hardware') or {}
    gpus = ', '.join('%s %d MB' % (g.get('name'), g.get('vramMb', 0)) for g in hw.get('gpus') or []) or t('agents_report_no_gpu')
    lines = [t('agents_report_hw', gpus=gpus, ram=hw.get('ramMb', 0), cores=hw.get('cores', 0))]
    ol = rep.get('ollama')
    if ol is not None:
        if not ol.get('ok'):
            lines.append(t('agents_report_ollama_down', e=ol.get('error', '')))
        for m in ol.get('models') or []:
            lines.append(t('agents_report_model', name=m.get('name'), scout=t('agents_yes') if m.get('scout') else t('agents_no'),
                           coder=t('agents_yes') if m.get('coder') else t('agents_no'), reason=m.get('reason', '')))
    orr = rep.get('openrouter')
    if orr is not None:
        lines.append(t('agents_report_or', n=len(orr.get('free') or []), today=orr.get('today', 0)))
        if orr.get('error'):
            lines.append(t('agents_report_or_error', e=orr['error']))
    rec = recommendations(rep)
    for kind in ('ollama', 'openrouter'):
        if rec[kind]['scout'] or rec[kind]['coder']:
            lines.append(t('agents_report_rec', kind=kind, scout=rec[kind]['scout'] or '-', coder=rec[kind]['coder'] or '-'))
    return '\n'.join(lines)


def check(cwd, home, plugin_dir):
    cfg = config(read_settings(home))
    key = load_key(home)
    cmd = _spawn_cmd(plugin_dir, home)
    if not cmd:
        return {'ok': False, 'error': t('agents_no_engine')}
    job = {'ollama': {'url': cfg['ollama']['url']}, 'openrouter': {'probe': bool(key), 'models': []}, 'usageFile': os.path.join(home, 'agents-usage.json')}
    rep = _exec(cmd, job, key, CHECK_SECONDS, None)
    if rep.get('ok') is False and 'hardware' not in rep:
        return rep
    rep['report'] = _report_text(rep)
    return rep
