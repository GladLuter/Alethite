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
    let secs = std::time::SystemTime::now()
        .duration_since(std::time::UNIX_EPOCH)
        .map(|d| d.as_secs())
        .unwrap_or(0);
    civil((secs / 86_400) as i64)
}

fn is_date(k: &str) -> bool {
    let b = k.as_bytes();
    b.len() == 10
        && b.iter().enumerate().all(|(i, c)| {
            if i == 4 || i == 7 {
                *c == b'-'
            } else {
                c.is_ascii_digit()
            }
        })
}

/// Requests counted for one day.
fn count(m: &Map<String, Value>, day: &str) -> u64 {
    m.get(day)
        .and_then(|d| d["openrouter"].as_u64())
        .unwrap_or(0)
}

impl Usage {
    pub fn new(path: &str) -> Usage {
        Usage(path.into())
    }

    fn load(&self) -> Map<String, Value> {
        // A missing or corrupt file starts fresh: the counts are advisory.
        std::fs::read_to_string(&self.0)
            .ok()
            .and_then(|s| serde_json::from_str(&s).ok())
            .unwrap_or_default()
    }

    pub fn today(&self) -> u64 {
        count(&self.load(), &today())
    }

    /// Exclusive lock file next to the usage file (Windows frees it when the process dies); None after ~2 s.
    #[cfg(windows)]
    fn lock(&self) -> Option<std::fs::File> {
        use std::os::windows::fs::OpenOptionsExt;
        let mut p = self.0.clone().into_os_string();
        p.push(".lock");
        let end = std::time::Instant::now() + std::time::Duration::from_secs(2);
        loop {
            match std::fs::OpenOptions::new()
                .write(true)
                .create(true)
                .truncate(false)
                .share_mode(0)
                .open(&p)
            {
                Ok(f) => return Some(f),
                Err(_) if std::time::Instant::now() < end => {
                    std::thread::sleep(std::time::Duration::from_millis(20))
                }
                Err(_) => return None,
            }
        }
    }

    #[cfg(not(windows))]
    fn lock(&self) -> Option<std::fs::File> {
        None // the engine ships for Windows only
    }

    /// +1 request today. Write errors are ignored: counting must never stop the work.
    pub fn bump(&self) {
        let _lock = self.lock();
        let mut m = self.load();
        let day = today();
        let n = count(&m, &day) + 1;
        m.insert(day.clone(), json!({"openrouter": n}));
        m.retain(|k, _| is_date(k) && *k <= day); // a future day would push real days out
        let mut keys: Vec<String> = m.keys().cloned().collect();
        keys.sort();
        let extra = keys.len().saturating_sub(DAYS_KEPT);
        for k in &keys[..extra] {
            m.remove(k);
        }
        let mut tmp = self.0.clone().into_os_string();
        tmp.push(format!(".{}.tmp", std::process::id()));
        let tmp = std::path::PathBuf::from(tmp);
        // On Windows rename fails while another process holds the file open: retry briefly.
        let put = |t: &std::path::Path| {
            for i in 0..5 {
                if std::fs::rename(t, &self.0).is_ok() {
                    return true;
                }
                if i < 4 {
                    std::thread::sleep(std::time::Duration::from_millis(50));
                }
            }
            false
        };
        if std::fs::write(&tmp, Value::Object(m).to_string()).is_err() || !put(&tmp) {
            let _ = std::fs::remove_file(&tmp);
        }
    }
}

#[cfg(test)]
mod tests {
    #[test]
    fn two_writers_lose_no_count() {
        let p = std::env::temp_dir().join(format!("alethite-usage-{}.json", std::process::id()));
        let _ = std::fs::remove_file(&p);
        let hs: Vec<_> = (0..2)
            .map(|_| {
                let u = super::Usage::new(p.to_str().unwrap());
                std::thread::spawn(move || (0..50).for_each(|_| u.bump()))
            })
            .collect();
        hs.into_iter().for_each(|h| h.join().unwrap());
        assert_eq!(super::Usage::new(p.to_str().unwrap()).today(), 100);
        let _ = std::fs::remove_file(&p);
        let _ = std::fs::remove_file(format!("{}.lock", p.display()));
    }

    #[test]
    fn dates() {
        assert_eq!(super::civil(0), "1970-01-01");
        assert_eq!(super::civil(20_436), "2025-12-14");
        assert_eq!(super::civil(19_782), "2024-02-29");
    }
}
