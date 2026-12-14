//! Tools the model may call. Scout tools go to every role; add role extras in `defs` and `call`.
use crate::fence;
use serde_json::{json, Value};
use std::path::{Path, PathBuf};

pub struct Ctx {
    pub root: PathBuf,
    pub result_chars: usize,
}

fn def(name: &str, desc: &str, props: Value, req: &[&str]) -> Value {
    json!({"type": "function", "function": {"name": name, "description": desc,
        "parameters": {"type": "object", "properties": props, "required": req}}})
}

pub fn defs(_role: &str) -> Value {
    // Task 7: when _role == "coder", push the coder tools here.
    Value::Array(vec![
        def("read_file", "Read a text file of the project (path relative to the project root). offset = first line (1-based), limit = number of lines.",
            json!({"path": {"type": "string"}, "offset": {"type": "integer"}, "limit": {"type": "integer"}}), &["path"]),
        def("list_files", "List project files matching a glob pattern such as **/*.rs, from the project root.",
            json!({"pattern": {"type": "string"}}), &["pattern"]),
        def("grep", "Search project files line by line with a regular expression. Output path:line:text, at most 200 matches. glob narrows the files.",
            json!({"pattern": {"type": "string"}, "glob": {"type": "string"}}), &["pattern"]),
    ])
}

pub fn call(ctx: &Ctx, name: &str, args: &Value) -> String {
    let s = |k: &str| args[k].as_str().unwrap_or("");
    let out = match name {
        "read_file" => read_file(ctx, s("path"), args["offset"].as_u64(), args["limit"].as_u64()),
        "list_files" => list_files(ctx, s("pattern")),
        "grep" => grep(ctx, s("pattern"), args["glob"].as_str()),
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
    let p = fence::resolve(&ctx.root, path).map_err(|r| r.0)?;
    let bytes = std::fs::read(p).map_err(|e| format!("cannot read: {e}"))?;
    let text = String::from_utf8_lossy(&bytes);
    let (skip, take) = (offset.unwrap_or(1).max(1) as usize - 1, limit.unwrap_or(2000) as usize);
    Ok(text.lines().skip(skip).take(take).collect::<Vec<_>>().join("\n"))
}

/// Files under the root as forward-slash relative paths; secrets and links are skipped silently.
fn walk(dir: &Path, root: &Path, out: &mut Vec<String>) {
    let Ok(rd) = std::fs::read_dir(dir) else { return };
    for e in rd.flatten() {
        if fence::is_secret_name(&e.file_name().to_string_lossy()) {
            continue;
        }
        let Ok(t) = e.file_type() else { continue };
        let p = e.path();
        if t.is_dir() {
            walk(&p, root, out);
        } else if t.is_file() {
            if let Ok(r) = p.strip_prefix(root) {
                out.push(r.to_string_lossy().replace('\\', "/"));
            }
        }
    }
}

fn files(ctx: &Ctx, glob: Option<&str>) -> Result<Vec<String>, String> {
    let pat = glob.map(glob::Pattern::new).transpose().map_err(|e| format!("bad glob: {e}"))?;
    let mut all = Vec::new();
    walk(&ctx.root, &ctx.root, &mut all);
    all.sort();
    let opts = glob::MatchOptions { require_literal_separator: true, ..Default::default() };
    Ok(all.into_iter().filter(|f| pat.as_ref().is_none_or(|p| p.matches_with(f, opts))).collect())
}

fn list_files(ctx: &Ctx, pattern: &str) -> Result<String, String> {
    Ok(files(ctx, Some(pattern))?.join("\n"))
}

fn grep(ctx: &Ctx, pattern: &str, glob: Option<&str>) -> Result<String, String> {
    let re = regex::Regex::new(pattern).map_err(|e| format!("bad regex: {e}"))?;
    let mut hits = Vec::new();
    'f: for f in files(ctx, glob)? {
        let Ok(b) = std::fs::read(ctx.root.join(&f)) else { continue };
        for (i, l) in String::from_utf8_lossy(&b).lines().enumerate() {
            if re.is_match(l) {
                hits.push(format!("{f}:{}:{l}", i + 1));
                if hits.len() >= 200 {
                    break 'f;
                }
            }
        }
    }
    Ok(hits.join("\n"))
}
