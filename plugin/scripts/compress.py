"""The archiver of stage 3: mechanical compression of the memory text the mod gives the model (recall hits, recall_more rows, the quotes
of a handoff). No model calls: the same text always gives the same result. Code in backticks, paths without spaces, links, flags and numbers
are never touched, nor a name, but for its capital where it opens a sentence (ultra).

off    nothing
lite   runs of spaces, blank lines, markdown emphasis
full   lite + function words (articles, copulas, fillers) of English, Russian and Ukrainian; negations and joining words stay
ultra  full + punctuation and the capital letter that opens a line or a sentence; the marks that end a sentence (. ! ;) stay, and the
       commas of a sentence after a negation in it, or "Not needed, delete it" would read "not needed delete"""
import re

LEVELS = ('off', 'lite', 'full', 'ultra')

# Words a reader does not miss. Never here: negations (not, no, не, нет, ні, без), words that join or oppose (or, but, if, или, но,
# если, або, але, якщо), quantifiers (all, only, все, только, лише), prepositions of direction or source (to, from, with, к, из, з, від),
# possession (have, у), the verbs do and have, which also carry meaning of their own. One set for the three languages: a function word of
# one of them is no content word of another.
# of and who stay: "12 of 40 failed", "who deleted it?" lose their sense without them. So do on ("compression is on"), just and просто
# ("not just a bug" is no "not a bug"), бы, б, би (what would have happened did not), ли (a question) and am (at 9 am).
STOP = frozenset('''
a an the and is are was were be been being in at for that this these those it its very really quite also there which
и а же вот ведь уж это этот эта эти этого этой этом этим этих то та тот есть был была было были в во на о об обо по для при очень
тоже также
і й та ж ось адже це цей ця ці цього цієї цьому цим цих той є був була було були на о об по для при дуже теж також
'''.split())

# shortcut: only code in backticks is safe; a path with spaces (C:\Documents and Settings) or a commit message in quotes written as
# prose loses its function words like prose does. Teach _prose to spare quoted runs if a worker misreads one.
# A fence a snippet cut off runs to the end. A line with an odd number of backticks goes whole: which side of one is code cannot be told
_CODE = re.compile(r'```.*?(?:```|\Z)|^(?![^\n]*```)[^`\n]*`(?:[^`\n]*`[^`\n]*`)*[^`\n]*$|``[^\n]+?``|`[^`\n]*`', re.S | re.M)
# around whole words only, not inside a formula or a path (x**2, src/**/*.ts, **/bin/**); the inside holds no * (a long line stays linear)
_EMPHASIS = re.compile(r'(?<![\w*/])\*\*(?![\s/])([^*\n]+)(?<![\s/])\*\*(?![\w*/])')
_SPACES = re.compile(r'[ \t]+')
_BLANKS = re.compile(r'\n[ \t]*(?:\n[ \t]*)+')
_WORD = re.compile(r"[^\W\d_]+(?:['’-][^\W\d_]+)*")  # letters only, an apostrophe or a hyphen inside: пам'ять, що-небудь
_LEAD = '(["\'«“‘[{…'
_TAIL = ')"\'»”’.,;:!?…]}'
_CLOSE = ')"\'»”’]}'  # what may stand after the end of a sentence
_DROP = ',.;:!"\'“”‘’()'  # what ultra takes off a plain word; « » (a match), … (a cut), ? and brackets ([al-handoff]) stay
_KEEP = '…?'  # what stays of a function word that goes: a cut and a question are no function words
_DASHES = frozenset('-–—:;,.')  # a token of these alone is no word
_SIGNS = frozenset('+-*/=<>!&|%^')  # of an operator
_JOIN = frozenset('and or и или і або'.split())
_NEG = frozenset('no not never нет не ні без'.split())  # and words ending in n't: ultra keeps the commas of the sentence from there on
_ENDS = '.!;'  # of a sentence: kept at full and ultra, also when the word before it goes
_MARKERS = frozenset('-.')  # but of these alone (-, --, ., ..) it is part of a command (cd .., git checkout -) unless it opens the line: a list's dash


def _tied(toks, i):
    """Whether the tokens beside `toks[i]` make it more than a function word or a dash: 100 – 120, a > b, a and b."""
    left, right = toks[max(0, i - 1):i], toks[i + 1:i + 2]
    near = left + right
    if set(toks[i]) <= _DASHES:
        return len(near) == 2 and all(any(c.isdigit() for c in t) for t in near)
    word, *beside = (t.strip(_LEAD + _TAIL).lower() for t in (toks[i], *near))
    if word in _JOIN and any(len(w) == 1 and w.isalpha() for w in beside):
        return True
    # a sign that opens the line is the mark of a list or a quotation
    return len(word) == 1 and (any(w in _JOIN for w in beside) or any(set(t) <= _SIGNS for t in left * (i > 1) + right))


def _negates(tok):
    word = tok.strip(_LEAD + _TAIL).lower()
    return word in _NEG or word.endswith(("n't", 'n’t'))


