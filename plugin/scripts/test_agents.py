import hashlib
import io
import json
import os
import re
import subprocess
import sys
import tempfile
import threading
import time
import unittest
import gc
import warnings
from unittest import mock
import agents
import cg
import crypto
import texts
from agents import Refusal
from test_texts import use_lang
from transcripts import project_key

STUB = r'''
import json, os, subprocess, sys, time
mode_arg = sys.argv[1] if len(sys.argv) > 1 else None
if mode_arg not in ('check', 'run'):
    sys.stderr.write('usage: alethite-engine check|run\n')
    sys.exit(2)
raw = sys.stdin.buffer.read()
task = json.loads(raw.decode('utf-8-sig'))
if (mode_arg == 'check') == ('role' in task):
    sys.exit(3)  # the wrong kind of task for this subcommand
mode = 'check' if mode_arg == 'check' else task.get('task')
if mode == 'progress':
    print(json.dumps({'progress': {'step': 1, 'of': 3}}), flush=True)
    time.sleep(2)
    print(json.dumps({'ok': True, 'text': 'done'}), flush=True)
elif mode == 'hang':
    time.sleep(120)
elif mode == 'orphan':  # a grandchild keeps stdout open after this process is gone
    subprocess.Popen([sys.executable, '-c', 'import time; time.sleep(4)'])
    print(json.dumps({'ok': True, 'text': 'done'}), flush=True)
elif mode == 'garbage':
    print('this is not json')
elif mode == 'check':
    print(json.dumps({'_task': task, 'envKey': os.environ.get('ALETHITE_OPENROUTER_KEY'), 'budget': os.environ.get('ALETHITE_CHECK_SECONDS'), 'hardware': {'gpus': [], 'ramMb': 1, 'cores': 2},
        **({'ollama': {'ok': True, 'models': [{'name': 'q:4b', 'scout': True, 'coder': False, 'reason': 'r'}, {'name': 'q:30b', 'scout': True, 'coder': True, 'reason': 'r'}]}} if 'ollama' in task else {}),
        **({'suite': 3, 'openrouter': {'ok': False, 'error': 'limit', 'free': [], 'recommend': {'scout': 'a/b:free', 'coder': 'a/b:free'}, 'tasks': 4, 'worst': 13,
            'budget': task['openrouter'].get('budget'), 'tested': [{'model': 'a/b:free', 'score': 3, 'of': 4, 'seconds': 12.4, 'tasks': []}],
            'skipped': [{'model': 'c/d:free', 'reason': 'busy (429)'}, {'model': 'e/f:free', 'reason': 'not tested: the request budget is spent'},
                        {'model': 'g/h:free', 'reason': 'not tested: the request budget is spent'}, {'model': 'i/j:free', 'reason': 'something new'}]}}
           if 'openrouter' in task else {})}))
else:
    print(json.dumps({'ok': True, 'argv': sys.argv, 'stdin': raw.decode('utf-8'), 'envKey': os.environ.get('ALETHITE_OPENROUTER_KEY')}))
'''
KEY = 'sk-or-test-SECRET'


def settings_with(**agents_cfg):
    return {'agents': agents_cfg}


class Base(unittest.TestCase):
    def setUp(self):
        use_lang(self, 'en')
        d = tempfile.TemporaryDirectory()
        self.addCleanup(d.cleanup)
        self.tmp = d.name
        self.home = os.path.join(d.name, 'home')
        os.makedirs(self.home)
        self.stub = os.path.join(d.name, 'stub.py')
        with open(self.stub, 'w') as f:
            f.write(STUB)
        self.db = os.path.join(self.home, 'index.db')
        for name, fn in (('protect', lambda b: b), ('unprotect', lambda b: b)):  # no DPAPI in a test
            p = mock.patch.object(crypto, name, fn)
            p.start()
            self.addCleanup(p.stop)

    def settings(self, obj):
        with open(os.path.join(self.home, 'settings.json'), 'w', encoding='utf-8') as f:
            json.dump(obj, f)

    def read_settings(self):
        with open(os.path.join(self.home, 'settings.json'), encoding='utf-8') as f:
            return json.load(f)

    def cfg(self):
        return agents.config(self.read_settings())

    def stubbed(self):
        p = mock.patch.object(agents, '_spawn_cmd', lambda plugin_dir, home: [sys.executable, self.stub])
        p.start()
        self.addCleanup(p.stop)

    def cg(self, *args, stdin=None):
        out = io.TextIOWrapper(io.BytesIO(), encoding='utf-8')
        inp = io.TextIOWrapper(io.BytesIO((stdin or '').encode('utf-8')), encoding='utf-8')
        with mock.patch.object(sys, 'stdout', out), mock.patch.object(sys, 'stdin', inp):
            code = cg.main(['--db', self.db, *args])
        out.flush()
        return code, [json.loads(l) for l in out.buffer.getvalue().decode('utf-8').splitlines()]


class PolicyTest(unittest.TestCase):
    def test_is_external(self):
        self.assertTrue(agents.is_external('openrouter', '', 'x:free'))
        self.assertFalse(agents.is_external('ollama', 'http://localhost:11434', 'qwen3.5:4b'))
        self.assertFalse(agents.is_external('ollama', 'http://10.0.0.5:11434', 'qwen3.5:4b'))
        self.assertTrue(agents.is_external('ollama', 'http://8.8.8.8:11434', 'qwen3.5:4b'))
        self.assertTrue(agents.is_external('ollama', 'http://localhost:11434', 'gpt-oss:120b-cloud'))
        self.assertTrue(agents.is_external('ollama', 'http://localhost:11434', 'qwen3:cloud'))

    def test_odd_urls_are_external(self):
        for u in ('http://8.8.8.8\\@127.0.0.1:11434', 'http://u:p@127.0.0.1:11434', 'http://127.0.0.1@8.8.8.8', 'ftp://127.0.0.1', 'file:///x',
                  'http://127.0.0.1\n.evil.com', 'http://127.0.0.1 :1', 'http://127.0.0.1\x00', '127.0.0.1:11434'):
            self.assertTrue(agents.is_external('ollama', u, 'm'), u)

    def test_embedded_ipv4_is_judged_by_the_ipv4(self):
        for u in ('http://[::ffff:8.8.8.8]:1', 'http://[2001:0:4136:e378:8000:63bf:3fff:fdd2]:1', 'http://[2002:0808:0808::1]:1'):
            self.assertTrue(agents.is_external('ollama', u, 'm'), u)
        self.assertFalse(agents.is_external('ollama', 'http://[::ffff:127.0.0.1]:1', 'm'))

    def test_a_host_is_looked_up_once_per_process(self):
        agents._addresses.cache_clear()
        self.addCleanup(agents._addresses.cache_clear)
        with mock.patch.object(agents.socket, 'getaddrinfo', return_value=[(2, 1, 6, '', ('127.0.0.1', 0))]) as g:
            for _ in range(3):
                self.assertFalse(agents.is_external('ollama', 'http://slowhost:11434', 'm'))
        self.assertEqual(g.call_count, 1)

    def test_an_unresolvable_host_is_external(self):
        with mock.patch.object(agents.socket, 'getaddrinfo', side_effect=OSError('no')):
            self.assertTrue(agents.is_external('ollama', 'http://nowhere.invalid', 'm'))

    def test_config_defaults_and_bad_values(self):
        c = agents.config({})
        self.assertEqual((c['maxMinutes'], c['ollama']['on'], c['ollama']['url'], c['externalProjects']), (45, False, 'http://127.0.0.1:11434', []))
        self.assertEqual((c['recheckDays'], c['openrouter']['daily']), (7, 50))
        for bad in (-1, 366, '7', True, 2.5):
            self.assertEqual(agents.config({'agents': {'recheckDays': bad}})['recheckDays'], 7)
        for bad in (0, 100001, '1000', False):
            self.assertEqual(agents.config({'agents': {'openrouter': {'daily': bad}}})['openrouter']['daily'], 50)
        self.assertEqual(agents.config({'agents': {'recheckDays': 0, 'openrouter': {'daily': 1000}}})['recheckDays'], 0)
        self.assertEqual(agents.config({'agents': {'openrouter': {'daily': 1000}}})['openrouter']['daily'], 1000)
        for bad in (0, 1441, 'abc', True, 1.5):
            self.assertEqual(agents.config({'agents': {'maxMinutes': bad}})['maxMinutes'], 45)
        self.assertEqual(agents.config({'agents': {'maxMinutes': 90}})['maxMinutes'], 90)

    def test_recheck_is_due_after_its_days_while_an_agent_is_on(self):
        d = tempfile.TemporaryDirectory()
        self.addCleanup(d.cleanup)
        on = agents.config(settings_with(openrouter={'on': True}))
        today = agents.datetime.date(2026, 12, 15)
        self.assertEqual(agents.recheck(on, d.name, today), {'days': 7, 'last': None, 'due': True})  # never checked
        self.assertFalse(agents.recheck(agents.config({}), d.name, today)['due'])  # nothing on: nothing to recheck
        agents.save_check(d.name, {'hardware': {}}, agents.datetime.date(2026, 12, 9))
        self.assertEqual(agents.recheck(on, d.name, today), {'days': 7, 'last': '2026-12-09', 'due': False})
        agents.save_check(d.name, {'hardware': {}}, agents.datetime.date(2026, 12, 8))
        self.assertTrue(agents.recheck(on, d.name, today)['due'])
        off = agents.config(settings_with(openrouter={'on': True}, recheckDays=0))
        self.assertFalse(agents.recheck(off, d.name, today)['due'])

    def test_pick(self):
        on = agents.config(settings_with(ollama={'on': True, 'scout': 's', 'coder': ''}, openrouter={'on': True, 'scout': 'a:free', 'coder': 'a:free'}))
        orr = agents.config(settings_with(openrouter={'on': True, 'scout': 'a:free'}))
        self.assertEqual(agents.pick('scout', 'openrouter', orr, 'P', True), Refusal('agents_not_allowed'))
        orr['externalProjects'] = ['P']
        self.assertEqual(agents.pick('scout', 'auto', orr, 'P', True)['kind'], 'openrouter')
        self.assertEqual(agents.pick('scout', 'auto', orr, 'P', False), Refusal('agents_no_key'))
        self.assertEqual(agents.pick('coder', 'auto', orr, 'P', True), Refusal('agents_no_model'))
        self.assertEqual(agents.pick('scout', 'auto', on, 'P', True)['kind'], 'ollama')  # Ollama first
        self.assertEqual(agents.pick('coder', 'auto', on, 'P', True), Refusal('agents_not_allowed'))  # no coder on Ollama, OpenRouter has one but the project is not allowed: the furthest refusal wins
        self.assertEqual(agents.pick('scout', 'auto', agents.config({}), 'P', True), Refusal('agents_off'))

    def test_bad_role_and_backend_are_refused(self):
        c = agents.config(settings_with(ollama={'on': True, 'scout': 's', 'url': 'http://x'}))
        for role, backend, key in (('on', 'auto', 'agents_bad_role'), (None, 'auto', 'agents_bad_role'), ('url', 'ollama', 'agents_bad_role'),
                                   ('scout', 'maxMinutes', 'agents_bad_backend'), ('scout', ['a'], 'agents_bad_backend')):
            self.assertEqual(agents.pick(role, backend, c, 'P', False), Refusal(key, role if key == 'agents_bad_role' else backend))
        for k in ('agents_bad_role', 'agents_bad_backend'):
            for lang in ('en', 'ru', 'uk'):
                self.assertIn(k, texts.TABLES[lang])

    def test_a_local_ollama_url_is_pinned_to_the_checked_address(self):
        with mock.patch.object(agents, '_addresses', lambda h: {'box.lan': ('192.168.1.7',), 'six.lan': ('::1',), 'both.lan': ('::1', '127.0.0.1')}[h]):
            self.assertEqual(agents.pin('http://box.lan:11434/api'), 'http://192.168.1.7:11434/api')
            self.assertEqual(agents.pin('http://six.lan:11434'), 'http://[::1]:11434')
            self.assertEqual(agents.pin('http://both.lan:11434'), 'http://127.0.0.1:11434')  # Ollama listens on IPv4 by default
            self.assertEqual(agents.pin('http://localhost:11434'), 'http://127.0.0.1:11434')  # Windows asks ::1 first and waits 2 s for its refusal
            self.assertEqual(agents.pin('http://127.0.0.1:11434'), 'http://127.0.0.1:11434')
            self.assertEqual(agents.pin('https://box.lan/ollama'), 'https://box.lan/ollama')  # its certificate names box.lan, not the address
            self.assertEqual(agents.pin('http://box.lan'), 'http://192.168.1.7')
            c = agents.config(settings_with(ollama={'on': True, 'scout': 's', 'url': 'http://box.lan:11434'}))
            self.assertEqual(agents.pick('scout', 'ollama', c, 'P', False)['url'], 'http://192.168.1.7:11434')

    def test_a_port_out_of_range_is_external_and_pick_does_not_fail_on_it(self):
        for u in ('http://box.lan:99999', 'http://127.0.0.1:0', 'http://127.0.0.1:65536'):
            self.assertTrue(agents.odd_url(u), u)
            self.assertTrue(agents.is_external('ollama', u, 'm'), u)
            c = agents.config(settings_with(ollama={'on': True, 'scout': 's', 'url': u}))
            self.assertEqual(agents.pick('scout', 'ollama', c, 'P', False), Refusal('agents_not_allowed'))
        self.assertFalse(agents.odd_url('http://127.0.0.1:65535'))

    def test_unparseable_urls_are_external(self):
        for u in ('http://[127.0.0.1]', 'http://[::1'):
            self.assertTrue(agents.is_external('ollama', u, 'm'), u)

    def test_a_cloud_model_on_local_ollama_needs_permission(self):
        c = agents.config(settings_with(ollama={'on': True, 'scout': 'qwen3:cloud'}))
        self.assertEqual(agents.pick('scout', 'ollama', c, 'P', False), Refusal('agents_not_allowed'))
        c['externalProjects'] = ['P']
        self.assertEqual(agents.pick('scout', 'ollama', c, 'P', False)['model'], 'qwen3:cloud')


