use crate::limits::*;
use serde_json::{json, Value};
use std::time::Duration;

fn call(base: &str, path: &str, body: Option<Value>, secs: u64) -> Result<Value, String> {
    let url = format!("{}{}", base.trim_end_matches('/'), path);
    let r = match body {
        Some(b) => ureq::post(&url).timeout(Duration::from_secs(secs)).send_string(&b.to_string()),
        None => ureq::get(&url).timeout(Duration::from_secs(secs)).call(),
    };
    match r {
        Ok(r) => serde_json::from_str(&r.into_string().map_err(|e| e.to_string())?).map_err(|e| format!("{path}: {e}")),
        Err(ureq::Error::Status(c, _)) => Err(format!("{path}: HTTP {c}")),
        Err(e) => Err(format!("{path}: {e}")),
    }
}

pub fn version(base: &str) -> Result<String, String> {
    Ok(call(base, "/api/version", None, 10)?["version"].as_str().unwrap_or("").into())
}

/// Model names, smallest file first.
pub fn tags(base: &str) -> Result<Vec<String>, String> {
    let v = call(base, "/api/tags", None, 10)?;
    let mut m: Vec<(u64, String)> = v["models"]
        .as_array()
        .map(|a| a.iter().filter_map(|x| Some((x["size"].as_u64().unwrap_or(0), x["name"].as_str()?.to_string()))).collect())
        .unwrap_or_default();
    m.sort();
    Ok(m.into_iter().map(|x| x.1).collect())
}

pub struct Info {
    pub params_b: Option<f64>,
    pub tools: bool,
    pub embedding: bool,
}

pub fn show(base: &str, name: &str) -> Result<Info, String> {
    let v = call(base, "/api/show", Some(json!({"model": name})), 30)?;
    let caps: Vec<&str> = v["capabilities"].as_array().map(|a| a.iter().filter_map(|x| x.as_str()).collect()).unwrap_or_default();
    Ok(Info {
        params_b: parse_params(v["details"]["parameter_size"].as_str().unwrap_or("")),
        tools: caps.contains(&"tools"),
        embedding: caps.contains(&"embedding") && !caps.contains(&"completion"),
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

fn tps(count: &Value, ns: &Value) -> f64 {
    let (c, d) = (count.as_f64().unwrap_or(0.0), ns.as_f64().unwrap_or(0.0));
    if d > 0.0 { c / (d / 1e9) } else { 0.0 }
}

pub fn measure(base: &str, name: &str) -> Result<Speed, String> {
    // Changing prompt text per repeat would defeat nothing here; a constant filler is enough.
    let filler = "The quick brown fox jumps over the lazy dog. ".repeat(PROBE_PROMPT_TOKENS as usize / 10);
    let v = call(
        base,
        "/api/generate",
        Some(json!({"model": name, "prompt": filler, "stream": false,
                    "options": {"num_ctx": CONTEXT_TOKENS, "num_predict": 64}})),
        1800,
    )?;
    Ok(Speed {
        prefill_tps: tps(&v["prompt_eval_count"], &v["prompt_eval_duration"]),
        gen_tps: tps(&v["eval_count"], &v["eval_duration"]),
    })
}

/// True when the loaded model sits fully in video memory.
pub fn fully_in_gpu(base: &str) -> bool {
    call(base, "/api/ps", None, 10)
        .ok()
        .and_then(|v| v["models"].as_array()?.first().cloned())
        .is_some_and(|m| m["size"].as_u64().unwrap_or(0) > 0 && m["size_vram"].as_u64() >= m["size"].as_u64())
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
