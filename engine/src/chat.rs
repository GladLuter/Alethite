//! Chat client with tools: OpenAI-compatible /v1/chat/completions (OpenRouter) or Ollama's own /api/chat.
use crate::limits::{Deadline, CONTEXT_TOKENS};
use crate::usage::Usage;
use serde_json::{json, Value};
use std::collections::HashMap;
use std::sync::atomic::{AtomicU64, Ordering};
use std::time::Duration;

/// Where a model is asked. Ollama goes to its own /api/chat, the one that takes the context size: its /v1 has no way to
/// set it, so a run would get the server's small default and Ollama would silently drop the start of the conversation,
/// the task with it. The check measures with the same `CONTEXT_TOKENS`, so a model is not reloaded between the two.
#[derive(Clone, Copy)]
pub enum Api<'a> {
    /// `base` ends with /v1 (`https://openrouter.ai/api/v1`); `key` goes just into the Authorization header and is
    /// scrubbed from errors.
    OpenAi { base: &'a str, key: Option<&'a str> },
    /// Ollama's URL, without /v1.
    Ollama { url: &'a str },
}

/// Wait after a 429 without Retry-After.
const DEFAULT_WAIT_SECS: u64 = 2;

/// A reset of the account's minute limit at most this far away is waited for; a later one is the daily limit.
const MINUTE_RESET_MS: u64 = 65_000;
/// Waits for that reset in one call, then the 429 counts as any other (each request may spend quota).
const MAX_RESET_WAITS: u32 = 5;
/// Milliseconds slept for such resets: the check takes them off a model's time.
pub static WAITED_MS: AtomicU64 = AtomicU64::new(0);

/// Tries per call when OpenRouter keeps answering 429 (each try spends free quota).
pub const MAX_429_ATTEMPTS: u32 = 4;

enum Fail {
    /// 429: body text, Retry-After seconds, and the milliseconds until X-RateLimit-Reset (an account limit only).
    Limited(String, Option<u64>, Option<u64>),
    /// 500 to 504, as the status or inside a 200 answer: a provider's passing failure.
    Server(String),
    /// The connection broke before the answer was in.
    Dropped(String),
    Other(String),
}

/// A request that failed without a status: a dropped connection, unless the time ran out.
fn lost(e: String) -> Fail {
    // Windows gives a timeout the system's own text, in the language of Windows: only its number can be told
    if e.contains("timed out") || e.contains("os error 10060") {
        Fail::Other("chat: the request timed out".into())
    } else {
        Fail::Dropped(e)
    }
}

/// One agent for every request of the engine, so a connection is kept alive between requests (OpenRouter's TLS handshake
/// is not repeated each step). No redirects: a redirect would send the whole conversation to another host.
pub(crate) fn agent() -> &'static ureq::Agent {
    static AGENT: std::sync::OnceLock<ureq::Agent> = std::sync::OnceLock::new();
    AGENT.get_or_init(|| ureq::AgentBuilder::new().redirects(0).build())
}

/// The first ~300 characters of an error answer, on one line: the server's own reason (a context too long, a model
/// without tools) instead of a bare status. `key` is scrubbed before the cut: a key the server echoed and the cut fell
/// inside would else leave its start in the error.
pub(crate) fn error_body(r: ureq::Response, key: Option<&str>) -> String {
    error_text(&body_text(r), key)
}

/// The first 4096 bytes of an answer as text. Lossy: a cut inside a character must not empty it, or a spent daily limit
/// reads as a busy model.
fn body_text(r: ureq::Response) -> String {
    let mut b = Vec::new();
    let _ = std::io::Read::read_to_end(&mut std::io::Read::take(r.into_reader(), 4096), &mut b);
    String::from_utf8_lossy(&b).into_owned()
}

/// An answer as JSON, or an error that starts with `what`: a status of 300 or more (redirects are not followed) with the
/// server's reason, a failed request, a body that is no JSON. `key` as in `error_body`.
pub(crate) fn json_answer(
    r: Result<ureq::Response, ureq::Error>,
    what: &str,
    key: Option<&str>,
) -> Result<Value, String> {
    match r {
        Ok(r) if r.status() >= 300 => Err(format!(
            "{what} HTTP {} (redirects are not followed)",
            r.status()
        )),
        Ok(r) => serde_json::from_str(&r.into_string().map_err(|e| format!("{what}: {e}"))?)
            .map_err(|e| format!("{what}: {e}")),
        Err(ureq::Error::Status(c, r)) => Err(format!("{what} HTTP {c}{}", error_body(r, key))),
        Err(e) => Err(format!("{what} failed: {e}")),
    }
}

