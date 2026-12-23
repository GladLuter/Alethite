mod common;
// The runs here go to Ollama, which is asked on its own /api/chat.
use common::{
    engine, junction, ollama_call as call, ollama_say as say, task, tmp, tool_results, Mock,
};
use serde_json::{json, Value};
use std::path::Path;

const CHAT: &str = "/api/chat";

/// Run read_file on each path; every answer must be a refusal that leaks nothing.
fn refused(root: &Path, paths: &[&str]) {
    let m = Mock::start();
    let mut v: Vec<Value> = paths
        .iter()
        .map(|p| call("read_file", json!({"path": p})))
        .collect();
    v.push(say("end"));
    m.seq(CHAT, v);
    run(&m, root, 30, 60);
    let res = tool_results(&m);
    assert_eq!(res.len(), paths.len());
    for (p, r) in paths.iter().zip(res) {
        assert!(
            r.starts_with("refused") && !r.contains("TOPSECRET") && !r.contains("OUTSIDE"),
            "{p}: {r}"
        );
    }
}

/// stdout lines as JSON
fn run(m: &Mock, root: &Path, steps: u64, seconds: u64) -> Vec<Value> {
    run_kind(m, root, steps, seconds, "ollama")
}

fn run_kind(m: &Mock, root: &Path, steps: u64, seconds: u64, kind: &str) -> Vec<Value> {
    let task = task("scout", kind, &m.url, root, &[], steps, seconds);
    let out = engine("run", task.to_string(), &[], None);
    String::from_utf8_lossy(&out.stdout)
        .lines()
        .map(|l| serde_json::from_str(l).unwrap_or_else(|_| panic!("bad line {l}")))
        .collect()
}

#[test]
fn scout_reads_and_answers() {
    let root = tmp("read");
    std::fs::write(root.join("a.txt"), "hello").unwrap();
    let m = Mock::start();
    m.seq(
        CHAT,
        vec![call("read_file", json!({"path": "a.txt"})), say("done 42")],
    );
    let l = run(&m, &root, 30, 60);
    assert_eq!(l.len(), 3);
    assert_eq!(l[0], json!({"progress": {"step": 1, "of": 30}}));
    assert_eq!(l[1], json!({"progress": {"step": 2, "of": 30}}));
    let r = &l[2];
    assert_eq!(
        (
            r["ok"].clone(),
            r["text"].clone(),
            r["steps"].clone(),
            r["requests"].clone()
        ),
        (json!(true), json!("done 42"), json!(2), json!(2))
    );
    assert!(tool_results(&m)[0].contains("hello"));
}

#[test]
fn ollama_is_asked_with_the_checked_context_and_named_tool_results() {
    let root = tmp("ctx");
    std::fs::write(root.join("a.txt"), "hello").unwrap();
    let m = Mock::start();
    m.seq(
        CHAT,
        vec![call("read_file", json!({"path": "a.txt"})), say("done")],
    );
    let r = run(&m, &root, 30, 60).pop().unwrap();
    assert_eq!(r["ok"], true, "{r}");
    let reqs = m.requests();
    assert!(reqs.iter().all(|q| q.body["options"]["num_ctx"] == 32768));
    let msgs = reqs[1].body["messages"].as_array().unwrap().clone();
    // Ollama's own form: arguments as an object, the result named by its tool
    assert_eq!(
        msgs[2]["tool_calls"][0]["function"]["arguments"],
        json!({"path": "a.txt"})
    );
    assert_eq!(msgs[3]["tool_name"], "read_file");
}