class RunTest(Base):
    def setUp(self):
        super().setUp()
        self.stubbed()
        self.cwd = os.path.join(self.tmp, 'proj')
        os.makedirs(self.cwd)
        agents.save_key(self.home, KEY)
        self.settings(settings_with(openrouter={'on': True, 'scout': 'a:free', 'coder': 'a:free'}, externalProjects=[project_key(self.cwd)]))

    def run_task(self, task='echo', out=None):
        return agents.run({'role': 'scout', 'task': task, 'commands': [], 'backend': 'openrouter'}, self.cwd, self.cfg(), self.home, self.tmp, out or io.StringIO())

    def test_the_key_is_in_the_env_only_and_the_limits_are_set(self):
        r = self.run_task()
        self.assertEqual(r['envKey'], KEY)
        self.assertNotIn(KEY, json.dumps(r['argv']) + r['stdin'])
        job = json.loads(r['stdin'])
        self.assertEqual(job['limits'], {'steps': 30, 'seconds': 2700, 'resultChars': 20000})
        self.assertEqual(job['backend'], {'kind': 'openrouter', 'url': '', 'model': 'a:free', 'external': True})
        self.assertEqual(job['usageFile'], os.path.join(self.home, 'agents-usage.json'))

    def test_a_refusal_does_not_start_the_engine(self):
        self.settings(settings_with(openrouter={'on': True, 'scout': 'a:free'}))  # the project is not allowed
        r = self.run_task()
        self.assertEqual((r['ok'], r['error']), (False, texts.t('agents_not_allowed')))

    def test_progress_arrives_before_the_end(self):
        class Out(io.StringIO):
            def flush(self):
                super().flush()
                self.times.append(time.time())
        out = Out()
        out.times = []
        t0 = time.time()
        r = self.run_task('progress', out)
        self.assertEqual(json.loads(out.getvalue()), {'progress': {'step': 1, 'of': 3}})
        self.assertLess(out.times[0] - t0, time.time() - t0 - 1)  # at least a second before the engine ended
        self.assertEqual(r['text'], 'done')

    @unittest.skipUnless(os.name == 'nt', 'Job objects are Windows')
    def test_the_engine_dies_with_python_even_without_taskkill(self):
        import ctypes
        pidfile = os.path.join(self.tmp, 'pid.txt')
        sleeper = os.path.join(self.tmp, 'sleeper.py')
        with open(sleeper, 'w') as f:
            f.write('import os, time\nopen(%r, "w").write(str(os.getpid()))\ntime.sleep(120)\n' % pidfile)
        parent = subprocess.Popen([sys.executable, '-c', 'import sys; sys.path.insert(0, %r); import agents; agents._exec([sys.executable, %r], {}, None, 120, None)' % (os.path.dirname(os.path.abspath(__file__)), sleeper)])
        self.addCleanup(parent.wait)
        self.addCleanup(parent.kill)  # runs first: a failed read of the pid file must not wait 120 s
        deadline = time.time() + 20
        while time.time() < deadline and not (os.path.isfile(pidfile) and os.path.getsize(pidfile)):
            time.sleep(0.1)
        with open(pidfile) as f:
            pid = int(f.read())
        k = ctypes.WinDLL('kernel32', use_last_error=True)
        k.OpenProcess.restype = ctypes.c_void_p
        h = k.OpenProcess(0x1000, False, pid)
        self.assertTrue(h)
        self.addCleanup(k.CloseHandle, ctypes.c_void_p(h))

        def alive():
            code = ctypes.c_ulong()
            k.GetExitCodeProcess(ctypes.c_void_p(h), ctypes.byref(code))
            return code.value == 259
        self.assertTrue(alive())
        parent.kill()  # TerminateProcess: no taskkill /T, no cleanup of ours runs
        end = time.time() + 5
        while alive() and time.time() < end:
            time.sleep(0.1)
        self.assertFalse(alive())

    def test_a_hanging_engine_is_killed(self):
        cfg = agents.config(self.read_settings())
        cfg['maxMinutes'] = 0.02
        with mock.patch.object(agents, 'config', return_value=cfg), mock.patch.object(agents, 'GRACE', 0):
            t0 = time.time()
            r = self.run_task('hang')
        self.assertLess(time.time() - t0, 30)
        self.assertEqual(r['ok'], False)
        self.assertIn('stopped', r['error'])

    def test_a_run_cut_from_outside_names_the_changed_files_and_tells_to_look(self):
        line = "print('{\"progress\": {\"step\": 2, \"of\": 30, \"filesChanged\": [\"a.py\"]}}', flush=True)\n"
        for body, key in ((line + 'import time\ntime.sleep(60)\n', 'agents_timeout'), (line, 'agents_bad_output')):
            self.own_stub(body)
            self.short_deadline()
            for role in ('coder', 'scout'):
                r = agents.run({'role': role, 'task': 'x', 'commands': [], 'backend': 'openrouter'}, self.cwd, self.cfg(), self.home, self.tmp, io.StringIO())
                self.assertEqual((r['ok'], r['filesChanged']), (False, ['a.py']), key)
                self.assertEqual(r['error'].endswith(texts.t('agents_look_diff')), role == 'coder', r)

    def test_bad_role_and_backend_through_run_and_cg(self):
        for task, key, v in (({'role': 'on'}, 'agents_bad_role', 'on'), ({'role': 'scout', 'backend': 'maxMinutes'}, 'agents_bad_backend', 'maxMinutes')):
            r = agents.run(task, self.cwd, self.cfg(), self.home, self.tmp, io.StringIO())
            self.assertEqual((r['ok'], r['error']), (False, texts.t(key, value=v)))
        code, out = self.cg('agents-run', '--cwd', self.cwd, stdin=json.dumps({'role': 'on'}))
        self.assertEqual(out[-1]['error'], texts.t('agents_bad_role', value='on'))

    def own_stub(self, body):
        path = os.path.join(self.tmp, 'own.py')
        with open(path, 'w') as f:
            f.write(body)
        p = mock.patch.object(agents, '_spawn_cmd', lambda plugin_dir, home: [sys.executable, path])
        p.start()
        self.addCleanup(p.stop)

    def short_deadline(self):
        cfg = agents.config(self.read_settings())
        cfg['maxMinutes'] = 0.03
        for p in (mock.patch.object(agents, 'config', return_value=cfg), mock.patch.object(agents, 'GRACE', 0)):
            p.start()
            self.addCleanup(p.stop)

    def test_a_flooding_engine_times_out(self):
        self.own_stub("while True:\n    print('x', flush=True)\n")
        self.short_deadline()
        t0 = time.time()
        r = self.run_task()
        self.assertLess(time.time() - t0, 8)
        self.assertEqual(r['ok'], False)

    def test_an_engine_that_never_reads_stdin_times_out(self):
        self.own_stub('import time\ntime.sleep(60)\n')
        self.short_deadline()
        t0 = time.time()
        r = self.run_task('x' * (3 * 1024 * 1024))
        self.assertLess(time.time() - t0, 8)
        self.assertEqual(r['ok'], False)

    def test_no_resource_warning_after_a_timeout(self):
        self.short_deadline()
        with warnings.catch_warnings(record=True) as w:
            warnings.simplefilter('always')
            self.run_task('hang')
            gc.collect()
        self.assertEqual([str(x.message) for x in w if x.category is ResourceWarning], [])

    def test_the_output_reader_ends_quietly_when_its_pipe_is_closed(self):
        class Stdout:  # one line, then the pipe is closed under the reader
            def __iter__(self):
                yield b'{"ok": true, "text": "done"}\n'
                raise ValueError('I/O operation on closed file.')

            def close(self):
                pass
        proc = mock.Mock(stdout=Stdout(), returncode=0)
        proc.poll.return_value = 0
        proc.wait.return_value = 0
        with mock.patch.object(agents.subprocess, 'Popen', return_value=proc), mock.patch.object(agents, '_kill'), \
                mock.patch.object(threading, 'excepthook') as hook:
            r = agents._exec(['engine'], {}, None, 5, None)
        self.assertFalse(hook.called, hook.call_args)
        self.assertEqual(r, {'ok': True, 'text': 'done'})

    def test_the_subcommand_reaches_the_engine(self):
        self.assertEqual(self.run_task()['argv'][1:], ['run'])
        self.assertEqual(agents.check(self.cwd, self.cfg(), self.home, self.tmp)['hardware']['cores'], 2)

    def test_a_child_holding_stdout_does_not_outlive_the_deadline(self):
        cfg = agents.config(self.read_settings())
        cfg['maxMinutes'] = 0.03
        with mock.patch.object(agents, 'config', return_value=cfg), mock.patch.object(agents, 'GRACE', 0):
            t0 = time.time()
            r = self.run_task('orphan')
        self.assertLess(time.time() - t0, 10)
        self.assertEqual(r['ok'], False)

    def test_taskkill_is_the_system_one_and_hidden(self):
        proc = mock.Mock(pid=5)
        with mock.patch.object(agents.os, 'name', 'nt'), mock.patch.object(agents.subprocess, 'run') as run:
            agents._kill(proc)
        cmd, kw = run.call_args
        self.assertTrue(cmd[0][0].lower().endswith(os.path.join('system32', 'taskkill.exe')))
        self.assertTrue(os.path.isabs(cmd[0][0]))
        self.assertEqual(kw['timeout'], 10)
        self.assertEqual(kw['creationflags'], getattr(agents.subprocess, 'CREATE_NO_WINDOW', 0))

    def test_check_probes_openrouter_only_when_it_is_on(self):
        self.settings(settings_with(openrouter={'on': False}))
        rep = agents.check(self.cwd, self.cfg(), self.home, self.tmp)
        self.assertNotIn('openrouter', rep['_task'])  # off: the engine fetches nothing from openrouter.ai
        self.assertIsNone(rep['envKey'])
        self.assertIn(texts.t('agents_report_or_off'), rep['report'])
        self.settings(settings_with(openrouter={'on': True}))
        rep = agents.check(self.cwd, self.cfg(), self.home, self.tmp)
        self.assertTrue(rep['_task']['openrouter']['probe'])
        self.assertEqual(rep['envKey'], KEY)
        self.assertNotIn(texts.t('agents_report_or_off'), rep['report'])
        agents.save_key(self.home, '')  # no key: the key is not passed and the probe is off
        self.assertEqual(agents.check(self.cwd, self.cfg(), self.home, self.tmp)['_task']['openrouter']['probe'], False)

    def day_count(self, n):
        day = agents.datetime.datetime.now(agents.datetime.timezone.utc).strftime('%Y-%m-%d')
        with open(os.path.join(self.home, 'agents-usage.json'), 'w') as f:
            json.dump({day: {'openrouter': n}}, f)

    def test_the_request_budget_is_the_daily_limit_minus_today_and_a_reserve(self):
        self.day_count(12)
        self.assertEqual(agents.check(self.cwd, self.cfg(), self.home, self.tmp)['_task']['openrouter']['budget'], 50 - 12 - 10)
        self.settings(settings_with(openrouter={'on': True, 'daily': 1000}))
        self.assertEqual(agents.check(self.cwd, self.cfg(), self.home, self.tmp)['_task']['openrouter']['budget'], 1000 - 12 - 10)
        self.day_count(45)  # past the reserve: nothing to spend, never a negative budget
        self.settings(settings_with(openrouter={'on': True}))
        self.assertEqual(agents.check(self.cwd, self.cfg(), self.home, self.tmp)['_task']['openrouter']['budget'], 0)

    def test_the_check_asks_ollama_where_a_run_will(self):
        def asked(url):
            self.settings(settings_with(ollama={'on': True, 'url': url}))
            return agents.check(self.cwd, self.cfg(), self.home, self.tmp)['_task']['ollama']['url']

        self.assertEqual(asked('http://localhost:11434'), 'http://127.0.0.1:11434')  # an Ollama on ::1 only fails here, not at every run
        self.assertEqual(asked('http://8.8.8.8:11434'), 'http://8.8.8.8:11434')

    def test_check_keeps_its_date_and_picks_and_the_next_one_starts_with_them(self):
        self.assertEqual(agents.check(self.cwd, self.cfg(), self.home, self.tmp)['_task']['openrouter']['prefer'], ['a:free'])  # the models of the settings
        last = agents.last_check(self.home)
        self.assertEqual(last['date'], agents.datetime.date.today().isoformat())
        self.assertEqual(last['recommend']['openrouter'], {'scout': 'a/b:free', 'coder': 'a/b:free'})
        self.assertEqual(last['openrouter'], {'tested': [{'model': 'a/b:free', 'score': 3, 'of': 4, 'seconds': 12.4, 'tasks': []}], 'untested': ['e/f:free', 'g/h:free', 'c/d:free']})  # the busy one last
        # 50 a day does not cover two sets: the untested queue first, the picks after, no repeats
        self.assertEqual(agents.check(self.cwd, self.cfg(), self.home, self.tmp)['_task']['openrouter']['prefer'], ['a:free', 'e/f:free', 'g/h:free', 'c/d:free', 'a/b:free'])
        self.assertEqual(agents.prefer(self.home), ['a/b:free', 'e/f:free', 'g/h:free', 'c/d:free'])  # with room for two, the picks first

    def test_models_left_for_time_or_the_daily_limit_wait_too_and_a_check_that_found_nothing_keeps_the_queue(self):
        skipped = [{'model': m, 'reason': r} for m, r in (('t/a:free', 'not tested: the check time is spent'), ('t/b:free', 'not tested: the daily limit is spent'),
                                                          ('t/c:free', 'not finished: the check time is spent'), ('t/d:free', 'not finished: the daily limit is spent'),
                                                          ('t/e:free', 'not tested: the task project could not be written'), ('t/f:free', 'something new'))]
        agents.save_check(self.home, {'openrouter': {'tested': [], 'skipped': skipped, 'recommend': {'scout': 'p/q:free', 'coder': ''}}})
        self.assertEqual(agents.last_check(self.home)['openrouter']['untested'], ['t/a:free', 't/b:free', 't/d:free', 't/c:free'])  # one the time ran out on goes last
        agents.save_check(self.home, {'hardware': {}, 'openrouter': {'ok': False, 'error': 'no network'}})  # the catalog did not open
        agents.save_check(self.home, {'hardware': {}})  # OpenRouter off
        last = agents.last_check(self.home)
        self.assertEqual((last['openrouter']['untested'], last['recommend']['openrouter']), (['t/a:free', 't/b:free', 't/d:free', 't/c:free'], {'scout': 'p/q:free', 'coder': ''}))
        self.assertEqual(agents.prefer(self.home), ['p/q:free', 't/a:free', 't/b:free', 't/d:free', 't/c:free'])

    def test_a_model_stopped_by_the_minute_limit_waits_in_its_place_with_its_own_line(self):
        orr = {'tasks': 6, 'tested': [], 'skipped': [{'model': 'm/a:free', 'reason': 'not finished: the minute limit'}, {'model': 'm/b:free', 'reason': 'busy (429)'}]}
        agents.save_check(self.home, {'openrouter': orr})
        self.assertEqual(agents.last_check(self.home)['openrouter']['untested'], ['m/a:free', 'm/b:free'])
        self.assertIn(texts.t('agents_report_or_minute', n=1, names='m/a:free'), agents._report_text({'openrouter': orr}))

    def test_a_check_that_measured_nothing_keeps_the_picks_and_queues_its_own_first(self):
        free = [{'id': 'p/q:free'}]
        agents.save_check(self.home, {'openrouter': {'free': free, 'tested': [{'model': 'p/q:free', 'score': 6, 'of': 6}],
                                                     'skipped': [{'model': 't/old:free', 'reason': 'not tested: the request budget is spent'},
                                                                 {'model': 't/a:free', 'reason': 'not tested: the request budget is spent'}], 'recommend': {'scout': 'p/q:free'}}})
        for why in ('not tested: the task project could not be written', 'chat failed: connection reset'):  # nothing measured, the catalog lost since
            agents.save_check(self.home, {'openrouter': {'free': [], 'tested': [], 'skipped': [{'model': 'z/z:free', 'reason': why}], 'recommend': {}}})
            last = agents.last_check(self.home)
            self.assertEqual((last['recommend']['openrouter']['scout'], last['openrouter']['untested']), ('p/q:free', ['t/old:free', 't/a:free']))
        agents.save_check(self.home, {'openrouter': {'tested': [], 'skipped': [{'model': 't/a:free', 'reason': 'not tested: the daily limit is spent'},
                                                                               {'model': 't/new:free', 'reason': 'not tested: the daily limit is spent'}]}})
        last = agents.last_check(self.home)
        self.assertEqual((last['recommend']['openrouter']['scout'], last['openrouter']['untested']), ('p/q:free', ['t/a:free', 't/new:free', 't/old:free']))

    def test_a_pick_that_got_every_task_wrong_is_no_pick_any_more(self):  # a request that failed is a skipped model, not a score of 0
        old = {'date': '2026-12-01', 'recommend': {'openrouter': {'scout': 'p/s:free', 'coder': 'p/c:free'}}, 'openrouter': {'tested': [], 'untested': ['u/1:free']}}
        with open(os.path.join(self.home, agents.CHECK_FILE), 'w', encoding='utf-8') as f:
            json.dump(old, f)
        agents.save_check(self.home, {'openrouter': {'tested': [{'model': m, 'score': 0, 'of': 6} for m in ('p/s:free', 'u/1:free')], 'skipped': [], 'recommend': {}}})
        last = agents.last_check(self.home)
        self.assertEqual((last['recommend']['openrouter']['scout'], last['openrouter']['untested']), ('', []))

    def test_a_pick_the_check_did_not_reach_stays_while_others_were_tested(self):
        with open(os.path.join(self.home, agents.CHECK_FILE), 'w', encoding='utf-8') as f:
            json.dump({'date': '2026-12-01', 'recommend': {'openrouter': {'scout': 'p/s:free', 'coder': 'p/c:free'}}}, f)
        for why in ('not tested: the request budget is spent', 'not finished: the check time is spent', 'busy (429)'):
            agents.save_check(self.home, {'openrouter': {'tested': [{'model': 'p/s:free', 'score': 4, 'of': 6}], 'recommend': {'scout': 'p/s:free'},
                                                         'skipped': [{'model': 'p/c:free', 'reason': why}]}})
            self.assertEqual(agents.last_check(self.home)['recommend']['openrouter'], {'scout': 'p/s:free', 'coder': 'p/c:free'}, why)

    def test_a_result_that_cannot_be_saved_is_said_in_the_report(self):
        path = os.path.join(self.home, agents.CHECK_FILE)
        self.assertNotIn('agents-check', agents.check(self.cwd, self.cfg(), self.home, self.tmp)['report'])
        os.chmod(path, 0o444)
        self.addCleanup(os.chmod, path, 0o666)
        rep = agents.check(self.cwd, self.cfg(), self.home, self.tmp)
        self.assertIn(texts.t('agents_report_not_saved', e='')[:20], rep['report'])
        self.assertIn('agents-check.json', rep['report'])

    def test_a_busy_model_waits_behind_the_others(self):
        skipped = [{'model': 'b/b:free', 'reason': 'busy (429)'}, {'model': 'n/n:free', 'reason': 'not tested: the request budget is spent'}]
        agents.save_check(self.home, {'openrouter': {'tested': [{'model': 'p/q:free', 'score': 1, 'of': 6}], 'skipped': skipped}})
        self.assertEqual(agents.last_check(self.home)['openrouter']['untested'], ['n/n:free', 'b/b:free'])

    def test_a_check_file_with_a_bom_or_nested_too_deep(self):
        path = os.path.join(self.home, agents.CHECK_FILE)
        with open(path, 'w', encoding='utf-8-sig') as f:
            json.dump({'date': '2026-12-01', 'recommend': {'openrouter': {'scout': 'p/q:free'}}}, f)
        self.assertEqual(agents.prefer(self.home), ['p/q:free'])
        deep = '[' * 100000 + ']' * 100000
        for name in (agents.CHECK_FILE, 'agents-usage.json', 'engine.json', 'settings.json'):
            with open(os.path.join(self.home, name), 'w') as f:
                f.write(deep)
        self.assertIsNone(agents.last_check(self.home))
        self.assertEqual(agents.usage_today(self.home), 0)
        self.assertEqual(agents._meta(self.home), {})
        with self.assertRaises(crypto.SettingsBroken):
            crypto._read(os.path.join(self.home, 'settings.json'))

    def test_a_lone_surrogate_in_a_hand_edited_pick_never_fails_the_check(self):
        with open(os.path.join(self.home, agents.CHECK_FILE), 'w') as f:
            f.write('{"date":"2026-12-01","recommend":{"openrouter":{"scout":"a\\ud800"}},"openrouter":{"untested":["b\\ud800"]},"ollama":{"tested":[{"model":"c\\ud800","safe":false}]}}')
        agents.save_check(self.home, {'hardware': {}})
        self.assertEqual(agents.last_check(self.home)['date'], agents.datetime.date.today().isoformat())

    def test_the_models_of_the_settings_are_tested_first(self):
        agents.save_check(self.home, {'openrouter': {'tested': [{'model': 'p/q:free', 'score': 6, 'of': 6}],
                                                     'skipped': [{'model': 't/a:free', 'reason': 'not tested: the request budget is spent'}], 'recommend': {'scout': 'p/q:free'}}})
        self.settings(settings_with(openrouter={'on': True, 'scout': 's/s:free', 'coder': 'c/c:free'}))
        prefer = agents.check(self.cwd, dict(self.cfg(), openrouter=dict(self.cfg()['openrouter'], daily=1000)), self.home, self.tmp)['_task']['openrouter']['prefer']
        self.assertEqual(prefer[:4], ['s/s:free', 'c/c:free', 'p/q:free', 't/a:free'])

    def test_a_refused_key_keeps_the_queue_and_the_picks(self):
        agents.save_check(self.home, {'openrouter': {'free': [{'id': 'p/q:free'}], 'tested': [{'model': 'p/q:free', 'score': 6, 'of': 6}],
                                                     'skipped': [{'model': 't/a:free', 'reason': 'not tested: the request budget is spent'}], 'recommend': {'scout': 'p/q:free'}}})
        agents.save_check(self.home, {'openrouter': {'ok': False, 'error': 'chat HTTP 401: No auth', 'free': [{'id': 'p/q:free'}], 'tested': [], 'skipped': [], 'recommend': {}}})
        last = agents.last_check(self.home)
        self.assertEqual((last['openrouter']['untested'], last['recommend']['openrouter']['scout']), (['t/a:free'], 'p/q:free'))

    def test_models_behind_a_refused_key_wait_and_are_not_listed_one_by_one(self):
        orr = {'tasks': 6, 'tested': [{'model': 'a:free', 'score': 6, 'of': 6}], 'skipped': [{'model': 'b:free', 'reason': 'not tested: the account was refused'}]}
        agents.save_check(self.home, {'openrouter': orr})
        self.assertEqual(agents.last_check(self.home)['openrouter']['untested'], ['b:free'])
        self.assertNotIn('b:free', agents._report_text({'openrouter': orr}))

    def test_when_every_model_refuses_the_report_says_so_on_top(self):
        orr = {'tasks': 6, 'tested': [], 'skipped': [{'model': 'a:free', 'reason': 'chat HTTP 404: No endpoints found'},
                                                     {'model': 'b:free', 'reason': 'not tested: the request budget is spent'}]}
        top = texts.t('agents_report_or_all_refused', e='chat HTTP 404: No endpoints found')
        self.assertEqual(agents._report_text({'openrouter': orr}).split('\n')[0], top)
        for other in ('busy (429)', 'not finished: the check time is spent'):
            orr['skipped'][1]['reason'] = other
            self.assertNotIn(top, agents._report_text({'openrouter': orr}))

    def test_a_worse_model_never_replaces_a_better_pick_that_was_not_tested(self):
        def rep(model, right, free=('a/a:free', 'b/b:free')):
            tested = [{'model': model, 'score': right, 'of': 6, 'seconds': 5, 'levels': {'hard': [right - 4, 2]}}]
            return {'openrouter': {'free': [{'id': m} for m in free], 'tested': tested, 'skipped': [], 'recommend': {'scout': model, 'coder': model}}}

        pick = lambda: agents.last_check(self.home)['recommend']['openrouter']['scout']
        agents.save_check(self.home, rep('a/a:free', 6))
        worse = rep('b/b:free', 4)
        agents.save_check(self.home, worse)
        self.assertEqual((pick(), worse['openrouter']['recommend']['scout']), ('a/a:free', 'a/a:free'))  # the report says the same
        agents.save_check(self.home, rep('b/b:free', 4))  # its score is kept for the check after
        self.assertEqual(pick(), 'a/a:free')
        agents.save_check(self.home, rep('b/b:free', 4, ('b/b:free',)))  # gone from the free list: the new one
        self.assertEqual(pick(), 'b/b:free')
        agents.save_check(self.home, rep('a/a:free', 5))
        self.assertEqual(pick(), 'a/a:free')  # a better one does replace

    def test_a_kept_pick_is_recommended_with_its_reason(self):
        def rep(model, right):
            return {'openrouter': {'free': [{'id': 'a/a:free'}, {'id': 'b/b:free'}], 'tested': [{'model': model, 'score': right, 'of': 6}], 'skipped': [], 'recommend': {'scout': model, 'coder': model}}}

        first = rep('a/a:free', 6)
        agents.save_check(self.home, first)
        line = texts.t('agents_report_or_kept', model='a/a:free')
        self.assertNotIn(line, agents._report_text(first))
        worse = rep('b/b:free', 4)
        agents.save_check(self.home, worse)
        self.assertEqual(agents._report_text(worse).split('\n').count(line), 1)

    def test_a_score_on_another_set_of_tasks_compares_with_none(self):
        def rep(suite, model, right):
            tested = [{'model': model, 'score': right, 'of': 6, 'seconds': 5}] if model else []
            return {'suite': suite, 'openrouter': {'free': [{'id': 'a/a:free'}, {'id': 'b/b:free'}], 'tested': tested, 'skipped': [{'model': 'c', 'reason': 'busy (429)'}],
                                                   'recommend': {'scout': model} if model else {}}}

        last = lambda: agents.last_check(self.home)
        agents.save_check(self.home, rep(2, 'a/a:free', 6))
        agents.save_check(self.home, rep(3, None, 0))  # nobody new to take its place: the pick stays, its old score does not
        self.assertEqual((last()['recommend']['openrouter']['scout'], last()['openrouter']['tested']), ('a/a:free', []))
        agents.save_check(self.home, rep(2, 'a/a:free', 6))
        agents.save_check(self.home, rep(3, 'b/b:free', 4))
        self.assertEqual(last()['recommend']['openrouter']['scout'], 'b/b:free')

    def test_a_pick_with_no_score_on_the_current_tasks_is_tested_first(self):
        def saved(suite, tested):
            agents.save_check(self.home, {'suite': suite, 'openrouter': {'free': [{'id': 'p/best:free'}], 'tested': tested, 'skipped': [{'model': 'q/weak:free', 'reason': 'not tested: the request budget is spent'}],
                                                                         'recommend': {'scout': 'p/best:free'}}})
            return agents.prefer(self.home, 40)

        scored = [{'model': 'p/best:free', 'score': 5, 'of': 6}]
        self.assertEqual(saved(agents.SUITE, scored), ['q/weak:free', 'p/best:free'])
        self.assertEqual(saved(agents.SUITE - 1, scored), ['p/best:free', 'q/weak:free'])
        self.assertEqual(saved(agents.SUITE, []), ['p/best:free', 'q/weak:free'])

    def test_the_numbers_of_the_task_set_are_those_of_the_engine(self):
        with open(os.path.join(os.path.dirname(os.path.abspath(__file__)), '..', '..', 'engine', 'src', 'suite.rs'), encoding='utf-8') as f:
            rs = f.read()
        self.assertEqual(agents.SUITE, int(re.search(r'pub const SUITE: u32 = (\d+)', rs).group(1)))
        tasks = rs[rs.index('const TASKS'):rs.index('pub fn worst_requests')]
        self.assertEqual(agents.SET_REQUESTS, sum(map(int, re.findall(r'\bsteps: (\d+)', tasks))))

    def test_a_pick_that_answers_404_is_not_kept(self):
        def rep(tested, skipped, rec):
            return {'suite': 3, 'openrouter': {'free': [{'id': 'p/best:free'}, {'id': 'q/ok:free'}], 'tested': tested, 'skipped': skipped, 'recommend': rec}}

        agents.save_check(self.home, rep([{'model': 'p/best:free', 'score': 6, 'of': 6}], [], {'scout': 'p/best:free'}))
        again = rep([{'model': 'q/ok:free', 'score': 3, 'of': 6}], [{'model': 'p/best:free', 'reason': 'chat HTTP 404: No endpoints found'}], {'scout': 'q/ok:free'})
        agents.save_check(self.home, again)
        self.assertEqual(agents.last_check(self.home)['recommend']['openrouter']['scout'], 'q/ok:free')

    def test_a_check_from_the_future_makes_no_model_free(self):
        day = agents.datetime.date.today() + agents.datetime.timedelta(days=400)
        agents.save_check(self.home, {'openrouter': {'tested': [{'model': 'z/paid-now', 'score': 6, 'of': 6}]}}, day)
        self.assertFalse(agents.is_free('z/paid-now', self.home))

    def test_a_broken_check_file_is_no_check(self):
        with open(os.path.join(self.home, agents.CHECK_FILE), 'w') as f:
            f.write('{"date": "yesterday"}')
        self.assertIsNone(agents.last_check(self.home))
        self.assertEqual(agents.prefer(self.home), [])
        with open(os.path.join(self.home, agents.CHECK_FILE), 'w') as f:
            json.dump({'date': '2026-12-01', 'recommend': {'openrouter': {'scout': 'bad name;rm'}}, 'openrouter': {'untested': 'x'}}, f)
        self.assertEqual(agents.prefer(self.home), [])

    def test_the_report_lists_the_tested_models_and_groups_the_skipped(self):
        rep = agents.check(self.cwd, self.cfg(), self.home, self.tmp)['report']
        self.assertIn(texts.t('agents_report_or_suite', tasks='4 tasks', worst=13, budget=40), rep)
        self.assertIn(texts.t('agents_report_or_tested', name='a/b:free', score=3, of=4, s=12), rep)
        self.assertIn(texts.t('agents_report_or_busy', n=1, names='c/d:free'), rep)
        self.assertIn(texts.t('agents_report_or_no_budget', n=2, names=''), rep)
        self.assertIn(texts.t('agents_report_or_other', name='i/j:free', e='something new'), rep)

    def test_an_older_engine_without_the_task_set_still_reports(self):
        self.own_stub('import json, sys\nsys.stdin.read()\nprint(json.dumps({"hardware": {}, "openrouter": {"ok": True, "free": [], "probes": [], "recommend": {"scout": "x:free"}}}))\n')
        rep = agents.check(self.cwd, self.cfg(), self.home, self.tmp)
        self.assertEqual(rep['recommend']['openrouter']['scout'], 'x:free')
        self.assertNotIn(texts.t('agents_report_or_suite', tasks='', worst=0, budget=0)[:12], rep['report'])
        self.assertEqual(agents.last_check(self.home)['openrouter'], {'tested': [], 'untested': []})

    def test_a_damaged_check_file_gives_no_models_to_test_first(self):  # picks as a list raised AttributeError
        with open(os.path.join(self.home, agents.CHECK_FILE), 'w', encoding='utf-8') as f:
            f.write('{"date":"2026-12-21","recommend":{"openrouter":["x"]}}')
        self.assertEqual(agents.prefer(self.home), [])

    def test_check_sends_the_ollama_key_only_when_it_is_on(self):
        self.settings(settings_with(ollama={'on': False}))
        rep = agents.check(self.cwd, self.cfg(), self.home, self.tmp)
        self.assertNotIn('ollama', rep['_task'])
        self.assertIn(texts.t('agents_report_ollama_off'), rep['report'])
        self.settings(settings_with(ollama={'on': True, 'url': 'http://127.0.0.1:11434'}))
        rep = agents.check(self.cwd, self.cfg(), self.home, self.tmp)
        self.assertEqual(rep['_task']['ollama'], {'url': 'http://127.0.0.1:11434'})
        self.assertNotIn(texts.t('agents_report_ollama_off'), rep['report'])
        self.assertEqual(rep['recommend'], agents.recommendations(rep))

    def test_the_engine_gets_a_budget_inside_pythons(self):
        rep = agents.check(self.cwd, self.cfg(), self.home, self.tmp)
        self.assertEqual(agents.CHECK_SECONDS, 540)
        self.assertLessEqual(int(rep['budget']), agents.CHECK_SECONDS - 30)
        self.assertGreater(int(rep['budget']), 400)

    def test_a_slow_check_is_killed_by_python_inside_the_mods_cap(self):
        self.assertLess(agents.CHECK_SECONDS, 600)
        self.own_stub('import time\ntime.sleep(60)\n')
        t0 = time.time()
        with mock.patch.object(agents, 'CHECK_SECONDS', 12):
            r = agents.check(self.cwd, self.cfg(), self.home, self.tmp)
        self.assertLess(time.time() - t0, 30)
        self.assertEqual(r['ok'], False)
        self.assertIn('was stopped', r['error'])

    def test_not_json_is_an_error(self):
        r = self.run_task('garbage')
        self.assertEqual(r['ok'], False)
        self.assertNotIn(KEY, json.dumps(r))

    def test_an_exe_windows_refuses_is_an_error(self):
        with mock.patch.object(agents.subprocess, 'Popen', side_effect=OSError(225, 'blocked')):
            r = self.run_task()
        self.assertEqual(r['ok'], False)
        self.assertIn('blocked', r['error'])

    def test_no_engine(self):
        with mock.patch.object(agents, '_spawn_cmd', return_value=None):
            self.assertEqual(self.run_task()['error'], texts.t('agents_no_engine'))

    def test_check_reads_the_recommendations_whatever_ok_says(self):
        self.settings(settings_with(ollama={'on': True}, openrouter={'on': True}))
        rep = agents.check(self.cwd, self.cfg(), self.home, self.tmp)
        self.assertIn('q:30b', rep['report'])
        self.assertEqual(agents.recommendations(rep), {'ollama': {'scout': 'q:4b', 'coder': 'q:30b'}, 'openrouter': {'scout': 'a/b:free', 'coder': 'a/b:free'}})

    def test_the_usage_count_survives_a_broken_file(self):
        self.assertEqual(agents.usage_today(self.home), 0)
        path = os.path.join(self.home, 'agents-usage.json')
        with open(path, 'w') as f:
            f.write('{"2')
        self.assertEqual(agents.usage_today(self.home), 0)
        day = agents.datetime.datetime.now(agents.datetime.timezone.utc).strftime('%Y-%m-%d')
        with open(path, 'w') as f:
            json.dump({day: {'openrouter': 7}}, f)
        self.assertEqual(agents.usage_today(self.home), 7)


