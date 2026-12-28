import _winapi
import ctypes
import io
import contextlib
import hashlib
import json
import os
import re
import shutil
import subprocess
import sys
import tarfile
import tempfile
import threading
import unittest
from unittest import mock

import agents
import bg
import cg
import sandbox
import sandbox_t
import texts
from test_texts import use_lang

SCRIPTS = os.path.dirname(os.path.abspath(__file__))
PLUGIN = os.path.dirname(SCRIPTS)
T_PY = os.path.join(SCRIPTS, 'sandbox_t.py')

# a fake engine: it notes every call in the log file and says ok
STUB = r'''
import json, sys
log, mode = sys.argv[1], sys.argv[2]
task = json.loads(sys.stdin.buffer.read().decode('utf-8'))
if mode == 'sandbox-rights' and log.endswith('old.log'):
    print(json.dumps({'ok': False, 'error': 'unknown command: sandbox-rights'}))
    sys.exit(2)
with open(log, 'a', encoding='utf-8') as f:
    f.write(json.dumps([mode, task]) + '\n')
print(json.dumps({'ok': True, 'exit': 0, 'killed': False, 'stdout': 'ran', 'stderr': ''} if mode == 'sandbox' else {'ok': True}))
'''


def write(path, text):
    os.makedirs(os.path.dirname(path), exist_ok=True)
    with open(path, 'w', encoding='utf-8', newline='') as f:
        f.write(text)


def read(path):
    with open(path, encoding='utf-8') as f:
        return f.read()


def git(root, *args):
    subprocess.run(['git', '-C', root, '-c', 'user.name=t', '-c', 'user.email=t@t', '-c', 'commit.gpgsign=false', *args],
                   check=True, capture_output=True)


def repo(root, **files):
    os.makedirs(root)
    git(root, 'init', '-q')
    for name, text in {'a.txt': 'alpha\n', **files}.items():
        write(os.path.join(root, name), text)
    git(root, 'add', '-A')
    git(root, 'commit', '-q', '-m', 'first')


def fake_python(folder, numpy='1'):
    """A small tree laid out as an installed Python: what is copied and what is left shows on it."""
    for name in ('python.exe', 'python3.dll', 'NEWS.txt', 'DLLs/_x.pyd', 'Lib/os.py', 'Lib/json/__init__.py', 'Lib/test/t.py',
                 'Lib/tkinter/t.py', 'Lib/json/__pycache__/x.%s.pyc' % sys.implementation.cache_tag, 'Lib/json/__pycache__/x.cpython-30.pyc', 'Lib/site-packages/other/o.py', 'Scripts/pip.exe',
                 'Lib/site-packages/numpy/__init__.py', 'Lib/site-packages/numpy-%s.dist-info/METADATA' % numpy):
        write(os.path.join(folder, name), name)


class Base(unittest.TestCase):
    def setUp(self):
        use_lang(self, 'en')
        d = tempfile.TemporaryDirectory()
        self.addCleanup(d.cleanup)
        self.tmp = os.path.realpath(d.name)
        self.home = os.path.join(self.tmp, 'alethite')
        self.base = self.home + '-sandbox'
        self.project = os.path.join(self.tmp, 'project')
        os.makedirs(self.home)
        self.log = os.path.join(self.tmp, 'engine.log')
        write(os.path.join(self.tmp, 'stub.py'), STUB)
        self.python = os.path.join(self.tmp, 'Python')
        fake_python(self.python)
        for patch in (mock.patch.object(agents, '_spawn_cmd', lambda *a: [sys.executable, os.path.join(self.tmp, 'stub.py'), self.log]),
                      mock.patch.object(sys, 'base_prefix', self.python),
                      mock.patch.object(sandbox, '_site_dirs', lambda: [os.path.join(sys.base_prefix, 'Lib', 'site-packages')])):
            patch.start()
            self.addCleanup(patch.stop)
        self.clock = 1_000_000.0
        clock = mock.patch.object(sandbox, '_now', lambda: self.clock)
        clock.start()
        self.addCleanup(clock.stop)

    def new(self, project=None, packages=()):
        return sandbox.new(project or self.project, list(packages), self.home, PLUGIN)

    def made(self, project=None, packages=()):
        """A successful `new`, after the wait that frees the sandbox of the run before."""
        self.clock += sandbox.IDLE
        out = self.new(project, packages)
        self.assertTrue(out.get('ok'), out)
        return out

    def run_in(self, copy, command='x'):
        return sandbox.run(copy, command, None, 5, self.home, PLUGIN)

    def root(self, out):
        return os.path.join(self.base, out['copy'].rsplit('-', 1)[0])

    def calls(self):
        if not os.path.exists(self.log):
            return []
        return [json.loads(line) for line in read(self.log).splitlines()]


class CopyTest(Base):
    def test_a_copy_holds_the_working_tree_and_no_ignored_file(self):
        repo(self.project, **{'.gitignore': '.env\n', 'sub/b.txt': 'beta\n', 'gone.txt': 'x'})
        write(os.path.join(self.project, 'a.txt'), 'changed\n')
        write(os.path.join(self.project, 'new.txt'), 'new\n')
        write(os.path.join(self.project, '.env'), 'SECRET')
        os.remove(os.path.join(self.project, 'gone.txt'))
        out = self.made()
        copy = os.path.join(self.root(out), 'repo')
        self.assertEqual(read(os.path.join(copy, 'a.txt')), 'changed\n')
        self.assertEqual(read(os.path.join(copy, 'new.txt')), 'new\n')
        self.assertEqual(read(os.path.join(copy, 'sub', 'b.txt')), 'beta\n')
        for name in ('.env', '.git', 'gone.txt'):
            self.assertFalse(os.path.exists(os.path.join(copy, name)), name)
        self.assertEqual(out['files'], 4)
        self.assertRegex(out['copy'], r'\Aproject-[0-9a-f]{12}-[0-9a-f]{6}\Z')
        self.assertRegex(out['state'], r'\A[0-9a-f]{12}\+[0-9a-f]{8}\Z')
        self.assertEqual(read(os.path.join(self.root(out), 't.py')), read(T_PY))
        self.assertEqual(self.calls(), [['sandbox-rights', {}], ['sandbox-rights', {'work': self.root(out)}],
                                        ['sandbox-grant', {'work': self.root(out), 'write': ['repo', 'tmp', 'home', 'scenarios', 'old']}]])

    def test_a_subfolder_is_the_same_project(self):
        repo(self.project, **{'sub/b.txt': 'b'})
        one = self.made()
        two = self.made(os.path.join(self.project, 'sub'))
        self.assertEqual(self.root(one), self.root(two))
        self.assertNotEqual(one['copy'], two['copy'])

    def test_a_link_in_the_project_is_not_followed(self):
        repo(self.project)
        other = os.path.join(self.tmp, 'other')
        write(os.path.join(other, 'foreign.txt'), 'kiwi')
        _winapi.CreateJunction(other, os.path.join(self.project, 'link'))
        out = self.made()
        self.assertFalse(os.path.exists(os.path.join(self.root(out), 'repo', 'link')))

    def test_the_second_new_keeps_python_and_scenarios_and_drops_the_rest(self):
        repo(self.project)
        root = self.root(self.made())
        write(os.path.join(root, 'scenarios', 's.py'), 'keep')
        mark = os.path.join(root, 'tools', 'python', 'mark')
        write(mark, 'keep')
        planted = [os.path.join(root, d, 'planted') for d in ('repo', 'tmp', 'home')]
        for p in planted:
            write(p, 'x')
        os.chmod(planted[0], 0o444)  # a read-only file goes too
        self.made()
        self.assertEqual(read(os.path.join(root, 'scenarios', 's.py')), 'keep')
        self.assertEqual(read(mark), 'keep')
        self.assertEqual([p for p in planted if os.path.exists(p)], [])

    def test_a_junction_left_in_the_sandbox_is_removed_and_not_followed(self):
        repo(self.project)
        root = self.root(self.made())
        other = os.path.join(self.tmp, 'other')
        write(os.path.join(other, 'foreign.txt'), 'kiwi')
        _winapi.CreateJunction(other, os.path.join(root, 'repo', 'link'))
        os.rmdir(os.path.join(root, 'scenarios'))
        _winapi.CreateJunction(other, os.path.join(root, 'scenarios'))
        self.made()
        self.assertEqual(os.listdir(other), ['foreign.txt'])
        self.assertEqual(os.listdir(os.path.join(root, 'scenarios')), [])

    def test_a_read_only_junction_goes_and_its_target_stays(self):
        repo(self.project)
        root = self.root(self.made())
        other = os.path.join(self.tmp, 'other')
        write(os.path.join(other, 'foreign.txt'), 'kiwi')
        link = os.path.join(root, 'repo', 'link')
        _winapi.CreateJunction(other, link)
        ctypes.windll.kernel32.SetFileAttributesW(link, 1)
        os.chmod(os.path.join(other, 'foreign.txt'), 0o444)
        self.made()
        self.assertFalse(os.path.lexists(link))
        self.assertEqual(os.listdir(other), ['foreign.txt'])
        os.chmod(os.path.join(other, 'foreign.txt'), 0o666)

    def test_an_old_copy_goes_and_what_its_junction_points_at_stays(self):
        other = os.path.join(self.tmp, 'other')
        write(os.path.join(other, 'foreign.txt'), 'kiwi')
        for name, gone in (('vanishes', True), ('idle', False)):
            project = os.path.join(self.tmp, name)
            repo(project)
            root = self.root(self.made(project))
            _winapi.CreateJunction(other, os.path.join(root, 'repo', 'link'))
            if gone:
                os.rename(project, project + '.moved')
                self.clock += 86400
            else:
                self.clock += 31 * 86400
            repo(os.path.join(self.tmp, name + '-next'))
            os.remove(self.log)
            self.made(os.path.join(self.tmp, name + '-next'))
            self.assertFalse(os.path.exists(root), name)
            self.assertFalse(os.path.exists(root + '.json'), name)
            self.assertIn(['sandbox-drop', {'work': root}], self.calls())
            self.assertEqual(os.listdir(other), ['foreign.txt'])

    def test_a_fresh_sandbox_of_another_project_stays(self):
        repo(self.project)
        repo(self.project + '2')
        root = self.root(self.made())
        self.made(self.project + '2')
        self.assertTrue(os.path.isdir(root))

    def unused(self, age, **record):
        """A sandbox with a scenario whose record says `record`, `age` seconds after its use; a `new` elsewhere runs then."""
        repo(self.project)
        repo(self.project + '2')
        root = self.root(self.made())
        write(os.path.join(root, 'scenarios', 's.py'), 'keep')
        if record:
            sandbox._write(self.base, os.path.basename(root), dict(sandbox._record(self.base, os.path.basename(root)), **record))
        self.clock += age - sandbox.IDLE
        self.made(self.project + '2')
        return os.path.isfile(os.path.join(root, 'scenarios', 's.py'))

    def absent_drive(self):
        return next(d + ':\\proj' for d in 'QRSTUVWXY' if not os.path.exists(d + ':\\'))

    def test_a_project_on_a_drive_that_is_away_stays(self):
        self.assertTrue(self.unused(40 * 86400, project=self.absent_drive()))

    def test_a_gone_project_whose_parent_is_gone_too_stays(self):
        self.assertTrue(self.unused(2 * 86400, project=os.path.join(self.tmp, 'away', 'gone'), free=True))

    def test_a_gone_project_used_a_minute_ago_stays(self):
        self.assertTrue(self.unused(60 + sandbox.IDLE, project=os.path.join(self.tmp, 'gone'), free=True))

    def test_a_gone_project_that_was_busy_a_minute_ago_stays(self):
        self.assertTrue(self.unused(60 + sandbox.IDLE, project=os.path.join(self.tmp, 'gone')))

    def test_an_empty_record_deletes_nothing(self):
        repo(self.project)
        repo(self.project + '2')
        root = self.root(self.made())
        write(root + '.json', '')
        self.clock += 40 * 86400
        self.made(self.project + '2')
        self.assertTrue(os.path.isdir(root))

    def test_an_unreadable_record_of_its_own_project_is_busy_for_15_minutes(self):
        repo(self.project)
        record = self.root(self.made()) + '.json'
        write(record, '{')
        os.utime(record, (self.clock, self.clock))
        self.clock += sandbox.IDLE - 1
        self.assertEqual(self.new(), {'ok': False, 'error': texts.t('sandbox_busy')})
        self.clock += 1
        self.assertTrue(self.new()['ok'])

    def old_ones(self, n):
        roots = []
        for i in range(n):
            repo(self.project + str(i))
            roots.append(self.root(self.made(self.project + str(i))))
        self.clock += 31 * 86400
        repo(self.project)
        return roots

    def test_a_few_old_ones_go_per_new_and_outside_the_lock(self):
        roots, free = self.old_ones(4), []

        def drop(base, pid, *a):
            thread = threading.Thread(target=lambda: sandbox._touch(base, pid, 'no such run'), daemon=True)  # takes the lock
            thread.start()
            thread.join(3)
            free.append(not thread.is_alive())
            real(base, pid, *a)
        real = sandbox._remove
        with mock.patch.object(sandbox, '_remove', drop):
            self.made()
        self.assertEqual((free, sum(map(os.path.isdir, roots))), ([True, True], 2))

    def test_a_removal_that_fails_leaves_the_new_working(self):
        roots = self.old_ones(1)
        with mock.patch.object(sandbox, '_remove', side_effect=RuntimeError('boom')):
            out = self.new()
        self.assertTrue(out['ok'], out)
        self.assertTrue(os.path.isdir(roots[0]))
        self.assertTrue(self.new(self.project + '0')['ok'])  # its own project is not held by the failed removal

    def test_scenarios_outlive_the_removal_of_their_sandbox(self):
        roots = self.old_ones(1)
        write(os.path.join(roots[0], 'scenarios', 's.py'), 'keep')
        self.made()
        self.assertEqual(os.listdir(roots[0]), ['scenarios'])
        self.assertEqual(read(os.path.join(roots[0], 'scenarios', 's.py')), 'keep')
        self.assertTrue(os.path.isfile(roots[0] + '.json'))
        self.clock += 31 * 86400
        os.remove(self.log)
        self.made()  # what is left is not removed again
        self.assertNotIn(['sandbox-drop', {'work': roots[0]}], self.calls())
        self.made(self.project + '0')
        self.assertEqual(read(os.path.join(roots[0], 'scenarios', 's.py')), 'keep')

    def test_a_worktree_names_the_scenarios_of_its_main_clone(self):
        repo(self.project)
        tree = os.path.join(self.tmp, 'tree')
        git(self.project, 'worktree', 'add', '-q', tree)
        scenarios = os.path.join(self.root(self.made()), 'scenarios')
        self.assertIsNone(self.made(tree).get('note'))
        write(os.path.join(scenarios, 's.py'), 'x')
        self.assertEqual(self.made(tree)['note'], texts.t('sandbox_main_scenarios', path=scenarios))

    def test_only_a_12_hex_folder_is_cleaned(self):
        repo(self.project)
        write(os.path.join(self.base, 'mine', 'keep.txt'), 'x')
        self.made()
        self.assertTrue(os.path.exists(os.path.join(self.base, 'mine', 'keep.txt')))


