//! Paths the agent may touch: inside the project root, never secrets.
use std::path::{Component, Path, PathBuf};

#[derive(Debug)]
pub struct Refusal(pub String);

/// Secret by name (case-insensitive): `.git`, `.env*`, keys, credentials.
pub fn is_secret_name(name: &str) -> bool {
    let n = name.to_lowercase();
    n == ".git"
        || [".env", "id_rsa", "id_ed25519", "credentials", "secrets"].iter().any(|p| n.starts_with(p))
        || [".pem", ".key", ".pfx", ".p12"].iter().any(|s| n.ends_with(s))
}

fn secret_in(p: &Path) -> bool {
    p.components().any(|c| matches!(c, Component::Normal(s) if is_secret_name(&s.to_string_lossy())))
}

/// Canonical root.
pub fn canon_root(root: &str) -> Result<PathBuf, Refusal> {
    Path::new(root).canonicalize().map_err(|e| Refusal(format!("bad root: {e}")))
}

/// `rel` against the canonical `root`; a missing tail is allowed (new file) when its parent resolves inside.
pub fn resolve(root: &Path, rel: &str) -> Result<PathBuf, Refusal> {
    let no = |why: &str| Refusal(format!("refused: {why}"));
    if secret_in(Path::new(rel)) {
        return Err(no("secret file"));
    }
    let joined = root.join(rel);
    let real = match joined.canonicalize() {
        Ok(p) => p,
        Err(_) => {
            let (parent, name) = (joined.parent().ok_or_else(|| no("bad path"))?, joined.file_name().ok_or_else(|| no("bad path"))?);
            parent.canonicalize().map_err(|_| no("no such path"))?.join(name)
        }
    };
    let inside = real.strip_prefix(root).map_err(|_| no("outside the project"))?;
    if secret_in(inside) {
        return Err(no("secret file"));
    }
    Ok(real)
}

#[cfg(test)]
mod tests {
    use super::*;
    #[test]
    fn names() {
        for n in [".git", ".ENV.local", "a.PEM", "ID_RSA.pub", "credentials.json", "Secrets.yml", "x.key"] {
            assert!(is_secret_name(n), "{n}");
        }
        assert!(!is_secret_name("main.rs") && !is_secret_name("keyboard.rs"));
    }
}