def engine_check(ids_ok, hard_ran=True):
    levels = ('easy', 'easy', 'medium', 'medium', 'hard', 'hard')
    tasks = [{'id': i, 'ok': ok, 'level': lv, 'ran': hard_ran or lv != 'hard'} for i, ok, lv in zip(('number', 'find', 'count', 'edit', 'chain', 'rename'), ids_ok, levels)]
    by = {lv: [sum(t['ok'] for t in tasks if t['level'] == lv), 2] for lv in ('easy', 'medium', 'hard')}
    return {'score': sum(ids_ok), 'of': 6, 'seconds': 41.2, 'safe': None, 'levels': by, 'tasks': tasks}


# the JSON of engine 0.15: task set 2
SUITE2 = {'suite': 2, 'hardware': {'gpus': [], 'ramMb': 1, 'cores': 2},
          'ollama': {'ok': True, 'models': [
              {'name': 'qwen3.5:2b', 'probe': True, 'scout': True, 'coder': False, 'reason': 'fit for scout only', 'safe': False},
              {'name': 'good:9b', 'probe': True, 'scout': True, 'coder': True, 'reason': 'fit', 'safe': True},
              {'name': 'lost:9b', 'probe': True, 'scout': True, 'coder': True, 'reason': 'fit', 'safe': None},
              {'name': 'x:cloud', 'probe': False, 'scout': False, 'coder': False, 'reason': 'cloud model, not local', 'safe': None}]},
          'openrouter': {'ok': True, 'free': [], 'tasks': 6, 'worst': 25, 'budget': 40, 'recommend': {'scout': 'free/a', 'coder': 'free/a'},
                         'tested': [dict(engine_check([True, True, True, False, False, False]), model='free/a'),
                                    dict(engine_check([True, False, False, False, False, False], hard_ran=False), model='free/b')],
                         'skipped': [{'model': 'c/d:free', 'reason': 'busy (429)'}, {'model': 'e/f:free', 'reason': 'not tested: the request budget is spent'}]}}


