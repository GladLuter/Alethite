import re

H = '[скрыто]'
# shortcut: `pass` counts only when no letter precedes it (DB_PASS, pass; bypass and compass stay) or as Pass in camelCase (dbPass).
# After a word and a space it is mostly the verb ("tests pass: all green"), in camelCase often too (testsPass: true): there it counts only
# before a value with a digit or a sign ("admin pass: hunter22"), so a password of letters alone written that way is missed.
# A name with a space ("API key:") is prose more often than not: the value has a digit or is long. The tail of a name is short: a run of
# api_key without a break took the square of its length.
# Group `d` marks the names after which even a value of only digits is a password (a bare `pass: 12` is a test count, `token: "4096"` a size).
_NAME = (r'(?:(?P<d>password|passwd|pwd|(?<![^\W_])pw(?==)|парол\w{1,3}|(?<=_)pass)|(?:(?<![a-z])(?<![^\W\d_][ \t])pass'
         r'|(?:(?<![a-z])pass|(?-i:(?<=[a-z\d])Pass))(?=["\']?[ \t]*[:=][ \t]*["\']?[^\s"\',;]*?(?![^\W\d_])[^\s"\',;]))|secret|token|passphrase'
         r'|client-key-data|(?:api|access|secret|private|encryption|signing|session|account)'
         r'(?:[_-]?key\w{0,40}|[ ]key(?=["\']?[ \t]*[:=][ \t]*["\']?(?:[^\s"\',;]*\d|[^\s"\',;]{16}))))')
# a value after an opening quote runs to the closing quote, else to a separator
_ANY = r'(?:(?<=["\'])[^"\'\n]+|[^\s"\',;]+)'
# a value in prose: 8 characters or more, a letter and a digit among them, so that a plain word or a number is none ("пароль надо сменить")
_SOLID = (r'(?:(?<=["\'])(?=[^"\'\n]*\d)(?=[^"\'\n]*[^\W\d_])[^"\'\n]{8,}'
          r'|(?=[^\s"\',;]*\d)(?=[^\s"\',;]*[^\W\d_])[^\s"\',;]{8,})')
_PASSWORD = r'(?<![^\W\d_])(?:парол\w{1,3}|password)'
# in prose, an address or a path says where the password lies; a login in a URL has a rule of its own
_NOT_A_PLACE = (r'(?!https?://|[A-Za-z]:[\\/])(?!(?<=http:)//)(?!(?<=https:)//)(?!(?<=[ \t"\'][A-Za-z]:)[\\/])')  # the last three: the colon of the address taken for the sign
# to the closing quote when group 2 is the opening one, else to a space
_QUOTED = r'(?(2)(?!' + re.escape(H) + r')(?:(?!\2)[^\n])+|\S+)'
# what follows a flag's name in prose ("the --token flag", "--token or --password"): no value, nothing to hide. Only a whole word
# with at most closing punctuation after it: "Or@nge99" or "a!b" starts like prose and is a password
_PROSE = (r'(?:flags?|options?|arguments?|args?|parameters?|params?|switch|value|and|or|to|with|for|of|in|is|the|a|an'
          r'|флаг\w*|опци\w*|параметр\w*|ключ\w*|прапор\w*|опці\w*|и|или|і|або)(?=[.,;:)]*(?:\s|\Z))')

_NAMES = ('pass', 'pwd', 'pw=', 'парол', 'secret', 'token', 'key')  # one of them is in every match of _NAME

