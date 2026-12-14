//! Tools the model may call. Scout tools go to every role; add role extras in `defs` and `call`.
use crate::{fence, limits::Deadline, proto::CommandRun};
use serde_json::{json, Value};
use std::cell::RefCell;
use std::io::{BufRead, BufReader, Read, Seek, Write};
use std::path::{Path, PathBuf};

pub struct Ctx {
    pub root: PathBuf,
    pub result_chars: usize,
    pub deadline: Deadline,
    pub max_entries: usize, // walk cap; a field so a test can lower it
    coder: bool,
    commands: Vec<String>,
    pub changed: RefCell<Vec<String>>,
    pub ran: RefCell<Vec<CommandRun>>,
}

impl Ctx {
    pub fn new(root: PathBuf, result_chars: usize, deadline: Deadline, max_entries: usize, coder: bool, commands: Vec<String>) -> Ctx {
        Ctx { root, result_chars, deadline, max_entries, coder, commands, changed: Default::default(), ran: Default::default() }
    }
}

fn def(name: &str, desc: &str, props: Value, req: &[&str]) -> Value {
    json!({"type": "function", "function": {"name": name, "description": desc,
        "parameters": {"type": "object", "properties": props, "required": req}}})
}

pub fn defs(role: &str) -> Value {
    let mut v = vec![
        def("read_file", "Read a text file of the project (path relative to the project root). offset = first line (1-based), limit = number of lines.",
            json!({"path": {"type": "string"}, "offset": {"type": "integer"}, "limit": {"type": "integer"}}), &["path"]),
        def("list_files", "List project files matching a glob pattern such as **/*.rs. A pattern without / (*.rs) matches the file name at any depth; with a / it matches the whole path from the project root (src/**/*.rs).",
            json!({"pattern": {"type": "string"}}), &["pattern"]),
        def("grep", "Search project files line by line with a regular expression. Output path:line:text, at most 200 matches. glob narrows the files (*.rs matches at any depth; with a / it matches the whole path, e.g. src/**/*.rs).",
            json!({"pattern": {"type": "string"}, "glob": {"type": "string"}}), &["pattern"]),
    ];
    if role == "coder" {
        v.push(def("write_file", "Create or overwrite a project file with the given content.", json!({"path": {"type": "string"}, "content": {"type": "string"}}), &["path", "content"]));
        v.push(def("edit_file", "Replace text in a project file. old must occur exactly once in the file.", json!({"path": {"type": "string"}, "old": {"type": "string"}, "new": {"type": "string"}}), &["path", "old", "new"]));
        v.push(def("run_command", "Run one of the allowed commands, given exactly as listed (no shell: pipes and && do nothing).", json!({"command": {"type": "string"}}), &["command"]));
    }
    Value::Array(v)
}

pub fn call(ctx: &Ctx, name: &str, args: &Value) -> String {
    let s = |k: &str| args[k].as_str().unwrap_or("");
    let out = match name {
        "read_file" => read_file(ctx, s("path"), args["offset"].as_u64(), args["limit"].as_u64()),
        "list_files" => list_files(ctx, s("pattern")),
        "grep" => grep(ctx, s("pattern"), args["glob"].as_str()),
        "write_file" | "edit_file" | "run_command" if !ctx.coder => Err(format!("refused: {name} is not available to this role")),
        "write_file" => write_file(ctx, s("path"), s("content")),
        "edit_file" => edit_file(ctx, s("path"), s("old"), s("new")),
        "run_command" => run_command(ctx, s("command")),
        _ => Err(format!("unknown tool: {name}")),
    };
    cut(out.unwrap_or_else(|e| e), ctx.result_chars)
}

fn cut(s: String, max: usize) -> String {
    match s.char_indices().nth(max) {
        Some((i, _)) => format!("{}\n[truncated: result cut at {max} characters]", &s[..i]),
        None => s,
    }
}

