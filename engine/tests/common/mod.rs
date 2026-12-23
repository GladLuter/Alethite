//! Fake HTTP server: scripted answers per path, records every request.
#![allow(dead_code)]
use serde_json::{json, Value};
use std::collections::HashMap;
use std::io::{BufRead, BufReader, Read, Write};
use std::net::TcpListener;
use std::path::{Path, PathBuf};
use std::process::{Command, Output, Stdio};
use std::sync::{Arc, Mutex};

/// A chat answer with one tool call.
pub fn call(name: &str, args: Value) -> Value {
    json!({"choices": [{"message": {"role": "assistant", "content": null, "tool_calls": [
        {"id": "c1", "type": "function", "function": {"name": name, "arguments": args.to_string()}}]}}]})
}

/// Ollama's own /api/chat answer with one tool call: arguments as an object and no call id, as Ollama sends them.
pub fn ollama_call(name: &str, args: Value) -> Value {
    json!({"model": "m", "done": true, "message": {"role": "assistant", "content": "", "tool_calls": [
        {"function": {"name": name, "arguments": args}}]}})
}

/// Ollama's own /api/chat plain-text answer.
pub fn ollama_say(t: &str) -> Value {
    json!({"model": "m", "done": true, "message": {"role": "assistant", "content": t}})
}

/// A RunTask as the mod sends it (usageFile "x", result cap 20000).
pub fn task(
    role: &str,
    kind: &str,
    url: &str,
    root: &Path,
    commands: &[&str],
    steps: u64,
    seconds: u64,
) -> Value {
    json!({"role": role, "task": "work", "commands": commands, "root": root,
        "backend": {"kind": kind, "url": url, "model": "m", "external": true},
        "limits": {"steps": steps, "seconds": seconds, "resultChars": 20000}, "usageFile": "x"})
}

/// A plain-text chat answer.
pub fn say(t: &str) -> Value {
    json!({"choices": [{"message": {"role": "assistant", "content": t}}]})
}

/// Temp folder, removed when the test ends.
pub struct Tmp(PathBuf);
impl std::ops::Deref for Tmp {
    type Target = PathBuf;
    fn deref(&self) -> &PathBuf {
        &self.0
    }
}
impl Drop for Tmp {
    fn drop(&mut self) {
        let _ = std::fs::remove_dir_all(&self.0);
    }
}

pub fn tmp(name: &str) -> Tmp {
    let d = std::env::temp_dir().join(format!("alethite-it-{}-{name}", std::process::id()));
    let _ = std::fs::remove_dir_all(&d);
    std::fs::create_dir_all(&d).unwrap();
    Tmp(d)
}

/// NTFS junction (needs no privilege); false when mklink fails.
pub fn junction(link: &Path, target: &Path) -> bool {
    Command::new("cmd")
        .args(["/c", "mklink", "/J"])
        .arg(link)
        .arg(target)
        .stdout(Stdio::null())
        .status()
        .map(|s| s.success())
        .unwrap_or(false)
}

/// Runs the engine (`check` or `run`) with `stdin` and the extra environment. The OpenRouter key is
/// only present when a test passes it.
pub fn engine(
    cmd: &str,
    stdin: impl AsRef<[u8]>,
    env: &[(&str, &str)],
    cwd: Option<&Path>,
) -> Output {
    let mut c = Command::new(env!("CARGO_BIN_EXE_alethite-engine"));
    c.arg(cmd)
        .env_remove("ALETHITE_OPENROUTER_KEY")
        .envs(env.iter().copied())
        .stdin(Stdio::piped())
        .stdout(Stdio::piped());
    if let Some(d) = cwd {
        c.current_dir(d);
    }
    let mut c = c.spawn().unwrap();
    c.stdin.take().unwrap().write_all(stdin.as_ref()).unwrap();
    c.wait_with_output().unwrap()
}

/// Tool results the model saw in the last request.
pub fn tool_results(m: &Mock) -> Vec<String> {
    let reqs = m.requests();
    reqs.last().unwrap().body["messages"]
        .as_array()
        .unwrap()
        .iter()
        .filter(|x| x["role"] == "tool")
        .map(|x| x["content"].as_str().unwrap().to_string())
        .collect()
}

pub type Handler = Box<dyn FnMut(&Value) -> (u16, String) + Send>;

#[derive(Clone, Debug)]
pub struct Req {
    pub method: String,
    pub path: String,
    pub body: Value,
    pub headers: Vec<(String, String)>,
}

pub struct Mock {
    pub url: String,
    routes: Arc<Mutex<HashMap<String, Handler>>>,
    log: Arc<Mutex<Vec<Req>>>,
    retry: Arc<Mutex<Option<u64>>>,
    reset: Arc<Mutex<Option<u64>>>,
}

