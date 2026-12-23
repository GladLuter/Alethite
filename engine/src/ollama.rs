use crate::limits::*;
use serde_json::{json, Value};
use std::time::Duration;

pub(crate) fn call(
    base: &str,
    path: &str,
    body: Option<Value>,
    t: Duration,
) -> Result<Value, String> {
    let url = format!("{}{}", base.trim_end_matches('/'), path);
    let agent = crate::chat::agent(); // never follows a redirect
    let r = match body {
        Some(b) => agent.post(&url).timeout(t).send_string(&b.to_string()),
        None => agent.get(&url).timeout(t).call(),
    };
    crate::chat::json_answer(r, path, None)
}

pub fn version(base: &str, d: &Deadline) -> Result<String, String> {
    Ok(call(base, "/api/version", None, d.cap(10)?)?["version"]
        .as_str()
        .unwrap_or("")
        .into())
}

/// Model names, smallest file first.
pub fn tags(base: &str, d: &Deadline) -> Result<Vec<String>, String> {
    let v = call(base, "/api/tags", None, d.cap(10)?)?;
    let mut m: Vec<(u64, String)> = v["models"]
        .as_array()
        .map(|a| {
            a.iter()
                .filter_map(|x| {
                    Some((
                        x["size"].as_u64().unwrap_or(0),
                        x["name"].as_str()?.to_string(),
                    ))
                })
                .collect()
        })
        .unwrap_or_default();
    m.sort();
    Ok(m.into_iter().map(|x| x.1).collect())
}

pub struct Info {
    pub params_b: Option<f64>,
    pub tools: bool,
    pub embedding: bool,
    /// The longest context the model was trained for, when Ollama says.
    pub context: Option<u64>,
}

pub fn show(base: &str, name: &str, d: &Deadline) -> Result<Info, String> {
    let v = call(base, "/api/show", Some(json!({"model": name})), d.cap(30)?)?;
    let caps: Vec<&str> = v["capabilities"]
        .as_array()
        .map(|a| a.iter().filter_map(|x| x.as_str()).collect())
        .unwrap_or_default();
    Ok(Info {
        params_b: parse_params(v["details"]["parameter_size"].as_str().unwrap_or("")),
        tools: caps.contains(&"tools"),
        embedding: caps.contains(&"embedding") && !caps.contains(&"completion"),
        context: v["model_info"]["general.architecture"]
            .as_str()
            .and_then(|a| v["model_info"][format!("{a}.context_length")].as_u64()),
    })
}

fn parse_params(s: &str) -> Option<f64> {
    let s = s.trim().to_uppercase();
    let (n, mul) = match s.chars().last()? {
        'B' => (&s[..s.len() - 1], 1.0),
        'M' => (&s[..s.len() - 1], 0.001),
        _ => return None,
    };
    n.trim().parse::<f64>().ok().map(|x| x * mul)
}

pub struct Speed {
    pub prefill_tps: f64,
    pub gen_tps: f64,
}

fn tps(count: &Value, ns: &Value, what: &str) -> Result<f64, String> {
    let (c, d) = (count.as_f64().unwrap_or(0.0), ns.as_f64().unwrap_or(0.0));
    if c > 0.0 && d > 0.0 {
        Ok(c / (d / 1e9))
    } else {
        Err(format!("Ollama reported no timing for {what}"))
    }
}

pub fn measure(base: &str, name: &str, d: &Deadline) -> Result<Speed, String> {
    // A new start each time: Ollama counts the cached part of a text it has seen but not the time it took, so a text left
    // in its cache by an interrupted check would measure a slow model as fast.
    let filler = format!(
        "{} {}",
        std::time::UNIX_EPOCH
            .elapsed()
            .unwrap_or_default()
            .as_nanos(),
        "The quick brown fox jumps over the lazy dog. ".repeat(PROBE_PROMPT_TOKENS as usize / 10)
    );
    let v = call(
        base,
        "/api/generate",
        Some(json!({"model": name, "prompt": filler, "stream": false,
                    "options": {"num_ctx": CONTEXT_TOKENS, "num_predict": 64}})),
        d.cap(1800)?,
    )?;
    // one token has no time to divide by
    if v["eval_count"].as_u64() == Some(1) {
        return Err("answered too short to measure".into());
    }
    Ok(Speed {
        prefill_tps: tps(
            &v["prompt_eval_count"],
            &v["prompt_eval_duration"],
            "prompt reading",
        )?,
        gen_tps: tps(&v["eval_count"], &v["eval_duration"], "answering")?,
    })
}

/// Ask Ollama to drop the model from memory; false when it did not answer well.
pub fn unload(base: &str, name: &str, d: &Deadline) -> bool {
    // What is left of the budget, but at least 2 s so a slow unload still gets a fair try.
    let t = d
        .left()
        .clamp(Duration::from_secs(2), Duration::from_secs(10));
    call(
        base,
        "/api/generate",
        Some(json!({"model": name, "keep_alive": 0})),
        t,
    )
    .is_ok()
}

/// True when this model sits fully in video memory.
pub fn fully_in_gpu(base: &str, name: &str, d: &Deadline) -> bool {
    let Ok(t) = d.cap(10) else { return false };
    call(base, "/api/ps", None, t)
        .ok()
        .and_then(|v| {
            v["models"]
                .as_array()?
                .iter()
                .find(|m| m["name"] == name || m["model"] == name)
                .cloned()
        })
        .is_some_and(|m| {
            m["size"].as_u64().unwrap_or(0) > 0 && m["size_vram"].as_u64() >= m["size"].as_u64()
        })
}

#[cfg(test)]
mod tests {
    #[test]
    fn params() {
        assert_eq!(super::parse_params("8.2B"), Some(8.2));
        assert_eq!(super::parse_params("300M"), Some(0.3));
        assert_eq!(super::parse_params(""), None);
    }
}
