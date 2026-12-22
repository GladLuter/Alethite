"""t.py in the root of a sandbox: reads, finds and writes files from inside the container, where the tester has no other tool.

python t.py read <file> [first [last]] | find <regex> <file or folder> | write <file> (the text on stdin)"""
import os
import re
import sys


def lines(path):
    with open(path, 'rb') as f:
        data = f.read()
    return [] if b'\0' in data[:4096] else data.decode('utf-8', errors='replace').splitlines()  # a binary file holds no lines


def files(top):
    if os.path.isfile(top):
        yield top
    for folder, dirs, names in os.walk(top):
        dirs[:] = sorted(d for d in dirs if not getattr(os.lstat(os.path.join(folder, d)), 'st_reparse_tag', 0))  # a link may lead round
        for name in sorted(names):
            yield os.path.join(folder, name)


def main(args):
    cmd, rest = args[0], args[1:]
    if cmd == 'read':
        all_ = lines(rest[0])
        first = int(rest[1]) if len(rest) > 1 else 1
        last = int(rest[2]) if len(rest) > 2 else len(all_)
        for n in range(max(first, 1), min(last, len(all_)) + 1):
            print('%d: %s' % (n, all_[n - 1]))
    elif cmd == 'find':
        pattern = re.compile(rest[0])
        for path in files(rest[1] if len(rest) > 1 else '.'):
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
    else:
        sys.exit(__doc__)


if __name__ == '__main__':
    main(sys.argv[1:])