impl Mock {
    pub fn start() -> Mock {
        let listener = TcpListener::bind("127.0.0.1:0").unwrap();
        let url = format!("http://{}", listener.local_addr().unwrap());
        let routes: Arc<Mutex<HashMap<String, Handler>>> = Default::default();
        let log: Arc<Mutex<Vec<Req>>> = Default::default();
        let retry: Arc<Mutex<Option<u64>>> = Default::default();
        let reset: Arc<Mutex<Option<u64>>> = Default::default();
        let (r, l, ra, rs) = (routes.clone(), log.clone(), retry.clone(), reset.clone());
        std::thread::spawn(move || {
            for stream in listener.incoming().flatten() {
                let (r, l, ra, rs) = (r.clone(), l.clone(), ra.clone(), rs.clone());
                std::thread::spawn(move || serve(stream, r, l, ra, rs));
            }
        });
        Mock {
            url,
            routes,
            log,
            retry,
            reset,
        }
    }
    /// Constant 200 answer.
    pub fn route(&self, path: &str, body: Value) -> &Self {
        let s = body.to_string();
        self.route_fn(path, move |_| (200, s.clone()))
    }
    /// Answers in order; the last one repeats.
    pub fn seq(&self, path: &str, bodies: Vec<Value>) -> &Self {
        let mut i = 0;
        self.route_fn(path, move |_| {
            let b = bodies[i.min(bodies.len() - 1)].to_string();
            i += 1;
            (200, b)
        })
    }
    pub fn route_fn(
        &self,
        path: &str,
        f: impl FnMut(&Value) -> (u16, String) + Send + 'static,
    ) -> &Self {
        self.routes.lock().unwrap().insert(path.into(), Box::new(f));
        self
    }
    pub fn requests(&self) -> Vec<Req> {
        self.log.lock().unwrap().clone()
    }
    /// Retry-After seconds sent with every 429.
    pub fn retry_after(&self, s: u64) {
        *self.retry.lock().unwrap() = Some(s);
    }
    /// Every 429 carries OpenRouter's X-RateLimit-Reset, this many milliseconds after it is sent.
    pub fn reset_in(&self, ms: u64) {
        *self.reset.lock().unwrap() = Some(ms);
    }
    /// Header value of the last request to `path`.
    pub fn header(&self, path: &str, name: &str) -> Option<String> {
        let r = self.requests().into_iter().rev().find(|r| r.path == path)?;
        r.headers.into_iter().find(|h| h.0 == name).map(|h| h.1)
    }
    pub fn count(&self, path: &str) -> usize {
        self.requests().iter().filter(|r| r.path == path).count()
    }
}

fn serve(
    stream: std::net::TcpStream,
    routes: Arc<Mutex<HashMap<String, Handler>>>,
    log: Arc<Mutex<Vec<Req>>>,
    retry: Arc<Mutex<Option<u64>>>,
    reset: Arc<Mutex<Option<u64>>>,
) {
    let mut rd = BufReader::new(stream.try_clone().unwrap());
    let mut w = stream;
    loop {
        let mut line = String::new();
        if rd.read_line(&mut line).unwrap_or(0) == 0 {
            return;
        }
        let mut it = line.split_whitespace();
        let (method, path) = (
            it.next().unwrap_or("").to_string(),
            it.next().unwrap_or("").to_string(),
        );
        let mut len = 0usize;
        let mut headers = vec![];
        loop {
            let mut h = String::new();
            rd.read_line(&mut h).unwrap();
            if h.trim().is_empty() {
                break;
            }
            if let Some((k, v)) = h.split_once(':') {
                headers.push((k.trim().to_lowercase(), v.trim().to_string()));
                if k.eq_ignore_ascii_case("content-length") {
                    len = v.trim().parse().unwrap_or(0);
                }
            }
        }
        let mut buf = vec![0u8; len];
        rd.read_exact(&mut buf).unwrap();
        let body: Value = serde_json::from_slice(&buf).unwrap_or(Value::Null);
        log.lock().unwrap().push(Req {
            method,
            path: path.clone(),
            body: body.clone(),
            headers,
        });
        let (code, out) = match routes.lock().unwrap().get_mut(&path) {
            Some(f) => f(&body),
            None => (404, "{}".into()),
        };
        // status 1: no answer for a minute (slept here: a handler that sleeps holds up every route)
        if code == 1 {
            std::thread::sleep(std::time::Duration::from_secs(60));
        }
        // status 0: the connection is dropped without an answer
        if code <= 1 {
            return;
        }
        let mut extra = match (code, *retry.lock().unwrap()) {
            (429, Some(s)) => format!("Retry-After: {s}\r\n"),
            _ => String::new(),
        };
        if let (429, Some(ms)) = (code, *reset.lock().unwrap()) {
            let now = std::time::UNIX_EPOCH.elapsed().unwrap().as_millis() as u64;
            extra.push_str(&format!("X-RateLimit-Reset: {}\r\n", now + ms));
        }
        // A 3xx answer carries its body as the Location target.
        let resp = if (300..400).contains(&code) {
            format!("HTTP/1.1 {code} X\r\nLocation: {out}\r\nContent-Length: 0\r\n\r\n")
        } else {
            format!("HTTP/1.1 {code} X\r\nContent-Type: application/json\r\n{extra}Content-Length: {}\r\n\r\n{out}", out.len())
        };
        if w.write_all(resp.as_bytes()).is_err() {
            return;
        }
    }
}
