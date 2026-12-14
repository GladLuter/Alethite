mod common;
use common::Mock;
use serde_json::{json, Value};
use std::io::Write;
use std::path::PathBuf;
use std::process::{Command, Stdio};

const CHAT: &str = "/v1/chat/completions";
const PRINT1: &str = "python -c \"print(1)\"";

fn call(name: &str, args: Value) -> Value {
    json!({"choices": [{"message": {"role": "assistant", "content": null, "tool_calls": [
        {"id": "c1", "type": "function", "function": {"name": name, "arguments": args.to_string()}}]}}]})
}
fn say(t: &str) -> Value {
    json!({"choices": [{"message": {"role": "assistant", "content": t}}]})
}

struct Tmp(PathBuf);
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
fn tmp(name: &str) -> Tmp {
    let d = std::env::temp_dir().join(format!("alethite-coder-{}-{name}", std::process::id()));
    let _ = std::fs::remove_dir_all(&d);
    std::fs::create_dir_all(&d).unwrap();
    Tmp(d)
}

/// Runs the engine as coder; returns the final result line.
fn run(m: &Mock, root: &PathBuf, commands: &[&str], steps: u64, seconds: u64) -> Value {
    let task = json!({"role": "coder", "task": "work", "commands": commands, "root": root,
        "backend": {"kind": "ollama", "url": m.url, "model": "m"},
        "limits": {"steps": steps, "seconds": seconds, "resultChars": 20000}, "usageFile": "x"});
    let mut c = Command::new(env!("CARGO_BIN_EXE_alethite-engine")).arg("run").stdin(Stdio::piped()).stdout(Stdio::piped()).spawn().unwrap();
    c.stdin.take().unwrap().write_all(task.to_string().as_bytes()).unwrap();
    let out = c.wait_with_output().unwrap();
    let last = String::from_utf8_lossy(&out.stdout).lines().last().unwrap().to_string();
    serde_json::from_str(&last).unwrap()
}

fn tool_results(m: &Mock) -> Vec<String> {
    let reqs = m.requests();
    reqs.last().unwrap().body["messages"].as_array().unwrap().iter().filter(|x| x["role"] == "tool").map(|x| x["content"].as_str().unwrap().to_string()).collect()
}

/// One scripted call per item, then a final answer.
fn script(m: &Mock, calls: Vec<Value>) {
    let mut v = calls;
    v.push(say("end"));
    m.seq(CHAT, v);
}

#[test]
fn coder_edits_and_runs_the_named_command() {
    let root = tmp("ok");
    std::fs::write(root.join("a.py"), "print(0)\n").unwrap();
    let m = Mock::start();
    script(&m, vec![call("edit_file", json!({"path": "a.py", "old": "print(0)", "new": "print(2)"})), call("run_command", json!({"command": PRINT1}))]);
    let r = run(&m, &root, &[PRINT1], 30, 60);
    assert_eq!(r["ok"], json!(true), "{r}");
    assert_eq!(r["filesChanged"], json!(["a.py"]));
    assert_eq!(r["commandsRun"], json!([{"command": PRINT1, "exitCode": 0}]));
    assert_eq!(std::fs::read_to_string(root.join("a.py")).unwrap(), "print(2)\n");
    let res = tool_results(&m);
    assert!(res[1].contains("exit code: 0") && res[1].contains('1'), "{res:?}");
}

#[test]
fn command_not_named_is_refused() {
    let root = tmp("cmd");
    std::fs::write(root.join("a.py"), "x").unwrap();
    let bad = [
        "python -c \"print(1)\" && del a.py".to_string(),
        "python -c \"print(2)\"".to_string(),
        format!("{PRINT1} "),
        "python -c \"open('marker','w')\"".to_string(),
        "PYTHON -c \"print(1)\"".to_string(),
    ];
    let m = Mock::start();
    script(&m, bad.iter().map(|c| call("run_command", json!({"command": c}))).collect());
    let r = run(&m, &root, &[PRINT1], 30, 60);
    assert_eq!(r["commandsRun"], json!([]));
    let res = tool_results(&m);
    assert_eq!(res.len(), bad.len());
    assert!(res.iter().all(|x| x.starts_with("refused")), "{res:?}");
    assert!(!root.join("marker").exists() && root.join("a.py").exists());
}