def _word(tok, level, first, start, tied, words, neg):
    """One token of prose at `level` (full or ultra): the token, changed or not, or '' when it goes. `first`: it opens its line; `start`: or a
    sentence; `tied`: the tokens beside it keep it (`_tied`); `words`: what the line kept so far; `neg`: a negation stands in its sentence,
    up to this token."""
    i = 0
    while i < len(tok) and tok[i] in _LEAD:
        i += 1
    j = len(tok)
    while j > i and tok[j - 1] in _TAIL:
        j -= 1
    lead, core, tail = tok[:i], tok[i:j], tok[j:]
    if set(tok) <= _DASHES:
        if tok == ',' and neg:
            return tok  # the sentence went on past code: `Don't touch `x`, delete y`
        return '' if level == 'ultra' and not tied and (first or not set(tok) <= _MARKERS.union(_ENDS)) else tok
    if not _WORD.fullmatch(core):
        return tok  # code, a path, a link, a number, a name with digits or _: as it is
    marked = '«' in lead or '»' in tail  # the word the search matched stays whatever it is
    # an abbreviation is no function word: at 9 AM, Mode: ON; nor is a capital letter inside a line (plan A or plan B)
    if not marked and not tied and core.lower() in STOP and not (core.isupper() and (len(core) > 1 or not first)):
        marks = ''.join(c for c in tail if c in (_ENDS + (',' if neg else '') if level == 'ultra' else _ENDS + ',:'))
        if marks and words and not words[-1].rstrip(_CLOSE).endswith(('.', '!', '?', ';', '…')):
            words[-1] = words[-1].rstrip(',:') + marks  # "do not push it. Release" must not read "do not push Release"
            marks = ''
        kept = ''.join(c for c in lead + tail if c in _KEEP and c not in _ENDS)
        return kept + ('' if words or first else marks)  # after code the mark has no word to join
    if level != 'ultra':
        return tok
    if start and not marked and len(core) > 1 and core == core.capitalize():
        core = core.lower()  # not an abbreviation (API, MEMORY) nor a mixed-case name (GitHub), nor a single letter (git's M)
    keep = _ENDS + (',' if neg else '')
    return ''.join(c for c in lead if c not in _DROP) + core + ''.join(c for c in tail if c not in _DROP or c in keep)


def _prose(text, level, opens, neg):
    """A stretch of text without code: its spaces and blank lines squeezed, and at full and ultra its words; the whitespace at its two
    ends stays, so it still parts from the code beside it. `opens`: nothing stands before it on its first line. `neg`: a list of one flag,
    a negation in the sentence so far; code and a line break leave it, a blank line ends it."""
    start = len(text) - len(text.lstrip())  # slices, not a regular expression: that was quadratic on a long run of spaces
    end = max(start, len(text.rstrip()))
    pre, mid, post = text[:start], text[start:end], text[end:]
    mid = _EMPHASIS.sub(r'\1', mid)
    if level in ('full', 'ultra'):
        lines = []
        for n, line in enumerate(mid.split('\n')):
            toks, words = line.split(), []
            begins = start = opens or '\n' in pre or n > 0
            neg[0] = neg[0] and bool(toks or n == 0)
            for i, tok in enumerate(toks):
                neg[0] = neg[0] or _negates(tok)
                start = start and '…' not in tok  # a text cut in two begins in the middle of a sentence
                word = _word(tok, level, begins and i == 0, start, _tied(toks, i), words, neg[0])
                neg[0] = neg[0] and not tok.rstrip(_CLOSE).endswith(('.', '!', '?', ';'))
                words += [word] if word else []
                # a word that went, a number or a list's mark leaves the start to the next one
                start = tok.rstrip(_CLOSE).endswith(('.', '!', '?')) or start and not (word and any(c.isalpha() for c in word))
            lines.append(line[:len(line) - len(line.lstrip())] + ' '.join(words))  # the indent of a list item stays
        mid = '\n'.join(lines)
    squeezed = []
    for line in mid.split('\n'):
        rest = line.lstrip(' \t')
        squeezed.append(line[:len(line) - len(rest)] + _SPACES.sub(' ', rest).rstrip())
    return _SPACES.sub(' ', pre) + _BLANKS.sub('\n\n', '\n'.join(squeezed)) + _SPACES.sub(' ', post)


def compress(text, level):
    """`text` at `level`, one of LEVELS. Code (fenced or inline) goes through as it is."""
    if level == 'off' or not text:
        return text
    if level not in LEVELS:
        raise ValueError('compression level: %s (%s)' % (level, ', '.join(LEVELS)))
    if text.count('```') % 2:
        return text  # a snippet cut a fence in two: which side is code cannot be told, so none of it is touched
    out, at, neg = [], 0, [False]
    for m in _CODE.finditer(text):
        out += [_prose(text[at:m.start()], level, at == 0, neg), m.group()]
        at = m.end()
    out.append(_prose(text[at:], level, at == 0, neg))
    return ''.join(out).strip()
