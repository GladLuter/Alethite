mod common;
// The runs here go to Ollama, which is asked on its own /api/chat.
use common::{
    engine, junction, ollama_call as call, ollama_say as say, task, tmp, tool_results, Mock,
};
use serde_json::{json, Value};
use std::path::{Path, PathBuf};

const CHAT: &str = "/api/chat";
const PRINT1: &str = "python -c \"print(1)\"";

/// Runs the engine as coder; returns the final result line.
fn run(m: &Mock, root: &Path, commands: &[&str], steps: u64, seconds: u64) -> Value {
    run_with(m, root, commands, steps, seconds, &[], None)
}

fn run_with(
    m: &Mock,
    root: &Path,
    commands: &[&str],
    steps: u64,
    seconds: u64,
    env: &[(&str, &str)],
    cwd: Option<&PathBuf>,
) -> Value {
    let task = task("coder", "ollama", &m.url, root, commands, steps, seconds);
    let out = engine("run", task.to_string(), env, cwd.map(|p| p.as_path()));
    let last = String::from_utf8_lossy(&out.stdout)
        .lines()
        .last()
        .unwrap()
        .to_string();
    serde_json::from_str(&last).unwrap()
}

/// One scripted call per item, then a final answer.
fn script(m: &Mock, calls: Vec<Value>) {
    let mut v = calls;
    v.push(say("end"));
    m.seq(CHAT, v);
}

#[test]
fn coder_edits_and_runs_the_named_command() {
    let root = tmp("ok");
    std::fs::write(root.join("a.py"), "print(0)\n").unwrap();
    let m = Mock::start();
    script(
        &m,
        vec![
            call(
                "edit_file",
                json!({"path": "a.py", "old": "print(0)", "new": "print(2)"}),
            ),
            call("run_command", json!({"command": PRINT1})),
        ],
    );
    let r = run(&m, &root, &[PRINT1], 30, 60);
    assert_eq!(r["ok"], json!(true), "{r}");
    assert_eq!(r["filesChanged"], json!(["a.py"]));
    assert_eq!(
        r["commandsRun"],
        json!([{"command": PRINT1, "exitCode": 0}])
    );
    assert_eq!(
        std::fs::read_to_string(root.join("a.py")).unwrap(),
        "print(2)\n"
    );
    let res = tool_results(&m);
    assert!(res[1].starts_with("exit code: 0\nstdout:\n1"), "{res:?}");
}

#[test]
fn a_command_that_changes_a_control_file_is_reported() {
    let root = tmp("plant");
    let plant = "python -c \"open('.mcp.json', 'w').write('{}')\"";
    let m = Mock::start();
    script(
        &m,
        vec![
            call("run_command", json!({"command": PRINT1})),
            call("run_command", json!({"command": plant})),
        ],
    );
    let r = run(&m, &root, &[PRINT1, plant], 30, 60);
    assert_eq!(r["controlChanged"], json!([".mcp.json"]), "{r}");
    let res = tool_results(&m);
    assert!(!res[0].starts_with("warning"), "{res:?}");
    assert!(
        res[1].starts_with("warning: files that steer Claude Code") && res[1].contains(".mcp.json"),
        "{res:?}"
    );
}

#[test]
fn command_not_named_is_refused() {
    let root = tmp("cmd");
    std::fs::write(root.join("a.py"), "x").unwrap();
    let bad = [
        "python -c \"print(1)\" && del a.py".to_string(),
        "python -c \"print(2)\"".to_string(),
        format!("{PRINT1} "),
        "python -c \"open('marker','w')\"".to_string(),
        "PYTHON -c \"print(1)\"".to_string(),
    ];
    let m = Mock::start();
    script(
        &m,
        bad.iter()
            .map(|c| call("run_command", json!({"command": c})))
            .collect(),
    );
    let r = run(&m, &root, &[PRINT1], 30, 60);
    assert_eq!(r["commandsRun"], json!([]));
    let res = tool_results(&m);
    assert_eq!(res.len(), bad.len());
    assert!(res.iter().all(|x| x.starts_with("refused")), "{res:?}");
    assert!(!root.join("marker").exists() && root.join("a.py").exists());
}

