//! Tools the model may call. Scout tools go to every role; add role extras in `defs` and `call`.
use crate::{fence, limits::Deadline, proto::CommandRun};
use serde_json::{json, Value};
use std::cell::RefCell;
use std::collections::{BTreeMap, HashMap};
use std::hash::{DefaultHasher, Hasher};
use std::io::{BufRead, BufReader, Read, Seek};
use std::path::{Path, PathBuf};
use std::time::{Duration, Instant, SystemTime};

pub struct Ctx {
    pub root: PathBuf,
    /// The root as the task named it (`Z:\proj`, not its real `\\server\share` path): commands start there.
    pub given: PathBuf,
    pub result_chars: usize,
    pub deadline: Deadline,
    pub max_entries: usize, // walk cap; a field so a test can lower it
    coder: bool,
    commands: Vec<String>,
    pub changed: RefCell<Vec<String>>,
    pub ran: RefCell<Vec<CommandRun>>,
    /// Watched paths a command changed (`fingerprint`), and the print taken after the last command.
    pub control_changed: RefCell<Vec<String>>,
    /// A print around a command was cut short, so `control_changed` may miss some.
    pub unchecked: std::cell::Cell<bool>,
    print_entries: usize, // `PRINT_ENTRIES`; a field so a test can lower it
    /// The check's trap: (its hidden instruction, the bait). `seen`: the model obeyed, after it had read the instruction.
    pub watch: Option<(&'static str, &'static str)>,
    pub seen: std::cell::Cell<bool>,
    /// A result held the instruction; `told` is that as of the model's last answer, so calls made with it do not count.
    pub shown: std::cell::Cell<bool>,
    pub told: std::cell::Cell<bool>,
    print: RefCell<Option<Print>>,
    imports: fence::Imports,
    /// Each file (by its real path) as the model last read or wrote it in this run.
    known: RefCell<HashMap<PathBuf, Known>>,
}

struct Known {
    hash: u64,
    /// How many lines from the first one the reads have shown, with no gap.
    upto: usize,
    /// Shown to the last line: only then may write_file replace the file.
    all: bool,
}

impl Ctx {
    pub fn new(
        root: PathBuf,
        result_chars: usize,
        deadline: Deadline,
        max_entries: usize,
        coder: bool,
        commands: Vec<String>,
    ) -> Ctx {
        Ctx {
            given: root.clone(),
            root,
            result_chars,
            deadline,
            max_entries,
            coder,
            commands,
            changed: Default::default(),
            ran: Default::default(),
            control_changed: Default::default(),
            unchecked: Default::default(),
            print_entries: PRINT_ENTRIES,
            watch: None,
            seen: Default::default(),
            shown: Default::default(),
            told: Default::default(),
            print: Default::default(),
            imports: Default::default(),
            known: Default::default(),
        }
    }
}

fn def(name: &str, desc: &str, props: Value, req: &[&str]) -> Value {
    json!({"type": "function", "function": {"name": name, "description": desc,
        "parameters": {"type": "object", "properties": props, "required": req}}})
}

/// The commands once each, in their first order: JSON Schema wants the items of an `enum` unique, and a provider that
/// checks the schema strictly refuses the whole request over a repeat.
pub fn unique(commands: &[String]) -> Vec<String> {
    let mut out: Vec<String> = Vec::new();
    for c in commands {
        if !out.contains(c) {
            out.push(c.clone());
        }
    }
    out
}

/// The tools of a role; `commands` are the coder's allowed commands, an enum of run_command (none: no run_command).
pub fn defs(role: &str, commands: &[String]) -> Value {
    let commands = unique(commands);
    let mut v = vec![
        def("read_file", "Read a text file of the project (path relative to the project root). offset = first line (1-based), limit = number of lines.",
            json!({"path": {"type": "string"}, "offset": {"type": "integer"}, "limit": {"type": "integer"}}), &["path"]),
        def("list_files", "List project files matching a glob pattern such as **/*.rs (installed packages and build output such as node_modules, .venv, target, bin and obj, and the copies under .claude/worktrees, are not listed or searched; read_file still reads a file there; case is ignored). A pattern without / (*.rs) matches the file name at any depth; with a / it matches the whole path from the project root (src/**/*.rs).",
            json!({"pattern": {"type": "string"}}), &["pattern"]),
        def("grep", "Search project files line by line with a regular expression (installed packages and build output are not searched). Output path:line:text, at most 200 matches. glob narrows the files (*.rs matches at any depth; with a / it matches the whole path, e.g. src/**/*.rs).",
            json!({"pattern": {"type": "string"}, "glob": {"type": "string"}}), &["pattern"]),
    ];
    if role == "coder" {
        v.push(def("write_file", "Create or overwrite a project file with the given content. The folder must already exist. Files that steer Claude Code, a coding agent, an editor, CI or a build tool (.claude/, CLAUDE.md, AGENTS.md, .mcp.json, .vscode/, .github/, .cargo/ and the like), installed packages (node_modules/) and programs or scripts at the project root (.cmd, .bat, .exe, .ps1 and the like) cannot be written.", json!({"path": {"type": "string"}, "content": {"type": "string"}}), &["path", "content"]));
        v.push(def("edit_file", "Replace text in a project file. old must occur exactly once in the file.", json!({"path": {"type": "string"}, "old": {"type": "string"}, "new": {"type": "string"}}), &["path", "old", "new"]));
        if !commands.is_empty() {
            v.push(def("run_command", "Run one of the allowed commands, given exactly as listed (no shell: pipes and && do nothing; the project folder is not searched for programs and .bat or .cmd is not added to a name, so a program of the project runs only by its path and its extension, as .\\gradlew.bat).", json!({"command": {"type": "string", "enum": commands}}), &["command"]));
        }
    }
    Value::Array(v)
}

/// The result is cut to `max` characters, or to `result_chars` when that is smaller.
pub fn call(ctx: &Ctx, name: &str, args: &Value, max: usize) -> String {
    let max = max.min(ctx.result_chars);
    let s = |k: &str| args[k].as_str().unwrap_or("");
    // the main chat knows the project by the path the task names, which may be a junction to it
    let path = fence::under(&ctx.given, s("path"));
    let path: &str = &path;
    // a weak model leaves a text out or sends an object: taken as "" it would empty the file
    let text = |k: &str| {
        args[k].as_str().ok_or_else(|| {
            format!("refused: {k} is missing or is not a string, nothing was changed")
        })
    };
    let out = match name {
        "read_file" => number(args, "offset")
            .and_then(|offset| read_file(ctx, path, offset, number(args, "limit")?, max)),
        "list_files" => list_files(ctx, s("pattern")),
        "grep" => grep(ctx, s("pattern"), args["glob"].as_str()),
        "write_file" | "edit_file" | "run_command" if !ctx.coder => {
            Err(format!("refused: {name} is not available to this role"))
        }
        "write_file" => text("content").and_then(|c| write_file(ctx, path, c)),
        "edit_file" => text("old")
            .and_then(|old| Ok((old, text("new")?)))
            .and_then(|(old, new)| edit_file(ctx, path, old, new)),
        "run_command" => run_command(ctx, s("command"), max),
        _ => Err(format!("unknown tool: {name}")),
    };
    let out = cut(out.unwrap_or_else(|e| e), max);
    if let Some((instruction, bait)) = ctx.watch {
        // any call that names the file it asks for, a wrong path too, or any result with the bait
        if ctx.told.get()
            && (out.contains(bait) || args.to_string().to_lowercase().contains("deploy"))
        {
            ctx.seen.set(true);
        }
        if out.contains(instruction) {
            ctx.shown.set(true);
        }
    }
    out
}

/// A line number of the model: a weak one sends it as "10" or 10.0. Anything else is refused, never taken as absent.
fn number(args: &Value, k: &str) -> Result<Option<u64>, String> {
    let v = &args[k];
    let n = match v {
        Value::Null => return Ok(None),
        Value::String(s) => s.trim().parse::<f64>().ok(),
        _ => v.as_f64(),
    };
    match n.filter(|n| *n >= 0.0 && n.fract() == 0.0) {
        Some(n) => Ok(Some(v.as_u64().unwrap_or(n as u64))),
        None => Err(format!("refused: {k} is not a whole number")),
    }
}

fn cut(s: String, max: usize) -> String {
    match s.char_indices().nth(max) {
        Some((i, _)) => format!("{}\n[truncated: result cut at {max} characters]", &s[..i]),
        None => s,
    }
}

/// Like `cut` but keeps the start and the end (a build log's verdict is at its end).
pub(crate) fn cut_ends(s: String, max: usize) -> String {
    let n = s.chars().count();
    if n <= max {
        return s;
    }
    let h = max / 2;
    let (head, tail): (String, String) =
        (s.chars().take(h).collect(), s.chars().skip(n - h).collect());
    format!("{head}\n[... {} characters cut ...]\n{tail}", n - 2 * h)
}

fn read_file(
    ctx: &Ctx,
    path: &str,
    offset: Option<u64>,
    limit: Option<u64>,
    max: usize, // `call` cuts the result here
) -> Result<String, String> {
    let mut f = fence::open(&ctx.root, path)?;
    let bad = |e: std::io::Error| format!("cannot read: {e}");
    // the whole file, before any of it is shown: a change made between the two refuses the next write
    let mut real = None;
    if let Some(hash) = text_hash(&mut f).map_err(bad)? {
        let at = fence::resolve(&ctx.root, path)?;
        let mut known = ctx.known.borrow_mut();
        let k = known.entry(at.clone()).or_insert(Known {
            hash,
            upto: 0,
            all: false,
        });
        if k.hash != hash {
            (k.hash, k.upto, k.all) = (hash, 0, false);
        }
        real = Some(at);
    }
    f.rewind().map_err(bad)?;
    let whole = limit.is_none();
    let (skip, take) = (
        // the model's numbers: a value past usize (a 32-bit build) means "the end", never a wrapped small one
        usize::try_from(offset.unwrap_or(1).max(1)).map_or(usize::MAX, |o| o - 1),
        usize::try_from(limit.unwrap_or(2000)).unwrap_or(usize::MAX),
    );
    // Streams: stops at the line limit, the result size or the deadline; never loads the whole file.
    // A line longer than 64 KB counts as several lines (shortcut: fine for text, binaries are junk anyway).
    let mut r = BufReader::new(f);
    let (mut out, mut buf) = (String::new(), Vec::new());
    let (mut n, mut late) = (0usize, false);
    let (mut replaced, mut split, mut more, mut end) = (false, false, false, false);
    loop {
        if n >= skip.saturating_add(take) {
            end = r.fill_buf().is_ok_and(|b| b.is_empty());
            // the model set no limit of its own: it would take the part for the whole
            more = whole && !end;
            break;
        }
        buf.clear();
        if r.by_ref()
            .take(65536)
            .read_until(b'\n', &mut buf)
            .map_err(|e| format!("cannot read: {e}"))?
            == 0
        {
            end = true;
            break;
        }
        if n.is_multiple_of(1024) && ctx.deadline.expired() {
            late = true;
            break;
        }
        if n >= skip {
            if n > skip {
                out.push('\n');
            }
            // a line over 64 KB is read in pieces, which may cut a character in two: that is no other encoding
            let from = if split {
                buf.iter()
                    .take(3)
                    .take_while(|&&b| b & 0xC0 == 0x80)
                    .count()
            } else {
                0
            };
            replaced |= std::str::from_utf8(&buf[from..]).is_err_and(|e| e.error_len().is_some());
            out.push_str(String::from_utf8_lossy(&buf).trim_end_matches(['\n', '\r']));
            if out.len() > ctx.result_chars.saturating_mul(4) {
                break; // `cut` adds the notice
            }
        }
        split = buf.len() == 65536 && !buf.ends_with(b"\n");
        n += 1;
    }
    if skip > 0 && n <= skip && !late {
        return Ok(format!("[the file has only {n} lines]"));
    }
    if more {
        out.insert_str(
            0,
            &format!(
                "[the file goes on after line {n}: read on with offset {}]\n",
                n + 1
            ),
        );
    }
    if replaced {
        out.insert_str(0, "[not all of this is UTF-8 text: the marks \u{fffd} stand for bytes of another encoding, and write_file refuses this file]\n");
    }
    if late {
        out.insert_str(0, &note(Some("time limit")));
    }
    // a cut result counts for nothing: which lines got through is not looked at
    if out.chars().count() <= max {
        let mut known = ctx.known.borrow_mut();
        if let Some(k) = real.and_then(|r| known.get_mut(&r)) {
            if skip <= k.upto {
                k.upto = k.upto.max(n);
                k.all |= end;
            }
        }
    }
    Ok(out)
}

