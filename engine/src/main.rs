mod chat;
mod check;
mod fence;
mod hw;
mod limits;
mod ollama;
mod proto;
mod run;
mod sandbox;
mod suite;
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

/// Read the task, run it, print the result line.
fn serve<T: serde::de::DeserializeOwned, R: serde::Serialize>(what: &str, f: fn(T) -> R) {
    let task =
        serde_json::from_str(&read_stdin()).unwrap_or_else(|e| fail(&format!("bad {what}: {e}")));
    out(&serde_json::to_string(&f(task)).unwrap());
}

fn main() {
    tools::contain_self();
    match std::env::args().nth(1).as_deref() {
        Some("version") => out(env!("CARGO_PKG_VERSION")),
        Some("check") => serve("CheckTask", check::run),
        Some("run") => serve("RunTask", run::run),
        Some("sandbox") => serve("SandboxTask", sandbox::run),
        Some("sandbox-grant") => serve("GrantTask", sandbox::grant),
        Some("sandbox-drop") => serve("DropTask", sandbox::drop_profile),
        Some("sandbox-rights") => serve("RightsTask", sandbox::rights),
        Some(c) => fail(&format!("unknown command: {c}")),
        None => fail(
            "usage: alethite-engine check|run|sandbox|sandbox-grant|sandbox-drop|sandbox-rights",
        ),
    }
}