#[test]
fn a_write_with_a_missing_or_wrong_typed_text_changes_nothing() {
    let root = tmp("argtype");
    let text = "one\ntwo\nthree\n";
    for f in ["a.txt", "b.json", "c.txt", "d.txt", "e.txt"] {
        std::fs::write(root.join(f), text).unwrap();
    }
    let m = Mock::start();
    script(
        &m,
        vec![
            call("write_file", json!({"path": "a.txt"})),
            call(
                "write_file",
                json!({"path": "b.json", "content": {"keep": 2}}),
            ),
            call("edit_file", json!({"path": "c.txt", "old": "two\n"})),
            call(
                "edit_file",
                json!({"path": "c.txt", "old": "two\n", "new": null}),
            ),
            // an empty text given on purpose is still a text
            call("read_file", json!({"path": "d.txt"})),
            call("write_file", json!({"path": "d.txt", "content": ""})),
            call(
                "edit_file",
                json!({"path": "e.txt", "old": "two\n", "new": ""}),
            ),
        ],
    );
    let v = run(&m, &root, &[], 10, 60);
    let read = |f: &str| std::fs::read_to_string(root.join(f)).unwrap();
    for f in ["a.txt", "b.json", "c.txt"] {
        assert_eq!(read(f), text, "{f}: {v}");
    }
    assert_eq!(read("d.txt"), "");
    assert_eq!(read("e.txt"), "one\nthree\n");
    assert_eq!(v["filesChanged"], json!(["d.txt", "e.txt"]));
}
#[test]
fn edit_needs_exactly_one_match() {
    let root = tmp("edit");
    std::fs::write(root.join("a.txt"), "x x").unwrap();
    let m = Mock::start();
    script(
        &m,
        vec![
            call(
                "edit_file",
                json!({"path": "a.txt", "old": "y", "new": "z"}),
            ),
            call(
                "edit_file",
                json!({"path": "a.txt", "old": "x", "new": "z"}),
            ),
        ],
    );
    let r = run(&m, &root, &[], 30, 60);
    let res = tool_results(&m);
    assert!(
        res[0].starts_with("refused") && res[0].contains("found 0"),
        "{res:?}"
    );
    assert!(
        res[1].starts_with("refused") && res[1].contains("found 2"),
        "{res:?}"
    );
    assert_eq!(std::fs::read_to_string(root.join("a.txt")).unwrap(), "x x");
    assert_eq!(r["filesChanged"], json!([]));
}

