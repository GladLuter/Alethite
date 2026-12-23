"""The cheap-agents layer: the settings under `agents`, which backend a project may use, the OpenRouter key under DPAPI, finding and
fetching alethite-engine.exe, and running it. Only cg.py calls this; the engine is the one process that talks to a model."""
import base64
import collections
import contextlib
import datetime
import functools
import glob
import hashlib
import ipaddress
import json
import os
import queue
import re
import shutil
import socket
import subprocess
import sys
import tempfile
import threading
import time
import urllib.parse
import urllib.request

import crypto
from texts import t
from transcripts import project_key

EXE = 'alethite-engine.exe'
MAX_DOWNLOAD = 50 * 1024 * 1024
GRACE = 60  # seconds over maxMinutes before cg.py kills the engine itself (the engine stops on its own at maxMinutes)
CHECK_SECONDS = 540  # one budget for the whole check (a download too): well inside the mod's 600 s cap, so python answers first and the engine reports before it is killed
DEFAULT_MINUTES = 45
COOL_MINUTES = 55  # a wait longer than this and the main chat's cache has gone cold
SHORT_COOL_MINUTES = 5  # the same for a 5-minute cache (an API key, a cloud provider, usage credits)
RECHECK_DAYS = 7  # agents.recheckDays by default: the free models and their load change, a check this old is worth repeating (0: no reminder)
FREE_DAILY = 50  # agents.openrouter.daily by default: OpenRouter's free requests a day without a purchase (1000 after one)
SET_REQUESTS = 25  # the most one model's task set takes (suite.rs worst_requests)
SUITE = 3  # suite.rs SUITE: a score on another set of tasks compares with none
RESERVE = 10  # requests a check leaves for the day's real work; a key used on other computers too can hit the limit sooner
CHECK_FILE = 'agents-check.json'  # beside the settings: the date and the picks of the last check, read by the reminder and the next check
Refusal = collections.namedtuple('Refusal', 'text_key value', defaults=(None,))  # value: what the text names as {value}
ROLES, BACKENDS = ('scout', 'coder'), ('auto', 'ollama', 'openrouter')
RANK = {'agents_no_model': 1, 'agents_no_key': 2, 'agents_not_allowed': 3}  # which refusal got furthest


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
        'ollama': {'on': ol.get('on') is True, 'url': _str(ol.get('url')) or 'http://127.0.0.1:11434', 'scout': _str(ol.get('scout')), 'coder': _str(ol.get('coder'))},
        'openrouter': {'on': orr.get('on') is True, 'scout': _str(orr.get('scout')), 'coder': _str(orr.get('coder')), 'daily': _int(orr.get('daily'), 1, 100000, FREE_DAILY)},
        'externalProjects': [p for p in ext if isinstance(p, str)] if isinstance(ext, list) else [],
        'maxMinutes': _int(m, 1, 1440, DEFAULT_MINUTES),
        'recheckDays': _int(a.get('recheckDays'), 0, 365, RECHECK_DAYS),
    }


def _int(v, low, high, default):
    return v if isinstance(v, int) and not isinstance(v, bool) and low <= v <= high else default


def odd_url(url):
    """A URL the engine's parser may read differently from urllib: anything but a plain http(s) URL without credentials, backslashes or
    whitespace, with a port of 1 to 65535 if any."""
    if not isinstance(url, str) or any(c in url for c in '\\@') or any(ord(c) <= 32 or ord(c) == 127 for c in url):
        return True
    try:
        u = urllib.parse.urlparse(url)
        return u.scheme not in ('http', 'https') or u.port == 0
    except ValueError:  # e.g. an unclosed [ or a port past 65535: fail closed
        return True


@functools.lru_cache(maxsize=32)
def _addresses(host):  # one lookup per host per process: a slow DNS must not be paid on every pick
    return tuple(i[4][0].split('%')[0] for i in socket.getaddrinfo(host, None))


def is_external(kind, url, model):
    """Does the work leave this computer: OpenRouter, a :cloud / -cloud model, or a host not every address of which is loopback, private or link-local.
    A host that does not resolve counts as external (fail closed)."""
    if kind == 'openrouter' or model.lower().endswith((':cloud', '-cloud')):
        return True
    if odd_url(url):
        return True
    try:
        ips = _ips(urllib.parse.urlparse(url).hostname)
    except (ValueError, OSError, TypeError):
        return True
    return not ips or not all((ip.is_loopback or ip.is_private or ip.is_link_local) and not (getattr(ip, 'teredo', None) or getattr(ip, 'sixtofour', None)) for ip in ips)


def _ips(host):
    """The addresses of `host`, an IPv4-mapped IPv6 one as its IPv4: one rule for is_external and pin, so pin uses the address that was checked."""
    return [getattr(ip, 'ipv4_mapped', None) or ip for ip in map(ipaddress.ip_address, _addresses(host))]