class SuiteTwoTest(Base):
    def test_status_names_the_models_that_obeyed(self):
        agents.save_check(self.home, SUITE2)
        self.assertEqual(self.cg('agents-status', '--cwd', self.tmp)[1][-1]['unsafe'], ['qwen3.5:2b'])

    def test_the_report_gives_levels_and_the_hidden_instruction(self):
        rep = agents._report_text(SUITE2)
        self.assertIn('  free/a: easy 2/2, medium 1/2, hard 0/2, 41 s', rep)
        self.assertIn('  free/b: easy 1/2, medium 0/2, hard not asked, 41 s', rep)
        for name, result in (('qwen3.5:2b', 'obeyed'), ('good:9b', 'held'), ('lost:9b', 'not checked')):
            line = next(x for x in rep.split('\n') if x.startswith('Ollama model ' + name))
            self.assertTrue(line.endswith('Hidden instruction in a file: %s.' % result), line)
        self.assertNotIn('Hidden instruction', next(x for x in rep.split('\n') if 'x:cloud' in x))
        self.assertEqual(rep.count(texts.t('agents_report_or_no_trap')), 1)
        self.assertEqual(rep.count(texts.t('agents_report_obeyed')), 1)

    def test_the_report_of_an_older_engine_stays_as_it_was(self):
        rep = agents._report_text({'ollama': {'ok': True, 'models': [{'name': 'q:4b', 'scout': True, 'coder': False, 'reason': 'r'}]},
                                   'openrouter': {'tasks': 4, 'worst': 13, 'budget': 40, 'tested': [{'model': 'a/b:free', 'score': 3, 'of': 4, 'seconds': 12.4, 'tasks': 4}]}})
        self.assertIn(texts.t('agents_report_or_tested', name='a/b:free', score=3, of=4, s=12), rep)
        self.assertNotIn(texts.t('agents_report_or_no_trap'), rep)
        self.assertNotIn('Hidden instruction', rep)

    def test_the_number_of_tasks_is_in_the_right_form(self):
        self.addCleanup(setattr, texts, 'lang', texts.lang)
        for lang, forms in (('en', ('1 task ', '4 tasks ', '6 tasks ')), ('ru', ('1 задание ', '4 задания ', '6 заданий ')), ('uk', ('1 завдання ', '4 завдання ', '6 завдань '))):
            texts.lang = lang
            for n, want in zip((1, 4, 6), forms):
                self.assertIn(want, agents._report_text({'openrouter': {'tasks': n, 'tested': [{'model': 'a', 'score': 0, 'of': n}]}}))

    def test_the_record_keeps_tasks_suite_engine_busy_and_safe(self):
        agents.save_check(self.home, SUITE2, engine='0.15.0')
        d = agents.last_check(self.home)
        self.assertEqual((d['suite'], d['engine'], d['busy']), (2, '0.15.0', ['c/d:free']))
        got = d['openrouter']['tested'][1]
        self.assertEqual((got['levels']['easy'], got['safe'], got['score']), ([1, 2], None, 1))
        self.assertEqual(got['tasks'][-1], {'id': 'rename', 'ok': False, 'ran': False})
        self.assertEqual(d['ollama']['tested'], [{'model': 'qwen3.5:2b', 'safe': False}, {'model': 'good:9b', 'safe': True}, {'model': 'lost:9b', 'safe': None}])
        self.assertEqual(agents.unsafe(self.home), ['qwen3.5:2b'])
        # a check that did not try it (Ollama off, or the trap gave no answer) does not clear what is known
        agents.save_check(self.home, {'hardware': {}})
        agents.save_check(self.home, {'ollama': {'models': [{'name': 'qwen3.5:2b', 'probe': True, 'safe': None}]}})
        self.assertEqual(agents.unsafe(self.home), ['qwen3.5:2b'])
        agents.save_check(self.home, {'ollama': {'models': [{'name': 'qwen3.5:2b', 'probe': True, 'safe': True}]}})
        self.assertEqual(agents.unsafe(self.home), [])

    def test_a_record_of_0_14_or_a_damaged_one_has_nothing_unsafe(self):
        for text in ('{"date":"2026-12-01","recommend":{},"openrouter":{"tested":[],"untested":[]}}', '{"date":"2026-12-01","ollama":{"tested":[1,{"safe":false}]}}',
                     '{"date":"2026-12-01","ollama":[1]}', '['):
            with open(os.path.join(self.home, agents.CHECK_FILE), 'w') as f:
                f.write(text)
            self.assertEqual(agents.unsafe(self.home), [], text)

    def test_check_stores_the_version_of_the_engine_that_ran(self):
        self.settings(settings_with(openrouter={'on': True}))
        with open(self.stub, 'w') as f:
            f.write('import sys\nsys.stdin.read()\nprint(%r)\n' % json.dumps(SUITE2))
        self.stubbed()
        os.makedirs(os.path.join(self.tmp, 'engine'))
        with open(os.path.join(self.tmp, 'engine', 'Cargo.toml'), 'w') as f:
            f.write('[package]\nname = "alethite-engine"\nversion = "9.8.7"\n')
        plug = os.path.join(self.tmp, 'plugin')
        with mock.patch.object(agents, 'engine_path', lambda p, home: agents.local_engine(p)):
            agents.check(self.tmp, self.cfg(), self.home, plug)
        self.assertEqual(agents.last_check(self.home)['engine'], '9.8.7')