#[test]
fn edit_needs_exactly_one_match() {
    let root = tmp("edit");
    std::fs::write(root.join("a.txt"), "x x").unwrap();
    let m = Mock::start();
    script(&m, vec![call("edit_file", json!({"path": "a.txt", "old": "y", "new": "z"})), call("edit_file", json!({"path": "a.txt", "old": "x", "new": "z"}))]);
    let r = run(&m, &root, &[], 30, 60);
    let res = tool_results(&m);
    assert!(res[0].starts_with("refused") && res[0].contains("found 0"), "{res:?}");
    assert!(res[1].starts_with("refused") && res[1].contains("found 2"), "{res:?}");
    assert_eq!(std::fs::read_to_string(root.join("a.txt")).unwrap(), "x x");
    assert_eq!(r["filesChanged"], json!([]));
}

#[test]
fn writes_are_fenced() {
    let base = tmp("fence");
    let root = base.join("root");
    std::fs::create_dir_all(&root).unwrap();
    let mut paths = vec!["../x".to_string(), ".env".to_string(), "sub/.env.local".to_string(), "C:\\Windows\\alethite-x.txt".to_string()];
    // A dangling link inside the root that points outside: never followed (needs symlink rights, else skipped).
    if std::os::windows::fs::symlink_file(base.join("outside.txt"), root.join("link.txt")).is_ok() {
        paths.push("link.txt".into());
    }
    let m = Mock::start();
    script(&m, paths.iter().map(|p| call("write_file", json!({"path": p, "content": "BAD"}))).collect());
    let r = run(&m, &root, &[], 30, 60);
    let res = tool_results(&m);
    assert_eq!(res.len(), paths.len());
    assert!(res.iter().all(|x| x.starts_with("refused") || x.starts_with("cannot")), "{res:?}");
    assert!(!base.join("x").exists() && !base.join("outside.txt").exists() && !root.join(".env").exists());
    assert_eq!(r["filesChanged"], json!([]));
}

#[test]
fn write_creates_and_overwrites_inside_the_root() {
    let root = tmp("write");
    let m = Mock::start();
    script(&m, vec![call("write_file", json!({"path": "d/n.txt", "content": "one"})), call("write_file", json!({"path": "n.txt", "content": "longer text"})), call("write_file", json!({"path": "n.txt", "content": "s"}))]);
    std::fs::create_dir_all(root.join("d")).unwrap();
    let r = run(&m, &root, &[], 30, 60);
    assert_eq!(std::fs::read_to_string(root.join("d/n.txt")).unwrap(), "one");
    assert_eq!(std::fs::read_to_string(root.join("n.txt")).unwrap(), "s");
    assert_eq!(r["filesChanged"], json!(["d/n.txt", "n.txt"]));
}

#[test]
fn write_requested_on_the_last_step_is_not_executed() {
    let root = tmp("last");
    let m = Mock::start();
    script(&m, vec![call("write_file", json!({"path": "late.txt", "content": "x"}))]);
    let r = run(&m, &root, &[], 1, 60);
    assert_eq!(r["ok"], json!(false));
    assert!(!root.join("late.txt").exists());
    assert_eq!(r["filesChanged"], json!([]));
}

#[test]
fn command_runs_without_a_shell() {
    let root = tmp("shell");
    let cmd = "python -c \"import sys; print(sys.argv[1:])\" \"a|b\"";
    let m = Mock::start();
    script(&m, vec![call("run_command", json!({"command": cmd}))]);
    let r = run(&m, &root, &[cmd], 30, 60);
    assert_eq!(r["commandsRun"], json!([{"command": cmd, "exitCode": 0}]));
    assert!(tool_results(&m)[0].contains("['a|b']"), "{:?}", tool_results(&m));
}

#[test]
fn command_is_killed_when_time_runs_out() {
    let root = tmp("slow");
    let cmd = "python -c \"import time; time.sleep(30)\"";
    let m = Mock::start();
    script(&m, vec![call("run_command", json!({"command": cmd})), call("run_command", json!({"command": cmd}))]);
    let t = std::time::Instant::now();
    let r = run(&m, &root, &[cmd], 30, 3);
    assert!(t.elapsed().as_secs() < 15);
    // The budget is spent with the kill, so the model gets no further turn: the record is the proof.
    assert_eq!(r["commandsRun"], json!([{"command": cmd, "exitCode": -1}]), "{r}");
}