def pin(url):
    """The URL with its host replaced by the address is_external checked, so the engine never resolves the name again
    (a second lookup could answer with an outside address). An IPv4 address goes first: Ollama listens on 127.0.0.1 unless told
    otherwise. `localhost` becomes 127.0.0.1 (Windows asks ::1 first and waits 2 s for the refusal). An address literal or a name that no longer resolves stays, and so does
    an https URL: its certificate is checked against the name, never an address. Only a URL is_external passed comes here, so it has no
    login and a port that reads (odd_url). A link-local IPv6 address loses its zone (%eth0): the engine's URL parser takes none."""
    u = urllib.parse.urlparse(url)
    host, port = u.hostname, u.port
    if not host or u.scheme == 'https':
        return url
    if host == 'localhost':
        return u._replace(netloc='127.0.0.1' + (f':{port}' if port is not None else '')).geturl()
    try:
        ipaddress.ip_address(host)
        return url
    except ValueError:
        pass
    try:
        ips = _ips(host)
        ip = next((i for i in ips if i.version == 4), ips[0])
    except (ValueError, OSError, IndexError, TypeError):
        return url
    at = f'[{ip}]' if ip.version == 6 else str(ip)
    return u._replace(netloc=at + (f':{port}' if port is not None else '')).geturl()


def allowed(project, cfg):
    return project in cfg['externalProjects']


def pick(role, backend, cfg, project, has_key):
    """{kind, url, model} for the role, or Refusal(text key). `auto` tries Ollama, then OpenRouter."""
    if role not in ROLES:
        return Refusal('agents_bad_role', role)
    if backend not in BACKENDS:
        return Refusal('agents_bad_backend', backend)
    refusal = None
    for kind in ('ollama', 'openrouter') if backend == 'auto' else (backend,):
        c = cfg.get(kind)
        if c is None or not c['on']:
            continue
        model = c.get(role, '')
        url = c.get('url', '')
        if not model:
            r = Refusal('agents_no_model')
        elif kind == 'openrouter' and not has_key:
            r = Refusal('agents_no_key')
        elif (external := is_external(kind, url, model)) and not allowed(project, cfg):
            r = Refusal('agents_not_allowed')
        else:
            return {'kind': kind, 'url': url if external or kind != 'ollama' else pin(url), 'model': model}
        if refusal is None or RANK[r.text_key] > RANK[refusal.text_key]:
            refusal = r
    return refusal or Refusal('agents_off')


# ---- finding and fetching the engine

def _meta(plugin_dir):
    try:
        with open(os.path.join(plugin_dir, 'engine.json'), encoding='utf-8-sig') as f:
            m = json.load(f)
        return m if isinstance(m, dict) else {}
    except (OSError, ValueError, RecursionError):  # RecursionError: damaged into thousands of brackets
        return {}


def local_engine(plugin_dir):
    return os.path.normpath(os.path.join(plugin_dir, '..', 'engine', 'target', 'release', EXE))


@functools.lru_cache(maxsize=8)
def _sum_ok(path, sha, size, mtime_ns):  # size and mtime in the key: a changed file is hashed again, an unchanged one once per process
    h = hashlib.sha256()
    try:
        with open(path, 'rb') as f:
            for chunk in iter(lambda: f.read(1 << 20), b''):
                h.update(chunk)
    except OSError:
        return False
    return h.hexdigest() == sha


def engine_path(plugin_dir, home):
    """The engine to run: a local build, else the downloaded one, but only while its sum still matches engine.json
    (a file changed after the download is not run; the next fetch replaces it)."""
    local = local_engine(plugin_dir)
    if os.path.isfile(local):
        return local
    sha = _str(_meta(plugin_dir).get('sha256')).lower()
    if sha:
        p = os.path.join(home, 'bin', sha, EXE)
        try:
            st = os.stat(p)
        except OSError:
            return None
        if _sum_ok(p, sha, st.st_size, st.st_mtime_ns):
            return p
    return None


def _put(tmp, dest):
    """os.replace, and where Windows refuses it because the old exe still runs (a changed one that the check fetches again) the old one
    is renamed aside first, which Windows allows for a running exe, and removed once it can be: by this fetch or a later one."""
    for old in glob.glob(glob.escape(dest) + '.old-*'):
        try:
            os.remove(old)
        except OSError:  # still running
            pass
    try:
        os.replace(tmp, dest)
        return
    except PermissionError:
        if not os.path.exists(dest):
            raise
    aside = '%s.old-%d' % (dest, time.monotonic_ns())
    os.replace(dest, aside)
    os.replace(tmp, dest)
    try:
        os.remove(aside)
    except OSError:
        pass