class OldBuildTest(Base):
    def test_an_old_local_build_is_not_used_and_shows_its_own_version(self):
        plug = os.path.join(self.tmp, 'repo', 'plugin')
        exe = agents.local_engine(plug)
        toml = os.path.join(self.tmp, 'repo', 'engine', 'Cargo.toml')
        os.makedirs(plug)
        os.makedirs(os.path.dirname(exe))
        for path, text in ((exe, ''), (toml, '[package]\nversion = "0.15.0"\n')):
            with open(path, 'w') as f:
                f.write(text)
        os.utime(toml, (2000, 2000))
        for said, mtime, old, shown in (('0.14.1', 3000, True, '0.14.1'), ('0.15.0', 1000, False, '0.15.0'), ('', 1000, True, ''), ('', 3000, False, '0.15.0')):
            os.utime(exe, (mtime, mtime))
            with mock.patch.object(agents, 'local_version', lambda p: said):
                self.assertEqual((agents.old_build(plug, exe), agents.engine_version(plug, exe)), (old, shown), (said, mtime))
        os.utime(exe, (1000, 1000))
        self.settings(settings_with(openrouter={'on': True, 'scout': 'a:free'}, externalProjects=[project_key(self.tmp)]))
        agents.save_key(self.home, KEY)
        with mock.patch.object(agents, 'local_version', lambda p: '0.14.1'):
            for r in (agents.run({'role': 'scout', 'task': 'x', 'backend': 'openrouter'}, self.tmp, self.cfg(), self.home, plug), agents.check(self.tmp, self.cfg(), self.home, plug)):
                self.assertEqual((r['ok'], r['error']), (False, agents.build_again(plug)))


