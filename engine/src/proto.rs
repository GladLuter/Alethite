use serde::{Deserialize, Serialize};
use serde_json::Value;

#[derive(Deserialize)]
pub struct OllamaCfg {
    pub url: String,
}

#[derive(Deserialize)]
#[serde(rename_all = "camelCase")]
pub struct CheckTask {
    pub ollama: Option<OllamaCfg>,
    // Filled in by a later task (OpenRouter).
    #[allow(dead_code)]
    pub openrouter: Option<Value>,
    #[allow(dead_code)]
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
    pub fully_in_gpu: bool,
    pub prefill_tps: f64,
    pub gen_tps: f64,
    pub start_seconds: f64,
    pub probe: bool,
    pub scout: bool,
    pub coder: bool,
    pub reason: String,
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
pub struct Pull {
    pub class: String,
}

#[derive(Serialize)]
pub struct CheckReport {
    pub hardware: Hardware,
    pub ollama: Option<OllamaReport>,
    pub pull: Option<Pull>,
    pub openrouter: Option<Value>,
}