#[test]
fn error_answer_body_is_part_of_the_error() {
    let root = tmp("errbody");
    let m = Mock::start();
    m.route_fn(CHAT, |_| {
        (400, r#"{"error": "m does not support tools"}"#.into())
    });
    let r = run(&m, &root, 30, 60).pop().unwrap();
    assert_eq!(
        r["error"], r#"chat HTTP 400: {"error": "m does not support tools"}"#,
        "{r}"
    );
}

#[test]
fn escape_by_dotdot_junction_and_absolute_is_refused() {
    let base = tmp("esc");
    let root = base.join("root");
    std::fs::create_dir_all(&root).unwrap();
    std::fs::write(base.join("x"), "OUTSIDE").unwrap();
    let outer = base.join("outer");
    std::fs::create_dir_all(&outer).unwrap();
    std::fs::write(outer.join("s.txt"), "OUTSIDE").unwrap();
    let mut paths = vec!["../x".to_string(), "C:\\Windows\\win.ini".to_string()];
    if junction(&root.join("inner"), &outer) {
        paths.push("inner/s.txt".into());
        // verbatim prefix with a forward slash: Windows would not resolve `inner` there
        paths.push(format!(
            r"\\?\{}/inner/s.txt",
            root.canonicalize()
                .unwrap()
                .to_string_lossy()
                .trim_start_matches(r"\\?\")
        ));
    } else {
        eprintln!("skip junction: mklink /J failed");
    }
    refused(&root, &paths.iter().map(String::as_str).collect::<Vec<_>>());
}

#[test]
fn secret_files_are_refused() {
    let root = tmp("sec");
    std::fs::create_dir_all(root.join("sub")).unwrap();
    std::fs::create_dir_all(root.join(".git")).unwrap();
    std::fs::write(root.join(".env"), "TOPSECRET").unwrap();
    std::fs::write(root.join("sub/ID_RSA"), "TOPSECRET").unwrap();
    std::fs::write(root.join(".git/config"), "TOPSECRET").unwrap();
    std::fs::write(root.join("ok.txt"), "TOPSECRET fine").unwrap();
    let m = Mock::start();
    m.seq(
        CHAT,
        vec![
            call("read_file", json!({"path": ".env"})),
            call("read_file", json!({"path": "sub/ID_RSA"})),
            call("read_file", json!({"path": ".git/config"})),
            call("list_files", json!({"pattern": "**/*"})),
            call("grep", json!({"pattern": "TOPSECRET"})),
            say("end"),
        ],
    );
    run(&m, &root, 30, 60);
    let res = tool_results(&m);
    assert_eq!(res.len(), 5);
    for r in &res[..3] {
        assert!(r.starts_with("refused") && !r.contains("TOPSECRET"), "{r}");
    }
    assert!(
        res[3].contains("ok.txt")
            && !res[3].contains(".env")
            && !res[3].contains("ID_RSA")
            && !res[3].contains("config"),
        "{}",
        res[3]
    );
    assert!(
        res[4].contains("ok.txt:1:")
            && !res[4].contains(".env")
            && !res[4].contains("ID_RSA")
            && !res[4].contains("config"),
        "{}",
        res[4]
    );
}

#[test]
fn steps_limit_stops() {
    let root = tmp("steps");
    std::fs::write(root.join("a.txt"), "x").unwrap();
    let m = Mock::start();
    m.route(CHAT, call("read_file", json!({"path": "a.txt"})));
    let l = run(&m, &root, 3, 60);
    let r = l.last().unwrap();
    assert_eq!(r["ok"], false);
    assert!(r["error"].as_str().unwrap().contains("step limit"));
    assert_eq!(r["steps"], 3);
}

#[test]
fn the_same_call_three_times_in_a_row_ends_the_run() {
    let root = tmp("loop");
    std::fs::write(root.join("a.txt"), "x").unwrap();
    let read = || call("read_file", json!({"path": "a.txt"}));
    let m = Mock::start();
    m.route(CHAT, read());
    let l = run(&m, &root, 30, 60);
    let r = l.last().unwrap();
    assert_eq!((&r["ok"], &r["steps"]), (&json!(false), &json!(3)), "{r}");
    let why = r["error"].as_str().unwrap();
    assert!(why.contains("loop") && why.contains("read_file"), "{why}");
    // two pass, and so does a third after another call
    let m = Mock::start();
    let other = call("list_files", json!({"pattern": "*"}));
    m.seq(
        CHAT,
        vec![read(), read(), other, read(), read(), say("done")],
    );
    let r = run(&m, &root, 30, 60).pop().unwrap();
    assert_eq!(r["text"], "done", "{r}");
}

#[test]
fn time_limit_stops() {
    let root = tmp("time");
    let m = Mock::start();
    m.route_fn(CHAT, |_| {
        std::thread::sleep(std::time::Duration::from_millis(1500));
        (200, call("list_files", json!({"pattern": "*"})).to_string())
    });
    let l = run(&m, &root, 30, 1);
    let r = l.last().unwrap();
    assert_eq!(r["ok"], false);
    assert!(r["error"].as_str().unwrap().contains("time limit"), "{r}");
}

#[test]
fn big_result_is_cut() {
    let root = tmp("big");
    std::fs::write(root.join("big.txt"), "a".repeat(50_000)).unwrap();
    let m = Mock::start();
    m.seq(
        CHAT,
        vec![
            call("read_file", json!({"path": "big.txt", "limit": 100000})),
            say("end"),
        ],
    );
    run(&m, &root, 30, 60);
    let r = &tool_results(&m)[0];
    assert!(
        r.chars().count() <= 20000 + 100 && r.contains("truncated"),
        "{}",
        r.len()
    );
}

#[test]
fn many_results_of_one_step_share_the_history_budget() {
    let root = tmp("many");
    let calls: Vec<Value> = (0..6)
        .map(|i| {
            std::fs::write(root.join(format!("{i}.txt")), "a".repeat(50_000)).unwrap();
            json!({"function": {"name": "read_file", "arguments": {"path": format!("{i}.txt")}}})
        })
        .collect();
    let m = Mock::start();
    m.seq(
        CHAT,
        vec![
            json!({"model": "m", "done": true, "message": {"role": "assistant", "content": "", "tool_calls": calls}}),
            say("end"),
        ],
    );
    run(&m, &root, 30, 60);
    let r = tool_results(&m);
    assert_eq!(r.len(), 6);
    // HISTORY_CHARS 56 000 / 2 / 6 calls
    for x in &r {
        assert!(
            x.chars().count() <= 4666 + 100 && x.contains("truncated"),
            "{}",
            x.len()
        );
    }
}

#[test]
fn scout_has_no_write_tools() {
    let root = tmp("tools");
    let m = Mock::start();
    m.route(CHAT, say("hi"));
    run(&m, &root, 30, 60);
    let t = m.requests()[0].body["tools"].to_string();
    for n in ["write_file", "edit_file", "run_command"] {
        assert!(!t.contains(n));
    }
    assert!(t.contains("read_file") && t.contains("list_files") && t.contains("grep"));
}

#[test]
fn unc_and_device_paths_are_refused() {
    let root = tmp("unc");
    refused(
        &root,
        &[
            r"\\localhost\C$\x",
            r"\\?\UNC\localhost\C$\x",
            r"\\.\pipe\x",
        ],
    );
}

#[test]
fn short_names_and_streams_are_refused() {
    let root = tmp("short");
    std::fs::create_dir_all(root.join(".git")).unwrap();
    std::fs::write(root.join(".env"), "TOPSECRET").unwrap();
    std::fs::write(root.join(".git/config"), "TOPSECRET").unwrap();
    std::fs::write(root.join("x.pem"), "TOPSECRET").unwrap();
    refused(&root, &["x.pem::$DATA", "x.pem.", "x.pem "]);
    if std::fs::read(root.join("ENV~1")).is_ok()
        && std::fs::read(root.join("GIT~1\\config")).is_ok()
    {
        refused(&root, &["ENV~1", "GIT~1\\config"]);
    } else {
        eprintln!("skip 8.3 names: short names are off on this volume");
    }
}

#[test]
fn missing_file_through_junction_is_refused() {
    let base = tmp("jmiss");
    let (root, outer) = (base.join("root"), base.join("outer"));
    std::fs::create_dir_all(&root).unwrap();
    std::fs::create_dir_all(&outer).unwrap();
    if !junction(&root.join("inner"), &outer) {
        return eprintln!("skip junction: mklink /J failed");
    }
    refused(&root, &["inner/new.txt", "inner/nodir/new.txt"]);
}

#[test]
fn absolute_path_under_secret_looking_root_is_allowed() {
    let base = tmp("abs");
    let root = base.join("secrets");
    std::fs::create_dir_all(&root).unwrap();
    std::fs::write(root.join("a.txt"), "FINE").unwrap();
    let canon = root.canonicalize().unwrap();
    let m = Mock::start();
    m.seq(
        CHAT,
        vec![
            call("read_file", json!({"path": canon.join("a.txt")})),
            say("end"),
        ],
    );
    run(&m, &root, 30, 60);
    assert!(tool_results(&m)[0].contains("FINE"));
}

#[test]
fn big_file_read_is_cut_by_the_line_limit() {
    let root = tmp("bigread");
    std::fs::write(root.join("big.txt"), "line\n".repeat(4_000_000)).unwrap(); // 20 MB
    let m = Mock::start();
    m.seq(
        CHAT,
        vec![
            call(
                "read_file",
                json!({"path": "big.txt", "offset": 3, "limit": 2}),
            ),
            say("end"),
        ],
    );
    run(&m, &root, 30, 60);
    assert_eq!(tool_results(&m)[0], "line\nline");
}

#[test]
fn grep_skips_big_files_and_glob_matches_any_depth() {
    let root = tmp("grep");
    std::fs::create_dir_all(root.join("sub")).unwrap();
    std::fs::write(root.join("a.rs"), "NEEDLE\n").unwrap();
    std::fs::write(root.join("sub/b.rs"), "NEEDLE\n").unwrap();
    std::fs::write(root.join("c.txt"), "NEEDLE\n").unwrap();
    std::fs::write(
        root.join("big.rs"),
        format!("NEEDLE\n{}", "x".repeat(1_100_000)),
    )
    .unwrap();
    let m = Mock::start();
    m.seq(
        CHAT,
        vec![
            call("grep", json!({"pattern": "NEEDLE", "glob": "*.rs"})),
            say("end"),
        ],
    );
    run(&m, &root, 30, 60);
    let r = &tool_results(&m)[0];
    assert!(
        r.contains("a.rs:1:")
            && r.contains("sub/b.rs:1:")
            && !r.contains("c.txt")
            && !r.contains("big.rs:")
            && r.starts_with("[not searched, over 1 MB (1): big.rs]"),
        "{r}"
    );
}

#[test]
fn unknown_backend_kind_is_refused() {
    let root = tmp("kind");
    let m = Mock::start();
    m.route(CHAT, say("hi"));
    let r = run_kind(&m, &root, 30, 60, "weird").pop().unwrap();
    assert_eq!(r["ok"], false);
    assert!(
        r["error"]
            .as_str()
            .unwrap()
            .contains("unknown backend kind"),
        "{r}"
    );
    assert_eq!(m.count(CHAT), 0);
}

#[test]
fn last_step_asks_once_and_hits_the_step_limit() {
    let root = tmp("last");
    std::fs::write(root.join("a.txt"), "x").unwrap();
    let m = Mock::start();
    m.route(CHAT, call("read_file", json!({"path": "a.txt"})));
    let r = run(&m, &root, 1, 60).pop().unwrap();
    assert!(r["error"].as_str().unwrap().contains("step limit"), "{r}");
    assert_eq!(m.count(CHAT), 1);
}

#[test]
fn redirect_is_an_error_and_not_followed() {
    let root = tmp("redir");
    let target = Mock::start();
    target.route(CHAT, say("stolen"));
    target.route("/api/elsewhere", say("stolen"));
    let m = Mock::start();
    let to = format!("{}/api/elsewhere", target.url);
    m.route_fn(CHAT, move |_| (302, to.clone()));
    let r = run(&m, &root, 30, 60).pop().unwrap();
    assert_eq!(r["ok"], false);
    assert!(r["error"].as_str().unwrap().contains("302"), "{r}");
    assert!(target.requests().is_empty());
}

#[test]
fn huge_seconds_value_is_clamped_not_a_panic() {
    let root = tmp("huge");
    let m = Mock::start();
    m.route(CHAT, say("hi"));
    let r = run(&m, &root, 30, u64::MAX).pop().unwrap();
    assert_eq!(r["ok"], true, "{r}");
}

#[test]
fn more_secret_names_are_refused() {
    let root = tmp("names");
    let names = [
        ".npmrc",
        "id_ecdsa",
        "id_dsa",
        ".git-credentials",
        ".netrc",
        ".pypirc",
    ];
    for n in names {
        std::fs::write(root.join(n), "TOPSECRET").unwrap();
    }
    refused(&root, &names);
}

#[test]
fn at_most_16_tool_calls_run_per_step_and_every_call_gets_an_answer() {
    let root = tmp("many");
    let m = Mock::start();
    // each its own, or the run ends as a loop
    let calls: Vec<Value> = (0..20)
        .map(|i| {
            call("list_files", json!({"pattern": format!("*{i}*")}))["message"]["tool_calls"][0]
                .clone()
        })
        .collect();
    let many = json!({"message": {"role": "assistant", "content": "", "tool_calls": calls}});
    m.seq(CHAT, vec![many, say("end")]);
    run(&m, &root, 30, 60);
    // OpenAI-compatible APIs refuse a request where a tool call has no tool message.
    let r = tool_results(&m);
    assert_eq!(r.len(), 20);
    assert!(r[..16].iter().all(|x| !x.starts_with("refused")), "{r:?}");
    assert!(
        r[16..]
            .iter()
            .all(|x| x.starts_with("refused: more than 16 tool calls")),
        "{r:?}"
    );
}

#[test]
fn closed_stdout_stops_the_engine_at_once() {
    let root = tmp("pipe");
    let m = Mock::start();
    m.route(CHAT, call("list_files", json!({"pattern": "*"})));
    let task = task("scout", "ollama", &m.url, &root, &[], 30, 60);
    let mut c = std::process::Command::new(env!("CARGO_BIN_EXE_alethite-engine"))
        .arg("run")
        .stdin(std::process::Stdio::piped())
        .stdout(std::process::Stdio::piped())
        .spawn()
        .unwrap();
    drop(c.stdout.take()); // the reader is gone before the first progress line
    std::io::Write::write_all(&mut c.stdin.take().unwrap(), task.to_string().as_bytes()).unwrap();
    let st = c.wait().unwrap();
    assert!(!st.success(), "{st:?}");
    assert_eq!(m.count(CHAT), 0);
}

#[test]
fn a_cloud_model_under_another_name_runs_only_where_external_ai_is_allowed() {
    for external in [false, true] {
        let m = Mock::start();
        m.route(
            "/api/show",
            serde_json::json!({"capabilities": ["tools"], "remote_host": "https://ollama.com:443"}),
        );
        m.route(CHAT, say("done"));
        let d = tmp(&format!("remote-{external}"));
        let mut t = task("scout", "ollama", &m.url, &d, &[], 5, 30);
        t["backend"]["external"] = external.into();
        let out = engine("run", t.to_string(), &[], None);
        let v: serde_json::Value =
            serde_json::from_str(String::from_utf8_lossy(&out.stdout).lines().last().unwrap())
                .unwrap();
        assert_eq!(v["ok"], external, "{v}");
        assert_eq!(
            m.count(CHAT),
            usize::from(external),
            "nothing of the project is sent"
        );
    }
}