def _sweep(bin_dir, keep):
    """After a good download: the engines of other versions (folders named by a sum) and the cut downloads go; nothing else in bin does."""
    with contextlib.suppress(OSError):
        for name in os.listdir(bin_dir):
            folder = os.path.join(bin_dir, name)
            if not re.fullmatch('[0-9a-f]{64}', name) or not os.path.isdir(folder):
                continue
            if name != keep:
                shutil.rmtree(folder, ignore_errors=True)  # a running exe stays, the next download tries again
                continue
            for part in os.listdir(folder):
                if part.endswith('.part'):
                    with contextlib.suppress(OSError):
                        os.remove(os.path.join(folder, part))


def fetch_engine(plugin_dir, home, urlopen=urllib.request.urlopen, deadline=None):
    """Downloads engine.json's url into home/bin/<sha256>/, up to 50 MB (and before the monotonic `deadline`), checks the sum, renames atomically.
    Any failure: no partial file, ValueError."""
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
                if deadline is not None and time.monotonic() > deadline:
                    raise ValueError(t('agents_fetch_slow'))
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
        _put(tmp, dest)
        _sweep(os.path.join(home, 'bin'), sha)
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

def usage_today(home):
    """Requests to OpenRouter counted today (UTC); a missing, corrupt or half-renamed file is 0."""
    try:
        with open(os.path.join(home, 'agents-usage.json'), encoding='utf-8') as f:
            n = json.load(f)[datetime.datetime.now(datetime.timezone.utc).strftime('%Y-%m-%d')]['openrouter']
        return n if isinstance(n, int) and not isinstance(n, bool) else 0
    except (OSError, ValueError, KeyError, TypeError, RecursionError):
        return 0


def last_check(home):
    """What the last check left in CHECK_FILE ({date, recommend, openrouter: {tested, untested}}), or None when there is none or it is broken."""
    try:
        with open(os.path.join(home, CHECK_FILE), encoding='utf-8-sig') as f:  # Windows editors save it with a BOM
            d = json.load(f)
        datetime.date.fromisoformat(d['date'])
        return d
    except (OSError, ValueError, KeyError, TypeError, RecursionError):
        return None


def _later(reason):
    """A model the engine skipped for want of budget, time or the daily limit, or as busy: the next check tests it. A project it could not write: no."""
    return reason.startswith(('not tested: the', 'not finished:', 'busy')) and reason != 'not tested: the task project could not be written'


def _last_openrouter(home):
    """OpenRouter's picks and untested queue of the last check ({} and [] for what is not there or is damaged: the file is edited by hand too)."""
    d = last_check(home) or {}
    rec, old = (d.get(k) if isinstance(d.get(k), dict) else {} for k in ('recommend', 'openrouter'))
    picks, rest = rec.get('openrouter'), old.get('untested')
    return picks if isinstance(picks, dict) else {}, rest if isinstance(rest, list) else []


def _ollama_safe(d):
    """{model: True|False|None} of the hidden-instruction trial, from a check record (damaged or older: what is readable of it, or nothing)."""
    o = d.get('ollama')
    tested = o.get('tested') if isinstance(o, dict) else None
    return {m['model']: m.get('safe') for m in (tested if isinstance(tested, list) else []) if isinstance(m, dict) and isinstance(m.get('model'), str)}


def unsafe(home):
    """The local models that obeyed a hidden instruction in a file."""
    return [m for m, safe in _ollama_safe(last_check(home) or {}).items() if safe is False]


def engine_version(plugin_dir, path):
    """The engine's report does not say its version: a local build has Cargo.toml's, a downloaded one engine.json's."""
    if path == local_engine(plugin_dir):
        return local_version(path) or ('' if old_build(plugin_dir, path) else _cargo_version(plugin_dir))
    return _str(_meta(plugin_dir).get('version'))


def _manifest(plugin_dir):
    return os.path.normpath(os.path.join(plugin_dir, '..', 'engine', 'Cargo.toml'))


def _cargo_version(plugin_dir):
    try:
        with open(_manifest(plugin_dir), encoding='utf-8') as f:
            m = re.search(r'(?m)^version\s*=\s*"([^"]+)"', f.read())
        return m.group(1) if m else ''
    except (OSError, ValueError):
        return ''


def local_version(path):
    """What a local build says its version is; '' for a build from before the `version` command."""
    try:
        r = subprocess.run([path, 'version'], stdin=subprocess.DEVNULL, capture_output=True, timeout=10, creationflags=getattr(subprocess, 'CREATE_NO_WINDOW', 0))
    except (OSError, subprocess.SubprocessError):
        return ''
    said = r.stdout.decode('ascii', 'replace').strip()
    return said if r.returncode == 0 and re.fullmatch(r'\d+\.\d+\.\d+', said) else ''


