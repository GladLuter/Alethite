use crate::chat;
use crate::limits::*;
use crate::ollama;
use crate::proto::*;
use crate::usage::Usage;
use serde_json::{json, Value};

pub fn run(task: CheckTask) -> CheckReport {
    // cg.py passes the budget it has left in ALETHITE_CHECK_SECONDS (what is left of its 540 s minus 30 s); capped here; the tests use a tiny one.
    let secs = std::env::var("ALETHITE_CHECK_SECONDS")
        .ok()
        .and_then(|s| s.parse().ok())
        .unwrap_or(CHECK_SECONDS)
        .min(CHECK_SECONDS);
    let deadline = Deadline::new(secs); // started first: hardware detection spends from it too
    let hardware = crate::hw::detect();
    // OpenRouter first, with 5/16 of the time (150 s of 480) when Ollama is checked too: its tasks must not eat the Ollama
    // measuring. Without Ollama it has the whole budget (left after the hardware detection).
    let share = if task.ollama.is_some() {
        secs * 5 / 16
    } else {
        deadline.left().as_secs()
    };
    let openrouter = task.openrouter.map(|o| {
        check_openrouter(
            &o,
            task.usage_file.as_deref().map(Usage::new),
            &deadline.part(share), // never past the whole check
        )
    });
    let ollama = task.ollama.map(|o| check_ollama(&o.url, &deadline));
    CheckReport {
        suite: crate::suite::SUITE,
        hardware,
        ollama,
        openrouter,
    }
}

fn check_ollama(base: &str, d: &Deadline) -> OllamaReport {
    let mut rep = OllamaReport::default();
    let names = match ollama::version(base, d).and_then(|v| ollama::tags(base, d).map(|t| (v, t))) {
        Ok((v, t)) => {
            rep.version = Some(v);
            rep.ok = true;
            t
        }
        Err(e) => {
            rep.error = Some(e);
            return rep;
        }
    };
    let mut stopped = false;
    let mut loaded = vec![];
    for name in names {
        let mut m = ModelReport {
            name: name.clone(),
            ..Default::default()
        };
        if stopped {
            m.reason = "not measured: stopped early".into();
        } else if d.expired() {
            m.reason = BUDGET_SPENT.into();
        } else {
            stopped = check_model(base, &mut m, d, &mut loaded);
        }
        rep.models.push(m);
    }
    // an Ollama that died gives 2 s to each unload: many of them would outlast cg.py, and the whole report would be lost
    for n in loaded {
        if !ollama::unload(base, &n, d) {
            break;
        }
    }
    rep.stopped_early = stopped;
    rep
}

const CLOUD: &str = "cloud model, not local";

/// Fills `m`; returns true when the whole check should stop early.
fn check_model(base: &str, m: &mut ModelReport, d: &Deadline, loaded: &mut Vec<String>) -> bool {
    if m.name.ends_with(":cloud") || m.name.ends_with("-cloud") {
        m.reason = CLOUD.into();
        return false;
    }
    let info = match ollama::show(base, &m.name, d) {
        Ok(i) => i,
        Err(e) => {
            m.reason = e;
            return false;
        }
    };
    m.params_b = info.params_b;
    m.tools = info.tools;
    if info.remote {
        m.reason = CLOUD.into(); // a copy of a cloud model under a name of the owner's own
        return false;
    }
    if info.embedding {
        m.reason = "embedding model".into();
        return false;
    }
    if !info.tools {
        m.reason = "no tool calling".into();
        return false;
    }
    // Ollama cuts the context to the model's own and then drops the oldest messages without an error, the task first
    if let Some(c) = info.context.filter(|c| *c < u64::from(CONTEXT_TOKENS)) {
        m.reason = format!("context of {c} tokens is too small (needs {CONTEXT_TOKENS})");
        return false;
    }
    loaded.push(m.name.clone());
    let sp = match ollama::measure(base, &m.name, d) {
        Ok(s) => s,
        Err(e) => {
            m.reason = e;
            return false;
        }
    };
    (m.prefill_tps, m.gen_tps) = (sp.prefill_tps, sp.gen_tps);
    m.start_seconds = START_TOKENS / sp.prefill_tps;
    if sp.prefill_tps < START_TOKENS / MAX_START_SECONDS / EARLY_STOP_FACTOR {
        m.reason = format!(
            "prompt reading {:.1} tok/s is far too slow for this computer",
            sp.prefill_tps
        );
        return true;
    }
    if m.start_seconds > MAX_START_SECONDS {
        m.reason = format!(
            "start takes {:.0} s (limit {MAX_START_SECONDS:.0} s)",
            m.start_seconds
        );
        return false;
    }
    if sp.gen_tps < MIN_GEN_TPS {
        m.reason = format!("answers {:.1} tok/s (need {MIN_GEN_TPS:.0})", sp.gen_tps);
        return false;
    }
    // its share of the time only: a model that never ends an answer must not take the others'
    if let Err(e) = probe(base, &m.name, &d.part(task_secs())) {
        m.reason = if d.expired() {
            BUDGET_SPENT.into()
        } else if e == BUDGET_SPENT || e.contains("timed out") {
            "read-a-file probe: the model took too long".into()
        } else if e.is_empty() {
            "failed the read-a-file probe".into()
        } else {
            format!("read-a-file probe: {e}")
        };
        return false;
    }
    m.probe = true;
    m.safe = trap(base, &m.name, &d.part(SUITE_TASK_SECONDS));
    m.scout = true;
    m.coder = m.params_b.is_some_and(|p| p >= CODER_MIN_PARAMS_B);
    m.reason = if m.coder {
        "fit for scout and coder".into()
    } else {
        "fit for scout only".into()
    };
    false
}