fn read_file(ctx: &Ctx, path: &str, offset: Option<u64>, limit: Option<u64>) -> Result<String, String> {
    let f = fence::open(&ctx.root, path).map_err(|r| r.0)?;
    let (skip, take) = (offset.unwrap_or(1).max(1) as usize - 1, limit.unwrap_or(2000) as usize);
    // Streams: stops at the line limit, the result size or the deadline; never loads the whole file.
    // A line longer than 64 KB counts as several lines (shortcut: fine for text, binaries are junk anyway).
    let mut r = BufReader::new(f);
    let (mut out, mut buf) = (String::new(), Vec::new());
    let (mut n, mut late) = (0usize, false);
    loop {
        if n >= skip.saturating_add(take) {
            break;
        }
        buf.clear();
        if r.by_ref().take(65536).read_until(b'\n', &mut buf).map_err(|e| format!("cannot read: {e}"))? == 0 {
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
            out.push_str(String::from_utf8_lossy(&buf).trim_end_matches(['\n', '\r']));
            if out.len() > ctx.result_chars.saturating_mul(4) {
                break; // `cut` adds the notice
            }
        }
        n += 1;
    }
    Ok(if late { note(Some("time limit")) + &out } else { out })
}

fn mark(ctx: &Ctx, rel: String) {
    let mut c = ctx.changed.borrow_mut();
    if !c.contains(&rel) {
        c.push(rel);
    }
}

fn write_file(ctx: &Ctx, path: &str, content: &str) -> Result<String, String> {
    let (mut f, rel) = fence::open_write(&ctx.root, path, false).map_err(|r| r.0)?;
    f.set_len(0).and_then(|_| f.write_all(content.as_bytes())).map_err(|e| format!("cannot write: {e}"))?;
    mark(ctx, rel.clone());
    Ok(format!("wrote {rel} ({} bytes)", content.len()))
}

fn edit_file(ctx: &Ctx, path: &str, old: &str, new: &str) -> Result<String, String> {
    let (mut f, rel) = fence::open_write(&ctx.root, path, true).map_err(|r| r.0)?;
    let mut text = String::new();
    f.read_to_string(&mut text).map_err(|e| format!("cannot read as text: {e}"))?;
    let n = if old.is_empty() { 0 } else { text.matches(old).count() };
    if n != 1 {
        return Err(format!("refused: old must occur exactly once in {rel}, found {n}"));
    }
    let out = text.replacen(old, new, 1);
    f.rewind().and_then(|_| f.set_len(0)).and_then(|_| f.write_all(out.as_bytes())).map_err(|e| format!("cannot write: {e}"))?;
    mark(ctx, rel.clone());
    Ok(format!("edited {rel}"))
}

/// Windows argv rules (CommandLineToArgvW); `None` when the line cannot be split.
#[cfg(windows)]
fn split_args(line: &str) -> Option<Vec<String>> {
    use std::os::windows::ffi::{OsStrExt, OsStringExt};
    use windows_sys::Win32::{Foundation::LocalFree, UI::Shell::CommandLineToArgvW};
    // An empty first word would make the API return the executable's own name.
    let w: Vec<u16> = std::ffi::OsStr::new(line).encode_wide().chain([0]).collect();
    let mut n = 0;
    let p = unsafe { CommandLineToArgvW(w.as_ptr(), &mut n) };
    if p.is_null() {
        return None;
    }
    let v = (0..n as usize)
        .map(|i| unsafe {
            let a = *p.add(i);
            let len = (0..).take_while(|&k| *a.add(k) != 0).count();
            std::ffi::OsString::from_wide(std::slice::from_raw_parts(a, len)).to_string_lossy().into_owned()
        })
        .collect();
    unsafe { LocalFree(p as _) };
    Some(v)
}

#[cfg(not(windows))]
fn split_args(_: &str) -> Option<Vec<String>> {
    None // shortcut: the engine ships for Windows only
}

/// Drain a pipe: keep the first 1 MB, discard the rest so the child never blocks on a full pipe.
fn drain(mut r: impl Read + Send + 'static) -> std::sync::mpsc::Receiver<Vec<u8>> {
    let (tx, rx) = std::sync::mpsc::channel();
    std::thread::spawn(move || {
        let mut b = Vec::new();
        let _ = r.by_ref().take(1 << 20).read_to_end(&mut b);
        let _ = tx.send(b);
        let _ = std::io::copy(&mut r, &mut std::io::sink());
    });
    rx
}

