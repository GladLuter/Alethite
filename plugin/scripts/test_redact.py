import ast
import glob
import os
import random
import re
import time
import unittest
from unittest import mock
import crypto
import redact as redact_module
from redact import redact

H = '[скрыто]'

class RedactTest(unittest.TestCase):
    def test_curl_and_docker_linear(self):
        for raw in ('curl x ' * 6000, 'docker login x ' * 3000):
            t0 = time.time()
            redact(raw)
            self.assertLess(time.time() - t0, 1, raw[:12])
        self.assertEqual(redact('curl -u user:secret https://x'), 'curl -u user:' + H + ' https://x')
        self.assertNotIn('secret', redact('docker login -p secret'))

    def test_curl_password_after_long_args(self):
        args = '-H "x: y" ' * 200  # past 1000 characters
        for head, flag in (('curl ', '-u user:secret'), ('docker login ', '-p secret'), ('sshpass ', '-p secret')):
            self.assertNotIn('secret', redact(head + args + flag + ' https://x'), head)
        for raw in ('curl x ' * 6000, 'sshpass x ' * 4000):
            t0 = time.time()
            redact(raw)
            self.assertLess(time.time() - t0, 1, raw[:12])

    def test_hidden(self):
        for raw in ['sk-ant-api03-' + 'a' * 40, 'sk-or-v1-' + 'b' * 40, 'ghp_' + 'C' * 36,
                    'github_pat_' + 'd' * 40, 'AKIA' + 'E' * 16, 'xoxb-1234567890-abcdefghij',
                    'AIza' + 'f' * 35, 'eyJhbGciOiJIUzI1NiJ9.eyJzdWIiOiIxMjM0NTY3ODkwIn0.c2lnbmF0dXJlc2ln']:
            self.assertNotIn(raw, redact('key ' + raw + ' end'), raw)

    def test_private_key_block(self):
        pem = '-----BEGIN OPENSSH PRIVATE KEY-----\nAAAAB3Nza\nxyz\n-----END OPENSSH PRIVATE KEY-----'
        self.assertEqual(redact('a\n' + pem + '\nb'), 'a\n' + H + '\nb')

    def test_key_value_keeps_name(self):
        self.assertEqual(redact('password=hunter22'), 'password=' + H)
        self.assertEqual(redact('пароль: qwerty12'), 'пароль: ' + H)
        self.assertEqual(redact('GITHUB_TOKEN=abc123def456'), 'GITHUB_TOKEN=' + H)
        self.assertEqual(redact('"api_key": "k-123456789"'), '"api_key": "' + H + '"')
        self.assertEqual(redact('Authorization: Bearer abcdefghijklmnop1234'), 'Authorization: Bearer ' + H)
        self.assertEqual(redact('https://user:s3cret@host/x'), 'https://' + H + '@host/x')

    def test_review_round1(self):
        for raw, kept in [('password=1234!abc', 'password='), ('password=2024!', 'password='),
                          ('password=1234-5678', 'password='), ('token=123456.abcdef', 'token='),
                          ('password: "12 345"', 'password: "'), ('SECRET_KEY=abc123xyz', 'SECRET_KEY='),
                          ('secret_key = "abc123xyz"', 'secret_key = "'), ('private_key=abc123xyz', 'private_key='),
                          ('passphrase=abc123xyz', 'passphrase='), ('x-api-key: abc123xyz', 'x-api-key: '),
                          ('api-key=abc123xyz', 'api-key='), ('"secretAccessKey": "abc123xyz"', '"secretAccessKey": "')]:
            self.assertEqual(redact(raw), kept + H + ('"' if kept.endswith('"') else ''), raw)
        for ok in ['token: "4096"', 'pass: 12', 'tests pass: 12', 'max_key: 10', 'secret: 1234']:
            self.assertEqual(redact(ok), ok)

    def test_digit_passwords_are_hidden_after_password_names(self):
        for raw, want in [('password=123456', 'password=' + H), ('pwd: 1234', 'pwd: ' + H), ('пароль: 2580', 'пароль: ' + H),
                          ('passwd=1234', 'passwd=' + H), ('DB_PASS=1234', 'DB_PASS=' + H), ('db_pass: 1234', 'db_pass: ' + H),
                          ('"password": "1234"', '"password": "' + H + '"')]:
            self.assertEqual(redact(raw), want, raw)

    def test_password_arguments_of_more_commands(self):
        for raw, want in [('sqlcmd -S srv -U sa -P S3cr3t!', 'sqlcmd -S srv -U sa -P ' + H),
                          ('SQLCMD -S srv -P S3cr3t! -d db', 'SQLCMD -S srv -P ' + H + ' -d db'),
                          ('ConvertTo-SecureString "Pa55word" -AsPlainText -Force', 'ConvertTo-SecureString "' + H + '" -AsPlainText -Force'),
                          ("convertto-securestring -String 'Pa55word' -Force", "convertto-securestring -String '" + H + "' -Force"),
                          ('smbclient //srv/share -U bob%Pa55', 'smbclient //srv/share -U bob%' + H),
                          ('redis-cli -h r -a Pa55', 'redis-cli -h r -a ' + H),
                          ('az login -u me -p Pa55', 'az login -u me -p ' + H),
                          ('htpasswd -b .htpasswd bob Pa55', 'htpasswd -b .htpasswd bob ' + H),
                          ('htpasswd -cb f bob Pa55', 'htpasswd -cb f bob ' + H),
                          ('htpasswd -bB f bob Pa55 x', 'htpasswd -bB f bob ' + H + ' x'),
                          ('htpasswd -nb bob Pa55', 'htpasswd -nb bob ' + H)]:
            self.assertEqual(redact(raw), want, raw)
        for ok in ['ssh -P 2222 host', 'mysql -P 3306', 'sqlcmd -S srv -p 5', 'redis-cli -h r -p 6379', 'htpasswd f bob',
                   'smbclient //srv/share -U bob', 'a login -u me -p']:
            self.assertEqual(redact(ok), ok)

    def test_long_lines_of_the_new_rules_stay_linear(self):
        # a line against one twice as long, in the time of this process: only a quadratic pattern takes four times as long
        def best(line):
            times = []
            for _ in range(3):
                start = time.process_time()
                redact(line)
                times.append(time.process_time() - start)
            return min(times)
        for head, unit, n in (('password=', '1', 25000), ('', 'sqlcmd ', 5000), ('', 'htpasswd -b ', 2500), ('', 'ConvertTo-SecureString ', 2500),
                              ('', 'smbclient -U ', 5000), ('', 'redis-cli ', 5000), ('', 'az ', 7500),
                              ('', 'curl -u "a:', 2500), ('', 'curl -ua ', 4000), ("sshpass -p '", 'a ', 15000), ('', 'sshpass -p"', 2500), ('', 'setx ', 6000),
                              ('setx ', 'token', 6000), ('setx ', 'api_key', 4000), ('', 'net use /user:a ', 2000), ('', 'net use ', 4000),
                              ('schtasks ', '/r ', 10000), ('', 'schtasks /rp ', 2500), ('', 'пароль ', 5000), ('пароль ', 'a.', 15000), ('', 'пароль a b ', 3000),
                              ('', 'password is ', 3000), ('пароль ', 'ж', 30000), ('', 'токен: ', 5000), ('', 'токен: "a ', 4000), ('', 'api_key', 6000), ('', 'xPass', 6000), ('xPass: ', 'a', 30000),
                              ('', 'api key ', 5000), ('api key: ', 'a', 30000), ('', 'pw=', 10000), ('', '"auth": "', 3500), ('"auth": "', 'a', 30000),
                              ('Private-Lines: 9 ', 'AbCd ', 6000), ('', 'Private-Lines: 9 ', 2000), ('', 'CG1-', 8000), ('CG1', '\n', 30000)):
            short, long = best(head + unit * n), best(head + unit * n * 2)
            self.assertLess(long, 3 * short + 0.1, unit)

    def test_prefix_tokens(self):
        for raw in ['shpat_' + 'a1' * 16, 'shpss_' + 'b2' * 16, 'hf_' + 'A' * 34, 'glpat-' + 'x' * 20, 'npm_' + 'Z' * 36,
                    'pypi-AgEIcHlwaS5vcmc' + 'A' * 60, 'sk_live_' + 'a' * 24, 'sk_test_' + 'b' * 24, 'rk_live_' + 'c' * 24,
                    'ya29.' + 'a0AfH6SM' * 4, 'SG.' + 'a' * 22 + '.' + 'b' * 43, '123456789:AAH' + 'x' * 32]:
            self.assertEqual(redact('key ' + raw + ' end'), 'key ' + H + ' end', raw)
        self.assertEqual(redact('https://api.telegram.org/bot123456789:AAH' + 'x' * 32 + '/getMe'), 'https://api.telegram.org/bot' + H + '/getMe')

    def test_tokens_of_azure_slack_google_stripe_and_age(self):
        conn = 'DefaultEndpointsProtocol=https;AccountName=acc;AccountKey=Zm9vYmFy' + 'eA' * 20 + '==;EndpointSuffix=core.windows.net'
        self.assertEqual(redact(conn), 'DefaultEndpointsProtocol=https;AccountName=acc;AccountKey=' + H + ';EndpointSuffix=core.windows.net')
        bus = 'Endpoint=sb://x.servicebus.windows.net/;SharedAccessKeyName=root;SharedAccessKey=abc' + 'D' * 40 + '='
        self.assertTrue(redact(bus).endswith(';SharedAccessKey=' + H))  # an access key already: its name goes too, as before
        sas = 'https://acc.blob.core.windows.net/c/f?sv=2022-11-02&se=2026-12-31&sig=AbCdEfGhIjKl0123456789%3D&sp=r'
        self.assertEqual(redact(sas), 'https://acc.blob.core.windows.net/c/f?sv=2022-11-02&se=2026-12-31&sig=' + H + '&sp=r')
        for raw in ['xapp-1-A0123456789-1234567890123-' + 'ab' * 32, 'GOCSPX-' + 'AbCd' * 7, 'whsec_' + 'Ab01' * 8,
                    'AGE-SECRET-KEY-1' + 'QYQSZQGP' * 7]:
            self.assertEqual(redact('key ' + raw + ' end'), 'key ' + H + ' end', raw)
        for ok in ['AccountName=acc', 'the sig= parameter', 'xapp- is the Slack app prefix', 'whsec_ is the webhook prefix']:
            self.assertEqual(redact(ok), ok)

    def test_more_key_names(self):
        for raw, kept in [('DB_PASS=hunter22', 'DB_PASS='), ('pass: hunter22', 'pass: '), ('"pass": "hunter22"', '"pass": "'),
                          ('ENCRYPTION_KEY=abc123xyz', 'ENCRYPTION_KEY='), ('encryption-key: abc123xyz', 'encryption-key: '),
                          ('signing_key = "abc123xyz"', 'signing_key = "'), ('signingKey=abc123xyz', 'signingKey='),
                          ('SESSION_KEY=abc123xyz', 'SESSION_KEY='), ('sessionkey: abc123xyz', 'sessionkey: ')]:
            self.assertEqual(redact(raw), kept + H + ('"' if kept.endswith('"') else ''), raw)

    def test_command_line_forms(self):
        for raw, want in [('curl --token abc123xyz https://x', 'curl --token ' + H + ' https://x'),
                          ('--password hunter22', '--password ' + H), ('--password 123456', '--password ' + H),
                          ('--password=hunter22', '--password=' + H), ('--api-key abc123xyz --v', '--api-key ' + H + ' --v'),
                          ('--secret "my secret phrase" x', '--secret "' + H + '" x'), ('--db-pass hunter22', '--db-pass ' + H),
                          ('mysql -u root -phunter22 db', 'mysql -u root -p' + H + ' db'),
                          ('mysqldump -p"my secret" db', 'mysqldump -p"' + H + '" db')]:
            self.assertEqual(redact(raw), want, raw)

    def test_stage1_review_leftovers(self):
        # a bare `pass` after a word counts before a secret-shaped value; a flag named in prose has no value
        for raw, want in [('admin pass: hunter22', 'admin pass: ' + H), ('user=a pass=hunter22', 'user=a pass=' + H),
                          ('  pass: hunter22', '  pass: ' + H), ('--token in-house', '--token ' + H), ('--password a1b2', '--password ' + H),
                          ('--secret "and more"', '--secret "' + H + '"'),
                          ('mysql -u root -e "select 1 from mysql.user" -phunter22', 'mysql -u root -e "select 1 from mysql.user" -p' + H)]:
            self.assertEqual(redact(raw), want, raw)
        # a password that starts like a word of prose is still a password; a wrapper of mysql is still mysql (the review of PR 1)
        for raw, want in [('--password Or@nge99', '--password ' + H), ('--password a!b', '--password ' + H), ('--token a@b3', '--token ' + H),
                          ('--password the#1', '--password ' + H), ('--token with=x', '--token ' + H),
                          ('run_mysql.sh -u root -pS3cret', 'run_mysql.sh -u root -p' + H), ('my_mysql -pS3cret', 'my_mysql -p' + H)]:
            self.assertEqual(redact(raw), want, raw)
        for ok in ['tests pass: all green', 'all checks pass: ok', 'the --token flag', 'the --token flag.', 'use the --token flag to pass it',
                   '--token or --password', 'Use --password flag', 'the --api-key option is required', 'передай --token флагом']:
            self.assertEqual(redact(ok), ok)

    def test_thousands_of_mysql_on_a_line_stay_linear(self):
        for line in ('mysql ' * 20000, 'mysql_' * 20000):  # no -p: every mysql used to search the rest of the line
            start = time.monotonic()
            self.assertEqual(redact(line), line)
            self.assertLess(time.monotonic() - start, 2)  # quadratic, this took about 20 s

    def test_url_password_with_at(self):
        self.assertEqual(redact('https://user:p@ss@host/x'), 'https://' + H + '@host/x')
        self.assertEqual(redact('git clone https://u:a@b@c@host.org?x=a@b ok'), 'git clone https://' + H + '@host.org?x=a@b ok')

    def test_no_false_positives(self):
        for ok in ['pass the test', 'bypass: true', 'compass=north', 'bypass=1', '--token-budget 500', '--max-tokens 4096',
                   '--secret-key-file key.pem', '--password-stdin', 'ssh -p 22 host', 'docker run -p 8080:80 img', 'mysql -u root -p mydb',
                   'mysql -P3306 db', 'gcc -pthread x.c', 'hf_hub_download(repo)', 'npm_config_cache=/tmp', 'sk_live_ is the Stripe prefix',
                   'pypi-mirror-for-the-intranet-server-of-the-team', 'SG.short.id', 'https://host:8080/a@b', 'at 12:34:56 and 1234567890:abc',
                   'Session key rotation is documented', 'ya29 is a prefix', 'shpat_ is the Shopify prefix','max_tokens = 4096', '"input_tokens": 12, "cache_read_input_tokens": 9000',
                   'token budget is tight', 'password reset flow is broken', 'Кэш истёк, ctx 290k',
                   'https://platform.claude.com/docs/en/about-claude/pricing']:
            self.assertEqual(redact(ok), ok)

    def test_where_a_password_lies_stays(self):
        for ok in ['password reset link: https://x.y/abc123def', 'пароль лежит в: C:\\keys\\pw1.txt', 'password is http://wiki.local/page42', 'password is C:\\keys\\pw12345.txt',
                   'пароль — D:/secrets/pw2.txt', 'пароль лежит в: "C:\\keys\\pw1.txt"']:
            self.assertEqual(redact(ok), ok)
        self.assertEqual(redact('пароль тут: https://bob:Zx81kq27@nas.local/x1'), 'пароль тут: https://' + H + '@nas.local/x1')

    def test_review_of_the_audit(self):
        for raw, secret in [
            ('Bash: ssh-add - <<< "-----BEGIN OPENSSH PRIVATE KEY----- b3BlbnNzaC1rZXktdjEAAAAA', 'b3BlbnNzaC1rZXktdjEAAAAA'),  # cut at 300
            ('curl -d "{\\"password\\":\\"hunter22\\"}" https://x', 'hunter22'),
            ('password: \\"hunter22\\"', 'hunter22'),
            ('SECRET_KEY_BASE=abc123xyz789', 'abc123xyz789'),
            ('New-User -Password hunter22', 'hunter22'),
            ('curl -u admin:hunter22 https://x', 'hunter22'),
            ('docker login -u me -p hunter22', 'hunter22'),
            ('sshpass -p hunter22 ssh -p 22 host', 'hunter22'),
            ('net use Z: \\\\NAS\\share hunter22 /user:bob', 'hunter22'),
            ('Authorization: Basic cm9vdDp0b29y', 'cm9vdDp0b29y'),
            ('https://hooks.slack.com/services/T000/B000/XXXXXXXX', 'T000/B000'),
            ('https://discord.com/api/webhooks/123/abcDEF', 'abcDEF'),
        ]:
            self.assertNotIn(secret, redact(raw), raw)
        self.assertEqual(redact('curl -d "{\\"password\\":\\"hunter22\\"}"'), 'curl -d "{\\"password\\":\\"' + H + '\\"}"')
        self.assertEqual(redact('password=ab\\cd'), 'password=' + H)  # a backslash inside a value is still the value
        for ok in ['ssh -p 22 host', 'docker run -p 8080:80 img', 'git push -u origin main', 'curl -u admin: https://x',
                   'net use Z: \\\\NAS\\share /user:bob', 'a single-pass compiler', 'the -token flag']:
            self.assertEqual(redact(ok), ok)

    def test_recovery_code(self):  # written down, it is typed back in any form: with hyphens, with spaces, in lower case
        code = crypto.make_code(bytes(32))
        for form in (code, code.replace('-', ' '), code.lower()):
            self.assertEqual(redact('код: ' + form), 'код: ' + H)
            self.assertEqual(redact('the code is ' + form + '.'), 'the code is ' + H + '.')
            self.assertEqual(redact('encryption key: ' + form), 'encryption key: ' + H)  # the key-value rule must not cut it first
        self.assertNotIn('CG1-', redact('код: ' + code))
        self.assertEqual(redact('CG1-ABCD-EFGH is only a prefix'), 'CG1-ABCD-EFGH is only a prefix')

    def test_secrets_the_filter_did_not_know(self):  # made up, every one
        b64 = 'AAAAIQ' + 'Dx9k' * 14 + '=='
        for raw, want in [
            ('a -----BEGIN PGP PRIVATE KEY BLOCK-----\nVersion: 1\n\nlQOY\n-----END PGP PRIVATE KEY BLOCK----- b', 'a ' + H + ' b'),
            ('Private-Lines: 2\n%s\nAb12\nPrivate-MAC: 9f' % b64, 'Private-Lines: 2\n' + H + '\nPrivate-MAC: 9f'),
            ('Private-Lines: 14 ' + b64 + ' Dx9', 'Private-Lines: 14 ' + H + ' Dx9'),  # a command: one line, cut short
            ('API key: Zx81kq27', 'API key: ' + H), ('secret key = "Zx81 kq27"', 'secret key = "' + H + '"'),
            ('access key: ' + 'qwertyuiop' * 2, 'access key: ' + H),
            ('curl -uadmin:Zx81kq https://x', 'curl -uadmin:' + H + ' https://x'),
            ('curl -s -u "bob:Hunter2 Hunter" https://x', 'curl -s -u "bob:' + H + ' https://x'),
            ("curl --user='bob:Hunter2 Hunter' https://x", "curl --user='bob:" + H + ' https://x'),
            ("sshpass -p 'Hunter2 Hunter' ssh h", 'sshpass -p ' + H + ' ssh h'), ('sshpass -p"Hunter2 Hunter" ssh h', 'sshpass -p' + H + ' ssh h'),
            ('setx MY_TOKEN abcdefg', 'setx MY_TOKEN ' + H), ('setx /M DB_PASSWORD "a b" ', 'setx /M DB_PASSWORD "' + H + '" '),
            ('SETX OPENAI_API_KEY Zx81 /M', 'SETX OPENAI_API_KEY ' + H + ' /M'),
            ('net use Z: \\\\srv\\share /user:bob Zx81 /persistent:yes', 'net use Z: \\\\srv\\share /user:bob ' + H + ' /persistent:yes'),
            ('net use \\\\srv\\x /USER:"DOM\\bob s" Zx81', 'net use \\\\srv\\x /USER:"DOM\\bob s" ' + H),
            ('schtasks /create /tn x /tr "a && b" /ru me /rp Zx81 /f', 'schtasks /create /tn x /tr "a && b" /ru me /rp ' + H + ' /f'),
            ('schtasks /change /RP "Zx 81"', 'schtasks /change /RP "' + H + '"'),
            ('пароля: Zx81', 'пароля: ' + H), ('с паролем = Zx81', 'с паролем = ' + H), ('паролі: Zx81', 'паролі: ' + H),
            ('пароль от базы: Zx81kq27', 'пароль от базы: ' + H), ('Пароль для входа туда = "Zx81 kq27!"', 'Пароль для входа туда = "' + H + '"'),
            ('пароль от nas.local: Zx81kq27', 'пароль от nas.local: ' + H), ('password for admin: Zx81kq27', 'password for admin: ' + H),
            ('пароль Zx81kq27, запомни', 'пароль ' + H + ', запомни'), ('под паролем Zx81kq27', 'под паролем ' + H),
            ('пароль - Zx81kq27', 'пароль - ' + H), ('the password is Zx81kq27', 'the password is ' + H),
            ('токен: Zx81kq27', 'токен: ' + H), ('с токеном = "Zx81kq27"', 'с токеном = "' + H + '"'),
            ('dbPass: Zx81kq', 'dbPass: ' + H), ('"rootPass": "Zx81kq"', '"rootPass": "' + H + '"'), ('server=h;pw=Zx81;x=1', 'server=h;pw=' + H + ';x=1'),
            ('{"auths": {"r.io": {"auth": "Ym9iOlp4ODE="}}}', '{"auths": {"r.io": {"auth": "' + H + '"}}}'),
            ('{\\"auth\\":\\"Ym9iOlp4ODE=\\"}', '{\\"auth\\":\\"' + H + '\\"}'),
            ('    client-key-data: LS0tLS1CRUdJTiBSU0Eg', '    client-key-data: ' + H)]:
            with self.subTest(raw):
                self.assertEqual(redact(raw), want)
                self.assertEqual(redact(want), want)
        code = crypto.make_code(bytes(range(32)))
        for form in (code[:39] + '\n' + code[39:], code[:38] + '\r\n    ' + code[39:], code.replace('-', ' ').replace(' ', '\n', 8)):
            self.assertEqual(redact('код: ' + form + ' всё'), 'код: ' + H + ' всё')

    def test_words_about_tokens_tests_and_passwords_stay(self):
        for ok in ['токенов: 12k', 'токены: 4096', 'токен: 12k', 'токенов: 12k-15k/день', 'token: 4096', 'tokens per day: 12k', 'tokens: 12k',
                   'token budget for a worker: 120k/session', 'tests pass: all green', 'testsPass: true', '"allTestsPass": false', 'dbPass: 1234',
                   'setx MAX_OUTPUT_TOKENS 64000', 'setx PATH "C:\\x1;C:\\y2"', 'пароль надо сменить', 'пароль от базы: надо сменить', 'пароль сменили: 2026',
                   'пароль от базы: в 1Password', 'пароль сменил. Версия: 0.14.0-beta2', 'password for admin: ask Bob', 'the password is wrong', 'password is required',
                   'the API key is in the vault', 'session key: conv and class', 'private key: see below', 'API keys: two of them',
                   '"auth": "required"', '"auth": "optional"', '"auth": true', 'pw = sync_playwright().start()', 'with sync_playwright() as pw: go',
                   'Private-Lines: is a field of the file', 'net use Z: \\\\srv\\x /user:bob /persistent:yes', 'net use Z: \\\\srv\\x /user:bob *',
                   '`net use Z: \\\\srv\\x /user:bob` works', 'net use Z: \\\\srv\\x /user:bob && dir', 'schtasks /create /rp * /f', 'schtasks /query /tn x',
                   'curl -url https://x', 'curl --url https://x', 'curl -u admin https://x:80/', 'CG1 this text goes over\nmore than just one line']:
            with self.subTest(ok):
                self.assertEqual(redact(ok), ok)

    def test_a_row_an_older_filter_masked_loses_nothing_more(self):  # a rebuild takes a row of ours that the filter changes for one with a secret
        for row in ['curl -u "bob:' + H + ' https://x -d "a b" -H "c: d"', "sshpass -p " + H + " Hunter' ssh h", 'пароль: ' + H + ' и дальше: abcd12345',
                    'net use Z: \\\\srv\\x ' + H + ' /user:bob', 'password=' + H + ' for admin: abcd12345']:
            self.assertEqual(redact(row), row)

    def test_what_the_filter_makes_it_leaves_as_it_is(self):
        # a rebuild forgets a row of ours that the filter changes as one that holds a secret: a row the filter made must not be one
        for raw, once in [('token=abc pass: all green', 'token=' + H + ' pass: ' + H + ' green'),  # after a value `pass` follows no word
                          ('DB_PASSWORD=hunter pass: ok', 'DB_PASSWORD=' + H + ' pass: ' + H),
                          ('password: qwerty pass: all', 'password: ' + H + ' pass: ' + H),
                          ('Authorization: Bearer api_key=abcd', 'Authorization: Bearer ' + H),
                          ('token=a pass: b pass: c pass: d', 'token=' + H + ' pass: ' + H + ' pass: ' + H + ' pass: ' + H)]:
            self.assertEqual(redact(raw), once, raw)
            self.assertEqual(redact(once), once, raw)
        chain = 'token=a' + ' pass: b' * (redact_module.ROUNDS + 5)  # past the cap: masked as far as it got, and never less
        self.assertTrue(redact(chain).startswith('token=' + H + ' pass: ' + H))
        frags = ['password=', 'pass: ', 'pass ', 'token=', 'secret: ', 'api_key=', '--token ', '-Password ', 'Bearer ', 'Authorization: ',
                 'Basic ', 'mysql -p', 'curl -u a:', 'sshpass -p ', 'https://u:', '@host', '?sig=', 'abc', 'hunter22', 'all green', 'ok', '12',
                 'q' * 20, 'sk-' + 'a' * 24, H, ' ', ' ', 'пароль ', 'пароля: ', 'от базы: ', 'password is ', 'токен: ', 'dbPass: ', 'pw=',
                 'API key: ', 'curl -u"a:', "sshpass -p '", 'setx A_TOKEN ', 'net use /user:a ', 'schtasks /rp ', '"auth": "', 'Private-Lines: 2 ',
                 'Zx81kq27', 'Ym9iOlp4ODE=', '\n', '"', "'", ',', ';', ':', '=', '\\']
        rnd = random.Random(10)  # the same strings on every run
        for _ in range(20000):
            raw = ''.join(rnd.choice(frags) for _ in range(rnd.randint(2, 8)))
            once = redact(raw)
            self.assertEqual(redact(once), once, raw)