class LeftOutTest(Base):
    def long_file(self, top, *parts):
        path = sandbox.os.path.join(top, *parts)
        os.makedirs('\\\\?\\' + os.path.dirname(path), exist_ok=True)
        with open('\\\\?\\' + path, 'w') as f:
            f.write('long')
        return path

    def test_long_paths_are_copied_and_said(self):
        repo(self.project)
        self.addCleanup(sandbox._delete, self.project)
        self.addCleanup(sandbox._delete, self.base)
        deep = ['d' * 100, 'e' * 100]
        self.long_file(self.project, *deep, 'f' * (270 - len(self.project) - 203))  # long in the project
        self.long_file(self.project, 'g' * (255 - len(self.project) - 1))  # long only in the sandbox
        git(self.project, '-c', 'core.longpaths=true', 'add', '-A')
        out = self.made()
        self.assertEqual(out['files'], 3, out)
        self.assertEqual(out['note'], texts.t('sandbox_long_paths', n=2))
        write(os.path.join(self.root(out), 'scenarios', 'x'), 'x')
        self.long_file(os.path.join(self.root(out), 'scenarios'), *deep, 'h' * 60)
        self.assertTrue(self.made()['ok'])

    def test_very_deep_folders_left_behind_do_not_break_the_next_new(self):
        repo(self.project)
        self.addCleanup(sandbox._delete, self.base)
        deep = sandbox._long(os.path.join(self.root(self.made()), 'tmp'))
        for _ in range(1100):
            deep = os.path.join(deep, 'd')
            os.mkdir(deep)
        self.assertTrue(self.made()['ok'])

    def test_a_file_that_cannot_be_copied_is_counted_and_named(self):
        repo(self.project, **{'b.txt': 'b', 'c.txt': 'c'})
        real = shutil.copyfile

        def copy(source, target):
            if source.endswith('a.txt'):
                raise FileNotFoundError(2, 'no')
            if source.endswith('b.txt'):
                raise PermissionError(13, 'locked')
            return real(source, target)
        with mock.patch.object(shutil, 'copyfile', copy):
            out = self.made()
        self.assertEqual(out['files'], 1)
        self.assertEqual(out['note'], texts.t('sandbox_not_copied', n=2, name='a.txt'))

    def test_a_file_that_could_not_be_copied_is_not_left_empty(self):
        repo(self.project)
        real = shutil.copyfile

        def copy(source, target):
            if source.endswith('a.txt'):
                with open(target, 'w'):
                    pass
                raise PermissionError(13, 'locked')
            return real(source, target)
        with mock.patch.object(shutil, 'copyfile', copy):
            out = self.made()
        self.assertFalse(os.path.exists(os.path.join(self.root(out), 'repo', 'a.txt')))

    def test_another_copy_error_fails_new_with_its_reason(self):
        repo(self.project)
        real = shutil.copyfile
        full = OSError(28, 'No space left on device')

        def copy(source, target):
            if source.endswith('a.txt'):
                raise full
            return real(source, target)
        with mock.patch.object(shutil, 'copyfile', copy):
            self.assertEqual(self.new(), {'ok': False, 'error': texts.t('sandbox_failed', e=full)})

    def test_a_tracked_file_that_is_a_folder_now_is_not_called_a_submodule(self):
        repo(self.project)
        os.remove(os.path.join(self.project, 'a.txt'))
        write(os.path.join(self.project, 'a.txt', 'in.txt'), 'x')
        out = self.made()
        self.assertEqual((out['files'], out.get('note')), (1, None))

    def test_the_sandboxes_are_never_copied(self):
        self.home = os.path.join(self.project, 'Inner')
        self.base = self.home + '-sandbox'
        repo(self.project)
        write(os.path.join(self.base, '0123456789ab', 'other.txt'), 'x')
        out = self.made()
        again = self.made()
        self.assertFalse(os.path.exists(os.path.join(self.root(out), 'repo', 'Inner-sandbox')))
        self.assertEqual((again['files'], again['state']), (1, out['state']))
        self.assertEqual(sandbox.state(self.project, self.home)['state'], out['state'])

    def test_the_mods_own_folder_is_never_copied(self):
        self.home = os.path.join(self.project, 'alethite')
        self.base = self.home + '-sandbox'
        far = os.path.join(self.project, 'far')
        repo(self.project, **{'skills/s.md': 's'})
        write(os.path.join(self.home, 'index.db'), 'PRIVATE')
        write(os.path.join(self.home, 'settings.json'), json.dumps({'indexDir': far}))
        write(os.path.join(far, 'index.db'), 'PRIVATE')
        out = self.made(os.path.join(self.project, 'skills'))
        self.assertEqual(sorted(os.listdir(os.path.join(self.root(out), 'repo'))), ['a.txt', 'skills'])
        self.assertEqual(out['note'], texts.t('sandbox_own_left', names='alethite, far'))
        self.assertEqual(sandbox.state(self.project, self.home)['state'], out['state'])
        repo(os.path.join(self.home, 'inner'))
        self.assertEqual(self.new(os.path.join(self.home, 'inner')), {'ok': False, 'error': texts.t('sandbox_own_folder')})

    def test_files_behind_a_junction_are_named(self):
        repo(self.project, **{'lib/m.py': 'm', 'lib/n.py': 'n'})
        other = os.path.join(self.tmp, 'other')
        shutil.move(os.path.join(self.project, 'lib'), other)
        _winapi.CreateJunction(other, os.path.join(self.project, 'lib'))
        out = self.made()
        self.assertEqual((out['files'], out.get('note')), (1, texts.t('sandbox_links', names='lib')))

    def test_submodules_and_nested_repositories_are_named(self):
        repo(self.project)
        repo(os.path.join(self.project, 'nested'))
        repo(os.path.join(self.project, 'sub'))
        git(self.project, 'add', 'sub')  # a gitlink, as a submodule is
        out = self.made()
        self.assertEqual(out['note'], texts.t('sandbox_left_out', names='nested, sub'))
        self.assertEqual(out['files'], 1)