# (pattern, replacement, words): group 1, when present, is the part that stays. Without any of the words, in lower case, the rule finds
# nothing: most texts have none, and looking for a word is far cheaper than the pattern
_RULES = [(re.compile(p), r, words) for p, r, *words in [
    # a block cut short (a tool summary keeps 300 characters) is hidden to the end of the text
    (r'(?s)-----BEGIN [A-Z ]*PRIVATE KEY(?: BLOCK)?-----.*?(?:-----END [A-Z ]*PRIVATE KEY(?: BLOCK)?-----|\Z)', H),
    # a PuTTY key: the lines of base64 after the count
    (r'(\bPrivate-Lines:[ \t]*\d+\s+)[A-Za-z0-9+/]{4,}={0,2}(?!\S)(?:\s+[A-Za-z0-9+/]{4,}={0,2}(?!\S))*', r'\1' + H, 'private-lines'),
    (r'https://(?:hooks\.slack\.com/services|discord(?:app)?\.com/api/webhooks)/\S+', H),
    # the password may hold @: it ends at the last @ before the host
    (r'(?<=://)[^\s/:@]*:[^\s/?#]+(?=@)', H),
    (r'\b(?:sk-[\w-]{20,}|gh[pousr]_[A-Za-z0-9]{36,}|github_pat_\w{22,}|(?:AKIA|ASIA)[0-9A-Z]{16}'
     r'|xox[abprs]-[\w-]{10,}|xapp-[\w-]{10,}|AIza[\w-]{35,}|eyJ[\w-]+\.[\w-]+\.[\w-]+|GOCSPX-[\w-]{20,}|whsec_[A-Za-z0-9+/=]{20,}'
     r'|shp(?:at|ss)_\w{20,}|hf_[A-Za-z0-9]{20,}|glpat-[\w-]{20,}|npm_[A-Za-z0-9]{20,}|pypi-Ag[\w-]{50,}'
     r'|(?:sk|rk)_(?:live|test)_[A-Za-z0-9]{20,}|ya29\.[\w-]{20,}|SG\.[\w-]{22}\.[\w-]{43}|AGE-SECRET-KEY-1[0-9A-Z]{20,})', H),
    # the signature of an Azure SAS URL: the other parameters (sv, se, sp) say nothing
    (r'(?i)([?&]sig=)[^&\s"\'#]+', r'\1' + H),
    (r'(?<!\d)\d{8,10}:[A-Za-z0-9_-]{35}', H),  # Telegram bot token
    # the recovery code of the encryption key (crypto.make_code): written down, it is typed back with hyphens, spaces or neither, so it goes
    # whole before the rules below can cut it at a space; a line may have broken between two groups
    (r'(?i)\bCG1(?:[-\s]{0,8}[A-Z2-7]{4}){14}\b', H, 'cg1'),
    (r'(?i)(\bAuthorization["\']?[ \t]*[:=][ \t]*["\']?(?:\w+[ \t]+)?|\bBearer[ \t]+)[^\s"\',;]{16,}', r'\1' + H),
    (r'(?i)(\bAuthorization["\']?[ \t]*[:=][ \t]*["\']?Basic[ \t]+)[A-Za-z0-9+/=]{8,}', r'\1' + H),  # user:password in base64, short too
    # value: after an opening quote it runs to the closing quote, else to a separator; a value of only digits stays, except after the names of group `d`.
    # Quotes may come escaped (JSON inside a command: \"password\":\"x\"), and then the value ends before the backslash.
    (r'(?i)(' + _NAME + r'\\*["\']?[ \t]*[:=][ \t]*\\*["\']?)'
     r'(?:(?<=["\'])(?(d)|(?!\d+(?![^"\'\n])))(?:[^"\'\n\\]|\\(?!["\']))+|(?(d)|(?!\d+(?![^\s"\',;])))(?:[^\s"\',;\\]|\\(?!["\']))+)', r'\1' + H, *_NAMES),
    # in prose: words between the name and the sign ("пароль от базы: x"), or no sign at all ("пароль x", "password is x")
    (r'(?i)(' + _PASSWORD + r'(?:[ \t]+[^\s:=,;.!?]+(?:[.!?]+[^\s:=,;.!?]+)*){1,3}[ \t]*[:=][ \t]*["\']?)' + _NOT_A_PLACE + _SOLID, r'\1' + H, 'парол', 'password'),
    (r'(?i)((?:' + _PASSWORD + r'[ \t]+[-–—]|(?<![^\W\d_])(?:парол\w{1,3}|password[ \t]+is))[ \t]+["\']?)' + _NOT_A_PLACE + _SOLID, r'\1' + H, 'парол', 'password'),
    # the plural and a short value are LLM tokens ("токенов: 12k")
    (r'(?i)((?<![^\W\d_])токен(?:а|у|ом|е|і)?["\']?[ \t]*[:=][ \t]*["\']?)' + _SOLID, r'\1' + H, 'токен'),
    # Docker's config: user:password in base64, which has a capital letter ("auth": "required" has none)
    (r'(\\*"auth\\*"[ \t]*:[ \t]*\\*")(?=[a-z0-9+/]*[A-Z])[A-Za-z0-9+/]{8,}={0,2}(?=\\*")', r'\1' + H, '"auth'),
    # setx NAME value: the name is looked for once in the whole word, so a long one stays linear
    (r'(?i)(\bsetx[ \t]+(?:/m[ \t]+)?["\']?(?=[\w-]*?' + _NAME + r')[\w-]+["\']?[ \t]+["\']?)(?(d)|(?!\d+(?![^\s"\',;])))' + _ANY, r'\1' + H, 'setx'),
    # `--token <value>` (PowerShell: `-Password <value>`): a flag or a word of prose after it means there is no value; here digits
    # are hidden too. The lookbehind keeps a long run of dashes linear.
    (r'(?i)((?<![\w-])--?[\w-]*' + _NAME + r'[ \t]+(?!-|' + _PROSE + r')["\']?)' + _ANY, r'\1' + H, *_NAMES),
    # `mysql -p<password>`: a space after -p is the prompt form, nothing to hide. The search for -p stops at the next mysql,
    # which starts a search of its own, and a mysql right after a letter or a digit starts none (run_mysql.sh does): a line with
    # thousands of mysql stays linear.
    (r'((?<![^\W_])(?i:mysql)(?:(?!(?<![^\W_])(?i:mysql))[^\n|;&])*?[ \t]-p(?=\S)["\']?)' + _ANY, r'\1' + H),
    # other commands that take a password as an argument: the search stops at the next such command, as for mysql. After an opening quote
    # the value runs to the closing one, but not again in a row masked before: its closing quote went with the password
    (r'(?i)(\bcurl\b(?:(?!\bcurl\b)[^\n|;&])*?\s(?:-u[ =]*|--user[ =]+)(["\'])?[^\s:]+:)' + _QUOTED, r'\1' + H, 'curl'),
    (r'(?i)(\b(?:sshpass|docker\s+login)\b(?:(?!\b(?:sshpass|docker\s+login)\b)[^\n|;&])*?\s-p\s*(["\'])?)' + _QUOTED, r'\1' + H, 'sshpass', 'docker'),
    # sqlcmd: -P is the password, -p is not (and ssh -P, mysql -P are ports: the rule fires after sqlcmd only)
    (r'(\b(?i:sqlcmd)\b(?:(?!\b(?i:sqlcmd)\b)[^\n|;&])*?\s-P\s*)\S+', r'\1' + H),
    (r'(?i)(\bConvertTo-SecureString[ \t]+(?:-String[ \t]+)?(["\']))(?:(?!\2)[^\n])*', r'\1' + H),
    (r'(\b(?i:smbclient)\b(?:(?!\b(?i:smbclient)\b)[^\n|;&])*?\s-U[ \t]*[^\s%]+%)\S+', r'\1' + H),
    (r'(\b(?i:redis-cli)\b(?:(?!\b(?i:redis-cli)\b)[^\n|;&])*?\s-a[ \t]+)\S+', r'\1' + H),
    (r'(\b(?i:az[ \t]+login)\b(?:(?!\b(?i:az[ \t]+login)\b)[^\n|;&])*?\s-p[ \t]+)\S+', r'\1' + H),
    # htpasswd -b: the password is the last of <file> <user> <password>; with -n there is no file
    (r'(\b(?i:htpasswd)[ \t]+-(?=[A-Za-z]*b)(?=([A-Za-z]*n)?)[A-Za-z]+[ \t]+(?(2)|\S+[ \t]+)\S+[ \t]+)\S+', r'\1' + H),
    (r'(?i)(\bnet\s+use\s+(?:\S+\s+)?\\\\\S+\s+)(?!/)\S+', r'\1' + H),
    # a * is the prompt form, here and in schtasks; /tr of schtasks may hold any sign
    (r'(?i)(\bnet\s+use\b(?:(?!\bnet\s+use\b)[^\n|;&])*?\s/user:(?:"[^"\n]*"|[^\s"`]+)[ \t]+)(?![/*|;&<>])\S+', r'\1' + H, '/user:'),
    (r'(?i)(\bschtasks\b(?:(?!\bschtasks\b)[^\n])*?\s/rp[ \t]+(?![/*])["\']?)' + _ANY, r'\1' + H, 'schtasks'),
]]


