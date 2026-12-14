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
    run_with(m, root, commands, steps, seconds, &[], None)
}

fn run_with(m: &Mock, root: &PathBuf, commands: &[&str], steps: u64, seconds: u64, env: &[(&str, &str)], cwd: Option<&PathBuf>) -> Value {
    let task = json!({"role": "coder", "task": "work", "commands": commands, "root": root,
        "backend": {"kind": "ollama", "url": m.url, "model": "m"},
        "limits": {"steps": steps, "seconds": seconds, "resultChars": 20000}, "usageFile": "x"});
    let mut cmd = Command::new(env!("CARGO_BIN_EXE_alethite-engine"));
    cmd.arg("run").stdin(Stdio::piped()).stdout(Stdio::piped()).envs(env.iter().copied());
    if let Some(d) = cwd {
        cmd.current_dir(d);
    }
    let mut c = cmd.spawn().unwrap();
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
    assert!(res[1].starts_with("exit code: 0\nstdout:\n1"), "{res:?}");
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
    // Dangling links inside the root that point outside are never followed: the write replaces the link
    // itself (rename) and nothing lands outside. Symlinks need rights (else skipped); junctions need none.
    let mut links = vec!["jmiss".to_string()];
    if std::os::windows::fs::symlink_file(base.join("outside.txt"), root.join("link.txt")).is_ok() {
        links.push("link.txt".into());
    }
    // Junctions need no privilege: one to a missing target, one to a real folder outside the root.
    let out_dir = base.join("outside");
    std::fs::create_dir_all(&out_dir).unwrap();
    for (name, target) in [("jmiss", base.join("nowhere")), ("jreal", out_dir.clone())] {
        let st = Command::new("cmd").args(["/C", "mklink", "/J"]).arg(root.join(name)).arg(target).stdout(Stdio::null()).status().unwrap();
        assert!(st.success());
    }
    paths.extend(["jmiss/x.txt".to_string(), "jreal/x.txt".to_string()]);
    let refused = paths.len();
    paths.extend(links.clone());
    let m = Mock::start();
    script(&m, paths.iter().map(|p| call("write_file", json!({"path": p, "content": "BAD"}))).collect());
    let r = run(&m, &root, &[], 30, 60);
    let res = tool_results(&m);
    assert_eq!(res.len(), paths.len());
    assert!(!base.join("nowhere").exists() && std::fs::read_dir(&out_dir).unwrap().count() == 0);
    assert!(res[..refused].iter().all(|x| x.starts_with("refused") || x.starts_with("cannot")), "{res:?}");
    assert!(res[refused..].iter().all(|x| x.starts_with("wrote")), "{res:?}");
    assert!(!base.join("x").exists() && !base.join("outside.txt").exists() && !root.join(".env").exists());
    assert_eq!(r["filesChanged"], json!(links));
    assert_eq!(std::fs::read_to_string(root.join("jmiss")).unwrap(), "BAD");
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

fn listing(d: &PathBuf) -> Vec<String> {
    let mut v: Vec<String> = std::fs::read_dir(d).unwrap().map(|e| e.unwrap().file_name().to_string_lossy().into_owned()).collect();
    v.sort();
    v
}

#[test]
fn child_does_not_see_the_openrouter_key() {
    let root = tmp("key");
    let cmd = "python -c \"import os; print(os.environ.get('ALETHITE_OPENROUTER_KEY'))\"";
    let m = Mock::start();
    script(&m, vec![call("run_command", json!({"command": cmd}))]);
    run_with(&m, &root, &[cmd], 30, 60, &[("ALETHITE_OPENROUTER_KEY", "test-secret")], None);
    let res = tool_results(&m);
    assert!(res[0].contains("None") && !res[0].contains("test-secret"), "{res:?}");
}

#[test]
fn timeout_kills_grandchildren() {
    let root = tmp("grand");
    std::fs::write(root.join("child.py"), "import time\ntime.sleep(4)\nopen('marker','w').write('x')\n").unwrap();
    std::fs::write(root.join("parent.py"), "import subprocess, sys, time\nsubprocess.Popen([sys.executable, 'child.py'])\ntime.sleep(30)\n").unwrap();
    let m = Mock::start();
    script(&m, vec![call("run_command", json!({"command": "python parent.py"}))]);
    let t = std::time::Instant::now();
    let r = run(&m, &root, &["python parent.py"], 30, 1);
    assert_eq!(r["commandsRun"], json!([{"command": "python parent.py", "exitCode": -1}]), "{r}");
    std::thread::sleep(std::time::Duration::from_secs(6).saturating_sub(t.elapsed()));
    assert!(!root.join("marker").exists(), "grandchild survived the kill");
}

#[test]
fn relative_program_resolves_against_the_root() {
    let root = tmp("rel");
    let other = tmp("rel-cwd");
    for (d, who) in [(&root, "from-root"), (&other, "from-cwd")] {
        std::fs::create_dir_all(d.join("sub")).unwrap();
        std::fs::write(d.join("sub").join("t.cmd"), format!("@echo {who}\r\n")).unwrap();
    }
    let cmd = r"sub\t.cmd";
    let m = Mock::start();
    script(&m, vec![call("run_command", json!({"command": cmd}))]);
    let r = run_with(&m, &root, &[cmd], 30, 60, &[], Some(&other));
    assert_eq!(r["commandsRun"], json!([{"command": cmd, "exitCode": 0}]), "{r}");
    assert!(tool_results(&m)[0].contains("from-root"), "{:?}", tool_results(&m));
}

#[test]
fn empty_command_is_refused() {
    let root = tmp("empty");
    let m = Mock::start();
    script(&m, vec![call("run_command", json!({"command": ""})), call("run_command", json!({"command": "  "})), call("run_command", json!({}))]);
    let r = run(&m, &root, &["", "  "], 30, 60);
    assert_eq!(r["commandsRun"], json!([]));
    assert!(tool_results(&m).iter().all(|x| x.starts_with("refused")), "{:?}", tool_results(&m));
}

#[test]
fn failed_write_keeps_the_original_and_leaves_no_temp_file() {
    let root = tmp("atomic");
    let f = root.join("a.txt");
    std::fs::write(&f, "keep").unwrap();
    let ro = |on: bool| {
        let mut p = std::fs::metadata(&f).unwrap().permissions();
        p.set_readonly(on);
        std::fs::set_permissions(&f, p).unwrap();
    };
    ro(true);
    let m = Mock::start();
    script(&m, vec![call("write_file", json!({"path": "a.txt", "content": "new"})), call("write_file", json!({"path": "b.txt", "content": "ok"}))]);
    let r = run(&m, &root, &[], 30, 60);
    let res = tool_results(&m);
    ro(false);
    assert!(res[0].starts_with("cannot write"), "{res:?}");
    assert_eq!(std::fs::read_to_string(&f).unwrap(), "keep");
    assert_eq!(listing(&root), ["a.txt", "b.txt"]);
    assert_eq!(r["filesChanged"], json!(["b.txt"]));
}

#[test]
fn edit_refuses_a_big_file() {
    let root = tmp("big");
    std::fs::write(root.join("big.txt"), "a".repeat(1_000_001)).unwrap();
    let m = Mock::start();
    script(&m, vec![call("edit_file", json!({"path": "big.txt", "old": "a", "new": "b"}))]);
    let r = run(&m, &root, &[], 30, 60);
    let res = tool_results(&m);
    assert!(res[0].starts_with("refused") && res[0].contains("too large"), "{res:?}");
    assert_eq!(r["filesChanged"], json!([]));
}

#[test]
fn command_output_is_labelled_and_stderr_survives_big_stdout() {
    let root = tmp("out");
    let cmd = "python -c \"import sys; print('x'*100000); sys.stderr.write('ERRMARK')\"";
    let m = Mock::start();
    script(&m, vec![call("run_command", json!({"command": cmd}))]);
    run(&m, &root, &[cmd], 30, 60);
    let r = &tool_results(&m)[0];
    assert!(r.starts_with("exit code: 0\nstdout:\nxxx") && r.contains("\nstderr:\nERRMARK"), "{}", &r[..60]);
}

#[test]
fn bare_cmd_name_refusal_explains_itself() {
    let root = tmp("bare");
    std::fs::write(root.join("tool.cmd"), "@echo hi\r\n").unwrap();
    let m = Mock::start();
    script(&m, vec![call("run_command", json!({"command": "tool"}))]);
    run(&m, &root, &["tool"], 30, 60);
    let r = &tool_results(&m)[0];
    assert!(r.contains(".exe") && r.contains("full name"), "{r}");
}

#[test]
fn write_to_the_root_itself_is_refused_before_any_file_is_made() {
    let parent = tmp("n1");
    let root = parent.join("root");
    std::fs::create_dir_all(root.join("sub")).unwrap();
    let m = Mock::start();
    script(&m, vec![call("write_file", json!({"path": "", "content": "x"})), call("write_file", json!({"path": ".", "content": "x"})), call("write_file", json!({"path": "sub/..", "content": "x"})), call("write_file", json!({"content": "x"}))]);
    run(&m, &root, &[], 30, 60);
    let res = tool_results(&m);
    assert!(res.iter().all(|x| x.contains("project folder")), "{res:?}");
    assert_eq!(listing(&parent), ["root"]);
}