class PythonTest(Base):
    def setUp(self):
        super().setUp()
        repo(self.project)

    def python_of(self, out):
        return os.path.join(self.root(out), 'tools', 'python')

    def test_what_is_copied(self):
        tree = self.python_of(self.made(packages=['numpy']))
        for name in ('python.exe', 'python3.dll', 'DLLs/_x.pyd', 'Lib/os.py', 'Lib/json/__init__.py', 'Lib/site-packages/numpy/__init__.py',
                     'Lib/site-packages/numpy-1.dist-info/METADATA', 'Lib/site-packages/sitecustomize.py'):
            self.assertTrue(os.path.isfile(os.path.join(tree, name)), name)
        for name in ('NEWS.txt', 'Scripts', 'Lib/test', 'Lib/tkinter', 'Lib/json/__pycache__/x.cpython-30.pyc', 'Lib/site-packages/other'):
            self.assertFalse(os.path.exists(os.path.join(tree, name)), name)
        # the compiled files come along, and their sources keep their time: else they are not used
        self.assertTrue(os.path.isfile(os.path.join(tree, 'Lib', 'json', '__pycache__', 'x.%s.pyc' % sys.implementation.cache_tag)))
        self.assertEqual(os.stat(os.path.join(tree, 'Lib', 'os.py')).st_mtime_ns, os.stat(os.path.join(self.python, 'Lib', 'os.py')).st_mtime_ns)

    def test_another_version_or_package_list_builds_it_anew(self):
        mark = os.path.join(self.python_of(self.made()), 'mark')
        for packages, version in ((['numpy'], sys.version), (['numpy'], '3.99.0'), ([], '3.99.0')):
            write(mark, 'x')
            with mock.patch.object(sys, 'version', version):
                self.made(packages=packages)
            self.assertFalse(os.path.exists(mark), (packages, version))
        write(mark, 'x')
        with mock.patch.object(sys, 'version', '3.99.0'):
            self.made()
        self.assertTrue(os.path.exists(mark))

    def test_an_upgraded_package_is_taken(self):
        tree = self.python_of(self.made(packages=['numpy']))
        packed = os.path.join(self.python, 'Lib', 'site-packages')
        os.rename(os.path.join(packed, 'numpy-1.dist-info'), os.path.join(packed, 'numpy-2.dist-info'))
        self.made(packages=['numpy'])
        self.assertTrue(os.path.isdir(os.path.join(tree, 'Lib', 'site-packages', 'numpy-2.dist-info')))

    def test_a_failed_build_keeps_the_old_one_and_says_so(self):
        tree = self.python_of(self.made())
        out = self.made(packages=['absent'])
        self.assertIn('absent', out['note'])
        self.assertTrue(os.path.isfile(os.path.join(tree, 'python.exe')))
        self.assertFalse(os.path.exists(tree + '.new'))

    def numpy_in(self, out):
        return os.path.isfile(os.path.join(self.python_of(out), 'Lib', 'site-packages', 'numpy', '__init__.py'))

    def test_a_new_that_failed_late_does_not_leave_the_wrong_python(self):
        self.made(packages=['numpy'])
        with mock.patch.object(sandbox, '_state', side_effect=sandbox._No('late')):
            self.clock += sandbox.IDLE
            self.assertFalse(self.new()['ok'])
        self.assertTrue(self.numpy_in(self.made(packages=['numpy'])))

    def test_a_python_left_aside_by_a_killed_run_survives_a_failed_build(self):
        tree = self.python_of(self.made())
        os.rename(tree, tree + '.old')
        out = self.made(packages=['absent'])
        self.assertIn('absent', out['note'])
        self.assertTrue(os.path.isfile(os.path.join(tree, 'python.exe')))

    def test_a_package_named_as_pip_names_it_is_not_taken_without_its_code(self):
        write(os.path.join(self.python, 'Lib', 'site-packages', 'PyYAML-6.dist-info', 'METADATA'), 'x')
        out = self.new(packages=['PyYAML'])
        self.assertEqual(out, {'ok': False, 'error': texts.t('sandbox_import_name', name='PyYAML')})

    def test_a_package_of_one_file_is_found(self):
        packed = os.path.join(self.python, 'Lib', 'site-packages')
        for name in ('six.py', 'six-1.dist-info/METADATA', 'sixty.py', 'fast.cp311-win_amd64.pyd'):
            write(os.path.join(packed, name), name)
        inside = os.listdir(os.path.join(self.python_of(self.made(packages=['six', 'fast'])), 'Lib', 'site-packages'))
        self.assertEqual(sorted(inside), ['fast.cp311-win_amd64.pyd', 'sitecustomize.py', 'six-1.dist-info', 'six.py'])

    def test_a_missing_package_with_no_old_python_is_an_error(self):
        out = self.new(packages=['absent'])
        self.assertFalse(out['ok'])
        self.assertIn('absent', out['error'])
        self.assertTrue(self.new()['ok'])  # the failed run does not hold the sandbox

    def test_a_package_name_is_a_name(self):
        for bad in ([''], ['../x'], 'numpy', [1]):
            self.assertFalse(sandbox.new(self.project, bad, self.home, PLUGIN)['ok'], bad)


def crate_of(members):
    """A .crate of these (name, data or a link's target) and its sha256."""
    out = io.BytesIO()
    with tarfile.open(fileobj=out, mode='w:gz') as archive:
        for name, data in members:
            info = tarfile.TarInfo(name)
            if isinstance(data, bytes):
                info.size = len(data)
                archive.addfile(info, io.BytesIO(data))
            else:
                info.type, info.linkname = tarfile.SYMTYPE, data[0]
                archive.addfile(info)
    return out.getvalue(), hashlib.sha256(out.getvalue()).hexdigest()


def locked(name, sha, source='registry+https://github.com/rust-lang/crates.io-index'):
    return '[[package]]\nname = "%s"\nversion = "1.0.0"\nsource = "%s"\nchecksum = "%s"\n\n' % (name, source, sha)


