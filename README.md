<div align="center">

<img src="plugin/.claude-plugin/icon.png" alt="Alethite" width="128">

# Alethite

**Cheaper long chats in Claude Code. Memory that stays.**

A free, MIT-licensed plugin for the Claude Code desktop app on Windows.

[![License: MIT](https://img.shields.io/badge/license-MIT-4ea1ff?style=flat-square)](LICENSE)
[![Release](https://img.shields.io/github/v/release/GladLuter/Alethite?style=flat-square)](https://github.com/GladLuter/Alethite/releases)
![Claude Code](https://img.shields.io/badge/Claude%20Code-plugin-d97757?style=flat-square)
[![M8ven Score](https://m8ven.ai/badge/mcp/gladluter-alethite-38tvmt?v=d663767207d139b069596e903cc0be29)](https://m8ven.ai/mcp/gladluter-alethite-38tvmt?s=readme)
![Windows](https://img.shields.io/badge/Windows-0078d4?style=flat-square)
![Languages](https://img.shields.io/badge/EN%20%C2%B7%20RU%20%C2%B7%20UK-3fb68b?style=flat-square)
![Python](https://img.shields.io/badge/Python-3.8%2B-3776ab?style=flat-square)
![TypeScript](https://img.shields.io/badge/TypeScript-mod-3178c6?style=flat-square)
[![Rust](https://img.shields.io/badge/Rust-cheap--agent%20engine-b7410e?logo=rust&style=flat-square)](engine)
![Cheap agents](https://img.shields.io/badge/cheap%20agents-Ollama%20%C2%B7%20OpenRouter-e8853d?style=flat-square)
[![XERJ Corpus Hub](https://hub.xerj.org/contributors/GladLuter/badge.svg)](https://hub.xerj.org/contributors/GladLuter)

**English** · [Русский](README.ru.md) · [Українська](README.uk.md)

<img src="assets/alethite-demo.gif" alt="Alethite shows a row above the prompt with the chat size, the cache state and the price of the next send." width="900">

</div>

---

## 💸 Why

I audited my own Claude Code transcripts (May to October 2026, at API prices) to see where the money goes.

- **89%** went on re-sending context that already existed (cache writes and reads).
- **32%** went on the first message after a pause of over an hour in a big chat. The one-hour cache had expired, so the whole context was written again at double price.

The money goes on coming back to a big idle chat. Alethite shows you the price before you pay it, and keeps a memory of your past chats so a fresh one starts informed.

After eight weeks with Alethite (October 19 to December 13, same computer, API prices) one message I sent cost 58% less, subagents included. That is less than half. The first message after a long pause went from 32% of all spend to 2%. This is a before-and-after count on one person's work. It is not a controlled test.

<picture><source media="(prefers-color-scheme: dark)" srcset="assets/before-after-dark.svg"><img src="assets/before-after-light.svg" alt="Before and after eight weeks with Alethite: one message costs 58% less, the first message after a long pause falls from 32% to 2% of all spend, and cache rewrites from 41% to 3%. A lean agent starts about 5 times smaller. One subagent run costs 25% less on average: 1,350 old runs from May 25 to November 14, 637 lean runs from November 15 to December 13. The start of a run was 11% of subagent spend before and is 6% now." width="880"></picture>

The same count showed where the money goes now. From October 19 to November 15 subagents grew to 44% of all spend. Every agent pays for its start before it does any work. A general-purpose agent starts with about 64k tokens of tool descriptions, skill lists and instructions. Alethite's lean agent types start with 5-11k. At work, with the task, their median start was 17k until November 24. Since November 25 they start without your CLAUDE.md and MEMORY.md (the rules they need are in the agent types themselves), and the median is about 12k. I also compared subagent runs before and after. Old subagents, May 25 to November 14: 1,350 runs. Lean agents, November 15 to December 13: 637 runs. One run costs 25% less on average. The start was 11% of subagent spend and is now 6%. Claude Code versions and the task mix also changed between the two periods, so 25% is what I measured. It does not prove the lean agents caused it.

---

## 📊 Share your numbers

All the numbers above come from one person's work. If you use Alethite, your numbers make the picture fairer.

1. Run `/al-stats share` in Claude Code. It counts your own numbers for 7 days before Alethite and for the last 7 days, and prints them as one block. You don't need Obsidian for it.
2. Open the [savings report form](https://github.com/GladLuter/Alethite/issues/new?template=savings-report.yml) and paste the block into its first field.

The block holds only numbers and dates. The install day is the first call of Alethite in your chats. If it is wrong, give yours: `/al-stats share 7 2026-11-20`. Claude Code deletes chats older than 30 days, so your "before" may be empty. Send the block anyway: the "after" still counts.

<details><summary>Example report (my eight weeks)</summary>

| Form field | Value |
|---|---|
| How long have you used Alethite? | 8 weeks |
| Days measured | 56 (`/al-stats 56`) |
| $ per owner message | $1.47 |
| Share of cache rewrites in all costs | 2.5% |
| Of them after a pause of 60 min or more | 1.7% |
| Median context of a main session | 219 919 |
| Subagents in the period, lean ones, saved | 1110, 582 lean, $140.71 |
| Model you use most | opus, helpers on sonnet |

</details>

---

## ✨ What you get

| Feature | What it does | Command |
|---|---|---|
| 🛡️ **Cache guard** | The status line shows the context size and the minutes left in the cache. One row above the prompt is always there: a dim "Alethite", a cache bar of 6 segments of 10 minutes each with the minutes (a cold cache in a muted bordeaux), the price of a send here, the chat size and the savings of the handoffs and the lean agents. The Details button opens it. In the desktop app it is a card of tiles (send here, worker saved, lessons, background runs while one runs or waits, memory), in the terminal plain columns (This chat, Whole worker, Lessons, Background, Base). | `/al-band` |
| 🆕 **New worker** | A button that starts a clean chat with a handoff of the old one (no model calls) and the message you already typed. The After reset button does the same once a limit resets. It shows up after you press New worker. It needs the reset time that Claude Code reports with every reply. The plugin keeps the last one, so the button is there in a new chat and after a restart too, until that time passes. When there is more than one time to pick (the 5-hour reset and the reset of each limit at 90% or more), it asks for the time first. Then it asks for the model: the current one, opus or sonnet. If the third-party plugin [ponytail](https://github.com/DietrichGebert/ponytail) is installed, the main chat is told once, when the chat has 5 unreviewed code edits, and asks you before the handoff whether to run `/ponytail-review`. The band shows nothing of it. | buttons in the band |
| ⏳ **Background runs** | For a run longer than 10 minutes the agent calls `background_run`. The mod asks you first, with the whole command, its folder, the status file and what a cold cache will do: "Yes", "Yes, and do not ask again in this chat for a run exactly as shown here" (the same command, folder, name, status file and cold-cache choice, reported at the same time), or "No". The status file must lie inside the command's folder. A row above the box shows the run's name, how long it has gone and the last line of its status file; with a `N/M` or `N%` there (or the agent's `expected_minutes`) it also draws a progress bar. A second `background_run` while one is going joins a queue of the chat, with no limit; you and the agent can reorder it or take a run out. By default the results come in one message when the queue is over; a run with `report: "now"` tells itself at once. Waiting costs no tokens, the mod only reads files, and the queue goes on with the app closed. When a result is due, the agent gets it as your message and goes on. If the cache has gone cold, you chose beforehand: only show the result, or start a New worker. Windows only. | tool `background_run`, `/al-bg` |
| 📝 **Short memory** | One short rule for Claude: write decisions down at once, save an understood error as a lesson, check memory before proposing. A toast shows each saved fact. | |
| 🔎 **Long memory** | Every past conversation of every project, subagents included, in a local SQLite index with vectors from a local Ollama model. Claude searches it with `recall`, by words and by meaning, and `recall_more` reads the records around a hit. Both search the chat's project, and `scope: all` is needed for every project. Secrets are hidden before indexing. Nothing that got into the index is ever lost, and tool errors are indexed too. | `/al-index` |
| 🎓 **Lessons** | An understood error is saved as a lesson and comes back only where it fits. A command that holds a lesson's trigger is stopped once with it, and at most 2 lessons come per message. No fitting lesson, zero tokens. A lesson can also be for all projects (`scope: all`). That kind is the exception: all of them sit in the system prompt of every chat and cost those tokens in every project (read from the cache). You choose their order with `/al-lessons order`. A new rule or a new order takes effect from the next chat or after `/compact`. Ready lessons to pick from are in the [catalog](CATALOG.md). | `/al-lessons` |
| 🔄 **Sync between computers** | A shared folder on a network drive carries the index, the vectors and the memory facts. Text from the other computer passes the same secret filter. A rule for all projects that arrives from there starts to work on this computer only after your Yes. Sync goes only through an encrypted folder (`/al-encrypt`, Windows only). Without sync everything works locally. | `/al-sync` |
| 🗜️ **Memory compression** | What the plugin hands to the model is squeezed mechanically, in four levels. Code, paths and negations are never touched. | `/al-stats` |
| ⏱️ **Background job** | A Task Scheduler task keeps the index, the vectors and the sync fresh with no chat open. Windows only. | `/al-job` |
| 🔐 **Encryption** | Needed for sync, optional on one computer. Encrypts the index on disk and everything your computer puts in the sync folder. Windows only. | `/al-encrypt` |
| 🌍 **Languages** | English, Russian, Ukrainian: the interface, the texts for the model and the handoff. | |

---

## 🚀 Quick start

You need the Claude Code desktop app (engine 2.1.295 or newer) and Python 3.8+. Ollama is optional, but without it the search goes by words only. numpy is needed only for the vectors. Run the commands in PowerShell.

The first line finds the desktop app's own `claude.exe` and must print a path ending in `claude.exe` (if it prints nothing, INSTALL.md has a wider search). The other two install the plugin from GitHub, no clone needed:

```powershell
$CC = (Get-ChildItem "$env:LOCALAPPDATA\Claude-Data\claude_*\claude-code\*\*\claude.exe", "$env:APPDATA\Claude\claude-code\*\*\claude.exe", "$env:LOCALAPPDATA\Packages\Claude_*\LocalCache\Roaming\Claude\claude-code\*\*\claude.exe" -ErrorAction SilentlyContinue | Sort-Object LastWriteTime | Select-Object -Last 1).FullName; $CC
& $CC plugin marketplace add GladLuter/Alethite
& $CC plugin install alethite@alethite
```

Restart the app and type `/al-health` in a new chat to check it. The plugin builds the index by itself 3 seconds after a chat starts. Computing the vectors (it takes hours the first time), updating and working from a clone are in **[INSTALL.md](INSTALL.md)**.

---

## ⌨️ Commands

| Command | What it does |
|---|---|
| `/al-health` | Checks the plugin, the index, the vectors, the memory, the sync and the compression. Warns when the index holds 400,000 vectors or more |
| `/al-band [off]` | Brings the band back, or hides it in this chat (`off`) |
| `/al-index [rebuild]` | Updates the index. `rebuild` re-reads everything and adds what is missing |
| `/al-index forget <conv> <pos>` | Shows the record and asks whether to forget it. The other computers forget it too at their next sync; a text that this computer read back from its own unencrypted subfolder (of an older version) they forget only in the copies that came from this computer. `conv` and `pos` come from the line of a `recall` hit |
| `/al-sync [skip <computer> <N>]` | Syncs with the other computers now |
| `/al-stats [days \| share]` | Measures the cost and writes it to Obsidian. `share` prints your numbers before and after Alethite for the report form |
| `/al-lessons [forget <pos> \| order <n…> \| catalog [category] \| add <n\|id>]` | Lists the lessons of this project and for all projects, deletes one or sets the order of the rules for all projects. Shows the ready lessons of the catalog and adds one |
| `/al-job [on [minutes] \| off]` | The background job (Windows): on, off, its state |
| `/al-bg [order <numbers> \| remove <number> \| resume]` | The queue of background runs: the list, its order, remove a waiting one, continue a stopped queue |
| `/al-encrypt [on \| join \| off \| status]` | Encryption of the index and the sync folder (Windows) |
| `/al-index-dir [folder]` | Moves the index to another local disk (Windows). Without a folder, a window asks for one |
| `/al-agents [check \| key \| external on\|off \| ollama on\|off \| url <address> \| openrouter on\|off \| minutes <N> \| recheck <N>]` | Cheap agents (Windows): no argument shows the state, `check` tests this computer |
| `/al-cleanup [on \| off]` | Deletes the old chat from disk after a New worker handoff, once all of it is in the index. Off by default. Permanent |

A command that changes a setting, deletes data or sends data out (`/al-agents` with a setting, `/al-cleanup on`, `/al-job on` and `off`, `/al-encrypt` but `status`, `/al-sync skip`, `/al-lessons order` and `forget`, `/al-index-dir` with a path, `/al-index rebuild`, `/al-bg remove` and `resume`) runs at once only when you type it in the terminal; from the desktop app's Code tab, a remote session, the SDK, another plugin or the model it waits for your "Yes, run it".

---

<details>
<summary><b>⚙️ Settings</b></summary>

<br>

The file `%USERPROFILE%\.claude\alethite\settings.json` is one per computer. The plugin creates it at the first start with all the current values, so you only open it and edit. The plugin adds a missing key itself at the start of a chat, with the value from `/config`. The background job reads only the file. Its values win over `/config`. After an edit, type `/reload-plugins`. Backslashes in JSON are doubled.

| Key | What it sets | Default |
|---|---|---|
| `language` | Language | `"en"` (also `"ru"`, `"uk"`) |
| `compression` | Memory compression | `"ultra"` (also `"off"`, `"lite"`, `"full"`) |
| `syncDir` | Sync folder | `""` (empty: no sync) |
| `bandMinTokens` | Row highlight: chat size, tokens | `100000` |
| `bandIdleMinutes` | Row highlight: idle time, minutes | `55` |
| `python` | Python command, one executable with no arguments (python.exe, not a .bat or .cmd shim such as pyenv-win's) | `"python"` |
| `embedModel` | Ollama embedding model | `"embeddinggemma"` |
| `lessons` | Bring lessons back to messages and commands. Off also drops the rules for all projects from the system prompt of new chats | `true` |
| `lessonsMinScore` | How close a message must be (0 to 1) | `0.45` |
| `indexCipher` | How the index is encrypted (`/al-encrypt on` writes it) | `"sqlcipher"` (also `"efs"`) |
| `shareCipher` | How the sync folder is encrypted (`/al-encrypt on` writes it). `"cryptography"` is the AES-GCM built into Windows | `"sqlcipher"` (also `"cryptography"`) |
| `indexDir` | The index folder (written by `/al-index-dir`, do not edit by hand) | no key |
| `projectAliases` | Old folders whose memory a project folder also sees: `{"C:\\work\\new": ["C:\\work\\old"]}` | no key |
| `askSyncedFacts` | `true`: memory facts from an encrypted computer also wait for your yes, in the same window as the rules and lessons an older version took in from an unencrypted folder | no key (`false`) |

The file may hold only the keys you change:

```json
{
  "language": "ru",
  "syncDir": "\\\\NAS\\share\\alethite"
}
```

</details>

<details>
<summary><b>🔐 Encryption details</b></summary>

<br>

Sync between computers needs it: until you run `/al-encrypt on`, the index stays as it is and the sync does nothing with the folder. The key sits in `settings.json`, protected by Windows. The recovery code is shown once, in a window. Put it in a password manager. A second computer joins with `/al-encrypt join`.

Nothing unencrypted is ever read from the sync folder, this computer's own subfolder included. Rules and lessons that an older version took in from an unencrypted folder stay held back (the model does not see them) until you say yes in one dialog. The dialog lists what came and from which computer; No is final. Memory facts that an older version held back from an unencrypted folder are no longer asked about: they lie only in that folder, which is not read, so no answer could bring them in. They come again once that computer shares encrypted (after `/al-encrypt join` there). With encryption, memory facts of the other computers come in without a question; set `askSyncedFacts` to `true` to be asked about them too. Recall marks a record that came through an unencrypted folder: from another computer, or read back from this computer's own subfolder, where anyone who can write the folder could have put it too. A vector from the folder that is not a proper unit vector is left out, and this computer embeds that record itself.

The index and the sync folder each have their own cipher:

- Index: SQLCipher (needs the `sqlcipher3` package) or EFS, the file encryption of Windows itself (needs Windows Pro and an NTFS drive, no packages).
- Sync folder: SQLCipher or AES-GCM, which is built into Windows, no packages.

Smart App Control may refuse to load `sqlcipher3`. Under it only EFS and AES-GCM work.

With EFS, a copy of the index on a FAT or exFAT stick or over the network comes out unencrypted, and the files open only under the same Windows account.

Claude Code's own transcripts, each project's auto-memory files and the text of a handoff that goes into the chat stay plain. With EFS the handoff files on disk are encrypted.

Full walkthrough: [INSTALL.md](INSTALL.md).

</details>

---

## 🪶 Lean agent types

Alethite ships six agent types (`scout`, `researcher`, `reviewer`, `coder`, `resident`, `browser`) that start with only the tools they need. They start with 5-11k tokens, against about 64k for the built-in `general-purpose` on the author's computer. The main chat is told to pick them. Types, tools and details are in [INSTALL.md](INSTALL.md#lean-agent-types).

## 🤖 Cheap agents

The main chat can hand rough work to a cheap model: a local Ollama or a free OpenRouter model. It has a `cheap_agent` tool for this, and while the agent works the band shows a row with an orange bar. A cheap model is clearly weaker than Claude. In a live test it retold two roadmap items correctly but counted 9 entries instead of 13: it counted the files and skipped the folders. Give it small jobs that are easy to check, and check its numbers. A scout (`scout`) reads and searches inside the project only. A coder (`coder`) edits files and runs only the commands the main chat named word for word. Files with secret-looking names (`.git`, `.env*`, `id_rsa`, `*.pem`, `*.key` and similar) are invisible to the agents. The coder also cannot write files that steer Claude Code, an editor or CI (`.claude`, `CLAUDE.md`, `.mcp.json`, `.vscode`, `.github` and similar). These bans cover the agents' file tools only: a command the main chat named runs project code as you, with network access, and that code can read and write any file you can. After each command the engine checks those files, and the agent's result names any that changed. This is a best-effort check, not a guard: it looks only inside the project folder and by size and time, so a command that sets the time back or writes elsewhere (your profile, `node_modules`) is not seen. Before each run the mod asks you, with the task and the commands: "Yes", "Yes, and do not ask again in this chat for this role, service and commands", or "No". A task or a list of commands too long to show whole is refused, not cut. Turn on Ollama or OpenRouter first, then run `/al-agents check` on each computer. External AI (OpenRouter, Ollama on a public address, `:cloud` models) works only in projects where you ran `/al-agents external on`. What leaves your computer and the limits are in [INSTALL.md](INSTALL.md#cheap-agents).

The main chat also has `worker_later`: it can schedule a delayed "New worker" in the same chat by itself, for example after the limit resets. Each time the mod asks you first and shows the note that will go out as your message. With `claude -p`, in headless mode or in a host without AskUserQuestion the mod cannot ask, so background runs, cheap agents, project lessons and worker_later do nothing there; the model is told that no answer came, not that you said no.

## 📋 Requirements

- The Claude Code desktop app, engine 2.1.295 or newer
- Python 3.8+ (numpy only for the vectors)
- git, only to work from a clone
- Ollama, for the search by meaning (optional)
- The `sqlcipher3` package for the SQLCipher ciphers (optional, Windows only)
- Windows Pro and an NTFS drive for the EFS cipher (optional)

## 🔒 Privacy

The index and the vectors hold your conversations. They stay on your computers and your network folder. They are never in this repository and never sent anywhere else. The only network calls go to your local Ollama, to your shared folder and, for `/al-stats`, to your Obsidian MCP server. If you turn on cheap agents, calls to your Ollama, to OpenRouter and a download of `alethite-engine.exe` from GitHub are added. The full list is in "What the mod runs, reads and sends" in [INSTALL.md](INSTALL.md#what-the-mod-runs-reads-and-sends).

## 📄 License

[MIT](LICENSE). Free to use, copy and change.

## 📚 Documents

| Document | English | Русский | Українська |
|---|---|---|---|
| Installation | [INSTALL.md](INSTALL.md) | [INSTALL.ru.md](INSTALL.ru.md) | [INSTALL.uk.md](INSTALL.uk.md) |

Used the old private CacheGuard plugin? There is a moving section in [INSTALL.md](INSTALL.md#from-cacheguard).
