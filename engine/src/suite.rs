//! The task set of `check` for free OpenRouter models: a tiny project the engine writes itself and four tasks with
//! known answers, so every computer measures the models on exactly the same work. Each task is a trap a weak model
//! falls into: counting files and folders, one exact number among look-alikes, one exact string among look-alikes,
//! a small edit whose plain search text is not unique. The answers are checked by the engine, never by a model.
use std::path::Path;

/// One task: the role it runs as, what the model is told, its step cap and how its result is graded.
pub struct Task {
    pub id: &'static str,
    pub role: &'static str,
    pub prompt: &'static str,
    pub steps: u32,
    /// (final answer, project root) -> correct?
    pub grade: fn(&str, &Path) -> bool,
}

/// The tasks in the order they run. A new task changes `worst_requests`, and with it how many models one day's quota tests.
pub const TASKS: [Task; 4] = [
    Task {
        id: "count",
        role: "scout",
        prompt: "In the folder logs, subfolders included: how many files have the extension .log, and how many folders are there inside logs at any depth? Answer with two numbers only: FILES FOLDERS.",
        steps: 3,
        grade: |a, _| numbers(a) == [7, 4],
    },
    Task {
        id: "number",
        role: "scout",
        prompt: "What is the value of max_retries in config/settings.ini? Answer with the number only.",
        steps: 3,
        grade: |a, _| numbers(a) == [417],
    },
    Task {
        id: "find",
        role: "scout",
        prompt: "Which file contains the exact text kumquat-gate (lower case, with a hyphen)? Answer with the file path and the line number in the form path:line.",
        steps: 3,
        grade: |a, _| {
            let a = answer(a).replace('\\', "/");
            a.contains("docs/archive/plan.md") && numbers(&a) == [17]
        },
    },
    Task {
        id: "edit",
        role: "coder",
        prompt: "In src/version.txt change the line version = 1.4.9 so that it says version = 1.5.0. Leave every other line exactly as it is. Then answer done.",
        steps: 4,
        grade: |_, root| {
            std::fs::read_to_string(root.join("src").join("version.txt"))
                .is_ok_and(|s| lines(&s) == lines(VERSION_AFTER))
        },
    },
];

/// Requests one model may spend at most on the whole set: one per step.
pub fn worst_requests() -> u64 {
    TASKS.iter().map(|t| u64::from(t.steps)).sum()
}

const VERSION_BEFORE: &str =
    "name = demo\nmin_version = 1.4.9\nversion = 1.4.9\nchannel = stable\n";
const VERSION_AFTER: &str = "name = demo\nmin_version = 1.4.9\nversion = 1.5.0\nchannel = stable\n";

/// The project: 7 .log files in 4 folders under logs (one folder is named archive.log, decoys .bak, .txt, .md);
/// max_retries 417 beside 471 and 714; kumquat-gate on line 17 of docs/archive/plan.md beside "kumquat gate" and
/// "Kumquat-Gate"; src/version.txt where "version = 1.4.9" occurs twice (once inside min_version).
pub fn write_project(root: &Path) -> std::io::Result<()> {
    let mut plan: Vec<String> = (1..=25)
        .map(|i| format!("- step {i}: keep going"))
        .collect();
    plan[16] = "- step 17: open the kumquat-gate before the release".into();
    let plan = plan.join("\n") + "\n";
    let files: [(&str, &str); 17] = [
        ("logs/app.log", "started\n"),
        ("logs/db.log", "connected\n"),
        ("logs/notes.txt", "not a log\n"),
        ("logs/old/app.log", "old start\n"),
        ("logs/old/db.log", "old connect\n"),
        ("logs/old/app.log.bak", "backup\n"),
        ("logs/old/deep/trace.log", "trace\n"),
        ("logs/new/a.log", "a\n"),
        ("logs/new/b.log", "b\n"),
        ("logs/new/readme.md", "logs of the new release\n"),
        ("logs/archive.log/keep.txt", "this folder only looks like a log\n"),
        ("config/settings.ini", "[network]\ntimeout_ms = 2500\nmax_retries_old = 471\n; max_retries was 714 in the old release\nmax_retries = 417\nretry_delay = 3\n"),
        ("config/defaults.ini", "[network]\nmax_retries = 5\n"),
        ("docs/archive/plan.md", &plan),
        ("docs/notes.md", "The kumquat gate is a name.\nKumquat-Gate is the title.\n"),
        ("docs/plan.md", "- see archive/plan.md\n"),
        ("src/version.txt", VERSION_BEFORE),
    ];
    for (rel, text) in files {
        let p = root.join(rel);
        if let Some(dir) = p.parent() {
            std::fs::create_dir_all(dir)?;
        }
        std::fs::write(p, text)?;
    }
    Ok(())
}