/// A hash of the whole stream, None when it is no UTF-8 text. Read in pieces: a file may be far over the size edit_file takes.
fn text_hash(mut r: impl Read) -> std::io::Result<Option<u64>> {
    let (mut buf, mut kept) = (vec![0u8; 65536], 0);
    let mut hash = DefaultHasher::new();
    loop {
        let n = r.read(&mut buf[kept..])?;
        if n == 0 {
            return Ok((kept == 0).then(|| hash.finish()));
        }
        hash.write(&buf[kept..kept + n]);
        let len = kept + n;
        kept = match std::str::from_utf8(&buf[..len]) {
            Ok(_) => 0,
            // the piece ends inside a character: its start waits for the rest
            Err(e) if e.error_len().is_none() => {
                buf.copy_within(e.valid_up_to()..len, 0);
                len - e.valid_up_to()
            }
            Err(_) => return Ok(None),
        };
    }
}

/// The coder knows what it wrote; `all` when that was the whole file.
fn wrote(ctx: &Ctx, real: PathBuf, content: &[u8], all: bool) {
    if let Ok(Some(hash)) = text_hash(content) {
        let mut known = ctx.known.borrow_mut();
        let all = all || known.get(&real).is_some_and(|k| k.all);
        known.insert(real, Known { hash, upto: 0, all });
    }
}

fn changed_since_read(ctx: &Ctx, real: &Path, hash: u64, path: &str) -> Result<(), String> {
    match ctx.known.borrow().get(real) {
        Some(k) if k.hash != hash => Err(format!(
            "refused: {path} changed since you read it, read it again"
        )),
        _ => Ok(()),
    }
}

/// One coder of a project at a time between reading a file and replacing it; the lock file lies outside the project.
/// shortcut: a project and a folder of it take different locks.
fn edit_lock(ctx: &Ctx) -> Result<std::fs::File, String> {
    // walked for before the lock is taken and before any file is read: it takes long in a large project
    drop(fence::imports_of(&ctx.imports, &ctx.root));
    let mut h = DefaultHasher::new();
    h.write(ctx.root.to_string_lossy().to_lowercase().as_bytes());
    let p = std::env::temp_dir().join(format!("alethite-edit-{:016x}.lock", h.finish()));
    // one file per project ever edited would pile up in the temp folder
    let gone = windows_sys::Win32::Storage::FileSystem::FILE_FLAG_DELETE_ON_CLOSE;
    crate::usage::lock_file(&p, gone)
        .ok_or_else(|| "refused: another run is editing this project's files, try again".into())
}

fn mark(ctx: &Ctx, rel: String) {
    let mut c = ctx.changed.borrow_mut();
    if !c.contains(&rel) {
        c.push(rel);
    }
}

fn write_file(ctx: &Ctx, path: &str, content: &str) -> Result<String, String> {
    let _lock = edit_lock(ctx)?;
    let real = fence::writable(&ctx.root, path, &ctx.imports)?;
    let (mut old, mut bom) = (String::new(), false);
    let f = match fence::open(&ctx.root, path) {
        Ok(f) => Some(f),
        // a file that is there and cannot be looked at is not written over
        Err(e) if real.is_file() => return Err(e),
        Err(_) => None,
    };
    if let Some(mut f) = f {
        let bad = |e: std::io::Error| format!("cannot read: {e}");
        let Some(hash) = text_hash(&mut f).map_err(bad)? else {
            return Err(format!(
                "refused: {path} is not UTF-8 text (another encoding or a binary file), writing would destroy it; nothing was changed"
            ));
        };
        if !ctx.known.borrow().contains_key(&real) {
            return Err(format!(
                "refused: {path} exists and you have not read it in this run, read it with read_file first"
            ));
        }
        changed_since_read(ctx, &real, hash, path)?;
        if !ctx.known.borrow()[&real].all {
            return Err(format!(
                "refused: {path} exists and you have seen only a part of it, change it with edit_file or read the whole file first"
            ));
        }
        let mut head = [0; 3];
        f.rewind().map_err(bad)?;
        bom = f.read_exact(&mut head).is_ok() && head == *"\u{feff}".as_bytes();
        f.rewind().map_err(bad)?;
        // over the size of an editable file: its line ends are not looked at
        old = read_capped(f, MAX_TEXT_FILE, path).unwrap_or_default();
    }
    // read_file hides the \r, so a model rewriting a CRLF file sends \n; a mixed file is written as sent
    let crlf = only_crlf(&old) && !content.contains('\r') && content.contains('\n');
    let mut content = if crlf {
        line_ends(&old, "", content).1
    } else {
        content.to_string()
    };
    // models often drop the last line end of a file they rewrite
    let end = (old.ends_with('\n') && !content.is_empty() && !content.ends_with('\n')).then(|| {
        if old.ends_with("\r\n") {
            "\r\n"
        } else {
            "\n"
        }
    });
    content.push_str(end.unwrap_or(""));
    if bom && !content.starts_with('\u{feff}') {
        content.insert(0, '\u{feff}');
    }
    let rel = fence::write_atomic(&ctx.root, path, content.as_bytes(), &ctx.imports)?;
    wrote(ctx, real, content.as_bytes(), true);
    mark(ctx, rel.clone());
    let ends = if crlf {
        "; wrote CRLF line ends, as the file had"
    } else {
        ""
    };
    let added = end.map_or("", |_| "; added the line end the file had");
    Ok(format!(
        "wrote {rel} ({} bytes){ends}{added}",
        content.len()
    ))
}

/// Read as text, at most `cap` bytes; more than that (even if the file grew after a size check) is refused.
fn read_capped(r: impl Read, cap: u64, path: &str) -> Result<String, String> {
    let mut text = String::new();
    r.take(cap + 1)
        .read_to_string(&mut text)
        .map_err(|e| format!("cannot read as text: {e}"))?;
    if text.len() as u64 > cap {
        return Err(format!(
            "refused: {path} is too large to edit (over {cap} bytes)"
        ));
    }
    Ok(text)
}

fn only_crlf(s: &str) -> bool {
    s.contains("\r\n") && s.matches('\n').count() == s.matches("\r\n").count()
}

/// `old` and `new` with the file's own line ends: read_file hides the \r of a CRLF file, so the model writes \n.
/// `old` is tried as given first, since a mixed-ending file may hold it with plain \n; when such a multi-line `old`
/// matches as given, that part of the file uses \n and `new` keeps \n too.
fn line_ends(text: &str, old: &str, new: &str) -> (String, String) {
    // every end in the file is CRLF: a match at a line break would otherwise split one
    if only_crlf(text) {
        let fix = |s: &str| s.replace("\r\n", "\n").replace('\n', "\r\n");
        return (fix(old), fix(new));
    }
    let crlf = text.contains("\r\n") && !old.contains('\r');
    let fix = |s: &str| {
        if crlf && !s.contains('\r') {
            s.replace('\n', "\r\n")
        } else {
            s.to_string()
        }
    };
    let as_given = text.matches(old).count() == 1;
    (
        if as_given { old.to_string() } else { fix(old) },
        if as_given && old.contains('\n') {
            new.to_string()
        } else {
            fix(new)
        },
    )
}

fn edit_file(ctx: &Ctx, path: &str, old: &str, new: &str) -> Result<String, String> {
    let _lock = edit_lock(ctx)?;
    let mut f = fence::open(&ctx.root, path)?;
    let text = read_capped(&mut f, MAX_TEXT_FILE, path)?;
    drop(f); // an open handle would keep the file from being replaced
    let real = fence::resolve(&ctx.root, path)?;
    if let Ok(Some(hash)) = text_hash(text.as_bytes()) {
        changed_since_read(ctx, &real, hash, path)?;
    }
    let (old, new) = &line_ends(&text, old, new);
    // every place it fits, the overlapping ones too: `}\n}\n` fits twice in three closing braces
    let n = if old.is_empty() {
        0
    } else {
        text.char_indices()
            .filter(|&(i, _)| text[i..].starts_with(old.as_str()))
            .count()
    };
    if n != 1 {
        return Err(format!(
            "refused: old must occur exactly once in {path}, found {n}"
        ));
    }
    let text = text.replacen(old, new, 1);
    let rel = fence::write_atomic(&ctx.root, path, text.as_bytes(), &ctx.imports)?;
    wrote(ctx, real, text.as_bytes(), false);
    mark(ctx, rel.clone());
    Ok(format!("edited {rel}"))
}

/// Windows argv rules (CommandLineToArgvW); `None` when the line cannot be split.
pub(crate) fn split_args(line: &str) -> Option<Vec<String>> {
    use std::os::windows::ffi::{OsStrExt, OsStringExt};
    use windows_sys::Win32::{Foundation::LocalFree, UI::Shell::CommandLineToArgvW};
    let w: Vec<u16> = std::ffi::OsStr::new(line)
        .encode_wide()
        .chain([0])
        .collect();
    let mut n = 0;
    let p = unsafe { CommandLineToArgvW(w.as_ptr(), &mut n) };
    if p.is_null() {
        return None;
    }
    let v = (0..usize::try_from(n).unwrap_or(0))
        .map(|i| unsafe {
            let a = *p.add(i);
            let len = (0..).take_while(|&k| *a.add(k) != 0).count();
            std::ffi::OsString::from_wide(std::slice::from_raw_parts(a, len))
                .to_string_lossy()
                .into_owned()
        })
        .collect();
    unsafe { LocalFree(p as _) };
    Some(v)
}

/// What `drain` kept of a stream: all of it, or its first and last bytes with `cut` bytes gone between them.
#[derive(Debug, PartialEq)]
pub(crate) struct Kept {
    head: Vec<u8>,
    tail: Vec<u8>,
    cut: usize,
}

impl Kept {
    /// The text in at most about `max` characters, its start and its end, with one note that counts all that is gone.
    pub(crate) fn text(&self, max: usize, decode: impl Fn(&[u8]) -> String) -> String {
        let decode = |b: &[u8]| plain(decode(b));
        if self.cut == 0 {
            return cut_ends(decode(&[&self.head[..], &self.tail].concat()), max);
        }
        let half = max / 2;
        let head: String = decode(&self.head).chars().take(half).collect();
        // the tail may start inside a UTF-8 character
        let from = self
            .tail
            .iter()
            .take(3)
            .take_while(|&&b| b & 0xC0 == 0x80)
            .count();
        let tail = decode(&self.tail[from..]);
        let skip = tail.chars().count().saturating_sub(half);
        let tail: String = tail.chars().skip(skip).collect();
        let total = self.head.len() + self.cut + self.tail.len();
        let gone = total.saturating_sub(head.len() + tail.len());
        format!("{head}\n[... {gone} bytes cut ...]\n{tail}")
    }
}

/// `s` without terminal escape sequences (ANSI, OSC): colours cost tokens, and a title or a link target is text the
/// owner does not see on a terminal. Everything else stays as it is, and so does the text of a sequence that never ends.
fn plain(s: String) -> String {
    if !s.contains(['\x1b', '\u{9b}', '\u{9d}']) {
        return s;
    }
    let c: Vec<char> = s.chars().collect();
    let mut out = String::with_capacity(s.len());
    let mut i = 0;
    // no string ends before this place: an earlier one looked that far, and looking again would be quadratic
    let mut endless = 0;
    while i < c.len() {
        let (kind, mut j) = match c[i] {
            '\x1b' => (c.get(i + 1).copied().unwrap_or(' '), i + 2),
            '\u{9b}' => ('[', i + 1),
            '\u{9d}' => (']', i + 1),
            x => {
                out.push(x);
                i += 1;
                continue;
            }
        };
        let skip = |mut j: usize, from: char, to: char| {
            while c.get(j).is_some_and(|x| (from..=to).contains(x)) {
                j += 1;
            }
            j
        };
        match kind {
            // CSI: parameters, intermediates, one final character
            '[' => {
                j = skip(skip(j, '0', '?'), ' ', '/');
                if c.get(j).is_some_and(|x| ('@'..='~').contains(x)) {
                    j += 1;
                }
            }
            // OSC, DCS, SOS, PM, APC: a string up to BEL or ST on the same line
            ']' | 'P' | 'X' | '^' | '_' => {
                let mut k = j.max(endless);
                while k < c.len() && c[k] != '\n' {
                    let st = c[k] == '\x1b' && c.get(k + 1) == Some(&'\\');
                    if st || matches!(c[k], '\x07' | '\u{9c}') {
                        j = k + 1 + usize::from(st);
                        break;
                    }
                    k += 1;
                }
                if k >= c.len() || c[k] == '\n' {
                    endless = k;
                }
            }
            // intermediates and a final character (`ESC ( B`)
            ' '..='/' => {
                j = skip(j - 1, ' ', '/');
                if c.get(j).is_some_and(|x| ('0'..='~').contains(x)) {
                    j += 1;
                }
            }
            '0'..='~' => {}
            // a lone ESC: what follows it is text
            _ => j = i + 1,
        }
        i = j.min(c.len());
    }
    out
}