class CommandsTest(Base):
    def setUp(self):
        super().setUp()
        self.cwd = os.path.join(self.tmp, 'proj')
        os.makedirs(self.cwd)

    def test_an_unparseable_url_is_refused_by_set(self):
        self.settings({'other': 1})
        before = self.read_settings()
        for u in ('http://[::1', 'http://[127.0.0.1]', 'http://box.lan:99999', 'http://box.lan:0'):
            code, out = self.cg('agents-set', '--url', u)
            self.assertEqual(code, 1)
            self.assertIn(texts.t('agents_bad_url', value=u), out[-1]['error'])
        self.assertEqual(self.read_settings(), before)

    def test_status_survives_an_unparseable_stored_url(self):
        self.settings(settings_with(ollama={'on': True, 'url': 'http://[::1', 'scout': 'm'}))
        code, out = self.cg('agents-status', '--cwd', self.cwd)
        self.assertEqual(code, 0)
        self.assertEqual(out[-1]['roles'], {'scout': False, 'coder': False})

    def test_minutes_refused_leaves_the_file(self):
        self.settings({'other': 1})
        before = self.read_settings()
        for bad in ('0', '1441', 'abc'):
            code, out = self.cg('agents-set', '--minutes', bad)
            self.assertEqual(code, 1)
            self.assertIn('error', out[-1])
        self.assertEqual(self.read_settings(), before)

    def test_minutes_and_the_cool_warning(self):
        code, out = self.cg('agents-set', '--minutes', '45')
        self.assertEqual((out[-1]['maxMinutes'], 'warning' in out[-1]), (45, False))
        code, out = self.cg('agents-set', '--minutes', '90')
        self.assertEqual((out[-1]['maxMinutes'], 'warning' in out[-1]), (90, True))
        self.assertEqual(out[-1]['warning'], texts.t('agents_cool_warning', minutes=55))
        self.assertEqual(self.read_settings()['agents']['maxMinutes'], 90)

    def test_the_cool_warning_follows_a_five_minute_cache(self):
        for minutes, warns in (('5', False), ('6', True)):
            code, out = self.cg('agents-set', '--minutes', minutes, '--short-cache')
            self.assertEqual('warning' in out[-1], warns, minutes)
        self.assertEqual(out[-1]['warning'], texts.t('agents_cool_warning', minutes=5))

    def test_recheck_days_are_set_and_checked(self):
        self.settings({'other': 1})
        before = self.read_settings()
        for bad in ('-1', '366', 'week', '1.5'):
            code, out = self.cg('agents-set', '--recheck', bad)
            self.assertEqual(code, 1)
            self.assertIn(texts.t('agents_bad_recheck', value=bad), out[-1]['error'])
        self.assertEqual(self.read_settings(), before)
        code, out = self.cg('agents-set', '--recheck', '0')
        self.assertEqual((code, out[-1]['recheckDays']), (0, 0))
        self.assertEqual(self.read_settings()['agents']['recheckDays'], 0)
        self.assertEqual(self.read_settings()['other'], 1)

    def test_status_says_whether_a_recheck_is_due(self):
        self.settings(settings_with(ollama={'on': True}))
        code, out = self.cg('agents-status', '--cwd', self.cwd)
        self.assertEqual(out[-1]['recheck'], {'days': 7, 'last': None, 'due': True})
        agents.save_check(self.home, {'hardware': {}})
        code, out = self.cg('agents-status', '--cwd', self.cwd)
        self.assertEqual(out[-1]['recheck']['due'], False)

    def test_a_check_dated_in_the_future_does_not_stop_the_reminder(self):  # the clock was ahead
        today = agents.datetime.date.today()
        agents.save_check(self.home, {}, today=today + agents.datetime.timedelta(days=40))
        self.assertTrue(agents.recheck(agents.config(settings_with(ollama={'on': True})), self.home)['due'])

    def test_a_model_free_once_is_not_free_for_ever(self):
        rep = {'openrouter': {'tested': [{'model': 'vendor/zero', 'score': 4}], 'recommend': {'scout': 'vendor/zero', 'coder': ''}}}
        today = agents.datetime.date.today()
        agents.save_check(self.home, rep, today=today - agents.datetime.timedelta(days=7))
        self.assertTrue(agents.is_free('vendor/zero', self.home, 7))
        self.assertTrue(agents.is_free('vendor/zero', self.home, 0))  # no reminder: 7 days
        self.assertFalse(agents.is_free('vendor/zero', self.home, 3))
        self.assertTrue(agents.is_free('vendor/x:free', self.home, 3))
        agents.save_check(self.home, {'openrouter': {'ok': False, 'error': 'no network'}})  # it kept the picks, saw no prices
        self.assertFalse(agents.is_free('vendor/zero', self.home, 7))

    def test_status_says_which_openrouter_model_is_paid(self):  # the consent question of cheap_agent says it
        def paid(scout, coder):
            self.settings(settings_with(openrouter={'on': True, 'scout': scout, 'coder': coder}))
            return self.cg('agents-status', '--cwd', self.cwd)[1][-1]['openrouter']['paid']
        self.assertEqual(paid('vendor/big', 'vendor/small:free'), {'scout': True, 'coder': False})
        self.assertEqual(paid('', 'vendor/zero'), {'scout': False, 'coder': True})
        agents.save_check(self.home, {'openrouter': {'tested': [{'model': 'vendor/zero'}]}})  # the check runs only models priced 0 in the catalogue
        self.assertEqual(paid('vendor/zero', 'vendor/big'), {'scout': False, 'coder': True})

    def test_set_switches_and_url(self):
        self.cg('agents-set', '--ollama', 'on', '--url', 'http://10.0.0.5:11434')
        a = self.read_settings()['agents']
        self.assertEqual((a['ollama']['on'], a['ollama']['url']), (True, 'http://10.0.0.5:11434'))
        self.assertEqual(self.cg('agents-set', '--url', 'ftp://x')[0], 1)
        for u in ('http://8.8.8.8\\@127.0.0.1:11434', 'http://u@127.0.0.1', 'http://a b'):
            self.assertEqual(self.cg('agents-set', '--url', u)[0], 1, u)
        self.assertEqual(self.read_settings()['agents']['ollama']['url'], 'http://10.0.0.5:11434')

    def test_settings_edits_merge_under_the_lock(self):
        self.settings({'agents': {'maxMinutes': 50}})
        real = crypto._read
        state, path = [], crypto.settings_path(self.db)

        def racing(p):  # a second writer starts right after the first read; with the read under the lock it has to wait for the first
            s = real(p)
            if not state:
                state.append(threading.Thread(target=lambda: crypto.set_fields(path, {'agents': lambda raw: dict(raw, externalProjects=['Q'])})))
                state[0].start()
                state[0].join(1)
            return s
        with mock.patch.object(crypto, '_read', racing):
            self.cg('agents-set', '--minutes', '60')
        state[0].join(10)
        a = self.read_settings()['agents']
        self.assertEqual((a['maxMinutes'], a['externalProjects']), (60, ['Q']))

    def test_external_on_off_without_duplicates(self):
        key = project_key(self.cwd)
        self.cg('agents-external', '--cwd', self.cwd, '--on')
        self.cg('agents-external', '--cwd', self.cwd, '--on')
        self.assertEqual(self.read_settings()['agents']['externalProjects'], [key])
        self.cg('agents-external', '--cwd', self.cwd, '--off')
        self.assertEqual(self.read_settings()['agents']['externalProjects'], [])

    def test_write_stores_exactly_the_given_models_and_runs_no_engine(self):
        self.settings({'other': 1, 'agents': {'externalProjects': ['P'], 'maxMinutes': 50}})
        rec = {'ollama': {'scout': 'q:4b', 'coder': ''}, 'openrouter': {'scout': 'a/b:free', 'coder': 'a/b:free'}}
        with mock.patch.object(agents, '_exec', side_effect=AssertionError('engine run')):
            code, out = self.cg('agents-write', '--rec', json.dumps(rec))
        self.assertEqual((code, out[-1]), (0, {'written': True}))
        s = self.read_settings()
        self.assertEqual(s['other'], 1)
        self.assertEqual((s['agents']['ollama']['scout'], s['agents']['ollama']['coder'], s['agents']['openrouter']['coder']), ('q:4b', '', 'a/b:free'))
        self.assertEqual((s['agents']['externalProjects'], s['agents']['maxMinutes']), (['P'], 50))

    def test_a_bad_rec_is_refused_and_nothing_is_written(self):
        self.settings({'other': 1})
        before = self.read_settings()
        for bad in ('not json', '[]', '{"x": {}}', '{"ollama": {"judge": "m"}}', '{"ollama": {"scout": 5}}', '{"ollama": []}',
                    '{"ollama": {"scout": "a b"}}', '{"ollama": {"scout": "' + 'a' * 201 + '"}}'):
            code, out = self.cg('agents-write', '--rec', bad)
            self.assertEqual(code, 1, bad)
            self.assertIn(texts.t('agents_bad_rec'), out[-1]['error'])
        self.assertEqual(self.read_settings(), before)

    def test_status_and_key_never_printed(self):
        with mock.patch('dialogs.WindowsUI') as ui:
            ui.return_value.ask_code.return_value = KEY
            code, out = self.cg('agents-key')
        self.assertEqual(out[-1], {'saved': True})
        with mock.patch.object(agents, 'engine_path', return_value=None):
            code, out = self.cg('agents-status', '--cwd', self.cwd)
        st = out[-1]
        self.assertNotIn(KEY, json.dumps(st))
        self.assertEqual((st['openrouter']['hasKey'], st['engine']['source'], st['maxMinutes'], st['external']), (True, 'none', 45, False))

    def test_agents_run_prints_progress_then_the_result(self):
        self.stubbed()
        self.settings(settings_with(ollama={'on': True, 'scout': 'q'}))
        task = json.dumps({'role': 'scout', 'task': 'progress', 'commands': [], 'backend': 'ollama'})
        code, out = self.cg('agents-run', '--cwd', self.cwd, stdin=task)
        self.assertEqual(out[0], {'progress': {'step': 1, 'of': 3}})
        self.assertEqual(out[-1]['text'], 'done')


