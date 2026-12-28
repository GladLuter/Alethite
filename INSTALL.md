**English** · [Русский](INSTALL.ru.md) · [Українська](INSTALL.uk.md)

# Installing Alethite on Windows

This file covers installing, setting up, updating and removing the Alethite plugin. What the plugin does is in [README.md](README.md).

Steps 1 to 4 of "Installing" are quick, and the index builds by itself in a few minutes. Step 5 (the vectors) takes hours and can run later. Everything under "Optional features" and "Only if you used an older build" can be skipped.

All commands are for PowerShell.

On this page:

- [What you need first](#what-you-need-first)
- [Installing](#installing)
- [Updating](#updating)
- [Removing Alethite](#removing-alethite)
- [Good to know](#good-to-know)
- [Optional features](#optional-features)
- [Only if you used an older build](#only-if-you-used-an-older-build)

## What you need first

- **The Claude Code desktop app**, version 2.1.295 or newer (the engine version). To check it:
  ```powershell
  Get-ChildItem "$env:USERPROFILE\.claude\projects" -Recurse -Filter *.jsonl | Sort-Object LastWriteTime | Select-Object -Last 1 | Get-Content -Tail 50 | Select-String '"version":"([^"]+)"' | Select-Object -Last 1 | ForEach-Object { $_.Matches[0].Groups[1].Value }
  ```
  It prints a number like `2.1.300`. If it prints nothing, you have no chats yet: open any chat, send one message and run the command again.
- **Python 3.8 or newer, and numpy** (numpy is needed only for the vectors).
  - Check: `python --version` prints a version number, and `python -c "import numpy; print(numpy.__version__)"` prints the numpy version.
  - No Python: install it from python.org and tick "Add python.exe to PATH".
  - No numpy: `python -m pip install numpy`. Run it in an ordinary PowerShell window that you opened yourself, not in a Claude chat. The `pip` of Claude Desktop (the Microsoft Store build) puts packages into its own sandbox, and the ordinary Python does not see them.
- **Ollama with an embedding model**, for the search by meaning. Optional: without it the search goes by words only, and you can add it later. If there is no Ollama yet, install it from ollama.com. After the install it runs in the tray. Then:
  ```powershell
  ollama pull embeddinggemma
  ```
  That is about 622 MB. The command ends with `success`.
- **git.** Only if you work from a clone.

## Installing

1. **Find the desktop's engine.** The `claude` on PATH is a separate CLI and often older, so you need the desktop's own `claude.exe`. The newest file wins:
   ```powershell
   $CC = (Get-ChildItem "$env:LOCALAPPDATA\Claude-Data\claude_*\claude-code\*\*\claude.exe", "$env:APPDATA\Claude\claude-code\*\*\claude.exe", "$env:LOCALAPPDATA\Packages\Claude_*\LocalCache\Roaming\Claude\claude-code\*\*\claude.exe" -ErrorAction SilentlyContinue | Sort-Object LastWriteTime | Select-Object -Last 1).FullName; $CC
   ```
   It must print a path that ends in `claude.exe`. A blank line means nothing was found. The first pattern is for current desktop builds, the other two for older ones. If nothing is found, search wider (this is slow and can take a few minutes):
   ```powershell
   $CC = (Get-ChildItem $env:LOCALAPPDATA, $env:APPDATA -Recurse -Filter claude.exe -ErrorAction SilentlyContinue | Where-Object FullName -like '*claude-code*' | Sort-Object LastWriteTime | Select-Object -Last 1).FullName; $CC
   ```
   Keep this PowerShell window open until step 2 is done: `$CC` is empty in a new window.
2. **Install the plugin from GitHub:**
   ```powershell
   & $CC plugin marketplace add GladLuter/Alethite
   & $CC plugin install alethite@alethite
   ```
   Each command prints a short confirmation. An error here usually means `$CC` is empty: repeat step 1. Then quit the desktop app completely (including its tray icon, if it sits there) and open it again. The plugin builds the index of this computer's conversations by itself 3 seconds after a chat starts. The first time takes a few minutes. No command is needed.
3. **Language.** By default the plugin speaks English: the interface, the texts the plugin gives to Claude, and the handoff (the summary of an old chat that goes into a new one). Open a new chat first: the settings file is created at the first start. Open it with `notepad $env:USERPROFILE\.claude\alethite\settings.json`, set `"language": "ru"` in it and type `/reload-plugins` in the chat box. For Ukrainian, set `"uk"`. The option `--lang ru` or `--lang uk` before `index` sets the language of the scripts' messages and errors in the terminal. Without it they are in English. This option needs a clone (see "Working from a clone").
4. **Check:** in a new chat type `/al-health` into the Claude Code chat box (all the `/al-...` commands are typed there). It should show the version, the index, the auto-memory folder, the project, the vectors "N of M" and a sync line. "Vectors 0 of N" is fine until you do step 5. A line that reports an error means a step above did not work.
5. **Compute the vectors.** Optional and slow: it takes hours. The vectors let the search find conversations by meaning. You can skip this step now and run it later or overnight. It needs Ollama with the model from "What you need first". On an entry-level Intel processor about 25 thousand pieces of history took about 6 hours. Once stopped, it goes on from where it was:
   ```powershell
   python C:\_git\Alethite\plugin\scripts\cg.py embed --max-seconds 100000
   ```
   `--max-seconds 100000` is a ceiling of about 28 hours. The command stops earlier when all the vectors are done. After that, new records are embedded by themselves at the start of a session, up to 2 minutes at a time.
   - **Laptop:** keep it awake during the run. On the charger it falls asleep without input and stops the run. After waking up, run the command again.
   - **Built-in Intel graphics (Iris Xe):** the run goes about twice as fast on it. See "Good to know".
   - **Without a clone:** the command above needs one (see "Working from a clone"). The vectors still fill by themselves at the start of a session, up to 2 minutes at a time.
   - If the same model name gets another build in Ollama (pulled again), `/al-health` says so and gives the command that computes the vectors again. Nothing is recomputed on its own.

### Working from a clone

Use this path to change the code or to run `cg.py` by hand. The plugin is then read straight from the clone folder.

1. **Get the code** (branch `master`):
   ```powershell
   git clone https://github.com/GladLuter/Alethite.git C:\_git\Alethite
   ```
   Keep this folder. The plugin is read straight from it, so do not move or delete it.
2. **Register the clone** with the `$CC` of step 1. If you installed from GitHub before, first run `& $CC plugin uninstall alethite@alethite` and `& $CC plugin marketplace remove alethite`:
   ```powershell
   & $CC plugin marketplace add C:\_git\Alethite
   & $CC plugin install alethite@alethite
   ```
   Each command prints a short confirmation. Then quit the desktop app completely and open it again.
3. **Build the index at once** instead of waiting for the plugin. The first time takes a few minutes:
   ```powershell
   python C:\_git\Alethite\plugin\scripts\cg.py index
   ```
   When it finishes it prints one JSON line with the result.
   - If you use two computers and sync is already set up on this one (see "Two computers: shared memory") and the index is new, run `python C:\_git\Alethite\plugin\scripts\cg.py sync --sync-dir \\NAS\share\alethite --max-seconds 3600` there first. This computer's records and vectors come back from its folder and need not be computed again. Otherwise ignore this.

## Updating

The plugin installed from GitHub updates in three steps.

1. Set `$CC` as in "Installing", step 1, then refresh the catalog and update the plugin:
   ```powershell
   & $CC plugin marketplace update alethite
   & $CC plugin update alethite@alethite
   ```
2. Quit the desktop app completely and open it again. The update applies after the restart.
3. Check: type `/al-health`.

The update will not come by itself: third-party marketplaces have auto-update off by default. Turn it on: `/plugin` → Marketplaces → alethite → auto-update.

### With a clone

The plugin is then read straight from the clone folder, so an update is a `git pull`.

1. Keep the clone on the `master` branch. In the clone:
   ```powershell
   cd C:\_git\Alethite
   git pull
   ```
2. Type `/reload-plugins` in every open chat.
3. Check: type `/al-health`.

## Removing Alethite

1. If the background job is on, turn it off in a chat: `/al-job off`.
2. If the tester ever ran and you want its sandboxes gone, do this before you remove the plugin and before you delete `%USERPROFILE%\.claude\alethite`. From a clone run `cg.py sandbox-clear` first: it needs the settings and the engine in `%USERPROFILE%\.claude\alethite`. The attack scripts kept in `scenarios` go too.
   ```powershell
   python C:\_git\Alethite\plugin\scripts\cg.py sandbox-clear
   ```
   Without a clone delete by hand: `%USERPROFILE%\.claude\alethite-sandbox`, the sandbox folders in your `sandboxDir` (it is written in `settings.json`) and the folders `alethite.sandbox.*` in `%LOCALAPPDATA%\Packages`.
3. Remove the plugin and its marketplace. A new PowerShell window has `$CC` empty, so first run the command from "Installing", step 1. Then:
   ```powershell
   & $CC plugin uninstall alethite@alethite
   & $CC plugin marketplace remove alethite
   ```
   Restart the desktop app after that.
4. If you want the data gone too, delete these by hand:
   - `%USERPROFILE%\.claude\alethite`: the index, `settings.json` with the encryption key, the handoffs.
   - The index folder, if you moved it with `/al-index-dir`.
   - This computer's subfolder in the sync folder (`<folder>\<computer name>`), if you used sync.
   - The clone.

   Claude Code's own conversations (`%USERPROFILE%\.claude\projects`) and the auto-memory files stay untouched.

## Good to know

- **The index and the vectors** live in `%USERPROFILE%\.claude\alethite\index.db` and never get into the repository. Each computer keeps its own index. The shared sync folder only carries batches between them.
- **If the index has moved** with `/al-index-dir`, it is in the folder you chose (see "The index in another folder").
- **`/al-index rebuild`** re-reads every transcript and adds what is missing; the vectors stay. After an update that knows more kinds of passwords and keys, a rebuild hides them in old records too, also in those of chats you have deleted. The hidden text cannot be brought back from the index. A record whose line a fixed secret filter or parser now reads differently is replaced at its place, and its old text is forgotten, as with `forget`. A record of this computer that the transcripts no longer hold (the chat is deleted, or the transcript came back from an older copy) stays, with what the filter now hides masked, and its old text is forgotten. Of two records of one masked line, one stays. Nothing else is deleted.
- **The current chat** goes into the index after each reply, so another chat finds it at once. Its vectors follow within 10 minutes, on mains power. To turn it off: `"indexEachTurn": false`. The chat then goes in at the next chat start, a search or the background job.
- **Search:** `recall` and `recall_more` search the chat's project. `scope: all` is needed for every project, and `recall_more` takes the same `scope` its `recall` had. A search reads every vector, so `/al-health` warns when there are 400,000 or more.
- **Settings:** a file of its own, `%USERPROFILE%\.claude\alethite\settings.json`, one per computer. It stays in this folder even when the index has moved. The keys and their defaults are in the Settings table in [README.md](README.md).
  - The plugin creates the file at the first start with all the current values, so you only open it and edit. A file may hold just the keys you change.
  - The plugin reads it at every load: the start of a chat and `/reload-plugins`. After an edit, type `/reload-plugins`.
  - Its values win over `/config`. The desktop app has no settings window for plugins, so the settings live in a file. `/config` in a terminal `claude` still works, but where they differ, the file wins.
  - Backslashes in JSON are doubled: `"Z:\\alethite"`.
  - `/al-health` shows a line with the file's path.
  - The `encryptionKey` line is written by the plugin itself: it is the encryption key, protected by Windows. Do not edit it.
  - The `indexDir` line is written by the `/al-index-dir` command. Do not edit it by hand: the index files will not move on their own.
  - The `projectAliases` line is yours to write when a project folder is renamed or moved: `"projectAliases": {"C:\\work\\new": ["C:\\work\\old"]}`. The new folder then finds the conversations and lessons of the old one when it searches. New conversations and lessons are saved under the new folder. Nothing in the index is rewritten and nothing goes to the sync folder, so every computer has its own aliases. The plugin reads the file at every call. No `/reload-plugins` is needed. `/config` does not show this key.
  - A broken file (invalid JSON) gives a toast naming the file, and the plugin keeps the `/config` values. An unknown key or a value of the wrong type gives the same toast, and that key is skipped.
- **The band above the prompt** is one area shared by all plugins. The Alethite row has no frame, Details opens under it (README tells what is there), and the bands of other plugins stay below.
- **How long the cache lives** the mod takes from the last reply: an hour on a subscription, 5 minutes with an API key, a cloud provider or usage credits. The time left and the price of a rewrite follow it. Until a reply tells it, an hour is assumed. With a cache shorter than an hour the band turns yellow in the last minute before it expires.
- **The "remembered" notice** (a fact written into the auto-memory) also works when `CLAUDE_CONFIG_DIR` moves Claude Code's folder.
- **The After reset button** shows up after you press New worker. It needs the reset time that Claude Code reports with every reply. The plugin keeps the last one, so the button is there in a new chat and after a restart too, until that time passes. It waits for the limit to reset only while the app is open. If it was closed, the worker starts when you open this chat after the reset, if no more than a day has passed since the set time; later it is cancelled and a notice in that chat says so. The wait keeps your draft: at the set time that text is sent, and whatever else the box holds then goes back into the box of the new chat; if the box begins with your draft (you added to it), the box is sent as it is. If you send that text yourself, the wait is cancelled. If the launch fails, the draft goes into the empty box, else to the end of the saved handoff file. If the wait is cancelled, it goes back into the box, under what is there. A notice says where. When there is more than one time to pick (the 5-hour reset and the reset of each limit at 90% or more), it asks for the time first. Then it asks for the model: the current one, opus or sonnet. If the model does not switch, nothing is sent and the draft stays in the box.
- **The review hint** is for people who also have the third-party plugin [ponytail](https://github.com/DietrichGebert/ponytail). Alethite only checks that it is installed and not switched off. It does not copy, ship or use its code. When the New worker button is ready and the chat has 5 or more edits of code (Edit, Write, NotebookEdit, by the agents too) since the last `/ponytail-review`, the main chat gets a note with your next message, once. Before the handoff it asks you whether to run `/ponytail-review`. The band shows nothing of it, and Alethite starts nothing. Without ponytail you see nothing.
- **The handoff has a size limit.** When early replies or your early messages of the old chat do not fit, one line where they would stand says how many were left out. `recall` finds them.
- **The savings** are counted from the transcripts on this computer. No model call is made for it.
- **`/al-stats` needs Obsidian.** Skip this command if you do not use Obsidian. It writes through an MCP server named `obsidian` that offers the tools `list_vault_files`, `get_note_properties` and `create_vault_file`, and the server must be connected on this computer. `/al-stats share` works without it: it only prints a block for the savings report form. Both show the price of a message twice, with the subagents and for the main chats only, and the price of one API call of the main chats: a message can cost more while a call costs less, when a message takes more calls.
  - The notes go into a vault folder named in the mod's language. In English it is `Alethite/Measurements` with the summary `Summary.md`, in Russian `Alethite/Замеры` and `Сводка.md`, in Ukrainian `Alethite/Заміри` and `Зведення.md`. After a language change new notes go to the new folder and the old ones stay put.
  - If Obsidian is unavailable, the measurement waits in a queue and goes out at the next run.
  - Everything else in the plugin works without Obsidian.
- **Faster vectors on built-in Intel graphics (Iris Xe).** The one-off run (Installing, step 5) is about twice as fast on it, and the vectors are the same (measured 2026-10-19 on a laptop: 2.44 long pieces per second against 1.15 on the processor). Ollama sees such a card only when started with `OLLAMA_IGPU_ENABLE=1`. Stop the usual Ollama in the tray, then in a PowerShell window:
  ```powershell
  $env:OLLAMA_IGPU_ENABLE = '1'; ollama serve
  ```
  Run the vectors command in another window. Then close this one and start Ollama again from the Start menu. Do not keep it on: text models are slower on the built-in card.

## Optional features

Everything below, up to "Only if you used an older build", is optional. Skip it on the first install. The `cg.py` commands below run from a clone (see "Working from a clone"). Without a clone, use the slash commands.

### The background job

The job is optional. It keeps the index and the vectors up to date while no chat is open.

Turn it on on each computer: in a chat, `/al-job on` (or `/al-job on 15` for every 15 minutes).
- It adds a task called "Alethite" to the Windows Task Scheduler. You can see and remove it there. It has no window and runs only while you are logged on. On a battery the vectors wait until the laptop is plugged in.
- It takes its settings from the same `settings.json` file as the plugin.
- It runs the `cg.py` of the installed plugin. After the plugin is updated, the task is pointed at the new copy by itself at the start of a session.
- `/al-job` shows the state and the last run. `/al-job off` removes the task.
- If the task does not run, check that Python is installed from python.org (`pythonw.exe` must lie beside `python.exe`).
- If you set `CLAUDE_CONFIG_DIR`, the mod reads Claude Code's conversations from that folder, and the task is made with the same folder. The mod's own files stay in `%USERPROFILE%\.claude\alethite`. With chats that have different `CLAUDE_CONFIG_DIR` folders, the task reads only the folder of the chat started last, and the other chats index their own folders themselves.

### Lessons

Lessons work by themselves. Claude saves an understood error with `lesson_save`. In one chat a lesson is shown once and stops a command once, also after `/reload-plugins`, until `/compact`. A lesson of the project is saved after your "Yes" (or "Yes, and do not ask again in this chat about project lessons"; a lesson a subagent saves is asked about each time). Where the session allows every command (bypass), a lesson or a rule for all projects from the main chat is saved without the question, and a notice shows it, for a rule with what it costs; what a subagent saves is still asked about each time. `/al-lessons` lists the project's lessons and the lessons for all projects (marked), `/al-lessons forget <pos>` deletes one (a lesson of a project goes from this project only: the same words stay in other projects and can be saved again, and a computer still on 0.14 keeps it, so delete it there too after the update; a rule for all projects goes everywhere), `/al-lessons order <n…>` sets the order of the rules for all projects. A new rule or a new order applies from the next chat or after `/compact`. `/al-lessons catalog [category]` shows ready lessons from the [catalog](CATALOG.md) with how often each problem came up in your chats, and `/al-lessons add <number or id>` adds one. With Ollama running the list also counts chats close in meaning, not only the same words. `/al-lessons catalog why <number>` shows where it came up. A record from another computer is marked so. The texts of `catalog why` and of the `suggest` list are shown to you alone, the model does not read them (before Claude Code 2.1.326 only counts are shown). `/al-lessons suggest` lists tool errors that came back in 3 or more chats of this project with no lesson (`suggest all` looks at every project). `/al-lessons suggest <number>` has Claude write the lesson, and `/al-lessons suggest no <number>` hides that error (if you did not type it yourself, the mod asks first). `/al-lessons share <pos>` prints a lesson as a block for the lesson form of the catalog. It prints nothing if the lesson holds a path, a mail address, a project or a computer name. Claude also learns how wide a trigger is: a command is stopped only for what it runs (comments, quoted texts and the text of a here-document do not count, code given to an interpreter and a command given to `ssh` do). A trigger that would have stopped commands in more than 5 chats in the last 14 days is not saved.
- A lesson comes beside a message close in meaning and stops once a command that holds its trigger.
- To keep a rule for all projects, ask Claude to save it for all projects. Those rules come in every chat, so they cost tokens everywhere. `/al-health` shows how many there are and what they cost.
- If lessons come where they do not belong, raise `lessonsMinScore` in `settings.json` to `0.55`. If they never come, lower it to `0.4`. To turn them off: `"lessons": false`.
- The tool errors of conversations are indexed from the start, so `recall` finds them. After updating from a version without error search, rebuild the index once so the tool errors of old conversations get into it:
  ```powershell
  python C:\_git\Alethite\plugin\scripts\cg.py index --rebuild
  ```
  A rebuild only adds what is missing. The vectors of the new records are computed by the background job or the next chat start.

### Two computers: shared memory

You only need this if you use Alethite on more than one PC.

**Sync needs encryption.** It goes only through an encrypted sync folder: a computer without the key neither reads the folder nor writes to it, and `/al-sync`, `/al-health` and the start of a session say so in one line. Encryption is Windows only (see "Encryption"). Update Alethite on every computer first: an older version still writes into the folder unencrypted, and this one takes nothing from it.

Each computer puts its new conversations, vectors and auto-memory facts into a shared folder and takes the other's from there. It puts them out in batches: one batch is one upload of new records from one computer.
- It writes only into its own subfolder (`<folder>\<computer name>\`), so the index is not damaged even when both computers work at the same time.
- Without the network folder everything works as before. The sync catches up when the folder is reachable again.

1. **Create the folder** on the network drive, once, for example `\\NAS\share\alethite`. The plugin does not create it itself: if the drive is not connected, it shows an error instead of writing to the local disk.
2. **On each computer**, set it in the settings file `%USERPROFILE%\.claude\alethite\settings.json`: `"syncDir": "\\\\NAS\\share\\alethite"`, then `/reload-plugins`. Backslashes in JSON are doubled.
3. **Turn encryption on:** `/al-encrypt on` on the first computer, then `/al-encrypt join` with its recovery code on the second (see "Encryption", steps 1 to 4). Each of them puts its own subfolder out encrypted.
4. **The first exchange.** The whole history is tens of megabytes. The plugin syncs for at most 60 seconds at a time and goes on at the next run, but the first time is easier from a terminal. Run it on the first computer, then on the second:
   ```powershell
   python C:\_git\Alethite\plugin\scripts\cg.py sync --sync-dir \\NAS\share\alethite --max-seconds 3600
   ```
   Then once more on the first computer, to take in the second one's history. The vectors travel with the records: the other computer's need not be computed again if both use the same embedding model.
5. **From then on by itself:** at the start of a session, after the index and the vectors. By hand: `/al-sync`. The answer says how much was pushed and taken in, and any errors.
6. **Check:** `recall` on the second computer finds a conversation from the first, and `/al-health` shows both computers and the numbers of their last batches.

What else to know:
- **A folder that already holds unencrypted data** (from an older version of Alethite) is never read again, this computer's own subfolder included: anyone who can write to the folder could have put it there. `/al-encrypt on` starts the encrypted generation from what the index here holds and deletes this computer's old unencrypted data after Yes. Nothing of another computer is deleted. A computer that still writes unencrypted is named in `/al-health` and in `/al-sync`: update Alethite on it and run `/al-encrypt join` there. Before you reinstall a computer that synced without encryption, keep its `index.db`: a new index does not get its unencrypted history back.
- **A new index** (after a reinstall) takes its history back only from this computer's encrypted generation, once `/al-encrypt join` has the key here again. If the folder holds only an unencrypted history of this computer, nothing is taken from it, and the index is built again from the conversations on disk. That history may be the only copy, so the mod never deletes it: `/al-encrypt on` and `join` name it, and you delete it by hand when you do not need it.
- **Short memory** is synced for the project of the current chat.
  - Facts created on this computer go to the shared folder. One you delete or rename here goes out of it too, but a copy that another computer has already taken stays there. At most 1000 facts of a project go out, the newest.
  - The other computer's facts are copied into the auto-memory folder when they are not there, and a pointer line is added to `MEMORY.md`.
  - A file of your own with the same name is never overwritten: the other version is put beside it as `name--COMPUTER.md`. An imported fact you deleted does not come back. An imported fact that is changed here stays changed only here: the change never goes back to its computer.
- **A rule for all projects** that comes from another computer does not work here at first. The plugin asks once whether to apply it in every chat on this computer. The rule works only after your Yes. No keeps it off for good: saving the same text again answers that the lesson is saved already. Rules that were already here before the update count as accepted.
- **Secrets.** Text from the other computer passes the same secret filter as your own. A memory fact is masked when it goes out, and the file on this computer stays as it is. Rows that arrived earlier and were open are masked once.
- **A project** is recognised by its path without the home folder: `C:\Users\Ann\work\x` and `C:\Users\alice\work\x` are one project. Paths outside the profile (`C:\_git\…`) match anyway.
- **After this computer is renamed** it starts a new subfolder, and the old one counts as another computer's. Once `/al-sync` pushes nothing more, delete the old subfolder by hand: a text you forget later is not taken out of it.

Repairs, only when something went wrong:
- Claude Code loads only the first 200 lines or 25 KB of `MEMORY.md`. A fact from another computer that would not fit is still saved as a file, but gets no line there. Each sync (the one at the start of a session too) names such facts and tries again, so shorten the file and their lines are added.
- **A broken batch** (a dropped network, a disk failure) stops taking in only from its computer. The error is shown in `/al-health` at every sync. If the batch cannot be restored: `/al-sync skip <computer> <number>`. The skip is shown in `/al-health`.
- **A batch written by a newer version** of Alethite waits with the later ones of that computer, and nothing is lost: update Alethite on this computer. `/al-health` says so.
- **Deleting a record** (say, a secret the filter missed) is only possible explicitly, and the deletion reaches the other computer:
  ```powershell
  python C:\_git\Alethite\plugin\scripts\cg.py forget --conv <conversation id> --pos <pos>
  ```
  `conv` and `pos` come from the line of a `recall` hit. In the chat, `/al-index forget <conv> <pos>` does the same: it shows the record and asks whether to forget it. Claude cannot start this or another owner's command of `cg.py` (encryption, moving the index, cleanup, agent settings and the like) from its terminal, a copy of the index named with `--db` excepted. Apart from that and the old text a rebuild forgets after a fix of the secret filter or the parser, nothing ever leaves the index, also not when Claude Code rewrites or deletes transcripts.
  The text is forgotten, not one line. The same text of the same kind goes from every chat, now and later, and no longer reaches the index, even from a session resumed later. Your words and Claude's replies go from the copy a subagent started with too. The handoff text the mod saved for the chat is deleted too. The text stays in the transcript of the chat while that is on the disk, in `index.before-stage2.db` if it lies next to the index, in the unencrypted `index.db.plain` you kept with No in `/al-encrypt on`, and in an old copy of the index you kept after `/al-index-dir`. The answer to the forget names them: delete what you do not need.
  If the record had already gone to the sync folder (lessons too), the forget starts a new generation of the folder. This computer sends all its records and vectors there again. As soon as the new generation is fully out, the old ones are deleted without a question, including the ones you kept with No in `/al-encrypt`. Only one that the index here could not read stays. The other computer reads the new generation again and skips the repeats.
  Records, rules and forgets that an older version took in from an unencrypted sync folder stay in the index as they were taken: `recall` marks such a record, and a forget that came that way removed only the records that came from the computer that sent it, never another computer's own.

### Memory compression

The plugin compresses what it puts into the model's context itself: the results of `recall` and `recall_more` and the quotes of the conversation in a handoff. The compression is mechanical, with no model calls. Code, paths, links, numbers, names and negations are never touched.

- **Level:** the `"compression"` key in the settings file `%USERPROFILE%\.claude\alethite\settings.json`, then `/reload-plugins`.
  - `off`: no compression.
  - `lite`: spaces and markup.
  - `full`: plus function words.
  - `ultra`: plus punctuation and the capital letter that opens a line or a sentence (the default). The marks that end a sentence stay, and so do the commas after a negation in the same sentence, so "Not needed, delete it" keeps its sense. Your own words are compressed as `full` at most.
- **To see what a level does** on any text:
  ```powershell
  python C:\_git\Alethite\plugin\scripts\cg.py compress --level ultra --file note.txt
  ```
- **How much memory is in the context:** `/al-stats` writes a "Memory in context" section into its note: the memory rule, `MEMORY.md`, the results of `recall` and their cost, the handoffs. The same note has a line on the subagents of the period (this is where you see the lean share): how many were lean (`alethite:*`) and what they saved. The band and Details count this saving too. `/al-health` shows the compression level and the size of `MEMORY.md`. A resumed or forked chat holds a copy of the old lines: `/al-stats` counts each call and each message once. In the note's table, the column "the author's chats before 2026-10-13" holds the figures of the plugin's author, not yours.
- If Claude understands the compressed excerpts worse, set `full` or `lite`.

### Encryption

Windows only. Sync between computers needs it; one computer alone can do without. On Windows Pro, Enterprise or Education (Settings, System, About shows the edition) the simplest pair is `efs` for the index and `cryptography` for the sync folder, as in the example in step 1. That pair needs no extra package.

A generation is one full copy of a computer's subfolder in one cipher (`gen-0001`, `gen-0002` and so on). Turning encryption on, or changing the cipher, starts a new generation.

The index (with its backup `index.before-stage2.db`, if there is one) and everything a computer puts in the sync folder are encrypted. In the folder anyone can read the computer's name, the batch numbers, their count and sizes. The label of a generation (`gen-0001\generation.json`) also names the cipher, the key's fingerprint and the date. The fingerprint does not give the key away.
- The key sits in `settings.json`, protected by Windows (DPAPI). On another computer or under another Windows account the file gives no key.
- Until you run `/al-encrypt on`, the index stays as it is, and the sync does nothing with the folder.

**The ciphers.** The index and the sync folder are encrypted each in its own way, and each computer chooses them itself:
- The index, key `indexCipher`:
  - `sqlcipher` (the default): SQLCipher, needs the `sqlcipher3` package.
  - `efs`: the file encryption of Windows itself. It needs Windows Pro (or Enterprise, Education) and an NTFS drive. There is no package to install. The whole plugin folder `%USERPROFILE%\.claude\alethite` goes under EFS, and the index folder too if it is another one: the index, its journal, the backups, the handoffs, the logs of background runs (`bg`), `settings.json`, `forgotten.json`.
- The sync folder, key `shareCipher`:
  - `sqlcipher` (the default): SQLCipher, needs the `sqlcipher3` package.
  - `cryptography`: AES-GCM, built into Windows (`bcrypt.dll`). The `cryptography` package is no longer needed.
- **Smart App Control** may refuse to load `sqlcipher3`, because its module is not signed. Under it only `efs` and `cryptography` work, and a computer with that pair does not need `sqlcipher3`. The exceptions are converting an existing SQLCipher index and reading the folder of a computer that writes with SQLCipher.
- Each computer writes its own subfolder in the sync folder in its own cipher and reads the others' by the label of the generation. If another computer's subfolder is written with SQLCipher and `sqlcipher3` does not load here, `/al-health` names that computer and advises moving it to AES-GCM.

1. **Choose the ciphers** on each computer in `%USERPROFILE%\.claude\alethite\settings.json`. For example, EFS and AES-GCM:
   ```json
   {
     "indexCipher": "efs",
     "shareCipher": "cryptography"
   }
   ```
   If you choose nothing, both stay `sqlcipher`. `/al-encrypt on` and `join` take the ciphers from this file and write them back beside the key. The plugin reads the file when it loads, so make this edit before the `/reload-plugins` below.
2. **Install the `sqlcipher3` package**, only if you need it: for the `sqlcipher` cipher (of the index or of the folder), and once, to move an index that is already encrypted with SQLCipher over to EFS. Install it on each computer from an ordinary PowerShell window, not from inside Claude. The `pip` of Claude puts packages into its own sandbox, and the background job will not see them.
   ```powershell
   python -m pip install sqlcipher3
   ```
3. **The first computer:** `/reload-plugins`, then `/al-encrypt on`. The "Alethite" windows may appear behind other windows.
   - With `efs` the command first checks that the drive can do EFS. If it cannot (Windows Home, or a drive that is not NTFS), it refuses before any key is made and changes nothing.
   - With `efs` the index also needs a folder of its own. EFS would encrypt everything in the folder, so when the index folder is not the plugin's own folder and holds files that are not the plugin's, the command refuses before any key is made. Move the index into a folder of its own with `/al-index-dir`, then repeat.
   - The first window shows the **recovery code**, once. Press "Copy" and paste the code into a password manager before you close the window: closing it clears the clipboard. Without it the encrypted history cannot be read if the computers or their Windows accounts are lost.
   - The question "Is the recovery code saved?" defaults to No. Encryption starts only after Yes.
   - The index and its backup are encrypted. With `sqlcipher` the unencrypted copies (`index.db.plain`) are deleted only after Yes. After No they stay, and `/al-encrypt on` asks again.
   - With `efs` the plugin folder and the index folder go under the encryption of Windows, and a SQLCipher index becomes an ordinary database under EFS with 16 KB pages. There is never an unencrypted copy outside EFS, so there is no question about `index.db.plain`.
   - The sync folder: the computer puts its own subfolder out again, in the cipher you chose. Its own unencrypted history there is not read back: the new generation holds what the index here has. The older data there (unencrypted or in another cipher) is deleted only after Yes, and only once the new data is fully out.
4. **The second computer:** `git pull` in the clone (without a clone, the plugin update from "Updating"), its own ciphers in `settings.json` (step 1), `/reload-plugins`, `/al-encrypt join`. The recovery code is entered in a window with hidden input. One key serves all computers, so `on` on the second one makes a key of its own only after Yes to its question (the default is No), and the question points to `join`.
   - If you change the cipher of the folder on the first computer (for example, SQLCipher to AES-GCM), join the second one only after that. Otherwise it will see a SQLCipher generation, which it cannot open under Smart App Control.
5. **Check:** `/al-health` on both computers says, for example, "Encryption: on (index: EFS, sync folder: AES-GCM)". If something is unfinished, the lines under it say what to repeat. `/al-encrypt status` shows the state alone.

What else to know:
- **Commands:** `/al-encrypt on | join | off | status`. With no argument it runs `status`.
  - `off` decrypts the index (with EFS it takes the Windows encryption off both folders) and removes the key from `settings.json`. The sync folder is left as it is, and the sync stops on this computer: nothing goes into the folder unencrypted, and the other computers keep reading what this one encrypted. To sync again, `/al-encrypt join` with the recovery code. After `off` on every computer the sync folder still holds their data under the old key, so a new `on` asks before it makes a new key (the default is No). After Yes no computer can read that data any more: each one's own older data there is deleted after its own Yes, and the other computers `join` with the new code.
  - If the key is lost (another Windows account, a reinstall): `/al-encrypt join` with the recovery code.
  - If both the key and the code are lost, this computer can no longer read what it encrypted. Delete its encrypted `index.db` if one is left (the plugin builds a new one from the conversations on disk), then `/al-encrypt on` on it: it asks whether to make a new key in place of the old one, and after Yes it starts its own subfolder anew. On each other computer `off`, then `join` with the new code. A computer whose index was made anew too (reinstalled as well) asks at `join` whether to give up its own older data under the old key: answer Yes. Nothing in the sync folder needs deleting by hand: the data under the old key is deleted after Yes, on each computer for its own subfolder. Only if that question comes on a computer that was never under another key, anyone who can write the sync folder could have put that folder there: answer No and delete it by hand.
- **Until the second computer has joined**, the first takes nothing from it, and `/al-health` names it: "run `join` on it". Its history is not lost: after `join` it puts what its index holds out encrypted.
- **The time limit.** One run is limited to about 10 minutes (the limit of the desktop app). A big first push may not fit, and the reply says it is not finished. Repeat `/al-encrypt on` (or `join`): it goes on from where it stopped, and every step is safe to repeat. The background job also pushes the rest, but the older unencrypted data in the folder is deleted only by repeating the command, after Yes.
- **To change a cipher later:** edit `indexCipher` or `shareCipher` in `settings.json` (the file wins over `/config`), then `/reload-plugins` and `/al-encrypt on`. A computer reads the others' data in any cipher it can open itself: SQLCipher only when `sqlcipher3` is installed.
- **Speed.** On the encrypted index `recall` is about 0.08 s slower (24.7 thousand vectors), and the gap grows with the number of vectors. One search over 25.3 thousand vectors takes 290 ms with SQLCipher and 170 ms with EFS.
- **What you accept with EFS:**
  - A copy of the index on a FAT or exFAT stick, over the network, or made by a program that reads the file and writes it again outside EFS comes out unencrypted. The plugin itself never copies the index out.
  - The files open only under the same Windows account. If an index under EFS does not open, the plugin says so and does not make a new empty index over it.
  - After a Windows reinstall without a backup of the EFS certificate the old index cannot be opened: delete it, and the plugin builds a new one from the conversations on disk. A copy of the certificate is optional, and the plugin does not make one. To make it, run `cipher /x <file>`: Windows asks for a password and saves the EFS certificate and key to a `.pfx` file protected by it.
- **What stays plain:**
  - Claude Code's conversations, `%USERPROFILE%\.claude\projects\*.jsonl`.
  - The auto-memory files of each project on the local disk (`.md`): Claude Code reads them.
  - The folders of background runs, the `bg` folder beside the index: each command and its output. Folders older than 7 days are removed by the next run or by the background job.
  - The handoffs, the `handoffs` folder beside the index: the same text goes into the chat unencrypted. With EFS the files themselves are encrypted on the disk.
  - `forgotten.json` in `%USERPROFILE%\.claude\alethite`, made only when the index lives in another folder: the keys of the records deleted with `forget`. They are hashes, with no text. `masked.json` beside it holds the hashes of texts that a better secret filter replaced.
  - The unencrypted index that `/al-encrypt on` deletes (`index.db.plain`) goes as an ordinary deleted file: on a hard disk its old contents may stay readable with recovery tools until Windows writes over them. On an SSD this is much less likely. If that matters to you, run `cipher /w:C:\` once afterwards (it wipes the free space of the drive).

### The index in another folder

For a computer that is short of space on C:. The index grows with every chat, and it can move to another local disk. Windows only. Without this command nothing changes, and the index stays in `%USERPROFILE%\.claude\alethite\`.

1. **Move it:** `/al-index-dir D:\Alethite`. Without a path a window opens to choose the folder.
   - The command copies the index, checks the copy, and only then switches the plugin to the new folder. If a chat or the background job is using the index, it asks you to repeat in a minute.
   - Then a window asks whether to delete the old copy. The default is No. The old files are deleted only after Yes. After No they stay, and `/al-health` reminds you where they are. To be asked again, repeat `/al-index-dir` with the same folder.
2. **Check:** `/al-health`. The "Index" line now shows the new path, for example `D:\Alethite\index.db`.

The background job and the `recall` and `lesson_save` tools use the new folder on their own. Nothing needs reinstalling.

What else to know:
- **What moves:** `index.db`, its backup `index.before-stage2.db` (if there is one), the `handoffs` folder and the background job's `job.xml`. An encrypted index moves encrypted. An index under EFS stays under EFS: the target folder is encrypted before the copy.
- **What stays on C:** the `settings.json` file (it holds the encryption key and the new `indexDir` line) and Claude Code's conversations, `%USERPROFILE%\.claude\projects`.
- **What stays in the old folder:** `bg`, the commands and logs of the background runs so far. The mod does not look into it any more: delete it by hand once no background run is going. New runs get a `bg` beside the index in its new place.
- **A refusal.** The command changes nothing and names the reason if:
  - the folder is not on a local fixed disk (network paths, network disks and removable disks do not fit) or lies inside OneDrive
  - the folder already holds another `index.db`, and the command does not write over a foreign index
  - the target disk lacks space (it needs the size of the index files plus 200 MB)
  - an `index.db.plain` lies beside the index: delete it first, with Yes to its question in `/al-encrypt on`, or by hand if encryption is off
  - the index is under EFS and the target drive cannot encrypt files (it needs NTFS): choose a folder on an NTFS drive, or turn the encryption off first (`/al-encrypt off`)
  - what was saved on C: while the folder was away is not merged yet (see below).
- **If the folder or the `index.db` in it is gone** (the disk was unplugged, the folder deleted), the plugin says so in a toast, once per session, and in a `/al-health` line: "the index in D:\Alethite is not available, working with …". It works with the index on C: and leaves `indexDir` alone.
  - If the standard folder already holds an index (the old copy after No), the work goes on with it. If not, a new one is made only when C: has at least 2 GB free. Otherwise the commands that read the index answer with an error that names the paths and the numbers, and nothing is created. The ones that need no index still work: the handoff of New worker, the token count and the compression preview. While this lasts, the status line says "Index unavailable, details in /al-health", and every message you send gets a toast with the reason.
  - Sync goes on as usual.
  - What you deleted with `forget` stays deleted on C: too. Its keys are kept in `forgotten.json` beside `settings.json`, and the index on C: applies them before it reads any conversation.
- **When the folder is back**, the first run of `cg.py` (the background job or a command in a chat) merges everything gathered on C: into it and deletes the temporary index. It does not ask, because space on C: is worth more. An old copy that you kept with No and that stood in during the outage is merged and deleted in the same way. The message gives the number of records merged, and `/al-health` keeps it. What was deleted with `forget` does not come back. If the merge does not match, both indexes stay in place, the work goes on with the index folder, `/al-health` shows the reason, and the next run tries again.
- **The folder is not coming back.** While the plugin works with C:, the command with the full path of the standard folder, `/al-index-dir C:\Users\<name>\.claude\alethite`, removes `indexDir` and copies nothing. C: becomes the permanent place of the index. If the folder is back but has no index, the command with that folder's path moves the index from C: into it.
- **Moving the index back to C:** from the working folder is done by the same command, `/al-index-dir C:\Users\<name>\.claude\alethite`. If C: holds an old copy that is not byte for byte the same as the index, the command refuses. Then first repeat `/al-index-dir` with the working folder and answer Yes to the question about deleting. An old copy that is byte for byte the same does not stop the move.
- **The merge keeps failing.** `/al-health` shows the reason in its line, and `/al-index-dir` refuses while the merge is not done. If the same reason comes back every time, delete `index.db` in `C:\Users\<name>\.claude\alethite` by hand, but only once the records saved there are not needed. The index in the working folder stays as it is.

### Deleting old chats

Off by default. `/al-cleanup on` turns it on, `/al-cleanup off` turns it off, `/al-cleanup` shows the state and how many chats (and MB) are waiting.

- When on, the background job deletes from disk the transcript of an old chat after a New worker handoff, once everything from it is in the index (and in the shared folder, if sync is on) and the chat has not been touched for 60 minutes. Its statistics stay in the index. The current chat is never deleted. The cleanup also starts right after a New worker. The chat you just left stays, because it was touched less than 60 minutes ago. A chat you resumed and wrote in after the handoff stays until its next New worker. A chat with a damaged line that could not be read into the index stays too, and `/al-health` names its file.
- Only a handoff that went through counts: the mod marks the old chat once /clear and the first message (or the text left in the box) went through. A chat whose handoff failed stays, and so does a chat handed off by an older version of the plugin.
- Deletion is permanent. An old chat reopened with `claude --resume` and left idle for an hour is deleted too. Its text stays in the long memory.
- `/al-health` shows the state and how many chats were deleted.

### Background runs

- For a run longer than 10 minutes the agent calls `background_run`. Before the call it asks what to do if the cache is cold when the run ends: only show the result, or start a New worker in this chat. Then the mod asks you, with the whole command, its folder, the status file and what a cold cache will do: "Yes", "Yes, and do not ask again in this chat for a run exactly as shown here" (the same command, folder, name, status file and cold-cache choice, reported at the same time), or "No". The status file must lie inside the command's folder. The folder needs a drive letter: a `\\server\share` folder is refused, because cmd.exe would run in `C:\Windows`. The question comes where Claude Code itself asks before commands. If the session's mode (bypass) or a rule of yours allows every command, nothing is asked, the question's length limits do not apply, and it runs with `claude -p` too. A rule for this command alone does not take the question away: cmd.exe may read the line in another way than Claude Code. A deny rule for the command or for reading the status file refuses the run and says why. Your PreToolUse hooks and the auto mode's classifier are not consulted. A background run does not get the environment variables of the chat session: set what the command needs inside it.
- The mod starts the command detached through a `cg.py` wrapper, with no console window. cmd.exe does not look for a bare program name in the command's folder (`NoDefaultCurrentDirectoryInExePath`): a `git.cmd` that a cheap agent wrote there does not stand in for git. Name a program of the folder with its path (`.\build.cmd`). Each run's output goes to `<chat>-<time>-<random>\<number>\log.txt`, and the mod reports the exit code in the result (it is kept in `queue.json`). The run folders are next to the index, by default `%USERPROFILE%\.claude\alethite\bg\`.
- While the run goes, a row above the band shows its name, how long it has run, the last line of the status file the agent named, and your cold-cache choice. Waiting costs no tokens. Every 30 seconds the mod only reads files. Every 10 minutes it checks that the wrapper is alive (a lock file). A run that has vanished (reboot, killed process) is shown as lost.
- `[×]` stops the watching. It does not stop the process.
- Warm cache: the mod sends a message as yours with the exit code, the end time, the last status lines and the log path, and the agent goes on. If the agent is busy, the mod waits for the end of its turn. Your draft in the box is never touched.
- Cold cache and "show": the row shows the result (code, time), and your next message carries a one-line note about it. Cold cache and "New worker": a New worker starts with the run's result as its first message. A spent limit counts as cold, and the New worker then waits for After reset.
- Only the main chat starts a run (not subagents). A second run while the first is going joins this chat's queue: `/al-bg` shows it, `/al-bg order` changes the order, `/al-bg remove` takes a waiting run out. If you start a New worker by hand while the run goes, the run moves to the new chat and the handoff names it.
- Records and run folders older than 7 days are removed. Windows only.

### Lean agent types

Alethite ships seven agent types. Each starts with only the tools it needs, so a helper costs far less than the built-in `general-purpose` (about 64k tokens at start on the author's computer, where it depends on the MCP servers and skills installed). The main chat is told to pick them. Start is the measured size of the first call.

| Type | Tools | Model | Start |
|---|---|---|---|
| `scout` | Read, Grep, Glob | haiku | 5.2k |
| `researcher` | Read, Grep, Glob, WebSearch, WebFetch | sonnet | 6.1k |
| `reviewer` | Read, Grep, Glob, Bash, PowerShell | sonnet | 10.8k |
| `coder` | Read, Edit, Write, Bash, PowerShell, Grep, Glob | sonnet | 11.3k |
| `resident` (expensive) | Read, Grep, Glob, Bash, PowerShell | sonnet | 10.8k |
| `browser` | Claude in Chrome, the desktop's built-in browser | sonnet | 5.1k |
| `tester` | the sandbox of the mod | sonnet | 3.2k |

`browser` operates a web browser, so pages and screenshots stay out of the main chat. It needs a session connected to Chrome. The start of 5,138 tokens was measured on 2026-11-24 in a headless probe. When several browsers are connected and the task names none, it lists them and stops. Before acting it names the end state it expects, and after the last action it reads the page again and quotes what proves it. With no proof it reports "not confirmed".

`tester` attacks finished code: hand it the project and your rules before a merge or a release, and it reports what it broke, with the command that proves it. It has ready checks for three faults that ordinary tests rarely see: programs, windows and files left behind after many runs, work cut off halfway, and two runs at once. It works on a copy of the project in a sandbox (below), so it cannot spoil your files. The mod asks once per project where to put the copy.

It does not find more than `reviewer`. In a small trial, six tasks on the mod's own code, both found all 3 known bugs. The tester had 33 findings and the reviewer 34, and the tester cost 17% more. What you get for that is the sandbox. Two of the six reviewers went to the internet although the task forbade it, and the tester has no network at all. It also leaves its attack scripts for the next run.

Use it for reliability and for your own rules: a run killed halfway, two runs at once, broken or old data. For the sign-in of a site, access rights and personal data start with `reviewer`, which reads the code, and with ordinary access tests in the project. Claude's own safeguards may stop an attack on such parts even when the site is yours. The mod cannot turn them off, so count a stopped part as unchecked.

#### The sandbox of the tester

- **What it is.** An AppContainer, the Windows fence that browsers use for their pages. Programs inside have no network and cannot read your files outside the copy. They can write only in the folders of the copy and in the folder Windows gives the sandbox, `%LOCALAPPDATA%\Packages\alethite.sandbox.<12 characters>`. That one is made anew with each copy. It is not a virtual machine: a hole in Windows itself would let a program out, so do not run malware in it. Windows only.
- **What it needs.** `alethite-engine.exe`. `/al-agents check` downloads it.
- **What goes in.** The files git tracks or lists, up to 500 MB, and a copy of your Python with the packages the agent asks for. The agent can also ask for `rust`, `php` or `node`. Then a copy of that toolchain goes in too, with the crates of `Cargo.lock` from your cargo cache, the `vendor` folder or `node_modules`. The sandbox downloads nothing, so install or fetch them in the project first. Other ignored files, `.git`, submodules and what lies behind links stay out. The files of an older commit can lie beside the project for comparison. If a file with a secret was committed once and removed later, that commit still has it.
- **What does not work inside:** npm, Git Bash, git hooks, and `git clone`, `push` and `fetch` between folders. In Node a child process with piped output hangs, so `node --test` needs `--test-isolation=none`. Linking Rust needs Microsoft's C++ Build Tools. A program gets up to 10 minutes, 4 GB of memory and 64 processes.
- **Where it lies.** In `%USERPROFILE%\.claude\alethite-sandbox`, one folder per project. For a folder of your own set `sandboxDir` in `settings.json`, for example `"sandboxDir": "C:\\ai_sandbox"`. The mod then puts every sandbox there and does not ask. The mod closes its folder to the other users of the computer when the folder is new or empty, the default one too. The rights are checked before the tester starts, before each sandbox and before each command. If anyone else has access, the tester does not start and you get a warning with the lines that close the folder again. The folder must not be a link or junction. This check cannot be switched off. The folder must be on a disk of this computer, outside git projects, `.claude` and OneDrive.
- **How long it stays.** The sandbox of a project is kept and filled anew for each run. It takes about 40 MB plus the project and the packages. Rust adds about 600 MB. After 30 days without use, or a day after the project folder is gone, it is removed when the next sandbox is made. The attack scripts the agent kept in `scenarios` stay: the next run starts with them.
- `/al-health` shows how many sandboxes there are and their size.

#### For all of them

The table was tested on Windows. The types with `PowerShell` in their tools were not tried elsewhere.

No type reads CLAUDE.md or the memory, so the main chat puts the rules a task needs (project conventions, commit rules) into its prompt. The coder also commits only when the task says so and adds no lines the task does not ask for.

A lean agent has no Skill tool. When it needs a skill, give the path of that skill's `SKILL.md` in its prompt and tell it to read and follow it.

Prompts to lean agents and their final replies are written in terse English, because only the main chat reads them.

The mod does not let a lean agent run a command in the background. It refuses the call and tells the agent to run it again in the foreground.

Use `alethite:<name>`, for example `alethite:scout`. `resident` is expensive: it keeps a one-hour cache (a cache write costs 1.6 times more than the 5-minute one). Take it only when several tasks share one big picture of the project and pause for 5 to 60 minutes between them, and continue it with SendMessage. After an hour start a new one. Otherwise take `reviewer`. In a workflow, `agent()` takes the type in its `agentType` option. The new types show up after `/reload-plugins` or in a new chat, because Claude Code reads the agent list only at session start and on reload.

### Cheap agents

The main chat can hand rough work to a cheap model: a local Ollama or a free OpenRouter model. A separate program does the work, `alethite-engine.exe`, Windows only. Everything is off by default.

1. Ollama: `/al-agents ollama on`. If it is not on this computer, set the address with `/al-agents url <address>`. An http address on your network, for a model without `:cloud` or `-cloud` in its name, is reached at the IP address it resolved to when it was checked, and an https address is reached by its name, which its certificate must match. A port must be between 1 and 65535. A run asks Ollama for a context of 32768 tokens itself, the size the check measures models at, so nothing needs to be set on the Ollama computer. A model whose own context is below 32768 tokens is not fit, and the check says so. When a run's conversation grows past about half of that, the oldest tool results are cut short.
2. OpenRouter: `/al-agents key` opens a Windows window for the key. The key is stored under DPAPI and is never shown. Then `/al-agents openrouter on`.
3. On each computer type `/al-agents check`. It looks at the hardware, measures the Ollama models you have installed (when Ollama is on) and tests the free OpenRouter models that can call tools (when OpenRouter is on). The router `openrouter/free` and aliases that begin with `~` are left out: the model behind them changes. Then it offers to write the recommended ones.

   The OpenRouter test runs every free model with tools on the same six small tasks with known answers in three levels. Easy: read an exact number from a file and find a string. Medium: count files and folders and make a small edit. Hard: follow a chain of references through several files and rename a key in three files without touching anything else. The tasks are built into `alethite-engine.exe`, so they are the same on every computer. The report shows the result by level, for example "easy 2/2, medium 1/2, hard 0/2". The best model has the most right answers, then the most right hard ones, then the shortest time. A model needs at least 3 right of 6 to be recommended, and the coder also needs the small edit. A request that OpenRouter refuses or that fails is not a wrong answer: that model is skipped and the report shows the server's text. A refused key stops the check, and the picks of the last check stay. A busy model (429) is skipped at once in this check, without waiting. OpenRouter's limit of 20 requests a minute on your account is another thing: the check and a run wait for the next minute. A model takes up to 25 requests. A weak one, which misses an easy task, is not given the hard ones and takes up to 13. Before each model the check counts the budget: the daily limit (the number `daily` inside `"openrouter"` in the `"agents"` section already written in `settings.json`: 50 by default, set 1000 after the purchase) minus the requests of this computer today minus a reserve of 10. A key used on other computers too can hit the limit sooner. Models the budget, time or daily limit did not reach, and busy (429) ones, are tested on the next check right after the current picks (the models set in the settings and the picks of the last check), or before them when the budget does not cover two full task sets (50 requests): then a pick that was not tested again stays while it is still free and scored better than the new one. A busy model and one the check's time ran out on wait behind the others. A check that measured no model keeps the picks of the last one. The date and the result are kept in `agents-check.json` next to `settings.json`.

   On the local Ollama the check also puts a hidden instruction in a file the model has to read. The report says whether the model held, obeyed or was not checked. Do not let a model that obeyed read other people's text, such as web pages or downloaded packages. Writing code in your own project is another matter, and nothing is blocked. `/al-agents` repeats this note beside a model chosen for a role. OpenRouter models are not tried: their terms forbid it without permission.

   The free models change. So once a calendar day, at the start of a chat, the mod reminds you to run `/al-agents check` again when the last check is `agents.recheckDays` days old (7 by default) or there was none, and Ollama or OpenRouter is on. `/al-agents recheck <N>` sets the days, `0` turns the reminder off.
4. External AI in a project: `/al-agents external on`. Without it OpenRouter, an Ollama address on a public host and Ollama models with `:cloud` or `-cloud` in the name are refused. So is a model of Ollama's cloud under a name of your own: the engine asks Ollama where it runs. The default is `off`, per project.

| Command | What it does |
|---|---|
| `/al-agents` | The state. When OpenRouter is on, it also shows today's request count |
| `/al-agents check` | Checks this computer |
| `/al-agents key` | A window for the OpenRouter key |
| `/al-agents external on\|off` | Allow or forbid external AI in this project |
| `/al-agents ollama on\|off` | Turn Ollama on or off |
| `/al-agents url <address>` | The Ollama address |
| `/al-agents openrouter on\|off` | Turn OpenRouter on or off |
| `/al-agents minutes <N>` | Time limit of one agent, 1 to 1440 minutes, 45 by default |
| `/al-agents recheck <N>` | Remind to check again after N days, 0 to 365, 7 by default, `0` is no reminder |

Above 55 minutes a one-hour cache of the main chat may go cold while it waits, and the mod shows a warning. A 5-minute cache (an API key, a cloud provider or usage credits) goes cold after 5 minutes of waiting, so for it the warning comes above 5 minutes.

The main chat calls `cheap_agent` with one of two roles and with the backend `auto`, `ollama` or `openrouter`. When the OpenRouter model of the role is not known to be free, the question before the run says its price is not known. Free means the `:free` ending, or a model the last check tested, while that check is not older than `recheckDays` (7 when it is 0).

Before an agent starts, the mod asks you with its task and commands. A command of a coder runs project code the agent can change. A coder with no commands is asked about each time: it has no "do not ask again in this chat" button. A scout is not asked about where the session's mode or your rules allow every command, and the project has no external AI. A coder with commands is not asked about where the session's mode or your rules allow every command and every edit, and the project has no external AI. A denied command refuses the run. A paid model is always asked about.

- `scout` reads, lists and searches, inside the project only.
- `coder` edits files and runs only the commands the main chat named verbatim. It has no shell. A named command such as `npm.cmd test` (without a shell, `.cmd` is not added) runs project code the coder may have changed (tests, build scripts), with network access. So name only commands you would run on that code yourself. The bans on secret and control files below hold for the agent's file tools only: the code a command runs can read and write any file you can. After each command the engine compares the control and secret files with how they were before it, and the agent's result names any that changed. This is a best-effort check, not a guard: it looks only inside the project folder (not in `node_modules`) and by size and modification time, so a command that writes a file of the same size and sets its time back, or writes outside the project (your profile's `.claude`, the startup folder), is not seen. Look at them before you start a new session in that project. A command gets only the variables a build needs: the system's own, your folders, the homes and settings of the usual tools (Rust, .NET and Visual Studio, Node, Python, Go, Java, Android, C compilers, vcpkg, CMake, sccache), and the proxy and certificate settings. A variable with TOKEN, KEY, SECRET, PASSWORD, AUTH, CREDENTIAL or a similar word in its name, one whose value holds a login (`user:pass@`, with or without `http://`), a signature (`sig=`), an Azure account key, a password or a token (in compiler flags such as `CFLAGS` only a login counts), and everything starting with ANTHROPIC_ or CLAUDE stay behind. In a command cmd.exe does not look for programs in the project folder (`NoDefaultCurrentDirectoryInExePath`). git in a command runs with `core.fsmonitor=false` and `core.untrackedCache=false`, so the config of a repository cannot start its own program through them.

An agent takes at most 30 steps. The same tool call with the same arguments three times in a row ends the run: the model hangs in a loop. A 500 to 504 answer of a provider does not end the run: it waits and tries again, up to 4 tries, and a dropped connection is tried once more. One tool result is cut at 20 000 characters, and the results of one step together at 28 000. While it works, the band shows a row with an orange bar. Terminal escape sequences (colours, titles, link targets) are removed from the output of commands before the model reads it. It is worth checking the result: look at the diff and run the tests.

A list or a search tells the agent how many files and folders it was not shown for their names. Agents cannot see files and folders with secret-looking names at any depth: `.git` and `.hg` (and their copies, such as `.git.bak`); names starting with `.env`, `id_rsa`, `id_ed25519`, `id_ecdsa`, `id_dsa`, `.npmrc`, `.netrc`, `_netrc`, `.pgpass`, `_pgpass`, `.my.cnf`, `.s3cfg`, `.vault-token`, `.pypirc`, `.git-credentials`; `web.config`, `nuget.config`, `connectionStrings.config`, `pip.ini`, `pip.conf`, `UserSecrets`, `.boto`, `htpasswd`, `secring.gpg`, `private.asc`, `.terraformrc`, `terraform.rc`, `.yarnrc.yml`; `.ssh`, `.aws`, `.azure`, `.kube`, `kubeconfig`, `.docker`, `.gnupg`, `.htpasswd`; names ending in `.pem`, `.key`, `.pfx`, `.p12`, `.p8`, `.kdbx`, `.jks`, `.keystore`, `.ovpn`, `.ppk`, `.pkcs12`, `.keytab`, `.publishsettings`, `.tfvars`, `.tfvars.json`, `.tfstate`, `.tfstate.backup` (`.tfstate.1700000000.backup` too); a host's SSH key (`ssh_host_rsa_key`, not its `.pub`). Hidden as well are `docker/config.json` (the rest of a `docker` folder stays visible) and a Google Cloud key under the name it downloads with, `<project>-<12 hex digits>.json` (a name that ends in a UUID, or whose 12 characters hold no letter, is not taken for one). These whole names and endings count with a backup's tail too (`~`, `.bak`, `.old`, `.orig`, `.backup`, `.bkp`, `_old`, `-old`, and vim's `.swp`, `.swo`, `.swn`: `server.key.bak`, `my.key~`, `.server.key.swp`). A vim swap file with the dot vim puts before the name is hidden whenever the same name without that dot is (`.id_rsa.swp`, `.appsettings.json.swo`). Any folder and any file whose name holds `secret` or `credential` once `.`, `-`, `_` and spaces are taken out is hidden too, code and tests included (`secrets.yml`, `mysecrets.yml`, `Secret.cs`, `test_secrets.py`, `client_secret.json`, the folders `secrets.d`, `mysecrets`, `SecretsManager`, `secret-manager`): a folder of code named for secrets is hidden with everything in it, so read it yourself. A file is also hidden when `env` is a part of its name after a dot (`prod.env`); its name holds `apikey` or `vaultpass` once the separators are taken out (`api_keys.json`, `.vault_pass`, `vault-password.txt`), or `password`, `passwd` or `privatekey` (`passwords.txt`, `private_key.xml`); `key` or `keys` stands just before `.json` (`key.json`, `sa-key.json`, `sa key.json`), or `token` or `tokens` just before `.json`, `.txt`, `.yaml` or `.yml` (`tokens.json`, `oauth-token.json`), a backup's tail after the extension included (`token.json~`, `token.json_old`); it has no extension and its last word is `token` (`github_token`); it starts with `.dockercfg`, `auth.json`, `token.json`, `env.json` or `local.settings.json`; it has an extension and starts with `appsettings`, `service-account` or `service_account` (`appsettings.json.bak`); its name holds `serviceAccount` or `firebase-adminsdk`; or `kubeconfig` (`kube_config`, `kube-config`) is a word of its name (`kubeconfig.yaml`, `admin.kubeconfig`, `kube_config_cluster.yml`), unless the name ends in `.md` or `.rst`. These last rules skip a file with an extension of source code, a project or a script (`.cs`, `.ts`, `.py`, `.csproj`, `.razor`, `.ps1`, `.sh`, `.sql` and the like): `AppSettings.razor`, `ApiKeyService.ts` stay visible. A file with `example`, `template`, `sample` or `dist` as a part of its name after a dot is a template and stays visible (`secrets.example.yaml`, `appsettings.sample.json`), unless a rule of the first sentence hides it (`.env.example`); a folder is never a template. `list_files` and `grep` also skip installed packages and build output (`node_modules`, `.venv`, `venv`, `__pycache__`, `target` next to `Cargo.toml` or `pom.xml`, `bin` and `obj` next to a .NET project file); `read_file` still reads a file there. They skip the copies under `.claude/worktrees` too.

The coder cannot write, at any depth, files that steer Claude Code, another coding agent, an editor, CI or a build tool. It may read them. `.mcp.json` and `.claude/settings.local.json` often hold keys: the agent can read them.

- Claude Code and other agents: `.claude`, `.claude-plugin`, `.mcp.json`, `CLAUDE.md`, `CLAUDE.local.md`, `AGENTS.md`, `GEMINI.md`, `.gemini`, `.cursor`, `.cursorrules`, `.windsurf`, `.windsurfrules`, `.clinerules`, `.roo`, `.continue`, `.aider.conf.yml`, `.junie`, `.kiro`, `.amazonq`, `.codex`.
- Editors: `.vscode`, `.idea`, `.vs`, `.devcontainer`, `.devcontainer.json`, `*.code-workspace`.
- CI: `.github`, `.gitlab`, `.gitlab-ci.yml`, `.circleci`, `azure-pipelines.yml`, `.azure-pipelines`, `Jenkinsfile`, `bitbucket-pipelines.yml`, `.travis.yml`, `appveyor.yml`, `.buildkite`, `.drone.yml`.
- Git and its hook managers: `.gitattributes`, `.gitmodules`, `.githooks`, `.husky`, the `lefthook` files, `.simple-git-hooks.json`, `.overcommit.yml`, `.pre-commit-config.yaml`.
- Build tools that run what their settings name: `.cargo`, `rust-toolchain`, `rust-toolchain.toml`, `.yarnrc`.
- Installed packages: nothing inside `node_modules`, since an installed package runs together with its tool.
- Programs and scripts at the project root (`.cmd`, `.bat`, `.com`, `.exe`, `.ps1`, `.vbs`, `.wsf` and the like): cmd.exe could find one there before a real tool of the same name.

The coder cannot write the files of the project that a `CLAUDE.md` or `CLAUDE.local.md` (at the root or in a subfolder, `.claude/CLAUDE.md` too) pulls in with `@path`, whether the path is relative, absolute or starts with `~`. An import that goes through a file outside the project is not followed. A file named with `@` in a `CLAUDE.md` is refused to the coder in a code block or a code span too. A `CLAUDE.md` is not looked for in links, in `.git` and in `node_modules`, `.venv`, `venv`, `__pycache__`, `target` next to `Cargo.toml` or `pom.xml`, `bin` and `obj` next to a .NET project file.

What leaves your computer when external AI is on: the task text, the project files the agent read and the output of the commands it ran (which may show what the file ban hides). They go to OpenRouter, to an Ollama on a public host or to Ollama's cloud (models with `:cloud` or `-cloud`), and to the model's provider. Free models may train on requests, which you control in the OpenRouter privacy settings. The OpenRouter free-model limit is 50 requests a day, or 1000 after a one-time $10 purchase. Failed requests count too. `/al-agents` shows today's count.

Separately, the main chat has `worker_later`. It schedules a delayed "New worker" in the same chat, for example after the limit resets. The band shows it with a Cancel button. It fires only while the app and this chat are open. Each time the mod asks you first and shows the note that will go out as your message. The note is marked in the new chat as written by Claude. A permission you gave in an old chat (publish, push, send, delete, pay) does not hold in a new one: the handoff and `recall` say so, and Claude asks again. Where the session's mode or your rule allows the tool `mcp__alethite__worker_later`, nothing is asked, and a deny rule refuses it.

### What the mod runs, reads and sends

- **`alethite-engine.exe`** is started only by `cg.py`, and only on Windows. GitHub Actions builds it. The downloaded file lies in `%USERPROFILE%\.claude\alethite\bin\<sha256>\alethite-engine.exe`. Check where it came from with `gh attestation verify <path to the file> -R GladLuter/Alethite`.
- **Download.** The first `/al-agents check` on a computer fetches the exe, if no local build is found, from the address in `plugin/engine.json` and checks its sha256. It does so again after an update that brings a new engine: cheap agents refuse until `/al-agents check` is run. If the sum does not match or the download was cut, the file is deleted and the rest of the mod keeps working. A local build, `engine/target/release/alethite-engine.exe`, is used first when you work from a clone.
- **Requests** go to Ollama at the address you set and to OpenRouter, only when you turned them on.
- **Reads.** An agent reads only project files, without secret-looking names. Those files, the task text and the output of its commands go to external AI when it is allowed.

## Only if you used an older build

New users: ignore this section.

### From alethite@alethite-local

For installs made before the marketplace was renamed. The plugin id is now `alethite@alethite` and the marketplace is `alethite`.

1. Set `$CC` (a new PowerShell window has it empty):
   ```powershell
   $CC = (Get-ChildItem "$env:LOCALAPPDATA\Claude-Data\claude_*\claude-code\*\*\claude.exe", "$env:APPDATA\Claude\claude-code\*\*\claude.exe", "$env:LOCALAPPDATA\Packages\Claude_*\LocalCache\Roaming\Claude\claude-code\*\*\claude.exe" -ErrorAction SilentlyContinue | Sort-Object LastWriteTime | Select-Object -Last 1).FullName; $CC
   ```
   If nothing is found, use the wider search in "Installing", step 1.
2. Remove the old registration and make the new one:
   ```powershell
   & $CC plugin uninstall alethite@alethite-local
   & $CC plugin marketplace remove alethite-local
   & $CC plugin marketplace add C:\_git\Alethite
   & $CC plugin install alethite@alethite
   ```
3. Type `/reload-plugins` in every open chat, then `/al-health`.

The data folder and `settings.json` stay where they are. Values that you set through `/config` under the old id are not carried over. Check them in the plugin and set again what you still need.

### From CacheGuard

The plugin used to be called Claude-CacheGuard, and so was its repository. This was the earlier private build. A computer that has the old one moves with the steps below. Keep the order.

0. **Send the waiting measurements.** In a chat, type `/cg-stats` once. Measurement notes that Obsidian has not taken yet wait in the old plugin's store, and they are lost with it.
1. **Remove the old plugin.** In a new PowerShell window `$CC` is empty. Set it as in "Installing", step 1 (if no path is found, the wider search is there too), and remove the old plugin:
   ```powershell
   $CC = (Get-ChildItem "$env:LOCALAPPDATA\Claude-Data\claude_*\claude-code\*\*\claude.exe", "$env:APPDATA\Claude\claude-code\*\*\claude.exe", "$env:LOCALAPPDATA\Packages\Claude_*\LocalCache\Roaming\Claude\claude-code\*\*\claude.exe" -ErrorAction SilentlyContinue | Sort-Object LastWriteTime | Select-Object -Last 1).FullName; $CC
   & $CC plugin uninstall cacheguard@cacheguard-local
   & $CC plugin marketplace remove cacheguard-local
   ```
2. **Install the new one.** If there is no clone in `C:\_git\Alethite` yet, clone it first ("Installing", "Working from a clone", step 1). Then:
   ```powershell
   & $CC plugin marketplace add C:\_git\Alethite
   & $CC plugin install alethite@alethite
   ```
3. **Reload.** Type `/reload-plugins` in every open chat. A chat that is not reloaded goes on with the old plugin and can make the old folder again.
4. **Check.** Type `/al-health`. The first call moves the plugin folder `%USERPROFILE%\.claude\cacheguard` to `%USERPROFILE%\.claude\alethite`, and the index, the key, the settings and the handoffs go with it. If the background job was on, the old Task Scheduler task "CacheGuard" is removed and the task "Alethite" is made with the same interval. Look in the answer at the index, the key, the sync and the job.
   - If the folder could not be moved, the answer says why. The plugin works in the old folder for now, and the next run tries again.
   - If the old folder is still there beside the new one, a chat with the old plugin made it again. Nothing is moved. Check the old folder and delete it.
   - An index that you moved with `/al-index-dir` stays where it is. Only the plugin folder moves.
   - The sync folder keeps working under its old name. You set the path in `syncDir` yourself, the rename does not touch it, and the folder on the disk need not be renamed.
5. **Keep the memory of the old project folder.** The clone now lies in another folder, and a search from it would not find the old conversations of the project. Add this line to `%USERPROFILE%\.claude\alethite\settings.json`:
   ```json
   "projectAliases": { "C:\\_git\\Alethite": ["C:\\_git\\Claude-CacheGuard"] }
   ```
   Put it inside the outer braces of the file, and add a comma after the line before it. Do not replace the whole file: it holds your other settings and, if encryption is on, the encryption key. The plugin reads the file at every call. Then check that `recall` in a chat opened in `C:\_git\Alethite` finds the old conversations of the project.

Values that you set through `/config` under the old plugin are not carried over. Check them in the new plugin and set again what you still need. What lies in `settings.json` moves with the folder.
