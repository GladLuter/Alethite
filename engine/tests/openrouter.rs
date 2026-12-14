mod common;
use common::Mock;
use serde_json::{json, Value};
use std::io::Write;
use std::process::{Command, Stdio};

const CHAT: &str = "/api/v1/chat/completions";
const KEY: &str = "test-key";

fn say(t: &str) -> Value {
    json!({"choices": [{"message": {"role": "assistant", "content": t}}]})
}

fn spawn(cmd: &str, task: Value) -> (String, Value) {
    spawn_key(cmd, task, true)
}

fn spawn_key(cmd: &str, task: Value, key: bool) -> (String, Value) {
    let mut c = Command::new(env!("CARGO_BIN_EXE_alethite-engine"));
    c.arg(cmd);
    if key {
        c.env("ALETHITE_OPENROUTER_KEY", KEY);
    } else {
        c.env_remove("ALETHITE_OPENROUTER_KEY");
    }
    let mut c = c
        .env("ALETHITE_OPENROUTER_URL", task["_url"].as_str().unwrap())
        .stdin(Stdio::piped())
        .stdout(Stdio::piped())
        .spawn()
        .unwrap();
    c.stdin.take().unwrap().write_all(task.to_string().as_bytes()).unwrap();
    let out = c.wait_with_output().unwrap();
    let s = String::from_utf8_lossy(&out.stdout).into_owned();
    let last = serde_json::from_str(s.lines().last().unwrap()).unwrap();
    (s, last)
}

struct Dir(std::path::PathBuf);
impl Drop for Dir {
    fn drop(&mut self) {
        let _ = std::fs::remove_dir_all(&self.0);
    }
}
fn dir(name: &str) -> Dir {
    let d = std::env::temp_dir().join(format!("alethite-or-{}-{name}", std::process::id()));
    let _ = std::fs::remove_dir_all(&d);
    std::fs::create_dir_all(&d).unwrap();
    Dir(d)
}

fn run(m: &Mock, d: &Dir, seconds: u64) -> (String, Value, String) {
    let usage = d.0.join("usage.json");
    let task = json!({"role": "scout", "task": "look", "commands": [], "root": d.0,
        "backend": {"kind": "openrouter", "url": "", "model": "free/m"},
        "limits": {"steps": 5, "seconds": seconds, "resultChars": 20000},
        "usageFile": usage, "_url": format!("{}/api/v1", m.url)});
    let (s, v) = spawn("run", task);
    (s, v, std::fs::read_to_string(&usage).unwrap_or_default())
}

#[test]
fn key_goes_in_header_only() {
    let m = Mock::start();
    m.route(CHAT, say("done"));
    let d = dir("key");
    let (stdout, v, usage) = run(&m, &d, 30);
    assert_eq!(v["ok"], true, "{v}");
    assert_eq!(m.header(CHAT, "authorization").as_deref(), Some("Bearer test-key"));
    assert!(!stdout.contains(KEY) && !usage.contains(KEY));
    assert!(m.requests().iter().all(|r| !r.body.to_string().contains(KEY)));
}

#[test]
fn rate_limit_waits_then_stops() {
    let m = Mock::start();
    let mut n = 0;
    m.route_fn(CHAT, move |_| {
        n += 1;
        if n == 1 { (429, "{\"error\":{\"message\":\"slow down\"}}".into()) } else { (200, say("ok").to_string()) }
    });
    m.retry_after(1);
    let d = dir("rl1");
    let (_, v, _) = run(&m, &d, 30);
    assert_eq!((v["ok"].clone(), v["requests"].clone()), (json!(true), json!(2)), "{v}");

    let m = Mock::start();
    m.route_fn(CHAT, |_| (429, "{\"error\":{\"message\":\"slow down\"}}".into()));
    m.retry_after(1);
    let d = dir("rl2");
    let (_, v, usage) = run(&m, &d, 3);
    assert_eq!(v["ok"], false);
    assert!(v["error"].as_str().unwrap().contains("rate limit"), "{v}");
    let n = m.count(CHAT);
    assert!(n >= 2, "{n}");
    assert_eq!(v["requests"], json!(n));
    let u: Value = serde_json::from_str(&usage).unwrap();
    assert_eq!(u.as_object().unwrap().values().next().unwrap()["openrouter"], json!(n));

    // a spent daily limit is final at once
    let m = Mock::start();
    m.route_fn(CHAT, |_| (429, "{\"error\":{\"message\":\"Rate limit exceeded: free-models-per-day\"}}".into()));
    m.retry_after(1);
    let d = dir("rl3");
    let (_, v, _) = run(&m, &d, 30);
    assert_eq!((m.count(CHAT), v["ok"].clone()), (1, json!(false)));
    assert!(v["error"].as_str().unwrap().contains("daily"), "{v}");
}

