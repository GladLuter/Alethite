import itertools
import json
import os
import shutil
import subprocess
import signal
import sys
import tempfile
import threading
import time
import unittest
from unittest import mock
import bg


class BgTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.mkdtemp()
        self.addCleanup(shutil.rmtree, self.tmp, True)

    def start(self, cmd, **kw):
        args = dict(session='s1', name='n', command=cmd, cwd=self.tmp, status_file=None, if_cold='show')
        args.update(kw)
        return bg.start(self.tmp, **args)

    def q(self, chain):
        return bg._read(chain)

    def put(self, chain, q):
        with open(os.path.join(chain, 'queue.json'), 'w', encoding='utf-8') as f:
            json.dump(q, f)

    def finished(self, chain):
        """The chain is closed and its wrapper has dropped the lock."""
        end = time.monotonic() + 30
        while time.monotonic() < end and (not self.q(chain)['closed'] or bg.alive(chain)):
            time.sleep(0.05)
        return self.q(chain)

    def hold(self):
        """A command that runs until the test lets it go: no ping time to race under load."""
        gate = os.path.join(self.tmp, 'gate')
        go = lambda: open(gate, 'w').close()
        self.addCleanup(go)  # a failed test must not leave the wrapper waiting
        t = threading.Timer(30, go)  # a start() that waits for the job fails the test instead of hanging it
        t.daemon = True
        t.start()
        self.addCleanup(t.cancel)
        return "\"%s\" -c \"import os,time; [time.sleep(0.05) for _ in iter(lambda: os.path.exists(r'%s'), True)]\"" % (sys.executable, gate), go

    def idle(self, *cmds):
        """A chain whose wrapper never ran: every job waits."""
        with mock.patch('bg._launch', return_value=1):
            r = self.start(cmds[0])
            for c in cmds[1:]:
                self.start(c, chain=r['chain'])
        return r['chain']

    def test_start_fails_when_the_wrapper_does_not_start(self):
        with mock.patch('bg.spawn_detached', return_value=1):
            with mock.patch('bg.os.kill') as kill, mock.patch('bg.time.monotonic', side_effect=itertools.count(0, 20)), self.assertRaises(RuntimeError):
                self.start('echo ok')  # the clock jumps 20 s a look: the 15 s wait ends at once
        kill.assert_called_once_with(1, signal.SIGTERM)  # a wrapper that never held the lock ran nothing

    def test_a_wrapper_reported_as_not_started_runs_nothing(self):  # PowerShell made it, then did not come back in time
        procs = []

        def spawn(argv, cwd=None):
            procs.append(subprocess.Popen(argv))
            end = time.monotonic() + 15
            while not bg.alive(argv[-1]) and time.monotonic() < end:
                time.sleep(0.02)
            time.sleep(0.3)  # time enough to run the command, were the queue not held
            raise subprocess.TimeoutExpired(argv, 20)

        ran = os.path.join(self.tmp, 'ran.txt')
        with mock.patch('bg.spawn_detached', spawn), self.assertRaises(RuntimeError):
            self.start('echo x> "%s"' % ran)
        procs[0].wait(30)
        self.assertFalse(os.path.exists(ran))

    def test_start_returns_at_once(self):
        cmd, go = self.hold()
        r = self.start(cmd)  # returns while the job still holds: it did not wait for it
        self.assertTrue(bg.alive(r['chain']))
        self.assertFalse(self.q(r['chain'])['closed'])
        go()
        self.finished(r['chain'])

    def test_exit_code_and_log(self):
        arg = os.path.join(self.tmp, 'arg.txt')  # the command line reaches the command intact; cmd's own echo into the log is lossy (OEM page)
        py = "import sys; open(r'%s', 'w', encoding='utf-8').write(sys.argv[1])" % arg
        r = self.start('"%s" -c "%s" привет & echo ok & exit 2' % (sys.executable, py))
        self.assertEqual(self.finished(r['chain'])['jobs'][0]['code'], 2)
        with open(arg, encoding='utf-8') as f:
            self.assertEqual(f.read(), 'привет')
        with open(r['log'], 'rb') as f:
            self.assertIn(b'ok', f.read())
        self.assertFalse(os.path.exists(os.path.join(r['chain'], 'queue.json.cg-tmp')))
        self.assertFalse(bg.alive(r['chain']))

    def test_a_bare_name_is_not_looked_for_in_the_run_folder(self):  # a script planted there must not stand in for a program on PATH
        with open(os.path.join(self.tmp, 'planted.cmd'), 'w') as f:
            f.write('@echo PLANTED\n')
        r = self.start('planted')
        self.assertNotEqual(self.finished(r['chain'])['jobs'][0]['code'], 0)
        with open(r['log'], 'rb') as f:
            self.assertNotIn(b'PLANTED', f.read())
        self.assertEqual(self.finished(self.start('.\\planted')['chain'])['jobs'][0]['code'], 0)  # named with its folder it runs

    def test_env_sets_the_switch_once(self):
        with mock.patch.dict(os.environ, {'NODEFAULTCURRENTDIRECTORYINEXEPATH': '0'}):
            env = bg._env()
        self.assertEqual([(k, v) for k, v in env.items() if k.upper() == 'NODEFAULTCURRENTDIRECTORYINEXEPATH'], [('NoDefaultCurrentDirectoryInExePath', '1')])

    def test_zero_exit(self):
        self.assertEqual(self.finished(self.start('echo ok')['chain'])['jobs'][0]['code'], 0)

    def test_job_runs_outside_any_job_object(self):
        """A Claude app update kills every process in the app's job; tests run from the app sit in it."""
        probe = os.path.join(self.tmp, 'injob.py')
        with open(probe, 'w') as f:
            f.write('import ctypes, ctypes.wintypes as w\nk = ctypes.WinDLL("kernel32")\nk.GetCurrentProcess.restype = w.HANDLE\n'
                    'k.IsProcessInJob.argtypes = [w.HANDLE, w.HANDLE, ctypes.POINTER(w.BOOL)]\nb = w.BOOL()\n'
                    'assert k.IsProcessInJob(k.GetCurrentProcess(), None, ctypes.byref(b))\nprint("in job" if b else "no job")\n')
        r = self.start('"%s" "%s"' % (sys.executable, probe))
        self.assertEqual(self.finished(r['chain'])['jobs'][0]['code'], 0)
        with open(r['log'], 'rb') as f:
            self.assertEqual(f.read().strip(), b'no job')

    def test_spawn_failure_takes_the_job_back(self):
        with mock.patch('bg.spawn_detached', side_effect=OSError('WMI down')), self.assertRaisesRegex(RuntimeError, 'WMI down'):
            self.start('echo ok')
        self.assertEqual(os.listdir(os.path.join(self.tmp, 'bg')), [])

    def test_bad_input(self):
        for kw in ({'cwd': os.path.join(self.tmp, 'none')}, {'if_cold': 'later'}, {'status_file': 'rel.txt'}, {'name': ''}, {'command': ' '},
                   {'report': 'later'}, {'expected_minutes': 0}, {'expected_minutes': -1}, {'expected_minutes': 'x'}, {'expected_minutes': float('inf')}, {'expected_minutes': float('nan')}):
            with self.assertRaises(ValueError, msg=kw):
                self.start('echo ok', **kw)
        self.assertFalse(os.path.exists(os.path.join(self.tmp, 'bg')))

    def test_the_command_is_trimmed_and_holds_no_line_break(self):  # cmd.exe stops at the first one, with code 0
        r = self.start('\r\necho hi\n')
        self.assertEqual(self.finished(r['chain'])['jobs'][0]['command'], 'echo hi')
        with self.assertRaises(ValueError):
            self.start('echo a\necho b')

    def test_a_network_folder_is_refused(self):  # cmd.exe would run in C:\\Windows
        for cwd in ('\\\\localhost\\C$', '//localhost/C$', '\\\\?\\' + self.tmp):
            with mock.patch('bg.os.path.isdir', return_value=True), mock.patch('bg._launch') as launch, self.assertRaisesRegex(ValueError, 'drive letter'):
                self.start('echo hi', cwd=cwd)
            launch.assert_not_called()

    def test_job_fields(self):
        r = self.start('echo ok', report='now', expected_minutes=2.5, status_file=os.path.join(self.tmp, 'st.txt'))
        j = self.finished(r['chain'])['jobs'][0]
        self.assertEqual((j['id'], j['report'], j['expected_minutes'], j['state'], j['error']), (1, 'now', 2.5, 'done', None))
        self.assertEqual((j['dir'], j['log']), (os.path.join(r['chain'], '1'), os.path.join(r['chain'], '1', 'log.txt')))

    def test_prune_old(self):
        old, new, first = (os.path.join(self.tmp, 'bg', n) for n in ('s-20261101-101010-ab_1cd2e', 's-20261102-101010-zz', 's-20261101-101010'))
        for d, days in ((old, 8), (new, 6), (first, 8)):  # `first`: the name of the first version, an empty folder
            os.makedirs(d)
            t = time.time() - days * 86400
            os.utime(d, (t, t))
        self.finished(self.start('echo ok')['chain'])
        self.assertEqual((os.path.exists(old), os.path.exists(new), os.path.exists(first)), (False, True, False))

    def test_prune_keeps_the_owners_folders(self):  # the index may lie in a folder that has a `bg` of the owner
        theirs = [os.path.join(self.tmp, 'bg', n) for n in ('photos 2019', 'backup-20190101-120000')]
        for d in theirs:
            os.makedirs(d)
            with open(os.path.join(d, 'a.jpg'), 'w') as f:
                f.write('x')
            os.utime(d, (time.time() - 30 * 86400,) * 2)
        bg._prune(self.tmp)
        self.assertEqual([os.listdir(d) for d in theirs], [['a.jpg']] * 2)

    def test_second_start_queues_while_running(self):
        cmd, go = self.hold()
        r1 = self.start(cmd)
        self.assertEqual((r1['queued'], r1['position'], r1['job']), (False, 0, 1))
        r2 = self.start('echo two', chain=r1['chain'])
        self.assertEqual((r2['queued'], r2['position'], r2['chain'], r2['job'], r2['pid']), (True, 1, r1['chain'], 2, None))
        self.assertEqual(self.q(r1['chain'])['jobs'][1]['state'], 'waiting')
        go()
        self.finished(r1['chain'])

    def test_chain_runs_jobs_in_order_and_closes(self):
        out = os.path.join(self.tmp, 'out.txt')
        d = self.idle('echo a>>"%s"' % out, 'echo b>>"%s"' % out, 'echo c>>"%s"' % out)
        bg.resume(d, False)
        q = self.finished(d)
        self.assertEqual([j['state'] for j in q['jobs']], ['done'] * 3)
        self.assertEqual([j['code'] for j in q['jobs']], [0, 0, 0])
        self.assertLessEqual(q['jobs'][0]['ended'], q['jobs'][1]['started'])
        with open(out) as f:
            self.assertEqual(f.read().split(), ['a', 'b', 'c'])
        self.assertTrue(os.path.exists(q['jobs'][2]['log']))

    def test_job_added_at_close_runs_once(self):
        d = self.idle('echo first')
        out = os.path.join(self.tmp, 'late.txt')
        real, seen, added = bg._read, [], []

        def read(chain):
            q = real(chain)
            if not seen and not any(j['state'] in ('waiting', 'running') for j in q['jobs']):  # only _take's read: "no waiting", before closed
                t = threading.Thread(target=lambda: added.append(self.start('echo x>>"%s"' % out, chain=d)))
                seen.append(t)
                t.start()
                time.sleep(0.5)  # the start waits on queue.lock until the wrapper has closed the chain
            return q

        with mock.patch('bg._read', read):
            bg.wrap(d)
        seen[0].join()
        r = added[0]
        self.assertFalse(r['queued'])  # closed: a new chain
        self.assertNotEqual(r['chain'], d)
        self.finished(r['chain'])
        with open(out) as f:
            self.assertEqual(f.read().split(), ['x'])
        self.assertEqual(len(self.q(d)['jobs']), 1)

    def test_failed_job_does_not_stop_queue(self):
        gone = os.path.join(self.tmp, 'gone')
        os.makedirs(gone)
        d = self.idle('exit 3')
        with mock.patch('bg._launch', return_value=1):
            self.start('echo no', chain=d, cwd=gone)
            self.start('echo yes', chain=d)
        shutil.rmtree(gone)
        bg.resume(d, False)
        jobs = self.finished(d)['jobs']
        self.assertEqual([j['state'] for j in jobs], ['done'] * 3)
        self.assertEqual((jobs[0]['code'], jobs[0]['error']), (3, None))
        self.assertIsNone(jobs[1]['code'])
        self.assertTrue(jobs[1]['error'])
        self.assertEqual(jobs[2]['code'], 0)

    def test_enqueue_after_remove_gets_a_fresh_id(self):
        d = self.idle('echo a', 'echo b', 'echo c')
        bg.queue_edit(d, 'remove', rev=bg.queue_edit(d, 'list')['rev'], id=2)
        r = self.start('echo d', chain=d)  # the chain is dead: this resumes it
        self.assertEqual(r['job'], 4)
        q = self.finished(d)
        self.assertEqual([(j['id'], j['state']) for j in q['jobs']], [(1, 'done'), (3, 'done'), (4, 'done')])
        self.assertEqual(len({j['dir'] for j in q['jobs']}), 3)

    def test_order_on_an_empty_queue_is_a_clean_noop(self):
        d = self.idle('echo a')
        q = self.q(d)
        q['jobs'][0]['state'] = 'done'
        self.put(d, q)
        r = bg.queue_edit(d, 'order', rev=q['rev'], ids=None)
        self.assertEqual(r['waiting'], [])

    def test_failed_launch_takes_the_job_back(self):
        err = RuntimeError('x')
        with mock.patch('bg._launch', side_effect=err), self.assertRaises(RuntimeError):
            self.start('echo new')
        self.assertEqual(os.listdir(os.path.join(self.tmp, 'bg')), [])  # no orphan chain folder
        d = self.idle('echo a')
        with mock.patch('bg._launch', side_effect=err), self.assertRaises(RuntimeError):
            self.start('echo b', chain=d)
        q = self.q(d)
        self.assertEqual([j['id'] for j in q['jobs']], [1])
        self.assertFalse(os.path.exists(os.path.join(d, '2')))

    def test_order_and_remove_with_rev(self):
        d = self.idle('a', 'b', 'c', 'd')
        r = bg.queue_edit(d, 'list')
        self.assertEqual([j['id'] for j in r['waiting']], [1, 2, 3, 4])
        self.assertEqual(r['waiting'][0]['report'], 'end')
        r = bg.queue_edit(d, 'order', rev=r['rev'], ids=[3, 1, 4, 2])
        self.assertFalse(r['stale'])
        self.assertEqual([j['id'] for j in r['waiting']], [3, 1, 4, 2])
        self.assertEqual([j['id'] for j in self.q(d)['jobs'] if j['state'] == 'waiting'], [3, 1, 4, 2])
        rev = r['rev']
        r = bg.queue_edit(d, 'remove', rev=rev, id=1)
        self.assertEqual(([j['id'] for j in r['waiting']], r['rev'] > rev), ([3, 4, 2], True))
        for bad in ([3, 4], [3, 4, 2, 2], [3, 4, 2, 9]):
            with self.assertRaises(ValueError):
                bg.queue_edit(d, 'order', rev=r['rev'], ids=bad)
        with self.assertRaises(ValueError):
            bg.queue_edit(d, 'remove', rev=r['rev'], id=1)

    def test_stale_rev_changes_nothing(self):
        d = self.idle('a', 'b')
        rev = bg.queue_edit(d, 'list')['rev']
        for kw in ({'action': 'order', 'ids': [2, 1]}, {'action': 'remove', 'id': 1}):
            r = bg.queue_edit(d, rev=rev - 1, **kw)
            self.assertEqual((r['stale'], r['rev'], [j['id'] for j in r['waiting']]), (True, rev, [1, 2]))

    def test_resume_marks_running_lost_and_runs_waiting(self):
        d = self.idle('echo a', 'echo b')
        q = self.q(d)
        q['jobs'][0]['state'] = 'running'
        self.put(d, q)
        self.assertEqual(bg.resume(d, False), {'resumed': True, 'alive': False, 'stopped': False})
        q = self.finished(d)
        self.assertEqual([j['state'] for j in q['jobs']], ['lost', 'done'])
        self.assertTrue(q['jobs'][0]['ended'])
        self.assertEqual(bg.resume(d, False), {'resumed': False, 'alive': False, 'stopped': False})  # nothing waits: stays closed

    def test_resume_of_a_live_chain_does_nothing(self):
        cmd, go = self.hold()
        r = self.start(cmd)
        self.assertEqual(bg.resume(r['chain'], False), {'resumed': False, 'alive': True, 'stopped': False})
        go()
        self.finished(r['chain'])

    def test_start_into_a_dead_chain_resumes_it(self):
        d = self.idle('echo a')
        r = self.start('echo b', chain=d)
        self.assertEqual((r['queued'], r['job']), (True, 2))
        self.assertIsNotNone(r['pid'])
        self.assertEqual([j['state'] for j in self.finished(d)['jobs']], ['done', 'done'])

    def test_start_into_a_stopped_chain_queues_and_waits_for_the_owner(self):
        d = self.idle('echo a')
        with mock.patch('bg._launch', return_value=1):
            bg.resume(d, True)
            bg.resume(d, True)  # the second automatic restart is refused: the chain is stopped
        with mock.patch('bg._launch') as launch:
            r = self.start('echo b', chain=d)
            launch.assert_not_called()
        self.assertEqual((r['queued'], r['job'], r['position'], r['pid']), (True, 2, 2, None))
        self.assertIs(r['stopped'], True)
        self.assertEqual([j['state'] for j in self.q(d)['jobs']], ['waiting', 'waiting'])
        self.assertFalse(bg.alive(d))

    def test_a_stopped_queue_keeps_its_number_at_each_check(self):  # or the list the owner just saw is refused
        d = self.idle('echo a')
        with mock.patch('bg._launch', return_value=1):
            bg.resume(d, True)
            bg.resume(d, True)
        rev = self.q(d)['rev']
        bg.resume(d, True)
        self.assertEqual((self.q(d)['rev'], bg.resume(d, True)['stopped']), (rev, True))

    def test_unreadable_queue_is_a_closed_chain_and_the_run_starts_a_new_one(self):
        d = self.idle('echo a')
        with open(os.path.join(d, 'queue.json'), 'w') as f:
            f.write('x')  # cut by a power loss
        r = self.start('echo b', chain=d)
        self.assertEqual((r['queued'], r['job']), (False, 1))
        self.assertNotEqual(r['chain'], d)
        self.assertEqual(self.finished(r['chain'])['jobs'][0]['state'], 'done')

    def test_auto_resume_twice_in_a_row_stops(self):
        d = self.idle('echo a')
        with mock.patch('bg._launch', return_value=1) as launch:
            self.assertEqual(bg.resume(d, True), {'resumed': True, 'alive': False, 'stopped': False})
            self.assertEqual(bg.resume(d, True), {'resumed': False, 'alive': False, 'stopped': True})
            self.assertEqual(launch.call_count, 1)
        self.assertTrue(self.q(d)['auto_restarted'])

    def test_clean_finish_resets_auto_restarted(self):
        d = self.idle('echo a')
        bg.resume(d, True)
        self.assertFalse(self.finished(d)['auto_restarted'])

    def test_only_one_of_two_resumes_starts(self):
        cmd, go = self.hold()
        d = self.idle(cmd)
        res = []
        ts = [threading.Thread(target=lambda: res.append(bg.resume(d, False))) for _ in range(2)]
        for t in ts:
            t.start()
        for t in ts:
            t.join()
        self.assertEqual(sorted(r['resumed'] for r in res), [False, True])
        go()
        self.finished(d)

    def test_prune_keeps_chain_with_waiting(self):
        d = self.idle('echo a')
        t = time.time() - 9 * 86400
        os.utime(d, (t, t))
        self.finished(self.start('echo ok')['chain'])
        self.assertTrue(os.path.exists(d))
        q = self.q(d)
        q['jobs'][0]['state'] = 'done'
        self.put(d, q)
        os.utime(d, (t, t))
        self.finished(self.start('echo ok')['chain'])
        self.assertFalse(os.path.exists(d))


if __name__ == '__main__':
    unittest.main()