fn error_text(body: &str, key: Option<&str>) -> String {
    let body = match key.filter(|k| !k.is_empty()) {
        Some(k) => body.replace(k, "***"),
        None => body.to_string(),
    };
    let t: String = body
        .split_whitespace()
        .collect::<Vec<_>>()
        .join(" ")
        .chars()
        .take(300)
        .collect();
    if t.is_empty() {
        t
    } else {
        format!(": {t}")
    }
}

/// The conversation in Ollama's own form: tool call arguments as objects, and each tool result named by its tool
/// (`tool_name`), since Ollama does not match results by call id.
fn to_ollama(messages: &[Value]) -> Vec<Value> {
    let mut names: HashMap<String, Value> = HashMap::new();
    messages
        .iter()
        .map(|m| {
            let mut m = m.clone();
            if let Some(calls) = m.get_mut("tool_calls").and_then(Value::as_array_mut) {
                for c in calls {
                    if let Some(id) = c["id"].as_str() {
                        names.insert(id.to_string(), c["function"]["name"].clone());
                    }
                    if let Some(a) = c.pointer_mut("/function/arguments") {
                        if let Some(s) = a.as_str() {
                            *a = serde_json::from_str(s).unwrap_or_else(|_| json!({}));
                        }
                    }
                }
            }
            if m["role"] == "tool" {
                if let Some(n) = m["tool_call_id"].as_str().and_then(|id| names.get(id)) {
                    m["tool_name"] = n.clone();
                }
            }
            if m.get("content").is_some_and(Value::is_null) {
                m["content"] = json!("");
            }
            m
        })
        .collect()
}

/// Ollama's answer message in the OpenAI form the loop keeps: every tool call gets an id (Ollama may send none) and its
/// arguments as a JSON string.
fn from_ollama(m: &Value) -> Option<Value> {
    let o = m.as_object()?;
    let mut out =
        json!({"role": "assistant", "content": o.get("content").cloned().unwrap_or(json!(""))});
    if let Some(calls) = o.get("tool_calls").and_then(Value::as_array) {
        if !calls.is_empty() {
            out["tool_calls"] = calls
                .iter()
                .enumerate()
                .map(|(i, c)| {
                    let args = match &c["function"]["arguments"] {
                        Value::String(s) => s.clone(),
                        Value::Null => "{}".into(),
                        a => a.to_string(),
                    };
                    let id = c["id"]
                        .as_str()
                        .map_or_else(|| format!("call_{i}"), String::from);
                    json!({"id": id, "type": "function",
                        "function": {"name": c["function"]["name"], "arguments": args}})
                })
                .collect();
        }
    }
    Some(out)
}

fn send(
    api: Api,
    model: &str,
    messages: &[Value],
    tools: &Value,
    timeout: Duration,
) -> Result<Value, Fail> {
    let (url, key, body) = match api {
        Api::OpenAi { base, key } => (
            format!("{}/chat/completions", base.trim_end_matches('/')),
            key,
            json!({"model": model, "messages": messages, "tools": tools, "stream": false}),
        ),
        Api::Ollama { url } => (
            format!("{}/api/chat", url.trim_end_matches('/')),
            None,
            json!({"model": model, "messages": to_ollama(messages), "tools": tools, "stream": false,
                "options": {"num_ctx": CONTEXT_TOKENS}}),
        ),
    };
    let mut req = agent().post(&url).timeout(timeout);
    if let Some(k) = key {
        req = req.set("Authorization", &format!("Bearer {k}"));
    }
    let v = match req.send_string(&body.to_string()) {
        Err(ureq::Error::Status(429, r)) => {
            let wait = r.header("Retry-After").and_then(|s| s.trim().parse().ok());
            let reset = reset_ms(&r);
            return Err(Fail::Limited(body_text(r), wait, reset));
        }
        Ok(r) if r.status() < 300 => {
            let s = r.into_string().map_err(|e| lost(format!("chat: {e}")))?;
            serde_json::from_str(&s).map_err(|e| Fail::Other(format!("chat: {e}")))?
        }
        r => {
            let fail: fn(String) -> Fail = match &r {
                Err(ureq::Error::Status(500..=504, _)) => Fail::Server,
                Err(ureq::Error::Transport(_)) => lost,
                _ => Fail::Other,
            };
            json_answer(r, "chat", key).map_err(fail)?
        }
    };
    let choice = &v["choices"][0];
    // a 200 answer may carry the failure, at the top or in the choice
    if let Some(e) = [&v["error"], &choice["error"]]
        .into_iter()
        .find(|e| !e.is_null())
    {
        let code = e["code"]
            .as_u64()
            .or_else(|| e["code"].as_str()?.parse().ok());
        let e = e.to_string();
        let low = e.to_lowercase();
        if low.contains("per-day") || low.contains("daily") {
            return Err(Fail::Other(DAILY_LIMIT.into()));
        }
        if code == Some(429) {
            return Err(Fail::Limited(e, None, None));
        }
        let e = format!("chat: the answer is an error{}", error_text(&e, key));
        return Err(if matches!(code, Some(500..=504)) {
            Fail::Server(e)
        } else {
            Fail::Other(e)
        });
    }
    let m = match api {
        Api::OpenAi { .. } => choice["message"]
            .as_object()
            .map(|_| choice["message"].clone()),
        Api::Ollama { .. } => from_ollama(&v["message"]),
    };
    let mut m = m.ok_or_else(|| Fail::Other("chat: no message in answer".into()))?;
    let why = choice["finish_reason"].as_str().unwrap_or("");
    let long = why == "length" || v["done_reason"] == "length";
    if long || why == "content_filter" || why == "error" {
        let note = if long {
            "by the model's length limit".to_string()
        } else {
            format!("short: finish_reason {why}")
        };
        let cut = m["content"]
            .as_str()
            .filter(|t| !t.trim().is_empty())
            // some servers send `[]` or `null` where there is no call
            .filter(|_| m["tool_calls"].as_array().is_none_or(|c| c.is_empty()))
            .map(|t| format!("{t}\n[the answer was cut {note}]"));
        if let Some(t) = cut {
            m["content"] = json!(t);
        }
    }
    Ok(m)
}