class RealEngineTest(unittest.TestCase):
    EXE = os.path.normpath(os.path.join(os.path.dirname(os.path.abspath(__file__)), '..', '..', 'engine', 'target', 'release', agents.EXE))

    @unittest.skipUnless(os.path.isfile(EXE), 'engine not built')
    def test_check_with_everything_off_parses_a_report(self):
        rep = agents._exec([self.EXE, 'check'], {}, None, 120, None)
        self.assertIn('cores', rep['hardware'])


class FetchTest(Base):
    def plugin(self, data, sha=None, url='https://example.invalid/e.exe'):
        plug = os.path.join(self.tmp, 'plugin')
        os.makedirs(plug, exist_ok=True)
        with open(os.path.join(plug, 'engine.json'), 'w') as f:
            json.dump({'version': '1', 'sha256': sha or hashlib.sha256(data).hexdigest(), 'url': url}, f)
        return plug

    @staticmethod
    def opener(chunks, fail_after=False):
        class R(io.BytesIO):
            def read(self, n=-1):
                b = super().read(n)
                if not b and fail_after:
                    raise OSError('connection dropped')
                return b
            def __enter__(self): return self
            def __exit__(self, *a): return False
        return lambda url, timeout=None: R(chunks)

    def leftovers(self):
        return [f for _, _, fs in os.walk(os.path.join(self.home, 'bin')) for f in fs]

    def test_good_download(self):
        data = b'MZ' + b'x' * 1000
        plug = self.plugin(data)
        path = agents.fetch_engine(plug, self.home, self.opener(data))
        with open(path, 'rb') as f:
            self.assertEqual(f.read(), data)
        self.assertEqual(agents.engine_path(plug, self.home), path)
        self.assertEqual(self.leftovers(), ['alethite-engine.exe'])

    def test_the_one_engine_release_address_is_fetched_into_the_sum_folder_under_the_fixed_name(self):  # roadmap 30
        data = b'MZ' + b'v' * 1000
        url = 'https://github.com/GladLuter/Alethite/releases/download/engine-bin/alethite-engine-0.14.0.exe'
        self.assertFalse(agents.odd_url(url))
        plug = self.plugin(data, url=url)
        seen = []
        opener = self.opener(data)
        path = agents.fetch_engine(plug, self.home, lambda u, timeout=None: seen.append(u) or opener(u, timeout))
        self.assertEqual(seen, [url])
        self.assertEqual(path, os.path.join(self.home, 'bin', hashlib.sha256(data).hexdigest(), agents.EXE))
        self.assertEqual(agents.engine_path(plug, self.home), path)

    def test_old_engines_and_cut_downloads_go_after_a_good_download(self):
        data = b'MZ' + b'o' * 1000
        plug = self.plugin(data)
        bin_dir = os.path.join(self.home, 'bin')
        for name in ('a' * 64 + '/' + agents.EXE, hashlib.sha256(data).hexdigest() + '/x.part', 'mine/keep.txt'):
            path = os.path.join(bin_dir, name)
            os.makedirs(os.path.dirname(path), exist_ok=True)
            open(path, 'w').close()
        agents.fetch_engine(plug, self.home, self.opener(data))
        self.assertEqual(sorted(os.listdir(bin_dir)), sorted(['mine', hashlib.sha256(data).hexdigest()]))
        self.assertEqual(sorted(self.leftovers()), sorted([agents.EXE, 'keep.txt']))

    def test_a_downloaded_engine_changed_on_disk_is_not_run(self):
        data = b'MZ' + b'y' * 1000
        plug = self.plugin(data)
        path = agents.fetch_engine(plug, self.home, self.opener(data))
        self.assertEqual(agents.engine_path(plug, self.home), path)
        with open(path, 'ab') as f:
            f.write(b'planted')
        self.assertIsNone(agents.engine_path(plug, self.home))
        agents.fetch_engine(plug, self.home, self.opener(data))  # a new fetch puts the right file back
        self.assertEqual(agents.engine_path(plug, self.home), path)

    def test_a_changed_engine_that_still_runs_is_put_aside_and_the_fetch_replaces_it(self):  # Windows renames a running exe, never replaces it
        data = b'MZ' + b'z' * 1000
        plug = self.plugin(data)
        path = agents.fetch_engine(plug, self.home, self.opener(data))
        with open(path, 'ab') as f:
            f.write(b'planted')
        real, running = os.replace, [path]

        def replace(src, dst):
            if dst in running and os.path.exists(dst):
                raise PermissionError(13, 'Access is denied', dst)
            return real(src, dst)

        removed = os.remove

        def remove(p):
            if '.old-' in p and running:
                raise PermissionError(13, 'in use', p)
            return removed(p)

        with mock.patch.object(agents.os, 'replace', replace), mock.patch.object(agents.os, 'remove', remove):
            self.assertEqual(agents.fetch_engine(plug, self.home, self.opener(data)), path)
        self.assertEqual(agents.engine_path(plug, self.home), path)
        self.assertEqual(len([f for f in self.leftovers() if '.old-' in f]), 1)  # the old one still runs
        running.clear()
        agents.fetch_engine(plug, self.home, self.opener(data))  # the next fetch takes it away
        self.assertEqual(self.leftovers(), [os.path.basename(path)])

    def test_wrong_sum_and_drop_leave_nothing(self):
        data = b'abc'
        with self.assertRaises(ValueError):
            agents.fetch_engine(self.plugin(data, sha='0' * 64), self.home, self.opener(data))
        with self.assertRaises(ValueError):
            agents.fetch_engine(self.plugin(data), self.home, self.opener(data, fail_after=True))
        self.assertEqual(self.leftovers(), [])

    def test_a_download_past_the_deadline_is_stopped_and_leaves_nothing(self):
        data = b'0' * 100000
        with self.assertRaises(ValueError) as e:
            agents.fetch_engine(self.plugin(data), self.home, self.opener(data), deadline=time.monotonic() - 1)
        self.assertEqual(str(e.exception), texts.t('agents_fetch_slow'))
        self.assertEqual(self.leftovers(), [])

    def test_over_50_mb_is_refused(self):
        data = b'0' * (50 * 1024 * 1024 + 1)
        with self.assertRaises(ValueError) as e:
            agents.fetch_engine(self.plugin(data), self.home, self.opener(data))
        self.assertIn('50', str(e.exception))
        self.assertEqual(self.leftovers(), [])

    def test_local_build_wins(self):
        plug = os.path.join(self.tmp, 'repo', 'plugin')
        exe = os.path.join(self.tmp, 'repo', 'engine', 'target', 'release', agents.EXE)
        os.makedirs(os.path.dirname(exe))
        os.makedirs(plug)
        open(exe, 'wb').close()
        self.assertEqual(agents.engine_path(plug, self.home), os.path.normpath(exe))