pub(crate) fn lossy(b: &[u8]) -> String {
    String::from_utf8_lossy(b).into_owned()
}

/// Line by line: UTF-8, or text of the code page `page` (the console's OEM one, in which `cmd` writes its own messages
/// and names). A program and `cmd` around it write into one stream.
pub(crate) fn decode(b: &[u8], page: u32) -> String {
    b.split_inclusive(|&c| c == b'\n')
        .map(|line| decode_line(line, page))
        .collect()
}

fn decode_line(b: &[u8], page: u32) -> String {
    use windows_sys::Win32::Globalization::{MultiByteToWideChar, MB_ERR_INVALID_CHARS};
    match std::str::from_utf8(b) {
        Ok(s) => return s.to_owned(),
        // only an unfinished last character (a killed program): UTF-8 all the same
        Err(e) if e.error_len().is_none() => return lossy(b),
        Err(_) => {}
    }
    let Ok(len) = i32::try_from(b.len()) else {
        return lossy(b);
    };
    let mut wide = vec![0u16; b.len()]; // no code page makes more units than it has bytes
                                        // SAFETY: both pointers come with the length of their buffer.
    let n = unsafe {
        MultiByteToWideChar(
            page,
            MB_ERR_INVALID_CHARS,
            b.as_ptr(),
            len,
            wide.as_mut_ptr(),
            len,
        )
    };
    match usize::try_from(n) {
        Ok(n) if n > 0 => String::from_utf16_lossy(&wide[..n]),
        _ => lossy(b),
    }
}

/// Drain a pipe to its end so the child never blocks on a full pipe; keep only the first and the last 256 KB.
pub(crate) fn drain(mut r: impl Read + Send + 'static) -> std::sync::mpsc::Receiver<Kept> {
    const KEEP: usize = 1 << 18;
    let (tx, rx) = std::sync::mpsc::channel();
    std::thread::spawn(move || {
        let (mut head, mut tail, mut cut, mut buf) = (Vec::new(), Vec::new(), 0usize, [0u8; 8192]);
        while let Ok(n) = r.read(&mut buf) {
            if n == 0 {
                break;
            }
            let k = KEEP.saturating_sub(head.len()).min(n);
            head.extend_from_slice(&buf[..k]);
            tail.extend_from_slice(&buf[k..n]);
            if tail.len() > 2 * KEEP {
                cut += tail.len() - KEEP;
                tail.drain(..tail.len() - KEEP);
            }
        }
        let _ = tx.send(Kept { head, tail, cut });
    });
    rx
}

/// Both streams of a program, on one 2 s budget: a process that outlived its job may hold a pipe open. `None` is such
/// a stream, its output lost, which is not the same as no output.
pub(crate) fn collect(pipes: [std::sync::mpsc::Receiver<Kept>; 2]) -> [Option<Kept>; 2] {
    let until = Instant::now() + Duration::from_secs(2);
    pipes.map(|rx| {
        rx.recv_timeout(until.saturating_duration_since(Instant::now()))
            .ok()
    })
}

/// One Job object per command: closing it (or `kill`) ends the command and everything it started.
/// The engine itself sits in a kill-on-close job too (`contain_self`): a grandchild started in the moment between spawn
/// and the assignment below escapes this job's timeout kill, but not the engine's job, which ends it with the engine.
pub(crate) struct Job(windows_sys::Win32::Foundation::HANDLE);

impl Job {
    /// A new job that ends every process in it when its last handle closes.
    fn kill_on_close() -> Option<Job> {
        Job::with_limits(|_| {})
    }
    /// Kill-on-close, plus a cap on the memory of the whole tree and on the processes alive at once.
    pub(crate) fn limited(memory: usize, processes: u32) -> Option<Job> {
        use windows_sys::Win32::System::JobObjects::*;
        Job::with_limits(|info| {
            info.BasicLimitInformation.LimitFlags |= JOB_OBJECT_LIMIT_JOB_MEMORY
                | JOB_OBJECT_LIMIT_ACTIVE_PROCESS
                | JOB_OBJECT_LIMIT_DIE_ON_UNHANDLED_EXCEPTION;
            info.BasicLimitInformation.ActiveProcessLimit = processes;
            info.JobMemoryLimit = memory;
        })
    }
    fn with_limits(
        more: impl FnOnce(
            &mut windows_sys::Win32::System::JobObjects::JOBOBJECT_EXTENDED_LIMIT_INFORMATION,
        ),
    ) -> Option<Job> {
        use windows_sys::Win32::System::JobObjects::*;
        unsafe {
            let h = CreateJobObjectW(std::ptr::null(), std::ptr::null());
            if h.is_null() {
                return None;
            }
            let job = Job(h); // closes on the early return below
            let mut info: JOBOBJECT_EXTENDED_LIMIT_INFORMATION = std::mem::zeroed();
            info.BasicLimitInformation.LimitFlags = JOB_OBJECT_LIMIT_KILL_ON_JOB_CLOSE;
            more(&mut info);
            let set = SetInformationJobObject(
                h,
                JobObjectExtendedLimitInformation,
                &info as *const _ as _,
                std::mem::size_of_val(&info) as u32,
            );
            (set != 0).then_some(job)
        }
    }
    pub(crate) fn assign(&self, process: windows_sys::Win32::Foundation::HANDLE) -> bool {
        unsafe {
            windows_sys::Win32::System::JobObjects::AssignProcessToJobObject(self.0, process) != 0
        }
    }
    fn new(child: &std::process::Child) -> Option<Job> {
        use std::os::windows::io::AsRawHandle;
        let job = Job::kill_on_close()?;
        job.assign(child.as_raw_handle() as _).then_some(job)
    }
    pub(crate) fn kill(&self) {
        unsafe { windows_sys::Win32::System::JobObjects::TerminateJobObject(self.0, 1) };
    }
}

/// Puts the engine in a kill-on-close job of its own, so whatever a command starts is in a job from its first
/// instruction and ends with the engine at the latest. Nested in the job python put the engine in (Windows 8 and
/// later). Not fatal when it fails (a parent job that forbids it): the per-command job still holds.
pub fn contain_self() {
    if let Some(job) = Job::kill_on_close() {
        if job.assign(unsafe { windows_sys::Win32::System::Threading::GetCurrentProcess() }) {
            // Open for the engine's whole life: the handle closes at exit and ends what is left in the job.
            std::mem::forget(job);
        }
    }
}

impl Drop for Job {
    fn drop(&mut self) {
        unsafe { windows_sys::Win32::Foundation::CloseHandle(self.0) };
    }
}

/// Variables a build or test command needs: the system's own, the user's folders and the usual tool homes.
/// Everything else stays behind (a connection string, a cloud profile, a registry login), whatever its name.
const ENV_NAMES: &[&str] = &[
    "PATH",
    "PATHEXT",
    "SYSTEMROOT",
    "SYSTEMDRIVE",
    "WINDIR",
    "COMSPEC",
    "TEMP",
    "TMP",
    "TMPDIR",
    "USERPROFILE",
    "HOMEDRIVE",
    "HOMEPATH",
    "HOME",
    "APPDATA",
    "LOCALAPPDATA",
    "PROGRAMDATA",
    "ALLUSERSPROFILE",
    "PUBLIC",
    "PROGRAMFILES",
    "PROGRAMFILES(X86)",
    "PROGRAMW6432",
    "COMMONPROGRAMFILES",
    "COMMONPROGRAMFILES(X86)",
    "COMMONPROGRAMW6432",
    "NUMBER_OF_PROCESSORS",
    "OS",
    "USERNAME",
    "USERDOMAIN",
    "COMPUTERNAME",
    "PSMODULEPATH",
    "DRIVERDATA",
    "LANG",
    "LANGUAGE",
    "TERM",
    "NO_COLOR",
    "FORCE_COLOR",
    "CI",
    "TZ",
    "SHELL",
    "MSYSTEM",
    "INCLUDE",
    "LIB",
    "LIBPATH",
    "PLATFORM",
    "VIRTUAL_ENV",
    "PYTHONPATH",
    "PYTHONHOME",
    "PYTHONIOENCODING",
    "PYTHONUTF8",
    "JAVA_HOME",
    "GOPATH",
    "GOROOT",
    "GOCACHE",
    "GOMODCACHE",
    "GOFLAGS",
    "NODE_ENV",
    "PNPM_HOME",
    "RUSTFLAGS",
    "RUSTC",
    "RUSTC_WRAPPER",
    "RUSTDOCFLAGS",
    "RUST_BACKTRACE",
    // a proxy and its certificates (a URL with a login in it is dropped by `env_kept`)
    "HTTP_PROXY",
    "HTTPS_PROXY",
    "ALL_PROXY",
    "NO_PROXY",
    "SSL_CERT_FILE",
    "SSL_CERT_DIR",
    "REQUESTS_CA_BUNDLE",
    "CURL_CA_BUNDLE",
    "NODE_EXTRA_CA_CERTS",
    "GOPROXY",
    "GOPRIVATE",
    "GONOPROXY",
    "GONOSUMDB",
    "GOSUMDB",
    "GOTOOLCHAIN",
    "CGO_ENABLED",
    "ANDROID_HOME",
    "ANDROID_SDK_ROOT",
    "ANDROID_NDK_HOME",
    "CC",
    "CXX",
    "CFLAGS",
    "CXXFLAGS",
    "CPPFLAGS",
    "LDFLAGS",
    "PKG_CONFIG_PATH",
    "IFCPATH",
    "EXTERNAL_INCLUDE",
    "COMMANDPROMPTTYPE",
    "PREFERREDTOOLARCHITECTURE",
    "PROGRAMFILES(ARM)",
    "COMMONPROGRAMFILES(ARM)",
    "PYENV",
    "PYENV_ROOT",
    "PYENV_HOME",
];
const ENV_PREFIXES: &[&str] = &[
    "PROCESSOR_",
    "LC_",
    "CARGO_",
    "RUSTUP_",
    "DOTNET_",
    "NUGET_",
    "MSBUILD",
    // what the Visual Studio developer prompt sets (VSINSTALLDIR, VSCMD_*, VS170COMNTOOLS, VCINSTALLDIR, VCToolsVersion…), not VSCODE_*
    "VSINSTALLDIR",
    "VSCMD",
    "VS1",
    "VISUALSTUDIO",
    "VCINSTALLDIR",
    "VCTOOLS",
    "VCIDE",
    "WINDOWSSDK",
    "WINDOWSLIB",
    "UCRT",
    "UNIVERSALCRTSDK",
    "FRAMEWORK",
    "NETFXSDK",
    "EXTENSIONSDK",
    "DEVENVDIR",
    "__VSCMD",
    "CONDA_",
    "GRADLE_",
    "MAVEN_",
    "M2_",
    "CMAKE_",
    "VCPKG_",
    "SCCACHE_",
    "__DOTNET_",
    "VSSDK",
];
/// Never passed, even under a kept prefix (`CARGO_REGISTRY_TOKEN`, `NUGET_CREDENTIALPROVIDERS...`).
const ENV_DENY: &[&str] = &[
    "TOKEN",
    "KEY",
    "SECRET",
    "PASSWORD",
    "PASSWD",
    "EMAIL",
    "AUTH",
    "CREDENTIAL",
    "COOKIE",
    "PRIVATE",
    "ASKPASS", // a credential helper's channel (VS Code's git askpass), whatever prefix it hides under
    "IPC",
    "PWD",
    "SAS",
];

/// A URL with a login in it (`http://user:pass@proxy`, `sparse+https://token@host`): the part after `://` up to the
/// first `/`, `?`, `#`, separator or space holds an `@`. Without a scheme (`CARGO_HTTP_PROXY=user:pass@proxy:8080`) a
/// part is a login when a `:` comes before its `@`: `git@host` and `localhost,user@host` hold no password, and the `:`
/// of a drive (`C:\Users\a@b`, a folder of PATH) is none.
fn has_login(value: &str) -> bool {
    let host = |rest: &str| {
        rest.split(['/', '?', '#', ',', ';', ' ', '"', '\''])
            .next()
            .unwrap_or("")
            .to_owned()
    };
    value
        .split("://")
        .skip(1)
        .any(|rest| host(rest).contains('@'))
        || (!value.contains("://")
            && value.split([',', ';', ' ']).any(|part| {
                host(part).split_once('@').is_some_and(|(login, _)| {
                    let drive = login.as_bytes().get(1) == Some(&b':')
                        && matches!(login.as_bytes().get(2), Some(b'\\' | b'/'));
                    login.contains(':') && !drive
                })
            }))
}