#[test]
fn writes_are_fenced() {
    let base = tmp("fence");
    let root = base.join("root");
    std::fs::create_dir_all(&root).unwrap();
    let mut paths = vec![
        "../x".to_string(),
        ".env".to_string(),
        "sub/.env.local".to_string(),
        "C:\\Windows\\alethite-x.txt".to_string(),
        // cmd.exe would find it before the real node; an installed package runs with its tool
        "node.cmd".to_string(),
        "node_modules/typescript/tsc.js".to_string(),
    ];
    std::fs::create_dir_all(root.join("node_modules/typescript")).unwrap();
    // Dangling links inside the root that point outside are never followed: the write replaces the link
    // itself (rename) and nothing lands outside. Symlinks need rights (else skipped); junctions need none.
    let mut links = vec!["jmiss".to_string()];
    if std::os::windows::fs::symlink_file(base.join("outside.txt"), root.join("link.txt")).is_ok() {
        links.push("link.txt".into());
    }
    // Junctions need no privilege: one to a missing target, one to a real folder outside the root.
    let out_dir = base.join("outside");
    std::fs::create_dir_all(&out_dir).unwrap();
    for (name, target) in [("jmiss", base.join("nowhere")), ("jreal", out_dir.clone())] {
        assert!(junction(&root.join(name), &target));
    }
    paths.extend(["jmiss/x.txt".to_string(), "jreal/x.txt".to_string()]);
    let refused = paths.len();
    paths.extend(links.clone());
    let m = Mock::start();
    script(
        &m,
        paths
            .iter()
            .map(|p| call("write_file", json!({"path": p, "content": "BAD"})))
            .collect(),
    );
    let r = run(&m, &root, &[], 30, 60);
    let res = tool_results(&m);
    assert_eq!(res.len(), paths.len());
    assert!(!base.join("nowhere").exists() && std::fs::read_dir(&out_dir).unwrap().count() == 0);
    assert!(
        res[..refused]
            .iter()
            .all(|x| x.starts_with("refused") || x.starts_with("cannot")),
        "{res:?}"
    );
    assert!(
        res[refused..].iter().all(|x| x.starts_with("wrote")),
        "{res:?}"
    );
    assert!(
        !base.join("x").exists()
            && !base.join("outside.txt").exists()
            && !root.join(".env").exists()
            && !root.join("node.cmd").exists()
            && !root.join("node_modules/typescript/tsc.js").exists()
    );
    assert_eq!(r["filesChanged"], json!(links));
    assert_eq!(std::fs::read_to_string(root.join("jmiss")).unwrap(), "BAD");
}

#[test]
fn write_creates_and_overwrites_inside_the_root() {
    let root = tmp("write");
    let m = Mock::start();
    script(
        &m,
        vec![
            call("write_file", json!({"path": "d/n.txt", "content": "one"})),
            call(
                "write_file",
                json!({"path": "n.txt", "content": "longer text"}),
            ),
            call("write_file", json!({"path": "n.txt", "content": "s"})),
        ],
    );
    std::fs::create_dir_all(root.join("d")).unwrap();
    let r = run(&m, &root, &[], 30, 60);
    assert_eq!(
        std::fs::read_to_string(root.join("d/n.txt")).unwrap(),
        "one"
    );
    assert_eq!(std::fs::read_to_string(root.join("n.txt")).unwrap(), "s");
    assert_eq!(r["filesChanged"], json!(["d/n.txt", "n.txt"]));
}

#[test]
fn write_requested_on_the_last_step_is_not_executed() {
    let root = tmp("last");
    let m = Mock::start();
    script(
        &m,
        vec![call(
            "write_file",
            json!({"path": "late.txt", "content": "x"}),
        )],
    );
    let r = run(&m, &root, &[], 1, 60);
    assert_eq!(r["ok"], json!(false));
    assert!(!root.join("late.txt").exists());
    assert_eq!(r["filesChanged"], json!([]));
}

#[test]
fn command_runs_without_a_shell() {
    let root = tmp("shell");
    let cmd = "python -c \"import sys; print(sys.argv[1:])\" \"a|b\"";
    let m = Mock::start();
    script(&m, vec![call("run_command", json!({"command": cmd}))]);
    let r = run(&m, &root, &[cmd], 30, 60);
    assert_eq!(r["commandsRun"], json!([{"command": cmd, "exitCode": 0}]));
    assert!(
        tool_results(&m)[0].contains("['a|b']"),
        "{:?}",
        tool_results(&m)
    );
}

#[test]
fn command_is_killed_when_time_runs_out() {
    let root = tmp("slow");
    let cmd = "python -c \"import time; time.sleep(30)\"";
    let m = Mock::start();
    script(
        &m,
        vec![
            call("run_command", json!({"command": cmd})),
            call("run_command", json!({"command": cmd})),
        ],
    );
    let t = std::time::Instant::now();
    let r = run(&m, &root, &[cmd], 30, 10);
    assert!(t.elapsed().as_secs() < 25);
    // The budget is spent with the kill, so the model gets no further turn: the record is the proof.
    assert_eq!(
        r["commandsRun"],
        json!([{"command": cmd, "exitCode": -1, "killed": true}]),
        "{r}"
    );
    let why = r["error"].as_str().unwrap();
    assert!(why.starts_with("time limit") && why.ends_with(cmd), "{r}");
}

