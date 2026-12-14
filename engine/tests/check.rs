mod common;
use common::{engine, tmp, Mock};
use serde_json::{json, Value};

fn run_check(url: &str) -> (i32, Value) {
    run_check_env(url, &[])
}

fn run_check_env(url: &str, env: &[(&str, &str)]) -> (i32, Value) {
    let task = json!({"ollama": {"url": url}, "openrouter": null, "usageFile": "x"});
    let out = engine("check", task.to_string(), env, None);
    let v = serde_json::from_slice(&out.stdout).unwrap_or_else(|_| panic!("bad stdout: {:?}", out));
    (out.status.code().unwrap(), v)
}

/// Seconds of the check budget: what hardware detection needs on this computer (it spends from the budget, twice for safety) plus `extra`.
fn budget(extra: u64) -> u64 {
    static HW: std::sync::OnceLock<u64> = std::sync::OnceLock::new();
    let hw = *HW.get_or_init(|| {
        let t = std::time::Instant::now();
        engine("check", r#"{"ollama":null,"openrouter":null}"#, &[], None);
        t.elapsed().as_secs() + 1
    });
    hw * 2 + extra // twice: detection is slower while the other tests run
}

/// (name, size-label, capabilities, prefill tok/s, gen tok/s)
type M = (&'static str, &'static str, Vec<&'static str>, f64, f64);

fn ollama(models: &[M], probe_calls_tool: bool) -> Mock {
    let m = Mock::start();
    m.route("/api/version", json!({"version": "0.40.21"}));
    let tags: Vec<Value> = models
        .iter()
        .enumerate()
        .map(|(i, x)| json!({"name": x.0, "size": 1000 + i}))
        .collect();
    m.route("/api/tags", json!({"models": tags}));
    let info: Vec<(String, String, Vec<&str>)> = models
        .iter()
        .map(|x| (x.0.into(), x.1.into(), x.2.clone()))
        .collect();
    m.route_fn("/api/show", move |b| {
        let name = b["model"].as_str().or(b["name"].as_str()).unwrap_or("");
        let i = info.iter().find(|x| x.0 == name).unwrap();
        if name.starts_with("broken") {
            return (500, "{}".into());
        }
        (
            200,
            json!({"details": {"parameter_size": i.1}, "capabilities": i.2}).to_string(),
        )
    });
    let speeds: Vec<(String, f64, f64)> = models.iter().map(|x| (x.0.into(), x.3, x.4)).collect();
    m.route_fn("/api/generate", move |b| {
        let name = b["model"].as_str().unwrap_or("");
        let s = speeds.iter().find(|x| x.0 == name).unwrap();
        (
            200,
            json!({"prompt_eval_count": 2000, "prompt_eval_duration": (2000.0 / s.1 * 1e9) as u64,
                     "eval_count": 64, "eval_duration": (64.0 / s.2 * 1e9) as u64})
            .to_string(),
        )
    });
    let ps: Vec<Value> = models
        .iter()
        .map(|x| json!({"name": x.0, "size": 5000, "size_vram": 5000}))
        .collect();
    m.route("/api/ps", json!({"models": ps}));
    let tool = json!({"choices": [{"message": {"role": "assistant", "content": "",
        "tool_calls": [{"id": "c1", "type": "function", "function": {"name": "read_file", "arguments": "{\"path\":\"n.txt\"}"}}]}}]});
    let text = json!({"choices": [{"message": {"role": "assistant", "content": "4817"}}]});
    m.seq(
        "/v1/chat/completions",
        vec![if probe_calls_tool { tool } else { text.clone() }, text],
    );
    m
}

/// Measuring requests only (unload requests carry keep_alive).
fn measured(m: &Mock) -> usize {
    m.requests()
        .iter()
        .filter(|r| r.path == "/api/generate" && r.body.get("keep_alive").is_none())
        .count()
}

fn model<'a>(r: &'a Value, name: &str) -> &'a Value {
    r["ollama"]["models"]
        .as_array()
        .unwrap()
        .iter()
        .find(|m| m["name"] == name)
        .unwrap()
}

