//! Per-day request counter for OpenRouter: `{ "<UTC YYYY-MM-DD>": { "openrouter": n } }`, 7 latest days.
use serde_json::{json, Map, Value};

const DAYS_KEPT: usize = 7;

pub struct Usage(std::path::PathBuf);

/// UTC date of a unix day number (Howard Hinnant's civil-from-days).
fn civil(days: i64) -> String {
    let z = days + 719_468;
    let era = z.div_euclid(146_097);
    let doe = z.rem_euclid(146_097);
    let yoe = (doe - doe / 1460 + doe / 36_524 - doe / 146_096) / 365;
    let doy = doe - (365 * yoe + yoe / 4 - yoe / 100);
    let mp = (5 * doy + 2) / 153;
    let d = doy - (153 * mp + 2) / 5 + 1;
    let m = if mp < 10 { mp + 3 } else { mp - 9 };
    let y = yoe + era * 400 + i64::from(m <= 2);
    format!("{y:04}-{m:02}-{d:02}")
}

fn today() -> String {
    let secs = std::time::SystemTime::now().duration_since(std::time::UNIX_EPOCH).map(|d| d.as_secs()).unwrap_or(0);
    civil((secs / 86_400) as i64)
}

impl Usage {
    pub fn new(path: &str) -> Usage {
        Usage(path.into())
    }

    fn load(&self) -> Map<String, Value> {
        std::fs::read_to_string(&self.0).ok().and_then(|s| serde_json::from_str(&s).ok()).unwrap_or_default()
    }

    pub fn today(&self) -> u64 {
        self.load().get(&today()).and_then(|d| d["openrouter"].as_u64()).unwrap_or(0)
    }

    /// +1 request today. Write errors are ignored: counting must never stop the work.
    pub fn bump(&self) {
        let mut m = self.load();
        let day = today();
        let n = m.get(&day).and_then(|d| d["openrouter"].as_u64()).unwrap_or(0) + 1;
        m.insert(day, json!({"openrouter": n}));
        let mut keys: Vec<String> = m.keys().cloned().collect();
        keys.sort();
        let extra = keys.len().saturating_sub(DAYS_KEPT);
        for k in &keys[..extra] {
            m.remove(k);
        }
        let mut tmp = self.0.clone().into_os_string();
        tmp.push(format!(".{}.tmp", std::process::id()));
        let tmp = std::path::PathBuf::from(tmp);
        if std::fs::write(&tmp, Value::Object(m).to_string()).and_then(|_| std::fs::rename(&tmp, &self.0)).is_err() {
            let _ = std::fs::remove_file(&tmp);
        }
    }
}

#[cfg(test)]
mod tests {
    #[test]
    fn dates() {
        assert_eq!(super::civil(0), "1970-01-01");
        assert_eq!(super::civil(20_436), "2025-12-14");
        assert_eq!(super::civil(19_782), "2024-02-29");
    }
}