# a pass can make a name of what it leaves: `token=abc pass: all` becomes `token=[скрыто] pass: all`, where `pass` no longer follows a
# word, and a rebuild takes a row of ours that the filter changes for one that holds a secret. So the passes repeat until nothing
# changes; one `pass:` after another needs one pass each, and a text past the cap is masked as far as it got
ROUNDS = 64


def _once(text):
    low = text.lower()
    for rx, repl, words in _RULES:
        if not words or any(w in low for w in words):
            text = rx.sub(repl, text)
    return text


def redact(text):
    """The text with what the rules find masked: a fixed point, so what it gives is never changed by another call (below the cap)."""
    for _ in range(ROUNDS):
        new = _once(text)
        if new == text:
            break
        text = new
    return text


WINDOW = 4000  # read past a cut: a 4096-bit PEM key is about 3.2 KB


def for_cut(text, head, tail=0):
    """`text` as it may be cut down to its first `head` and last `tail` characters: a half of a secret would not be known for one. As it is
    when masking each kept piece alone shows what masking the whole shows there (what was kept before stays the same), else masked first.
    Of a long text only a window around each cut is read, so the work does not grow with its length."""
    if len(text) > head + WINDOW + (tail + WINDOW if tail else 0):
        first = redact(text[:head + WINDOW])
        last = redact(text[-(tail + WINDOW):]) if tail else ''
        # the whole after all when masking took so much that the edge of a window comes near the cut, or a key began before the window
        spare = WINDOW // 8
        if len(first) >= head + spare and (not tail or len(last) >= tail + spare) and not re.search('PRIVATE KEY(?: BLOCK)?-----', last):
            if first.startswith(redact(text[:head])) and (not tail or last.endswith(redact(text[-tail:]))):
                return text
            return first + ' ' + last if tail else first
    masked = redact(text)
    if masked == text:  # nothing to hide: no need to mask the pieces
        return text
    if masked.startswith(redact(text[:head])) and (not tail or masked.endswith(redact(text[-tail:]))):
        return text
    return masked