#[test]
fn fast_gpu_model_passes_both_roles() {
    let m = ollama(
        &[("big:8b", "8B", vec!["completion", "tools"], 400.0, 45.0)],
        true,
    );
    let (code, r) = run_check(&m.url);
    assert_eq!(code, 0);
    let x = model(&r, "big:8b");
    assert_eq!(
        (x["probe"].clone(), x["scout"].clone(), x["coder"].clone()),
        (json!(true), json!(true), json!(true))
    );
    assert_eq!(x["fullyInGpu"], true);
    assert_eq!(r["ollama"]["version"], "0.40.21");
    assert_eq!(r["ollama"]["stoppedEarly"], false);
    assert!(r["hardware"]["cores"].as_u64().unwrap() > 0);
    assert!(r["hardware"]["ramMb"].as_u64().unwrap() > 0);
    assert!(r["pull"]["class"].is_string());
}

#[test]
fn small_model_is_scout_only() {
    let m = ollama(
        &[("small:4b", "4B", vec!["completion", "tools"], 400.0, 45.0)],
        true,
    );
    let (_, r) = run_check(&m.url);
    let x = model(&r, "small:4b");
    assert_eq!(
        (x["scout"].clone(), x["coder"].clone()),
        (json!(true), json!(false))
    );
}

#[test]
fn slow_cpu_stops_early() {
    let m = ollama(
        &[
            ("a:2b", "2B", vec!["completion", "tools"], 13.7, 5.0),
            ("b:4b", "4B", vec!["completion", "tools"], 400.0, 45.0),
        ],
        true,
    );
    let (_, r) = run_check(&m.url);
    assert_eq!(r["ollama"]["stoppedEarly"], true);
    let a = model(&r, "a:2b");
    assert_eq!(
        (a["scout"].clone(), a["coder"].clone()),
        (json!(false), json!(false))
    );
    assert!(a["reason"].as_str().unwrap().len() > 3);
    assert_eq!(measured(&m), 1);
    assert_eq!(model(&r, "b:4b")["scout"], false);
}

#[test]
fn model_without_tools_is_skipped() {
    let m = ollama(&[("plain:8b", "8B", vec!["completion"], 400.0, 45.0)], true);
    let (_, r) = run_check(&m.url);
    assert_eq!(model(&r, "plain:8b")["tools"], false);
    assert_eq!(model(&r, "plain:8b")["scout"], false);
    assert_eq!(measured(&m), 0);
}

#[test]
fn embedding_model_is_skipped() {
    let m = ollama(
        &[(
            "embeddinggemma:latest",
            "300M",
            vec!["embedding"],
            400.0,
            45.0,
        )],
        true,
    );
    let (_, r) = run_check(&m.url);
    assert_eq!(model(&r, "embeddinggemma:latest")["scout"], false);
    assert_eq!(measured(&m), 0);
}

#[test]
fn probe_text_without_tool_call_fails() {
    let m = ollama(
        &[("big:8b", "8B", vec!["completion", "tools"], 400.0, 45.0)],
        false,
    );
    let (_, r) = run_check(&m.url);
    let x = model(&r, "big:8b");
    assert_eq!(
        (x["probe"].clone(), x["scout"].clone(), x["coder"].clone()),
        (json!(false), json!(false), json!(false))
    );
}

#[test]
fn redirect_from_ollama_is_an_error_and_not_followed() {
    let target = Mock::start();
    target.route("/api/version", json!({"version": "0.40.21"}));
    let m = Mock::start();
    let to = format!("{}/api/version", target.url);
    m.route_fn("/api/version", move |_| (302, to.clone()));
    let (code, r) = run_check(&m.url);
    assert_eq!(code, 0);
    assert_eq!(r["ollama"]["ok"], false);
    assert!(
        r["ollama"]["error"].as_str().unwrap().contains("302"),
        "{r}"
    );
    assert!(target.requests().is_empty());
}

#[test]
fn ollama_down_is_reported() {
    let port = std::net::TcpListener::bind("127.0.0.1:0")
        .unwrap()
        .local_addr()
        .unwrap()
        .port();
    let (code, r) = run_check(&format!("http://127.0.0.1:{port}"));
    assert_eq!(code, 0);
    assert_eq!(r["ollama"]["ok"], false);
    assert!(r["ollama"]["error"].is_string());
}