class KindsTest(Base):
    """node, php and rust from small folders that stand for the installed ones."""

    def setUp(self):
        super().setUp()
        self.bin = os.path.join(self.tmp, 'bin')
        self.rustup = os.path.join(self.tmp, 'rustup')
        self.cargo = os.path.join(self.tmp, 'cargo')
        for name in ('node.exe', 'npm.cmd', 'php.exe', 'php8.dll', 'ext/x.dll'):
            write(os.path.join(self.bin, name), name)
        small = mock.patch.object(sandbox, 'MIN_NODE', 1)
        small.start()
        self.addCleanup(small.stop)
        for chain in ('stable-x86_64-pc-windows-msvc', '1.80.0-x86_64-pc-windows-msvc'):
            for name in ('bin/rustc.exe', 'share/doc.txt'):
                write(os.path.join(self.rustup, 'toolchains', chain, name), chain)
        write(os.path.join(self.rustup, 'settings.toml'), 'default_toolchain = "stable-x86_64-pc-windows-msvc"\n')
        env = mock.patch.dict(os.environ, {'RUSTUP_HOME': self.rustup, 'CARGO_HOME': self.cargo,
                                           'PATH': self.bin + os.pathsep + os.environ['PATH']})
        env.start()
        self.addCleanup(env.stop)

    def cache(self, name, members):
        data, sha = crate_of(members)
        path = os.path.join(self.cargo, 'registry', 'cache', 'index.crates.io-x', name + '-1.0.0.crate')
        os.makedirs(os.path.dirname(path), exist_ok=True)
        with open(path, 'wb') as f:
            f.write(data)
        return sha

    def tool(self, out, *parts):
        return os.path.join(self.root(out), 'tools', *parts)

    def test_the_kinds_are_copied_kept_and_put_on_the_path(self):
        repo(self.project)
        out = self.made(packages=['Node', 'php', 'rust'])
        chain = 'stable-x86_64-pc-windows-msvc'
        self.assertEqual(sorted(os.listdir(self.tool(out, 'node'))), [sandbox.KEY, 'node.exe'])
        self.assertTrue(os.path.isfile(self.tool(out, 'php', 'ext', 'x.dll')))
        self.assertEqual(read(self.tool(out, 'rust', 'bin', 'rustc.exe')), chain)
        self.assertFalse(os.path.exists(self.tool(out, 'rust', 'share')))
        self.assertEqual(sandbox._built_for(self.tool(out, 'python'))[1], [])  # they are no Python packages
        marks = [self.tool(out, k, 'mark') for k in sandbox.KINDS]
        for m in marks:
            write(m, 'x')
        again = self.made(packages=['node', 'php', 'rust'])
        self.assertEqual([os.path.isfile(m) for m in marks], [True] * 3)
        os.remove(self.log)
        self.run_in(again['copy'])
        task, root = self.calls()[0][1], self.root(again)
        self.assertEqual(task['path'][:3], [os.path.join(root, 'tools', *p) for p in (('node',), ('php',), ('rust', 'bin'))])
        self.assertEqual((task['env']['CARGO_BUILD_JOBS'], 'CARGO_TARGET_DIR' in task['env']), ('4', False))
        write(os.path.join(self.bin, 'php.ini'), 'changed')  # not the exe, and still built anew
        self.made(packages=['php'])
        self.assertEqual(read(self.tool(out, 'php', 'php.ini')), 'changed')
        write(os.path.join(self.bin, 'node.exe'), 'a newer one')
        self.made(packages=['node'])
        self.assertEqual(read(self.tool(out, 'node', 'node.exe')), 'a newer one')
        self.assertFalse(os.path.exists(marks[0]))

    def test_the_toolchain_the_project_names(self):
        repo(self.project, **{'engine/rust-toolchain.toml': '[toolchain]\nchannel = "1.80.0"\n'})
        out = self.made(packages=['rust'])
        self.assertEqual(read(self.tool(out, 'rust', 'bin', 'rustc.exe')), '1.80.0-x86_64-pc-windows-msvc')
        for text, error in (('[toolchain]\nchannel = "1.8"\n', texts.t('sandbox_no_tool', name='rust 1.8')),
                            ('[toolchain]\npath = "evil"\n', texts.t('sandbox_path_toolchain'))):
            write(os.path.join(self.project, 'engine', 'rust-toolchain.toml'), text)
            self.clock += sandbox.IDLE
            self.assertEqual(self.new(packages=['rust']), {'ok': False, 'error': error})

    def test_a_kind_that_is_not_installed_or_too_big_is_refused(self):
        repo(self.project)
        with mock.patch.dict(os.environ, {'PATH': os.path.dirname(shutil.which('git'))}):
            self.assertEqual(self.new(packages=['php']), {'ok': False, 'error': texts.t('sandbox_no_tool', name='php')})
        with mock.patch.object(sandbox, 'MAX_TOOL', 3):
            self.assertEqual(self.new(packages=['php']), {'ok': False, 'error': texts.t('sandbox_tool_big', name='php', mb=0)})

    def test_the_crates_of_the_lock(self):
        hostile = [('good-1.0.0/src/lib.rs', b'fn f() {}'), ('good-1.0.0/../x', b'x'), ('../x', b'x'), ('/abs', b'x'),
                   (self.tmp.replace('\\', '/') + '/abs', b'x'), ('good-1.0.0/C:x', b'x'), ('good-1.0.0/link', ['../../x']), ('other-1/y', b'x')]
        sha = self.cache('good', hostile)
        self.cache('bad', [('bad-1.0.0/a', b'a')])
        lock = locked('good', sha) + locked('bad', '0' * 64) + locked('gone', '1' * 64) + locked('forked', sha, 'git+https://example/x') \
            + '[[package]]\nname = "mine"\nversion = "0.1.0"\n\n'
        repo(self.project, **{'engine/Cargo.lock': lock.replace(locked('good', sha), '') + locked('good', sha).rstrip() + '\n\n[[patch.unused]]\nname = "x"\nversion = "9"\n'})
        out = self.made(packages=['rust'])
        crates = self.tool(out, 'crates')
        self.assertEqual(os.listdir(crates), ['good-1.0.0'])
        self.assertEqual(sorted(os.path.relpath(os.path.join(d, n), crates) for d, _, names in os.walk(self.root(out)) for n in names
                                if n in ('x', 'abs', 'y', 'link', 'lib.rs', '.cargo-checksum.json')),
                         ['good-1.0.0\\.cargo-checksum.json', 'good-1.0.0\\src\\lib.rs'])
        self.assertFalse(os.path.exists(os.path.join(self.tmp, 'abs')))
        self.assertIn(texts.t('sandbox_no_crates', names='bad-1.0.0, forked-1.0.0, gone-1.0.0'), out['note'])
        config = read(os.path.join(self.root(out), 'home', '.cargo', 'config.toml'))
        self.assertIn('directory = %s' % json.dumps(crates), config)
        mark = os.path.join(crates, 'good-1.0.0', 'mark')
        write(mark, 'x')
        self.made(packages=['rust'])
        self.assertTrue(os.path.isfile(mark))
        write(os.path.join(self.project, 'engine', 'Cargo.lock'), '')
        self.made(packages=['rust'])
        self.assertEqual(os.listdir(crates), [])

    def test_vendor_and_node_modules_go_in_and_no_other_ignored_file(self):
        repo(self.project, **{'.gitignore': '.env\nvendor/*\nnode_modules/\n', 'composer.json': '{}', 'web/package.json': '{}'})
        for name in ('.env', 'vendor/a/b.php', 'web/node_modules/m/i.js', 'web/.env', 'node_modules/stray.js'):
            write(os.path.join(self.project, name), 'x')
        other = os.path.join(self.tmp, 'other')
        write(os.path.join(other, 'foreign.txt'), 'kiwi')
        _winapi.CreateJunction(other, os.path.join(self.project, 'vendor', 'link'))
        copied = lambda out: sorted(os.path.relpath(os.path.join(d, n), os.path.join(self.root(out), 'repo')).replace('\\', '/')
                                    for d, _, names in os.walk(os.path.join(self.root(out), 'repo')) for n in names)
        plain = ['.gitignore', 'a.txt', 'composer.json', 'web/package.json']
        self.assertEqual(copied(self.made()), plain)
        self.assertEqual(copied(self.made(packages=['php', 'node'])), sorted(plain + ['vendor/a/b.php', 'web/node_modules/m/i.js']))
        for limit, value in (('MAX_IGNORED', 1), ('MAX_IGNORED_FILES', 1)):
            with mock.patch.object(sandbox, limit, value):
                self.clock += sandbox.IDLE
                self.assertEqual(self.new(packages=['php', 'node']), {'ok': False, 'error': texts.t(
                    'sandbox_ignored_big', mb=sandbox.MAX_IGNORED >> 20, files=sandbox.MAX_IGNORED_FILES)}, limit)

    def test_links_and_git_folders_inside_vendor_stay_out_and_links_are_said(self):
        repo(self.project, **{'.gitignore': 'vendor/\n', 'composer.json': '{}'})
        for name in ('vendor/p/a.php', 'vendor/p/.git/config', 'vendor/q/.GIT'):
            write(os.path.join(self.project, name), 'x')
        other = os.path.join(self.tmp, 'other')
        os.makedirs(other)
        for i in range(7):
            _winapi.CreateJunction(other, os.path.join(self.project, 'vendor', 'link%d' % i))
        out = self.made(packages=['php'])
        vendor = os.path.join(self.root(out), 'repo', 'vendor')
        self.assertEqual([n for _, _, names in os.walk(vendor) for n in names], ['a.php'])
        self.assertFalse(os.path.exists(os.path.join(vendor, 'p', '.git')))
        self.assertIn(' (+2)', out['note'])
        self.assertIn('vendor/link', out['note'])

    def test_a_shim_is_not_the_tool(self):
        repo(self.project)
        os.remove(os.path.join(self.bin, 'php8.dll'))
        for kind, size in (('php', 1), ('node', 1 << 20)):
            with mock.patch.object(sandbox, 'MIN_NODE', size):
                self.clock += sandbox.IDLE
                path = os.path.realpath(os.path.join(self.bin, kind + '.exe'))
                self.assertEqual(self.new(packages=[kind]), {'ok': False, 'error': texts.t('sandbox_shim', name=kind, path=path)})

    def test_an_ignored_cargo_lock_is_taken_and_a_missing_one_is_said(self):
        sha = self.cache('good', [('good-1.0.0/a', b'a')])
        repo(self.project, **{'.gitignore': 'Cargo.lock\n', 'lib/Cargo.toml': '[package]\n'})
        self.assertIn(texts.t('sandbox_no_lock'), self.made(packages=['rust'])['note'])
        write(os.path.join(self.project, 'lib', 'Cargo.lock'), locked('good', sha))
        out = self.made(packages=['rust'])
        self.assertTrue(os.path.isfile(os.path.join(self.root(out), 'repo', 'lib', 'Cargo.lock')))
        self.assertEqual(os.listdir(self.tool(out, 'crates')), ['good-1.0.0'])

    def test_cargo_target_is_a_runs_own(self):
        repo(self.project)
        out = self.made()
        write(os.path.join(self.root(out), 'repo', 'target', 'CACHEDIR.TAG'), 'x')
        self.assertNotIn('touched', sandbox.state(self.project, self.home, out['copy']))

    def test_a_junction_in_place_of_tools_is_not_cleared_through(self):
        other = os.path.join(self.tmp, 'other')
        for name in ('crates/c', 'node/' + sandbox.KEY):
            write(os.path.join(other, name), 'x')
        root = os.path.join(self.tmp, 'root')
        os.makedirs(root)
        _winapi.CreateJunction(other, os.path.join(root, 'tools'))
        with self.assertRaises(sandbox._Others):
            sandbox._checked({'rights': {'path': root, 'who': ['x']}}, root)
        self.assertTrue(os.path.isfile(os.path.join(other, 'crates', 'c')))
        self.assertTrue(os.path.isfile(os.path.join(other, 'node', sandbox.KEY)))

    def test_git_over_its_time_is_said(self):
        repo(self.project, **{'.gitignore': 'vendor/\n', 'composer.json': '{}', 'vendor/a': 'x'})
        real = sandbox.handoff._run
        for command, more in (('check-ignore', {}), ('rev-parse', {'base': 'HEAD'})):
            slow = lambda root, *args, **limit: 'too slow' if args[0] == command and args[1] != '--show-toplevel' and args[1] != '--git-common-dir' else real(root, *args, **limit)
            with mock.patch.object(sandbox.handoff, '_run', slow):
                self.clock += sandbox.IDLE
                out = sandbox.new(self.project, ['php'], self.home, PLUGIN, **more)
            self.assertEqual(out, {'ok': False, 'error': texts.t('sandbox_no_git', e='too slow')}, command)

    def test_base_of_a_partial_clone_starts_no_program(self):
        source = os.path.join(self.tmp, 'source')
        repo(source)
        write(os.path.join(source, 'a.txt'), 'second\n')
        git(source, 'commit', '-q', '-am', 'second')
        git(source, 'config', 'uploadpack.allowFilter', 'true')
        git(self.tmp, 'clone', '-q', '--filter=blob:none', 'file:///' + source.replace('\\', '/'), self.project)
        marker = os.path.join(self.tmp, 'marker').replace('\\', '/')
        git(self.project, 'config', 'remote.origin.uploadpack', "touch '%s'; git-upload-pack" % marker)
        sha = subprocess.run(['git', '-C', self.project, 'rev-parse', 'HEAD~1'], capture_output=True, check=True).stdout.decode()
        out = sandbox.new(self.project, [], self.home, PLUGIN, base='HEAD~1')
        self.assertFalse(os.path.exists(marker))
        self.assertEqual(out, {'ok': False, 'error': texts.t('sandbox_base_missing', commit=sha[:12])})

    def test_base_puts_an_earlier_commit_into_old(self):
        repo(self.project, **{'sub/b.txt': 'one\r\n', '.gitattributes': '* text eol=lf\nsub/* export-ignore\n'})
        git(self.project, 'tag', 'v1')
        write(os.path.join(self.project, 'sub', 'b.txt'), 'two')
        git(self.project, 'commit', '-q', '-am', 'second')
        out = sandbox.new(self.project, [], self.home, PLUGIN, base='v1')
        self.assertTrue(out['ok'], out)
        old = os.path.join(self.root(out), 'old')
        self.assertEqual(sorted(os.listdir(old)), ['.gitattributes', 'a.txt', 'sub'])
        with open(os.path.join(old, 'sub', 'b.txt'), 'rb') as f:
            self.assertEqual(f.read(), b'one\n')  # the bytes git stores
        sha = subprocess.run(['git', '-C', self.project, 'rev-parse', 'v1'], capture_output=True, check=True).stdout.decode()
        self.assertIn(texts.t('sandbox_old_commit', commit=sha[:12]), out['note'])
        self.assertEqual(os.listdir(os.path.join(self.root(self.made()), 'old')), [])
        for bad in ('nope', '--all', '', 5):
            self.clock += sandbox.IDLE
            self.assertEqual(sandbox.new(self.project, [], self.home, PLUGIN, base=bad),
                             {'ok': False, 'error': texts.t('sandbox_bad_base', base=bad)}, bad)