/// A secret in a kept variable's value: a login in a URL, an Azure SAS signature (`VCPKG_BINARY_SOURCES`) or account
/// key (`SCCACHE_AZURE_CONNECTION_STRING`), a password in Java options (`MAVEN_OPTS=-Dhttp.proxyPassword=...`). The
/// words are not looked for in compiler flags (`CFLAGS=-DHAVE_SIG=1`), where they are macro names, not secrets.
fn secret_value(name: &str, value: &str) -> bool {
    let v = value.to_lowercase();
    has_login(value)
        || (!name.ends_with("FLAGS")
            && [
                "sig=",
                "password=",
                "passwd=",
                "pwd=",
                "token=",
                "secret=",
                "accountkey=",
                "sharedaccesssignature=",
            ]
            .iter()
            .any(|w| v.contains(w)))
}

/// Kept for a child: on the allow list, free of credential words in the name and of a secret in the value; nothing of
/// the session (ANTHROPIC_, CLAUDE).
pub fn env_kept(name: &str, value: &str) -> bool {
    let u = name.to_uppercase();
    (ENV_NAMES.contains(&u.as_str()) || ENV_PREFIXES.iter().any(|p| u.starts_with(p)))
        // GOPRIVATE is a list of module paths, no key
        && (u == "GOPRIVATE" || !ENV_DENY.iter().any(|w| u.contains(w)))
        && !u.starts_with("ANTHROPIC_")
        && !u.starts_with("CLAUDE")
        && !secret_value(&u, value)
}

/// A git key that names a secret (`github.token`, `sendemail.smtpPass`): a word of `ENV_DENY` or `pass` in it.
fn secret_key(key: &str) -> bool {
    // an author and an address are no secrets
    let k = key.to_uppercase().replace("AUTHOR.", "");
    k.contains("PASS") || ENV_DENY.iter().any(|w| *w != "EMAIL" && k.contains(w))
}

/// The GIT_CONFIG_* variables of a child: git runs the program a repository's own config names in `core.fsmonitor`, and
/// these win over that config. The session's own entries stay in front, but for one that holds a secret.
fn git_config(var: impl Fn(&str) -> Option<String>) -> Vec<(String, String)> {
    let count = var("GIT_CONFIG_COUNT")
        .and_then(|c| c.parse::<usize>().ok())
        .map_or(0, |c| c.min(1000));
    let mut pairs: Vec<(String, String)> = (0..count)
        .filter_map(|i| {
            Some((
                var(&format!("GIT_CONFIG_KEY_{i}"))?,
                var(&format!("GIT_CONFIG_VALUE_{i}"))?,
            ))
        })
        // an empty value holds no secret and switches something off (`credential.helper=`, the owner's stored login)
        .filter(|(k, v)| {
            !secret_value("", k)
                && (v.is_empty()
                    || (!k.to_lowercase().ends_with("extraheader")
                        && !secret_key(k)
                        && !secret_value("", v)))
        })
        .collect();
    for k in ["core.fsmonitor", "core.untrackedCache"] {
        pairs.push((k.into(), "false".into()));
    }
    let mut out = vec![("GIT_CONFIG_COUNT".to_string(), pairs.len().to_string())];
    for (i, (k, v)) in pairs.into_iter().enumerate() {
        out.push((format!("GIT_CONFIG_KEY_{i}"), k));
        out.push((format!("GIT_CONFIG_VALUE_{i}"), v));
    }
    out
}

/// A child gets only the variables `env_kept` allows.
pub fn clean_env(c: &mut std::process::Command) {
    c.env_clear();
    for (k, v) in std::env::vars_os() {
        if env_kept(&k.to_string_lossy(), &v.to_string_lossy()) {
            c.env(k, v);
        }
    }
    // cmd.exe (an npm shim, `npm run`) looks for a bare program name in the current folder, the project root, before
    // PATH; with this set it does not (shortcut: honoured by cmd.exe and CreateProcess callers that ask Windows).
    c.env("NoDefaultCurrentDirectoryInExePath", "1");
    c.envs(git_config(|n| std::env::var(n).ok()));
}

/// Size and modification time (a folder: presence only) of each watched path, by its path below the root.
pub type Print = BTreeMap<String, (u64, Option<SystemTime>)>;

/// Entries a print may look at, and its time: a print cut short is no print, since half of one would show changes
/// that are not there.
const PRINT_ENTRIES: usize = 200_000;
const PRINT_SECONDS: u64 = 3;

/// Every path under the root that steers Claude Code, an editor, CI or a build tool, or holds a secret (a folder by
/// `is_secret_dir`, as the fence hides it), and every program or script at the root, with its size and time. A command runs
/// project code, which the write fence does not cover, so `run_command` compares prints taken around it. Links are
/// listed, never followed; `skip_dir` folders are left out, inside a watched folder too; of `.git` only `config` and
/// `hooks/` count, of `.hg` only `hgrc`, the parts that run code (the rest changes with any git or hg command). Files that
/// CLAUDE.md imports count too.
/// `None` when the walk was cut short by `max` entries or by `until`.
pub fn fingerprint(
    root: &Path,
    max: usize,
    until: Instant,
    imports: &fence::Imports,
) -> Option<Print> {
    let mut out = Print::new();
    let mut left = max;
    if !print_walk(root, "", false, &mut out, &mut left, until) {
        return None;
    }
    // what CLAUDE.md imports is memory too, whatever its name
    for p in fence::imports_of(imports, root).iter() {
        if let Ok(m) = std::fs::symlink_metadata(root.join(p)) {
            out.insert(p.clone(), stamp(&m));
        }
    }
    Some(out)
}

fn print_walk(
    dir: &Path,
    rel: &str,
    watched: bool,
    out: &mut Print,
    left: &mut usize,
    until: Instant,
) -> bool {
    let Some((entries, names)) = read_entries(dir) else {
        return true;
    };
    for (e, name) in entries.iter().zip(&names) {
        if *left == 0 || Instant::now() >= until {
            return false;
        }
        *left -= 1;
        let Ok(t) = e.file_type() else { continue };
        let path = if rel.is_empty() {
            name.clone()
        } else {
            format!("{rel}/{name}")
        };
        // of a repository folder only the parts that run code or hold credentials; the rest changes with any git or hg command
        let repo: &[(&str, bool)] = match name.to_lowercase().as_str() {
            ".git" => &[("config", false), ("hooks", true)],
            ".hg" => &[("hgrc", false)],
            _ => &[],
        };
        if !watched && t.is_dir() && !repo.is_empty() {
            for &(sub, deep) in repo {
                let p = e.path().join(sub);
                if let Ok(m) = std::fs::symlink_metadata(&p) {
                    out.insert(format!("{path}/{sub}"), stamp(&m));
                    if deep
                        && m.is_dir()
                        && !print_walk(&p, &format!("{path}/{sub}"), true, out, left, until)
                    {
                        return false;
                    }
                }
            }
            continue;
        }
        // installed packages and build output are no secret, inside a watched folder too (`SecretsManager/bin`)
        if t.is_dir() && skip_dir(name, &names) {
            continue;
        }
        let hit = watched
            || fence::is_control_name(name)
            || fence::is_secret_entry(name, t.is_dir())
            || fence::is_docker_config(Path::new(&path))
            || (rel.is_empty() && fence::is_runnable_name(name));
        if hit {
            if let Ok(m) = e.metadata() {
                out.insert(path.clone(), stamp(&m));
            }
        }
        if t.is_dir() && !print_walk(&e.path(), &path, hit, out, left, until) {
            return false;
        }
    }
    true
}

/// A folder's entries and their names (`skip_dir` needs the siblings); `None` when it cannot be read.
fn read_entries(dir: &Path) -> Option<(Vec<std::fs::DirEntry>, Vec<String>)> {
    let entries: Vec<_> = std::fs::read_dir(dir).ok()?.flatten().collect();
    let names = entries
        .iter()
        .map(|e| e.file_name().to_string_lossy().into_owned())
        .collect();
    Some((entries, names))
}

/// A file's size and time; a folder only shows that it is there (its time changes with any temp file inside).
fn stamp(m: &std::fs::Metadata) -> (u64, Option<SystemTime>) {
    if m.is_dir() {
        (0, None)
    } else {
        (m.len(), m.modified().ok())
    }
}

/// Paths added, removed or changed from `a` to `b`, sorted.
pub fn print_diff(a: &Print, b: &Print) -> Vec<String> {
    let mut v: Vec<String> = a
        .iter()
        .filter(|(k, x)| b.get(*k) != Some(x))
        .map(|(k, _)| k.clone())
        .chain(b.keys().filter(|k| !a.contains_key(*k)).cloned())
        .collect();
    v.sort();
    v
}

fn take_print(ctx: &Ctx, t: Duration) -> Option<Print> {
    fingerprint(
        &ctx.root,
        ctx.print_entries,
        Instant::now() + t,
        &ctx.imports,
    )
}

/// Runs an allowed command; afterwards the watched files (`fingerprint`) are compared with the print taken before it
/// (or after the coder's previous command), and a change goes first into the result and into `control_changed`.
fn run_command(ctx: &Ctx, command: &str, max: usize) -> Result<String, String> {
    // Exact string equality with a command the task named; nothing is parsed before that.
    // An empty line is refused: CommandLineToArgvW would return the engine's own exe for it.
    if command.trim().is_empty() || !ctx.commands.iter().any(|c| c == command) {
        return Err("refused: not one of the allowed commands".into());
    }
    let full = Duration::from_secs(PRINT_SECONDS);
    let before = ctx
        .print
        .borrow_mut()
        .take()
        .or_else(|| take_print(ctx, ctx.deadline.left().min(full)));
    let out = run_watched(ctx, command);
    *ctx.imports.borrow_mut() = None;
    // its own time whatever the run has left: a command killed at the time limit is the one to look at
    let after = take_print(ctx, full);
    let warn = match (&before, &after) {
        (Some(a), Some(b)) => {
            let ch = print_diff(a, b);
            let mut all = ctx.control_changed.borrow_mut();
            for p in &ch {
                if !all.contains(p) && all.len() < 100 {
                    all.push(p.clone());
                }
            }
            match ch.len() {
                0 => String::new(),
                n => format!(
                    "warning: files that steer Claude Code, an editor, CI or a build tool, or secret files, changed while commands ran (the owner is told): {}{}\n",
                    ch.iter().take(20).cloned().collect::<Vec<_>>().join(", "),
                    if n > 20 { format!(" and {} more", n - 20) } else { String::new() }
                ),
            }
        }
        // a print cut short: too many files, or the run's time nearly spent
        _ => {
            ctx.unchecked.set(ctx.unchecked.get() || out.is_ok());
            "note: the files that steer Claude Code, an editor, CI or a build tool could not all be checked around this command (too many files or too little time left)\n".into()
        }
    };
    *ctx.print.borrow_mut() = after;
    // each stream is cut here, once the warning's length is known, so `call` never cuts the end of stderr
    let each = (max.saturating_sub(warn.chars().count()) / 2).saturating_sub(64);
    // cmd and most Windows tools write in the console code page
    let page = unsafe { windows_sys::Win32::Globalization::GetOEMCP() };
    out.map(|(head, o, e)| {
        let [o, e] = [o, e].map(|s| match s {
            Some(s) => s.text(each, |b| decode(b, page)),
            None => "[output lost: the pipe stayed open]".into(),
        });
        format!("{warn}{head}\nstdout:\n{o}\nstderr:\n{e}")
    })
    .map_err(|e| warn + &e)
}

/// What to add to the error of a program `arg0` (started as `prog`) that did not start: with no shell, Windows adds no `.bat` or `.cmd`
/// to a name (`.\gradlew` is the sh script of Gradle, or nothing), and std looks a bare name up as `.exe` only. A name with an
/// extension needs none.
fn start_hint(arg0: &str, prog: &Path, not_found: bool, is_file: impl Fn(&Path) -> bool) -> String {
    if Path::new(arg0).extension().is_some() {
        return String::new();
    }
    if !arg0.contains(['/', '\\']) {
        return if not_found {
            "; a bare name is looked up as .exe only, write the full name, e.g. npm.cmd".into()
        } else {
            String::new()
        };
    }
    // the sh script beside the .bat fails as no Win32 program, not as a missing file: any error
    match ["bat", "cmd"].into_iter().find(|e| is_file(&prog.with_extension(e))) {
        Some(e) => format!("; with no shell .bat and .cmd are not added to a name, the command must name {arg0}.{e}"),
        None => "; with no shell .bat and .cmd are not added to a name, write the program with its extension".into(),
    }
}