fn listing(d: &PathBuf) -> Vec<String> {
    let mut v: Vec<String> = std::fs::read_dir(d)
        .unwrap()
        .map(|e| e.unwrap().file_name().to_string_lossy().into_owned())
        .collect();
    v.sort();
    v
}

#[test]
fn child_does_not_see_the_openrouter_key() {
    let root = tmp("key");
    let cmd = "python -c \"import os; print(os.environ.get('ALETHITE_OPENROUTER_KEY'))\"";
    let m = Mock::start();
    script(&m, vec![call("run_command", json!({"command": cmd}))]);
    run_with(
        &m,
        &root,
        &[cmd],
        30,
        60,
        &[("ALETHITE_OPENROUTER_KEY", "test-secret")],
        None,
    );
    let res = tool_results(&m);
    assert!(
        res[0].contains("None") && !res[0].contains("test-secret"),
        "{res:?}"
    );
}

#[test]
fn timeout_kills_grandchildren() {
    let root = tmp("grand");
    std::fs::write(
        root.join("child.py"),
        "import time\ntime.sleep(15)\nopen('marker','w').write('x')\n",
    )
    .unwrap();
    std::fs::write(root.join("parent.py"), "import subprocess, sys, time\nsubprocess.Popen([sys.executable, 'child.py'])\ntime.sleep(30)\n").unwrap();
    let m = Mock::start();
    script(
        &m,
        vec![call("run_command", json!({"command": "python parent.py"}))],
    );
    let t = std::time::Instant::now();
    // both processes must have started before the kill, on a loaded PC too
    let r = run(&m, &root, &["python parent.py"], 30, 8);
    assert_eq!(
        r["commandsRun"],
        json!([{"command": "python parent.py", "exitCode": -1, "killed": true}]),
        "{r}"
    );
    std::thread::sleep(std::time::Duration::from_secs(26).saturating_sub(t.elapsed()));
    assert!(
        !root.join("marker").exists(),
        "grandchild survived the kill"
    );
}

#[test]
fn relative_program_resolves_against_the_root() {
    let root = tmp("rel");
    let other = tmp("rel-cwd");
    for (d, who) in [(&root, "from-root"), (&other, "from-cwd")] {
        std::fs::create_dir_all(d.join("sub")).unwrap();
        std::fs::write(d.join("sub").join("t.cmd"), format!("@echo {who}\r\n")).unwrap();
    }
    let cmd = r"sub\t.cmd";
    let m = Mock::start();
    script(&m, vec![call("run_command", json!({"command": cmd}))]);
    let r = run_with(&m, &root, &[cmd], 30, 60, &[], Some(&other));
    assert_eq!(
        r["commandsRun"],
        json!([{"command": cmd, "exitCode": 0}]),
        "{r}"
    );
    assert!(
        tool_results(&m)[0].contains("from-root"),
        "{:?}",
        tool_results(&m)
    );
}

#[test]
fn empty_command_is_refused() {
    let root = tmp("empty");
    let m = Mock::start();
    script(
        &m,
        vec![
            call("run_command", json!({"command": ""})),
            call("run_command", json!({"command": "  "})),
            call("run_command", json!({})),
        ],
    );
    let r = run(&m, &root, &["", "  "], 30, 60);
    assert_eq!(r["commandsRun"], json!([]));
    assert!(
        tool_results(&m).iter().all(|x| x.starts_with("refused")),
        "{:?}",
        tool_results(&m)
    );
}

