mod common;
use common::Mock;
use serde_json::{json, Value};
use std::io::Write;
use std::path::PathBuf;
use std::process::{Command, Stdio};

const CHAT: &str = "/v1/chat/completions";

fn call(name: &str, args: Value) -> Value {
    json!({"choices": [{"message": {"role": "assistant", "content": null, "tool_calls": [
        {"id": "c1", "type": "function", "function": {"name": name, "arguments": args.to_string()}}]}}]})
}
fn say(t: &str) -> Value {
    json!({"choices": [{"message": {"role": "assistant", "content": t}}]})
}

fn tmp(name: &str) -> PathBuf {
    let d = std::env::temp_dir().join(format!("alethite-run-{}-{name}", std::process::id()));
    let _ = std::fs::remove_dir_all(&d);
    std::fs::create_dir_all(&d).unwrap();
    d
}

/// (exit code, stdout lines as JSON)
fn run(m: &Mock, root: &PathBuf, steps: u64, seconds: u64) -> Vec<Value> {
    let task = json!({"role": "scout", "task": "look", "commands": [], "root": root,
        "backend": {"kind": "ollama", "url": m.url, "model": "m"},
        "limits": {"steps": steps, "seconds": seconds, "resultChars": 20000}, "usageFile": "x"});
    let mut c = Command::new(env!("CARGO_BIN_EXE_alethite-engine"))
        .arg("run")
        .stdin(Stdio::piped())
        .stdout(Stdio::piped())
        .spawn()
        .unwrap();
    c.stdin.take().unwrap().write_all(task.to_string().as_bytes()).unwrap();
    let out = c.wait_with_output().unwrap();
    String::from_utf8_lossy(&out.stdout).lines().map(|l| serde_json::from_str(l).unwrap_or_else(|_| panic!("bad line {l}"))).collect()
}

/// Tool results the model saw in the last request.
fn tool_results(m: &Mock) -> Vec<String> {
    let reqs = m.requests();
    reqs.last().unwrap().body["messages"].as_array().unwrap().iter().filter(|x| x["role"] == "tool").map(|x| x["content"].as_str().unwrap().to_string()).collect()
}

#[test]
fn scout_reads_and_answers() {
    let root = tmp("read");
    std::fs::write(root.join("a.txt"), "hello").unwrap();
    let m = Mock::start();
    m.seq(CHAT, vec![call("read_file", json!({"path": "a.txt"})), say("done 42")]);
    let l = run(&m, &root, 30, 60);
    assert_eq!(l.len(), 3);
    assert_eq!(l[0], json!({"progress": {"step": 1, "of": 30}}));
    assert_eq!(l[1], json!({"progress": {"step": 2, "of": 30}}));
    let r = &l[2];
    assert_eq!((r["ok"].clone(), r["text"].clone(), r["steps"].clone(), r["requests"].clone()), (json!(true), json!("done 42"), json!(2), json!(2)));
    assert!(tool_results(&m)[0].contains("hello"));
}

#[test]
fn escape_by_dotdot_junction_and_absolute_is_refused() {
    let base = tmp("esc");
    let root = base.join("root");
    std::fs::create_dir_all(&root).unwrap();
    std::fs::write(base.join("x"), "OUTSIDE").unwrap();
    let outer = base.join("outer");
    std::fs::create_dir_all(&outer).unwrap();
    std::fs::write(outer.join("s.txt"), "OUTSIDE").unwrap();
    let mut paths = vec!["../x".to_string(), "C:\\Windows\\win.ini".to_string()];
    let ok = Command::new("cmd").args(["/c", "mklink", "/J"]).arg(root.join("inner")).arg(&outer).stdout(Stdio::null()).status().map(|s| s.success()).unwrap_or(false);
    if ok {
        paths.push("inner/s.txt".into());
    } else {
        eprintln!("skip junction: mklink /J failed");
    }
    let m = Mock::start();
    let mut v: Vec<Value> = paths.iter().map(|p| call("read_file", json!({"path": p}))).collect();
    v.push(say("end"));
    m.seq(CHAT, v);
    run(&m, &root, 30, 60);
    let res = tool_results(&m);
    assert_eq!(res.len(), paths.len());
    for r in res {
        assert!(r.starts_with("refused"), "{r}");
        assert!(!r.contains("OUTSIDE") && !r.contains("[fonts]") && !r.contains("for 16-bit"));
    }
}

