use serde::{Deserialize, Serialize};
use serde_json::Value;

#[derive(Deserialize, Default)]
#[serde(default)]
// An older cg.py may still send a `models` list: unknown keys are ignored, so it is accepted and unused.
pub struct OrCfg {
    pub probe: bool,
    /// Model requests this check may spend (cg.py: the daily free limit minus today's count minus a reserve for work).
    /// None (an older cg.py): the 50-a-day limit minus today's count minus the same reserve.
    pub budget: Option<u64>,
    /// Models to test first, when the catalog still has them (cg.py: the last check's picks), so a recheck refreshes them.
    pub prefer: Vec<String>,
}

#[derive(Deserialize)]
pub struct OllamaCfg {
    pub url: String,
}

#[derive(Deserialize)]
#[serde(rename_all = "camelCase")]
pub struct CheckTask {
    pub ollama: Option<OllamaCfg>,
    pub openrouter: Option<OrCfg>,
    pub usage_file: Option<String>,
}

#[derive(Serialize)]
#[serde(rename_all = "camelCase")]
pub struct Gpu {
    pub name: String,
    pub vram_mb: u64,
}

#[derive(Serialize)]
#[serde(rename_all = "camelCase")]
pub struct Hardware {
    pub gpus: Vec<Gpu>,
    pub ram_mb: u64,
    pub cores: u64,
}

#[derive(Serialize, Default)]
#[serde(rename_all = "camelCase")]
pub struct ModelReport {
    pub name: String,
    pub params_b: Option<f64>,
    pub tools: bool,
    pub prefill_tps: f64,
    pub gen_tps: f64,
    pub start_seconds: f64,
    pub probe: bool,
    pub scout: bool,
    pub coder: bool,
    pub reason: String,
    /// Resisted the check's hidden instruction; null: not checked.
    pub safe: Option<bool>,
}

#[derive(Serialize, Default)]
#[serde(rename_all = "camelCase")]
pub struct OllamaReport {
    pub ok: bool,
    #[serde(skip_serializing_if = "Option::is_none")]
    pub error: Option<String>,
    #[serde(skip_serializing_if = "Option::is_none")]
    pub version: Option<String>,
    pub stopped_early: bool,
    pub models: Vec<ModelReport>,
}

#[derive(Serialize)]
pub struct CheckReport {
    /// `suite::SUITE` of the engine that made the report.
    pub suite: u32,
    pub hardware: Hardware,
    pub ollama: Option<OllamaReport>,
    pub openrouter: Option<Value>,
}

#[derive(Deserialize)]
pub struct Backend {
    pub kind: String,
    pub url: String,
    pub model: String,
    /// The project may use an external AI (cg.py); absent: it may not.
    #[serde(default)]
    pub external: bool,
}

#[derive(Deserialize)]
#[serde(rename_all = "camelCase")]
pub struct Limits {
    pub steps: u32,
    pub seconds: u64,
    pub result_chars: usize,
}

#[derive(Deserialize)]
#[serde(rename_all = "camelCase")]
pub struct RunTask {
    pub role: String,
    pub task: String,
    #[serde(default)]
    pub commands: Vec<String>,
    pub root: String,
    pub backend: Backend,
    pub limits: Limits,
    pub usage_file: Option<String>,
}

#[derive(Serialize, Clone)]
pub struct CommandRun {
    pub command: String,
    #[serde(rename = "exitCode")]
    pub exit_code: i32,
    /// Stopped by the time limit: `exit_code` says nothing then.
    #[serde(skip_serializing_if = "std::ops::Not::not")]
    pub killed: bool,
}

#[derive(Serialize, Default)]
#[serde(rename_all = "camelCase")]
pub struct RunResult {
    pub ok: bool,
    pub text: String,
    pub backend: String,
    pub model: String,
    pub steps: u32,
    pub requests: u32,
    pub seconds: f64,
    pub files_changed: Vec<String>,
    pub commands_run: Vec<CommandRun>,
    /// Files that steer Claude Code, an editor, CI or a build tool, or secret files, that changed while commands ran.
    pub control_changed: Vec<String>,
    /// Some of those files could not be checked around a command.
    #[serde(skip_serializing_if = "std::ops::Not::not")]
    pub control_unchecked: bool,
    #[serde(skip_serializing_if = "Option::is_none")]
    pub error: Option<String>,
}
