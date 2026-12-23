[English](CATALOG.md) · [Русский](CATALOG.ru.md) · **Українська**

# Каталог уроків Alethite

Готові уроки для Claude Code з Alethite. Урок повертається до агента лише там, де він доречний, і помилка з одного чату не повторюється в наступному. Візьміть ті, яких вам бракує.

У Claude Code `/al-lessons catalog` показує цей список і скільки разів кожна проблема траплялася у ваших чатах (рахується на вашому комп'ютері, нічого не надсилається). `/al-lessons catalog why <номер>` показує де. `/al-lessons add <ім'я>` додає урок і називає його ціну.

Маєте урок, який заощадив вам час? `/al-lessons share <pos>` надрукує його готовим для форми. Надішліть його через [форму уроку](https://github.com/GladLuter/Alethite/issues/new?template=lesson-suggestion.yml).

## Для всіх проєктів

### verify-before-report · правило для всіх проєктів · ≈42 токени у кожному чаті

- **Без нього:** Агент повідомляє число чи результат, які не перевіряв, і помилку ви знаходите потім.
- **Текст:** `Before you report a number, a count or a result, check each one with a cheap command (a count, a search, a test run) and say how you checked it.`
- **Додати:** `/al-lessons add verify-before-report`
- **Або попросіть агента:** «Збережи правило для всіх проєктів: Before you report a number, a count or a result, check each one with a cheap command (a count, a search, a test run) and say how you checked it.» (lesson_save, scope all)

### docs-out-of-repo · правило для всіх проєктів · ≈38 токенів у кожному чаті

- **Без нього:** Плани й звіти потрапляють у коміти і йдуть на GitHub разом із кодом.
- **Текст:** `Keep plans, reports and design notes out of git: write them to a folder outside the repository unless the owner asks for them in it.`
- **Додати:** `/al-lessons add docs-out-of-repo`
- **Або попросіть агента:** «Збережи правило для всіх проєктів: Keep plans, reports and design notes out of git: write them to a folder outside the repository unless the owner asks for them in it.» (lesson_save, scope all)

### lean-subagent-briefs · правило для всіх проєктів · ≈41 токен у кожному чаті

- **Без нього:** Субагент стартує з довгим завданням і всіма інструментами, і старт коштує дорожче за саму задачу.
- **Текст:** `Give a subagent only the tools it needs and a short brief in plain English: names, paths and numbers verbatim, no background it will not use.`
- **Додати:** `/al-lessons add lean-subagent-briefs`
- **Або попросіть агента:** «Збережи правило для всіх проєктів: Give a subagent only the tools it needs and a short brief in plain English: names, paths and numbers verbatim, no background it will not use.» (lesson_save, scope all)

### cheap-model-first · правило для всіх проєктів · ≈36 токенів у кожному чаті

- **Без нього:** Багато дорогих агентів працюють разом, і ліміт закінчується за годину.
- **Текст:** `Use the cheapest model that can do the task. Do not run many expensive agents in parallel when one cheaper agent is enough.`
- **Додати:** `/al-lessons add cheap-model-first`
- **Або попросіть агента:** «Збережи правило для всіх проєктів: Use the cheapest model that can do the task. Do not run many expensive agents in parallel when one cheaper agent is enough.» (lesson_save, scope all)

### long-run-progress · правило для всіх проєктів · ≈55 токенів у кожному чаті

- **Без нього:** Довгий прогін не показує хід, і незрозуміло, чи не завис він. Потрібен Alethite 0.12 або новіший.
- **Текст:** `For a run longer than 10 minutes, have the script write its progress as one line N/M or N% to a status file, and pass that file to background_run as status_file together with expected_minutes.`
- **Додати:** `/al-lessons add long-run-progress`
- **Або попросіть агента:** «Збережи правило для всіх проєктів: For a run longer than 10 minutes, have the script write its progress as one line N/M or N% to a status file, and pass that file to background_run as status_file together with expected_minutes.» (lesson_save, scope all)

## Python

### python-utf8-stdout · урок проєкту · ≈89 токенів, коли доречний

- **Без нього:** Скрипт, що друкує кирилицю, емодзі чи інший не-ASCII текст, падає у Windows.
- **Текст:** `Action: Printed non-ASCII text from a Python script on Windows | Symptom: UnicodeEncodeError: 'charmap' codec can't encode character | Cause: Python on Windows writes to a console or a pipe in the ANSI code page | Fix: Set PYTHONUTF8=1 or call sys.stdout.reconfigure(encoding='utf-8') at the start of the script`
- **Додати:** `/al-lessons add python-utf8-stdout`
- **Або попросіть агента:** «Збережи урок для цього проєкту: Action: Printed non-ASCII text from a Python script on Windows | Symptom: UnicodeEncodeError: 'charmap' codec can't encode character | Cause: Python on Windows writes to a console or a pipe in the ANSI code page | Fix: Set PYTHONUTF8=1 or call sys.stdout.reconfigure(encoding='utf-8') at the start of the script» (lesson_save)

### raw-windows-paths · урок проєкту · ≈84 токени, коли доречний

- **Без нього:** Шлях Windows у коді Python перетворюється на інший шлях або на синтаксичну помилку.
- **Текст:** `Action: Wrote a Windows path in a normal Python string literal | Symptom: SyntaxWarning: invalid escape sequence, or a path with a tab or a newline in it | Cause: Backslash sequences like \t, \n and \U are escapes in a normal string | Fix: Use a raw string (r'C:\dir\file') or forward slashes`
- **Додати:** `/al-lessons add raw-windows-paths`
- **Або попросіть агента:** «Збережи урок для цього проєкту: Action: Wrote a Windows path in a normal Python string literal | Symptom: SyntaxWarning: invalid escape sequence, or a path with a tab or a newline in it | Cause: Backslash sequences like \t, \n and \U are escapes in a normal string | Fix: Use a raw string (r'C:\dir\file') or forward slashes» (lesson_save)

### dry-run-exact-args · урок проєкту · ≈84 токени, коли доречний

- **Без нього:** Пробний прогін виглядав безпечно, а справжній зробив інше.
- **Текст:** `Action: Checked a command with --dry-run, then ran it for real with other arguments | Symptom: The real run did something the dry run never showed | Cause: The arguments changed between the two runs | Fix: Run the real command with exactly the arguments of the dry run, only without --dry-run`
- **Додати:** `/al-lessons add dry-run-exact-args`
- **Або попросіть агента:** «Збережи урок для цього проєкту: Action: Checked a command with --dry-run, then ran it for real with other arguments | Symptom: The real run did something the dry run never showed | Cause: The arguments changed between the two runs | Fix: Run the real command with exactly the arguments of the dry run, only without --dry-run» (lesson_save)

## Rust

### rust-target-cleanup · урок проєкту · ≈113 токенів, коли доречний

- **Без нього:** Теки збірки Rust-проєктів займають гігабайти й забивають диск.
- **Текст:** `Action: Built and tested Rust projects with cargo for days | Symptom: The target folders took gigabytes and the disk filled up | Cause: cargo never cleans target by itself, and every worktree has its own | Fix: After cargo work run a script that deletes target/*/incremental and any target untouched for 14 days. Take only a target with cargo's CACHEDIR.TAG beside a Cargo.toml, dry run first`
- **Додати:** `/al-lessons add rust-target-cleanup`
- **Або попросіть агента:** «Збережи урок для цього проєкту: Action: Built and tested Rust projects with cargo for days | Symptom: The target folders took gigabytes and the disk filled up | Cause: cargo never cleans target by itself, and every worktree has its own | Fix: After cargo work run a script that deletes target/*/incremental and any target untouched for 14 days. Take only a target with cargo's CACHEDIR.TAG beside a Cargo.toml, dry run first» (lesson_save)

## Машинне навчання і числа

### float-sum-order · урок проєкту · ≈100 токенів, коли доречний

- **Без нього:** Тест падає на останніх цифрах дробового числа і виглядає як справжня помилка.
- **Текст:** `Action: Compared two runs of the same computation for an exact match | Symptom: The totals differed in the last digits | Cause: Floating point addition is not associative: another order (parallel reduction, another batch size) changes the result | Fix: Compare floats with a tolerance, or sum in a fixed order (math.fsum) where exact repeats matter`
- **Додати:** `/al-lessons add float-sum-order`
- **Або попросіть агента:** «Збережи урок для цього проєкту: Action: Compared two runs of the same computation for an exact match | Symptom: The totals differed in the last digits | Cause: Floating point addition is not associative: another order (parallel reduction, another batch size) changes the result | Fix: Compare floats with a tolerance, or sum in a fixed order (math.fsum) where exact repeats matter» (lesson_save)

### benchmark-real-size · урок проєкту · ≈89 токенів, коли доречний

- **Без нього:** Пришвидшення, заміряне на маленькому зразку, зникає на справжніх даних.
- **Текст:** `Action: Measured speed or memory on a small sample | Symptom: On the real data the code was many times slower or ran out of memory | Cause: Small inputs fit in the caches and hide steps that grow faster than the data | Fix: Benchmark on data of the real size, or the largest expected, before reporting a speedup`
- **Додати:** `/al-lessons add benchmark-real-size`
- **Або попросіть агента:** «Збережи урок для цього проєкту: Action: Measured speed or memory on a small sample | Symptom: On the real data the code was many times slower or ran out of memory | Cause: Small inputs fit in the caches and hide steps that grow faster than the data | Fix: Benchmark on data of the real size, or the largest expected, before reporting a speedup» (lesson_save)

## Windows

### heredoc-backslashes · урок проєкту · ≈85 токенів, коли доречний

- **Без нього:** Шляхи у файлі, записаному з оболонки, втрачають зворотні слеші.
- **Текст:** `Action: Wrote a file with Windows paths through a bash heredoc | Symptom: Backslashes in the paths were lost or changed in the written file | Cause: An unquoted heredoc delimiter lets the shell treat backslashes as escapes | Fix: Quote the delimiter (<<'EOF') or write the file with the Write tool`
- **Додати:** `/al-lessons add heredoc-backslashes`
- **Або попросіть агента:** «Збережи урок для цього проєкту: Action: Wrote a file with Windows paths through a bash heredoc | Symptom: Backslashes in the paths were lost or changed in the written file | Cause: An unquoted heredoc delimiter lets the shell treat backslashes as escapes | Fix: Quote the delimiter (<<'EOF') or write the file with the Write tool» (lesson_save)

### heredoc-too-long · урок проєкту · ≈103 токени, коли доречний

- **Без нього:** Команда з великим файлом усередині падає у Windows з помилкою про задовгий рядок.
- **Текст:** `Action: Passed a large file body to a command through a heredoc or one long argument | Symptom: The command failed with: Argument list too long, or: The command line is too long | Cause: Windows limits one command line to about 32 thousand characters, and cmd.exe to 8191 | Fix: Write the content to a file with the Write tool and pass the file path instead`
- **Додати:** `/al-lessons add heredoc-too-long`
- **Або попросіть агента:** «Збережи урок для цього проєкту: Action: Passed a large file body to a command through a heredoc or one long argument | Symptom: The command failed with: Argument list too long, or: The command line is too long | Cause: Windows limits one command line to about 32 thousand characters, and cmd.exe to 8191 | Fix: Write the content to a file with the Write tool and pass the file path instead» (lesson_save)

## Git і GitHub

### gh-release-after-ci · урок проєкту · ≈102 токени, коли доречний

- **Без нього:** Реліз виходить без файлів, які CI ще збирав.
- **Текст:** `Action: Created a GitHub release right after pushing its tag | Symptom: The release had no build files: the workflow for the tag had not finished | Cause: gh release create does not wait for the workflow that builds the files | Fix: Wait until the tag's workflow run succeeds (gh run watch), then create or publish the release | Trigger: gh release create`
- **Зупиняє команду, у якій є:** `gh release create`
- **Додати:** `/al-lessons add gh-release-after-ci`
- **Або попросіть агента:** «Збережи урок для цього проєкту: Action: Created a GitHub release right after pushing its tag | Symptom: The release had no build files: the workflow for the tag had not finished | Cause: gh release create does not wait for the workflow that builds the files | Fix: Wait until the tag's workflow run succeeds (gh run watch), then create or publish the release | Trigger: gh release create» (lesson_save)

### worktree-remove-ignored · урок проєкту · ≈108 токенів, коли доречний

- **Без нього:** Локальні файли, яких git не відстежує, зникають разом із робочою копією.
- **Текст:** `Action: Removed a git worktree with git worktree remove | Symptom: Ignored files in it (local settings, notes, a local CLAUDE.md) were deleted with it | Cause: git worktree remove checks only for modified and untracked files, ignored ones go without a question | Fix: Copy the ignored files you still need out of the worktree before removing it | Trigger: git worktree remove`
- **Зупиняє команду, у якій є:** `git worktree remove`
- **Додати:** `/al-lessons add worktree-remove-ignored`
- **Або попросіть агента:** «Збережи урок для цього проєкту: Action: Removed a git worktree with git worktree remove | Symptom: Ignored files in it (local settings, notes, a local CLAUDE.md) were deleted with it | Cause: git worktree remove checks only for modified and untracked files, ignored ones go without a question | Fix: Copy the ignored files you still need out of the worktree before removing it | Trigger: git worktree remove» (lesson_save)

### no-stash-shared-worktree · урок проєкту · ≈106 токенів, коли доречний

- **Без нього:** Незбережена робота іншого чату зникає зі спільної теки.
- **Текст:** `Action: Ran git stash in a working copy that another chat or agent was also editing | Symptom: The other session's uncommitted changes disappeared into the stash | Cause: git stash takes every uncommitted change in the working copy, not only yours | Fix: Do not stash in a shared working copy: commit your own files, or work in a separate worktree | Trigger: git stash`
- **Зупиняє команду, у якій є:** `git stash`
- **Додати:** `/al-lessons add no-stash-shared-worktree`
- **Або попросіть агента:** «Збережи урок для цього проєкту: Action: Ran git stash in a working copy that another chat or agent was also editing | Symptom: The other session's uncommitted changes disappeared into the stash | Cause: git stash takes every uncommitted change in the working copy, not only yours | Fix: Do not stash in a shared working copy: commit your own files, or work in a separate worktree | Trigger: git stash» (lesson_save)