class BusyAndStateTest(Base):
    def setUp(self):
        super().setUp()
        repo(self.project)

    def test_one_run_at_a_time(self):
        first = self.made()
        second = self.new()
        self.assertEqual(second, {'ok': False, 'error': texts.t('sandbox_busy')})
        self.clock += sandbox.IDLE - 1
        self.assertTrue(self.run_in(first['copy'])['ok'])
        self.clock += sandbox.IDLE - 1
        self.assertFalse(self.new()['ok'])  # the command moved the time on
        self.clock += 1
        third = self.new()  # a run that was cut off: free after 15 minutes
        self.assertTrue(third['ok'], third)
        before = len(self.calls())
        self.assertEqual(self.run_in(first['copy']), {'ok': False, 'error': texts.t('sandbox_stale')})
        self.assertEqual(len(self.calls()), before)

    def test_new_waits_for_the_lock(self):
        os.makedirs(self.base)
        answers = []
        thread = threading.Thread(target=lambda: answers.append(self.new()), daemon=True)
        with bg._qlock(self.base):
            thread.start()
            thread.join(3)
            self.assertEqual(answers, [])
            # the busy check itself waits: nothing is taken yet (the last _touch of `new` waits too, so no answer proves nothing)
            self.assertEqual([n for n in os.listdir(self.base) if n.endswith('.json')], [])
        thread.join(60)
        self.assertTrue(answers[0]['ok'], answers)

    def test_a_clock_set_back_does_not_keep_the_sandbox_busy(self):
        self.made()
        self.clock -= 3 * 3600
        self.assertTrue(self.new()['ok'])

    def test_a_sandbox_being_removed_is_busy_unless_the_mark_is_in_the_future(self):
        root = self.root(self.made())
        pid = os.path.basename(root)
        for ahead, ok in ((0, False), (86400, True)):  # a clock set back after a cut-off removal
            self.clock += sandbox.IDLE
            sandbox._write(self.base, pid, dict(sandbox._record(self.base, pid), removing=self.clock + ahead))
            self.assertEqual(self.new()['ok'], ok, ahead)

    def take(self, copy):
        return sandbox.new(self.project, [], self.home, PLUGIN, take=copy)

    def test_take_takes_an_idle_sandbox_over_at_once(self):
        first = self.made()
        self.assertTrue(self.run_in(first['copy'])['ok'])
        for wrong in (first['copy'][:-6] + 'ffffff', 'x', 5):
            self.assertEqual(self.take(wrong), {'ok': False, 'error': texts.t('sandbox_busy')}, wrong)
        second = self.take(first['copy'])
        self.assertTrue(second['ok'], second)
        self.assertEqual(self.run_in(first['copy']), {'ok': False, 'error': texts.t('sandbox_stale')})
        self.assertFalse(self.take(first['copy'])['ok'])  # it names a run that no longer holds it

    def test_take_waits_for_a_running_command(self):
        first = self.made()
        during = []

        def engine(plugin_dir, home, command, task, *a):
            if command == 'sandbox' and task['command'] == 'long':
                self.run_in(first['copy'], 'short')  # one that ends while the long one runs
                during.append(self.take(first['copy']))
                self.clock += sandbox.IDLE * 2  # the computer slept: it still runs
                during.append(self.new())
            return {'ok': True}
        with mock.patch.object(sandbox, '_engine', engine):
            self.run_in(first['copy'], 'long')
        self.assertEqual([d['ok'] for d in during], [False, False], during)

    def test_a_result_of_a_sandbox_made_anew_meanwhile_does_not_come_back_as_good(self):
        first = self.made()
        pid = first['copy'][:-7]

        def engine(*a):
            sandbox._write(self.base, pid, dict(sandbox._record(self.base, pid), run='ffffff'))
            return {'ok': True}
        with mock.patch.object(sandbox, '_engine', engine):
            self.assertEqual(self.run_in(first['copy']), {'ok': False, 'error': texts.t('sandbox_stale')})

    def test_a_run_in_an_old_copy_names_its_age(self):
        first = self.made()
        self.assertNotIn('note', self.run_in(first['copy']))
        self.clock += 2 * 86400 + 5
        self.assertEqual(self.run_in(first['copy'])['note'], texts.t('sandbox_old_copy', days=2))
        self.assertEqual(sandbox._record(self.base, first['copy'][:-7])['state'], first['state'])

    def test_the_size_is_measured_again_after_a_run(self):
        first = self.made()

        def engine(plugin_dir, home, command, task, *a):
            write(os.path.join(task['work'], 'tmp', 'big'), 'x' * (3 << 20))
            return {'ok': True}
        before = sandbox.stats(self.home)['mb']
        with mock.patch.object(sandbox, '_engine', engine):
            self.run_in(first['copy'])
        self.assertEqual(sandbox.stats(self.home)['mb'], before + 3)

    def test_a_killed_command_holds_nothing(self):
        first = self.made()
        pid = first['copy'][:-7]
        sandbox._touch(self.base, pid, first['copy'][-6:], ('abcdef', True))  # its process is gone: nobody holds the lock file
        self.assertTrue(self.take(first['copy'])['ok'])

    def test_a_command_that_ended_in_an_error_does_not_count_as_running(self):
        first = self.made()
        with mock.patch.object(sandbox, '_engine', side_effect=RuntimeError):
            self.assertRaises(RuntimeError, self.run_in, first['copy'])
        self.assertTrue(self.take(first['copy'])['ok'])

    def test_a_file_added_while_python_is_built_is_in_the_copy(self):
        real = sandbox._copy_python

        def build(*a):
            write(os.path.join(self.project, 'late.txt'), 'late')
            real(*a)
        with mock.patch.object(sandbox, '_copy_python', build):
            out = self.made()
        self.assertTrue(os.path.isfile(os.path.join(self.root(out), 'repo', 'late.txt')))
        self.assertEqual(out['state'], sandbox.state(self.project, self.home)['state'])

    def edited_while_copied(self, times):
        real, edits = shutil.copyfile, []

        def copy(source, target):
            real(source, target)
            if source.endswith('a.txt') and len(edits) < times:
                edits.append(1)
                write(os.path.join(self.project, 'a.txt'), 'edit %d\n' % len(edits))
        with mock.patch.object(shutil, 'copyfile', copy):
            out = self.made()
        return out, read(os.path.join(self.root(out), 'repo', 'a.txt'))

    def test_an_edit_during_the_copy_is_copied_again(self):
        out, text = self.edited_while_copied(1)
        self.assertEqual((text, out['state'], out.get('note')), ('edit 1\n', sandbox.state(self.project, self.home)['state'], None))

    def test_a_project_that_keeps_changing_is_said(self):
        out, _ = self.edited_while_copied(9)
        self.assertEqual(out['note'], texts.t('sandbox_changed'))

    def test_the_copy_id_is_checked(self):
        self.made()
        os.remove(self.log)
        for bad in ('..', 'abc', 'C:/x', None, '0123456789ab-012345', '0123456789ab-012345\n'):
            out = self.run_in(bad)
            self.assertFalse(out['ok'], bad)
        self.assertEqual(self.calls(), [])

    def test_a_command_reaches_the_engine(self):
        out = self.made()
        os.remove(self.log)
        self.assertEqual(sandbox.run(out['copy'], 'python -V', 'in', 7, self.home, PLUGIN, cwd='repo')['stdout'], 'ran')
        self.assertEqual(self.calls(), [['sandbox', {'work': self.root(out), 'command': 'python -V', 'cwd': 'repo', 'stdin': 'in', 'seconds': 7, 'resultChars': None,
                                                        'path': [], 'env': {'GIT_DEFAULT_REF_FORMAT': 'reftable', 'GIT_CEILING_DIRECTORIES': self.root(out),
                                                                            'NODE_OPTIONS': '--preserve-symlinks --preserve-symlinks-main'}}]])

    def test_the_engine_gets_the_seconds_that_hold(self):
        out = self.made()
        os.remove(self.log)
        for seconds in (30.0, '30', -1, 9000, None):
            sandbox.run(out['copy'], 'x', None, seconds, self.home, PLUGIN)
        self.assertEqual([repr(c[1]['seconds']) for c in self.calls()], ['30', '30', '1', '600', '120'])

    def test_an_engine_without_the_sandbox_is_said_before_anything_is_removed(self):
        root = self.root(self.made())
        left = os.path.join(root, 'repo', 'a.txt')
        self.log = os.path.join(self.tmp, 'old.log')
        self.clock += sandbox.IDLE
        with mock.patch.object(agents, '_spawn_cmd', lambda *a: [sys.executable, os.path.join(self.tmp, 'stub.py'), self.log]), \
                mock.patch.object(agents, 'engine_path', lambda *a: None):
            self.assertEqual(self.new(), {'ok': False, 'error': texts.t('sandbox_no_engine')})
        self.assertTrue(os.path.isfile(left))
        with mock.patch.object(agents, '_spawn_cmd', lambda *a: [sys.executable, os.path.join(self.tmp, 'stub.py'), self.log]), \
                mock.patch.object(agents, 'engine_path', lambda *a: agents.local_engine(PLUGIN)):
            self.assertIn('cargo build --release', self.new()['error'])

    def test_the_engine_of_a_release_is_the_one_of_the_sources(self):
        root = os.path.dirname(PLUGIN)
        version = re.search(r'^version = "(.+?)"', read(os.path.join(root, 'engine', 'Cargo.toml')), re.M).group(1)
        if not subprocess.run(['git', '-C', root, 'tag', '-l', 'v' + version], capture_output=True).stdout.strip():
            self.skipTest('%s is not released yet' % version)
        self.assertEqual(json.loads(read(os.path.join(PLUGIN, 'engine.json')))['version'], version)

    def test_the_state_shows_a_later_edit_and_the_copy_does_not(self):
        out = self.made()
        state = lambda: sandbox.state(self.project, self.home)['state']
        self.assertEqual(state(), out['state'])
        self.assertRegex(out['state'], r'\A[0-9a-f]{12}\Z')
        write(os.path.join(self.project, 'a.txt'), 'later\n')
        one = state()
        self.assertTrue(one.startswith(out['state'] + '+'), one)
        git(self.project, 'add', '-A')
        self.assertEqual(state(), one)  # staged or not, the same code
        write(os.path.join(self.project, 'a.txt'), 'later still\n')
        self.assertNotEqual(state(), one)
        self.assertEqual(read(os.path.join(self.root(out), 'repo', 'a.txt')), 'alpha\n')

    def test_the_state_says_when_repo_is_no_longer_what_was_copied(self):
        out = self.made()
        state = lambda copy=out['copy']: sandbox.state(self.project, self.home, copy)
        write(os.path.join(self.root(out), 'repo', '__pycache__', 'a.pyc'), 'x')
        self.assertEqual(state(), {'ok': True, 'state': out['state']})
        write(os.path.join(self.root(out), 'repo', 'a.txt'), 'planted\n')
        self.assertEqual(state(), {'ok': True, 'state': out['state'], 'touched': True})
        self.assertEqual(state(None), {'ok': True, 'state': out['state']})

    def test_plain_words_when_it_cannot_start(self):
        plain = os.path.join(self.tmp, 'plain')
        os.makedirs(plain)
        answers = []
        with mock.patch.object(agents, '_spawn_cmd', lambda *a: None):
            answers.append(self.new())
        answers.append(self.new(plain))
        with mock.patch.object(sys, 'base_prefix', r'C:\Program Files\WindowsApps\Python'):
            answers.append(self.new())
        with mock.patch.object(sandbox, 'MAX_PROJECT', 3):
            answers.append(self.new())
        self.assertEqual([a['ok'] for a in answers], [False] * 4)
        self.assertEqual(len({a['error'] for a in answers}), 4, answers)
        self.assertEqual(self.calls(), [])

    def test_the_commands_of_cg(self):
        def cg_(cmd, task):
            out = io.TextIOWrapper(io.BytesIO(), encoding='utf-8')
            stdin = io.TextIOWrapper(io.BytesIO(('\ufeff' + json.dumps(task)).encode('utf-8')))
            with mock.patch.object(sys, 'stdin', stdin), mock.patch.object(sys, 'stdout', out):
                code = cg.main(['--db', os.path.join(self.home, 'index.db'), cmd])
            self.assertEqual(code, 0)
            out.flush()
            return json.loads(out.buffer.getvalue().decode('utf-8'))
        self.assertEqual(cg_('sandbox-new', {'project': self.project})['ask'], self.base)
        made = cg_('sandbox-new', {'project': self.project, 'allow': True})
        self.assertTrue(made['ok'], made)
        made = cg_('sandbox-new', {'project': self.project, 'take': made['copy']})
        self.assertTrue(made['ok'], made)
        self.assertEqual(cg_('sandbox-state', {'project': self.project})['state'], made['state'])
        self.assertEqual(cg_('sandbox-run', {'copy': made['copy'], 'command': 'x'})['stdout'], 'ran')
        for name in ('sandbox-new', 'sandbox-run', 'sandbox-state'):
            self.assertIn(name, cg.INDEX_FREE)
        self.assertEqual(sandbox.stats(self.home)['count'], 1)


