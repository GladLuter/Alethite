mod chat;
mod check;
mod fence;
mod hw;
mod limits;
mod ollama;
mod proto;
mod run;
#[cfg(test)]
mod testutil;
mod tools;
mod usage;

use std::io::Read;

/// One output line. Never panics on a closed stdout; exits with 3 instead.
fn out(s: &str) {
    use std::io::Write;
    // A closed stdout means the reader is gone (python died): stop now instead of working on.
    if writeln!(std::io::stdout(), "{s}")
        .and_then(|_| std::io::stdout().flush())
        .is_err()
    {
        std::process::exit(3);
    }
}

fn fail(msg: &str) -> ! {
    out(&serde_json::json!({"ok": false, "error": msg}).to_string());
    std::process::exit(2)
}

/// Shared by every command: stdin as text, without the UTF-8 BOM that PowerShell 5.1 prepends.
fn read_stdin() -> String {
    let mut b = Vec::new();
    if std::io::stdin().read_to_end(&mut b).is_err() {
        fail("cannot read stdin");
    }
    String::from_utf8_lossy(b.strip_prefix(&[0xEF, 0xBB, 0xBF][..]).unwrap_or(&b)).into_owned()
}

fn main() {
    match std::env::args().nth(1).as_deref() {
        Some("check") => {
            let s = read_stdin();
            let task: proto::CheckTask =
                serde_json::from_str(&s).unwrap_or_else(|e| fail(&format!("bad CheckTask: {e}")));
            out(&serde_json::to_string(&check::run(task)).unwrap());
        }
        Some("run") => {
            let s = read_stdin();
            let task: proto::RunTask =
                serde_json::from_str(&s).unwrap_or_else(|e| fail(&format!("bad RunTask: {e}")));
            out(&serde_json::to_string(&run::run(task)).unwrap());
        }
        Some(c) => fail(&format!("unknown command: {c}")),
        None => fail("usage: alethite-engine check|run"),
    }
}