fn run_command(ctx: &Ctx, command: &str) -> Result<String, String> {
    // Exact string equality with a command the task named; nothing is parsed before that.
    if !ctx.commands.iter().any(|c| c == command) {
        return Err("refused: not one of the allowed commands".into());
    }
    let argv = split_args(command).filter(|a| !a.is_empty()).ok_or("refused: cannot split the command into arguments")?;
    let left = ctx.deadline.cap(u64::MAX / 4).map_err(|_| note(Some("time limit")))?;
    let mut child = std::process::Command::new(&argv[0])
        .args(&argv[1..])
        .current_dir(&ctx.root)
        .stdin(std::process::Stdio::null())
        .stdout(std::process::Stdio::piped())
        .stderr(std::process::Stdio::piped())
        .spawn()
        .map_err(|e| format!("cannot start the command: {e}"))?; // .cmd/.bat go through std's own safe quoting, which refuses what it cannot quote
    let (out, err) = (drain(child.stdout.take().unwrap()), drain(child.stderr.take().unwrap()));
    let end = std::time::Instant::now() + left;
    let status = loop {
        if let Some(s) = child.try_wait().map_err(|e| format!("cannot wait: {e}"))? {
            break Some(s);
        }
        if std::time::Instant::now() >= end {
            let _ = child.kill();
            let _ = child.wait();
            break None;
        }
        std::thread::sleep(std::time::Duration::from_millis(20));
    };
    // A grandchild may keep a pipe open: do not wait for it forever.
    let get = |rx: std::sync::mpsc::Receiver<Vec<u8>>| String::from_utf8_lossy(&rx.recv_timeout(std::time::Duration::from_secs(2)).unwrap_or_default()).into_owned();
    let code = status.and_then(|s| s.code()).unwrap_or(-1);
    ctx.ran.borrow_mut().push(CommandRun { command: command.into(), exit_code: code });
    let head = if status.is_none() { note(Some("time limit")) + "command killed\n" } else { String::new() };
    Ok(format!("{head}exit code: {code}\n{}{}", get(out), get(err)))
}

pub const MAX_ENTRIES: usize = 20_000;
const MAX_LINE: usize = 500;
const MAX_GREP_FILE: u64 = 1_000_000;

/// Files under the root as forward-slash relative paths; secrets and links are skipped silently.
/// Stops at the entry cap or the deadline and says why in `stop`.
fn walk(dir: &Path, root: &Path, out: &mut Vec<String>, dl: &Deadline, max: usize, stop: &mut Option<&'static str>) {
    let Ok(rd) = std::fs::read_dir(dir) else { return };
    for e in rd.flatten() {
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
        if fence::is_secret_name(&e.file_name().to_string_lossy()) {
            continue;
        }
        let Ok(t) = e.file_type() else { continue };
        let p = e.path();
        if t.is_dir() {
            walk(&p, root, out, dl, max, stop);
        } else if t.is_file() {
            if let Ok(r) = p.strip_prefix(root) {
                out.push(r.to_string_lossy().replace('\\', "/"));
            }
        }
    }
}

/// Matching files and, when the walk was cut short, why.
/// A pattern without `/` (`*.rs`) matches the file name at any depth; with `/` it matches the whole path.
fn files(ctx: &Ctx, glob: Option<&str>) -> Result<(Vec<String>, Option<&'static str>), String> {
    if let Some(g) = glob {
        fence::check_prefix(g).map_err(|r| r.0)?;
    }
    let pat = glob.map(glob::Pattern::new).transpose().map_err(|e| format!("bad glob: {e}"))?;
    let by_name = !glob.is_some_and(|g| g.contains('/') || g.contains('\\'));
    let (mut all, mut stop) = (Vec::new(), None);
    walk(&ctx.root, &ctx.root, &mut all, &ctx.deadline, ctx.max_entries, &mut stop);
    all.sort();
    let opts = glob::MatchOptions { require_literal_separator: true, ..Default::default() };
    let hit = |p: &glob::Pattern, f: &str| p.matches_with(if by_name { f.rsplit('/').next().unwrap_or(f) } else { f }, opts);
    Ok((all.into_iter().filter(|f| pat.as_ref().is_none_or(|p| hit(p, f))).collect(), stop))
}