/// Milliseconds until X-RateLimit-Reset, counted from the server's own `Date`: this computer's clock may be minutes off.
fn reset_ms(r: &ureq::Response) -> Option<u64> {
    let at: u64 = r.header("X-RateLimit-Reset")?.trim().parse().ok()?;
    let now = r.header("Date").and_then(http_date_ms).unwrap_or_else(|| {
        std::time::UNIX_EPOCH
            .elapsed()
            .unwrap_or_default()
            .as_millis() as u64
    });
    Some(at.saturating_sub(now))
}

/// "Tue, 15 Nov 1994 08:12:31 GMT", the one form servers send today.
fn http_date_ms(s: &str) -> Option<u64> {
    let p: Vec<&str> = s.split([' ', ':']).collect();
    let [_, day, month, year, h, m, sec, "GMT"] = p[..] else {
        return None;
    };
    let n = |s: &str| s.parse::<u64>().ok().filter(|v| *v < 10_000);
    let month = "JanFebMarAprMayJunJulAugSepOctNovDec".find(month)? as u64 / 3 + 1;
    // days since 1970-01-01, the year taken to begin in March so that a leap day is its last one
    let y = n(year)?.checked_sub(u64::from(month < 3))?;
    let doy = (153 * ((month + 9) % 12) + 2) / 5 + n(day)?.checked_sub(1)?;
    let days = (y * 365 + y / 4 - y / 100 + y / 400 + doy).checked_sub(719_468)?;
    Some((((days * 24 + n(h)?) * 60 + n(m)?) * 60 + n(sec)?) * 1000)
}

fn scrub(api: Api, e: String) -> String {
    match api {
        Api::OpenAi { key: Some(k), .. } => e.replace(k, "***"),
        _ => e,
    }
}

/// Asks the model; returns its answer message in the OpenAI form (`choices[0].message`). Every attempt is counted (`requests`, and `usage` when given); a 429 is waited out by Retry-After inside the deadline,
/// a spent daily limit stops at once.
/// With more tries (a run) a 500 to 504 is waited out as a 429, and a dropped connection is tried once more.
/// The account's minute limit (a 429 with a reset within a minute) is waited for in both cases, and is no try.
/// With one try any other 429 is not waited out but returned as `BUSY` (the check skips a busy model instead of spending its
/// time and the free quota on it).
#[allow(clippy::too_many_arguments)]
pub fn complete_tries(
    api: Api,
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
    let (mut attempt, mut resets, mut dropped) = (0, 0, false);
    loop {
        attempt += 1;
        let timeout = d.cap(cap_secs)?;
        *requests += 1;
        if let Some(u) = usage {
            u.bump();
        }
        // the wait before the next try, and the error when there is none left
        let (wait, gave_up) = match send(api, model, messages, tools, timeout) {
            Ok(m) => return Ok(m),
            Err(Fail::Dropped(_)) if tries > 1 && !dropped => {
                dropped = true;
                attempt -= 1;
                std::thread::sleep(Duration::from_secs(1).min(d.left()));
                continue;
            }
            Err(Fail::Server(e)) if tries > 1 => (None, scrub(api, e)),
            Err(Fail::Other(e) | Fail::Server(e) | Fail::Dropped(e)) => return Err(scrub(api, e)),
            Err(Fail::Limited(body, wait, reset)) => {
                let low = body.to_lowercase();
                if low.contains("per-day")
                    || low.contains("daily")
                    || reset.is_some_and(|ms| ms > MINUTE_RESET_MS)
                {
                    return Err(DAILY_LIMIT.into());
                }
                if let Some(ms) = reset.filter(|_| resets < MAX_RESET_WAITS) {
                    let wait = Duration::from_millis(ms + 500);
                    if d.left() <= wait + Duration::from_millis(200) {
                        return Err(RATE_WAIT.into());
                    }
                    std::thread::sleep(wait);
                    WAITED_MS.fetch_add(wait.as_millis() as u64, Ordering::Relaxed);
                    (attempt, resets) = (attempt - 1, resets + 1);
                    continue;
                }
                if tries == 1 {
                    return Err(BUSY.into());
                }
                let busy = format!("rate limit (429): the model stayed busy after {tries} tries");
                (wait, busy)
            }
        };
        if attempt == tries {
            return Err(gave_up);
        }
        // 2, 4, 8 s without Retry-After.
        let wait = Duration::from_secs(wait.unwrap_or(DEFAULT_WAIT_SECS << (attempt - 1)).max(1));
        // Never sleep past the deadline.
        if d.left() <= wait + Duration::from_millis(200) {
            return Err(if gave_up.starts_with("rate limit") {
                RATE_WAIT.into()
            } else {
                gave_up
            });
        }
        std::thread::sleep(wait);
    }
}