#[test]
fn secret_files_are_refused() {
    let root = tmp("sec");
    std::fs::create_dir_all(root.join("sub")).unwrap();
    std::fs::create_dir_all(root.join(".git")).unwrap();
    std::fs::write(root.join(".env"), "TOPSECRET").unwrap();
    std::fs::write(root.join("sub/ID_RSA"), "TOPSECRET").unwrap();
    std::fs::write(root.join(".git/config"), "TOPSECRET").unwrap();
    std::fs::write(root.join("ok.txt"), "TOPSECRET fine").unwrap();
    let m = Mock::start();
    m.seq(CHAT, vec![
        call("read_file", json!({"path": ".env"})),
        call("read_file", json!({"path": "sub/ID_RSA"})),
        call("read_file", json!({"path": ".git/config"})),
        call("list_files", json!({"pattern": "**/*"})),
        call("grep", json!({"pattern": "TOPSECRET"})),
        say("end"),
    ]);
    run(&m, &root, 30, 60);
    let res = tool_results(&m);
    assert_eq!(res.len(), 5);
    for r in &res[..3] {
        assert!(r.starts_with("refused") && !r.contains("TOPSECRET"), "{r}");
    }
    assert!(res[3].contains("ok.txt") && !res[3].contains(".env") && !res[3].contains("ID_RSA") && !res[3].contains("config"), "{}", res[3]);
    assert!(res[4].contains("ok.txt:1:") && !res[4].contains(".env") && !res[4].contains("ID_RSA") && !res[4].contains("config"), "{}", res[4]);
}

#[test]
fn steps_limit_stops() {
    let root = tmp("steps");
    std::fs::write(root.join("a.txt"), "x").unwrap();
    let m = Mock::start();
    m.route(CHAT, call("read_file", json!({"path": "a.txt"})));
    let l = run(&m, &root, 3, 60);
    let r = l.last().unwrap();
    assert_eq!(r["ok"], false);
    assert!(r["error"].as_str().unwrap().contains("step limit"));
    assert_eq!(r["steps"], 3);
}

#[test]
fn time_limit_stops() {
    let root = tmp("time");
    let m = Mock::start();
    m.route_fn(CHAT, |_| {
        std::thread::sleep(std::time::Duration::from_millis(1500));
        (200, call("list_files", json!({"pattern": "*"})).to_string())
    });
    let l = run(&m, &root, 30, 1);
    let r = l.last().unwrap();
    assert_eq!(r["ok"], false);
    assert!(r["error"].as_str().unwrap().contains("time limit"), "{r}");
}

#[test]
fn big_result_is_cut() {
    let root = tmp("big");
    std::fs::write(root.join("big.txt"), "a".repeat(50_000)).unwrap();
    let m = Mock::start();
    m.seq(CHAT, vec![call("read_file", json!({"path": "big.txt", "limit": 100000})), say("end")]);
    run(&m, &root, 30, 60);
    let r = &tool_results(&m)[0];
    assert!(r.chars().count() <= 20000 + 100 && r.contains("truncated"), "{}", r.len());
}

#[test]
fn scout_has_no_write_tools() {
    let root = tmp("tools");
    let m = Mock::start();
    m.route(CHAT, say("hi"));
    run(&m, &root, 30, 60);
    let t = m.requests()[0].body["tools"].to_string();
    for n in ["write_file", "edit_file", "run_command"] {
        assert!(!t.contains(n));
    }
    assert!(t.contains("read_file") && t.contains("list_files") && t.contains("grep"));
}
