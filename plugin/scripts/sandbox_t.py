"""t.py in the root of a sandbox: reads, finds and writes files from inside the container, where the tester has no other tool.

python t.py read <file> [first [last]] | find <regex> <file or folder> | write <file> (the text on stdin) | scenarios [part of a name]

A scenario is scenarios/<area>_<name>.py: run from the root of the sandbox, exit 0 means the promise holds. A .js, .mjs or .cjs one is
only listed, with the command that runs it."""
import os
import re
import subprocess
import sys
import tempfile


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
        dirs[:] = sorted(d for d in dirs if not getattr(os.lstat(os.path.join(folder, d)), 'st_reparse_tag', 0))  # a link may lead round
        for name in sorted(names):
            yield os.path.join(folder, name)


def scenarios(part, root, seconds=60):
    """Runs those whose name holds `part`; 1 when one is broken."""
    folder = os.path.join(root, 'scenarios')
    names = sorted(n for n in os.listdir(folder) if n.endswith(('.py', '.js', '.mjs', '.cjs')) and part in os.path.splitext(n)[0]) if os.path.isdir(folder) else []
    if not names:
        print('no scenarios')
        return 0
    broken = node = 0
    for name in names:
        if not name.endswith('.py'):  # node runs in the sandbox only as the first program, so this one cannot start it
            node += 1
            print('NOT RUN %s: node --preserve-symlinks --preserve-symlinks-main scenarios/%s' % (os.path.splitext(name)[0], name), flush=True)
            continue
        with tempfile.TemporaryFile() as out:  # not a pipe: a process the scenario leaves behind would hold it open past the limit
            try:
                code = subprocess.run([sys.executable, os.path.join('scenarios', name)], cwd=root, stdin=subprocess.DEVNULL, stdout=out,
                                      stderr=subprocess.STDOUT, timeout=seconds).returncode
                why = 'exit %d' % code
                out.seek(max(out.seek(0, os.SEEK_END) - 4096, 0))
                why = (out.read().decode('utf-8', errors='replace').strip().splitlines() or [why])[-1][-300:]
            except subprocess.TimeoutExpired:
                code, why = 1, 'over %d s' % seconds
        broken += code != 0
        print('BROKEN %s: %s' % (name[:-3], why) if code else 'ok %s' % name[:-3], flush=True)
    print('%d ok, %d broken' % (len(names) - node - broken, broken) + (', %d not run' % node if node else ''))
    return 1 if broken else 0


def main(args):
    if not args:
        sys.exit(__doc__)
    cmd, rest = args[0], args[1:]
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
        sys.exit(scenarios(rest[0] if rest else '', os.path.dirname(os.path.abspath(__file__))))
    else:
        sys.exit(__doc__)


if __name__ == '__main__':
    main(sys.argv[1:])