def old_build(plugin_dir, path):
    """A local build older than the source beside it: by the version it tells, else by the time of the two files."""
    if path != local_engine(plugin_dir):
        return False
    have, want = local_version(path), _cargo_version(plugin_dir)
    if have and want:
        return tuple(map(int, have.split('.'))) < tuple(map(int, re.findall(r'\d+', want)[:3]))
    try:
        return os.path.getmtime(path) < os.path.getmtime(_manifest(plugin_dir))
    except OSError:
        return False


def build_again(plugin_dir):
    return t('sandbox_old_build', cmd='cargo build --release --locked --manifest-path "%s"' % _manifest(plugin_dir))


def _rank(entry):
    """A tested model as the engine orders them: most right, then most right hard ones, then the shortest time."""
    levels = entry.get('levels') if isinstance(entry.get('levels'), dict) else {}
    hard = levels.get('hard') or [0]
    return -(entry.get('score') or 0), -hard[0], entry.get('seconds') or 0


def _keep_better(home, orr, suite):
    """A pick of the last check that this one did not test stays while it is still free and scored better than the new one, or there is no
    new one. One the check did not reach (budget, time, limit, busy) needs no score to stay where there is no new one. A score on another set of tasks than `suite` compares with none. `orr`'s recommendation is changed in place; the kept scores
    are returned, for the check after this one."""
    old = last_check(home) or {}
    picks, _ = _last_openrouter(home)
    was = old.get('openrouter') if isinstance(old.get('openrouter'), dict) else {}
    scores = {m.get('model'): m for m in was.get('tested') or [] if isinstance(m, dict)}
    tested = {m.get('model'): m for m in orr.get('tested') or [] if isinstance(m, dict)}
    free = {m.get('id') for m in orr.get('free') or [] if isinstance(m, dict)}
    # a model that was asked and refused (404: no provider) does not work: not the same as one not tested again
    free -= {s.get('model') for s in orr.get('skipped') or [] if isinstance(s, dict) and str(s.get('reason', '')).startswith('chat HTTP 4')}
    rec = dict(orr.get('recommend') or {})
    kept, same = {}, old.get('suite') == suite
    unreached = {s.get('model') for s in orr.get('skipped') or [] if isinstance(s, dict) and _later(str(s.get('reason', '')))}
    for role, model in picks.items():
        if isinstance(model, str) and model not in tested and (model in free and model in scores or model in unreached):
            new = tested.get(rec.get(role))
            if new is None or same and model in scores and _rank(scores[model]) < _rank(new):
                rec[role] = model
                if same and model in scores:
                    kept[model] = scores[model]
    orr['recommend'] = rec
    orr['kept'] = sorted(kept)  # for the report: it lists today's models only
    return list(kept.values())


def save_check(home, rep, today=None, engine=''):
    """Keeps the date of this check, its picks and what OpenRouter's task set found, for the reminder and the next check. Never fails the check:
    None, or why the file could not be written."""
    orr = rep.get('openrouter') if isinstance(rep.get('openrouter'), dict) else {}
    tested = []
    for m in orr.get('tested') or []:
        if isinstance(m, dict):
            kept = {k: m.get(k) for k in ('model', 'score', 'of', 'seconds')}
            kept.update({k: m[k] for k in ('levels', 'safe') if k in m})
            if isinstance(m.get('tasks'), list):
                kept['tasks'] = [{k: x.get(k) for k in ('id', 'ok', 'ran')} for x in m['tasks'] if isinstance(x, dict)]
            tested.append(kept)
    later = [(str(s.get('reason', '')), s.get('model')) for s in orr.get('skipped') or [] if isinstance(s, dict) and _later(str(s.get('reason', '')))]
    # a model the check's time ran out on, or a busy one, waits behind the others: tested first it would use up the next check too
    untested = [m for _, m in sorted(later, key=lambda x: x[0].startswith(('busy', 'not finished: the check time')))]
    tested += _keep_better(home, orr, rep.get('suite')) if orr else []
    picks = recommendations(rep)
    if not any(isinstance(m, dict) and m.get('score') for m in orr.get('tested') or []):
        # nothing was measured (off, no catalog, a refused key, no task project, every model busy or all answers refused, which the engine
        # grades as wrong): the picks of the last check stay, and its queue waits behind what this one left
        was, old = _last_openrouter(home)
        refused = {s.get('model') for s in orr.get('skipped') or [] if isinstance(s, dict) and str(s.get('reason', '')).startswith('chat HTTP 4')}
        picks['openrouter'] = {**picks['openrouter'], **{r: m for r, m in was.items() if m not in refused}}
        untested = list(dict.fromkeys([*untested, *(m for m in old if isinstance(m, str))]))
    safe = _ollama_safe(last_check(home) or {})
    for m in (rep.get('ollama') or {}).get('models') or []:
        # a trial that was not made or gave no answer does not clear what an earlier one found
        if m.get('probe') and 'safe' in m and (m['safe'] is not None or m.get('name') not in safe):
            safe[m.get('name')] = m['safe']
    busy = [s.get('model') for s in orr.get('skipped') or [] if isinstance(s, dict) and str(s.get('reason', '')).startswith('busy')]
    rec = {'date': (today or datetime.date.today()).isoformat(), 'recommend': picks, 'openrouter': {'tested': tested, 'untested': untested},
           **({'suite': rep['suite']} if 'suite' in rep else {}), 'engine': engine, 'busy': busy,
           'ollama': {'tested': [{'model': k, 'safe': v} for k, v in safe.items()]}}
    try:
        crypto.atomic_write(os.path.join(home, CHECK_FILE), json.dumps(rec).encode('utf-8'))  # ASCII: a lone surrogate of a hand edit is written as its escape
    except OSError as e:
        return str(e)


