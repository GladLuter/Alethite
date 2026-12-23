**English** · [Русский](CATALOG.ru.md) · [Українська](CATALOG.uk.md)

# Alethite lessons catalog

Ready lessons for Claude Code with Alethite. A lesson comes back to the agent only where it fits, so a mistake from one chat does not repeat in the next. Pick the ones you miss.

In Claude Code, `/al-lessons catalog` shows this list with how often each problem came up in your own chats (counted on your computer, nothing is sent). `/al-lessons catalog why <number>` shows where. `/al-lessons add <name>` adds a lesson and tells its price.

Have a lesson that saved you time? `/al-lessons share <pos>` prints it ready for the form. Send it with the [lesson form](https://github.com/GladLuter/Alethite/issues/new?template=lesson-suggestion.yml).

## For all projects

### verify-before-report · rule for all projects · ≈42 tokens in every chat

- **Without it:** The agent reports a count or a result it never checked, and you find the mistake later.
- **Text:** `Before you report a number, a count or a result, check each one with a cheap command (a count, a search, a test run) and say how you checked it.`
- **Add:** `/al-lessons add verify-before-report`
- **Or ask your agent:** "Save a rule for all projects: Before you report a number, a count or a result, check each one with a cheap command (a count, a search, a test run) and say how you checked it." (lesson_save, scope all)

### docs-out-of-repo · rule for all projects · ≈38 tokens in every chat

- **Without it:** Plans and reports get committed and pushed next to the code.
- **Text:** `Keep plans, reports and design notes out of git: write them to a folder outside the repository unless the owner asks for them in it.`
- **Add:** `/al-lessons add docs-out-of-repo`
- **Or ask your agent:** "Save a rule for all projects: Keep plans, reports and design notes out of git: write them to a folder outside the repository unless the owner asks for them in it." (lesson_save, scope all)

### lean-subagent-briefs · rule for all projects · ≈41 tokens in every chat

- **Without it:** Subagents start with a long brief and every tool, and the start costs more than the task.
- **Text:** `Give a subagent only the tools it needs and a short brief in plain English: names, paths and numbers verbatim, no background it will not use.`
- **Add:** `/al-lessons add lean-subagent-briefs`
- **Or ask your agent:** "Save a rule for all projects: Give a subagent only the tools it needs and a short brief in plain English: names, paths and numbers verbatim, no background it will not use." (lesson_save, scope all)

### cheap-model-first · rule for all projects · ≈36 tokens in every chat

- **Without it:** Many expensive agents run at once and the usage limit is gone in an hour.
- **Text:** `Use the cheapest model that can do the task. Do not run many expensive agents in parallel when one cheaper agent is enough.`
- **Add:** `/al-lessons add cheap-model-first`
- **Or ask your agent:** "Save a rule for all projects: Use the cheapest model that can do the task. Do not run many expensive agents in parallel when one cheaper agent is enough." (lesson_save, scope all)

### long-run-progress · rule for all projects · ≈55 tokens in every chat

- **Without it:** A long run shows no progress, and you cannot tell whether it is stuck. Needs Alethite 0.12 or newer.
- **Text:** `For a run longer than 10 minutes, have the script write its progress as one line N/M or N% to a status file, and pass that file to background_run as status_file together with expected_minutes.`
- **Add:** `/al-lessons add long-run-progress`
- **Or ask your agent:** "Save a rule for all projects: For a run longer than 10 minutes, have the script write its progress as one line N/M or N% to a status file, and pass that file to background_run as status_file together with expected_minutes." (lesson_save, scope all)

## Python

### python-utf8-stdout · project lesson · ≈89 tokens when it fits

- **Without it:** A script that prints Cyrillic, emoji or other non-ASCII text crashes on Windows.
- **Text:** `Action: Printed non-ASCII text from a Python script on Windows | Symptom: UnicodeEncodeError: 'charmap' codec can't encode character | Cause: Python on Windows writes to a console or a pipe in the ANSI code page | Fix: Set PYTHONUTF8=1 or call sys.stdout.reconfigure(encoding='utf-8') at the start of the script`
- **Add:** `/al-lessons add python-utf8-stdout`
- **Or ask your agent:** "Save a lesson for this project: Action: Printed non-ASCII text from a Python script on Windows | Symptom: UnicodeEncodeError: 'charmap' codec can't encode character | Cause: Python on Windows writes to a console or a pipe in the ANSI code page | Fix: Set PYTHONUTF8=1 or call sys.stdout.reconfigure(encoding='utf-8') at the start of the script" (lesson_save)

### raw-windows-paths · project lesson · ≈84 tokens when it fits

- **Without it:** A Windows path in Python code turns into a different path or a syntax error.
- **Text:** `Action: Wrote a Windows path in a normal Python string literal | Symptom: SyntaxWarning: invalid escape sequence, or a path with a tab or a newline in it | Cause: Backslash sequences like \t, \n and \U are escapes in a normal string | Fix: Use a raw string (r'C:\dir\file') or forward slashes`
- **Add:** `/al-lessons add raw-windows-paths`
- **Or ask your agent:** "Save a lesson for this project: Action: Wrote a Windows path in a normal Python string literal | Symptom: SyntaxWarning: invalid escape sequence, or a path with a tab or a newline in it | Cause: Backslash sequences like \t, \n and \U are escapes in a normal string | Fix: Use a raw string (r'C:\dir\file') or forward slashes" (lesson_save)

### dry-run-exact-args · project lesson · ≈84 tokens when it fits

- **Without it:** The dry run looked safe, and the real run did something else.
- **Text:** `Action: Checked a command with --dry-run, then ran it for real with other arguments | Symptom: The real run did something the dry run never showed | Cause: The arguments changed between the two runs | Fix: Run the real command with exactly the arguments of the dry run, only without --dry-run`
- **Add:** `/al-lessons add dry-run-exact-args`
- **Or ask your agent:** "Save a lesson for this project: Action: Checked a command with --dry-run, then ran it for real with other arguments | Symptom: The real run did something the dry run never showed | Cause: The arguments changed between the two runs | Fix: Run the real command with exactly the arguments of the dry run, only without --dry-run" (lesson_save)

## Rust

### rust-target-cleanup · project lesson · ≈113 tokens when it fits

- **Without it:** The build folders of Rust projects take gigabytes and fill the disk.
- **Text:** `Action: Built and tested Rust projects with cargo for days | Symptom: The target folders took gigabytes and the disk filled up | Cause: cargo never cleans target by itself, and every worktree has its own | Fix: After cargo work run a script that deletes target/*/incremental and any target untouched for 14 days. Take only a target with cargo's CACHEDIR.TAG beside a Cargo.toml, dry run first`
- **Add:** `/al-lessons add rust-target-cleanup`
- **Or ask your agent:** "Save a lesson for this project: Action: Built and tested Rust projects with cargo for days | Symptom: The target folders took gigabytes and the disk filled up | Cause: cargo never cleans target by itself, and every worktree has its own | Fix: After cargo work run a script that deletes target/*/incremental and any target untouched for 14 days. Take only a target with cargo's CACHEDIR.TAG beside a Cargo.toml, dry run first" (lesson_save)

## Machine learning and numbers

### float-sum-order · project lesson · ≈100 tokens when it fits

- **Without it:** A test fails on the last digits of a float and looks like a real bug.
- **Text:** `Action: Compared two runs of the same computation for an exact match | Symptom: The totals differed in the last digits | Cause: Floating point addition is not associative: another order (parallel reduction, another batch size) changes the result | Fix: Compare floats with a tolerance, or sum in a fixed order (math.fsum) where exact repeats matter`
- **Add:** `/al-lessons add float-sum-order`
- **Or ask your agent:** "Save a lesson for this project: Action: Compared two runs of the same computation for an exact match | Symptom: The totals differed in the last digits | Cause: Floating point addition is not associative: another order (parallel reduction, another batch size) changes the result | Fix: Compare floats with a tolerance, or sum in a fixed order (math.fsum) where exact repeats matter" (lesson_save)

### benchmark-real-size · project lesson · ≈89 tokens when it fits

- **Without it:** A speedup measured on a small sample disappears on the real data.
- **Text:** `Action: Measured speed or memory on a small sample | Symptom: On the real data the code was many times slower or ran out of memory | Cause: Small inputs fit in the caches and hide steps that grow faster than the data | Fix: Benchmark on data of the real size, or the largest expected, before reporting a speedup`
- **Add:** `/al-lessons add benchmark-real-size`
- **Or ask your agent:** "Save a lesson for this project: Action: Measured speed or memory on a small sample | Symptom: On the real data the code was many times slower or ran out of memory | Cause: Small inputs fit in the caches and hide steps that grow faster than the data | Fix: Benchmark on data of the real size, or the largest expected, before reporting a speedup" (lesson_save)

## Windows

### heredoc-backslashes · project lesson · ≈85 tokens when it fits

- **Without it:** Paths in a file written from the shell lose their backslashes.
- **Text:** `Action: Wrote a file with Windows paths through a bash heredoc | Symptom: Backslashes in the paths were lost or changed in the written file | Cause: An unquoted heredoc delimiter lets the shell treat backslashes as escapes | Fix: Quote the delimiter (<<'EOF') or write the file with the Write tool`
- **Add:** `/al-lessons add heredoc-backslashes`
- **Or ask your agent:** "Save a lesson for this project: Action: Wrote a file with Windows paths through a bash heredoc | Symptom: Backslashes in the paths were lost or changed in the written file | Cause: An unquoted heredoc delimiter lets the shell treat backslashes as escapes | Fix: Quote the delimiter (<<'EOF') or write the file with the Write tool" (lesson_save)

### heredoc-too-long · project lesson · ≈103 tokens when it fits

- **Without it:** A command with a big file inside it fails on Windows with a too-long error.
- **Text:** `Action: Passed a large file body to a command through a heredoc or one long argument | Symptom: The command failed with: Argument list too long, or: The command line is too long | Cause: Windows limits one command line to about 32 thousand characters, and cmd.exe to 8191 | Fix: Write the content to a file with the Write tool and pass the file path instead`
- **Add:** `/al-lessons add heredoc-too-long`
- **Or ask your agent:** "Save a lesson for this project: Action: Passed a large file body to a command through a heredoc or one long argument | Symptom: The command failed with: Argument list too long, or: The command line is too long | Cause: Windows limits one command line to about 32 thousand characters, and cmd.exe to 8191 | Fix: Write the content to a file with the Write tool and pass the file path instead" (lesson_save)

## Git and GitHub

### gh-release-after-ci · project lesson · ≈102 tokens when it fits

- **Without it:** A release goes out without the files that CI was still building.
- **Text:** `Action: Created a GitHub release right after pushing its tag | Symptom: The release had no build files: the workflow for the tag had not finished | Cause: gh release create does not wait for the workflow that builds the files | Fix: Wait until the tag's workflow run succeeds (gh run watch), then create or publish the release | Trigger: gh release create`
- **Stops a command that holds:** `gh release create`
- **Add:** `/al-lessons add gh-release-after-ci`
- **Or ask your agent:** "Save a lesson for this project: Action: Created a GitHub release right after pushing its tag | Symptom: The release had no build files: the workflow for the tag had not finished | Cause: gh release create does not wait for the workflow that builds the files | Fix: Wait until the tag's workflow run succeeds (gh run watch), then create or publish the release | Trigger: gh release create" (lesson_save)

### worktree-remove-ignored · project lesson · ≈108 tokens when it fits

- **Without it:** Local files that git ignores vanish together with the worktree.
- **Text:** `Action: Removed a git worktree with git worktree remove | Symptom: Ignored files in it (local settings, notes, a local CLAUDE.md) were deleted with it | Cause: git worktree remove checks only for modified and untracked files, ignored ones go without a question | Fix: Copy the ignored files you still need out of the worktree before removing it | Trigger: git worktree remove`
- **Stops a command that holds:** `git worktree remove`
- **Add:** `/al-lessons add worktree-remove-ignored`
- **Or ask your agent:** "Save a lesson for this project: Action: Removed a git worktree with git worktree remove | Symptom: Ignored files in it (local settings, notes, a local CLAUDE.md) were deleted with it | Cause: git worktree remove checks only for modified and untracked files, ignored ones go without a question | Fix: Copy the ignored files you still need out of the worktree before removing it | Trigger: git worktree remove" (lesson_save)

### no-stash-shared-worktree · project lesson · ≈106 tokens when it fits

- **Without it:** Another chat's unsaved work disappears from the folder you share.
- **Text:** `Action: Ran git stash in a working copy that another chat or agent was also editing | Symptom: The other session's uncommitted changes disappeared into the stash | Cause: git stash takes every uncommitted change in the working copy, not only yours | Fix: Do not stash in a shared working copy: commit your own files, or work in a separate worktree | Trigger: git stash`
- **Stops a command that holds:** `git stash`
- **Add:** `/al-lessons add no-stash-shared-worktree`
- **Or ask your agent:** "Save a lesson for this project: Action: Ran git stash in a working copy that another chat or agent was also editing | Symptom: The other session's uncommitted changes disappeared into the stash | Cause: git stash takes every uncommitted change in the working copy, not only yours | Fix: Do not stash in a shared working copy: commit your own files, or work in a separate worktree | Trigger: git stash" (lesson_save)