#[test]
fn bad_input_exits_2() {
    let out = engine("run", "", &[], None);
    assert_eq!(out.status.code(), Some(2));
    assert_eq!(
        serde_json::from_slice::<Value>(&out.stdout).unwrap()["ok"],
        false
    );
}

#[test]
fn slow_but_not_hopeless_model_does_not_stop_the_check() {
    let m = ollama(
        &[
            ("a:2b", "2B", vec!["completion", "tools"], 20.0, 30.0),
            ("b:4b", "4B", vec!["completion", "tools"], 400.0, 45.0),
        ],
        true,
    );
    let (_, r) = run_check(&m.url);
    assert_eq!(r["ollama"]["stoppedEarly"], false);
    assert_eq!(model(&r, "a:2b")["scout"], false);
    assert!(model(&r, "a:2b")["startSeconds"].as_f64().unwrap() > 60.0);
    assert_eq!(model(&r, "b:4b")["scout"], true);
    assert_eq!(measured(&m), 2);
}

#[test]
fn show_failure_skips_only_that_model() {
    let m = ollama(
        &[
            ("broken:2b", "2B", vec!["completion", "tools"], 400.0, 45.0),
            ("ok:4b", "4B", vec!["completion", "tools"], 400.0, 45.0),
        ],
        true,
    );
    let (_, r) = run_check(&m.url);
    let b = model(&r, "broken:2b");
    assert_eq!(b["scout"], false);
    assert!(b["reason"].as_str().unwrap().contains("500"));
    assert_eq!(model(&r, "ok:4b")["scout"], true);
}

#[test]
fn spent_time_budget_skips_remaining_models() {
    let m = ollama(
        &[
            ("a:2b", "2B", vec!["completion", "tools"], 400.0, 45.0),
            ("b:4b", "4B", vec!["completion", "tools"], 400.0, 45.0),
        ],
        true,
    );
    let nap = budget(1) + 1; // longer than the budget
    m.route_fn("/api/generate", move |b| {
        if b.get("keep_alive").is_none() {
            std::thread::sleep(std::time::Duration::from_secs(nap));
        }
        (200, "{}".into())
    });
    let t = std::time::Instant::now();
    let (code, r) = run_check_env(
        &m.url,
        &[("ALETHITE_CHECK_SECONDS", &budget(1).to_string())],
    );
    assert_eq!(code, 0);
    assert!(t.elapsed().as_secs() < 8 + budget(0));
    assert_eq!(r["ollama"]["stoppedEarly"], false);
    assert_eq!(model(&r, "b:4b")["reason"], "check time budget spent");
    assert_eq!(measured(&m), 1);
}

#[test]
fn probe_with_wrong_path_fails() {
    let m = ollama(
        &[("big:8b", "8B", vec!["completion", "tools"], 400.0, 45.0)],
        true,
    );
    let tool = json!({"choices": [{"message": {"role": "assistant", "content": "",
        "tool_calls": [{"id": "c1", "type": "function", "function": {"name": "read_file", "arguments": "{\"path\":\"other.txt\"}"}}]}}]});
    m.seq(
        "/v1/chat/completions",
        vec![
            tool,
            json!({"choices": [{"message": {"role": "assistant", "content": "4817"}}]}),
        ],
    );
    let (_, r) = run_check(&m.url);
    assert_eq!(model(&r, "big:8b")["probe"], false);
}

#[test]
fn loaded_models_are_unloaded() {
    let m = ollama(
        &[("big:8b", "8B", vec!["completion", "tools"], 400.0, 45.0)],
        true,
    );
    run_check(&m.url);
    let last = m
        .requests()
        .into_iter()
        .rev()
        .find(|r| r.path == "/api/generate")
        .unwrap();
    assert_eq!(last.body["keep_alive"], 0);
}

#[test]
fn huge_budget_value_is_clamped_not_a_panic() {
    let m = ollama(
        &[("big:8b", "8B", vec!["completion", "tools"], 400.0, 45.0)],
        true,
    );
    let (code, r) = run_check_env(
        &m.url,
        &[("ALETHITE_CHECK_SECONDS", "18446744073709551615")],
    );
    assert_eq!(code, 0);
    assert_eq!(model(&r, "big:8b")["scout"], true);
}