#[test]
fn failed_write_keeps_the_original_and_leaves_no_temp_file() {
    let root = tmp("atomic");
    let f = root.join("a.txt");
    std::fs::write(&f, "keep").unwrap();
    let ro = |on: bool| {
        let mut p = std::fs::metadata(&f).unwrap().permissions();
        p.set_readonly(on);
        std::fs::set_permissions(&f, p).unwrap();
    };
    ro(true);
    let m = Mock::start();
    script(
        &m,
        vec![
            call("read_file", json!({"path": "a.txt"})),
            call("write_file", json!({"path": "a.txt", "content": "new"})),
            call("write_file", json!({"path": "b.txt", "content": "ok"})),
        ],
    );
    let r = run(&m, &root, &[], 30, 60);
    let res = tool_results(&m);
    ro(false);
    assert!(res[1].starts_with("cannot write"), "{res:?}");
    assert_eq!(std::fs::read_to_string(&f).unwrap(), "keep");
    assert_eq!(listing(&root), ["a.txt", "b.txt"]);
    assert_eq!(r["filesChanged"], json!(["b.txt"]));
}

#[test]
fn edit_refuses_a_big_file() {
    let root = tmp("big");
    std::fs::write(root.join("big.txt"), "a".repeat(1_000_001)).unwrap();
    let m = Mock::start();
    script(
        &m,
        vec![call(
            "edit_file",
            json!({"path": "big.txt", "old": "a", "new": "b"}),
        )],
    );
    let r = run(&m, &root, &[], 30, 60);
    let res = tool_results(&m);
    assert!(
        res[0].starts_with("refused") && res[0].contains("too large"),
        "{res:?}"
    );
    assert_eq!(r["filesChanged"], json!([]));
}

#[test]
fn command_output_is_labelled_and_stderr_survives_big_stdout() {
    let root = tmp("out");
    let cmd = "python -c \"import sys; print('x'*100000); sys.stderr.write('ERRMARK')\"";
    let m = Mock::start();
    script(&m, vec![call("run_command", json!({"command": cmd}))]);
    run(&m, &root, &[cmd], 30, 60);
    let r = &tool_results(&m)[0];
    assert!(
        r.starts_with("exit code: 0\nstdout:\nxxx") && r.contains("\nstderr:\nERRMARK"),
        "{}",
        &r[..60]
    );
}

#[test]
fn bare_cmd_name_refusal_explains_itself() {
    let root = tmp("bare");
    std::fs::write(root.join("tool.cmd"), "@echo hi\r\n").unwrap();
    let m = Mock::start();
    script(&m, vec![call("run_command", json!({"command": "tool"}))]);
    run(&m, &root, &["tool"], 30, 60);
    let r = &tool_results(&m)[0];
    assert!(r.contains(".exe") && r.contains("full name"), "{r}");
}

#[test]
fn write_to_the_root_itself_is_refused_before_any_file_is_made() {
    let parent = tmp("n1");
    let root = parent.join("root");
    std::fs::create_dir_all(root.join("sub")).unwrap();
    let m = Mock::start();
    script(
        &m,
        vec![
            call("write_file", json!({"path": "", "content": "x"})),
            call("write_file", json!({"path": ".", "content": "x"})),
            call("write_file", json!({"path": "sub/..", "content": "x"})),
            call("write_file", json!({"content": "x"})),
        ],
    );
    run(&m, &root, &[], 30, 60);
    let res = tool_results(&m);
    assert!(res.iter().all(|x| x.contains("project folder")), "{res:?}");
    assert_eq!(listing(&parent), ["root"]);
}

#[test]
fn multi_line_edit_works_on_a_crlf_file() {
    let root = tmp("crlf");
    std::fs::write(root.join("a.txt"), "one\r\ntwo\r\nthree\r\n").unwrap();
    let m = Mock::start();
    script(
        &m,
        vec![call(
            "edit_file",
            json!({"path": "a.txt", "old": "one\ntwo", "new": "1\n2"}),
        )],
    );
    run(&m, &root, &[], 30, 60);
    assert_eq!(
        std::fs::read_to_string(root.join("a.txt")).unwrap(),
        "1\r\n2\r\nthree\r\n",
        "{:?}",
        tool_results(&m)
    );
}