/// A wait for a rate limit that did not fit the deadline.
pub const RATE_WAIT: &str = "rate limit (429) did not clear within the time limit";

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

#[cfg(test)]
mod tests {
    use super::*;
    #[test]
    fn a_body_cut_inside_a_character_keeps_its_text() {
        let body = format!("daily{}ж", "x".repeat(4090)); // the two bytes of ж are the 4096th and 4097th
        let r = ureq::Response::new(429, "Too Many Requests", &body).unwrap();
        assert!(body_text(r).starts_with("daily"));
    }
    #[test]
    fn a_reset_is_counted_from_the_date_of_the_server() {
        assert_eq!(
            http_date_ms("Thu, 01 Jan 1970 00:00:00 GMT"),
            Some(0),
            "epoch"
        );
        assert_eq!(
            http_date_ms("Tue, 29 Feb 2028 23:59:59 GMT"),
            Some(1_835_481_599_000)
        );
        // the server's clock is years from this one
        let r: ureq::Response = "HTTP/1.1 429 X\r\nDate: Tue, 15 Nov 1994 08:12:31 GMT\r\nX-RateLimit-Reset: 784887181000\r\n\r\n"
            .parse()
            .unwrap();
        assert_eq!(reset_ms(&r), Some(30_000));
    }
    #[test]
    fn ollama_form_round_trip() {
        let answer = json!({"role": "assistant", "content": "", "tool_calls": [
            {"function": {"name": "read_file", "arguments": {"path": "a.txt"}}},
            {"function": {"name": "grep", "arguments": null}}]});
        let m = from_ollama(&answer).unwrap();
        assert_eq!(m["tool_calls"][0]["id"], "call_0");
        assert_eq!(
            m["tool_calls"][0]["function"]["arguments"],
            r#"{"path":"a.txt"}"#
        );
        assert_eq!(m["tool_calls"][1]["function"]["arguments"], "{}");
        let back = to_ollama(&[
            json!({"role": "user", "content": "work"}),
            m,
            json!({"role": "tool", "tool_call_id": "call_0", "content": "hello"}),
            json!({"role": "tool", "tool_call_id": "call_1", "content": "none"}),
        ]);
        assert_eq!(back[0], json!({"role": "user", "content": "work"}));
        assert_eq!(
            back[1]["tool_calls"][0]["function"]["arguments"],
            json!({"path": "a.txt"})
        );
        assert_eq!(back[2]["tool_name"], "read_file");
        assert_eq!(back[3]["tool_name"], "grep");
        assert!(from_ollama(&Value::Null).is_none());
        assert_eq!(
            from_ollama(&json!({"content": "hi"})).unwrap(),
            json!({"role": "assistant", "content": "hi"})
        );
    }
    #[test]
    fn an_echoed_key_is_scrubbed_before_the_cut() {
        let key = format!("sk-or-v1-{}", "a".repeat(64));
        let body = format!("{}  bad key {key} given", "x".repeat(280));
        let t = error_text(&body, Some(&key));
        assert!(!t.contains("sk-or") && !t.contains("aaaa"), "{t}");
        assert!(
            t.starts_with(": xxx") && t.ends_with("bad key *** given"),
            "{t}"
        ); // the key sat across char 300
        assert_eq!(
            error_text(" too\n long  context ", None),
            ": too long context"
        );
        assert_eq!(error_text("", Some("k")), "");
    }
}
