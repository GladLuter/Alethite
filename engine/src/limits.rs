//! Every threshold of the check, in one place.
pub const CONTEXT_TOKENS: u32 = 32768;
pub const PROBE_PROMPT_TOKENS: u32 = 2000;
pub const START_TOKENS: f64 = 4000.0;
pub const MAX_START_SECONDS: f64 = 60.0;
pub const MIN_GEN_TPS: f64 = 20.0;
pub const CODER_MIN_PARAMS_B: f64 = 7.0;
pub const EARLY_STOP_FACTOR: f64 = 4.0;
/// Deadline of the whole check. The mod caps the cg.py call at 600 s and cg.py waits for the engine
/// ~570 s minus any download, so the engine must finish well inside that.
pub const CHECK_SECONDS: u64 = 480;
/// OpenRouter's share of the check, 5/16 (150 s of 480): its probes may not eat the Ollama measuring.
pub fn openrouter_seconds(total: u64) -> u64 {
    total * 5 / 16
}

/// Time left for the whole check; every request is capped by it.
pub struct Deadline(std::time::Instant);

impl Deadline {
    /// A day at most: a larger value would overflow the clock.
    pub fn new(secs: u64) -> Deadline {
        Deadline(std::time::Instant::now() + std::time::Duration::from_secs(secs.min(86_400)))
    }
    pub fn expired(&self) -> bool {
        self.left() < MIN_LEFT
    }
    pub fn left(&self) -> std::time::Duration {
        self.0.saturating_duration_since(std::time::Instant::now())
    }
    /// min(own cap, time left), or an error when the budget is spent.
    pub fn cap(&self, secs: u64) -> Result<std::time::Duration, String> {
        if self.expired() {
            return Err(BUDGET_SPENT.into());
        }
        Ok(self.left().min(std::time::Duration::from_secs(secs)))
    }
}

/// A request timeout shorter than this is not worth sending.
const MIN_LEFT: std::time::Duration = std::time::Duration::from_millis(100);
pub const BUDGET_SPENT: &str = "check time budget spent";

/// shortcut: the table ages, update it when model sizes shift.
pub fn pull_class(vram_mb: u64) -> &'static str {
    match vram_mb {
        0 => "none",
        1..=6143 => "3–4B",
        6144..=10239 => "7–8B",
        10240..=16383 => "up to 14B",
        _ => "up to ~30B",
    }
}

#[cfg(test)]
mod tests {
    use super::*;
    #[test]
    fn openrouter_gets_a_fixed_share() {
        assert_eq!(
            (openrouter_seconds(CHECK_SECONDS), openrouter_seconds(16)),
            (150, 5)
        );
    }
    #[test]
    fn classes() {
        assert_eq!(pull_class(0), "none");
        assert_eq!(pull_class(4096), "3–4B");
        assert_eq!(pull_class(8192), "7–8B");
        assert_eq!(pull_class(12288), "up to 14B");
        assert_eq!(pull_class(24576), "up to ~30B");
    }
}
