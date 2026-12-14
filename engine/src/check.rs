use crate::chat;
use crate::limits::*;
use crate::ollama;
use crate::proto::*;
use crate::usage::Usage;
use serde_json::{json, Value};

pub fn run(task: CheckTask) -> CheckReport {
    let hardware = crate::hw::detect();
    let vram = hardware.gpus.iter().map(|g| g.vram_mb).max().unwrap_or(0);
    // ALETHITE_CHECK_SECONDS only exists so tests can use a tiny deadline.
    let secs = std::env::var("ALETHITE_CHECK_SECONDS").ok().and_then(|s| s.parse().ok()).unwrap_or(CHECK_SECONDS).min(CHECK_SECONDS);
    let deadline = Deadline::new(secs);
    // OpenRouter first: it is fast; slow Ollama measuring must not eat its budget.
    let openrouter = task.openrouter.map(|o| check_openrouter(&o, task.usage_file.as_deref().map(Usage::new), &deadline));
    let ollama = task.ollama.map(|o| check_ollama(&o.url, &deadline));
    CheckReport { pull: Some(Pull { class: pull_class(vram).into() }), hardware, ollama, openrouter }
}

fn check_ollama(base: &str, d: &Deadline) -> OllamaReport {
    let mut rep = OllamaReport::default();
    let names = match ollama::version(base, d).and_then(|v| ollama::tags(base, d).map(|t| (v, t))) {
        Ok((v, t)) => {
            rep.version = Some(v);
            rep.ok = true;
            t
        }
        Err(e) => {
            rep.error = Some(e);
            return rep;
        }
    };
    let mut stopped = false;
    let mut loaded = vec![];
    for name in names {
        let mut m = ModelReport { name: name.clone(), ..Default::default() };
        if stopped {
            m.reason = "not measured: stopped early".into();
        } else if d.expired() {
            m.reason = BUDGET_SPENT.into();
        } else {
            stopped = check_model(base, &mut m, d, &mut loaded);
        }
        rep.models.push(m);
    }
    for n in loaded {
        ollama::unload(base, &n);
    }
    rep.stopped_early = stopped;
    rep
}

/// Fills `m`; returns true when the whole check should stop early.
fn check_model(base: &str, m: &mut ModelReport, d: &Deadline, loaded: &mut Vec<String>) -> bool {
    let info = match ollama::show(base, &m.name, d) {
        Ok(i) => i,
        Err(e) => {
            m.reason = e;
            return false;
        }
    };
    m.params_b = info.params_b;
    m.tools = info.tools;
    if info.embedding {
        m.reason = "embedding model".into();
        return false;
    }
    if !info.tools {
        m.reason = "no tool calling".into();
        return false;
    }
    loaded.push(m.name.clone());
    let sp = match ollama::measure(base, &m.name, d) {
        Ok(s) => s,
        Err(e) => {
            m.reason = e;
            return false;
        }
    };
    (m.prefill_tps, m.gen_tps) = (sp.prefill_tps, sp.gen_tps);
    m.fully_in_gpu = ollama::fully_in_gpu(base, &m.name, d);
    m.start_seconds = START_TOKENS / sp.prefill_tps;
    if sp.prefill_tps < START_TOKENS / MAX_START_SECONDS / EARLY_STOP_FACTOR {
        m.reason = format!("prompt reading {:.1} tok/s is far too slow for this computer", sp.prefill_tps);
        return true;
    }
    if m.start_seconds > MAX_START_SECONDS {
        m.reason = format!("start takes {:.0} s (limit {MAX_START_SECONDS:.0} s)", m.start_seconds);
        return false;
    }
    if sp.gen_tps < MIN_GEN_TPS {
        m.reason = format!("answers {:.1} tok/s (need {MIN_GEN_TPS:.0})", sp.gen_tps);
        return false;
    }
    match probe(&format!("{}/v1", base.trim_end_matches('/')), None, &m.name, d, None) {
        Ok(true) => m.probe = true,
        Ok(false) => {
            m.reason = if d.expired() { BUDGET_SPENT.into() } else { "failed the read-a-file probe".into() };
            return false;
        }
        Err(e) => {
            m.reason = e;
            return false;
        }
    }
    m.scout = true;
    m.coder = m.params_b.is_some_and(|p| p >= CODER_MIN_PARAMS_B);
    m.reason = if m.coder { "fit for scout and coder".into() } else { "fit for scout only".into() };
    false
}

/// Two chat requests with one tool: the model must call read_file, then answer 4817.
/// `chat_base` ends with /v1; `key` is set for OpenRouter (then every request is counted).
fn probe(chat_base: &str, key: Option<&str>, model: &str, d: &Deadline, usage: Option<&Usage>) -> Result<bool, String> {
    let dir = std::env::temp_dir().join(format!("alethite-probe-{}", std::process::id()));
    std::fs::create_dir_all(&dir)
        .and_then(|_| std::fs::write(dir.join("n.txt"), "4817"))
        .map_err(|e| format!("probe could not prepare its folder: {e}"))?;
    let r = probe_in(chat_base, key, model, &dir, d, usage);
    let _ = std::fs::remove_dir_all(&dir);
    r
}

