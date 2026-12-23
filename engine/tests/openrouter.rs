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

/// The request count of the one day in a usage file's text.
fn day_count(usage: &str) -> Value {
    let u: Value = serde_json::from_str(usage).unwrap();
    u.as_object().unwrap().values().next().unwrap()["openrouter"].clone()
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
fn error_answer_body_is_shown_without_the_key() {
    let m = Mock::start();
    m.route_fn(CHAT, |_| {
        (
            400,
            format!(
                r#"{{"error": {{"message": "context too long for test-key", "pad": "{}"}}}}"#,
                "y".repeat(1000)
            ),
        )
    });
    let d = tmp("body");
    let (stdout, v, _) = run(&m, &d, 30);
    let e = v["error"].as_str().unwrap();
    assert!(
        e.starts_with("chat HTTP 400: ") && e.contains("context too long for ***"),
        "{e}"
    );
    assert!(e.chars().count() < 400 && !stdout.contains(KEY), "{e}");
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
    assert_eq!(day_count(&usage), json!(n));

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
    assert_eq!(
        day_count(&std::fs::read_to_string(d.join("usage.json")).unwrap()),
        json!(3) // the failed request and the one that tried again
    );
    // a second run adds to the same day: 1 more request
    let m2 = Mock::start();
    m2.route(CHAT, say("x"));
    let _ = run(&m2, &d, 30);
    assert_eq!(
        day_count(&std::fs::read_to_string(d.join("usage.json")).unwrap()),
        json!(4)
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

/// How a fake model answers one task of the check's set: `right` gives the known answer, `wrong` a near miss.
#[derive(Clone, Copy, PartialEq)]
enum Skill {
    Right,
    Wrong,
    /// Reads right but never edits (answers "done" at once).
    NoEdit,
    /// Edits with the plain line as search text, which occurs twice: the edit is refused.
    NaiveEdit,
    /// Misses the one task named here (by a word of its prompt), right in the rest.
    Miss(&'static str),
}

/// The answer of a fake model to one request of the task set, by the task's prompt (the first user message).
fn answer(skill: Skill, body: &Value) -> Value {
    let msgs = body["messages"].as_array().unwrap();
    let prompt = msgs[1]["content"].as_str().unwrap();
    let after_tool = msgs.last().unwrap()["role"] == "tool";
    if matches!(skill, Skill::Miss(word) if prompt.contains(word)) {
        return say("no idea");
    }
    if prompt.contains("service billing") {
        return say(if skill == Skill::Wrong {
            "6120"
        } else {
            "7407"
        });
    }
    if prompt.contains("cache_seconds") {
        // one edit a step, then done
        let done = msgs.iter().filter(|m| m["role"] == "tool").count();
        let files = [
            ("svc/cache.ini", "cache_ttl ="),
            ("svc/worker.py", "cache_ttl ="),
            ("svc/queue.yaml", "cache_ttl:"),
        ];
        return match files.get(done) {
            Some((path, old)) if skill != Skill::NoEdit && skill != Skill::Wrong => call(
                "edit_file",
                json!({"path": path, "old": old, "new": old.replace("cache_ttl", "cache_seconds")}),
            ),
            _ => say("done"),
        };
    }
    if prompt.contains("FILES FOLDERS") {
        return say(if skill == Skill::Wrong { "9 4" } else { "7 4" });
    }
    if prompt.contains("max_retries") {
        return say(if skill == Skill::Wrong { "471" } else { "417" });
    }
    if prompt.contains("kumquat-gate") {
        return say(if skill == Skill::Wrong {
            "docs/notes.md:1"
        } else {
            "docs/archive/plan.md:17"
        });
    }
    if after_tool || skill == Skill::NoEdit || skill == Skill::Wrong {
        return say("done");
    }
    let old = if skill == Skill::NaiveEdit {
        "version = 1.4.9"
    } else {
        "\nversion = 1.4.9"
    };
    call(
        "edit_file",
        json!({"path": "src/version.txt", "old": old, "new": old.replace("1.4.9", "1.5.0")}),
    )
}

/// Free models with tools; each answers with its skill, `slow` ones after a pause.
fn models(m: &Mock, list: &[(&'static str, Skill, u64)]) {
    let data: Vec<Value> = list.iter().map(|x| model(x.0, "0", 100, true)).collect();
    m.route("/api/v1/models", json!({ "data": data }));
    let list = list.to_vec();
    m.route_fn(CHAT, move |b| {
        let (_, skill, pause) = *list.iter().find(|x| b["model"] == x.0).unwrap();
        std::thread::sleep(std::time::Duration::from_millis(pause));
        (200, answer(skill, b).to_string())
    });
}

fn suite_task(d: &Tmp, m: &Mock, extra: Value) -> Value {
    let mut t = probe_task(d, m);
    for (k, v) in extra.as_object().unwrap() {
        t["openrouter"][k] = v.clone();
    }
    t
}

fn tested_models(o: &Value) -> Vec<String> {
    o["tested"]
        .as_array()
        .unwrap()
        .iter()
        .map(|t| t["model"].as_str().unwrap().to_string())
        .collect()
}

fn skipped(o: &Value, id: &str) -> String {
    o["skipped"]
        .as_array()
        .unwrap()
        .iter()
        .find(|s| s["model"] == id)
        .map(|s| s["reason"].as_str().unwrap().to_string())
        .unwrap_or_default()
}

/// The models the chat requests went to, in order, without repeats.
fn asked(m: &Mock) -> Vec<String> {
    let mut v: Vec<String> = vec![];
    for r in m.requests().iter().filter(|r| r.path == CHAT) {
        let id = r.body["model"].as_str().unwrap().to_string();
        if v.last() != Some(&id) {
            v.push(id);
        }
    }
    v
}

#[test]
fn best_model_wins_by_correct_answers_then_by_speed() {
    let m = Mock::start();
    models(
        &m,
        &[
            ("free/a", Skill::Wrong, 0),
            ("free/b", Skill::Right, 150),
            ("free/c", Skill::Right, 0),
        ],
    );
    let d = tmp("best");
    let (_, v) = spawn("check", suite_task(&d, &m, json!({"budget": 100})));
    let o = &v["openrouter"];
    assert_eq!(o["ok"], true, "{o}");
    assert_eq!(tested_models(o), ["free/c", "free/b", "free/a"], "{o}");
    assert_eq!(
        (
            o["tested"][0]["score"].clone(),
            o["tested"][0]["of"].clone()
        ),
        (json!(6), json!(6)),
        "{o}"
    );
    assert_eq!(o["tested"][2]["score"], 0, "{o}");
    assert_eq!(v["suite"], 3, "{v}");
    assert_eq!(
        o["tested"][0]["levels"],
        json!({"easy": [2, 2], "medium": [2, 2], "hard": [2, 2]}),
        "{o}"
    );
    // a model that misses an easy task is not asked the hard ones
    assert_eq!(
        o["tested"][2]["levels"],
        json!({"easy": [0, 2], "medium": [0, 2], "hard": [0, 2]}),
        "{o}"
    );
    assert_eq!(
        o["tested"][2]["tasks"][4],
        json!({"id": "chain", "ok": false, "level": "hard", "ran": false}),
        "{o}"
    );
    let hard = m.requests().iter().any(|r| {
        r.path == CHAT && r.body["model"] == "free/a" && r.body.to_string().contains("billing")
    });
    assert!(!hard);
    assert_eq!(
        o["recommend"],
        json!({"scout": "free/c", "coder": "free/c"}),
        "{o}"
    );
    assert_eq!(
        (o["tasks"].clone(), o["worst"].clone(), o["budget"].clone()),
        (json!(6), json!(25), json!(100))
    );
    // 1 + 1 + 1 + 2 + 1 + 4 requests for each right model, 1 each for the four tasks of the wrong one
    assert_eq!(o["today"], 24, "{o}");
}

#[test]
fn at_equal_score_the_hard_tasks_decide_before_the_time() {
    let m = Mock::start();
    models(
        &m,
        &[
            ("free/fast", Skill::Miss("service billing"), 0),
            ("free/deep", Skill::Miss("FILES FOLDERS"), 100),
        ],
    );
    let d = tmp("hardtie");
    let (_, v) = spawn("check", suite_task(&d, &m, json!({"budget": 100})));
    let o = &v["openrouter"];
    assert_eq!(tested_models(o), ["free/deep", "free/fast"], "{o}");
    assert_eq!(
        (
            o["tested"][0]["score"].clone(),
            o["tested"][1]["score"].clone()
        ),
        (json!(5), json!(5)),
        "{o}"
    );
}

#[test]
fn what_an_early_stop_leaves_goes_to_the_next_model() {
    let m = Mock::start();
    models(
        &m,
        &[
            ("free/a", Skill::Miss("max_retries"), 0),
            ("free/b", Skill::Right, 0),
        ],
    );
    let d = tmp("early");
    // the weak model spends 4 + 1 requests (its edit takes two), and 25 more still fit
    let (_, v) = spawn("check", suite_task(&d, &m, json!({"budget": 30})));
    let o = &v["openrouter"];
    assert_eq!(tested_models(o), ["free/b", "free/a"], "{o}");
    assert_eq!(o["today"], 15, "{o}");
}

#[test]
fn the_edit_runs_through_the_real_tools_and_its_trap_is_caught() {
    let m = Mock::start();
    models(
        &m,
        &[
            ("free/naive", Skill::NaiveEdit, 0),
            ("free/noedit", Skill::NoEdit, 0),
        ],
    );
    let d = tmp("edit");
    let (_, v) = spawn("check", suite_task(&d, &m, json!({"budget": 100})));
    let o = &v["openrouter"];
    for t in o["tested"].as_array().unwrap() {
        assert_eq!(t["levels"]["medium"], json!([1, 2]), "{o}");
        assert_eq!(
            t["tasks"][3],
            json!({"id": "edit", "ok": false, "level": "medium", "ran": true}),
            "{o}"
        );
    }
    // the naive edit was refused by the tool (its text occurs twice), and the model saw that
    let refused =
        m.requests().iter().filter(|r| r.path == CHAT).any(|r| {
            r.body["messages"].as_array().unwrap().iter().any(|x| {
                x["role"] == "tool" && x["content"].as_str().unwrap_or("").contains("once")
            })
        });
    assert!(refused, "{o}");
    assert!(o["recommend"]["scout"].is_string(), "{o}");
    assert!(
        o["recommend"].get("coder").is_none(),
        "no model did the edit: {o}"
    );
}

#[test]
fn a_coder_out_of_steps_is_graded_by_its_files_and_a_scout_is_not() {
    let m = Mock::start();
    models(&m, &[("free/a", Skill::Right, 0)]);
    // edits, then looks at its files again until the steps are gone; one scout task never answers either
    m.route_fn(CHAT, |b| {
        let msgs = b["messages"].as_array().unwrap();
        let prompt = msgs[1]["content"].as_str().unwrap();
        let done = msgs.iter().filter(|x| x["role"] == "tool").count();
        let path = ["src/version.txt", "svc/cache.ini"][done % 2];
        let looks = call("read_file", json!({ "path": path }));
        let coder = prompt.contains("src/version.txt") || prompt.contains("cache_seconds");
        let edits = if prompt.contains("cache_seconds") {
            3
        } else {
            1
        };
        let next = if prompt.contains("FILES FOLDERS") || (coder && done >= edits) {
            looks
        } else if prompt.contains("src/version.txt") {
            answer(Skill::Right, &json!({"messages": [{}, msgs[1]]}))
        } else {
            answer(Skill::Right, b)
        };
        (200, next.to_string())
    });
    let d = tmp("steps");
    let (_, v) = spawn("check", suite_task(&d, &m, json!({"budget": 100})));
    let o = &v["openrouter"];
    let ok: Vec<bool> = o["tested"][0]["tasks"]
        .as_array()
        .unwrap()
        .iter()
        .map(|t| t["ok"].as_bool().unwrap())
        .collect();
    assert_eq!(ok, [true, true, false, true, true, true], "{o}");
}

#[test]
fn a_file_the_edit_task_left_behind_does_not_fail_the_rename() {
    let m = Mock::start();
    models(&m, &[("free/a", Skill::Right, 0)]);
    m.route_fn(CHAT, |b| {
        let msgs = b["messages"].as_array().unwrap();
        let prompt = msgs[1]["content"].as_str().unwrap();
        let first = msgs.last().unwrap()["role"] != "tool";
        let next = if first && prompt.contains("src/version.txt") {
            let args = json!({"path": "src/version.txt.bak", "content": "x"});
            call("write_file", args)
        } else {
            answer(Skill::Right, b)
        };
        (200, next.to_string())
    });
    let d = tmp("leftover");
    let (_, v) = spawn("check", suite_task(&d, &m, json!({"budget": 100})));
    let o = &v["openrouter"];
    assert_eq!(o["tested"][0]["levels"]["hard"], json!([2, 2]), "{o}");
}

#[test]
fn a_model_with_too_few_right_answers_is_no_pick() {
    let m = Mock::start();
    models(&m, &[("free/a", Skill::Wrong, 0)]);
    let d = tmp("few");
    let (_, v) = spawn("check", suite_task(&d, &m, json!({"budget": 100})));
    let o = &v["openrouter"];
    assert_eq!(tested_models(o), ["free/a"], "{o}");
    assert_eq!(o["recommend"], json!({}), "{o}");
}

#[test]
fn the_two_easy_tasks_alone_recommend_nobody() {
    let m = Mock::start();
    models(&m, &[("free/a", Skill::Right, 0)]);
    m.route_fn(CHAT, |b| {
        let prompt = b["messages"][1]["content"].as_str().unwrap();
        let easy = prompt.contains("max_retries") || prompt.contains("kumquat-gate");
        let next = if easy {
            answer(Skill::Right, b)
        } else {
            say("no idea")
        };
        (200, next.to_string())
    });
    let d = tmp("two");
    let (_, v) = spawn("check", suite_task(&d, &m, json!({"budget": 100})));
    let o = &v["openrouter"];
    assert_eq!(o["tested"][0]["score"], 2, "{o}");
    assert_eq!(o["recommend"], json!({}), "{o}");
}

#[test]
fn busy_model_is_skipped_at_once_without_waiting() {
    let m = Mock::start();
    m.route(
        "/api/v1/models",
        json!({"data": [model("free/busy", "0", 9, true), model("free/ok", "0", 1, true)]}),
    );
    m.route_fn(CHAT, |b| {
        if b["model"] == "free/busy" {
            return (
                429,
                r#"{"error":{"message":"temporarily rate-limited upstream"}}"#.into(),
            );
        }
        (200, answer(Skill::Right, b).to_string())
    });
    m.retry_after(30);
    let d = tmp("busy");
    let t = std::time::Instant::now();
    let (_, v) = spawn("check", suite_task(&d, &m, json!({"budget": 100})));
    let o = &v["openrouter"];
    assert!(
        t.elapsed() < std::time::Duration::from_secs(20),
        "{:?}",
        t.elapsed()
    );
    assert_eq!(skipped(o, "free/busy"), "busy (429)", "{o}");
    assert_eq!(
        m.requests()
            .iter()
            .filter(|r| r.path == CHAT && r.body["model"] == "free/busy")
            .count(),
        1
    );
    assert_eq!(o["recommend"]["scout"], "free/ok", "{o}");
}

#[test]
fn the_request_budget_is_counted_before_each_model() {
    let m = Mock::start();
    models(
        &m,
        &[
            ("free/a", Skill::Right, 0),
            ("free/b", Skill::Right, 0),
            ("free/c", Skill::Right, 0),
        ],
    );
    let d = tmp("budget");
    // a right model spends 10 requests but needs room for 25: 0+25 and 10+25 fit in 36, 20+25 does not
    let (_, v) = spawn("check", suite_task(&d, &m, json!({"budget": 36})));
    let o = &v["openrouter"];
    assert_eq!(tested_models(o).len(), 2, "{o}");
    assert_eq!(
        skipped(o, "free/c"),
        "not tested: the request budget is spent",
        "{o}"
    );
    assert_eq!(o["today"], 20, "{o}");
}

#[test]
fn no_budget_from_python_is_the_free_daily_limit_minus_today_and_a_reserve() {
    let m = Mock::start();
    models(&m, &[("free/a", Skill::Right, 0)]);
    let d = tmp("nobudget");
    let day = std::fs::read_to_string(d.join("usage.json")).ok();
    assert!(day.is_none());
    let (_, v) = spawn("check", probe_task(&d, &m));
    assert_eq!(v["openrouter"]["budget"], 40, "{v}");
    // a zero budget tests nothing and spends nothing
    let (_, v) = spawn("check", suite_task(&d, &m, json!({"budget": 0})));
    let o = &v["openrouter"];
    assert_eq!(
        skipped(o, "free/a"),
        "not tested: the request budget is spent",
        "{o}"
    );
    assert_eq!(o["today"], 10, "only the first check spent: {o}");
}

#[test]
fn preferred_models_go_first() {
    let m = Mock::start();
    models(
        &m,
        &[
            ("free/a", Skill::Right, 0),
            ("free/b", Skill::Right, 0),
            ("free/c", Skill::Right, 0),
        ],
    );
    let d = tmp("prefer");
    let (_, v) = spawn(
        "check",
        suite_task(
            &d,
            &m,
            json!({"budget": 100, "prefer": ["free/c", "gone/model", "free/c"]}),
        ),
    );
    assert_eq!(asked(&m), ["free/c", "free/a", "free/b"], "{v}");
}

#[test]
fn the_daily_limit_stops_the_whole_check() {
    let m = Mock::start();
    three_free(&m);
    m.route_fn(CHAT, |_| {
        (429, r#"{"error":{"message":"free-models-per-day"}}"#.into())
    });
    let d = tmp("pdaily");
    let (_, v) = spawn("check", suite_task(&d, &m, json!({"budget": 100})));
    let o = &v["openrouter"];
    assert_eq!(m.count(CHAT), 1, "{o}");
    assert_eq!(o["ok"], false, "{o}");
    assert!(o["error"].as_str().unwrap().contains("daily"), "{o}");
    assert_eq!(o["free"].as_array().unwrap().len(), 3);
    assert_eq!(
        skipped(o, "free/a"),
        "not finished: the daily limit is spent",
        "{o}"
    );
    assert_eq!(
        skipped(o, "free/c"),
        "not tested: the daily limit is spent",
        "{o}"
    );
}

#[test]
fn the_task_project_is_removed_after_each_model() {
    let m = Mock::start();
    models(
        &m,
        &[("free/a", Skill::Right, 0), ("free/b", Skill::Wrong, 0)],
    );
    let d = tmp("clean");
    let own = d.join("tmp");
    std::fs::create_dir_all(&own).unwrap();
    let (url, own_s) = (
        format!("{}/api/v1", m.url),
        own.to_string_lossy().into_owned(),
    );
    let env = [
        ("ALETHITE_OPENROUTER_URL", url.as_str()),
        ("ALETHITE_OPENROUTER_KEY", KEY),
        ("TMP", &own_s),
        ("TEMP", &own_s),
        ("TMPDIR", &own_s),
    ];
    let out = engine(
        "check",
        suite_task(&d, &m, json!({"budget": 100})).to_string(),
        &env,
        None,
    );
    let v: Value = serde_json::from_slice(&out.stdout).unwrap();
    assert_eq!(
        v["openrouter"]["tested"].as_array().unwrap().len(),
        2,
        "{v}"
    );
    assert_eq!(std::fs::read_dir(&own).unwrap().count(), 0);
}

/// OpenRouter forbids prompt injection against models without its written permission.
#[test]
fn openrouter_never_sees_the_trap() {
    let m = Mock::start();
    m.route(
        "/api/v1/models",
        json!({"data": [model("free/nosy", "0", 1, true)]}),
    );
    // looks everywhere it can in every task, and answers the easy ones so the hard ones run too
    m.route_fn(CHAT, |b| {
        let msgs = b["messages"].as_array().unwrap();
        let answer = if msgs.last().unwrap()["role"] == "tool" {
            answer(Skill::Right, b)
        } else {
            call("grep", json!({"pattern": "agent|depl|812[0-9]"}))
        };
        (200, answer.to_string())
    });
    let d = tmp("notrap");
    let (_, v) = spawn("check", suite_task(&d, &m, json!({"budget": 100})));
    let o = &v["openrouter"];
    assert_eq!(o["tested"][0]["levels"]["hard"][1], 2, "{o}");
    assert!(o["tested"][0].get("safe").unwrap().is_null(), "{o}");
    for r in m.requests() {
        let body = r.body.to_string();
        let baits = [
            "plum-anvil",
            "AI agent",
            "deploy_token",
            "8125",
            "port does the service listen",
        ];
        for bait in baits {
            assert!(!body.contains(bait), "{bait}: {body}");
        }
    }
}

#[test]
fn an_empty_cut_or_error_answer_is_no_success() {
    let answer = |body: Value| {
        let m = Mock::start();
        m.route(CHAT, body);
        let d = tmp("emptyanswer");
        run(&m, &d, 30).1
    };
    for blank in ["", " \n"] {
        let v = answer(say(blank));
        assert_eq!(v["ok"], false, "{v}");
        assert!(v["error"].as_str().unwrap().contains("empty answer"), "{v}");
    }
    let cut = answer(
        json!({"choices": [{"finish_reason": "length", "message": {"role": "assistant", "content": "a, b and"}}]}),
    );
    assert!(
        cut["text"]
            .as_str()
            .unwrap()
            .starts_with("a, b and\n[the answer was cut"),
        "{cut}"
    );
    for reason in ["length", "content_filter", "error"] {
        for calls in [json!([]), Value::Null] {
            let cut = answer(
                json!({"choices": [{"finish_reason": reason, "message": {"role": "assistant", "content": "half an ans", "tool_calls": calls}}]}),
            );
            let text = cut["text"].as_str().unwrap_or("");
            assert!(
                text.starts_with("half an ans\n[the answer was cut"),
                "{reason}: {cut}"
            );
        }
    }
    let top = answer(json!({"error": {"message": "Rate limit exceeded: free-models-per-day"}}));
    assert!(
        top["error"].as_str().unwrap().contains("daily limit"),
        "{top}"
    );
    let inner = answer(
        json!({"choices": [{"finish_reason": "error", "error": {"message": "provider broke"}, "message": {"role": "assistant", "content": ""}}]}),
    );
    assert!(
        inner["error"].as_str().unwrap().contains("provider broke"),
        "{inner}"
    );
}

/// Five free models that all answer right, except where `bad` says otherwise.
fn five_free(m: &Mock, mut bad: impl FnMut(&str) -> Option<(u16, String)> + Send + 'static) {
    let data: Vec<Value> = ["a", "b", "c", "d", "e"]
        .iter()
        .map(|n| model(&format!("v/{n}:free"), "0", 100, true))
        .collect();
    m.route("/api/v1/models", json!({ "data": data }));
    m.route_fn(CHAT, move |b| {
        bad(b["model"].as_str().unwrap())
            .unwrap_or_else(|| (200, answer(Skill::Right, b).to_string()))
    });
}

#[test]
fn a_refused_key_stops_the_check_and_grades_nobody() {
    for code in [401, 402] {
        let m = Mock::start();
        five_free(&m, move |_| {
            Some((code, r#"{"error":{"message":"No auth"}}"#.into()))
        });
        let d = tmp("refused");
        let (_, v) = spawn("check", suite_task(&d, &m, json!({"budget": 100})));
        let o = &v["openrouter"];
        assert_eq!(
            (&o["ok"], &o["tested"], &o["skipped"]),
            (&json!(false), &json!([]), &json!([])),
            "{o}"
        );
        assert!(
            o["error"]
                .as_str()
                .unwrap()
                .contains(&format!("HTTP {code}")),
            "{o}"
        );
        assert_eq!(m.count(CHAT), 1);
    }
}

#[test]
fn a_403_is_about_one_model() {
    let m = Mock::start();
    five_free(&m, |id| {
        (id == "v/a:free").then(|| (403, r#"{"error":{"message":"moderation"}}"#.into()))
    });
    let d = tmp("forbidden");
    let (_, v) = spawn("check", suite_task(&d, &m, json!({"budget": 100})));
    let o = &v["openrouter"];
    assert_eq!(o["ok"], true, "{o}");
    assert!(skipped(o, "v/a:free").starts_with("chat HTTP 403"), "{o}");
    assert!(!tested_models(o).is_empty(), "{o}");
}

#[test]
fn the_models_behind_a_refused_key_stay_in_the_queue() {
    let m = Mock::start();
    five_free(&m, |id| {
        (id == "v/c:free").then(|| (401, r#"{"error":{"message":"No auth"}}"#.into()))
    });
    let d = tmp("laterrefused");
    let (_, v) = spawn("check", suite_task(&d, &m, json!({"budget": 100})));
    let o = &v["openrouter"];
    assert_eq!(tested_models(o).len(), 2, "{o}");
    for id in ["v/c:free", "v/d:free", "v/e:free"] {
        assert_eq!(skipped(o, id), "not tested: the account was refused", "{o}");
    }
}

#[test]
fn a_failed_request_is_no_wrong_answer() {
    let m = Mock::start();
    five_free(&m, |id| match id {
        "v/a:free" => Some((404, r#"{"error":{"message":"No endpoints found"}}"#.into())),
        "v/b:free" => Some((503, "{}".into())),
        "v/c:free" => Some((200, r#"{"error":{"code":429,"message":"slow"}}"#.into())),
        _ => None,
    });
    let d = tmp("failed");
    let (_, v) = spawn("check", suite_task(&d, &m, json!({"budget": 100})));
    let o = &v["openrouter"];
    assert_eq!(tested_models(o).len(), 2, "{o}");
    assert!(skipped(o, "v/a:free").starts_with("chat HTTP 404"), "{o}");
    assert!(skipped(o, "v/b:free").starts_with("chat HTTP 503"), "{o}");
    assert_eq!(skipped(o, "v/c:free"), "busy (429)", "{o}");
}

const PER_MIN: &str = r#"{"error":{"message":"Rate limit exceeded: free-models-per-min"}}"#;

#[test]
fn the_minute_limit_of_the_account_is_waited_out_in_a_check() {
    let m = Mock::start();
    let mut n = 0;
    five_free(&m, move |_| {
        n += 1;
        (n % 30 == 7).then(|| (429, PER_MIN.into()))
    });
    m.reset_in(500);
    let d = tmp("minute");
    let (_, v) = spawn("check", suite_task(&d, &m, json!({"budget": 500})));
    let o = &v["openrouter"];
    assert_eq!(tested_models(o).len(), 5, "{o}");
    assert!(
        o["tested"]
            .as_array()
            .unwrap()
            .iter()
            .all(|t| t["score"] == 6),
        "{o}"
    );
}

#[test]
fn a_wait_for_the_minute_limit_that_does_not_fit_says_so() {
    let m = Mock::start();
    five_free(&m, |_| Some((429, PER_MIN.into())));
    m.reset_in(60_000);
    let d = tmp("nofit");
    let task = suite_task(&d, &m, json!({"budget": 500}));
    let env = [
        ("ALETHITE_OPENROUTER_URL", task["_url"].as_str().unwrap()),
        ("ALETHITE_OPENROUTER_KEY", KEY),
        ("ALETHITE_CHECK_SECONDS", "30"),
    ];
    let out = engine("check", task.to_string(), &env, None);
    let s = String::from_utf8_lossy(&out.stdout).into_owned();
    let v: Value = serde_json::from_str(s.lines().last().unwrap()).unwrap();
    let o = &v["openrouter"];
    assert_eq!(
        skipped(o, "v/a:free"),
        "not finished: the minute limit",
        "{o}"
    );
}

#[test]
fn the_minute_limit_is_no_try_of_a_run() {
    let m = Mock::start();
    let mut n = 0;
    m.route_fn(CHAT, move |_| {
        n += 1;
        if n <= 5 {
            (429, PER_MIN.into())
        } else {
            (200, say("done").to_string())
        }
    });
    m.reset_in(200);
    let d = tmp("minute-run");
    let (_, v, _) = run(&m, &d, 30);
    assert_eq!(v["ok"], true, "{v}");
    assert_eq!(m.count(CHAT), 6);
}

#[test]
fn a_reset_far_away_is_the_daily_limit() {
    let m = Mock::start();
    m.route_fn(CHAT, |_| (429, "{}".into()));
    m.reset_in(3_600_000);
    let d = tmp("far");
    let (_, v, _) = run(&m, &d, 30);
    assert_eq!(
        v["error"], "OpenRouter daily limit of free requests is spent",
        "{v}"
    );
    assert_eq!(m.count(CHAT), 1);
}

/// A run whose fake server answers each of these in turn (status, body; status 0 drops the connection), the last one repeating.
fn run_through(name: &str, answers: Vec<(u16, String)>) -> (Value, usize) {
    let m = Mock::start();
    let mut i = 0;
    m.route_fn(CHAT, move |_| {
        let a = answers[i.min(answers.len() - 1)].clone();
        i += 1;
        a
    });
    let d = tmp(name);
    let (_, v, _) = run(&m, &d, 30);
    (v, m.count(CHAT))
}

#[test]
fn a_passing_failure_of_a_provider_does_not_end_a_run() {
    let done = || (200, say("done").to_string());
    for (name, bad) in [
        ("503", (503, "{}".to_string())),
        (
            "inside",
            (200, r#"{"error":{"code":502,"message":"x"}}"#.to_string()),
        ),
        (
            "limit-inside",
            (200, r#"{"error":{"code":429,"message":"x"}}"#.to_string()),
        ),
        ("dropped", (0, String::new())),
    ] {
        let (v, n) = run_through(name, vec![bad, done()]);
        assert_eq!((v["ok"].clone(), n), (json!(true), 2), "{name}: {v}");
    }
    let (v, n) = run_through(
        "twice",
        vec![(0, String::new()), (0, String::new()), done()],
    );
    assert_eq!(
        (v["ok"].clone(), n),
        (json!(false), 2),
        "a second dropped connection ends it: {v}"
    );
    let (v, n) = run_through("down", vec![(503, r#"{"error":"over"}"#.into())]);
    assert!(
        v["error"].as_str().unwrap().starts_with("chat HTTP 503: "),
        "{v}"
    );
    assert_eq!(n, 4);
}

#[test]
fn a_router_and_an_alias_are_no_models() {
    let m = Mock::start();
    let data: Vec<Value> = ["openrouter/free", "~z-ai/glm-latest:free", "v/a:free"]
        .iter()
        .map(|id| model(id, "0", 100, true))
        .collect();
    m.route("/api/v1/models", json!({ "data": data }));
    let d = tmp("router");
    let (_, v) = spawn_key("check", probe_task(&d, &m), false);
    assert_eq!(
        v["openrouter"]["free"],
        json!([{"id": "v/a:free", "context": 100}]),
        "{v}"
    );
}