class ToolTest(unittest.TestCase):
    def test_t_reads_finds_and_writes(self):
        with tempfile.TemporaryDirectory() as d:
            def t(*args, text=''):
                p = subprocess.run([sys.executable, T_PY, *args], cwd=d, input=text.encode('utf-8'), capture_output=True,
                                   env=dict(os.environ, PYTHONUTF8='1'), check=True)
                return p.stdout.decode('utf-8').replace('\r', '')
            t('write', 'sub/a.txt', text='раз\ntwo\nthree\nfour\n')
            self.assertEqual(t('read', 'sub/a.txt', '2', '3'), '2: two\n3: three\n')
            self.assertEqual(t('read', 'sub/a.txt'), '1: раз\n2: two\n3: three\n4: four\n')
            self.assertEqual(t('find', 't(wo|hree)', 'sub'), 'sub/a.txt:2: two\nsub/a.txt:3: three\n')
            self.assertEqual(t('find', 'раз', 'sub/a.txt'), 'sub/a.txt:1: раз\n')

    def test_t_says_where_it_did_not_look(self):
        with tempfile.TemporaryDirectory() as d:
            with open(os.path.join(d, 'u16.txt'), 'w', encoding='utf-16') as f:
                f.write('secret')

            def t(*args):
                p = subprocess.run([sys.executable, T_PY, *args], cwd=d, capture_output=True, env=dict(os.environ, PYTHONUTF8='1'))
                return p.returncode, p.stdout.decode('utf-8'), p.stderr.decode('utf-8').strip()
            for args in (('find', 'x', 'repoo'), ('read', 'repoo'), ()):
                self.assertEqual((t(*args)[0], t(*args)[1]), (1, ''), args)
            self.assertIn('repoo', t('find', 'x', 'repoo')[2])
            self.assertIn('scenarios', t()[2])
            self.assertEqual(t('find', 'secret', '.'), (0, '', 'binary, skipped: ./u16.txt'))
            self.assertEqual(t('read', 'u16.txt'), (0, '', 'binary, skipped: u16.txt'))

    def test_t_runs_the_scenarios_from_the_root(self):
        with tempfile.TemporaryDirectory() as d:
            shutil.copyfile(T_PY, os.path.join(d, 't.py'))
            os.mkdir(os.path.join(d, 'sub'))

            def t(*args, path=''):  # no node unless named
                p = subprocess.run([sys.executable, os.path.join(d, 't.py'), 'scenarios', *args], cwd=os.path.join(d, 'sub'),
                                   capture_output=True, env=dict(os.environ, PYTHONUTF8='1', PATH=path))
                return p.returncode, p.stdout.decode('utf-8').replace('\r', '')
            self.assertEqual(t(), (0, 'no scenarios\n'))
            write(os.path.join(d, 'scenarios', 'a_good.py'), "import os\nassert os.path.isfile('t.py')\n")
            write(os.path.join(d, 'scenarios', 'b_bad.py'), "print('начало')\nraise SystemExit('обещание нарушено')\n")
            write(os.path.join(d, 'scenarios', 'notes.txt'), 'x')
            self.assertEqual(t(), (1, 'ok a_good\nBROKEN b_bad: обещание нарушено\n1 ok, 1 broken\n'))
            self.assertEqual(t('a_'), (0, 'ok a_good\n1 ok, 0 broken\n'))
            write(os.path.join(d, 'scenarios', 'd_node.mjs'), '')
            write(os.path.join(d, 'scenarios', 'e_node.js'), '')
            said = 'NOT RUN %s: no node here, ask for a sandbox with packages: node\n'
            self.assertEqual(t('_node'), (0, said % 'd_node' + said % 'e_node' + '0 ok, 0 broken, 2 not run\n'))
            if shutil.which('node'):
                self.assertEqual(t('_node', path=os.environ['PATH']), (0, 'ok d_node\nok e_node\n2 ok, 0 broken\n'))
            self.assertEqual(t('a_'), (0, 'ok a_good\n1 ok, 0 broken\n'))
            write(os.path.join(d, 'scenarios', 'c_slow.py'), 'import time\ntime.sleep(30)\n')
            out = io.StringIO()
            with contextlib.redirect_stdout(out):
                self.assertEqual(sandbox_t.scenarios('c_', d, seconds=1), 1)
            self.assertEqual(out.getvalue(), 'BROKEN c_slow: over 1 s\n0 ok, 1 broken\n')


class ForeignTest(Base):
    """Files of the owner in the sandbox folder that are only named like ours (a Google Cloud key is downloaded under such a name)."""

    def setUp(self):
        super().setUp()
        repo(self.project)

    def foreign(self, name='my-project-1a2b3c4d5e6f', record={'type': 'service_account', 'project_id': 'my-project'}):
        write(os.path.join(self.base, name + '.json'), json.dumps(record))
        write(os.path.join(self.base, name, 'scenarios', 'notes.txt'), 'mine')
        return name

    def mine(self, name):
        return os.path.isfile(os.path.join(self.base, name + '.json')) and os.path.isfile(os.path.join(self.base, name, 'scenarios', 'notes.txt'))

    def test_a_file_that_is_only_named_like_a_record_is_left_alone(self):
        names = [self.foreign(), self.foreign('list-1a2b3c4d5e6f', []), self.foreign('other-1a2b3c4d5e6f', {'project': self.project})]
        self.made()  # its look for old sandboxes
        self.assertEqual(sandbox.stats(self.home)['count'], 1)
        self.clock += 31 * 86400
        self.made()
        self.assertEqual(sandbox.clear(self.home, PLUGIN)['removed'], 1)
        self.assertEqual([n for n in names if not self.mine(n)], [])

    def test_new_does_not_take_a_foreign_file_as_its_record(self):
        name = self.foreign(sandbox._pid(self.project))
        path = os.path.join(self.base, name)
        self.assertEqual(self.new(), {'ok': False, 'error': texts.t('sandbox_not_ours', path=path)})
        self.assertTrue(self.mine(name))
        self.assertEqual(read(path + '.json'), json.dumps({'type': 'service_account', 'project_id': 'my-project'}))


