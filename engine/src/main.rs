mod chat;
mod check;
mod hw;
mod limits;
mod ollama;
mod proto;

use std::io::Read;

/// A closed stdout must not panic.
fn out(s: &str) {
    use std::io::Write;
    let _ = writeln!(std::io::stdout(), "{s}");
}

fn fail(msg: &str) -> ! {
    out(&serde_json::json!({"ok": false, "error": msg}).to_string());
    std::process::exit(2)
}

fn main() {
    match std::env::args().nth(1).as_deref() {
        Some("check") => {
            let mut s = String::new();
            if std::io::stdin().read_to_string(&mut s).is_err() {
                fail("cannot read stdin");
            }
            let task: proto::CheckTask = serde_json::from_str(&s).unwrap_or_else(|e| fail(&format!("bad CheckTask: {e}")));
            out(&serde_json::to_string(&check::run(task)).unwrap());
        }
        Some(c) => fail(&format!("unknown command: {c}")),
        None => fail("usage: alethite-engine check"),
    }
}
