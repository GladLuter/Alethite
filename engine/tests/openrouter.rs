mod common;
use common::{call, engine, say, tmp, Mock, Tmp};
use serde_json::{json, Value};

const CHAT: &str = "/api/v1/chat/completions";
const KEY: &str = "test-key";

fn spawn(cmd: &str, task: Value) -> (String, Value) {
    spawn_key(cmd, task, true)
}

fn spawn_key(cmd: &str, task: Value, key: bool) -> (String, Value) {
    let url = task["_url"].as_str().unwrap();
    let env = if key {
        vec![
            ("ALETHITE_OPENROUTER_URL", url),
            ("ALETHITE_OPENROUTER_KEY", KEY),
        ]
    } else {
        vec![("ALETHITE_OPENROUTER_URL", url)]
    };
    let out = engine(cmd, task.to_string(), &env, None);
    let s = String::from_utf8_lossy(&out.stdout).into_owned();
    let last = serde_json::from_str(s.lines().last().unwrap()).unwrap();
    (s, last)
}

fn run(m: &Mock, d: &Tmp, seconds: u64) -> (String, Value, String) {
    let usage = d.join("usage.json");
    let task = json!({"role": "scout", "task": "look", "commands": [], "root": **d,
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
    let d = tmp("key");
    let (stdout, v, usage) = run(&m, &d, 30);
    assert_eq!(v["ok"], true, "{v}");
    assert_eq!(
        m.header(CHAT, "authorization").as_deref(),
        Some("Bearer test-key")
    );
    assert!(!stdout.contains(KEY) && !usage.contains(KEY));
    assert!(m
        .requests()
        .iter()
        .all(|r| !r.body.to_string().contains(KEY)));
}

#[test]
fn rate_limit_waits_then_stops() {
    let m = Mock::start();
    let mut n = 0;
    m.route_fn(CHAT, move |_| {
        n += 1;
        if n == 1 {
            (429, "{\"error\":{\"message\":\"slow down\"}}".into())
        } else {
            (200, say("ok").to_string())
        }
    });
    m.retry_after(1);
    let d = tmp("rl1");
    let (_, v, _) = run(&m, &d, 30);
    assert_eq!(
        (v["ok"].clone(), v["requests"].clone()),
        (json!(true), json!(2)),
        "{v}"
    );

    let m = Mock::start();
    m.route_fn(CHAT, |_| {
        (429, "{\"error\":{\"message\":\"slow down\"}}".into())
    });
    m.retry_after(1);
    let d = tmp("rl2");
    let (_, v, usage) = run(&m, &d, 3);
    assert_eq!(v["ok"], false);
    assert!(v["error"].as_str().unwrap().contains("rate limit"), "{v}");
    let n = m.count(CHAT);
    assert!(n >= 2, "{n}");
    assert_eq!(v["requests"], json!(n));
    let u: Value = serde_json::from_str(&usage).unwrap();
    assert_eq!(
        u.as_object().unwrap().values().next().unwrap()["openrouter"],
        json!(n)
    );

    // a spent daily limit is final at once
    let m = Mock::start();
    m.route_fn(CHAT, |_| {
        (
            429,
            "{\"error\":{\"message\":\"Rate limit exceeded: free-models-per-day\"}}".into(),
        )
    });
    m.retry_after(1);
    let d = tmp("rl3");
    let (_, v, _) = run(&m, &d, 30);
    assert_eq!((m.count(CHAT), v["ok"].clone()), (1, json!(false)));
    assert!(v["error"].as_str().unwrap().contains("daily"), "{v}");
}

#[test]
fn daily_counter_counts_failures() {
    let m = Mock::start();
    let tool = call("list_dir", json!({})).to_string();
    let mut n = 0;
    m.route_fn(CHAT, move |_| {
        n += 1;
        match n {
            1 => (200, tool.clone()),
            2 => (500, "{}".into()),
            _ => (200, say("x").to_string()),
        }
    });
    let d = tmp("daily");
    let _ = run(&m, &d, 30);
    let u: Value =
        serde_json::from_str(&std::fs::read_to_string(d.join("usage.json")).unwrap()).unwrap();
    assert_eq!(
        u.as_object().unwrap().values().next().unwrap()["openrouter"],
        json!(2)
    );
    // a second run adds to the same day: 1 more request
    let m2 = Mock::start();
    m2.route(CHAT, say("x"));
    let _ = run(&m2, &d, 30);
    let u: Value =
        serde_json::from_str(&std::fs::read_to_string(d.join("usage.json")).unwrap()).unwrap();
    assert_eq!(
        u.as_object().unwrap().values().next().unwrap()["openrouter"],
        json!(3)
    );
}

#[test]
fn text_instead_of_tool_call_is_a_plain_answer() {
    let m = Mock::start();
    m.route(CHAT, say("I think the answer is 42"));
    let d = tmp("text");
    let (_, v, _) = run(&m, &d, 30);
    assert_eq!(
        (v["ok"].clone(), v["text"].clone()),
        (json!(true), json!("I think the answer is 42")),
        "{v}"
    );
}

fn model(id: &str, price: &str, ctx: u64, tools: bool) -> Value {
    json!({"id": id, "context_length": ctx, "pricing": {"prompt": price, "completion": price},
        "supported_parameters": if tools { json!(["tools", "max_tokens"]) } else { json!(["max_tokens"]) }})
}

#[test]
fn catalog_keeps_free_models_with_tools() {
    let m = Mock::start();
    m.route(
        "/api/v1/models",
        json!({"data": [
        model("paid/a", "0.001", 900000, true), model("free/notools", "0", 800000, false),
        model("free/small", "0", 32000, true), model("free/big", "0", 128000, true)]}),
    );
    let d = tmp("cat");
    let usage = d.join("usage.json");
    let task = json!({"ollama": null, "openrouter": {"probe": false, "models": ["old/key-from-an-older-cg-py"]}, "usageFile": usage, "_url": format!("{}/api/v1", m.url)});
    let (_, v) = spawn("check", task);
    let o = &v["openrouter"];
    assert_eq!(o["ok"], true, "{o}");
    assert_eq!(
        o["free"],
        json!([{"id": "free/big", "context": 128000}, {"id": "free/small", "context": 32000}])
    );
    assert_eq!(m.count(CHAT), 0);
    assert_eq!(o["today"], 0);
}

#[test]
fn missing_key_is_an_error_without_a_request() {
    let m = Mock::start();
    m.route(CHAT, say("x"));
    let d = tmp("nokey");
    let task = json!({"role": "scout", "task": "look", "commands": [], "root": *d,
        "backend": {"kind": "openrouter", "url": "", "model": "m"},
        "limits": {"steps": 2, "seconds": 10, "resultChars": 100}, "usageFile": d.join("u.json")});
    let out = engine(
        "run",
        task.to_string(),
        &[("ALETHITE_OPENROUTER_URL", &format!("{}/api/v1", m.url))],
        None,
    );
    let v: Value = serde_json::from_slice(&out.stdout).unwrap();
    assert_eq!(v["ok"], false);
    assert!(v["error"]
        .as_str()
        .unwrap()
        .contains("ALETHITE_OPENROUTER_KEY"));
    assert_eq!(m.count(CHAT), 0);
}

#[test]
fn retry_after_zero_is_floored_at_one_second() {
    let m = Mock::start();
    let mut n = 0;
    m.route_fn(CHAT, move |_| {
        n += 1;
        if n == 1 {
            (429, "{}".into())
        } else {
            (200, say("ok").to_string())
        }
    });
    m.retry_after(0);
    let d = tmp("ra0");
    let t = std::time::Instant::now();
    let (_, v, _) = run(&m, &d, 30);
    assert_eq!(v["ok"], true, "{v}");
    assert!(
        t.elapsed() >= std::time::Duration::from_secs(1),
        "{:?}",
        t.elapsed()
    );

    let m = Mock::start();
    m.route_fn(CHAT, |_| (429, "{}".into()));
    m.retry_after(0);
    let d = tmp("ra0b");
    let (_, v, _) = run(&m, &d, 3);
    assert_eq!(v["ok"], false);
    assert!(m.count(CHAT) <= 5, "{}", m.count(CHAT));
}

#[test]
fn junk_usage_keys_are_dropped() {
    let m = Mock::start();
    m.route(CHAT, say("x"));
    let d = tmp("junk");
    std::fs::write(
        d.join("usage.json"),
        r#"{"zzzz":{"openrouter":9},"2099-01-01":{"openrouter":9},"2020-01-01":{"openrouter":1}}"#,
    )
    .unwrap();
    let (_, _, usage) = run(&m, &d, 30);
    let u: Value = serde_json::from_str(&usage).unwrap();
    assert!(u.get("zzzz").is_none(), "{u}");
    assert!(
        u.get("2099-01-01").is_none(),
        "a future day must not push real days out: {u}"
    );
    assert!(u.get("2020-01-01").is_some(), "{u}");
    // a corrupt file starts fresh
    std::fs::write(d.join("usage.json"), "not json").unwrap();
    let (_, _, usage) = run(&m, &d, 30);
    assert_eq!(
        serde_json::from_str::<Value>(&usage)
            .unwrap()
            .as_object()
            .unwrap()
            .len(),
        1
    );
}

fn probe_task(d: &Tmp, m: &Mock) -> Value {
    json!({"ollama": null, "openrouter": {"probe": true}, "usageFile": d.join("usage.json"), "_url": format!("{}/api/v1", m.url)})
}

fn three_free(m: &Mock) {
    m.route("/api/v1/models", json!({"data": [model("free/a", "0", 3, true), model("free/b", "0", 2, true), model("free/c", "0", 1, true)]}));
}

#[test]
fn probe_without_key_keeps_the_free_list() {
    let m = Mock::start();
    three_free(&m);
    let d = tmp("pnk");
    let (_, v) = spawn_key("check", probe_task(&d, &m), false);
    let o = &v["openrouter"];
    assert_eq!(o["ok"], false, "{o}");
    assert_eq!(o["free"].as_array().unwrap().len(), 3, "{o}");
    assert!(o["error"]
        .as_str()
        .unwrap()
        .contains("ALETHITE_OPENROUTER_KEY"));
    assert_eq!(m.count(CHAT), 0);
}

#[test]
fn probes_stop_at_the_daily_limit() {
    let m = Mock::start();
    three_free(&m);
    m.route_fn(CHAT, |_| {
        (429, r#"{"error":{"message":"free-models-per-day"}}"#.into())
    });
    let d = tmp("pdaily");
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
    m.route(
        "/api/v1/models",
        json!({"data": [model("free/a", "0", 3, true), model("free/b", "0", 2, true)]}),
    );
    m.route_fn(CHAT, |_| (429, "{}".into()));
    let d = tmp("pbound");
    let t = std::time::Instant::now();
    let (_, v) = spawn("check", probe_task(&d, &m));
    let o = &v["openrouter"];
    assert!(
        t.elapsed() < std::time::Duration::from_secs(50),
        "{:?}",
        t.elapsed()
    );
    assert_eq!(o["probes"].as_array().unwrap().len(), 2, "{o}");
    assert_eq!(m.count(CHAT), 8, "4 tries per model: {o}");
    assert_eq!(o["today"], 8, "{o}");
}

#[test]
fn probe_429_with_retry_after_then_succeeds() {
    let m = Mock::start();
    m.route(
        "/api/v1/models",
        json!({"data": [model("free/a", "0", 3, true)]}),
    );
    let tool = call("read_file", json!({"path": "n.txt"})).to_string();
    let mut n = 0;
    m.route_fn(CHAT, move |_| {
        n += 1;
        match n {
            1 => (429, "{}".into()),
            2 => (200, tool.clone()),
            _ => (200, say("4817").to_string()),
        }
    });
    m.retry_after(1);
    let d = tmp("pra");
    let (_, v) = spawn("check", probe_task(&d, &m));
    let o = &v["openrouter"];
    assert_eq!(o["probes"][0]["ok"], true, "{o}");
    assert_eq!(m.count(CHAT), 3, "{o}");
}