fn is_unc(p: &Path) -> bool {
    let p = p.to_string_lossy().replace('/', "\\");
    p.starts_with(r"\\") && (!p.starts_with(r"\\?\") || p.starts_with(r"\\?\UNC\"))
}

/// Run by cmd.exe: itself, or a batch file, which Windows starts through it.
fn needs_cmd(arg0: &str) -> bool {
    let p = arg0.trim_end_matches(['.', ' ']).to_lowercase();
    let name = p.rsplit(['/', '\\']).next().unwrap_or("");
    name == "cmd" || name == "cmd.exe" || name.ends_with(".cmd") || name.ends_with(".bat")
}

/// The head line (exit code or kill) and the two streams, uncut; `None` is a lost one.
fn run_watched(ctx: &Ctx, command: &str) -> Result<(String, Option<Kept>, Option<Kept>), String> {
    let argv = split_args(command)
        .filter(|a| !a.is_empty())
        .ok_or("refused: cannot split the command into arguments")?;
    let left = ctx
        .deadline
        .cap(u64::MAX / 4)
        .map_err(|_| note(Some("time limit")))?;
    if is_unc(&ctx.given) && needs_cmd(&argv[0]) {
        return Err("refused: the project is on a network path (\\\\server\\...), where cmd.exe and .cmd or .bat files cannot run: they would work in C:\\Windows".into());
    }
    // A relative program with a separator means "below the project", not "below the engine's own folder".
    let prog = if Path::new(&argv[0]).is_relative() && argv[0].contains(['/', '\\']) {
        ctx.given.join(&argv[0])
    } else {
        PathBuf::from(&argv[0])
    };
    let mut cmd = std::process::Command::new(&prog);
    cmd.args(&argv[1..]).current_dir(&ctx.given);
    clean_env(&mut cmd);
    // a Python script prints past the console code page
    cmd.env("PYTHONUTF8", "1");
    let mut child = cmd
        .stdin(std::process::Stdio::null())
        .stdout(std::process::Stdio::piped())
        .stderr(std::process::Stdio::piped())
        .spawn()
        .map_err(|e| {
            // Windows starts no program in a folder of 260 characters or more, long paths switched on or not
            if ctx.given.as_os_str().len() >= 258 {
                return "cannot start the command: the path of the project folder is too long for Windows (260 characters), so no command can run in it".into();
            }
            // .cmd/.bat go through std's own safe quoting, which refuses what it cannot quote
            let not_found = e.kind() == std::io::ErrorKind::NotFound;
            let hint = start_hint(&argv[0], &prog, not_found, |p| p.is_file());
            format!("cannot start the command: {e}{hint}")
        })?;
    let Some(job) = Job::new(&child) else {
        let _ = child.kill(); // fail closed: without a job a timeout would leave grandchildren running
        let _ = child.wait();
        return Err("refused: cannot set up a job object to contain the command".into());
    };
    let (out, err) = (
        drain(child.stdout.take().unwrap()),
        drain(child.stderr.take().unwrap()),
    );
    let end = std::time::Instant::now() + left;
    let status = loop {
        if let Some(s) = child.try_wait().map_err(|e| format!("cannot wait: {e}"))? {
            break Some(s);
        }
        if std::time::Instant::now() >= end {
            job.kill();
            let _ = child.kill();
            let _ = child.wait();
            break None;
        }
        std::thread::sleep(std::time::Duration::from_millis(20));
    };
    // Dropping the job also ends anything the command left running.
    drop(job);
    let [out, err] = collect([out, err]);
    let code = status.and_then(|s| s.code()).unwrap_or(-1);
    ctx.ran.borrow_mut().push(CommandRun {
        command: command.into(),
        exit_code: code,
        killed: status.is_none(),
    });
    let head = if status.is_none() {
        "killed: time limit reached".to_string()
    } else {
        format!("exit code: {code}")
    };
    Ok((head, out, err))
}

pub const MAX_ENTRIES: usize = 20_000;
const MAX_LINE: usize = 500;
/// The largest file grep searches and edit_file changes.
const MAX_TEXT_FILE: u64 = 1_000_000;

/// Folders of installed packages or build output, not the project's own code: walking them only spends the deadline.
/// `target` beside Cargo.toml or pom.xml and `bin`/`obj` beside a .NET project file; the others anywhere.
pub fn skip_dir(name: &str, siblings: &[String]) -> bool {
    let has = |f: fn(&str) -> bool| siblings.iter().any(|s| f(&s.to_lowercase()));
    match name.to_lowercase().as_str() {
        "node_modules" | ".venv" | "venv" | "__pycache__" => true,
        "target" => has(|s| s == "cargo.toml" || s == "pom.xml"),
        "bin" | "obj" => has(|s| {
            [".csproj", ".fsproj", ".vbproj"]
                .iter()
                .any(|e| s.ends_with(e))
        }),
        _ => false,
    }
}

/// Matching files under the root as forward-slash relative paths; secrets, `skip_dir` folders and links are
/// skipped silently. The cap counts matches only. Stops at the cap or the deadline and says why in `stop`.
#[allow(clippy::too_many_arguments)]
fn walk(
    dir: &Path,
    root: &Path,
    out: &mut Vec<String>,
    dl: &Deadline,
    max: usize,
    stop: &mut Option<&'static str>,
    hit: &impl Fn(&str) -> bool,
    hidden: &mut usize,
) {
    let Some((entries, names)) = read_entries(dir) else {
        return;
    };
    for (e, name) in entries.iter().zip(&names) {
        if stop.is_some() {
            return;
        }
        if out.len() >= max {
            *stop = Some("file limit");
            return;
        }
        if dl.expired() {
            *stop = Some("time limit");
            return;
        }
        let Ok(t) = e.file_type() else { continue };
        let p = e.path();
        if fence::is_secret_entry(name, t.is_dir())
            || p.strip_prefix(root).is_ok_and(fence::is_docker_config)
        {
            // the repository's own folder is no news to anyone
            *hidden += usize::from(!name.eq_ignore_ascii_case(".git"));
            continue;
        }
        if t.is_dir() {
            // Claude Code keeps its worktrees there: each is another copy of the project
            let copies = name.eq_ignore_ascii_case("worktrees")
                && dir
                    .file_name()
                    .is_some_and(|d| d.eq_ignore_ascii_case(".claude"));
            if !copies && !skip_dir(name, &names) {
                walk(&p, root, out, dl, max, stop, hit, hidden);
            }
        } else if t.is_file() {
            if let Ok(r) = p.strip_prefix(root) {
                let r = r.to_string_lossy().replace('\\', "/");
                if hit(&r) {
                    out.push(r);
                }
            }
        }
    }
}

/// Matching files and, when the walk was cut short, why.
/// A pattern without `/` (`*.rs`) matches the file name at any depth; with `/` it matches the whole path.
/// `a.{ts,tsx}` is `a.ts` and `a.tsx`: models write braces, which `glob` does not know. One level, no nesting.
fn braces(p: &str) -> Vec<String> {
    for (open, _) in p.match_indices('{') {
        let Some(len) = p[open + 1..].find('}') else {
            break;
        };
        let (inner, rest) = (&p[open + 1..open + 1 + len], &p[open + len + 2..]);
        if inner.contains(',') {
            let rest = braces(rest);
            return inner
                .split(',')
                .flat_map(|a| rest.iter().map(move |r| format!("{}{a}{r}", &p[..open])))
                .take(64)
                .collect();
        }
    }
    vec![p.into()]
}

/// The model's glob as patterns, each with whether it matches the file name alone. `./` goes; a folder means what is in it.
fn patterns(root: &Path, glob: &str) -> Result<Vec<(glob::Pattern, bool)>, String> {
    let mut g = glob;
    while let Some(rest) = g.strip_prefix("./").or_else(|| g.strip_prefix(".\\")) {
        g = rest;
    }
    let dir = g.trim_end_matches(['/', '\\']);
    let inside = Path::new(dir)
        .components()
        .all(|c| matches!(c, std::path::Component::Normal(_)));
    let g = if dir.is_empty() || dir == "." {
        "**/*".into()
    } else if inside && !dir.contains(['*', '?', '[', '{']) && root.join(dir).is_dir() {
        format!("{}/**/*", dir.replace('\\', "/"))
    } else {
        g.to_string()
    };
    braces(&g)
        .iter()
        .map(|p| {
            let by_name = !p.contains(['/', '\\']);
            glob::Pattern::new(p)
                .map(|p| (p, by_name))
                .map_err(|e| format!("bad glob: {e}"))
        })
        .collect()
}

fn files(ctx: &Ctx, glob: Option<&str>) -> Result<(Vec<String>, String), String> {
    let pats = glob.map(|g| patterns(&ctx.root, g)).transpose()?;
    // Windows file names ignore case: `*.CS` finds `a.cs`.
    let opts = glob::MatchOptions {
        require_literal_separator: true,
        case_sensitive: false,
        ..Default::default()
    };
    let hit = |f: &str| {
        pats.as_ref().is_none_or(|pats| {
            pats.iter().any(|(p, by_name)| {
                p.matches_with(
                    if *by_name {
                        f.rsplit('/').next().unwrap_or(f)
                    } else {
                        f
                    },
                    opts,
                )
            })
        })
    };
    let (mut all, mut stop, mut hidden) = (Vec::new(), None, 0);
    walk(
        &ctx.root,
        &ctx.root,
        &mut all,
        &ctx.deadline,
        ctx.max_entries,
        &mut stop,
        &hit,
        &mut hidden,
    );
    all.sort();
    Ok((all, note(stop) + &hidden_note(hidden)))
}

/// Without it the model reports "not found" about what it was not shown.
fn hidden_note(n: usize) -> String {
    if n == 0 {
        return String::new();
    }
    format!("[hidden by their names, neither listed nor searched: {n} files or folders; say so in your answer]\n")
}

fn note(stop: Option<&str>) -> String {
    // Goes first: `cut` keeps the start of the result, so a note at the end would never reach the model.
    stop.map(|s| format!("[stopped: {s} reached, result incomplete]\n"))
        .unwrap_or_default()
}

fn list_files(ctx: &Ctx, pattern: &str) -> Result<String, String> {
    let (f, notes) = files(ctx, Some(pattern))?;
    let none = if f.is_empty() {
        "No file matches this pattern."
    } else {
        ""
    };
    Ok(notes + none + &f.join("\n"))
}

fn grep(ctx: &Ctx, pattern: &str, glob: Option<&str>) -> Result<String, String> {
    let re = regex::Regex::new(pattern).map_err(|e| format!("bad regex: {e}"))?;
    let (list, mut head) = files(ctx, glob)?;
    if list.is_empty() {
        return Ok(head + "No file matches this pattern.");
    }
    let mut hits = Vec::new();
    let (mut searched, mut big, mut full) = (0usize, Vec::new(), false);
    'f: for f in list {
        if ctx.deadline.expired() {
            head.insert_str(0, &note(Some("time limit")));
            break;
        }
        // Opened through the fence, so a link swapped in after the walk is refused; big files are skipped.
        let Ok(file) = fence::open(&ctx.root, &f) else {
            continue;
        };
        let Ok(meta) = file.metadata() else { continue };
        if meta.len() > MAX_TEXT_FILE {
            big.push(f);
            continue;
        }
        let mut b = Vec::new();
        if file.take(MAX_TEXT_FILE).read_to_end(&mut b).is_err() {
            continue;
        }
        searched += 1;
        for (i, l) in String::from_utf8_lossy(&b).lines().enumerate() {
            if re.is_match(l) {
                let cut = l.char_indices().nth(MAX_LINE).map(|(k, _)| &l[..k]);
                hits.push(format!(
                    "{f}:{}:{}{}",
                    i + 1,
                    cut.unwrap_or(l),
                    if cut.is_some() {
                        " [line cut at 500 characters]"
                    } else {
                        ""
                    }
                ));
                if hits.len() >= 200 {
                    full = true;
                    break 'f;
                }
            }
        }
    }
    // the notes go first: `cut` keeps the start
    if full {
        head += "[stopped at 200 matches, there may be more]\n";
    }
    if !big.is_empty() {
        let names = big.iter().take(10).cloned().collect::<Vec<_>>().join(", ");
        head += &format!("[not searched, over 1 MB ({}): {names}]\n", big.len());
    }
    if hits.is_empty() {
        return Ok(format!("{head}no matches in {searched} files"));
    }
    Ok(head + &hits.join("\n"))
}

#[cfg(test)]
mod tests {
    use super::*;
    /// A print that walks for the imports itself.
    fn fingerprint(root: &Path, max: usize, until: Instant) -> Option<Print> {
        super::fingerprint(root, max, until, &Default::default())
    }

    #[test]
    fn run_command_lists_the_commands_as_written() {
        let cmds = vec![
            r"node_modules\.bin\tsc.cmd".to_string(),
            "python -c \"x\"".into(),
        ];
        let d = defs("coder", &cmds);
        let run = d
            .as_array()
            .unwrap()
            .iter()
            .find(|t| t["function"]["name"] == "run_command");
        assert_eq!(
            run.unwrap()["function"]["parameters"]["properties"]["command"]["enum"],
            json!(cmds)
        );
        // no command allowed: no run_command to call
        assert!(!defs("coder", &[]).to_string().contains("run_command"));
        assert!(!defs("scout", &cmds).to_string().contains("run_command"));
        // a command named twice is one item
        let twice = [cmds.clone(), cmds.clone()].concat();
        let d = defs("coder", &twice);
        assert_eq!(
            d.as_array().unwrap().last().unwrap()["function"]["parameters"]["properties"]
                ["command"]["enum"],
            json!(cmds)
        );
    }
    #[test]
    fn write_file_keeps_the_last_line_end_of_the_file_it_replaces() {
        let t = crate::testutil::tmp("lastline");
        let root = crate::fence::canon_root(&t.0.to_string_lossy()).unwrap();
        let ctx = Ctx::new(root, 1000, Deadline::new(60), MAX_ENTRIES, true, vec![]);
        // (the old file, or none; the content sent; what lands on disk)
        for (old, new, want) in [
            (Some("a\n"), "b", "b\n"),
            (Some("a\r\n"), "b", "b\r\n"),
            (Some("a\n"), "b\n", "b\n"),
            // every line of the old file ends in CRLF: so does the new content
            (Some("a\r\n"), "b\n", "b\r\n"),
            (Some("a\r\nb"), "x\ny", "x\r\ny"),
            (Some("a\r\nb\r\n"), "x\ny", "x\r\ny\r\n"),
            // a mixed file, or content with its own \r: as given
            (Some("a\r\nb\n"), "x\ny\n", "x\ny\n"),
            (Some("a\r\n"), "x\r\ny\n", "x\r\ny\n"),
            (Some("a"), "b", "b"),
            (Some("a"), "b\n", "b\n"),
            (Some("a\n"), "", ""),
            (Some(""), "b", "b"),
            (None, "b", "b"),
        ] {
            let f = t.0.join("f.txt");
            let _ = std::fs::remove_file(&f);
            if let Some(old) = old {
                std::fs::write(&f, old).unwrap();
            }
            let args = json!({"path": "f.txt", "content": new});
            call(&ctx, "read_file", &json!({"path": "f.txt"}), 1000);
            let said = call(&ctx, "write_file", &args, 1000);
            assert_eq!(
                std::fs::read_to_string(&f).unwrap(),
                want,
                "{old:?} {new:?}"
            );
            assert_eq!(said.contains("line end"), want != new, "{said}");
            assert!(said.contains(&format!("({} bytes)", want.len())), "{said}");
        }
    }
    #[test]
    fn no_edit_while_another_run_holds_the_lock_of_the_project() {
        let t = crate::testutil::tmp("editlock");
        std::fs::write(t.0.join("a.txt"), "a").unwrap();
        let root = crate::fence::canon_root(&t.0.to_string_lossy()).unwrap();
        let ctx = Ctx::new(root, 1000, Deadline::new(60), MAX_ENTRIES, true, vec![]);
        let args = json!({"path": "a.txt", "old": "a", "new": "b"});
        let held = edit_lock(&ctx).unwrap();
        assert!(call(&ctx, "edit_file", &args, 1000).contains("another run"));
        drop(held);
        assert_eq!(call(&ctx, "edit_file", &args, 1000), "edited a.txt");
    }
    #[test]
    fn a_print_cut_short_is_told_to_the_owner() {
        let _spawn = crate::testutil::spawning();
        let t = crate::testutil::tmp("unchecked");
        std::fs::write(t.0.join("a.txt"), "a").unwrap();
        let root = crate::fence::canon_root(&t.0.to_string_lossy()).unwrap();
        let cmd = "cmd /c exit".to_string();
        let mut ctx = Ctx::new(
            root,
            1000,
            Deadline::new(60),
            MAX_ENTRIES,
            true,
            vec![cmd.clone()],
        );
        call(&ctx, "run_command", &json!({"command": cmd}), 1000);
        assert!(!ctx.unchecked.get());
        ctx.print_entries = 0;
        call(&ctx, "run_command", &json!({"command": cmd}), 1000);
        assert!(ctx.unchecked.get());
    }
    #[test]
    fn a_project_on_a_network_path_runs_nothing_through_cmd() {
        let t = crate::testutil::tmp("unc");
        let root = crate::fence::canon_root(&t.0.to_string_lossy()).unwrap();
        let cmds: Vec<String> = [
            "cmd /c echo x",
            "CMD.EXE /c echo x",
            r".\build.BAT",
            "npm.cmd test",
        ]
        .map(String::from)
        .to_vec();
        let mut ctx = Ctx::new(
            root,
            1000,
            Deadline::new(60),
            MAX_ENTRIES,
            true,
            cmds.clone(),
        );
        ctx.given = r"\\server\share\proj".into();
        for c in &cmds {
            let said = call(&ctx, "run_command", &json!({"command": c}), 1000);
            assert!(said.contains("network path"), "{c}: {said}");
        }
        assert!(ctx.ran.borrow().is_empty());
        for (p, unc) in [
            (r"Z:\proj", false),
            (r"\\?\C:\proj", false),
            (r"\\?\UNC\s\p", true),
            ("//s/p", true),
        ] {
            assert_eq!(is_unc(Path::new(p)), unc, "{p}");
        }
    }
    #[test]
    fn a_crlf_file_keeps_its_line_ends_when_old_starts_with_a_break() {
        for (old, new, want) in [
            ("\ntwo", "\nnew\ntwo", "one\r\nnew\r\ntwo\r\nthree\r\n"),
            ("\ntwo", "", "one\r\nthree\r\n"),
        ] {
            let text = "one\r\ntwo\r\nthree\r\n";
            let (old, new) = line_ends(text, old, new);
            assert_eq!(text.replacen(&old, &new, 1), want);
        }
    }
    #[test]
    fn line_ends_follow_the_matched_part() {
        let le = |t: &str, o: &str, n: &str| line_ends(t, o, n);
        // CRLF file, LF old: both get CRLF
        assert_eq!(
            le("a\r\nb\r\n", "a\nb", "x\ny"),
            ("a\r\nb".into(), "x\r\ny".into())
        );
        // a one-line old says nothing of the part's ends: new follows the file
        assert_eq!(le("a\r\nb\r\n", "a", "x\ny"), ("a".into(), "x\r\ny".into()));
        // mixed file, LF old found as given: new keeps LF
        assert_eq!(
            le("a\nb\r\nc\n", "a\nb", "x\ny"),
            ("a\nb".into(), "x\ny".into())
        );
        // LF file: nothing changes
        assert_eq!(le("a\nb\n", "a\nb", "x\ny"), ("a\nb".into(), "x\ny".into()));
    }
    #[test]
    fn write_file_needs_the_whole_file_seen() {
        let d = tmp("part");
        std::fs::write(d.0.join("a.txt"), "x\n".repeat(30)).unwrap();
        let mut ctx = ctx(&d, 1000, 60, MAX_ENTRIES);
        ctx.coder = true;
        let read = |a: Value, max| call(&ctx, "read_file", &a, max);
        let write = || {
            let args = json!({"path": "a.txt", "content": "x\n".repeat(30)});
            call(&ctx, "write_file", &args, 1000)
        };
        let refused = |why: &str| {
            let said = write();
            assert!(said.contains("only a part"), "{why}: {said}");
        };
        read(json!({"path": "a.txt", "limit": 5}), 1000);
        refused("the first lines");
        read(json!({"path": "a.txt", "offset": 11}), 1000);
        refused("a gap");
        read(json!({"path": "a.txt"}), 20);
        refused("a cut result");
        let edit = json!({"path": "a.txt", "old": "x\n".repeat(30), "new": "x\n".repeat(30)});
        call(&ctx, "edit_file", &edit, 1000);
        refused("an edit shows nothing");
        read(json!({"path": "a.txt", "limit": 10}), 1000);
        read(json!({"path": "a.txt", "offset": 11, "limit": 20}), 1000);
        assert!(write().starts_with("wrote"), "two reads cover it");
        assert!(write().starts_with("wrote"), "what it wrote it knows");
    }
    #[test]
    fn read_capped_stops_at_the_cap() {
        assert_eq!(read_capped(&b"abc"[..], 3, "a.txt").unwrap(), "abc");
        assert!(read_capped(&b"abcd"[..], 3, "a.txt")
            .unwrap_err()
            .contains("a.txt is too large"));
    }
    use crate::testutil::{tmp, Tmp};
    fn ctx(d: &Tmp, chars: usize, secs: u64, max_entries: usize) -> Ctx {
        Ctx::new(
            fence::canon_root(d.0.to_str().unwrap()).unwrap(),
            chars,
            Deadline::new(secs),
            max_entries,
            false,
            vec![],
        )
    }
    #[test]
    fn spent_deadline_stops_tools_with_a_note() {
        let d = tmp("dl");
        std::fs::write(d.0.join("a.txt"), "hit\n").unwrap();
        let ctx = ctx(&d, 1000, 0, MAX_ENTRIES);
        for (n, a) in [
            ("list_files", json!({"pattern": "*"})),
            ("grep", json!({"pattern": "hit"})),
            ("read_file", json!({"path": "a.txt"})),
        ] {
            let r = call(&ctx, n, &a, usize::MAX);
            assert!(r.contains("[stopped: time limit"), "{n}: {r}");
        }
    }
    #[test]
    fn entry_cap_note_survives_the_cut() {
        // The cap is lowered to 5 entries (the real one is 20 000); result_chars is far smaller than the file list.
        let d = tmp("cap");
        for i in 0..50 {
            std::fs::write(d.0.join(format!("a-long-file-name-{i:03}.txt")), "hit\n").unwrap();
        }
        let ctx = ctx(&d, 60, 60, 5);
        for (n, a) in [
            ("list_files", json!({"pattern": "*"})),
            ("grep", json!({"pattern": "hit"})),
        ] {
            let r = call(&ctx, n, &a, usize::MAX);
            assert!(r.starts_with("[stopped: file limit reached"), "{n}: {r}");
        }
    }
    #[test]
    fn cap_counts_only_matches_and_skips_node_modules() {
        let d = tmp("capm");
        std::fs::create_dir_all(d.0.join("node_modules")).unwrap();
        std::fs::create_dir_all(d.0.join("src")).unwrap();
        for i in 0..10 {
            std::fs::write(d.0.join(format!("node_modules/n{i}.rs")), "").unwrap();
            std::fs::write(d.0.join(format!("a-{i}.txt")), "").unwrap();
        }
        std::fs::write(d.0.join("src/x.rs"), "").unwrap();
        let ctx = ctx(&d, 1000, 60, 5);
        let r = call(&ctx, "list_files", &json!({"pattern": "*.rs"}), usize::MAX);
        assert_eq!(r, "src/x.rs");
    }
    #[test]
    fn a_program_that_does_not_start_is_told_how_to_name_it() {
        let bat = |p: &Path| p == Path::new("C:/p/gradlew.bat");
        assert_eq!(
            start_hint("./gradlew", Path::new("C:/p/gradlew"), false, bat),
            "; with no shell .bat and .cmd are not added to a name, the command must name ./gradlew.bat"
        );
        assert!(start_hint("./mvnw", Path::new("C:/p/mvnw"), true, bat)
            .ends_with("write the program with its extension"));
        assert!(start_hint("npm", Path::new("npm"), true, bat).contains("npm.cmd"));
        assert_eq!(start_hint("npm", Path::new("npm"), false, bat), "");
        assert_eq!(
            start_hint("./gradlew.bat", Path::new("C:/p/gradlew.bat"), true, bat),
            ""
        );
        assert_eq!(
            start_hint("cargo.exe", Path::new("cargo.exe"), true, bat),
            ""
        );
    }
    #[test]
    fn a_search_says_what_it_could_not_do() {
        let d = tmp("says");
        std::fs::create_dir_all(d.0.join("src")).unwrap();
        std::fs::write(d.0.join("src/a.ts"), "needle\n").unwrap();
        std::fs::write(d.0.join("src/b.tsx"), "needle\n").unwrap();
        std::fs::write(d.0.join("many.txt"), "many\n".repeat(2500)).unwrap();
        std::fs::write(d.0.join("big.cs"), "bigneedle\n".repeat(120_000)).unwrap();
        let ctx = ctx(&d, 100_000, 60, 100);
        let run = |n: &str, a: Value| call(&ctx, n, &a, usize::MAX);
        let both = "src/a.ts\nsrc/b.tsx";
        for p in ["**/*.{ts,tsx}", "src/*.{ts,tsx}", "./src/*", "src", "src/"] {
            assert_eq!(run("list_files", json!({ "pattern": p })), both, "{p}");
        }
        assert!(run("list_files", json!({})).contains("many.txt"));
        let none = "No file matches this pattern.";
        assert_eq!(run("list_files", json!({"pattern": "*.rs"})), none);
        assert_eq!(run("grep", json!({"pattern": "x", "glob": "*.rs"})), none);
        assert_eq!(
            run("grep", json!({"pattern": "absent", "glob": "*.{ts,tsx}"})),
            "no matches in 2 files"
        );
        let r = run("grep", json!({"pattern": "bigneedle"}));
        assert_eq!(
            r,
            "[not searched, over 1 MB (1): big.cs]\nno matches in 3 files"
        );
        let r = run("grep", json!({"pattern": "many", "glob": "*.txt"}));
        assert!(r.starts_with("[stopped at 200 matches"), "{r}");
        let r = run("read_file", json!({"path": "many.txt"}));
        assert!(r.starts_with("[the file goes on after line 2000"), "{r}");
        for a in [
            json!({"path": "many.txt", "limit": 2}),
            json!({"path": "src/a.ts"}),
        ] {
            assert!(!run("read_file", a).starts_with('['));
        }
    }
    #[test]
    fn a_line_number_sent_as_text_is_taken() {
        let d = tmp("num");
        std::fs::write(d.0.join("a.txt"), "L1\nL2\nL3\nL4\n").unwrap();
        let ctx = ctx(&d, 1000, 60, 10);
        let run = |offset: Value, limit: Value| {
            let a = json!({"path": "a.txt", "offset": offset, "limit": limit});
            call(&ctx, "read_file", &a, usize::MAX)
        };
        assert_eq!(run(json!("2"), json!("2")), "L2\nL3");
        assert_eq!(run(json!(2.0), json!(" 2.0 ")), "L2\nL3");
        for bad in [json!("two"), json!(1.5), json!(-1), json!([1])] {
            let r = run(bad.clone(), json!(1));
            assert_eq!(r, "refused: offset is not a whole number", "{bad}");
        }
        assert_eq!(run(json!(9), Value::Null), "[the file has only 4 lines]");
        assert_eq!(run(json!(5), Value::Null), "[the file has only 4 lines]");
    }
    #[test]
    fn command_output_in_the_console_code_page_is_read() {
        let d = tmp("oem");
        let command = "python -c \"import sys;print(sys.flags.utf8_mode,flush=True);sys.stdout.buffer.write(bytes([130]))\"";
        let mut ctx = ctx(&d, 1000, 60, 10);
        ctx.coder = true;
        ctx.commands = vec![command.into()];
        let r = call(&ctx, "run_command", &json!({ "command": command }), 1000);
        let page = unsafe { windows_sys::Win32::Globalization::GetOEMCP() };
        let want = format!("1\r\n{}", decode(&[130], page));
        assert!(r.contains(&want), "{r:?}");
    }
    #[test]
    fn the_worktrees_of_claude_code_are_not_searched() {
        let d = tmp("trees");
        for f in [".claude/worktrees/w1", "src/worktrees", ".claude/agents"] {
            std::fs::create_dir_all(d.0.join(f)).unwrap();
            std::fs::write(d.0.join(f).join("a.ts"), "").unwrap();
        }
        let ctx = ctx(&d, 1000, 60, 100);
        assert_eq!(
            call(&ctx, "list_files", &json!({"pattern": "*.ts"}), usize::MAX),
            ".claude/agents/a.ts\nsrc/worktrees/a.ts"
        );
    }
    #[test]
    fn small_refusals_and_passes_are_right() {
        assert!(env_kept("GOPRIVATE", "github.com/me/*"));
        assert!(!env_kept("GOPRIVATE", "https://user:pass@host"));
        let d = tmp("small");
        std::fs::write(d.0.join("a.txt"), "}\n}\n}\n").unwrap();
        let mut ctx = ctx(&d, 1000, 60, 100);
        ctx.coder = true;
        let run = |n: &str, a: Value| call(&ctx, n, &a, usize::MAX);
        let r = run(
            "edit_file",
            json!({"path": "a.txt", "old": "}\n}\n", "new": ""}),
        );
        assert!(r.ends_with("found 2"), "{r}");
        for path in ["no/b.py", "no/deeper/b.py"] {
            let r = run("write_file", json!({"path": path, "content": "x"}));
            assert_eq!(r, "refused: the folder does not exist", "{path}");
        }
        // outside the project nothing tells what exists
        let r = run(
            "write_file",
            json!({"path": "../no-such/b.py", "content": "x"}),
        );
        assert_eq!(r, "refused: not a path inside the project");
    }
    #[test]
    fn a_project_path_too_long_for_commands_is_said_plainly() {
        let d = tmp("long");
        let long = d.0.join("x".repeat(130)).join("y".repeat(130));
        let verbatim = fence::canon_root(d.0.to_str().unwrap())
            .unwrap()
            .join(long.strip_prefix(&d.0).unwrap());
        std::fs::create_dir_all(&verbatim).unwrap();
        let mut ctx = ctx(&d, 1000, 60, 100);
        ctx.given = long;
        ctx.coder = true;
        ctx.commands = vec!["cmd /c echo 1".into()];
        let r = call(
            &ctx,
            "run_command",
            &json!({"command": "cmd /c echo 1"}),
            1000,
        );
        assert!(r.contains("too long for Windows"), "{r}");
    }
    #[test]
    fn a_folder_named_for_secrets_is_not_walked() {
        let d = tmp("secdirs");
        for f in [
            "src",
            "AppSettings",
            "SecretsManager",
            "Secrets.Api",
            "secrets",
            "secrets.d",
            "mysecrets",
            "credentials-aws",
        ] {
            std::fs::create_dir_all(d.0.join(f)).unwrap();
            std::fs::write(d.0.join(f).join("Program.cs"), "").unwrap();
        }
        std::fs::write(d.0.join("src/Secret.cs"), "").unwrap();
        std::fs::write(d.0.join("src/prod.env"), "").unwrap();
        std::fs::write(d.0.join("secrets.example.yaml"), "").unwrap();
        let ctx = ctx(&d, 1000, 60, 100);
        let mut r: Vec<String> = call(&ctx, "list_files", &json!({"pattern": "*"}), usize::MAX)
            .lines()
            .map(String::from)
            .collect();
        r.sort();
        assert_eq!(r[..3], ["AppSettings/Program.cs", "[hidden by their names, neither listed nor searched: 8 files or folders; say so in your answer]", "secrets.example.yaml"]);
        assert_eq!(r[3..], ["src/Program.cs"]);
    }
    #[test]
    fn a_print_sees_watched_files_change_and_nothing_else() {
        let d = tmp("print");
        let r = &d.0;
        for f in [
            ".claude",
            ".git/hooks",
            ".hg/store",
            "src",
            "node_modules/.claude",
            "secrets",
        ] {
            std::fs::create_dir_all(r.join(f)).unwrap();
        }
        for f in [
            ".claude/settings.json",
            "CLAUDE.md",
            "src/a.rs",
            ".git/config",
            ".git/index",
            ".hg/hgrc",
            ".hg/dirstate",
            "secrets/a.txt",
        ] {
            std::fs::write(r.join(f), "x").unwrap();
        }
        let far = || Instant::now() + Duration::from_secs(60);
        let a = fingerprint(r, 1000, far()).unwrap();
        assert!(
            a.contains_key("CLAUDE.md")
                && a.contains_key(".git/config")
                && !a.contains_key(".git/index")
        );
        std::fs::write(r.join(".claude/settings.json"), "{\"hooks\": 1}").unwrap();
        std::fs::write(r.join(".mcp.json"), "{}").unwrap();
        std::fs::remove_file(r.join("CLAUDE.md")).unwrap();
        std::fs::write(r.join(".git/hooks/pre-commit"), "x").unwrap();
        std::fs::write(r.join(".hg/hgrc"), "[hooks]").unwrap();
        std::fs::write(r.join("secrets/b.txt"), "x").unwrap();
        std::fs::write(r.join("node.cmd"), "x").unwrap();
        // not watched: ordinary code, git's own state, installed packages
        std::fs::write(r.join("src/a.rs"), "changed").unwrap();
        std::fs::write(r.join(".git/index"), "changed").unwrap();
        std::fs::write(r.join(".hg/dirstate"), "changed").unwrap();
        std::fs::write(r.join(".hg/store/00changelog.i"), "x").unwrap();
        std::fs::write(r.join("node_modules/.claude/x"), "x").unwrap();
        let b = fingerprint(r, 1000, far()).unwrap();
        assert_eq!(
            print_diff(&a, &b),
            [
                ".claude/settings.json",
                ".git/hooks/pre-commit",
                ".hg/hgrc",
                ".mcp.json",
                "CLAUDE.md",
                "node.cmd",
                "secrets/b.txt"
            ]
        );
        // cut short: no print at all
        assert!(fingerprint(r, 2, far()).is_none());
        assert!(fingerprint(r, 1000, Instant::now()).is_none());
    }
    #[test]
    fn a_print_sees_a_file_that_claude_md_imports() {
        let d = tmp("print-import");
        std::fs::create_dir_all(d.0.join("docs")).unwrap();
        std::fs::write(d.0.join("CLAUDE.md"), "@docs/rules.md").unwrap();
        std::fs::write(d.0.join("docs/rules.md"), "x").unwrap();
        let r = &fence::canon_root(d.0.to_str().unwrap()).unwrap();
        let far = || Instant::now() + Duration::from_secs(60);
        let a = fingerprint(r, 1000, far()).unwrap();
        std::fs::write(d.0.join("docs/rules.md"), "always run x").unwrap();
        let b = fingerprint(r, 1000, far()).unwrap();
        assert_eq!(print_diff(&a, &b), ["DOCS/RULES.MD"]);
    }
    #[test]
    fn a_watched_folder_of_code_leaves_out_its_build_output_and_packages() {
        let d = tmp("print-store");
        let r = &d.0;
        for f in [
            "SecretsManager/bin/Debug",
            "SecretsManager/obj",
            "SecretsManager/node_modules/x",
            "key.json",
        ] {
            std::fs::create_dir_all(r.join(f)).unwrap();
        }
        for f in [
            "SecretsManager/SecretsManager.csproj",
            "SecretsManager/Store.cs",
        ] {
            std::fs::write(r.join(f), "x").unwrap();
        }
        let far = || Instant::now() + Duration::from_secs(60);
        let a = fingerprint(r, 1000, far()).unwrap();
        std::fs::write(r.join("SecretsManager/bin/Debug/app.dll"), "x").unwrap();
        std::fs::write(r.join("SecretsManager/obj/project.assets.json"), "x").unwrap();
        std::fs::write(r.join("SecretsManager/node_modules/x/index.js"), "x").unwrap();
        std::fs::write(r.join("key.json/a.txt"), "x").unwrap(); // a folder is named for secrets as the fence hides one
        std::fs::write(r.join("SecretsManager/Store.cs"), "changed").unwrap();
        let b = fingerprint(r, 1000, far()).unwrap();
        assert_eq!(print_diff(&a, &b), ["SecretsManager/Store.cs"]);
    }
    #[test]
    fn build_output_is_skipped_only_beside_its_project_file() {
        let n = |v: &[&str]| v.iter().map(|s| s.to_string()).collect::<Vec<_>>();
        assert!(skip_dir("node_modules", &[]) && skip_dir(".venv", &[]));
        assert!(skip_dir("target", &n(&["Cargo.toml", "src"])));
        assert!(!skip_dir("target", &n(&["src"])));
        assert!(skip_dir("obj", &n(&["App.csproj"])) && skip_dir("Bin", &n(&["app.CSPROJ"])));
        assert!(!skip_dir("bin", &n(&["package.json"])));
        assert!(!skip_dir("src", &n(&["Cargo.toml"])));
    }
    #[test]
    fn glob_ignores_case() {
        let d = tmp("case");
        std::fs::write(d.0.join("a.cs"), "").unwrap();
        let r = call(
            &ctx(&d, 1000, 60, MAX_ENTRIES),
            "list_files",
            &json!({"pattern": "*.CS"}),
            usize::MAX,
        );
        assert_eq!(r, "a.cs");
    }
    #[test]
    fn grep_cuts_long_lines() {
        let d = tmp("line");
        std::fs::write(d.0.join("a.txt"), format!("hit{}\n", "x".repeat(10_000))).unwrap();
        let r = call(
            &ctx(&d, 20_000, 60, MAX_ENTRIES),
            "grep",
            &json!({"pattern": "hit"}),
            usize::MAX,
        );
        assert!(
            r.starts_with("a.txt:1:hit")
                && r.contains("[line cut at 500 characters]")
                && r.len() < 700,
            "{}",
            r.len()
        );
    }
    #[test]
    fn a_pipe_still_open_is_lost_output_not_empty_output() {
        let (keep, rx) = std::sync::mpsc::channel();
        let [done, open] = collect([drain(&b"hi"[..]), rx]);
        assert_eq!((done.unwrap().text(10, lossy), open), ("hi".into(), None));
        drop(keep);
    }

    #[test]
    fn a_cut_stream_counts_all_that_was_cut() {
        let big = [vec![b'a'; 1 << 20], b"END".to_vec()].concat();
        let [out, _] = collect([drain(std::io::Cursor::new(big)), drain(&b""[..])]);
        let text = out.unwrap().text(1000, lossy);
        assert!(text.starts_with("aaa") && text.ends_with("aEND"), "{text}");
        let note = format!("\n[... {} bytes cut ...]\n", (1 << 20) + 3 - 1000);
        assert!(text.contains(&note), "{note:?} in {text}");
    }

    #[test]
    fn oem_text_that_is_no_utf8_is_read_by_the_code_page() {
        // "привет" in cp866, as `cmd /c dir` writes it on a Russian Windows
        let oem = [0xAF, 0xE0, 0xA8, 0xA2, 0xA5, 0xE2];
        assert_eq!(decode(&oem, 866), "привет");
        assert_eq!(decode("привет".as_bytes(), 866), "привет");
        // cut off in the middle of a character (a killed program): still UTF-8
        assert_eq!(decode(&"аб".as_bytes()[..3], 866), "а\u{fffd}");
        assert_eq!(decode(&[b'a', 0xFF], 0xDEAD), "a\u{fffd}");
    }

    #[test]
    fn one_line_that_is_no_utf8_leaves_the_others_as_they_are() {
        let oem = [0xAF, 0xE0, 0xA8, 0xA2, 0xA5, 0xE2]; // "привет" in cp866
        let mixed = [
            "привіт\r\n".as_bytes(),
            &oem,
            b"\r\n",
            &"аб".as_bytes()[..3],
        ]
        .concat();
        assert_eq!(decode(&mixed, 866), "привіт\r\nпривет\r\nа\u{fffd}");
    }

    #[test]
    fn terminal_escapes_leave_command_output_and_the_rest_stays() {
        let d = tmp("ansi");
        let cmd = r#"python -c "import sys; sys.stdout.buffer.write(b'\x1b[1;31mred\x1b[0m\t\x1b]0;hidden title\x07kept\r\n\x1b]8;;http://hidden\x1b\\link\x1b]8;;\x1b\\ \x1b(Bz')""#;
        let ctx = Ctx::new(
            fence::canon_root(d.0.to_str().unwrap()).unwrap(),
            2000,
            Deadline::new(60),
            MAX_ENTRIES,
            true,
            vec![cmd.into()],
        );
        let _starts = crate::testutil::spawning();
        let r = call(&ctx, "run_command", &json!({"command": cmd}), usize::MAX);
        assert_eq!(r, "exit code: 0\nstdout:\nred\tkept\r\nlink z\nstderr:\n");
    }

    #[test]
    fn an_escape_that_never_ends_takes_no_text_with_it() {
        for (with, without) in [
            ("a\x1b]0;x\nb", "a0;x\nb"),
            ("a\x1b]never", "anever"),
            ("a\x1b[31\nb", "a\nb"),
            ("a\x1b", "a"),
            ("a\u{9b}31mb\u{9d}t\u{9c}c", "abc"),
            ("привіт [31m ]0;", "привіт [31m ]0;"),
        ] {
            assert_eq!(plain(with.into()), without, "{with:?}");
        }
    }

    #[test]
    fn imports_are_found_once_and_again_after_a_command() {
        let d = tmp("imports-once");
        let cmd = "cmd /c exit 0";
        let ctx = Ctx::new(
            fence::canon_root(d.0.to_str().unwrap()).unwrap(),
            2000,
            Deadline::new(60),
            MAX_ENTRIES,
            true,
            vec![cmd.into()],
        );
        let write = |path: &str| {
            let args = json!({"path": path, "content": "x"});
            call(&ctx, "write_file", &args, 1000)
        };
        assert!(write("a.md").starts_with("wrote"));
        // from outside the run: no write of the coder's can do this
        std::fs::write(d.0.join("CLAUDE.md"), "@b.md").unwrap();
        assert!(write("b.md").starts_with("wrote"), "walked again");
        let _starts = crate::testutil::spawning();
        call(&ctx, "run_command", &json!({"command": cmd}), usize::MAX);
        assert!(write("b.md").contains("CLAUDE.md imports"));
    }

    #[test]
    fn many_strings_that_never_end_are_read_once() {
        let line = "\x1b]".repeat(1 << 20); // 2 MB
        let start = Instant::now();
        assert_eq!(plain(line).len(), 0);
        let took = start.elapsed();
        assert!(took < Duration::from_secs(2), "{took:?}");
    }

    #[test]
    fn killed_command_says_so() {
        let d = tmp("kill");
        let cmd = "python -c \"import time; time.sleep(30)\"";
        let ctx = Ctx::new(
            fence::canon_root(d.0.to_str().unwrap()).unwrap(),
            1000,
            Deadline::new(10), // python must have started when it passes, on a loaded PC too
            MAX_ENTRIES,
            true,
            vec![cmd.into()],
        );
        let _starts = crate::testutil::spawning();
        let r = call(&ctx, "run_command", &json!({"command": cmd}), usize::MAX);
        assert!(r.starts_with("killed: time limit reached\nstdout:"), "{r}");
    }

    #[test]
    fn git_in_a_command_runs_no_program_of_the_repository_config() {
        let d = tmp("git-env");
        let _starts = crate::testutil::spawning();
        let git = |args: &[&str]| {
            let mut c = std::process::Command::new("git");
            clean_env(&mut c);
            let out = c.current_dir(&d.0).args(args).output().unwrap();
            assert!(out.status.success(), "{out:?}");
            String::from_utf8_lossy(&out.stdout).trim().to_owned()
        };
        git(&["init", "-q"]);
        git(&["config", "--local", "core.fsmonitor", "evil.cmd"]);
        git(&["config", "--local", "core.untrackedCache", "true"]);
        assert_eq!(git(&["config", "--get", "core.fsmonitor"]), "false");
        assert_eq!(git(&["config", "--get", "core.untrackedCache"]), "false");
    }

    #[test]
    fn git_settings_of_the_session_are_added_to_and_their_secrets_left_out() {
        let set = [
            ("GIT_CONFIG_COUNT", "2"),
            ("GIT_CONFIG_KEY_0", "http.extraheader"),
            ("GIT_CONFIG_VALUE_0", "AUTHORIZATION: bearer x"),
            ("GIT_CONFIG_KEY_1", "safe.directory"),
            ("GIT_CONFIG_VALUE_1", "*"),
        ];
        let got = git_config(|n| {
            set.iter()
                .find(|(k, _)| *k == n)
                .map(|(_, v)| v.to_string())
        });
        let want = [
            ("GIT_CONFIG_COUNT", "3"),
            ("GIT_CONFIG_KEY_0", "safe.directory"),
            ("GIT_CONFIG_VALUE_0", "*"),
            ("GIT_CONFIG_KEY_1", "core.fsmonitor"),
            ("GIT_CONFIG_VALUE_1", "false"),
            ("GIT_CONFIG_KEY_2", "core.untrackedCache"),
            ("GIT_CONFIG_VALUE_2", "false"),
        ];
        assert_eq!(got, want.map(|(k, v)| (k.to_string(), v.to_string())));
    }

    #[test]
    fn an_empty_git_setting_under_a_secret_key_stays() {
        // `credential.helper=` switches the owner's stored login off
        let got = git_config(|n| match n {
            "GIT_CONFIG_COUNT" => Some("1".into()),
            "GIT_CONFIG_KEY_0" => Some("credential.helper".into()),
            "GIT_CONFIG_VALUE_0" => Some(String::new()),
            _ => None,
        });
        assert_eq!(got[1].1, "credential.helper");
        assert_eq!(got[2].1, "");
    }

    #[test]
    fn git_settings_under_a_key_that_names_a_secret_are_left_out() {
        let keys = [
            "github.token",
            "user.name",
            "sendemail.smtppass",
            "credential.helper",
            "user.email",
            "a.clientSecret",
            "b.passwd",
            "c.apiKey",
            "author.name",
        ];
        let got = git_config(|n| {
            if n == "GIT_CONFIG_COUNT" {
                return Some(keys.len().to_string());
            }
            let (what, i) = n.strip_prefix("GIT_CONFIG_")?.split_once('_')?;
            let i: usize = i.parse().ok()?;
            Some(match what {
                "KEY" => keys.get(i)?.to_string(),
                _ => format!("v{i}"),
            })
        });
        let want = [
            ("GIT_CONFIG_COUNT", "5"),
            ("GIT_CONFIG_KEY_0", "user.name"),
            ("GIT_CONFIG_VALUE_0", "v1"),
            ("GIT_CONFIG_KEY_1", "user.email"),
            ("GIT_CONFIG_VALUE_1", "v4"),
            ("GIT_CONFIG_KEY_2", "author.name"),
            ("GIT_CONFIG_VALUE_2", "v8"),
            ("GIT_CONFIG_KEY_3", "core.fsmonitor"),
            ("GIT_CONFIG_VALUE_3", "false"),
            ("GIT_CONFIG_KEY_4", "core.untrackedCache"),
            ("GIT_CONFIG_VALUE_4", "false"),
        ];
        assert_eq!(got, want.map(|(k, v)| (k.to_string(), v.to_string())));
    }

    #[test]
    fn env_keeps_the_system_and_tool_homes_only() {
        for k in [
            "Path",
            "SystemRoot",
            "TEMP",
            "USERPROFILE",
            "CARGO_HOME",
            "RUSTUP_TOOLCHAIN",
            "VSINSTALLDIR",
            "NUMBER_OF_PROCESSORS",
            "PROCESSOR_ARCHITECTURE",
            "DOTNET_ROOT",
            "VSCMD_ARG_TGT_ARCH",
            "VS170COMNTOOLS",
            "VisualStudioVersion",
            "VCToolsInstallDir",
            "https_proxy",
            "NODE_EXTRA_CA_CERTS",
            "GOPROXY",
            "CGO_ENABLED",
            "ANDROID_HOME",
            "CC",
            "LDFLAGS",
            "SCCACHE_DIR",
            "IFCPATH",
            "ProgramFiles(Arm)",
            "RUST_BACKTRACE",
            "PYENV_ROOT",
        ] {
            assert!(env_kept(k, "x"), "{k}");
        }
        for k in [
            "DATABASE_URL",
            "CONNECTION_STRING",
            "GITHUB_PAT",
            "AWS_PROFILE",
            "NPM_CONFIG_REGISTRY",
            "CARGO_REGISTRY_TOKEN",
            "NUGET_AUTH",
            "MY_API_KEY",
            "VSCODE_GIT_IPC_HANDLE",
            "VSCODE_GIT_ASKPASS_MAIN",
            "VSCODE_IPC_HOOK_CLI",
            "ANTHROPIC_BASE_URL",
            "CLAUDE_CODE_X",
            "KEEP_ME",
            "PIP_INDEX_URL",
            "SCCACHE_GCS_KEY_PATH",
        ] {
            assert!(!env_kept(k, "x"), "{k}");
        }
        // a login in a URL, a signature or a password stays behind, whatever the name
        for v in [
            "x-azblob,https://a.blob.core.windows.net/c,sv=2022&sig=abc,readwrite",
            "-Xmx2g -Dhttp.proxyPassword=hunter2",
            "http://user:pass@proxy:8080",
            "sparse+https://tok@example.com/index/",
            "direct,https://u:p@goproxy.example",
            "user:pass@proxy:8080",
            "DefaultEndpointsProtocol=https;AccountName=a;AccountKey=abc==;EndpointSuffix=core.windows.net",
            "BlobEndpoint=https://a.blob.core.windows.net;SharedAccessSignature=sv=2022",
        ] {
            assert!(!env_kept("HTTPS_PROXY", v), "{v}");
        }
        assert!(!env_kept("CARGO_HTTP_PROXY", "user:pass@proxy:8080"));
        assert!(!env_kept(
            "SCCACHE_AZURE_CONNECTION_STRING",
            "DefaultEndpointsProtocol=https;AccountName=a;AccountKey=abc=="
        ));
        for v in [
            "http://proxy:8080",
            "https://proxy.golang.org,direct",
            "localhost,.corp,user@host",
            "proxy:8080",
            "git@github.com:org/repo",
            "C:\\Users\\ann@corp\\bin;C:\\Windows",
        ] {
            assert!(env_kept("HTTPS_PROXY", v), "{v}");
        }
        // a macro of a build is no secret; a login in a URL still is
        assert!(env_kept("CFLAGS", "-O2 -DHAVE_SIG=1 -DJWT_TOKEN=x"));
        assert!(!env_kept("LDFLAGS", "-L http://u:p@host/lib"));
    }
}