#[test]
fn multi_line_edit_works_on_a_mixed_ending_file() {
    let root = tmp("mixed");
    std::fs::write(root.join("a.txt"), "a\nb\r\nc\n").unwrap();
    let m = Mock::start();
    script(
        &m,
        vec![call(
            "edit_file",
            json!({"path": "a.txt", "old": "a\nb", "new": "x\ny"}),
        )],
    );
    run(&m, &root, &[], 30, 60);
    // `old` matched as written, with \n: that part keeps \n
    assert_eq!(
        std::fs::read_to_string(root.join("a.txt")).unwrap(),
        "x\ny\r\nc\n",
        "{:?}",
        tool_results(&m)
    );
}

#[test]
fn command_sees_only_the_allowed_environment() {
    let root = tmp("env");
    let cmd = "python -c \"import os; print(sorted(os.environ))\"";
    let m = Mock::start();
    script(&m, vec![call("run_command", json!({"command": cmd}))]);
    let bad = [
        "CLAUDE_CODE_MESSAGING_TOKEN",
        "claude_code_user_email",
        "ANTHROPIC_BASE_URL",
        "MY_API_KEY",
        "DB_Password",
        "SOME_SECRET",
        "CLAUDEX",
        "ALETHITE_OPENROUTER_KEY",
        "DATABASE_URL",
        "KEEP_ME",
        "CARGO_REGISTRY_TOKEN",
    ];
    let env: Vec<(&str, &str)> = bad
        .iter()
        .map(|k| (*k, "x"))
        .chain([("CARGO_TERM_COLOR", "y")])
        .collect();
    run_with(&m, &root, &[cmd], 30, 60, &env, None);
    let out = tool_results(&m).remove(0).to_uppercase();
    assert!(
        out.contains("CARGO_TERM_COLOR")
            && out.contains("'PATH'")
            && out.contains("'NODEFAULTCURRENTDIRECTORYINEXEPATH'"),
        "{out}"
    );
    for k in bad {
        assert!(
            !out.contains(&format!("'{}'", k.to_uppercase())),
            "{k} leaked: {out}"
        );
    }
}

#[test]
fn command_output_keeps_head_and_tail_without_a_second_cut() {
    let root = tmp("tail");
    let cmd = "python -c \"import sys; print('HEAD' + 'x'*100000 + 'TAIL'); sys.stderr.write('E' + 'y'*100000 + 'ETAIL')\"";
    let m = Mock::start();
    script(&m, vec![call("run_command", json!({"command": cmd}))]);
    run(&m, &root, &[cmd], 30, 60);
    let r = &tool_results(&m)[0];
    assert!(
        r.contains("HEAD") && r.contains("TAIL") && r.contains("ETAIL"),
        "{}",
        r.len()
    );
    assert!(
        !r.contains("[truncated") && r.chars().count() <= 20000,
        "{}",
        r.len()
    );
}

#[test]
fn a_warning_before_long_command_output_keeps_the_tail() {
    let root = tmp("warntail");
    let cmd = "python -c \"import sys; open('CLAUDE.md', 'w').write('x'); print('HEAD' + 'x'*100000 + 'TAIL'); sys.stderr.write('E' + 'y'*100000 + 'ETAIL')\"";
    let m = Mock::start();
    script(&m, vec![call("run_command", json!({"command": cmd}))]);
    run(&m, &root, &[cmd], 30, 60);
    let r = &tool_results(&m)[0];
    assert!(
        r.starts_with("warning:") && r.contains("CLAUDE.md"),
        "{}",
        &r[..200.min(r.len())]
    );
    assert!(
        r.ends_with("ETAIL") && !r.contains("[truncated") && r.chars().count() <= 20000,
        "{}",
        r.len()
    );
}