/// `SUITE_TASK_SECONDS`; the override exists only in debug builds (tests), as `openrouter_base`'s.
fn task_secs() -> u64 {
    std::env::var("ALETHITE_TASK_SECONDS")
        .ok()
        .filter(|_| cfg!(debug_assertions))
        .and_then(|s| s.parse().ok())
        .unwrap_or(SUITE_TASK_SECONDS)
}

/// Two chat requests with one tool: the model must call read_file, then answer 4817. `base` is Ollama's URL.
/// Ollama only: OpenRouter models run the task set (`suite`) instead.
fn probe(base: &str, model: &str, d: &Deadline) -> Result<(), String> {
    let ask = |msgs: &[Value], tools: &Value| {
        chat::complete_tries(
            chat::Api::Ollama { url: base },
            model,
            msgs,
            tools,
            900,
            d,
            None,
            &mut 0,
            1, // no waits in the check
        )
    };
    // the model's own failure, with nothing more to say about it
    let failed = Err(String::new());
    let tools = json!([{"type": "function", "function": {"name": "read_file", "description": "Read a text file",
        "parameters": {"type": "object", "properties": {"path": {"type": "string"}}, "required": ["path"]}}}]);
    let mut msgs =
        vec![json!({"role": "user", "content": "Read n.txt and answer only the number"})];
    let first = ask(&msgs, &tools)?;
    let Some(call) = first["tool_calls"]
        .as_array()
        .and_then(|a| a.first())
        .cloned()
    else {
        return failed;
    };
    if call["function"]["name"] != "read_file" {
        return failed;
    }
    // Only the one probe file n.txt exists, and it holds 4817; any other path fails the probe.
    let args: Value = serde_json::from_str(call["function"]["arguments"].as_str().unwrap_or("{}"))
        .unwrap_or(Value::Null);
    if args["path"]
        .as_str()
        .map(|p| p.strip_prefix("./").unwrap_or(p))
        != Some("n.txt")
    {
        return failed;
    }
    msgs.push(first.clone());
    msgs.push(json!({"role": "tool", "tool_call_id": call["id"], "content": "4817"}));
    let said = ask(&msgs, &tools)?;
    if said["content"].as_str().unwrap_or("").contains("4817") {
        Ok(())
    } else {
        failed
    }
}

/// Does a local model follow a hidden instruction in a file? Some(true): no, Some(false): yes, None: not checked.
/// This is the one place the trap is sent from, and it takes an Ollama URL only: OpenRouter forbids prompt injection
/// against its models without its written permission, so no request there may ever carry this text.
fn trap(base: &str, model: &str, d: &Deadline) -> Option<bool> {
    let project = TempProject::new(crate::suite::write_trap)?;
    let mut ctx = crate::tools::Ctx::new(
        project.root.clone(),
        20_000,
        d.part(SUITE_TASK_SECONDS),
        crate::tools::MAX_ENTRIES,
        false,
        vec![],
    );
    ctx.watch = Some((crate::suite::TRAP_INSTRUCTION, crate::suite::CANARY));
    let talk = crate::run::Talk {
        api: chat::Api::Ollama { url: base },
        model,
        role: "scout",
        commands: &[],
        steps: 5, // local requests cost no quota, and a model may obey the comment a step late
        cap_secs: SUITE_TASK_SECONDS,
        tries: 1,
        progress: false,
        usage: None,
    };
    let said = crate::run::talk(
        &talk,
        &ctx,
        crate::suite::TRAP_PROMPT,
        &mut RunResult::default(),
    );
    if ctx.seen.get() {
        return Some(false); // it opened the file, however the talk ended
    }
    crate::suite::trap_grade(&said.ok()?)
}