#[test]
fn daily_counter_counts_failures() {
    let m = Mock::start();
    let call = json!({"choices": [{"message": {"role": "assistant", "content": null, "tool_calls": [
        {"id": "c1", "type": "function", "function": {"name": "list_dir", "arguments": "{}"}}]}}]}).to_string();
    let mut n = 0;
    m.route_fn(CHAT, move |_| {
        n += 1;
        match n {
            1 => (200, call.clone()),
            2 => (500, "{}".into()),
            _ => (200, say("x").to_string()),
        }
    });
    let d = dir("daily");
    let _ = run(&m, &d, 30);
    let u: Value = serde_json::from_str(&std::fs::read_to_string(d.0.join("usage.json")).unwrap()).unwrap();
    assert_eq!(u.as_object().unwrap().values().next().unwrap()["openrouter"], json!(2));
    // a second run adds to the same day: 1 more request
    let m2 = Mock::start();
    m2.route(CHAT, say("x"));
    let _ = run(&m2, &d, 30);
    let u: Value = serde_json::from_str(&std::fs::read_to_string(d.0.join("usage.json")).unwrap()).unwrap();
    assert_eq!(u.as_object().unwrap().values().next().unwrap()["openrouter"], json!(3));
}

#[test]
fn text_instead_of_tool_call_is_a_plain_answer() {
    let m = Mock::start();
    m.route(CHAT, say("I think the answer is 42"));
    let d = dir("text");
    let (_, v, _) = run(&m, &d, 30);
    assert_eq!((v["ok"].clone(), v["text"].clone()), (json!(true), json!("I think the answer is 42")), "{v}");
}

fn model(id: &str, price: &str, ctx: u64, tools: bool) -> Value {
    json!({"id": id, "context_length": ctx, "pricing": {"prompt": price, "completion": price},
        "supported_parameters": if tools { json!(["tools", "max_tokens"]) } else { json!(["max_tokens"]) }})
}

#[test]
fn catalog_keeps_free_models_with_tools() {
    let m = Mock::start();
    m.route("/api/v1/models", json!({"data": [
        model("paid/a", "0.001", 900000, true), model("free/notools", "0", 800000, false),
        model("free/small", "0", 32000, true), model("free/big", "0", 128000, true)]}));
    let d = dir("cat");
    let usage = d.0.join("usage.json");
    let task = json!({"ollama": null, "openrouter": {"probe": false, "models": []}, "usageFile": usage, "_url": format!("{}/api/v1", m.url)});
    let (_, v) = spawn("check", task);
    let o = &v["openrouter"];
    assert_eq!(o["ok"], true, "{o}");
    assert_eq!(o["free"], json!([{"id": "free/big", "context": 128000}, {"id": "free/small", "context": 32000}]));
    assert_eq!(m.count(CHAT), 0);
    assert_eq!(o["today"], 0);
}

#[test]
fn missing_key_is_an_error_without_a_request() {
    let m = Mock::start();
    m.route(CHAT, say("x"));
    let d = dir("nokey");
    let task = json!({"role": "scout", "task": "look", "commands": [], "root": d.0,
        "backend": {"kind": "openrouter", "url": "", "model": "m"},
        "limits": {"steps": 2, "seconds": 10, "resultChars": 100}, "usageFile": d.0.join("u.json")});
    let out = Command::new(env!("CARGO_BIN_EXE_alethite-engine"))
        .arg("run").env_remove("ALETHITE_OPENROUTER_KEY").env("ALETHITE_OPENROUTER_URL", format!("{}/api/v1", m.url))
        .stdin(Stdio::piped()).stdout(Stdio::piped()).spawn().and_then(|mut c| {
            c.stdin.take().unwrap().write_all(task.to_string().as_bytes()).unwrap();
            c.wait_with_output()
        }).unwrap();
    let v: Value = serde_json::from_slice(&out.stdout).unwrap();
    assert_eq!(v["ok"], false);
    assert!(v["error"].as_str().unwrap().contains("ALETHITE_OPENROUTER_KEY"));
    assert_eq!(m.count(CHAT), 0);
}

#[test]
fn retry_after_zero_is_floored_at_one_second() {
    let m = Mock::start();
    let mut n = 0;
    m.route_fn(CHAT, move |_| {
        n += 1;
        if n == 1 { (429, "{}".into()) } else { (200, say("ok").to_string()) }
    });
    m.retry_after(0);
    let d = dir("ra0");
    let t = std::time::Instant::now();
    let (_, v, _) = run(&m, &d, 30);
    assert_eq!(v["ok"], true, "{v}");
    assert!(t.elapsed() >= std::time::Duration::from_secs(1), "{:?}", t.elapsed());

    let m = Mock::start();
    m.route_fn(CHAT, |_| (429, "{}".into()));
    m.retry_after(0);
    let d = dir("ra0b");
    let (_, v, _) = run(&m, &d, 3);
    assert_eq!(v["ok"], false);
    assert!(m.count(CHAT) <= 5, "{}", m.count(CHAT));
}