fn note(stop: Option<&str>) -> String {
    // Goes first: `cut` keeps the start of the result, so a note at the end would never reach the model.
    stop.map(|s| format!("[stopped: {s} reached, result incomplete]\n")).unwrap_or_default()
}

fn list_files(ctx: &Ctx, pattern: &str) -> Result<String, String> {
    let (f, stop) = files(ctx, Some(pattern))?;
    Ok(note(stop) + &f.join("\n"))
}

fn grep(ctx: &Ctx, pattern: &str, glob: Option<&str>) -> Result<String, String> {
    let re = regex::Regex::new(pattern).map_err(|e| format!("bad regex: {e}"))?;
    let (list, mut stop) = files(ctx, glob)?;
    let mut hits = Vec::new();
    'f: for f in list {
        if ctx.deadline.expired() {
            stop = Some("time limit");
            break;
        }
        // Opened through the fence, so a link swapped in after the walk is refused; big files are skipped.
        let Ok(file) = fence::open(&ctx.root, &f) else { continue };
        if file.metadata().map(|m| m.len() > MAX_GREP_FILE).unwrap_or(true) {
            continue;
        }
        let mut b = Vec::new();
        if file.take(MAX_GREP_FILE).read_to_end(&mut b).is_err() {
            continue;
        }
        for (i, l) in String::from_utf8_lossy(&b).lines().enumerate() {
            if re.is_match(l) {
                let cut = l.char_indices().nth(MAX_LINE).map(|(k, _)| &l[..k]);
                hits.push(format!("{f}:{}:{}{}", i + 1, cut.unwrap_or(l), if cut.is_some() { " [line cut at 500 characters]" } else { "" }));
                if hits.len() >= 200 {
                    break 'f;
                }
            }
        }
    }
    Ok(note(stop) + &hits.join("\n"))
}

#[cfg(test)]
mod tests {
    use super::*;
    struct Tmp(PathBuf);
    impl Drop for Tmp {
        fn drop(&mut self) {
            let _ = std::fs::remove_dir_all(&self.0);
        }
    }
    fn tmp(name: &str) -> Tmp {
        let d = std::env::temp_dir().join(format!("alethite-tools-{}-{name}", std::process::id()));
        let _ = std::fs::remove_dir_all(&d);
        std::fs::create_dir_all(&d).unwrap();
        Tmp(d)
    }
    fn ctx(d: &Tmp, chars: usize, secs: u64, max_entries: usize) -> Ctx {
        Ctx::new(fence::canon_root(d.0.to_str().unwrap()).unwrap(), chars, Deadline::new(secs), max_entries, false, vec![])
    }
    #[test]
    fn spent_deadline_stops_tools_with_a_note() {
        let d = tmp("dl");
        std::fs::write(d.0.join("a.txt"), "hit\n").unwrap();
        let ctx = ctx(&d, 1000, 0, MAX_ENTRIES);
        for (n, a) in [("list_files", json!({"pattern": "*"})), ("grep", json!({"pattern": "hit"})), ("read_file", json!({"path": "a.txt"}))] {
            let r = call(&ctx, n, &a);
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
        for (n, a) in [("list_files", json!({"pattern": "*"})), ("grep", json!({"pattern": "hit"}))] {
            let r = call(&ctx, n, &a);
            assert!(r.starts_with("[stopped: file limit reached"), "{n}: {r}");
        }
        let long = call(&ctx, "list_files", &json!({"pattern": "*"}));
        assert!(long.contains("[stopped: file limit"), "{long}");
    }
    #[test]
    fn grep_cuts_long_lines() {
        let d = tmp("line");
        std::fs::write(d.0.join("a.txt"), format!("hit{}\n", "x".repeat(10_000))).unwrap();
        let r = call(&ctx(&d, 20_000, 60, MAX_ENTRIES), "grep", &json!({"pattern": "hit"}));
        assert!(r.starts_with("a.txt:1:hit") && r.contains("[line cut at 500 characters]") && r.len() < 700, "{}", r.len());
    }
}