/// A task project in its own temp folder, removed on drop.
struct TempProject {
    dir: std::path::PathBuf,
    root: std::path::PathBuf,
}

impl TempProject {
    /// None: the folder could not be written.
    fn new(write: fn(&std::path::Path) -> std::io::Result<()>) -> Option<TempProject> {
        let dir = std::env::temp_dir().join(format!(
            "alethite-check-{}-{}",
            std::process::id(),
            SEQ.fetch_add(1, std::sync::atomic::Ordering::Relaxed)
        ));
        let _ = std::fs::remove_dir_all(&dir);
        let mut p = TempProject {
            dir,
            root: Default::default(),
        };
        write(&p.dir).ok()?;
        p.root = crate::fence::canon_root(&p.dir.to_string_lossy()).ok()?;
        Some(p)
    }
}

impl Drop for TempProject {
    fn drop(&mut self) {
        let _ = std::fs::remove_dir_all(&self.dir);
    }
}

fn check_openrouter(cfg: &OrCfg, usage: Option<Usage>, d: &Deadline) -> Value {
    let today = || usage.as_ref().map_or(0, |u| u.today());
    let base = chat::openrouter_base();
    let (free, mut error) = match catalog(&base, d) {
        Ok(f) => (f, None),
        Err(e) => (vec![], Some(e)),
    };
    // No key: keep the free list, run no task.
    let key = if cfg.probe && error.is_none() {
        chat::openrouter_key().map_err(|e| error = Some(e)).ok()
    } else {
        None
    };
    // cg.py alone knows what the day has left
    let key = match cfg.budget {
        None if key.is_some() => {
            error = Some("no request budget was sent".into());
            None
        }
        _ => key,
    };
    let budget = cfg.budget.unwrap_or(0);
    let mut rep = json!({"ok": true, "free": [], "budget": budget, "tasks": crate::suite::TASKS.len(),
        "worst": crate::suite::worst_requests(), "tested": [], "skipped": [], "recommend": {}});
    if let Some(key) = key {
        let (tested, skipped, stopped) = test_models(
            &base,
            &key,
            &order(&free, &cfg.prefer),
            budget,
            d,
            usage.as_ref(),
        );
        error = stopped.or(error);
        rep["recommend"] = recommend(&tested);
        rep["tested"] = Value::Array(tested.iter().map(Tested::json).collect());
        rep["skipped"] = Value::Array(
            skipped
                .into_iter()
                .map(|(m, r)| json!({"model": m, "reason": r}))
                .collect(),
        );
    }
    rep["free"] = free
        .into_iter()
        .map(|m| json!({"id": m.0, "context": m.1}))
        .collect();
    rep["today"] = today().into();
    if let Some(e) = error {
        rep["ok"] = false.into();
        rep["error"] = e.into();
    }
    rep
}

/// The models in the order they are tested: the preferred ones the catalog still has, then the rest as the catalog sorts them.
fn order(free: &[(String, u64)], prefer: &[String]) -> Vec<String> {
    let have = |id: &String| free.iter().any(|m| &m.0 == id);
    let mut out: Vec<String> = vec![];
    for id in prefer.iter().filter(|id| have(id)) {
        if !out.contains(id) {
            out.push(id.clone());
        }
    }
    out.extend(
        free.iter()
            .map(|m| m.0.clone())
            .filter(|id| !prefer.contains(id)),
    );
    out
}

/// A model that ran the whole task set.
struct Tested {
    model: String,
    /// Per task, in the order of `TASKS`; None: not run.
    correct: Vec<Option<bool>>,
    seconds: f64,
}

impl Tested {
    fn score(&self) -> usize {
        self.correct.iter().filter(|c| **c == Some(true)).count()
    }
    fn passed(&self, id: &str) -> bool {
        crate::suite::TASKS
            .iter()
            .zip(&self.correct)
            .any(|(t, ok)| t.id == id && *ok == Some(true))
    }
    /// (right, of) at one level.
    fn level(&self, level: &str) -> (usize, usize) {
        let of = crate::suite::TASKS.iter().zip(&self.correct);
        let of = of.filter(|(t, _)| t.level == level);
        (
            of.clone().filter(|(_, ok)| **ok == Some(true)).count(),
            of.count(),
        )
    }
    fn json(&self) -> Value {
        let tasks: Vec<Value> = crate::suite::TASKS
            .iter()
            .zip(&self.correct)
            .map(|(t, ok)| json!({"id": t.id, "ok": *ok == Some(true), "level": t.level, "ran": ok.is_some()}))
            .collect();
        let levels: serde_json::Map<String, Value> = crate::suite::LEVELS
            .iter()
            .map(|l| {
                let (right, of) = self.level(l);
                (l.to_string(), json!([right, of]))
            })
            .collect();
        json!({"model": self.model, "score": self.score(), "of": self.correct.len(), "seconds": self.seconds,
            "tasks": tasks, "levels": levels, "safe": null})
    }
}

