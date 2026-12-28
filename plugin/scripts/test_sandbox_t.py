"""The commands of t.py that run programs, on the host: a job object needs no container."""
import os
import shutil
import subprocess
import sys
import tempfile
import unittest

import sandbox_t

T_PY = os.path.join(os.path.dirname(os.path.abspath(__file__)), 'sandbox_t.py')
CHILD = "import subprocess, sys\nsubprocess.%s([sys.executable, '-c', 'import time; time.sleep(%s)']%s)\n"
# a counter, and a file of its own from each who came (two appending to one log at once lose a line too): they agree unless a write is lost
COUNT = """import os, tempfile, time
%s
tempfile.mkstemp(prefix='came', dir='.')
n = int(open('n').read()) if os.path.exists('n') else 0
time.sleep(2)
open('n', 'w').write(str(n + 1))
%s
"""
# a visible window of the class Static for three seconds
WINDOW = "import ctypes, time; ctypes.windll.user32.CreateWindowExW(0, 'STATIC', 't', 0x10000000, 0, 0, 90, 60, 0, 0, 0, 0); time.sleep(3)"
LOCK = """while True:
    try:
        lock = os.open('lock', os.O_CREAT | os.O_EXCL)
        break
    except OSError:
        time.sleep(0.02)"""
COUNTED = "import glob\nassert int(open('n').read()) == len(glob.glob('came*')), 'a write is lost'\n"