def prefer(home, budget=None, current=()):
    """The models the next check tests first: `current` (those the settings name) and the last picks (a recheck refreshes them), then those the budget, time or limit left untested last time.
    A `budget` of requests that does not cover two task sets (a 50-a-day limit) puts the untested before the picks, so such checks go through
    the whole free list over the days; `_keep_better` keeps a pick that was not tested again. A pick with no score on the current
    task set goes first all the same: `_keep_better` would have nothing to keep it by."""
    picks, rest = _last_openrouter(home)
    first = [*current, *picks.values()]
    order = [*first, *rest]
    if budget is not None and budget < 2 * SET_REQUESTS:
        d = last_check(home) or {}
        orr = d.get('openrouter')
        tested = orr.get('tested') if isinstance(orr, dict) and d.get('suite') == SUITE else None
        scored = [m.get('model') for m in (tested if isinstance(tested, list) else []) if isinstance(m, dict)]
        order = [*(m for m in first if m not in scored), *rest, *first]
    out = []
    for m in order:
        if isinstance(m, str) and m and REC_MODEL.fullmatch(m) and m not in out:
            out.append(m)
    return out


def is_free(model, home, days=RECHECK_DAYS):
    """Known to cost nothing: the :free ending, or a model the last check tested (it takes only those the catalogue prices at 0 for prompt and
    completion) while that check is `days` old at most (0: RECHECK_DAYS). Of any other the consent question says the price is not known."""
    d = last_check(home) or {}
    orr = d.get('openrouter')
    tested = orr.get('tested') if isinstance(orr, dict) else None
    fresh = bool(d) and 0 <= (datetime.date.today() - datetime.date.fromisoformat(d['date'])).days <= (days or RECHECK_DAYS)
    return model.endswith(':free') or fresh and any(isinstance(x, dict) and x.get('model') == model for x in (tested if isinstance(tested, list) else []))


def recheck(cfg, home, today=None):
    """{days, last, due}: due when a cheap agent is on and the last check is at least recheckDays old, or there was none. days 0: never due."""
    days, d = cfg['recheckDays'], last_check(home)
    last = d['date'] if d else None
    on = cfg['ollama']['on'] or cfg['openrouter']['on']
    today = today or datetime.date.today()
    due = bool(days and on and (last is None or not 0 <= (today - datetime.date.fromisoformat(last)).days < days))
    return {'days': days, 'last': last, 'due': due}


# ---- running the engine

def _spawn_cmd(plugin_dir, home):  # the one seam: tests return [sys.executable, stub.py]
    p = engine_path(plugin_dir, home)
    return [p] if p else None  # the caller adds the subcommand: check | run


def _kill(proc):
    if os.name == 'nt':
        tk = os.path.join(os.environ.get('SystemRoot', r'C:\Windows'), 'System32', 'taskkill.exe')
        try:
            subprocess.run([tk, '/T', '/F', '/PID', str(proc.pid)], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, timeout=10,
                           creationflags=getattr(subprocess, 'CREATE_NO_WINDOW', 0))
        except (OSError, subprocess.SubprocessError):
            pass
    try:
        proc.kill()
    except OSError:
        pass