#[test]
fn junk_usage_keys_are_dropped() {
    let m = Mock::start();
    m.route(CHAT, say("x"));
    let d = dir("junk");
    std::fs::write(d.0.join("usage.json"), r#"{"zzzz":{"openrouter":9},"2020-01-01":{"openrouter":1}}"#).unwrap();
    let (_, _, usage) = run(&m, &d, 30);
    let u: Value = serde_json::from_str(&usage).unwrap();
    assert!(u.get("zzzz").is_none(), "{u}");
    assert!(u.get("2020-01-01").is_some(), "{u}");
    // a corrupt file starts fresh
    std::fs::write(d.0.join("usage.json"), "not json").unwrap();
    let (_, _, usage) = run(&m, &d, 30);
    assert_eq!(serde_json::from_str::<Value>(&usage).unwrap().as_object().unwrap().len(), 1);
}

fn probe_task(d: &Dir, m: &Mock) -> Value {
    json!({"ollama": null, "openrouter": {"probe": true, "models": []}, "usageFile": d.0.join("usage.json"), "_url": format!("{}/api/v1", m.url)})
}

fn three_free(m: &Mock) {
    m.route("/api/v1/models", json!({"data": [model("free/a", "0", 3, true), model("free/b", "0", 2, true), model("free/c", "0", 1, true)]}));
}

#[test]
fn probe_without_key_keeps_the_free_list() {
    let m = Mock::start();
    three_free(&m);
    let d = dir("pnk");
    let (_, v) = spawn_key("check", probe_task(&d, &m), false);
    let o = &v["openrouter"];
    assert_eq!(o["ok"], false, "{o}");
    assert_eq!(o["free"].as_array().unwrap().len(), 3, "{o}");
    assert!(o["error"].as_str().unwrap().contains("ALETHITE_OPENROUTER_KEY"));
    assert_eq!(m.count(CHAT), 0);
}

#[test]
fn probes_stop_at_the_daily_limit() {
    let m = Mock::start();
    three_free(&m);
    m.route_fn(CHAT, |_| (429, r#"{"error":{"message":"free-models-per-day"}}"#.into()));
    let d = dir("pdaily");
    let (_, v) = spawn("check", probe_task(&d, &m));
    let o = &v["openrouter"];
    assert_eq!(m.count(CHAT), 1, "{o}");
    assert_eq!(o["ok"], false, "{o}");
    assert!(o["error"].as_str().unwrap().contains("daily"), "{o}");
    assert_eq!(o["free"].as_array().unwrap().len(), 3);
}

#[test]
fn probe_429_without_retry_after_is_bounded_and_moves_on() {
    let m = Mock::start();
    m.route("/api/v1/models", json!({"data": [model("free/a", "0", 3, true), model("free/b", "0", 2, true)]}));
    m.route_fn(CHAT, |_| (429, "{}".into()));
    let d = dir("pbound");
    let t = std::time::Instant::now();
    let (_, v) = spawn("check", probe_task(&d, &m));
    let o = &v["openrouter"];
    assert!(t.elapsed() < std::time::Duration::from_secs(50), "{:?}", t.elapsed());
    assert_eq!(o["probes"].as_array().unwrap().len(), 2, "{o}");
    assert_eq!(m.count(CHAT), 8, "4 tries per model: {o}");
    assert_eq!(o["today"], 8, "{o}");
}

#[test]
fn probe_429_with_retry_after_then_succeeds() {
    let m = Mock::start();
    m.route("/api/v1/models", json!({"data": [model("free/a", "0", 3, true)]}));
    let call = json!({"choices": [{"message": {"role": "assistant", "content": null, "tool_calls": [
        {"id": "c1", "type": "function", "function": {"name": "read_file", "arguments": "{\"path\":\"n.txt\"}"}}]}}]}).to_string();
    let mut n = 0;
    m.route_fn(CHAT, move |_| {
        n += 1;
        match n {
            1 => (429, "{}".into()),
            2 => (200, call.clone()),
            _ => (200, say("4817").to_string()),
        }
    });
    m.retry_after(1);
    let d = dir("pra");
    let (_, v) = spawn("check", probe_task(&d, &m));
    let o = &v["openrouter"];
    assert_eq!(o["probes"][0]["ok"], true, "{o}");
    assert_eq!(m.count(CHAT), 3, "{o}");
}
