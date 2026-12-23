[English](CATALOG.md) · **Русский** · [Українська](CATALOG.uk.md)

# Каталог уроков Alethite

Готовые уроки для Claude Code с Alethite. Урок возвращается к агенту только там, где он к месту, и ошибка из одного чата не повторяется в следующем. Возьмите те, которых вам не хватает.

В Claude Code `/al-lessons catalog` показывает этот список и сколько раз каждая проблема была в ваших чатах (считается на вашем компьютере, ничего не отправляется). `/al-lessons catalog why <номер>` показывает где. `/al-lessons add <имя>` добавляет урок и называет его цену.

Есть урок, который сэкономил вам время? `/al-lessons share <pos>` напечатает его готовым для формы. Пришлите его через [форму урока](https://github.com/GladLuter/Alethite/issues/new?template=lesson-suggestion.yml).

## Для всех проектов

### verify-before-report · правило для всех проектов · ≈42 токена в каждом чате

- **Без него:** Агент сообщает число или результат, которые не проверял, и ошибку вы находите потом.
- **Текст:** `Before you report a number, a count or a result, check each one with a cheap command (a count, a search, a test run) and say how you checked it.`
- **Добавить:** `/al-lessons add verify-before-report`
- **Или попросите агента:** «Сохрани правило для всех проектов: Before you report a number, a count or a result, check each one with a cheap command (a count, a search, a test run) and say how you checked it.» (lesson_save, scope all)

### docs-out-of-repo · правило для всех проектов · ≈38 токенов в каждом чате

- **Без него:** Планы и отчёты попадают в коммиты и уходят на GitHub вместе с кодом.
- **Текст:** `Keep plans, reports and design notes out of git: write them to a folder outside the repository unless the owner asks for them in it.`
- **Добавить:** `/al-lessons add docs-out-of-repo`
- **Или попросите агента:** «Сохрани правило для всех проектов: Keep plans, reports and design notes out of git: write them to a folder outside the repository unless the owner asks for them in it.» (lesson_save, scope all)

### lean-subagent-briefs · правило для всех проектов · ≈41 токен в каждом чате

- **Без него:** Субагент стартует с длинным заданием и всеми инструментами, и старт стоит дороже самой задачи.
- **Текст:** `Give a subagent only the tools it needs and a short brief in plain English: names, paths and numbers verbatim, no background it will not use.`
- **Добавить:** `/al-lessons add lean-subagent-briefs`
- **Или попросите агента:** «Сохрани правило для всех проектов: Give a subagent only the tools it needs and a short brief in plain English: names, paths and numbers verbatim, no background it will not use.» (lesson_save, scope all)

### cheap-model-first · правило для всех проектов · ≈36 токенов в каждом чате

- **Без него:** Много дорогих агентов работают разом, и лимит кончается за час.
- **Текст:** `Use the cheapest model that can do the task. Do not run many expensive agents in parallel when one cheaper agent is enough.`
- **Добавить:** `/al-lessons add cheap-model-first`
- **Или попросите агента:** «Сохрани правило для всех проектов: Use the cheapest model that can do the task. Do not run many expensive agents in parallel when one cheaper agent is enough.» (lesson_save, scope all)

### long-run-progress · правило для всех проектов · ≈55 токенов в каждом чате

- **Без него:** Долгий прогон не показывает ход, и непонятно, не завис ли он. Нужен Alethite 0.12 или новее.
- **Текст:** `For a run longer than 10 minutes, have the script write its progress as one line N/M or N% to a status file, and pass that file to background_run as status_file together with expected_minutes.`
- **Добавить:** `/al-lessons add long-run-progress`
- **Или попросите агента:** «Сохрани правило для всех проектов: For a run longer than 10 minutes, have the script write its progress as one line N/M or N% to a status file, and pass that file to background_run as status_file together with expected_minutes.» (lesson_save, scope all)

## Python

### python-utf8-stdout · урок проекта · ≈89 токенов, когда к месту

- **Без него:** Скрипт, который печатает кириллицу, эмодзи или другой не-ASCII текст, падает в Windows.
- **Текст:** `Action: Printed non-ASCII text from a Python script on Windows | Symptom: UnicodeEncodeError: 'charmap' codec can't encode character | Cause: Python on Windows writes to a console or a pipe in the ANSI code page | Fix: Set PYTHONUTF8=1 or call sys.stdout.reconfigure(encoding='utf-8') at the start of the script`
- **Добавить:** `/al-lessons add python-utf8-stdout`
- **Или попросите агента:** «Сохрани урок для этого проекта: Action: Printed non-ASCII text from a Python script on Windows | Symptom: UnicodeEncodeError: 'charmap' codec can't encode character | Cause: Python on Windows writes to a console or a pipe in the ANSI code page | Fix: Set PYTHONUTF8=1 or call sys.stdout.reconfigure(encoding='utf-8') at the start of the script» (lesson_save)

### raw-windows-paths · урок проекта · ≈84 токена, когда к месту

- **Без него:** Путь Windows в коде Python превращается в другой путь или в синтаксическую ошибку.
- **Текст:** `Action: Wrote a Windows path in a normal Python string literal | Symptom: SyntaxWarning: invalid escape sequence, or a path with a tab or a newline in it | Cause: Backslash sequences like \t, \n and \U are escapes in a normal string | Fix: Use a raw string (r'C:\dir\file') or forward slashes`
- **Добавить:** `/al-lessons add raw-windows-paths`
- **Или попросите агента:** «Сохрани урок для этого проекта: Action: Wrote a Windows path in a normal Python string literal | Symptom: SyntaxWarning: invalid escape sequence, or a path with a tab or a newline in it | Cause: Backslash sequences like \t, \n and \U are escapes in a normal string | Fix: Use a raw string (r'C:\dir\file') or forward slashes» (lesson_save)

### dry-run-exact-args · урок проекта · ≈84 токена, когда к месту

- **Без него:** Пробный прогон выглядел безопасно, а настоящий сделал другое.
- **Текст:** `Action: Checked a command with --dry-run, then ran it for real with other arguments | Symptom: The real run did something the dry run never showed | Cause: The arguments changed between the two runs | Fix: Run the real command with exactly the arguments of the dry run, only without --dry-run`
- **Добавить:** `/al-lessons add dry-run-exact-args`
- **Или попросите агента:** «Сохрани урок для этого проекта: Action: Checked a command with --dry-run, then ran it for real with other arguments | Symptom: The real run did something the dry run never showed | Cause: The arguments changed between the two runs | Fix: Run the real command with exactly the arguments of the dry run, only without --dry-run» (lesson_save)

## Rust

### rust-target-cleanup · урок проекта · ≈113 токенов, когда к месту

- **Без него:** Папки сборки Rust-проектов занимают гигабайты и забивают диск.
- **Текст:** `Action: Built and tested Rust projects with cargo for days | Symptom: The target folders took gigabytes and the disk filled up | Cause: cargo never cleans target by itself, and every worktree has its own | Fix: After cargo work run a script that deletes target/*/incremental and any target untouched for 14 days. Take only a target with cargo's CACHEDIR.TAG beside a Cargo.toml, dry run first`
- **Добавить:** `/al-lessons add rust-target-cleanup`
- **Или попросите агента:** «Сохрани урок для этого проекта: Action: Built and tested Rust projects with cargo for days | Symptom: The target folders took gigabytes and the disk filled up | Cause: cargo never cleans target by itself, and every worktree has its own | Fix: After cargo work run a script that deletes target/*/incremental and any target untouched for 14 days. Take only a target with cargo's CACHEDIR.TAG beside a Cargo.toml, dry run first» (lesson_save)

## Машинное обучение и числа

### float-sum-order · урок проекта · ≈100 токенов, когда к месту

- **Без него:** Тест падает на последних цифрах дробного числа и выглядит как настоящая ошибка.
- **Текст:** `Action: Compared two runs of the same computation for an exact match | Symptom: The totals differed in the last digits | Cause: Floating point addition is not associative: another order (parallel reduction, another batch size) changes the result | Fix: Compare floats with a tolerance, or sum in a fixed order (math.fsum) where exact repeats matter`
- **Добавить:** `/al-lessons add float-sum-order`
- **Или попросите агента:** «Сохрани урок для этого проекта: Action: Compared two runs of the same computation for an exact match | Symptom: The totals differed in the last digits | Cause: Floating point addition is not associative: another order (parallel reduction, another batch size) changes the result | Fix: Compare floats with a tolerance, or sum in a fixed order (math.fsum) where exact repeats matter» (lesson_save)

### benchmark-real-size · урок проекта · ≈89 токенов, когда к месту

- **Без него:** Ускорение, замеренное на маленьком образце, пропадает на настоящих данных.
- **Текст:** `Action: Measured speed or memory on a small sample | Symptom: On the real data the code was many times slower or ran out of memory | Cause: Small inputs fit in the caches and hide steps that grow faster than the data | Fix: Benchmark on data of the real size, or the largest expected, before reporting a speedup`
- **Добавить:** `/al-lessons add benchmark-real-size`
- **Или попросите агента:** «Сохрани урок для этого проекта: Action: Measured speed or memory on a small sample | Symptom: On the real data the code was many times slower or ran out of memory | Cause: Small inputs fit in the caches and hide steps that grow faster than the data | Fix: Benchmark on data of the real size, or the largest expected, before reporting a speedup» (lesson_save)

## Windows

### heredoc-backslashes · урок проекта · ≈85 токенов, когда к месту

- **Без него:** Пути в файле, записанном из оболочки, теряют обратные слеши.
- **Текст:** `Action: Wrote a file with Windows paths through a bash heredoc | Symptom: Backslashes in the paths were lost or changed in the written file | Cause: An unquoted heredoc delimiter lets the shell treat backslashes as escapes | Fix: Quote the delimiter (<<'EOF') or write the file with the Write tool`
- **Добавить:** `/al-lessons add heredoc-backslashes`
- **Или попросите агента:** «Сохрани урок для этого проекта: Action: Wrote a file with Windows paths through a bash heredoc | Symptom: Backslashes in the paths were lost or changed in the written file | Cause: An unquoted heredoc delimiter lets the shell treat backslashes as escapes | Fix: Quote the delimiter (<<'EOF') or write the file with the Write tool» (lesson_save)

### heredoc-too-long · урок проекта · ≈103 токена, когда к месту

- **Без него:** Команда с большим файлом внутри падает в Windows с ошибкой о слишком длинной строке.
- **Текст:** `Action: Passed a large file body to a command through a heredoc or one long argument | Symptom: The command failed with: Argument list too long, or: The command line is too long | Cause: Windows limits one command line to about 32 thousand characters, and cmd.exe to 8191 | Fix: Write the content to a file with the Write tool and pass the file path instead`
- **Добавить:** `/al-lessons add heredoc-too-long`
- **Или попросите агента:** «Сохрани урок для этого проекта: Action: Passed a large file body to a command through a heredoc or one long argument | Symptom: The command failed with: Argument list too long, or: The command line is too long | Cause: Windows limits one command line to about 32 thousand characters, and cmd.exe to 8191 | Fix: Write the content to a file with the Write tool and pass the file path instead» (lesson_save)

## Git и GitHub

### gh-release-after-ci · урок проекта · ≈102 токена, когда к месту

- **Без него:** Релиз выходит без файлов, которые CI ещё собирал.
- **Текст:** `Action: Created a GitHub release right after pushing its tag | Symptom: The release had no build files: the workflow for the tag had not finished | Cause: gh release create does not wait for the workflow that builds the files | Fix: Wait until the tag's workflow run succeeds (gh run watch), then create or publish the release | Trigger: gh release create`
- **Останавливает команду, в которой есть:** `gh release create`
- **Добавить:** `/al-lessons add gh-release-after-ci`
- **Или попросите агента:** «Сохрани урок для этого проекта: Action: Created a GitHub release right after pushing its tag | Symptom: The release had no build files: the workflow for the tag had not finished | Cause: gh release create does not wait for the workflow that builds the files | Fix: Wait until the tag's workflow run succeeds (gh run watch), then create or publish the release | Trigger: gh release create» (lesson_save)

### worktree-remove-ignored · урок проекта · ≈108 токенов, когда к месту

- **Без него:** Локальные файлы, которые git не отслеживает, пропадают вместе с рабочей копией.
- **Текст:** `Action: Removed a git worktree with git worktree remove | Symptom: Ignored files in it (local settings, notes, a local CLAUDE.md) were deleted with it | Cause: git worktree remove checks only for modified and untracked files, ignored ones go without a question | Fix: Copy the ignored files you still need out of the worktree before removing it | Trigger: git worktree remove`
- **Останавливает команду, в которой есть:** `git worktree remove`
- **Добавить:** `/al-lessons add worktree-remove-ignored`
- **Или попросите агента:** «Сохрани урок для этого проекта: Action: Removed a git worktree with git worktree remove | Symptom: Ignored files in it (local settings, notes, a local CLAUDE.md) were deleted with it | Cause: git worktree remove checks only for modified and untracked files, ignored ones go without a question | Fix: Copy the ignored files you still need out of the worktree before removing it | Trigger: git worktree remove» (lesson_save)

### no-stash-shared-worktree · урок проекта · ≈106 токенов, когда к месту

- **Без него:** Несохранённая работа другого чата пропадает из общей папки.
- **Текст:** `Action: Ran git stash in a working copy that another chat or agent was also editing | Symptom: The other session's uncommitted changes disappeared into the stash | Cause: git stash takes every uncommitted change in the working copy, not only yours | Fix: Do not stash in a shared working copy: commit your own files, or work in a separate worktree | Trigger: git stash`
- **Останавливает команду, в которой есть:** `git stash`
- **Добавить:** `/al-lessons add no-stash-shared-worktree`
- **Или попросите агента:** «Сохрани урок для этого проекта: Action: Ran git stash in a working copy that another chat or agent was also editing | Symptom: The other session's uncommitted changes disappeared into the stash | Cause: git stash takes every uncommitted change in the working copy, not only yours | Fix: Do not stash in a shared working copy: commit your own files, or work in a separate worktree | Trigger: git stash» (lesson_save)