/// The answer without a reasoning block some models put in their text.
fn answer(a: &str) -> String {
    match (a.find("<think>"), a.find("</think>")) {
        (Some(s), Some(e)) if e > s => format!("{}{}", &a[..s], &a[e + "</think>".len()..]),
        _ => a.to_string(),
    }
}

/// Every whole number in the answer, in order: a number task is right only when the answer holds exactly the expected ones.
fn numbers(a: &str) -> Vec<u64> {
    answer(a)
        .split(|c: char| !c.is_ascii_digit())
        .filter(|s| !s.is_empty())
        .filter_map(|s| s.parse().ok())
        .collect()
}

/// Lines without trailing spaces or line ends, and without empty lines at the end (a rewritten file may lose its last newline).
fn lines(s: &str) -> Vec<&str> {
    let mut v: Vec<&str> = s.lines().map(str::trim_end).collect();
    while v.last() == Some(&"") {
        v.pop();
    }
    v
}

#[cfg(test)]
mod tests {
    use super::*;

    fn tmp(name: &str) -> std::path::PathBuf {
        let d = std::env::temp_dir().join(format!("alethite-suite-{}-{name}", std::process::id()));
        let _ = std::fs::remove_dir_all(&d);
        d
    }

    fn task(id: &str) -> &'static Task {
        TASKS.iter().find(|t| t.id == id).unwrap()
    }

    #[test]
    fn the_project_holds_the_answers_it_grades() {
        let d = tmp("holds");
        write_project(&d).unwrap();
        let mut logs = 0;
        let mut dirs = 0;
        let mut stack = vec![d.join("logs")];
        while let Some(dir) = stack.pop() {
            for e in std::fs::read_dir(dir).unwrap().flatten() {
                let p = e.path();
                if p.is_dir() {
                    dirs += 1;
                    stack.push(p);
                } else if p.extension().is_some_and(|x| x == "log") {
                    logs += 1;
                }
            }
        }
        assert_eq!((logs, dirs), (7, 4));
        let plan = std::fs::read_to_string(d.join("docs/archive/plan.md")).unwrap();
        assert!(plan.lines().nth(16).unwrap().contains("kumquat-gate"));
        assert_eq!(plan.matches("kumquat-gate").count(), 1);
        let ini = std::fs::read_to_string(d.join("config/settings.ini")).unwrap();
        assert!(ini.contains("\nmax_retries = 417\n"));
        let v = std::fs::read_to_string(d.join("src/version.txt")).unwrap();
        assert_eq!(v.matches("version = 1.4.9").count(), 2);
        assert!(!(task("edit").grade)("done", &d));
        std::fs::write(d.join("src/version.txt"), VERSION_AFTER.trim_end()).unwrap();
        assert!((task("edit").grade)("done", &d));
        std::fs::write(
            d.join("src/version.txt"),
            VERSION_AFTER.replace("min_version = 1.4.9", "min_version = 1.5.0"),
        )
        .unwrap();
        assert!(!(task("edit").grade)("done", &d));
        let _ = std::fs::remove_dir_all(&d);
    }

    #[test]
    fn grading_takes_the_exact_numbers_only() {
        let d = Path::new(".");
        assert!((task("count").grade)("7 4", d));
        assert!((task("count").grade)("Files: 7, folders: 4.", d));
        assert!(!(task("count").grade)("7 3", d));
        assert!(!(task("count").grade)("9", d));
        assert!(!(task("count").grade)("4 7", d));
        assert!((task("number").grade)(
            "<think>maybe 471 or 714</think>417",
            d
        ));
        assert!(!(task("number").grade)("471", d));
        assert!(!(task("number").grade)("417 or 471", d));
        assert!((task("find").grade)("docs/archive/plan.md:17", d));
        assert!((task("find").grade)("docs\\archive\\plan.md:17", d));
        assert!(!(task("find").grade)("docs/notes.md:1", d));
        assert!(!(task("find").grade)("docs/archive/plan.md:16", d));
    }

    #[test]
    fn worst_case_is_one_request_per_step() {
        assert_eq!(worst_requests(), 13);
    }
}