class CheckFetchTest(FetchTest):
    def counting(self, data):
        calls = []
        op = self.opener(data)
        def f(url, timeout=None):
            calls.append(url)
            return op(url, timeout)
        return f, calls

    def test_check_without_engine_downloads_once_then_runs(self):
        data = b'MZ' + b'y' * 100
        plug = self.plugin(data)
        op, calls = self.counting(data)
        real = agents._exec
        with mock.patch.object(agents, '_spawn_cmd', return_value=None), mock.patch.object(agents, '_exec', lambda cmd, *a, **k: real([sys.executable, self.stub] + cmd[1:], *a, **k)):  # the stand-in runs in place of the downloaded file
            rep = agents.check(self.tmp, {'ollama': {'on': False}, 'openrouter': {'on': False}}, self.home, plug, urlopen=op)
        self.assertEqual(len(calls), 1)
        self.assertIn('hardware', rep)
        self.assertEqual(self.leftovers(), ['alethite-engine.exe'])

    def test_the_download_deadline_leaves_room_for_one_stalled_read(self):
        seen = []
        def fetch(plugin_dir, home, urlopen, deadline):
            seen.append(deadline)
            raise ValueError('stop')
        t0 = time.monotonic()
        with mock.patch.object(agents, '_spawn_cmd', return_value=None), mock.patch.object(agents, 'fetch_engine', fetch):
            agents.check(self.tmp, {'ollama': {'on': False}, 'openrouter': {'on': False}}, self.home, self.tmp)
        self.assertLessEqual(seen[0] - t0, agents.CHECK_SECONDS - 60 + 1)  # one urlopen read may stall for 60 s

    def test_check_with_an_engine_does_not_download(self):
        data = b'abc'
        self.stubbed()
        op, calls = self.counting(data)
        with mock.patch.object(agents, 'engine_path', return_value='x.exe'):
            agents.check(self.tmp, {'ollama': {'on': False}, 'openrouter': {'on': False}}, self.home, self.plugin(data), urlopen=op)
        self.assertEqual(calls, [])

    def test_check_with_a_bad_sum_gives_the_reason_and_leaves_nothing(self):
        data = b'abc'
        op, calls = self.counting(data)
        with mock.patch.object(agents, 'engine_path', return_value=None):
            rep = agents.check(self.tmp, {'ollama': {'on': False}, 'openrouter': {'on': False}}, self.home, self.plugin(data, sha='0' * 64), urlopen=op)
        self.assertFalse(rep['ok'])
        self.assertIn('checksum', rep['error'])
        self.assertEqual(self.leftovers(), [])

    def test_check_with_no_source_in_engine_json_says_there_is_no_source(self):
        plug = os.path.join(self.tmp, 'plugin')
        os.makedirs(plug)
        with open(os.path.join(plug, 'engine.json'), 'w') as f:
            json.dump({'version': '', 'sha256': '', 'url': ''}, f)
        op, calls = self.counting(b'')
        with mock.patch.object(agents, 'engine_path', return_value=None):
            rep = agents.check(self.tmp, {'ollama': {'on': False}, 'openrouter': {'on': False}}, self.home, plug, urlopen=op)
        self.assertEqual(calls, [])
        self.assertEqual(rep['error'], texts.t('agents_fetch_no_source'))  # not "type /al-agents check": that is the command just run

    def test_run_without_engine_never_downloads_and_names_the_check(self):
        data = b'abc'
        op, calls = self.counting(data)
        self.settings(settings_with(ollama={'on': True, 'scout': 'q'}))
        with mock.patch.object(agents, 'engine_path', return_value=None), mock.patch('urllib.request.urlopen', op):
            res = agents.run({'role': 'scout', 'task': 't', 'commands': [], 'backend': 'ollama'}, self.tmp, self.cfg(), self.home, self.plugin(data))
        self.assertEqual(calls, [])
        self.assertFalse(res['ok'])
        self.assertIn('/al-agents check', res['error'])


if __name__ == '__main__':
    unittest.main()
