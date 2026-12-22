//! Temp folders for unit tests.
use std::path::PathBuf;
use std::sync::{PoisonError, RwLock, RwLockReadGuard, RwLockWriteGuard};

/// std hands a child every inheritable handle of the process, the pipe ends a sandbox run holds open for a moment too,
/// and a child that lives long then swallows that run's output: a test that checks such a pipe holds this lock alone, a
/// test that starts a program of its own shares it.
static SPAWN: RwLock<()> = RwLock::new(());

pub fn spawning() -> RwLockReadGuard<'static, ()> {
    SPAWN.read().unwrap_or_else(PoisonError::into_inner)
}

pub fn piped() -> RwLockWriteGuard<'static, ()> {
    SPAWN.write().unwrap_or_else(PoisonError::into_inner)
}

pub struct Tmp(pub PathBuf);

impl Drop for Tmp {
    fn drop(&mut self) {
        let _ = std::fs::remove_dir_all(&self.0);
    }
}

pub fn tmp(name: &str) -> Tmp {
    let d = std::env::temp_dir().join(format!("alethite-unit-{}-{name}", std::process::id()));
    let _ = std::fs::remove_dir_all(&d);
    std::fs::create_dir_all(&d).unwrap();
    Tmp(d)
}
