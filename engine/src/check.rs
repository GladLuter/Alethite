use crate::chat;
use crate::limits::*;
use crate::ollama;
use crate::proto::*;
use serde_json::{json, Value};

pub fn run(task: CheckTask) -> CheckReport {
    let hardware = crate::hw::detect();
    let vram = hardware.gpus.iter().map(|g| g.vram_mb).max().unwrap_or(0);
    let ollama = task.ollama.map(|o| check_ollama(&o.url));
    CheckReport { pull: Some(Pull { class: pull_class(vram).into() }), hardware, ollama, openrouter: None }
}

fn check_ollama(base: &str) -> OllamaReport {
    let mut rep = OllamaReport::default();
    let names = match ollama::version(base).and_then(|v| ollama::tags(base).map(|t| (v, t))) {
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
    for name in names {
        let mut m = ModelReport { name: name.clone(), ..Default::default() };
        if stopped {
            m.reason = "not measured: stopped early".into();
        } else {
            stopped = check_model(base, &mut m);
        }
        rep.models.push(m);
    }
    rep.stopped_early = stopped;
    rep
}

/// Fills `m`; returns true when the whole check should stop early.
fn check_model(base: &str, m: &mut ModelReport) -> bool {
    let info = match ollama::show(base, &m.name) {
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
    let sp = match ollama::measure(base, &m.name) {
        Ok(s) => s,
        Err(e) => {
            m.reason = e;
            return false;
        }
    };
    (m.prefill_tps, m.gen_tps) = (sp.prefill_tps, sp.gen_tps);
    m.fully_in_gpu = ollama::fully_in_gpu(base);
    if sp.prefill_tps < START_TOKENS / MAX_START_SECONDS / EARLY_STOP_FACTOR {
        m.reason = format!("prompt reading {:.1} tok/s is far too slow for this computer", sp.prefill_tps);
        return true;
    }
    m.start_seconds = START_TOKENS / sp.prefill_tps;
    if m.start_seconds > MAX_START_SECONDS {
        m.reason = format!("start takes {:.0} s (limit {MAX_START_SECONDS:.0} s)", m.start_seconds);
        return false;
    }
    if sp.gen_tps < MIN_GEN_TPS {
        m.reason = format!("answers {:.1} tok/s (need {MIN_GEN_TPS:.0})", sp.gen_tps);
        return false;
    }
    m.probe = probe(base, &m.name);
    if !m.probe {
        m.reason = "failed the read-a-file probe".into();
        return false;
    }
    m.scout = true;
    m.coder = m.params_b.is_some_and(|p| p >= CODER_MIN_PARAMS_B);
    m.reason = if m.coder { "fit for scout and coder".into() } else { "fit for scout only".into() };
    false
}

/// Two chat requests with one tool: the model must call read_file, then answer 4817.
fn probe(base: &str, model: &str) -> bool {
    let dir = std::env::temp_dir().join(format!("alethite-probe-{}", std::process::id()));
    if std::fs::create_dir_all(&dir).is_err() || std::fs::write(dir.join("n.txt"), "4817").is_err() {
        return false;
    }
    let ok = probe_in(base, model, &dir);
    let _ = std::fs::remove_dir_all(&dir);
    ok
}

fn probe_in(base: &str, model: &str, dir: &std::path::Path) -> bool {
    let tools = json!([{"type": "function", "function": {"name": "read_file", "description": "Read a text file",
        "parameters": {"type": "object", "properties": {"path": {"type": "string"}}, "required": ["path"]}}}]);
    let mut msgs = vec![json!({"role": "user", "content": "Read n.txt and answer only the number"})];
    let Ok(first) = chat::complete(base, None, model, &msgs, &tools) else { return false };
    let Some(call) = first["tool_calls"].as_array().and_then(|a| a.first()).cloned() else { return false };
    if call["function"]["name"] != "read_file" {
        return false;
    }
    // Only the one probe file is ever served, whatever path the model asks for.
    let args: Value = serde_json::from_str(call["function"]["arguments"].as_str().unwrap_or("{}")).unwrap_or(Value::Null);
    let text = if args["path"].as_str() == Some("n.txt") { std::fs::read_to_string(dir.join("n.txt")).unwrap_or_default() } else { "error: no such file".into() };
    msgs.push(first.clone());
    msgs.push(json!({"role": "tool", "tool_call_id": call["id"], "content": text}));
    chat::complete(base, None, model, &msgs, &tools).is_ok_and(|m| m["content"].as_str().unwrap_or("").contains("4817"))
}