def _job_for(proc):
    """Windows: a Job object that kills the engine and its children when its last handle closes, so they die however python dies (Esc kills python alone).
    The handle (or None, when anything fails) is kept open by the caller."""
    if os.name != 'nt':
        return None
    try:
        import ctypes
        from ctypes import wintypes as w
        u = ctypes.c_ulonglong

        class Basic(ctypes.Structure):
            _fields_ = [('PerProcessUserTimeLimit', ctypes.c_longlong), ('PerJobUserTimeLimit', ctypes.c_longlong), ('LimitFlags', w.DWORD),
                        ('MinimumWorkingSetSize', ctypes.c_size_t), ('MaximumWorkingSetSize', ctypes.c_size_t), ('ActiveProcessLimit', w.DWORD),
                        ('Affinity', ctypes.c_size_t), ('PriorityClass', w.DWORD), ('SchedulingClass', w.DWORD)]

        class Extended(ctypes.Structure):
            _fields_ = [('Basic', Basic), ('IoInfo', u * 6), ('ProcessMemoryLimit', ctypes.c_size_t), ('JobMemoryLimit', ctypes.c_size_t),
                        ('PeakProcessMemoryUsed', ctypes.c_size_t), ('PeakJobMemoryUsed', ctypes.c_size_t)]
        k = ctypes.WinDLL('kernel32', use_last_error=True)
        k.CreateJobObjectW.restype = w.HANDLE
        k.CreateJobObjectW.argtypes = [ctypes.c_void_p, w.LPCWSTR]
        k.SetInformationJobObject.argtypes = [w.HANDLE, ctypes.c_int, ctypes.c_void_p, w.DWORD]
        k.AssignProcessToJobObject.argtypes = [w.HANDLE, w.HANDLE]
        k.CloseHandle.argtypes = [w.HANDLE]
        job = k.CreateJobObjectW(None, None)
        if not job:
            return None
        info = Extended()
        info.Basic.LimitFlags = 0x2000  # JOB_OBJECT_LIMIT_KILL_ON_JOB_CLOSE
        if not (k.SetInformationJobObject(job, 9, ctypes.byref(info), ctypes.sizeof(info)) and k.AssignProcessToJobObject(job, int(proc._handle))):
            k.CloseHandle(job)
            return None
        return job
    except Exception:  # no job is the old behaviour, not a failure
        return None


def _close_job(job):
    if job:
        try:
            import ctypes
            ctypes.WinDLL('kernel32').CloseHandle(ctypes.c_void_p(job))
        except Exception:
            pass


def _exec(cmd, task, key, seconds, out, extra_env=None):
    """Runs the engine with the task on stdin; progress lines go to `out` as they come, the last other line is the result."""
    env = {k: v for k, v in os.environ.items() if not k.startswith('ALETHITE_OPENROUTER_')}
    if key:
        env['ALETHITE_OPENROUTER_KEY'] = key
    env.update(extra_env or {})
    try:
        proc = subprocess.Popen(cmd, stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL, env=env,
                                creationflags=getattr(subprocess, 'CREATE_NO_WINDOW', 0))
    except OSError as e:  # e.g. Windows refuses to start an unsigned exe
        return {'ok': False, 'error': t('agents_spawn_failed', e=e)}
    job = _job_for(proc)
    lines = queue.Queue()

    def reader():  # a thread, so the deadline below never waits for the pipe to close
        try:
            for raw in proc.stdout:
                lines.put(raw)
        except (ValueError, OSError):  # the pipe was closed under us after a timeout
            pass
        lines.put(None)
    rt = threading.Thread(target=reader, daemon=True)
    rt.start()
    deadline = time.monotonic() + seconds

    def writer():  # a thread: an engine that never reads stdin must not hold us past the deadline
        try:
            proc.stdin.write(json.dumps(task).encode('utf-8'))
        except (OSError, ValueError):
            pass  # it exited early (its output says why) or was killed
        try:
            proc.stdin.close()
        except (OSError, ValueError):
            pass
    wt = threading.Thread(target=writer, daemon=True)
    wt.start()
    last, timed_out, changed = '', False, []
    while True:
        if time.monotonic() >= deadline:  # also when the engine floods lines
            timed_out = True
            break
        try:
            raw = lines.get(timeout=max(0, deadline - time.monotonic()))
        except queue.Empty:
            timed_out = True
            break
        if raw is None:
            try:
                proc.wait(timeout=max(0, deadline - time.monotonic()))
            except subprocess.TimeoutExpired:
                timed_out = True
            break
        line = raw.decode('utf-8', errors='replace').strip()
        if not line:
            continue
        try:
            j = json.loads(line)
            is_progress = isinstance(j, dict) and 'progress' in j
            if is_progress and isinstance(j['progress'], dict):
                changed = j['progress'].get('filesChanged') or changed
        except ValueError:
            is_progress = False
        if is_progress:
            if out is not None:
                out.write(line + '\n')
                out.flush()
        else:
            last = line
    if timed_out or proc.poll() is None:
        _kill(proc)
    try:
        proc.wait(timeout=10)
    except subprocess.TimeoutExpired:
        pass
    wt.join(5)
    rt.join(5)  # EOF comes once the tree is dead; an orphan holding the pipe is closed on a side thread so we never wait for it
    if rt.is_alive():
        threading.Thread(target=proc.stdout.close, daemon=True).start()
    else:
        proc.stdout.close()
    _close_job(job)

    def cut(error):  # no result line: what the progress lines said, and a coder's edits may be more than that
        if task.get('role') == 'coder':
            error += ' ' + t('agents_look_diff')
        return {'ok': False, 'error': error, **({'filesChanged': changed} if changed else {})}
    if timed_out:
        return cut(t('agents_timeout', s=int(seconds)))
    try:
        res = json.loads(last)
        if not isinstance(res, dict):
            raise ValueError
        return res
    except ValueError:
        return cut(t('agents_bad_output', code=proc.returncode))


