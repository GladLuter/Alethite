//! Every threshold of the check, in one place.
pub const CONTEXT_TOKENS: u32 = 32768;
pub const PROBE_PROMPT_TOKENS: u32 = 2000;
pub const START_TOKENS: f64 = 4000.0;
pub const MAX_START_SECONDS: f64 = 60.0;
pub const MIN_GEN_TPS: f64 = 20.0;
pub const CODER_MIN_PARAMS_B: f64 = 7.0;
pub const EARLY_STOP_FACTOR: f64 = 4.0;

/// shortcut: the table ages, update it when model sizes shift.
pub fn pull_class(vram_mb: u64) -> &'static str {
    match vram_mb {
        0 => "none",
        1..=6143 => "3-4B",
        6144..=10239 => "7-8B",
        10240..=16383 => "up to 14B",
        _ => "up to ~30B",
    }
}

#[cfg(test)]
mod tests {
    use super::*;
    #[test]
    fn classes() {
        assert_eq!(pull_class(0), "none");
        assert_eq!(pull_class(4096), "3-4B");
        assert_eq!(pull_class(8192), "7-8B");
        assert_eq!(pull_class(12288), "up to 14B");
        assert_eq!(pull_class(24576), "up to ~30B");
    }
}