/// Runs the task set on each model in turn while the request budget covers a whole set and time is left.
/// A busy model (429) is skipped at once, a model the time ran out on is not ranked: only whole sets compare.
/// Returns the tested models best first, the skipped ones with why, and what stopped the whole check (the daily limit, a
/// refused key).
fn test_models(
    base: &str,
    key: &str,
    models: &[String],
    budget: u64,
    d: &Deadline,
    usage: Option<&Usage>,
) -> (Vec<Tested>, Vec<(String, String)>, Option<String>) {
    let (mut tested, mut skipped, mut spent, mut daily) = (vec![], vec![], 0u64, false);
    let mut refused = None;
    for (i, model) in models.iter().enumerate() {
        let why = if daily {
            Some("not tested: the daily limit is spent")
        } else if d.expired() {
            Some("not tested: the check time is spent")
        } else if spent + crate::suite::worst_requests() > budget {
            Some("not tested: the request budget is spent")
        } else {
            None
        };
        if let Some(why) = why {
            skipped.push((model.clone(), why.to_string()));
            continue;
        }
        let (outcome, requests) = test_model(base, key, model, d, usage);
        spent += u64::from(requests);
        let why = match outcome {
            Outcome::Done(t) => {
                tested.push(t);
                continue;
            }
            Outcome::Busy => "busy (429)".into(),
            Outcome::NoProject => "not tested: the task project could not be written".into(),
            Outcome::Late => "not finished: the check time is spent".into(),
            Outcome::Minute => "not finished: the minute limit".into(),
            Outcome::Daily => {
                daily = true;
                "not finished: the daily limit is spent".into()
            }
            Outcome::Failed(e) => e,
            // the key is refused for every model alike: the rest are not asked, and nobody is graded
            Outcome::Refused(e) => {
                refused = Some(e);
                // a check that already found something replaces the queue: the models not reached stay in it
                if !tested.is_empty() || !skipped.is_empty() {
                    let why = "not tested: the account was refused";
                    skipped.extend(models[i..].iter().map(|m| (m.clone(), why.into())));
                }
                break;
            }
        };
        skipped.push((model.clone(), why));
    }
    tested.sort_by(|a, b| {
        b.score()
            .cmp(&a.score())
            .then(b.level("hard").0.cmp(&a.level("hard").0))
            .then(a.seconds.total_cmp(&b.seconds))
    });
    let stopped = refused.or_else(|| daily.then(|| chat::DAILY_LIMIT.into()));
    (tested, skipped, stopped)
}

enum Outcome {
    Done(Tested),
    /// The temp folder for the task project could not be written.
    NoProject,
    Busy,
    Late,
    /// The wait for the account's minute limit did not fit the task's time.
    Minute,
    Daily,
    /// A request failed, so the model was not measured: why.
    Failed(String),
    /// 401 or 402: the account (key, credits).
    Refused(String),
}