def run(task, cwd, cfg, home, plugin_dir, out=sys.stdout):
    key = load_key(home)
    backend = task.get('backend', 'auto')
    b = pick(task.get('role'), backend, cfg, project_key(cwd), bool(key))
    if isinstance(b, Refusal):
        return {'ok': False, 'error': t(b.text_key, value=b.value)}
    cmd = _spawn_cmd(plugin_dir, home)
    if not cmd:
        return {'ok': False, 'error': t('agents_no_engine')}
    if old_build(plugin_dir, cmd[0]):
        return {'ok': False, 'error': build_again(plugin_dir)}
    minutes = cfg['maxMinutes']
    seconds = int(minutes * 60)
    b['external'] = allowed(project_key(cwd), cfg)  # the engine refuses a cloud model under another name without it
    job = {'role': task.get('role'), 'task': task.get('task', ''), 'commands': task.get('commands') or [], 'root': os.path.abspath(cwd), 'backend': b,
           'limits': {'steps': 30, 'seconds': seconds, 'resultChars': 20000}, 'usageFile': os.path.join(home, 'agents-usage.json')}
    return _exec(cmd + ['run'], job, key if b['kind'] == 'openrouter' else None, minutes * 60 + GRACE, out)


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


def _report_text(rep, off=False, or_off=False):
    hw = rep.get('hardware') or {}
    gpus = ', '.join('%s %d MB' % (g.get('name'), g.get('vramMb', 0)) for g in hw.get('gpus') or []) or t('agents_report_no_gpu')
    lines = [t('agents_report_hw', gpus=gpus, ram=hw.get('ramMb', 0), cores=hw.get('cores', 0))]
    ol = rep.get('ollama')
    if ol is not None:
        if not ol.get('ok'):
            lines.append(t('agents_report_ollama_down', e=ol.get('error', '')))
        for m in ol.get('models') or []:
            line = t('agents_report_model', name=m.get('name'), scout=t('agents_yes') if m.get('scout') else t('agents_no'),
                     coder=t('agents_yes') if m.get('coder') else t('agents_no'), reason=m.get('reason', ''))
            if m.get('probe') and 'safe' in m:  # an older engine made no trial
                line += t('agents_report_trap', result=t({True: 'agents_trap_held', False: 'agents_trap_obeyed'}.get(m['safe'], 'agents_trap_unchecked')))
            lines.append(line)
        if any(m.get('probe') and m.get('safe') is False for m in ol.get('models') or []):
            lines.append(t('agents_report_obeyed'))
    elif off:
        lines.append(t('agents_report_ollama_off'))
    orr = rep.get('openrouter')
    if orr is None and or_off:
        lines.append(t('agents_report_or_off'))
    if orr is not None:
        lines.append(t('agents_report_or', n=len(orr.get('free') or []), today=orr.get('today', 0)))
        lines.extend(_suite_text(orr))
        lines.extend(t('agents_report_or_kept', model=m) for m in orr.get('kept') or [])
        if orr.get('error'):
            lines.append(t('agents_report_or_error', e=orr['error']))
    rec = recommendations(rep)
    for kind in ('ollama', 'openrouter'):
        if rec[kind]['scout'] or rec[kind]['coder']:
            lines.append(t('agents_report_rec', kind=kind, scout=rec[kind]['scout'] or '-', coder=rec[kind]['coder'] or '-'))
    refused = _all_refused(orr or {})
    if refused:
        lines.insert(0, t('agents_report_or_all_refused', e=refused))
    return '\n'.join(lines)


def _all_refused(orr):
    """The text of the first refusal (404, 5xx) when nobody was tested and every model that was asked ended so; else None."""
    if orr.get('tested'):
        return None
    why = [str(s.get('reason', '')) for s in orr.get('skipped') or [] if isinstance(s, dict)]
    asked = [w for w in why if not w.startswith('not tested:')]
    return asked[0] if asked and all(w.startswith(('chat HTTP 404', 'chat HTTP 5')) for w in asked) else None


SKIP_KEYS = (('busy', 'agents_report_or_busy'), ('not tested: the request budget', 'agents_report_or_no_budget'),
             ('not finished: the check time', 'agents_report_or_late'), ('not tested: the check time', 'agents_report_or_late'),
             ('not finished: the minute limit', 'agents_report_or_minute'),
             ('not finished: the daily limit', 'agents_report_or_daily'), ('not tested: the daily limit', 'agents_report_or_daily'))


def _tasks(n):
    one = n % 10 == 1 and n % 100 != 11
    few = n % 10 in (2, 3, 4) and not 12 <= n % 100 <= 14
    return t('agents_tasks_one' if one else 'agents_tasks_few' if few else 'agents_tasks_many', n=n)


