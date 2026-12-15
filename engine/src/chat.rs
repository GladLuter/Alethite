//! OpenAI-compatible /v1/chat/completions client with tools.
use crate::limits::Deadline;
use crate::usage::Usage;
use serde_json::{json, Value};
use std::time::Duration;

/// Wait after a 429 without Retry-After.
const DEFAULT_WAIT_SECS: u64 = 2;

/// Tries per call when OpenRouter keeps answering 429 (each try spends free quota).
pub const MAX_429_ATTEMPTS: u32 = 4;

enum Fail {
    /// 429: body text and Retry-After seconds.
    Limited(String, Option<u64>),
    Other(String),
}

fn send(
    base: &str,
    key: Option<&str>,
    model: &str,
    messages: &[Value],
    tools: &Value,
    timeout: Duration,
) -> Result<Value, Fail> {
    let url = format!("{}/chat/completions", base.trim_end_matches('/'));
    // No redirects: a redirect would send the whole conversation to another host.
    let mut req = ureq::AgentBuilder::new()
        .redirects(0)
        .build()
        .post(&url)
        .timeout(timeout);
    if let Some(k) = key {
        req = req.set("Authorization", &format!("Bearer {k}"));
    }
    let body = json!({"model": model, "messages": messages, "tools": tools, "stream": false});
    let resp = req.send_string(&body.to_string()).map_err(|e| match e {
        ureq::Error::Status(429, r) => {
            let wait = r.header("Retry-After").and_then(|s| s.trim().parse().ok());
            let mut text = String::new();
            let _ = std::io::Read::read_to_string(
                &mut std::io::Read::take(r.into_reader(), 4096),
                &mut text,
            );
            Fail::Limited(text, wait)
        }
        ureq::Error::Status(c, _) => Fail::Other(format!("chat HTTP {c}")),
        e => Fail::Other(format!("chat failed: {e}")),
    })?;
    if resp.status() >= 300 {
        return Err(Fail::Other(format!(
            "chat HTTP {} (redirects are not followed)",
            resp.status()
        )));
    }
    let v: Value =
        serde_json::from_str(&resp.into_string().map_err(|e| Fail::Other(e.to_string()))?)
            .map_err(|e| Fail::Other(e.to_string()))?;
    v["choices"][0]["message"]
        .as_object()
        .map(|_| v["choices"][0]["message"].clone())
        .ok_or_else(|| Fail::Other("chat: no message in answer".into()))
}

/// `base` ends with /v1 (Ollama `<url>/v1`, OpenRouter `https://openrouter.ai/api/v1`); returns `choices[0].message`.
/// `key` (OpenRouter only) goes just into the Authorization header and is scrubbed from errors. Every attempt is
/// counted (`requests`, and `usage` when given); a 429 is waited out by Retry-After inside the deadline,
/// a spent daily limit stops at once.
#[allow(clippy::too_many_arguments)]
pub fn complete_counted(
    base: &str,
    key: Option<&str>,
    model: &str,
    messages: &[Value],
    tools: &Value,
    cap_secs: u64,
    d: &Deadline,
    usage: Option<&Usage>,
    requests: &mut u32,
) -> Result<Value, String> {
    complete_tries(
        base,
        key,
        model,
        messages,
        tools,
        cap_secs,
        d,
        usage,
        requests,
        MAX_429_ATTEMPTS,
    )
}

/// `complete_counted` with its own number of tries; with one try a 429 is not waited out but returned as `BUSY`
/// (the check skips a busy model instead of spending its time and the free quota on it).
#[allow(clippy::too_many_arguments)]
pub fn complete_tries(
    base: &str,
    key: Option<&str>,
    model: &str,
    messages: &[Value],
    tools: &Value,
    cap_secs: u64,
    d: &Deadline,
    usage: Option<&Usage>,
    requests: &mut u32,
    tries: u32,
) -> Result<Value, String> {
    let tries = tries.max(1);
    for attempt in 1..=tries {
        let timeout = d.cap(cap_secs)?;
        *requests += 1;
        if let Some(u) = usage {
            u.bump();
        }
        match send(base, key, model, messages, tools, timeout) {
            Ok(m) => return Ok(m),
            Err(Fail::Other(e)) => {
                return Err(match key {
                    Some(k) => e.replace(k, "***"),
                    None => e,
                })
            }
            Err(Fail::Limited(body, wait)) => {
                let low = body.to_lowercase();
                if low.contains("per-day") || low.contains("daily") {
                    return Err(DAILY_LIMIT.into());
                }
                if tries == 1 {
                    return Err(BUSY.into());
                }
                if attempt == tries {
                    break;
                }
                // 2, 4, 8 s without Retry-After.
                let wait =
                    Duration::from_secs(wait.unwrap_or(DEFAULT_WAIT_SECS << (attempt - 1)).max(1));
                // Never sleep past the deadline.
                if d.left() <= wait + Duration::from_millis(200) {
                    return Err("rate limit (429) did not clear within the time limit".into());
                }
                std::thread::sleep(wait);
            }
        }
    }
    Err(format!(
        "rate limit (429): the model stayed busy after {tries} tries"
    ))
}

/// A 429 that was not waited out (one try): the model is busy now.
pub const BUSY: &str = "model busy (429)";

/// Spent-daily-limit error text (also how `check` recognises it).
pub const DAILY_LIMIT: &str = "OpenRouter daily limit of free requests is spent";

/// OpenRouter base URL. The override exists only in debug builds (tests with a fake server):
/// the shipped exe never sends the key anywhere but openrouter.ai.
pub fn openrouter_base() -> String {
    let url = if cfg!(debug_assertions) {
        std::env::var("ALETHITE_OPENROUTER_URL").ok()
    } else {
        None
    };
    url.unwrap_or_else(|| "https://openrouter.ai/api/v1".into())
}

pub fn openrouter_key() -> Result<String, String> {
    std::env::var("ALETHITE_OPENROUTER_KEY")
        .ok()
        .filter(|k| !k.is_empty())
        .ok_or_else(|| "ALETHITE_OPENROUTER_KEY is not set".into())
}