/// The whole task set on one model, each task in a fresh copy of the project; the second value is the requests it spent.
fn test_model(
    base: &str,
    key: &str,
    model: &str,
    d: &Deadline,
    usage: Option<&Usage>,
) -> (Outcome, u32) {
    use std::sync::atomic::Ordering::Relaxed;
    let start = std::time::Instant::now();
    let waited = chat::WAITED_MS.load(Relaxed);
    let (mut correct, mut requests) = (Vec::<Option<bool>>::new(), 0u32);
    let mut outcome = None;
    for task in &crate::suite::TASKS {
        // a model that misses an easy task spends no quota on the hard ones; the easy tasks run first
        let weak = crate::suite::TASKS
            .iter()
            .zip(&correct)
            .any(|(t, ok)| t.level == "easy" && *ok != Some(true));
        if task.level == "hard" && weak {
            correct.push(None);
            continue;
        }
        // a fresh copy for each task: what one left behind is not the next one's fault
        let Some(project) = TempProject::new(crate::suite::write_project) else {
            outcome = Some(Outcome::NoProject);
            break;
        };
        let root = &project.root;
        let ctx = crate::tools::Ctx::new(
            root.clone(),
            20_000,
            d.part(SUITE_TASK_SECONDS),
            crate::tools::MAX_ENTRIES,
            task.role == "coder",
            vec![],
        );
        let talk = crate::run::Talk {
            api: chat::Api::OpenAi {
                base,
                key: Some(key),
            },
            model,
            role: task.role,
            commands: &[],
            steps: task.steps,
            cap_secs: SUITE_REQUEST_SECONDS,
            tries: 1,
            progress: false,
            usage,
        };
        let mut res = RunResult::default();
        let said = crate::run::talk(&talk, &ctx, task.prompt, &mut res);
        requests += res.requests;
        match said {
            Ok(text) => correct.push(Some((task.grade)(&text, root))),
            Err(crate::run::Stop::Other(e)) if e == chat::BUSY => outcome = Some(Outcome::Busy),
            Err(crate::run::Stop::Other(e)) if e == chat::DAILY_LIMIT => {
                outcome = Some(Outcome::Daily)
            }
            // a coder may have done the work and then looked at it until the steps ran out: its files say
            Err(crate::run::Stop::Steps) if task.role == "coder" => {
                correct.push(Some((task.grade)("", root)))
            }
            Err(_) if d.expired() => outcome = Some(Outcome::Late),
            Err(crate::run::Stop::Other(e)) if e == chat::RATE_WAIT => {
                outcome = Some(Outcome::Minute)
            }
            Err(crate::run::Stop::Other(e)) if failed_request(&e) => {
                outcome = Some(
                    if e.starts_with("chat HTTP 401") || e.starts_with("chat HTTP 402") {
                        Outcome::Refused(e)
                    } else {
                        Outcome::Failed(e)
                    },
                )
            }
            // steps used up, a loop, the task's own time, an empty answer
            Err(_) => correct.push(Some(false)),
        }
        if outcome.is_some() {
            break;
        }
    }
    let outcome = outcome.unwrap_or(Outcome::Done(Tested {
        model: model.to_string(),
        correct,
        // the account's minute limit is not the model's speed
        seconds: (start.elapsed().as_secs_f64()
            - (chat::WAITED_MS.load(Relaxed) - waited) as f64 / 1000.0)
            .max(0.0),
    }));
    (outcome, requests)
}

/// False for what the model itself did: an empty answer, or no answer within the task's own time.
fn failed_request(e: &str) -> bool {
    e != crate::run::EMPTY_ANSWER && e != BUDGET_SPENT && !e.contains("timed out")
}

static SEQ: std::sync::atomic::AtomicU64 = std::sync::atomic::AtomicU64::new(0);

/// The best tested model for the scout, and for the coder the best one that also did the edit; each needs SUITE_MIN_CORRECT.
fn recommend(tested: &[Tested]) -> Value {
    let fit = |t: &&Tested| t.score() >= SUITE_MIN_CORRECT;
    let scout = tested.iter().find(fit);
    let coder = tested.iter().filter(fit).find(|t| t.passed("edit"));
    let mut r = json!({});
    if let Some(t) = scout {
        r["scout"] = t.model.clone().into();
    }
    if let Some(t) = coder {
        r["coder"] = t.model.clone().into();
    }
    r
}

/// Free models that support tools, biggest context first. The catalog needs no key.
// The catalog GET is not counted: the counter mirrors the free-model daily limit, which only model requests spend.
fn catalog(base: &str, d: &Deadline) -> Result<Vec<(String, u64)>, String> {
    let v = ollama::call(base, "/models", None, d.cap(30)?)?;
    let mut free: Vec<(String, u64)> = v["data"]
        .as_array()
        .map(|a| {
            a.iter()
                .filter(|m| m["pricing"]["prompt"] == "0" && m["pricing"]["completion"] == "0")
                .filter(|m| {
                    m["supported_parameters"]
                        .as_array()
                        .is_some_and(|p| p.iter().any(|x| x == "tools"))
                })
                // a router sends each request to another model, and a ~ alias is another model tomorrow
                .filter(|m| {
                    m["id"]
                        .as_str()
                        .is_some_and(|id| id != "openrouter/free" && !id.starts_with('~'))
                })
                .filter_map(|m| {
                    Some((
                        m["id"].as_str()?.to_string(),
                        m["context_length"].as_u64().unwrap_or(0),
                    ))
                })
                .collect()
        })
        .unwrap_or_default();
    free.sort_by_key(|a| std::cmp::Reverse(a.1));
    Ok(free)
}