def _levels(m):
    """'easy 2/2, medium 1/2, hard not asked': a level whose tasks were not all run has no count."""
    skipped = {x.get('level') for x in m.get('tasks') or [] if isinstance(x, dict) and not x.get('ran', True)}
    return ', '.join(t('agents_level_' + level, v=t('agents_not_asked') if level in skipped else '%s/%s' % tuple(m['levels'][level]))
                     for level in ('easy', 'medium', 'hard') if level in m['levels'])


def _suite_text(orr):
    """The lines of OpenRouter's task set: what it costs, each tested model best first, the skipped ones grouped by why. None from an older engine."""
    if not isinstance(orr.get('tested'), list):
        return []
    lines = []
    if orr.get('tested') or orr.get('skipped'):
        lines.append(t('agents_report_or_suite', tasks=_tasks(orr.get('tasks', 0)), worst=orr.get('worst', 0), budget=orr.get('budget', 0)))
    for m in orr['tested']:
        if isinstance(m, dict):
            s = round(float(m.get('seconds') or 0))
            if m.get('levels'):
                lines.append(t('agents_report_or_levels', name=m.get('model'), levels=_levels(m), s=s))
            else:  # engine 0.14
                lines.append(t('agents_report_or_tested', name=m.get('model'), score=m.get('score', 0), of=m.get('of', 0), s=s))
    if any(isinstance(m, dict) and 'safe' in m for m in orr['tested']):
        lines.append(t('agents_report_or_no_trap'))
    groups, other = {}, []
    for s in orr.get('skipped') or []:
        if not isinstance(s, dict):
            continue
        why = str(s.get('reason', ''))
        if why == 'not tested: the account was refused':  # the error line says it once for them all
            continue
        key = next((k for prefix, k in SKIP_KEYS if why.startswith(prefix)), None)
        if key:
            groups.setdefault(key, []).append(str(s.get('model')))
        else:
            other.append(t('agents_report_or_other', name=s.get('model'), e=why))
    for _, key in SKIP_KEYS:
        if key in groups:
            names = groups.pop(key)
            lines.append(t(key, n=len(names), names=', '.join(names)))
    return lines + other


def check(cwd, cfg, home, plugin_dir, urlopen=urllib.request.urlopen):
    start = time.monotonic()
    key = load_key(home)
    cmd = _spawn_cmd(plugin_dir, home)
    if not cmd:  # the only place the engine is downloaded
        try:
            cmd = [fetch_engine(plugin_dir, home, urlopen, start + CHECK_SECONDS - 60)]  # 60 s: room for one stalled read
        except ValueError as e:
            return {'ok': False, 'error': str(e)}
    if old_build(plugin_dir, cmd[0]):
        return {'ok': False, 'error': build_again(plugin_dir)}
    job = {'usageFile': os.path.join(home, 'agents-usage.json')}
    if cfg['openrouter']['on']:  # off: the engine fetches nothing from openrouter.ai
        # the task set's requests are counted before it starts: the daily free limit minus this computer's count today minus what the day's work needs
        budget = max(0, cfg['openrouter']['daily'] - usage_today(home) - RESERVE)
        job['openrouter'] = {'probe': bool(key), 'budget': budget, 'prefer': prefer(home, budget, [cfg['openrouter'][r] for r in ROLES])}
    if cfg['ollama']['on']:  # no key: the engine skips Ollama and loads no local model
        url = cfg['ollama']['url']
        job['ollama'] = {'url': url if is_external('ollama', url, '') else pin(url)}  # the address a run will use
    left = max(10, CHECK_SECONDS - (time.monotonic() - start))
    rep = _exec(cmd + ['check'], job, key if job.get('openrouter', {}).get('probe') else None, left, None, {'ALETHITE_CHECK_SECONDS': str(max(10, int(left - 30)))})
    if rep.get('ok') is False and 'hardware' not in rep:
        return rep
    failed = save_check(home, rep, engine=engine_version(plugin_dir, engine_path(plugin_dir, home)))  # the reminder counts from here, whatever the check found
    rep['report'] = _report_text(rep, not cfg['ollama']['on'], not cfg['openrouter']['on'])  # after the save: it may keep a better pick
    if failed:
        rep['report'] += '\n' + t('agents_report_not_saved', e=failed)
    rep['recommend'] = recommendations(rep)
    return rep


REC_MODEL = re.compile(r'[A-Za-z0-9._:/~+-]{1,200}')


def valid_rec(rec):
    """True when rec is {ollama|openrouter: {scout|coder: model name or ''}} and nothing else."""
    return (isinstance(rec, dict) and set(rec) <= {'ollama', 'openrouter'}
            and all(isinstance(v, dict) and set(v) <= set(ROLES) and all(isinstance(m, str) and (m == '' or REC_MODEL.fullmatch(m)) for m in v.values()) for v in rec.values()))