#[test]
fn budget_spent_inside_probe_is_reported_as_such() {
    let m = ollama(
        &[("big:8b", "8B", vec!["completion", "tools"], 400.0, 45.0)],
        true,
    );
    let nap = budget(1) + 1;
    m.route_fn("/v1/chat/completions", move |_| {
        std::thread::sleep(std::time::Duration::from_secs(nap));
        (200, "{}".into())
    });
    let (_, r) = run_check_env(
        &m.url,
        &[("ALETHITE_CHECK_SECONDS", &budget(1).to_string())],
    );
    let x = model(&r, "big:8b");
    assert_eq!(x["scout"], false);
    assert_eq!(x["reason"], "check time budget spent");
}

#[test]
fn utf8_bom_on_stdin_is_ignored() {
    let out = engine(
        "check",
        b"\xEF\xBB\xBF{\"ollama\":null,\"openrouter\":null,\"usageFile\":\"x\"}",
        &[],
        None,
    );
    assert_eq!(out.status.code(), Some(0));
    assert!(serde_json::from_slice::<Value>(&out.stdout).unwrap()["hardware"].is_object());
}

#[test]
fn cloud_models_are_not_measured() {
    let m = ollama(
        &[
            (
                "kimi-k2:cloud",
                "1T",
                vec!["completion", "tools"],
                400.0,
                45.0,
            ),
            ("glm-cloud", "9B", vec!["completion", "tools"], 400.0, 45.0),
        ],
        true,
    );
    let (_, r) = run_check(&m.url);
    for n in ["kimi-k2:cloud", "glm-cloud"] {
        assert_eq!(
            (
                model(&r, n)["scout"].clone(),
                model(&r, n)["reason"].clone()
            ),
            (json!(false), json!("cloud model, not local"))
        );
    }
    assert_eq!((measured(&m), m.count("/api/show")), (0, 0));
}

#[test]
fn unload_cannot_run_far_past_the_deadline() {
    let m = ollama(
        &[("big:8b", "8B", vec!["completion", "tools"], 400.0, 45.0)],
        true,
    );
    m.route_fn("/api/generate", |b| {
        if b.get("keep_alive").is_some() {
            std::thread::sleep(std::time::Duration::from_secs(30));
        }
        (200, json!({"prompt_eval_count": 2000, "prompt_eval_duration": 5_000_000_000u64, "eval_count": 64, "eval_duration": 1_000_000_000u64}).to_string())
    });
    let t = std::time::Instant::now();
    let (code, _) = run_check_env(
        &m.url,
        &[("ALETHITE_CHECK_SECONDS", &budget(2).to_string())],
    );
    assert_eq!(code, 0);
    assert!(
        m.requests()
            .iter()
            .any(|r| r.body.get("keep_alive").is_some()),
        "the model was never unloaded"
    );
    assert!(t.elapsed().as_secs() < 6 + budget(0), "{:?}", t.elapsed());
}

#[test]
fn slow_openrouter_cannot_starve_ollama() {
    let m = ollama(
        &[("big:8b", "8B", vec!["completion", "tools"], 400.0, 45.0)],
        true,
    );
    let or = Mock::start();
    or.route("/api/v1/models", json!({"data": [{"id": "free/a", "context_length": 9, "pricing": {"prompt": "0", "completion": "0"}, "supported_parameters": ["tools"]}]}));
    or.route_fn("/api/v1/chat/completions", |_| {
        std::thread::sleep(std::time::Duration::from_secs(30));
        (200, "{}".into())
    });
    let d = tmp("starve");
    // OpenRouter may take at most 5/16 of the budget, so Ollama still has plenty
    let task = json!({"ollama": {"url": m.url}, "openrouter": {"probe": true}, "usageFile": d.join("u.json")});
    let url = format!("{}/api/v1", or.url);
    let out = engine(
        "check",
        task.to_string(),
        &[
            ("ALETHITE_CHECK_SECONDS", &budget(16).to_string()),
            ("ALETHITE_OPENROUTER_URL", &url),
            ("ALETHITE_OPENROUTER_KEY", "k"),
        ],
        None,
    );
    let r: Value = serde_json::from_slice(&out.stdout).unwrap();
    assert_eq!(r["openrouter"]["probes"][0]["ok"], false, "{r}");
    assert_eq!(model(&r, "big:8b")["scout"], true, "{r}");
}
