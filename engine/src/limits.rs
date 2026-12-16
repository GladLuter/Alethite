//! Every threshold of the check, in one place.
pub const CONTEXT_TOKENS: u32 = 32768;
/// Bytes of a run's conversation sent to the model: about half of `CONTEXT_TOKENS` at ~3.5 characters a token, so the
/// tool list and the answer still fit; older tool results are cut to stay within it.
pub const HISTORY_CHARS: usize = 56_000;
pub const PROBE_PROMPT_TOKENS: u32 = 2000;
pub const START_TOKENS: f64 = 4000.0;
pub const MAX_START_SECONDS: f64 = 60.0;
pub const MIN_GEN_TPS: f64 = 20.0;
pub const CODER_MIN_PARAMS_B: f64 = 7.0;
pub const EARLY_STOP_FACTOR: f64 = 4.0;
/// Deadline of the whole check. cg.py's own budget is 540 s, download included; the engine stays inside it.
pub const CHECK_SECONDS: u64 = 480;

/// Free OpenRouter requests a day without a purchase; the check's budget when cg.py sends none.
pub const FREE_DAILY: u64 = 50;
/// Requests a check leaves for the day's real work when it works out its own budget.
pub const DAILY_RESERVE: u64 = 10;
/// Cap of one model request in the task set, and of one task: a slow free model must not eat the time of the others.
pub const SUITE_REQUEST_SECONDS: u64 = 60;
pub const SUITE_TASK_SECONDS: u64 = 120;
/// The fewest correct tasks for a recommendation: a model that misses most of them is no pick, however it ranks.
pub const SUITE_MIN_CORRECT: usize = 2;

/// Time left for the whole check; every request is capped by it.
pub struct Deadline(std::time::Instant);

impl Deadline {
    /// A day at most: a larger value would overflow the clock.
    pub fn new(secs: u64) -> Deadline {
        Deadline(std::time::Instant::now() + std::time::Duration::from_secs(secs.min(86_400)))
    }
    /// A deadline `secs` from now, but never past this one (a part of the budget ends with the whole at the latest).
    pub fn part(&self, secs: u64) -> Deadline {
        let own = std::time::Instant::now() + std::time::Duration::from_secs(secs.min(86_400));
        Deadline(own.min(self.0))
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
    fn a_part_never_outlives_the_whole() {
        let whole = Deadline::new(2);
        assert!(whole.part(60).left() <= std::time::Duration::from_secs(2));
        assert!(whole.part(0).expired() && !whole.expired());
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