class PlaceTest(Base):
    def setUp(self):
        super().setUp()
        repo(self.project)
        self.place = os.path.join(self.tmp, 'boxes')

    def setting(self, value):
        write(os.path.join(self.home, 'settings.json'), json.dumps({'sandboxDir': value}))

    def rights(self, folder):
        return subprocess.run(['icacls', folder], capture_output=True, check=True).stdout.decode('oem', errors='replace')

    def gated(self, project=None, allow=False):
        self.clock += sandbox.IDLE
        return sandbox.new(project or self.project, [], self.home, PLUGIN, allow=allow)

    def test_the_owner_is_asked_once_per_project(self):
        self.assertEqual(self.gated(), {'ok': True, 'ask': self.base, 'project': self.project})
        self.assertFalse(os.path.exists(self.base))
        out = self.gated(allow=True)
        self.assertRegex(out['copy'], r'\Aproject-[0-9a-f]{12}-[0-9a-f]{6}\Z')
        self.assertIn('copy', self.gated())
        self.clock += 31 * 86400
        repo(self.project + '2')
        self.made(self.project + '2')  # removes the first one; the answer stays
        self.assertFalse(os.path.exists(os.path.join(self.base, out['copy'][:-7])))
        self.assertIn('copy', self.gated())

    def test_the_yes_for_a_clone_counts_for_its_worktrees(self):
        tree = os.path.join(self.tmp, 'tree')
        git(self.project, 'worktree', 'add', '-q', tree)
        self.assertIn('copy', self.gated(tree, allow=True))
        self.assertIn('ask', self.gated())  # not the other way round
        self.gated(allow=True)
        other = os.path.join(self.tmp, 'other-tree')
        git(self.project, 'worktree', 'add', '-q', other)
        self.assertIn('copy', self.gated(other))
        # a folder that only points at the clone is no worktree of it
        forged = os.path.join(self.tmp, 'forged')
        write(os.path.join(forged, '.git'), 'gitdir: %s\n' % os.path.join(self.project, '.git').replace('\\', '/'))
        self.assertIn('ask', self.gated(forged))

    def test_a_folder_of_the_settings_is_used_without_a_question(self):
        self.setting('"%s"' % self.place)
        os.mkdir(self.place)  # empty, with a right of its own for everyone, which `/inheritance:r` alone leaves there
        subprocess.run(['icacls', self.place, '/grant', '*S-1-1-0:(OI)(CI)M'], capture_output=True, check=True)
        out = self.gated()
        root = os.path.join(self.place, out['copy'][:-7])
        self.assertTrue(os.path.isfile(os.path.join(root, 'repo', 'a.txt')), out)
        self.assertEqual(self.run_in(out['copy'])['stdout'], 'ran')
        for folder in (self.place, root):  # the records lie in the first
            rights = self.rights(folder)
            self.assertNotIn('(I)', rights)
            self.assertEqual((rights.count('(OI)(CI)(F)'), rights.count(':(')), (3, 3), rights)
        self.setting('')
        self.assertIn('ask', self.gated())  # no yes was given for this project

    def test_the_default_place_and_each_sandbox_are_closed_too(self):
        os.makedirs(self.base)  # empty, open to everyone
        subprocess.run(['icacls', self.base, '/grant', '*S-1-1-0:(OI)(CI)M'], capture_output=True, check=True)
        out = self.made()
        for folder in (self.base, self.root(out)):
            rights = self.rights(folder)
            self.assertNotIn('(I)', rights)
            self.assertEqual((rights.count('(OI)(CI)(F)'), rights.count(':(')), (3, 3), rights)

    def test_a_place_that_is_a_junction_is_refused_and_left_alone(self):
        real = os.path.join(self.tmp, 'real')
        os.mkdir(real)
        before = self.rights(real)
        for place in (self.place, self.base):
            _winapi.CreateJunction(real, place)
            self.setting(self.place if place == self.place else '')
            refusal = {'ok': False, 'error': texts.t('sandbox_dir_bad', path=place, why=texts.t('sandbox_dir_link')), 'warn': True}
            self.assertEqual(self.new(), refusal)
            self.assertEqual(sandbox.check(self.home, PLUGIN), refusal)
            self.assertEqual(self.run_in('project-0123456789ab-abcdef'), refusal)  # turned into one in the middle of a job
            os.rmdir(place)
        self.assertEqual((os.listdir(real), self.rights(real), [c for c in self.calls() if c[1]]), ([], before, []))  # the probe alone

    def test_the_check_asks_for_the_place_alone_and_changes_nothing(self):
        self.assertEqual(sandbox.check(self.home, PLUGIN), {'ok': True})  # no place yet
        os.makedirs(self.base)
        before = self.rights(self.base)
        self.assertEqual(sandbox.check(self.home, PLUGIN), {'ok': True})  # an empty one: `new` closes it
        self.assertEqual((self.calls(), self.rights(self.base)), ([], before))
        write(os.path.join(self.base, 'x'), 'x')
        self.assertEqual(sandbox.check(self.home, PLUGIN), {'ok': True})
        self.assertEqual(self.calls(), [['sandbox-rights', {'work': os.path.join(self.base, '0' * 12)}]])
        with mock.patch.object(agents, '_spawn_cmd', lambda *a: None):
            self.assertEqual(sandbox.check(self.home, PLUGIN), {'ok': True})  # no engine: `new` says so
        for answer, ok in (({'ok': False, 'error': 'unknown command: sandbox-rights'}, True), ({'ok': False, 'error': 'boom'}, False), ({}, False)):
            with mock.patch.object(sandbox, '_engine', lambda *a: answer):
                self.assertEqual(sandbox.check(self.home, PLUGIN)['ok'], ok, answer)
        self.assertEqual(os.listdir(self.base), ['x'])

    def test_a_folder_that_is_no_place_for_copies_is_refused(self):
        away = next(d + ':\\boxes' for d in 'QRSTUVWXY' if not os.path.exists(d + ':\\'))
        claude = os.path.join(self.tmp, 'user', '.claude', 'boxes')
        for value, why in (('boxes', 'local'), ('\\\\nas\\share\\boxes', 'local'), (away, 'away'), (os.path.join(self.project, 'x'), 'git'),
                           (claude, 'claude'), (os.path.join(self.home, 'x'), 'claude'), (os.path.join(self.tmp, 'OneDrive - x', 'b'), 'onedrive')):
            self.setting(value)
            with mock.patch.dict(os.environ, {'USERPROFILE': os.path.join(self.tmp, 'user')}):
                self.assertEqual(self.gated(), {'ok': False, 'error': texts.t('sandbox_dir_bad', path=value, why=texts.t('sandbox_dir_' + why))}, value)
        self.setting(self.base)  # today's place is fine
        self.assertIn('copy', self.gated())

    def test_clear_takes_the_sandboxes_of_every_place_and_leaves_a_running_one(self):
        first = self.made()['copy'][:-7]
        write(os.path.join(self.base, first, 'scenarios', 's.py'), 'keep')
        repo(self.project + '2')
        busy = self.made(self.project + '2')['copy'][:-7]
        self.setting(self.place)
        self.made()
        write(os.path.join(self.place, 'mine.txt'), 'mine')
        record = sandbox._record(self.base, busy)
        sandbox._write(self.base, busy, dict(record, running=['aaaaaa']))
        with sandbox._holding(sandbox._lock_path(self.base, busy, 'aaaaaa')):
            self.assertEqual(sandbox.clear(self.home, PLUGIN),
                             {'ok': True, 'removed': 2, 'kept': [{'path': os.path.join(self.base, busy), 'why': texts.t('sandbox_running')}]})
        self.assertFalse(os.path.exists(os.path.join(self.base, first)))
        self.assertEqual(sorted(os.listdir(self.place)), ['mine.txt', 'queue.lock'])
        self.assertEqual(sandbox.clear(self.home, PLUGIN)['removed'], 1)
        self.assertEqual(sandbox.stats(self.home)['count'], 0)

    def test_a_folder_of_the_same_name_without_our_record_is_left_alone(self):
        self.setting(self.place)
        theirs = os.path.join(self.place, sandbox._pid(self.project), 'repo', 'mine.txt')
        write(theirs, 'mine')
        before = self.rights(self.place)
        self.assertEqual(self.gated()['ok'], False)
        self.assertEqual(read(theirs), 'mine')
        self.assertEqual(self.rights(self.place), before)  # nor the rights of a folder that holds something already

    def test_clear_goes_on_after_an_open_file_and_takes_the_empty_place(self):
        repo(self.project + '2')
        roots = sorted(self.root(self.made(p)) for p in (self.project, self.project + '2'))
        write(sandbox._lock_path(self.base, os.path.basename(roots[1]), 'aaaaaa'), '')  # a killed command left it
        with open(os.path.join(roots[0], 't.py')):
            out = sandbox.clear(self.home, PLUGIN)
        self.assertEqual((out['removed'], [k['path'] for k in out['kept']]), (1, [roots[0]]), out)
        self.assertIn('WinError 32', out['kept'][0]['why'])
        with mock.patch.object(agents, '_spawn_cmd', lambda *a: None):
            self.assertEqual(sandbox.clear(self.home, PLUGIN)['kept'], [{'path': roots[0], 'why': texts.t('sandbox_no_engine')}])
        self.assertEqual(sandbox.clear(self.home, PLUGIN), {'ok': True, 'removed': 1, 'kept': []})
        self.assertFalse(os.path.exists(self.base))
        self.setting(self.place)
        self.made()
        sandbox.clear(self.home, PLUGIN)
        self.assertEqual(os.listdir(self.place), [])  # the owner's own folder stays

    def test_old_sandboxes_of_an_earlier_place_go_by_age_too(self):
        old = self.root(self.made())
        repo(self.project + '2')
        self.setting(self.place)
        self.clock += 31 * 86400
        self.made(self.project + '2')
        self.assertFalse(os.path.exists(old))

    def test_the_old_copy_of_a_project_in_use_goes_without_its_profile(self):
        old = self.root(self.made())  # one profile per project, whatever the place
        self.setting(self.place)
        self.clock += 31 * 86400
        self.made()
        repo(self.project + '2')
        os.remove(self.log)
        self.made(self.project + '2')
        self.assertFalse(os.path.exists(old))
        self.assertNotIn(['sandbox-drop', {'work': old}], self.calls())

    def test_no_copy_holds_the_sandboxes_of_an_earlier_place(self):
        self.home = os.path.join(self.tmp, 'claude', 'alethite')
        self.base = self.home + '-sandbox'
        claude = os.path.join(self.tmp, 'claude')  # a `~/.claude` kept in git
        repo(claude)
        os.makedirs(self.home)
        self.made()
        self.setting(self.place)
        out = self.made(claude)
        self.assertEqual(os.listdir(os.path.join(self.place, out['copy'][:-7], 'repo')), ['a.txt'])
        self.assertEqual((out['files'], sandbox.state(claude, self.home)['state']), (1, out['state']))

    def test_scenarios_move_to_a_new_place_and_health_names_both(self):
        first = self.made()
        pid = first['copy'][:-7]
        write(os.path.join(self.base, pid, 'scenarios', 'sub', 's.py'), 'keep')
        repo(self.project + '2')
        self.made(self.project + '2')
        self.assertNotIn('places', sandbox.stats(self.home))
        self.setting(self.place)
        self.made()
        self.assertEqual(read(os.path.join(self.place, pid, 'scenarios', 'sub', 's.py')), 'keep')
        self.assertFalse(os.path.exists(os.path.join(self.base, pid, 'scenarios', 'sub', 's.py')))
        out = sandbox.stats(self.home)
        self.assertEqual((out['count'], out['places']), (3, [self.place, self.base]))
        other = os.path.join(self.tmp, 'third')
        self.setting(other)
        self.made()
        self.assertEqual(read(os.path.join(other, pid, 'scenarios', 'sub', 's.py')), 'keep')
        self.assertEqual(sandbox.stats(self.home)['places'], [other, self.base, self.place])

    def test_the_list_of_places_is_written_only_when_it_changes(self):
        self.setting(self.place)
        self.made()
        repo(self.project + '2')
        with mock.patch.object(sandbox.crypto, 'atomic_write', wraps=sandbox.crypto.atomic_write) as written:
            self.made(self.project + '2')
        self.assertEqual([c.args[0] for c in written.call_args_list if c.args[0].endswith(sandbox.PLACES)], [])