# a function that writes a text of the index -> the functions that mask what it writes. A new writer, or a new caller of one that does not
# mask itself, goes in here only with its redact
WRITERS = {'lessons.save': ('lessons.save',),
           'memdb._records': ('memdb._records',),
           'memdb._ours': ('memdb._records',),
           'memdb._mask_own': ('memdb.forget_text', 'memdb._remask'),
           'memdb._mask': ('memdb.sweep_imports', 'memdb._remask'),
           'sync._import': ('sync._import',)}  # not the text of our own folder: a masked one would not match its hash when it goes out again
_WRITE = re.compile(r'\b(?:INSERT(?:\s+OR\s+\w+)?|REPLACE)\s+INTO\s+chunks\b(?!\s*\(\s*chunks\b)|\bUPDATE\s+chunks\s+SET\b[^?]*?\btext\s*=', re.I)


class ForCutTest(unittest.TestCase):
    PEM = '-----BEGIN PRIVATE KEY-----\n' + ('Zm9vYmFy' * 8 + '\n') * 49 + '-----END PRIVATE KEY-----'  # as long as a 4096-bit key

    def cut(self, text, head, tail=0):
        """What for_cut gave, its two ends checked against the masked whole, and the longest text it masked."""
        seen = []
        with mock.patch.object(redact_module, 'redact', side_effect=lambda s: seen.append(len(s)) or redact(s)):
            out = redact_module.for_cut(text, head, tail)
        whole = redact(text)
        self.assertTrue(whole.startswith(redact(out[:head])), redact(out[:head])[-80:])
        if tail:
            self.assertTrue(whole.endswith(redact(out[-tail:])), redact(out[-tail:])[:80])
        return out, max(seen)

    def test_a_secret_across_a_cut_of_a_long_text_and_no_more_work_for_a_longer_one(self):
        for secret in ('ghp_' + 'a1B2' * 9, 'password=Qq1' + 'z' * 60, self.PEM):
            for size in (200_000, 600_000):
                for head, tail in ((200, 300), (300, 0)):
                    fill = ('word ' * (size // 5))
                    at = [fill[:head - 20] + secret + ' ' + fill]
                    if tail:
                        at.append(fill + ' ' + secret + fill[:tail - 20])
                    for text in at:
                        with self.subTest((secret[:8], size, head, tail, text.index(secret))):
                            _, longest = self.cut(text, head, tail)
                            self.assertLessEqual(longest, max(head, tail) + redact_module.WINDOW)

    def test_a_long_text_without_secrets_and_a_short_one_stay_as_they_are(self):
        for text in ('word ' * 40_000, 'x password=Qq1zzzz ' * 3):
            self.assertIs(self.cut(text, 5000, 5000)[0], text) if 'password' not in text else self.cut(text, 20, 20)

    def test_a_key_longer_than_the_window_does_not_show_its_end(self):
        key = '-----BEGIN PRIVATE KEY-----\n' + ('Zm9vYmFy' * 8 + '\n') * 150 + '-----END PRIVATE KEY-----'
        out, _ = self.cut('word ' * 40_000 + key + ' done', 200, 300)
        self.assertNotIn('Zm9v', out[-300:])


class IndexWritersTest(unittest.TestCase):
    def test_every_writer_of_the_index_masks_secrets(self):
        functions = {}
        for path in glob.glob(os.path.join(glob.escape(os.path.dirname(os.path.abspath(__file__))), '*.py')):
            module = os.path.basename(path)[:-3]
            if not module.startswith('test_'):
                with open(path, encoding='utf-8') as f:
                    tree = ast.parse(f.read())
                for node in tree.body:  # a method or a write outside any function lands under its class or under '?'
                    functions.setdefault('%s.%s' % (module, getattr(node, 'name', '?')), []).extend(ast.walk(node))

        def calls(nodes):
            return {getattr(n.func, 'id', getattr(n.func, 'attr', None)) for n in nodes if isinstance(n, ast.Call)}
        writers = {name for name, nodes in functions.items()
                   if any(isinstance(n, ast.Constant) and isinstance(n.value, str) and _WRITE.search(n.value) for n in nodes)}
        self.assertEqual(writers, set(WRITERS))
        for writer, maskers in WRITERS.items():
            for masker in maskers:
                self.assertIn('redact', calls(functions[masker]), writer)
            if writer not in maskers:  # masked by its callers: exactly those listed
                short = writer.split('.')[1]
                self.assertEqual({name for name, nodes in functions.items() if short in calls(nodes)}, set(maskers), writer)


if __name__ == '__main__':
    unittest.main()
