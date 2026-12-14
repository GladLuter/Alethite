//! OpenAI-compatible /v1/chat/completions client with tools.
use serde_json::{json, Value};
use std::time::Duration;

/// `base` ends with /v1 (Ollama `<url>/v1`, OpenRouter `https://openrouter.ai/api/v1`).
/// Returns `choices[0].message`. `key` goes only into the Authorization header.
pub fn complete(base: &str, key: Option<&str>, model: &str, messages: &[Value], tools: &Value, timeout: Duration) -> Result<Value, String> {
    let url = format!("{}/chat/completions", base.trim_end_matches('/'));
    // No redirects: a redirect would send the whole conversation to another host.
    let mut req = ureq::AgentBuilder::new().redirects(0).build().post(&url).timeout(timeout);
    if let Some(k) = key {
        req = req.set("Authorization", &format!("Bearer {k}"));
    }
    let body = json!({"model": model, "messages": messages, "tools": tools, "stream": false});
    let resp = req.send_string(&body.to_string()).map_err(|e| match e {
        ureq::Error::Status(c, _) => format!("chat HTTP {c}"),
        e => format!("chat failed: {e}"),
    })?;
    if resp.status() >= 300 {
        return Err(format!("chat HTTP {} (redirects are not followed)", resp.status()));
    }
    let v: Value = serde_json::from_str(&resp.into_string().map_err(|e| e.to_string())?).map_err(|e| e.to_string())?;
    v["choices"][0]["message"].as_object().map(|_| v["choices"][0]["message"].clone()).ok_or_else(|| "chat: no message in answer".into())
}