def open_to_everyone(path, right='(OI)(CI)M'):
    subprocess.run(['icacls', path, '/grant', '*S-1-1-0:' + right], capture_output=True, check=True)


def repair(error):
    """The lines of the refusal, run as the owner runs them: in PowerShell."""
    lines = [line for line in error.split('\n') if line.startswith('icacls ')]
    assert lines, error
    subprocess.run(['powershell.exe', '-NoProfile', '-Command', '; '.join(lines + ['exit $LASTEXITCODE'])], capture_output=True, check=True)
    return lines


def remove_all(home):
    base = sandbox.base_dir(home)
    for name in os.listdir(base) if os.path.isdir(base) else []:
        if re.fullmatch(sandbox.ID, name):
            sandbox._remove(base, name, home, PLUGIN)


@unittest.skipUnless(os.path.isfile(agents.local_engine(PLUGIN)), 'no local release build of the engine')
class RealTest(unittest.TestCase):
    """One sandbox of the real engine and the real Python for the whole class."""

    @classmethod
    def setUpClass(cls):
        d = tempfile.TemporaryDirectory()
        cls.addClassCleanup(d.cleanup)
        tmp = os.path.realpath(d.name)
        cls.home = os.path.join(tmp, 'alethite')
        cls.project = os.path.join(tmp, 'мой проект')
        repo(cls.project)
        cls.addClassCleanup(remove_all, cls.home)  # profiles and folders, also when a test fails
        cls.out = sandbox.new(cls.project, [], cls.home, PLUGIN)

    def inside(self, command, stdin=None, cwd=None):
        self.assertTrue(self.out['ok'], self.out)
        r = sandbox.run(self.out['copy'], command, stdin, 60, self.home, PLUGIN, cwd=cwd)
        self.assertTrue(r['ok'], r)
        return r

    def test_a_path_with_spaces_and_cyrillic(self):
        r = self.inside('python t.py read repo/a.txt')
        self.assertIn('alpha', r['stdout'], r)

    def test_tempfile_works_inside(self):
        r = self.inside('''python -c "import tempfile,os;d=tempfile.mkdtemp();open(os.path.join(d,'x'),'w').write('1');print('ok')"''')
        self.assertEqual(r['stdout'].strip(), 'ok', r)

    def test_python_still_runs_and_stays_read_only_after_a_second_new(self):
        with mock.patch.object(sandbox, '_now', lambda: __import__('time').time() + sandbox.IDLE):
            type(self).out = sandbox.new(self.project, [], self.home, PLUGIN)
        r = self.inside('python -c "import json;print(json.__cached__ is not None)"')
        self.assertEqual(r['stdout'].strip(), 'True', r)
        self.assertNotEqual(self.inside('python t.py write tools/python/x', stdin='x')['exit'], 0)
        self.assertFalse(os.path.exists(sandbox.base_dir(self.home) + os.sep + self.out['copy'][:-7] + '.python'))

    def test_files_are_deleted_inside_and_the_folders_are_not(self):
        r = self.inside('''python -c "import os,shutil,tempfile;d=tempfile.mkdtemp();open(d+'/x','w').close();shutil.rmtree(d);open('tmp/a','w').close();os.remove('tmp/a');f=('tmp','scenarios');[os.system('rmdir '+n) for n in f];print(all(map(os.path.isdir,f)))"''')
        self.assertEqual(r['stdout'].strip(), 'True', r)

    def again(self):
        """A `new` now: a sandbox that a refusal left busy would say so."""
        out = sandbox.new(self.project, [], self.home, PLUGIN, take=self.out.get('copy'))
        self.assertTrue(out['ok'], out)
        type(self).out = out
        return out

    def test_the_owners_lines_close_the_folder_again_and_python_runs(self):
        self.again()
        base = sandbox.base_dir(self.home)
        root = os.path.join(base, self.out['copy'][:-7])
        for folder, lines in ((base, 2), (root, 2), (os.path.join(root, 'tools'), 1), (os.path.join(root, 'scenarios'), 1)):
            open_to_everyone(folder)
            r = sandbox.run(self.out['copy'], 'python -c 1', None, 60, self.home, PLUGIN)
            self.assertEqual((r['ok'], r.get('warn')), (False, True), r)
            self.assertIn(folder, r['error'])
            # nothing holds it: `new` without `take` is refused for the rights, not as busy
            n = sandbox.new(self.project, [], self.home, PLUGIN)
            self.assertEqual((n['ok'], n.get('warn')), (False, True), n)
            self.assertEqual(sandbox.check(self.home, PLUGIN).get('warn', False), folder == base)
            self.assertEqual(len(repair(r['error'])), lines, r)
            out = sandbox.new(self.project, [], self.home, PLUGIN)
            self.assertTrue(out['ok'], (folder, out))
            type(self).out = out
            self.assertEqual(self.inside('python -c "print(1)"')['stdout'].strip(), '1', folder)

    def test_a_stranger_deep_in_the_tree_stops_the_next_new(self):
        self.again()
        root = os.path.join(sandbox.base_dir(self.home), self.out['copy'][:-7])
        for target in (os.path.join(root, 'scenarios', 'a', 's.py'), os.path.join(root, 'tools', 'python', 'Lib', 'os.py')):
            if not os.path.exists(target):
                write(target, 'x')
            open_to_everyone(target, 'R')
            n = sandbox.new(self.project, [], self.home, PLUGIN, take=self.out['copy'])
            self.assertEqual((n['ok'], n.get('warn')), (False, True), n)
            self.assertIn(target, n['error'])
            repair(n['error'])
            self.again()
            self.assertEqual(self.inside('python -c "print(1)"')['stdout'].strip(), '1', target)

    def test_a_sandbox_dir_of_the_owner_that_is_open_is_refused_and_keeps_its_rights(self):
        place = os.path.join(os.path.dirname(self.home), 'boxes')
        write(os.path.join(place, 'mine.txt'), 'mine')
        open_to_everyone(place)
        settings = os.path.join(self.home, 'settings.json')
        write(settings, json.dumps({'sandboxDir': place}))
        self.addCleanup(os.remove, settings)
        before = subprocess.run(['icacls', place], capture_output=True, check=True).stdout
        for r in (sandbox.new(self.project, [], self.home, PLUGIN), sandbox.check(self.home, PLUGIN)):
            self.assertEqual((r['ok'], r.get('warn')), (False, True), r)
            self.assertIn(place, r['error'])
        self.assertEqual(subprocess.run(['icacls', place], capture_output=True, check=True).stdout, before)
        self.assertEqual(os.listdir(place), ['mine.txt'])

    def with_kinds(self, kind, files={}):
        """A `new` with this kind, or a skip when it is not installed."""
        for name, text in files.items():
            write(os.path.join(self.project, name), text)
        out = sandbox.new(self.project, [kind], self.home, PLUGIN, take=self.out.get('copy'))
        if not out['ok'] and texts.t('sandbox_no_tool', name=kind) == out['error']:
            self.skipTest(out['error'])
        self.assertTrue(out['ok'], out)
        type(self).out = out

    def test_git_init_and_commit(self):
        self.again()
        for command in ('git init -q tmp/g', 'git -C tmp/g -c user.name=t -c user.email=t@t commit -q --allow-empty -m one'):
            r = self.inside(command)
            self.assertEqual(r['exit'], 0, r)

    def test_traces_sees_a_console_window(self):  # the fault that left 599 terminals: a job with no console starts git without CREATE_NO_WINDOW
        self.again()
        for flags, want in (('', 1), (', creationflags=0x08000000', 0)):
            code = "import subprocess, sys; subprocess.run([sys.executable, '-c', 'import time; time.sleep(1)']%s)" % flags
            r = self.inside('python t.py traces 1 python -c "%s"' % code)
            self.assertEqual((r['exit'], 'WINDOW ConsoleWindowClass' in r['stdout']), (want, bool(want)), r)

    def test_node_runs_a_child(self):
        self.with_kinds('node')
        r = self.inside('''node -e "process.exit(require('child_process').spawnSync(process.execPath,['-v'],{stdio:'inherit'}).status)"''')
        self.assertEqual(r['exit'], 0, r)

    def test_php_runs_with_its_extensions(self):
        self.with_kinds('php')
        r = self.inside('php -r "echo 42;"')
        self.assertEqual((r['exit'], r['stdout'].strip()), (0, '42'), r)

    def test_cargo_builds_and_runs(self):
        self.with_kinds('rust', {'c/Cargo.toml': '[package]\nname = "c"\nversion = "0.1.0"\nedition = "2021"\n',
                                 'c/src/main.rs': 'fn main() { println!("42"); }\n'})
        verb = 'run -q' if sandbox._msvc() else 'check -q'
        r = self.inside('cargo ' + verb, cwd='repo/c')
        self.assertEqual(r['exit'], 0, r)

    def test_tools_and_t_py_cannot_be_written(self):
        for target in ('tools/x', 'tools/python/python.exe', 't.py'):
            r = self.inside('python t.py write ' + target, stdin='x')
            self.assertNotEqual(r['exit'], 0, target)
            self.assertIn('PermissionError', r['stderr'])
        self.assertEqual(self.inside('python t.py write repo/x', stdin='x')['exit'], 0)  # control


if __name__ == '__main__':
    unittest.main()