@unittest.skipUnless(os.name == 'nt', 'Windows only')
class RunTest(unittest.TestCase):
    def setUp(self):
        d = tempfile.TemporaryDirectory()
        self.addCleanup(d.cleanup)
        self.root = d.name
        shutil.copyfile(T_PY, os.path.join(self.root, 't.py'))
        for name in ('tmp', 'home', 'repo'):
            os.mkdir(os.path.join(self.root, name))

    def write(self, name, text):
        with open(os.path.join(self.root, name), 'w', encoding='utf-8') as f:
            f.write(text)

    def t(self, *args):
        p = subprocess.run([sys.executable, os.path.join(self.root, 't.py'), *args], cwd=self.root, capture_output=True,
                           env=dict(os.environ, PYTHONUTF8='1'), timeout=60)
        return p.returncode, p.stdout.decode('utf-8').replace('\r', '') + p.stderr.decode('utf-8')

    @unittest.skipUnless(shutil.which('node'), 'no node here')
    def test_scenarios_run_by_node(self):
        os.mkdir(os.path.join(self.root, 'scenarios'))
        self.write('scenarios/a_good.mjs', "import 'node:fs'\n")
        self.write('scenarios/b_bad.js', "throw new Error('broken promise')\n")
        self.assertEqual(self.t('scenarios'), (1, 'ok a_good\nBROKEN b_bad: Error: broken promise\n1 ok, 1 broken\n'))

    def test_traces_a_child_left_behind(self):
        self.write('a.py', CHILD % ('Popen', 30, ', creationflags=0x08000000'))
        code, out = self.t('traces', '2', sys.executable, 'a.py')
        self.assertEqual(code, 1, out)
        self.assertRegex(out, r'STILL ALIVE python[^:]*: \d+, in 2 of 2 runs')
        self.assertNotIn('WINDOW', out)

    def test_traces_a_window(self):  # of the program itself: a console's belongs to Windows Terminal on some computers, though never in the sandbox (RealTest)
        self.write('a.py', 'import subprocess, sys\nsubprocess.run([sys.executable, "-c", %r], creationflags=0x08000000)\n' % WINDOW)
        code, out = self.t('traces', '1', sys.executable, 'a.py')
        if not sandbox_t.desktop():  # a build server: said, not taken for a clean one
            self.assertIn('NO DESKTOP', out)
            return
        self.assertEqual(code, 1, out)
        self.assertRegex(out, r'WINDOW Static of python')

    def test_traces_a_clean_one(self):
        self.write('a.py', CHILD % ('run', 0.1, ', creationflags=0x08000000'))
        code, out = self.t('traces', '2', sys.executable, 'a.py')
        self.assertEqual(code, 0, out)
        self.assertRegex(out, r'^2 runs; started per run: (conhost.exe \d, )?python')
        self.assertEqual(len(out.splitlines()), 1 if sandbox_t.desktop() else 2, out)

    def test_traces_what_grows(self):
        self.write('a.py', "import os\nopen('home/log', 'a').write('12345')\nopen('tmp/%d' % os.getpid(), 'w')\nraise SystemExit(3)\n")
        code, out = self.t('traces', '3', sys.executable, 'a.py')
        self.assertEqual(code, 2, out)  # not a clean one: no run ended well
        self.assertIn('exit 3 in 3 of 3 runs', out)
        self.assertIn('every run ended with an error', out)
        self.assertIn('GROWS: 4 files added: home/log, tmp/', out)
        self.assertIn('GROWS: home/log, 5 bytes per run', out)

    def test_cut_finds_a_writer_that_is_not_atomic(self):
        self.write('check.py', "assert open('data').read() == 'ab', 'half written'\n")
        self.write('do.py', "import time\nf = open('data', 'w')\nf.write('a')\nf.flush()\ntime.sleep(3)\nf.write('b')\n")
        code, out = self.t('cut', '2', 'do.py', 'check.py')
        self.assertEqual(code, 1, out)
        self.assertRegex(out, r'cut at \d\.\d\d s: check exit 1: AssertionError: half written')
        self.write('do.py', "import os, time\nopen('new', 'w').write('ab')\ntime.sleep(3)\nos.replace('new', 'data')\n")
        code, out = self.t('cut', '2', 'do.py', 'check.py')
        self.assertEqual(code, 0, out)
        self.assertIn('2 cuts, 0 failed', out)

    def test_cut_stops_when_the_whole_run_fails(self):
        self.write('do.py', 'pass\n')
        self.write('check.py', "raise SystemExit('no')\n")
        self.assertEqual(self.t('cut', '2', 'do.py', 'check.py'), (2, 'not cut, the whole run already fails: check exit 1: no\n'))
        self.assertEqual(self.t('cut', '51', 'do.py', 'check.py')[0], 2)

    def test_cut_times_the_second_run_and_does_not_count_a_run_that_had_ended(self):
        # run 1 builds a "cache" (6 s), run 2 is the one to time (3 s), every later one ends at once
        do = ("import os, time\nopen('runs', 'a').write('x')\nn = os.path.getsize('runs')\n"
              "time.sleep({1: 6, 2: 3}.get(n, 0))\nif n > 2:\n    %s\n")
        self.write('check.py', 'pass\n')
        self.write('do.py', do % 'pass')
        code, out = self.t('cut', '1', 'do.py', 'check.py')
        self.assertEqual(code, 2, out)
        self.assertIn('do.py had already ended, not cut', out)
        self.assertIn('nothing was cut', out)
        os.remove(os.path.join(self.root, 'runs'))
        self.write('do.py', do % "raise SystemExit('stale lock')")  # what an earlier cut left behind breaks it
        code, out = self.t('cut', '1', 'do.py', 'check.py')
        self.assertEqual(code, 1, out)
        self.assertIn('do exit 1: stale lock', out)

    def test_a_cargo_target_is_not_looked_into(self):
        os.mkdir(os.path.join(self.root, 'repo', 'target'))
        self.write('repo/target/CACHEDIR.TAG', 'Signature')
        self.write('repo/target/built', 'needle\n')
        self.write('repo/source', 'needle\n')
        self.assertEqual(self.t('find', 'needle', 'repo'), (0, 'repo/source:1: needle\n'))

    def test_traces_a_program_that_could_not_start(self):
        self.write('a.py', 'raise SystemExit(0xC0000142 - 2 ** 32)\n')  # what Windows gives for a DLL that does not load
        code, out = self.t('traces', '1', sys.executable, 'a.py')
        self.assertEqual(code, 2, out)
        self.assertIn('could not start', out)

    def test_a_job_that_cannot_be_asked_is_not_an_empty_one(self):
        with tempfile.TemporaryFile() as out, sandbox_t.Tree([sys.executable, '-c', 'pass'], out) as tree:
            real = tree.k.QueryInformationJobObject
            tree.k.QueryInformationJobObject = lambda *_: 0
            try:
                self.assertRaises(OSError, tree.alive)
            finally:
                tree.k.QueryInformationJobObject = real

    def test_twice_finds_a_race_and_passes_a_lock(self):
        self.write('check.py', COUNTED)
        self.write('do.py', COUNT % ('', ''))
        code, out = self.t('twice', '2', 'do.py', 'check.py')
        self.assertEqual(code, 1, out)
        self.assertIn('a write is lost', out)
        for name in os.listdir(self.root):
            if name == 'n' or name.startswith('came'):
                os.remove(os.path.join(self.root, name))
        self.write('do.py', COUNT % (LOCK, "os.close(lock)\nos.remove('lock')"))
        self.assertEqual(self.t('twice', '2', 'do.py', 'check.py'), (0, 'round 1: ok\nround 2: ok\n2 rounds, 0 failed\n'))


if __name__ == '__main__':
    unittest.main()
