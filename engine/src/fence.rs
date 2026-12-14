//! Paths the agent may touch: inside the project root, never secrets.
use std::path::{Component, Path, PathBuf, Prefix};

#[derive(Debug)]
pub struct Refusal(pub String);

/// Secret by name (case-insensitive): `.git`, `.env*`, keys, credentials.
pub fn is_secret_name(name: &str) -> bool {
    let n = name.to_lowercase();
    n == ".git"
        || [".env", "id_rsa", "id_ed25519", "credentials", "secrets"].iter().any(|p| n.starts_with(p))
        || [".pem", ".key", ".pfx", ".p12"].iter().any(|s| n.ends_with(s))
}

// Deliberate: the denied names apply to every path component, so folders such as `secrets/`,
// `.env.d/` and `credentials/` are hidden too. Stricter than needed, in the safe direction.
fn secret_in(p: &Path) -> bool {
    p.components().any(|c| {
        matches!(c, Component::Normal(s) if {
            let n = s.to_string_lossy();
            // `:` is an NTFS alternate data stream (`x.pem::$DATA`); Windows drops trailing dots and spaces.
            n.contains(':') || is_secret_name(n.trim_end_matches(['.', ' ']))
        })
    })
}

/// Canonical root.
pub fn canon_root(root: &str) -> Result<PathBuf, Refusal> {
    Path::new(root).canonicalize().map_err(|e| Refusal(format!("bad root: {e}")))
}

fn no(why: &str) -> Refusal {
    Refusal(format!("refused: {why}"))
}

/// Pure string check, no file-system call: only plain drive prefixes pass. UNC, device and
/// verbatim non-disk paths are refused first, so Windows never resolves them (no SMB, no named pipe).
pub fn check_prefix(p: &str) -> Result<(), Refusal> {
    match Path::new(p).components().next() {
        Some(Component::Prefix(x)) if !matches!(x.kind(), Prefix::Disk(_) | Prefix::VerbatimDisk(_)) => Err(no("network or device path")),
        _ => Ok(()),
    }
}

/// `rel` against the canonical `root`; a missing tail is allowed (new file) when its parent resolves inside.
/// Every failure reads the same, so nothing tells whether a path exists outside the root.
pub fn resolve(root: &Path, rel: &str) -> Result<PathBuf, Refusal> {
    check_prefix(rel)?; // before any file-system call
    let outside = || no("not a path inside the project");
    // The canonical check below covers absolute input; the raw check is for relative input only
    // (an absolute path may run under a root whose own folder name looks secret).
    let p = Path::new(rel);
    if !p.has_root() && !p.is_absolute() && secret_in(p) {
        return Err(no("secret file"));
    }
    let joined = root.join(rel);
    let real = match joined.canonicalize() {
        Ok(p) => p,
        Err(_) => {
            let (parent, name) = (joined.parent().ok_or_else(outside)?, joined.file_name().ok_or_else(outside)?);
            parent.canonicalize().map_err(|_| outside())?.join(name)
        }
    };
    let inside = real.strip_prefix(root).map_err(|_| outside())?;
    if secret_in(inside) {
        return Err(no("secret file"));
    }
    Ok(real)
}

/// Open a project file. After opening, the handle's own final path is checked again, so a link
/// swapped in between the check and the open cannot lead outside or to a secret.
pub fn open(root: &Path, rel: &str) -> Result<std::fs::File, Refusal> {
    let real = resolve(root, rel)?;
    let f = std::fs::File::open(&real).map_err(|e| Refusal(format!("cannot read: {e}")))?;
    if let Some(fin) = final_path(&f) {
        match fin.strip_prefix(root) {
            Ok(inside) if !secret_in(inside) => {}
            _ => return Err(no("not a path inside the project")),
        }
    }
    Ok(f)
}

#[cfg(windows)]
fn final_path(f: &std::fs::File) -> Option<PathBuf> {
    use std::os::windows::ffi::OsStringExt;
    use std::os::windows::io::AsRawHandle;
    use windows_sys::Win32::Storage::FileSystem::GetFinalPathNameByHandleW;
    let mut buf = vec![0u16; 1024];
    loop {
        // flags 0 = normalized name in DOS volume form (`\\?\C:\...`), as `canonicalize` gives.
        let n = unsafe { GetFinalPathNameByHandleW(f.as_raw_handle() as _, buf.as_mut_ptr(), buf.len() as u32, 0) } as usize;
        if n == 0 {
            return Some(PathBuf::new()); // cannot tell: fail closed (never inside the root)
        }
        if n > buf.len() {
            buf.resize(n, 0);
            continue;
        }
        return Some(std::ffi::OsString::from_wide(&buf[..n]).into());
    }
}

#[cfg(not(windows))]
fn final_path(_: &std::fs::File) -> Option<PathBuf> {
    None // shortcut: the engine ships for Windows only; add a /proc/self/fd readlink if it ever runs elsewhere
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
    #[test]
    fn unc_and_device_refused_before_any_file_call() {
        // check_prefix is a pure string check and resolve calls it first, so these never reach the file system.
        for p in [r"\\localhost\C$\x", r"\\?\UNC\localhost\C$\x", r"\\.\pipe\x", r"\\?\GLOBALROOT\x"] {
            assert!(check_prefix(p).is_err(), "{p}");
            assert!(resolve(Path::new("C:\\"), p).is_err(), "{p}");
        }
        assert!(check_prefix("a/b.rs").is_ok() && check_prefix(r"C:\x").is_ok());
    }
    #[test]
    fn open_checks_final_path() {
        let d = std::env::temp_dir().join(format!("alethite-fence-{}", std::process::id()));
        std::fs::create_dir_all(&d).unwrap();
        std::fs::write(d.join("a.txt"), "x").unwrap();
        let root = canon_root(d.to_str().unwrap()).unwrap();
        assert!(open(&root, "a.txt").is_ok());
        assert!(open(&root, "../a.txt").is_err());
        let _ = std::fs::remove_dir_all(&d);
    }
}