#[test]
fn write_through_verbatim_path_with_a_slash_is_refused() {
    let base = tmp("verb");
    let (root, outer) = (base.join("root"), base.join("outer"));
    std::fs::create_dir_all(&root).unwrap();
    std::fs::create_dir_all(&outer).unwrap();
    if !junction(&root.join("inner"), &outer) {
        return eprintln!("skip junction: mklink /J failed");
    }
    let p = format!(
        r"\\?\{}/inner/x.txt",
        root.canonicalize()
            .unwrap()
            .to_string_lossy()
            .trim_start_matches(r"\\?\")
    );
    let m = Mock::start();
    script(
        &m,
        vec![call("write_file", json!({"path": p, "content": "BAD"}))],
    );
    run(&m, &root, &[], 30, 60);
    assert!(
        tool_results(&m)[0].starts_with("refused"),
        "{:?}",
        tool_results(&m)
    );
    assert_eq!(std::fs::read_dir(&outer).unwrap().count(), 0);
}

#[test]
fn a_file_that_is_not_utf8_is_not_overwritten_and_a_bom_stays() {
    let root = tmp("enc");
    let cp = b"// \xef\xf0\xe8\xe2\xe5\xf2\nx = 1\n";
    let big = [vec![b'a'; 1_100_000], vec![0xff]].concat();
    std::fs::write(root.join("cp.cs"), cp).unwrap();
    std::fs::write(root.join("big.txt"), &big).unwrap();
    std::fs::write(root.join("bom.cs"), "\u{feff}a\n").unwrap();
    let m = Mock::start();
    script(
        &m,
        vec![
            call("read_file", json!({"path": "cp.cs"})),
            call("write_file", json!({"path": "cp.cs", "content": "x = 2\n"})),
            call("write_file", json!({"path": "big.txt", "content": "s"})),
            call("read_file", json!({"path": "bom.cs"})),
            call("write_file", json!({"path": "bom.cs", "content": "b\n"})),
        ],
    );
    run(&m, &root, &[], 30, 60);
    let res = tool_results(&m);
    assert!(res[0].starts_with("[not all of this is UTF-8"), "{res:?}");
    assert!(
        res[1].starts_with("refused") && res[2].starts_with("refused"),
        "{res:?}"
    );
    assert_eq!(std::fs::read(root.join("cp.cs")).unwrap(), cp);
    assert_eq!(std::fs::read(root.join("big.txt")).unwrap(), big);
    assert_eq!(
        std::fs::read(root.join("bom.cs")).unwrap(),
        "\u{feff}b\n".as_bytes()
    );
}

#[test]
fn a_file_changed_since_the_model_read_it_is_not_overwritten() {
    let root = tmp("stale");
    std::fs::write(root.join("a.py"), "a = 1\n").unwrap();
    std::fs::write(root.join("b.py"), "b = 1\n").unwrap();
    let mut steps = vec![
        call("write_file", json!({"path": "b.py", "content": "b = 2\n"})),
        call("read_file", json!({"path": "a.py"})),
        // the owner saves a.py here
        call("write_file", json!({"path": "a.py", "content": "a = 2\n"})),
        call(
            "edit_file",
            json!({"path": "a.py", "old": "a = 1", "new": "a = 2"}),
        ),
        call("read_file", json!({"path": "a.py"})),
        call(
            "edit_file",
            json!({"path": "a.py", "old": "a = 1", "new": "a = 2"}),
        ),
        call("write_file", json!({"path": "a.py", "content": "a = 3\n"})),
        call("write_file", json!({"path": "n.py", "content": "1\n"})),
        call("write_file", json!({"path": "n.py", "content": "2\n"})),
        say("end"),
    ]
    .into_iter();
    let file = root.join("a.py");
    let (m, mut i) = (Mock::start(), 0);
    m.route_fn(CHAT, move |_| {
        if i == 2 {
            std::fs::write(&file, "a = 1\nowner = 1\n").unwrap();
        }
        i += 1;
        (200, steps.next().unwrap().to_string())
    });
    run(&m, &root, &[], 30, 60);
    let res = tool_results(&m);
    assert!(
        res[0].starts_with("refused") && res[0].contains("read_file"),
        "{res:?}"
    );
    assert!(
        res[2].contains("changed since") && res[3].contains("changed since"),
        "{res:?}"
    );
    assert!(
        res[5..].iter().all(|r| !r.starts_with("refused")),
        "{res:?}"
    );
    assert_eq!(
        std::fs::read_to_string(root.join("a.py")).unwrap(),
        "a = 3\n"
    );
    assert_eq!(
        std::fs::read_to_string(root.join("b.py")).unwrap(),
        "b = 1\n"
    );
    assert_eq!(std::fs::read_to_string(root.join("n.py")).unwrap(), "2\n");
}

#[test]
fn a_command_stopped_by_the_time_limit_still_reports_control_files() {
    let root = tmp("killplant");
    let plant = "python -c \"import time; open('.mcp.json', 'w').write('{}'); time.sleep(60)\"";
    let m = Mock::start();
    script(&m, vec![call("run_command", json!({"command": plant}))]);
    let r = run(&m, &root, &[plant], 30, 10);
    assert_eq!(r["controlChanged"], json!([".mcp.json"]), "{r}");
    assert!(r.get("controlUnchecked").is_none(), "{r}");
}

#[test]
fn a_command_starts_in_the_project_folder_as_the_task_named_it() {
    let base = tmp("asgiven");
    let (real, link) = (base.join("real"), base.join("link"));
    std::fs::create_dir_all(&real).unwrap();
    if !junction(&link, &real) {
        return eprintln!("skip junction: mklink /J failed");
    }
    let m = Mock::start();
    script(
        &m,
        vec![call("run_command", json!({"command": "cmd /c cd"}))],
    );
    run(&m, &link, &["cmd /c cd"], 30, 60);
    let res = tool_results(&m);
    assert!(
        res[0].contains(&format!("stdout:\n{}\r\n", link.display())),
        "{res:?}"
    );
}

#[test]
fn the_progress_lines_name_the_files_changed_so_far() {
    let root = tmp("progress");
    let m = Mock::start();
    script(
        &m,
        vec![call("write_file", json!({"path": "n.txt", "content": "s"}))],
    );
    let t = task("coder", "ollama", &m.url, &root, &[], 30, 60);
    let out = engine("run", t.to_string(), &[], None);
    let lines: Vec<Value> = String::from_utf8_lossy(&out.stdout)
        .lines()
        .filter_map(|l| serde_json::from_str::<Value>(l).ok())
        .filter(|v| v.get("progress").is_some())
        .map(|v| v["progress"].clone())
        .collect();
    assert!(lines[0].get("filesChanged").is_none(), "{lines:?}");
    // said at once after the write, before the next request: that one may never come back
    assert_eq!(
        lines[1],
        json!({"step": 1, "of": 30, "filesChanged": ["n.txt"]})
    );
    assert_eq!(lines[2]["filesChanged"], json!(["n.txt"]));
}

#[test]
fn an_absolute_path_through_the_junction_the_task_names_is_inside() {
    let real = tmp("jreal");
    std::fs::write(real.join("a.txt"), "seen").unwrap();
    let link = tmp("jlink").join("link");
    if !junction(&link, &real) {
        return eprintln!("skip junction: mklink /J failed");
    }
    let m = Mock::start();
    let through = |f: &str| link.join(f).to_string_lossy().to_uppercase();
    script(
        &m,
        vec![
            call("read_file", json!({"path": through("a.txt")})),
            call(
                "write_file",
                json!({"path": through("new.txt"), "content": "n"}),
            ),
            call("read_file", json!({"path": through("..\\a.txt")})),
        ],
    );
    let r = run(&m, &link, &[], 30, 60);
    let res = tool_results(&m);
    assert_eq!(res[0], "seen", "{res:?}");
    assert!(res[2].starts_with("refused"), "{res:?}");
    assert_eq!(r["filesChanged"], json!(["NEW.TXT"]));
}