fn probe_in(base: &str, key: Option<&str>, model: &str, dir: &std::path::Path, d: &Deadline, usage: Option<&Usage>) -> Result<bool, String> {
    // Err only when the daily limit is spent: then no more probes make sense.
    let daily = std::cell::RefCell::new(None);
    let ask = |msgs: &[Value], tools: &Value| match key {
        Some(k) => chat::complete_counted(base, k, model, msgs, tools, 900, d, usage, &mut 0).inspect_err(|e| {
            if e == chat::DAILY_LIMIT {
                *daily.borrow_mut() = Some(e.clone());
            }
        }),
        None => d.cap(900).and_then(|t| chat::complete(base, None, model, msgs, tools, t)),
    };
    let ok = (|| {
    let tools = json!([{"type": "function", "function": {"name": "read_file", "description": "Read a text file",
        "parameters": {"type": "object", "properties": {"path": {"type": "string"}}, "required": ["path"]}}}]);
    let mut msgs = vec![json!({"role": "user", "content": "Read n.txt and answer only the number"})];
    let Ok(first) = ask(&msgs, &tools) else { return false };
    let Some(call) = first["tool_calls"].as_array().and_then(|a| a.first()).cloned() else { return false };
    if call["function"]["name"] != "read_file" {
        return false;
    }
    // Only the one probe file is ever served; any other path fails the probe.
    let args: Value = serde_json::from_str(call["function"]["arguments"].as_str().unwrap_or("{}")).unwrap_or(Value::Null);
    if args["path"].as_str() != Some("n.txt") {
        return false;
    }
    let text = std::fs::read_to_string(dir.join("n.txt")).unwrap_or_default();
    msgs.push(first.clone());
    msgs.push(json!({"role": "tool", "tool_call_id": call["id"], "content": text}));
    ask(&msgs, &tools).is_ok_and(|m| m["content"].as_str().unwrap_or("").contains("4817"))
    })();
    daily.into_inner().map_or(Ok(ok), Err)
}

fn check_openrouter(cfg: &OrCfg, usage: Option<Usage>, d: &Deadline) -> Value {
    let today = || usage.as_ref().map_or(0, |u| u.today());
    let fail = |e: String| json!({"ok": false, "error": e, "today": today(), "free": [], "probes": [], "recommend": {}});
    let base = chat::openrouter_base();
    let free = match catalog(&base, d) {
        Ok(f) => f,
        Err(e) => return fail(e),
    };
    let mut probes = vec![];
    let mut recommend = json!({});
    let mut error = None;
    // No key: keep the free list, skip the probes.
    let key = if cfg.probe { chat::openrouter_key().map_err(|e| error = Some(e)).ok() } else { None };
    if let Some(key) = key {
        let mut ids: Vec<String> = free.iter().take(3).map(|m| m.0.clone()).collect();
        for m in &cfg.models {
            if !ids.contains(m) {
                ids.push(m.clone());
            }
        }
        for id in ids {
            let t = std::time::Instant::now();
            let r = probe(&base, Some(&key), &id, d, usage.as_ref());
            let ok = *r.as_ref().unwrap_or(&false);
            probes.push(json!({"model": id, "ok": ok, "seconds": t.elapsed().as_secs_f64()}));
            if r.as_ref().is_err_and(|e| e == chat::DAILY_LIMIT) {
                error = r.err();
                break;
            }
            if ok && recommend["scout"].is_null() {
                recommend = json!({"scout": id, "coder": id});
            }
        }
    }
    let free: Vec<Value> = free.into_iter().map(|m| json!({"id": m.0, "context": m.1})).collect();
    let mut rep = json!({"ok": error.is_none(), "today": today(), "free": free, "probes": probes, "recommend": recommend});
    if let Some(e) = error {
        rep["error"] = e.into();
    }
    rep
}

/// Free models that support tools, biggest context first. The catalog needs no key.
// The catalog GET is not counted: the counter mirrors the free-model daily limit, which only model requests spend.
fn catalog(base: &str, d: &Deadline) -> Result<Vec<(String, u64)>, String> {
    let url = format!("{}/models", base.trim_end_matches('/'));
    let agent = ureq::AgentBuilder::new().redirects(0).build();
    let r = agent.get(&url).timeout(d.cap(30)?).call().map_err(|e| match e {
        ureq::Error::Status(c, _) => format!("model list: HTTP {c}"),
        e => format!("model list: {e}"),
    })?;
    let v: Value = serde_json::from_str(&r.into_string().map_err(|e| e.to_string())?).map_err(|e| format!("model list: {e}"))?;
    let mut free: Vec<(String, u64)> = v["data"]
        .as_array()
        .map(|a| {
            a.iter()
                .filter(|m| m["pricing"]["prompt"] == "0" && m["pricing"]["completion"] == "0")
                .filter(|m| m["supported_parameters"].as_array().is_some_and(|p| p.iter().any(|x| x == "tools")))
                .filter_map(|m| Some((m["id"].as_str()?.to_string(), m["context_length"].as_u64().unwrap_or(0))))
                .collect()
        })
        .unwrap_or_default();
    free.sort_by_key(|a| std::cmp::Reverse(a.1));
    Ok(free)
}
