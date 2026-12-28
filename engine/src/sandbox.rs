//! One program inside a Windows AppContainer: it reads what `sandbox-grant` gave the container, writes only there, has no
//! network, and lives in a job with time, memory and process limits. Every failure to set that up means no run at all.
use crate::tools::{clean_env, collect, decode, drain, split_args, Job, Kept};
use serde::Deserialize;
use serde_json::{json, Value};
use std::collections::BTreeMap;
use std::ffi::{OsStr, OsString};
use std::io::Write;
use std::os::windows::ffi::{OsStrExt, OsStringExt};
use std::os::windows::fs::MetadataExt;
use std::os::windows::io::{AsRawHandle, FromRawHandle, OwnedHandle};
use std::path::{Component, Path, PathBuf};
use std::ptr::{null, null_mut};
use windows_sys::Win32::Foundation::{
    LocalFree, SetHandleInformation, HANDLE, HANDLE_FLAG_INHERIT, WAIT_OBJECT_0, WAIT_TIMEOUT,
};
use windows_sys::Win32::Globalization::GetOEMCP;
use windows_sys::Win32::Security::Authorization::{
    ConvertSidToStringSidW, GetNamedSecurityInfoW, SE_FILE_OBJECT,
};
use windows_sys::Win32::Security::Isolation::{
    CreateAppContainerProfile, DeleteAppContainerProfile, DeriveAppContainerSidFromAppContainerName,
};
use windows_sys::Win32::Security::{
    EqualSid, FreeSid, GetAce, GetTokenInformation, LookupAccountSidW, TokenUser,
    ACCESS_ALLOWED_ACE, ACL, DACL_SECURITY_INFORMATION, INHERITED_ACE, OWNER_SECURITY_INFORMATION,
    PSECURITY_DESCRIPTOR, PSID, SECURITY_CAPABILITIES, TOKEN_QUERY, TOKEN_USER,
};
use windows_sys::Win32::System::Pipes::CreatePipe;
use windows_sys::Win32::System::Threading::*;

const MEMORY: usize = 4 << 30;
const PROCESSES: u32 = 64;
const REPARSE_POINT: u32 = 0x400;

#[derive(Deserialize)]
pub struct GrantTask {
    work: PathBuf,
    write: Vec<String>,
}

#[derive(Deserialize)]
#[serde(rename_all = "camelCase")]
pub struct SandboxTask {
    work: PathBuf,
    command: String,
    cwd: Option<String>,
    stdin: Option<String>,
    seconds: Option<u64>,
    result_chars: Option<usize>,
    /// Folders for PATH after the sandbox's Python, before System32.
    path: Option<Vec<PathBuf>>,
    /// Variables set on top of the others.
    env: Option<BTreeMap<String, String>>,
}

/// The task of `sandbox-drop` and `sandbox-rights`.
#[derive(Deserialize)]
pub struct WorkTask {
    work: PathBuf,
}

/// A refusal as the answer that goes back.
struct No(Value);

impl<T: Into<String>> From<T> for No {
    fn from(error: T) -> No {
        No(json!({"ok": false, "error": error.into()}))
    }
}

fn refused(no: No) -> Value {
    no.0
}

/// A new profile for this sandbox alone: the container gets read and execute on `work`, and modify on the folders of `write` only.
pub fn grant(t: GrantTask) -> Value {
    try_grant(t).map_or_else(refused, |()| json!({"ok": true}))
}

pub fn run(t: SandboxTask) -> Value {
    try_run(t).unwrap_or_else(refused)
}

/// Removes the sandbox's profile (none there is fine); the files of `work` stay.
pub fn drop_profile(t: WorkTask) -> Value {
    profile_name(&t.work)
        .and_then(|name| delete_profile(&name))
        .map_err(No::from)
        .map_or_else(refused, |()| json!({"ok": true}))
}

/// Whether someone else has a right on the folder of the sandboxes or, where they are there, on `work` and its folders.
pub fn rights(t: WorkTask) -> Value {
    try_rights(t).map_or_else(refused, |()| json!({"ok": true}))
}

fn try_rights(t: WorkTask) -> Result<(), No> {
    if !t.work.is_absolute() {
        return Err("work must be an absolute path".into());
    }
    let sid = Sid::derived(&profile_name(&t.work)?)?.text()?;
    check(&t.work, &sid)
}

/// One AppContainer profile per sandbox, named after the 12 hex digits its folder ends in (`<project>-<hex>` or the hex alone):
/// with a shared SID every project's sandbox could read every other's.
fn profile_name(work: &Path) -> Result<String, String> {
    work.file_name()
        .and_then(OsStr::to_str)
        .and_then(|name| {
            let (head, id) = name.split_at_checked(name.len().checked_sub(12)?)?;
            ((head.is_empty() || head.ends_with('-'))
                && id.bytes().all(|b| matches!(b, b'0'..=b'9' | b'a'..=b'f')))
            .then(|| format!("alethite.sandbox.{id}"))
        })
        .ok_or_else(|| {
            format!(
                "the folder of work must be named by 12 lowercase hex digits, after a name and '-' or alone: {}",
                work.display()
            )
        })
}

/// Also removes the profile's folder and registry hive.
fn delete_profile(name: &str) -> Result<(), String> {
    const FILE_NOT_FOUND: i32 = 0x8007_0002_u32 as i32;
    const NOT_FOUND: i32 = 0x8007_0490_u32 as i32;
    let w = wide(name);
    // SAFETY: the name is NUL-terminated and outlives the call.
    let got = unsafe { DeleteAppContainerProfile(w.as_ptr()) };
    if got >= 0 || got == FILE_NOT_FOUND || got == NOT_FOUND {
        Ok(())
    } else {
        Err(format!(
            "cannot delete the AppContainer profile {name}: 0x{got:08X}"
        ))
    }
}

/// A folder itself, not a link or junction to one.
fn plain_dir(p: &Path) -> bool {
    std::fs::symlink_metadata(p)
        .is_ok_and(|m| m.is_dir() && m.file_attributes() & REPARSE_POINT == 0)
}

fn work_dir(work: &Path) -> Result<(), String> {
    if work.is_absolute() && plain_dir(work) {
        Ok(())
    } else {
        Err(format!(
            "work must be the absolute path of a folder: {}",
            work.display()
        ))
    }
}

fn system32() -> Result<PathBuf, String> {
    let root = std::env::var_os("SystemRoot").ok_or("SystemRoot is not set")?;
    Ok(PathBuf::from(root).join("System32"))
}

const TOOLS: [&str; 5] = ["python", "node", "php", "rust", "crates"];

fn try_grant(t: GrantTask) -> Result<(), No> {
    work_dir(&t.work)?;
    let name = profile_name(&t.work)?;
    // every name is checked before the first grant; Windows drops a trailing dot or space, so those are no plain names
    for name in &t.write {
        let plain = !name.is_empty()
            && !name.contains(['/', '\\', ':', '*', '?'])
            && !name.ends_with(['.', ' ']);
        if !plain || !plain_dir(&t.work.join(name)) {
            return Err(format!(
                "write takes names of folders directly in work, not links: {name:?}"
            )
            .into());
        }
    }
    // TEMP of the container is below it (`temp_folder`)
    if !t.write.iter().any(|w| w.eq_ignore_ascii_case("home")) {
        return Err("write must hold the folder home".into());
    }
    // the verbatim form: `GetNamedSecurityInfoW` and `icacls` stop at 260 characters on a plain path
    let work = std::fs::canonicalize(&t.work)
        .map_err(|e| format!("cannot resolve {}: {e}", t.work.display()))?;
    let made = Sid::create(&name)?;
    let sid = made.text()?;
    let icacls = system32()?.join("icacls.exe");
    let change = |dir: &Path, args: &[&str]| {
        let out = std::process::Command::new(&icacls)
            .arg(dir)
            .args(args)
            .output()
            .map_err(|e| format!("cannot start icacls: {e}"))?;
        if out.status.success() {
            Ok(())
        } else {
            Err(format!(
                "icacls failed on {}: {}",
                dir.display(),
                String::from_utf8_lossy(&out.stderr).trim()
            ))
        }
    };
    let give =
        |dir: &Path, rights: &str| change(dir, &["/grant:r", &format!("*{sid}:(OI)(CI){rights}")]);
    // the name gives the same SID as before: what an earlier grant gave it, on work or below, goes first
    let take = |p: &Path| change(p, &["/remove", &format!("*{sid}"), "/Q"]);
    let given = (|| -> Result<(), No> {
        let mut allowed = allowed()?;
        check_place(&t.work, &allowed)?;
        allowed.push(sid.clone());
        // every file and folder: the rights are checked, and the container's own taken back
        let visit = |p: &Path, shown: &Path| -> Result<(), No> {
            let rights = Rights::read(p)?;
            rights.only(shown, &allowed)?;
            if rights.grants(made.0)? {
                take(p)?;
            }
            Ok(())
        };
        walk(&work, &t.work, &visit)?;
        // the kept tools stand beside `work` while the rights are given (sandbox.py, `TOOLS` and `_aside`)
        for name in TOOLS {
            let mut aside = work.clone().into_os_string();
            aside.push(format!(".{name}"));
            if plain_dir(Path::new(&aside)) {
                walk(Path::new(&aside), &t.work.join("tools").join(name), &visit)?;
            }
        }
        give(&work, "RX")?;
        for folder in &t.write {
            // modify on what is inside, on the folder itself no delete: a program cannot take the folder away
            let dir = work.join(folder);
            give(&dir, "(IO)M")?;
            change(&dir, &["/grant", &format!("*{sid}:(RX,W)")])?;
        }
        Ok(())
    })();
    if given.is_err() {
        let _ = delete_profile(&name); // half the rights: nothing may run in it
    }
    given
}

/// The owner and the list of rights of a file or folder.
struct Rights {
    owner: PSID,
    acl: *mut ACL,
    descriptor: PSECURITY_DESCRIPTOR,
    path: PathBuf,
}
impl Rights {
    /// Fails closed: what cannot be read is an error, never an empty list. A long path needs the `\\?\` form.
    fn read(p: &Path) -> Result<Rights, String> {
        let w = wide(p);
        let mut r = Rights {
            owner: null_mut(),
            acl: null_mut(),
            descriptor: null_mut(),
            path: p.to_path_buf(),
        };
        // SAFETY: the name is NUL-terminated; `owner` and `acl` point into `descriptor`, which lives as long as `r`.
        let got = unsafe {
            GetNamedSecurityInfoW(
                w.as_ptr(),
                SE_FILE_OBJECT,
                OWNER_SECURITY_INFORMATION | DACL_SECURITY_INFORMATION,
                &mut r.owner,
                null_mut(),
                &mut r.acl,
                null_mut(),
                &mut r.descriptor,
            )
        };
        if got != 0 || r.owner.is_null() {
            return Err(format!(
                "cannot read the rights of {}: error {got}",
                p.display()
            ));
        }
        Ok(r)
    }

    /// The entries of the list; none for a folder without one (a NULL DACL).
    fn entries(&self) -> Result<Vec<*mut ACCESS_ALLOWED_ACE>, String> {
        // SAFETY: a list that is not null is a valid ACL inside `descriptor`.
        let count = if self.acl.is_null() {
            0
        } else {
            unsafe { (*self.acl).AceCount }
        };
        (0..u32::from(count))
            .map(|i| {
                let mut ace = null_mut();
                // SAFETY: as above; `ace` receives a pointer into the list.
                if unsafe { GetAce(self.acl, i, &mut ace) } == 0 {
                    return Err(os_error(&format!(
                        "reading the rights of {}",
                        self.path.display()
                    )));
                }
                Ok(ace.cast())
            })
            .collect()
    }

    /// Whether it carries a grant to `sid` of its own; an inherited one goes with its source.
    fn grants(&self, sid: PSID) -> Result<bool, String> {
        Ok(self.entries()?.into_iter().any(|ace| {
            // SAFETY: an entry of the list; type 0 is an allow entry, the only kind with this layout that a grant makes.
            unsafe {
                (*ace).Header.AceType == 0
                    && u32::from((*ace).Header.AceFlags) & INHERITED_ACE == 0
                    && EqualSid(std::ptr::addr_of_mut!((*ace).SidStart).cast(), sid) != 0
            }
        }))
    }

    /// Who besides `allowed` (SIDs as text) is let in, by name, and whether the owner is one of them.
    fn strangers(&self, allowed: &[String]) -> Result<(Vec<String>, bool), String> {
        let mut who = Vec::new();
        if self.acl.is_null() {
            who.push("Everyone".to_owned()); // no list at all lets everybody in
        }
        for ace in self.entries()? {
            // SAFETY: every entry begins with this header.
            let kind = unsafe { (*ace).Header.AceType };
            let name = match kind {
                1 | 6 | 10 | 12 => continue, // the kinds that deny
                // allow and allow with a condition: the same layout, the SID begins at `SidStart`
                0 | 9 => {
                    // SAFETY: an entry of one of these two kinds holds a SID there.
                    let sid: PSID = unsafe { std::ptr::addr_of_mut!((*ace).SidStart).cast() };
                    if allowed.contains(&sid_text(sid)?) {
                        continue;
                    }
                    account(sid)?
                }
                _ => format!("an allow entry of type {kind}"),
            };
            if !who.contains(&name) {
                who.push(name);
            }
        }
        let owner = !allowed.contains(&sid_text(self.owner)?);
        if owner {
            let name = account(self.owner)?;
            if !who.contains(&name) {
                who.push(name);
            }
        }
        Ok((who, owner))
    }

    /// Refuses when anybody else is let in; `shown` is the path as the caller knows it.
    fn only(&self, shown: &Path, allowed: &[String]) -> Result<(), No> {
        let (who, owner) = self.strangers(allowed)?;
        if who.is_empty() {
            return Ok(());
        }
        let error = format!(
            "others have access to {}: {}",
            shown.display(),
            who.join(", ")
        );
        Err(No(
            json!({"ok": false, "error": error, "rights": {"path": shown, "who": who, "owner": owner}}),
        ))
    }
}

impl Drop for Rights {
    fn drop(&mut self) {
        // SAFETY: the descriptor is null or came from GetNamedSecurityInfoW; freed once.
        unsafe { LocalFree(self.descriptor) };
    }
}

/// Who may hold a right on a sandbox: the current user, SYSTEM, Administrators, OWNER RIGHTS and CREATOR OWNER.
fn allowed() -> Result<Vec<String>, String> {
    let mut token: HANDLE = null_mut();
    // SAFETY: the pseudo handle of this process is always good; `token` receives a new handle.
    if unsafe { OpenProcessToken(GetCurrentProcess(), TOKEN_QUERY, &mut token) } == 0 {
        return Err(os_error("OpenProcessToken"));
    }
    // SAFETY: the handle is new and ours.
    let token = unsafe { OwnedHandle::from_raw_handle(token) };
    let mut buf = [0u64; 32]; // TOKEN_USER and the longest SID (68 bytes), aligned
    let mut len = 0;
    // SAFETY: the buffer is passed with its size in bytes.
    let got = unsafe {
        GetTokenInformation(
            token.as_raw_handle(),
            TokenUser,
            buf.as_mut_ptr().cast(),
            std::mem::size_of_val(&buf) as u32,
            &mut len,
        )
    };
    if got == 0 {
        return Err(os_error("GetTokenInformation"));
    }
    // SAFETY: on success the buffer begins with a TOKEN_USER whose SID lies in the same buffer.
    let user = sid_text(unsafe { (*buf.as_ptr().cast::<TOKEN_USER>()).User.Sid })?;
    let known = ["S-1-5-18", "S-1-5-32-544", "S-1-3-4", "S-1-3-0"];
    Ok(known.map(str::to_owned).into_iter().chain([user]).collect())
}

fn sid_text(sid: PSID) -> Result<String, String> {
    let mut p: *mut u16 = null_mut();
    // SAFETY: `sid` is a valid SID; `p` receives a string that is freed below.
    if unsafe { ConvertSidToStringSidW(sid, &mut p) } == 0 {
        return Err(os_error("ConvertSidToStringSid"));
    }
    // SAFETY: `p` is NUL-terminated, read up to the NUL and freed once.
    unsafe {
        let len = (0..).take_while(|&i| *p.add(i) != 0).count();
        let s = OsString::from_wide(std::slice::from_raw_parts(p, len));
        LocalFree(p.cast());
        Ok(s.to_string_lossy().into_owned())
    }
}

/// `DOMAIN\name` of the SID, or its text when Windows knows no name.
fn account(sid: PSID) -> Result<String, String> {
    let (mut name, mut domain) = ([0u16; 512], [0u16; 512]);
    let (mut name_len, mut domain_len, mut kind) = (512u32, 512u32, 0);
    // SAFETY: both buffers are passed with their sizes in characters.
    let got = unsafe {
        LookupAccountSidW(
            null(),
            sid,
            name.as_mut_ptr(),
            &mut name_len,
            domain.as_mut_ptr(),
            &mut domain_len,
            &mut kind,
        )
    };
    if got == 0 {
        return sid_text(sid);
    }
    let text = |b: &[u16], len: u32| String::from_utf16_lossy(&b[..len as usize]);
    let (name, domain) = (text(&name, name_len), text(&domain, domain_len));
    Ok(if domain.is_empty() {
        name
    } else {
        format!(r"{domain}\{name}")
    })
}

/// The folder of the sandboxes, the one above `work`: itself no link (it could be turned elsewhere), and closed to others.
fn check_place(work: &Path, allowed: &[String]) -> Result<(), No> {
    let place = work.parent().ok_or("work has no folder above it")?;
    if !plain_dir(place) {
        return Err(format!(
            "the folder of the sandboxes must be a folder itself, not a link or junction: {}",
            place.display()
        )
        .into());
    }
    let real = std::fs::canonicalize(place)
        .map_err(|e| format!("cannot resolve {}: {e}", place.display()))?;
    Rights::read(&real)?.only(place, allowed)
}

/// What is looked at before a program starts: the place, `work` and the folders directly in it (a program of the project
/// may make files with rights of their own while it runs; the whole tree is checked by each `sandbox-grant`).
fn check(work: &Path, sandbox: &str) -> Result<(), No> {
    let mut allowed = allowed()?;
    check_place(work, &allowed)?;
    match std::fs::symlink_metadata(work) {
        Err(e) if e.kind() == std::io::ErrorKind::NotFound => return Ok(()),
        _ => work_dir(work)?,
    }
    allowed.push(sandbox.to_owned());
    let real = std::fs::canonicalize(work)
        .map_err(|e| format!("cannot resolve {}: {e}", work.display()))?;
    Rights::read(&real)?.only(work, &allowed)?;
    let bad = |e: std::io::Error| format!("cannot list {}: {e}", work.display());
    for e in std::fs::read_dir(&real).map_err(bad)? {
        let e = e.map_err(bad)?;
        let m = e.metadata().map_err(bad)?;
        if m.is_dir() && m.file_attributes() & REPARSE_POINT == 0 {
            Rights::read(&e.path())?.only(&work.join(e.file_name()), &allowed)?;
        }
    }
    Ok(())
}

/// Calls `visit` on `root` and on every file and folder below, a folder before what is in it, with the path as it is read
/// and as the caller knows it (`shown` for `root`). Links are not followed (`icacls /T` follows them, round and round
/// when one leads up). With a list, not by recursion: a program can nest more folders than the stack holds.
fn walk(
    root: &Path,
    shown: &Path,
    visit: &impl Fn(&Path, &Path) -> Result<(), No>,
) -> Result<(), No> {
    let mut todo = vec![root.to_path_buf()];
    while let Some(p) = todo.pop() {
        match p.strip_prefix(root) {
            Ok(rest) if !rest.as_os_str().is_empty() => visit(&p, &shown.join(rest))?,
            _ => visit(&p, shown)?,
        }
        if !plain_dir(&p) {
            continue;
        }
        let bad = |e: std::io::Error| format!("cannot list {}: {e}", p.display());
        for e in std::fs::read_dir(&p).map_err(bad)? {
            let e = e.map_err(bad)?;
            if e.metadata().map_err(bad)?.file_attributes() & REPARSE_POINT == 0 {
                todo.push(e.path());
            }
        }
    }
    Ok(())
}

fn wide(s: impl AsRef<OsStr>) -> Vec<u16> {
    s.as_ref().encode_wide().chain([0]).collect()
}

fn os_error(what: &str) -> String {
    format!("{what} failed: {}", std::io::Error::last_os_error())
}

/// The container's SID, freed on drop.
struct Sid(PSID);

impl Sid {
    /// Creates the profile anew: whatever an earlier run left in its folder and registry hive goes with the old one.
    fn create(name: &str) -> Result<Sid, String> {
        let w = wide(name);
        let mut tries = 0;
        loop {
            let mut sid: PSID = null_mut();
            let made = delete_profile(name).and_then(|()| {
                // SAFETY: the strings are NUL-terminated and outlive the call; `sid` receives a SID that `Sid` frees.
                let got = unsafe {
                    CreateAppContainerProfile(
                        w.as_ptr(),
                        w.as_ptr(),
                        w.as_ptr(),
                        null(),
                        0,
                        &mut sid,
                    )
                };
                (got >= 0 && !sid.is_null())
                    .then_some(())
                    .ok_or_else(|| format!("cannot create the AppContainer profile: 0x{got:08X}"))
            });
            tries += 1;
            match made {
                Ok(()) => return Ok(Sid(sid)),
                Err(why) if tries == 20 => return Err(why),
                // profiles made at once can fail (0x8000FFFF) until one of the calls is through
                Err(_) => std::thread::sleep(std::time::Duration::from_millis(100)),
            }
        }
    }

    /// The SID of a profile that `sandbox-grant` made; a run makes none.
    fn existing(name: &str) -> Result<Sid, String> {
        // Windows keeps this folder for as long as the profile is there
        let made = std::env::var_os("LOCALAPPDATA").is_some_and(|local| {
            PathBuf::from(local)
                .join("Packages")
                .join(name)
                .join("AC")
                .is_dir()
        });
        if !made {
            return Err("the sandbox is not made yet: run sandbox-grant first".into());
        }
        Sid::derived(name)
    }

    /// The SID that goes with the name, whether the profile is there or not.
    fn derived(name: &str) -> Result<Sid, String> {
        let w = wide(name);
        let mut sid: PSID = null_mut();
        // SAFETY: the name is NUL-terminated; `sid` receives a SID that `Sid` frees.
        let got = unsafe { DeriveAppContainerSidFromAppContainerName(w.as_ptr(), &mut sid) };
        if got < 0 || sid.is_null() {
            return Err(format!("cannot read the AppContainer SID: 0x{got:08X}"));
        }
        Ok(Sid(sid))
    }

    fn text(&self) -> Result<String, String> {
        sid_text(self.0)
    }
}

impl Drop for Sid {
    fn drop(&mut self) {
        // SAFETY: the SID came from the profile calls, which ask for FreeSid; freed once.
        unsafe { FreeSid(self.0) };
    }
}

/// A process attribute list in a buffer of its own; what `set` points to must outlive the CreateProcess call.
struct Attributes(Vec<u64>);

impl Attributes {
    fn new(count: u32) -> Result<Attributes, String> {
        let mut size = 0;
        // SAFETY: the first call only reports the size; the second initializes a buffer of that size, aligned as u64.
        unsafe {
            InitializeProcThreadAttributeList(null_mut(), count, 0, &mut size);
            let mut buf = vec![0u64; size.div_ceil(8)];
            if InitializeProcThreadAttributeList(buf.as_mut_ptr().cast(), count, 0, &mut size) == 0
            {
                return Err(os_error("InitializeProcThreadAttributeList"));
            }
            Ok(Attributes(buf))
        }
    }

    fn ptr(&mut self) -> LPPROC_THREAD_ATTRIBUTE_LIST {
        self.0.as_mut_ptr().cast()
    }

    fn set<T>(&mut self, attribute: u32, value: &[T]) -> Result<(), String> {
        // SAFETY: the list is initialized; the pointer and the byte size describe `value`.
        let ok = unsafe {
            UpdateProcThreadAttribute(
                self.ptr(),
                0,
                attribute as usize,
                value.as_ptr().cast(),
                std::mem::size_of_val(value),
                null_mut(),
                null(),
            )
        };
        (ok != 0)
            .then_some(())
            .ok_or_else(|| os_error("UpdateProcThreadAttribute"))
    }
}

impl Drop for Attributes {
    fn drop(&mut self) {
        // SAFETY: a list exists only after a successful initialization.
        unsafe { DeleteProcThreadAttributeList(self.ptr()) };
    }
}

/// A pipe as (read end, write end), neither inheritable.
fn pipe() -> Result<(OwnedHandle, OwnedHandle), String> {
    let (mut r, mut w): (HANDLE, HANDLE) = (null_mut(), null_mut());
    // SAFETY: on success both handles are new and owned by nothing else.
    unsafe {
        if CreatePipe(&mut r, &mut w, null(), 0) == 0 {
            return Err(os_error("CreatePipe"));
        }
        Ok((
            OwnedHandle::from_raw_handle(r),
            OwnedHandle::from_raw_handle(w),
        ))
    }
}

fn inheritable(h: &OwnedHandle) -> Result<(), String> {
    // SAFETY: the handle is open.
    let ok = unsafe {
        SetHandleInformation(h.as_raw_handle(), HANDLE_FLAG_INHERIT, HANDLE_FLAG_INHERIT)
    };
    (ok != 0)
        .then_some(())
        .ok_or_else(|| os_error("SetHandleInformation"))
}

/// Windows gives a container TEMP and TMP below `LOCALAPPDATA\Packages\<profile>\AC`, whatever the block says, and does
/// not make the folder. One level at a time: a program of an earlier run may have left a link there.
/// TEMP being below `home`, `home` has to be in the `write` of `sandbox-grant`.
fn temp_folder(work: &Path, profile: &str) -> Result<(), String> {
    let mut p = work.to_path_buf();
    for part in ["home", "Packages", profile, "AC", "Temp"] {
        p.push(part);
        let _ = std::fs::create_dir(&p); // there already is fine, `plain_dir` judges
        if !plain_dir(&p) {
            return Err(format!("cannot make the temp folder: {}", p.display()));
        }
    }
    Ok(())
}

/// The variables that say where a program looks and writes: a task does not set them.
const OURS: &[&str] = &[
    "PATH",
    "TEMP",
    "TMP",
    "USERPROFILE",
    "HOME",
    "APPDATA",
    "LOCALAPPDATA",
];

/// The host's variables that `clean_env` keeps, with the user's folders moved into the copy, then what the task adds.
fn environment(
    work: &Path,
    folders: &[PathBuf],
    vars: &BTreeMap<String, String>,
) -> Result<Vec<(OsString, OsString)>, String> {
    let mut c = std::process::Command::new("unused");
    clean_env(&mut c);
    let system = system32()?;
    let mut path = OsString::from(work.join(r"tools\python"));
    for dir in folders {
        // a `;` or a NUL would turn one folder into another entry, or cut the block
        let text = dir.as_os_str().to_string_lossy();
        if !dir.is_absolute() || text.contains([';', '\0']) {
            return Err(format!("path takes absolute folders without ';': {dir:?}"));
        }
    }
    let own = [system.clone(), system.join(r"WindowsPowerShell\v1.0")];
    for dir in folders.iter().chain(&own) {
        path.push(";");
        path.push(dir);
    }
    if let Some(old) = std::env::var_os("PATH") {
        path.push(";");
        path.push(old);
    }
    c.env("PATH", path).env("PYTHONUTF8", "1");
    // they point at the host's Python, which the container cannot read
    c.env_remove("PYTHONHOME").env_remove("PYTHONPATH");
    for name in ["TEMP", "TMP"] {
        c.env(name, work.join("tmp"));
    }
    for name in ["USERPROFILE", "HOME", "APPDATA", "LOCALAPPDATA"] {
        c.env(name, work.join("home"));
    }
    for (name, value) in vars {
        if name.is_empty() || name.contains(['=', '\0']) || value.contains('\0') {
            return Err(format!("env holds no variable: {name:?}"));
        }
        if OURS.iter().any(|ours| name.eq_ignore_ascii_case(ours)) {
            return Err(format!("env may not set {name}: the sandbox sets it"));
        }
        c.env(name, value);
    }
    // std keeps them sorted without regard to case, as an environment block wants
    Ok(c.get_envs()
        .filter_map(|(k, v)| Some((k.to_owned(), v?.to_owned())))
        .collect())
}

/// The extensions a name of a program is taken to end in; after any other dot the name goes on (`python3.11`).
const EXTENSIONS: &[&str] = &["exe", "com", "cmd", "bat", "ps1", "vbs", "js", "wsf", "py"];

/// The program file of `arg0`: a name with a folder is below `cwd`, a bare one is looked up on the sandbox PATH.
fn program(arg0: &str, cwd: &Path, path: &OsStr) -> Result<PathBuf, String> {
    let find = |name: String| {
        if arg0.contains(['/', '\\', ':']) {
            Some(cwd.join(name)).filter(|p| p.is_file())
        } else {
            std::env::split_paths(path)
                .filter(|d| d.is_absolute())
                .map(|d| d.join(&name))
                .find(|p| p.is_file())
        }
    };
    let ext = Path::new(arg0)
        .extension()
        .map(|e| e.to_string_lossy().to_ascii_lowercase())
        .filter(|e| EXTENSIONS.contains(&e.as_str()));
    let found = match ext {
        Some(_) => find(arg0.to_owned()),
        None => find(format!("{arg0}.exe")),
    };
    let script = match (&ext, &found) {
        (Some(e), Some(_)) => e != "exe" && e != "com",
        (None, None) => ["cmd", "bat"]
            .iter()
            .any(|e| find(format!("{arg0}.{e}")).is_some()),
        _ => false,
    };
    if script {
        return Err(format!(
            "cannot start {arg0}: only an .exe or .com is started directly; for a .cmd or .bat script use cmd /c {arg0}"
        ));
    }
    found.ok_or_else(|| format!("cannot find {arg0}: no such program in the sandbox"))
}

/// What the container may do beyond reading what it was given: nothing, so no network and no user folders.
fn capabilities(sid: PSID) -> SECURITY_CAPABILITIES {
    SECURITY_CAPABILITIES {
        AppContainerSid: sid,
        Capabilities: null_mut(),
        CapabilityCount: 0,
        Reserved: 0,
    }
}

/// Waits `millis` at most: whether the time ran out, and the exit code (-1 then).
fn wait(process: HANDLE, millis: u32) -> Result<(bool, i32), String> {
    // SAFETY: a handle that is not open only makes the call fail.
    match unsafe { WaitForSingleObject(process, millis) } {
        WAIT_TIMEOUT => Ok((true, -1)),
        WAIT_OBJECT_0 => {
            let mut code = 0;
            // SAFETY: the process handle is open and `code` is a u32.
            if unsafe { GetExitCodeProcess(process, &mut code) } == 0 {
                return Err(os_error("reading the exit code"));
            }
            Ok((false, code as i32))
        }
        _ => Err(os_error("waiting for the program")),
    }
}

fn try_run(t: SandboxTask) -> Result<Value, No> {
    work_dir(&t.work)?;
    let name = profile_name(&t.work)?;
    let asked = t.cwd.unwrap_or_default();
    let cwd = Path::new(&asked);
    let below = cwd
        .components()
        .all(|c| matches!(c, Component::Normal(_) | Component::CurDir));
    let dir: PathBuf = t.work.components().chain(cwd.components()).collect();
    // a junction inside the copy may lead out of it
    let real = |p: &Path| std::fs::canonicalize(p).ok();
    let inside = below
        && dir.is_dir()
        && real(&dir)
            .zip(real(&t.work))
            .is_some_and(|(d, w)| d.starts_with(w));
    if !inside {
        return Err(format!("cwd must be a folder inside work: {asked:?}").into());
    }
    // Windows would cut the line at a NUL, and reads a leading space as an empty program name
    let command = t.command.trim_start();
    if command.contains('\0') {
        return Err("command holds a NUL character".into());
    }
    let argv = split_args(command)
        .filter(|a| !a.is_empty() && !command.is_empty())
        .ok_or("cannot split the command into arguments")?;
    let env = environment(
        &t.work,
        &t.path.unwrap_or_default(),
        &t.env.unwrap_or_default(),
    )?;
    let path = env
        .iter()
        .find(|(k, _)| k.eq_ignore_ascii_case("PATH"))
        .map(|(_, v)| v.as_os_str())
        .unwrap_or_default();
    let prog = program(&argv[0], &dir, path)?;
    let sid = Sid::existing(&name)?;
    check(&t.work, &sid.text()?)?;
    temp_folder(&t.work, &name)?;
    let mut block: Vec<u16> = Vec::new();
    for (k, v) in &env {
        block.extend(k.encode_wide());
        block.push(u16::from(b'='));
        block.extend(v.encode_wide());
        block.push(0);
    }
    block.push(0);

    let job =
        Job::limited(MEMORY, PROCESSES).ok_or("cannot set up a job object with its limits")?;
    let (child_in, our_in) = pipe()?;
    let (our_out, child_out) = pipe()?;
    let (our_err, child_err) = pipe()?;
    let ends = [&child_in, &child_out, &child_err];
    ends.into_iter().try_for_each(inheritable)?;
    let handles: [HANDLE; 3] = ends.map(|h| h.as_raw_handle());
    let capabilities = [capabilities(sid.0)];
    let mut attributes = Attributes::new(2)?;
    attributes.set(PROC_THREAD_ATTRIBUTE_SECURITY_CAPABILITIES, &capabilities)?;
    attributes.set(PROC_THREAD_ATTRIBUTE_HANDLE_LIST, &handles)?;

    let app = wide(&prog);
    let mut line = wide(command); // the program reads its arguments as they were written
    let at = wide(&dir);
    // SAFETY: two plain C structs for which all zeroes is valid.
    let (mut start, mut info): (STARTUPINFOEXW, PROCESS_INFORMATION) =
        unsafe { (std::mem::zeroed(), std::mem::zeroed()) };
    start.StartupInfo.cb = std::mem::size_of::<STARTUPINFOEXW>() as u32;
    start.StartupInfo.dwFlags = STARTF_USESTDHANDLES;
    start.StartupInfo.hStdInput = handles[0];
    start.StartupInfo.hStdOutput = handles[1];
    start.StartupInfo.hStdError = handles[2];
    start.lpAttributeList = attributes.ptr();
    // SAFETY: every pointer is to a NUL-terminated buffer or a struct that lives past the call, and so do the SID and
    // the handle array the attribute list points to.
    let made = unsafe {
        CreateProcessW(
            app.as_ptr(),
            line.as_mut_ptr(),
            null(),
            null(),
            1,
            CREATE_SUSPENDED
                | CREATE_NO_WINDOW
                | CREATE_UNICODE_ENVIRONMENT
                | EXTENDED_STARTUPINFO_PRESENT,
            block.as_ptr().cast(),
            at.as_ptr(),
            // a pointer to the whole struct: Windows reads past `StartupInfo`
            (&start as *const STARTUPINFOEXW).cast(),
            &mut info,
        )
    };
    if made == 0 {
        return Err(os_error(&format!("starting {} in the sandbox", argv[0])).into());
    }
    // SAFETY: CreateProcessW succeeded, so both handles are new and ours.
    let (process, thread) = unsafe {
        (
            OwnedHandle::from_raw_handle(info.hProcess),
            OwnedHandle::from_raw_handle(info.hThread),
        )
    };
    // still suspended: it runs in the job from its first instruction or never
    // SAFETY: the thread handle is open.
    let started = job.assign(process.as_raw_handle())
        && unsafe { ResumeThread(thread.as_raw_handle()) } != u32::MAX;
    if !started {
        let why = os_error("putting the program in its job");
        // SAFETY: the process handle is open.
        unsafe { TerminateProcess(process.as_raw_handle(), 1) };
        return Err(why.into());
    }
    drop((child_in, child_out, child_err)); // or the pipes never end

    let (out, err) = (
        drain(std::fs::File::from(our_out)),
        drain(std::fs::File::from(our_err)),
    );
    let input = t.stdin.unwrap_or_default().into_bytes();
    std::thread::spawn(move || {
        // a program that does not read its input breaks the pipe, which is its right
        let _ = std::fs::File::from(our_in).write_all(&input);
    });
    let millis = t.seconds.unwrap_or(120).clamp(1, 600) as u32 * 1000;
    let ended = wait(process.as_raw_handle(), millis);
    job.kill(); // the program, or what it left running
    drop(job);
    let (killed, exit) = ended?;
    let [Some(out), Some(err)] = collect([out, err]) else {
        return Err("the output was lost: a pipe stayed open after the program ended".into());
    };
    let max = t.result_chars.unwrap_or(20_000).clamp(200, 200_000) - 64;
    // SAFETY: no arguments, no state.
    let page = unsafe { GetOEMCP() };
    let get = |b: Kept| b.text(max, |b| decode(b, page));
    Ok(json!({"ok": true, "exit": exit, "killed": killed, "stdout": get(out), "stderr": get(err)}))
}

#[cfg(test)]
mod tests {
    use super::*;
    use crate::testutil::{piped, spawning, tmp, Tmp};
    use serde_json::{json, Value};
    use std::path::{Path, PathBuf};
    use std::sync::atomic::{AtomicU16, Ordering};
    use std::time::{Duration, Instant};

    const WRITE: [&str; 4] = ["repo", "tmp", "home", "scenarios"];

    /// A temp folder whose profile goes with it, a failed test included.
    struct Made {
        work: PathBuf,
        tmp: Tmp,
    }

    impl Drop for Made {
        fn drop(&mut self) {
            forget(&self.work);
        }
    }

    fn folders(name: &str) -> (Made, PathBuf) {
        static NEXT: AtomicU16 = AtomicU16::new(0);
        let t = tmp(name);
        let id = format!(
            "{:08x}{:04x}",
            std::process::id(),
            NEXT.fetch_add(1, Ordering::Relaxed)
        );
        let work = t.0.join(id);
        close(&t.0); // whatever TEMP of this computer lets in
        for d in WRITE.iter().chain(&["tools"]) {
            std::fs::create_dir_all(work.join(d)).unwrap();
        }
        let made = Made {
            work: work.clone(),
            tmp: t,
        };
        (made, work)
    }

    fn give(work: &Path, write: &[&str]) -> Value {
        let _starts = spawning(); // icacls
        grant(serde_json::from_value(json!({"work": work, "write": write})).unwrap())
    }

    fn forget(work: &Path) -> Value {
        drop_profile(serde_json::from_value(json!({"work": work})).unwrap())
    }

    fn id(work: &Path) -> &str {
        work.file_name().unwrap().to_str().unwrap()
    }

    /// The folder Windows keeps for the profile of `work`.
    fn profile_folder(work: &Path) -> PathBuf {
        PathBuf::from(std::env::var_os("LOCALAPPDATA").unwrap())
            .join("Packages")
            .join(format!("alethite.sandbox.{}", id(work)))
    }

    fn sandbox(name: &str) -> (Made, PathBuf) {
        let (t, work) = folders(name);
        assert_eq!(give(&work, &WRITE), json!({"ok": true}));
        (t, work)
    }

    fn go(work: &Path, mut task: Value) -> Value {
        task["work"] = json!(work);
        let _alone = piped();
        run(serde_json::from_value(task).unwrap())
    }

    fn sh(work: &Path, command: &str) -> Value {
        let v = go(work, json!({"command": command}));
        assert_eq!(v["ok"], true, "{v}");
        v
    }

    fn ps(script: &str) -> String {
        format!("powershell.exe -NoProfile -Command \"{script}\"")
    }

    fn text(v: &Value, k: &str) -> String {
        v[k].as_str().unwrap_or_else(|| panic!("{v}")).to_owned()
    }

    fn host(program: &str, args: &[&OsStr]) -> std::process::Output {
        let _starts = spawning();
        std::process::Command::new(program)
            .args(args)
            .output()
            .unwrap()
    }

    fn junction(link: &Path, to: &Path) {
        let args = ["/c", "mklink", "/J"].map(OsStr::new);
        let made = host(
            "cmd.exe",
            &[&args[..], &[link.as_os_str(), to.as_os_str()]].concat(),
        );
        assert!(made.status.success(), "{made:?}");
    }

    /// Runs `command` through cmd, which prints its exit code last: an output without that line was lost or cut short and
    /// shows nothing by what it does not hold. Gives the exit code and the output.
    fn marked(work: &Path, command: &str) -> (i32, String) {
        let v = sh(
            work,
            &format!("cmd.exe /v:on /c {command} & echo end !errorlevel!"),
        );
        let out = text(&v, "stdout");
        let code = out
            .lines()
            .last()
            .and_then(|l| l.strip_prefix("end "))
            .and_then(|c| c.trim().parse().ok());
        (code.unwrap_or_else(|| panic!("no end marker: {v}")), out)
    }

    #[test]
    fn writes_only_inside_the_copy() {
        let (t, work) = sandbox("sb-write");
        std::fs::write(work.join("t.py"), "keep").unwrap();
        for d in WRITE {
            let v = sh(&work, &format!(r"cmd.exe /c echo x> {d}\a.txt"));
            assert_eq!(v["exit"], 0, "{d}: {v}");
            assert!(work.join(d).join("a.txt").is_file(), "{d}");
        }
        for target in [r"..\out.txt", r"tools\b.txt", "new.txt", "t.py"] {
            let v = sh(&work, &format!("cmd.exe /c echo x> {target}"));
            assert_ne!(v["exit"], 0, "{target}: {v}");
        }
        assert!(!t.tmp.0.join("out.txt").exists());
        assert!(!work.join("tools").join("b.txt").exists());
        assert!(!work.join("new.txt").exists());
        assert_eq!(std::fs::read_to_string(work.join("t.py")).unwrap(), "keep");
    }

    #[test]
    fn cannot_read_outside_the_copy() {
        let (t, work) = sandbox("sb-read");
        std::fs::write(t.tmp.0.join("secret.txt"), "kiwi").unwrap();
        std::fs::write(work.join("repo").join("own.txt"), "mango").unwrap();
        let v = sh(&work, r"cmd.exe /c type repo\own.txt");
        assert!(text(&v, "stdout").contains("mango"), "{v}");
        let (code, out) = marked(&work, r"type ..\secret.txt");
        assert!(code != 0 && !out.contains("kiwi"), "{code} {out}");
    }

    #[test]
    fn a_junction_in_the_copy_opens_nothing() {
        let (t, work) = folders("sb-junction");
        let outside = t.tmp.0.join("outside");
        std::fs::create_dir(&outside).unwrap();
        std::fs::write(outside.join("secret.txt"), "kiwi").unwrap();
        junction(&work.join("repo").join("link"), &outside);
        assert_eq!(give(&work, &WRITE), json!({"ok": true}));
        // control: outside the container the link leads to the file
        let through = work.join(r"repo\link\secret.txt");
        let args = [OsStr::new("/c"), OsStr::new("type"), through.as_os_str()];
        assert!(String::from_utf8_lossy(&host("cmd.exe", &args).stdout).contains("kiwi"));
        let (code, out) = marked(&work, r"type repo\link\secret.txt");
        assert!(code != 0 && !out.contains("kiwi"), "{code} {out}");
        // a redirect that fails sets no !errorlevel!, only the exit code of a plain `cmd /c`
        let v = sh(&work, r"cmd.exe /c echo x> repo\link\in.txt");
        assert_ne!(v["exit"], 0, "{v}");
        assert!(!outside.join("in.txt").exists());
        let v = go(
            &work,
            json!({"command": "cmd.exe /c cd", "cwd": r"repo\link"}),
        );
        assert_eq!(v["ok"], false, "{v}");
    }

    #[test]
    fn grant_refuses_anything_but_plain_folders_of_work() {
        let (t, work) = folders("sb-grant");
        std::fs::write(work.join("file"), "").unwrap();
        junction(&work.join("link"), &t.tmp.0);
        let granted = || {
            let o = host("icacls.exe", &[work.as_os_str()]);
            let s = String::from_utf8_lossy(&o.stdout).to_lowercase();
            s.contains("s-1-15-2-") || s.contains("alethite.sandbox")
        };
        for bad in [
            "", ".", "..", r"repo\x", "repo/x", "C:repo", r"C:\", "repo.", "repo ", "none", "file",
            "link",
        ] {
            let v = give(&work, &["home", bad]);
            assert_eq!(v["ok"], false, "{bad:?}: {v}");
        }
        assert_eq!(give(Path::new("work"), &[])["ok"], false);
        assert!(!granted(), "a refused grant granted something");
        assert_eq!(give(&work, &WRITE), json!({"ok": true}));
        assert!(granted());
    }

    /// Loopback is closed to a container even with `internetClient`, so no connect test can show that there is no
    /// capability: this one looks at what `CreateProcessW` is given.
    #[test]
    fn the_container_is_given_no_capabilities() {
        let c = capabilities(null_mut());
        assert_eq!((c.CapabilityCount, c.Capabilities.is_null()), (0, true));
    }

    #[test]
    fn cannot_reach_the_network() {
        let (_t, work) = sandbox("sb-net");
        let l = std::net::TcpListener::bind("127.0.0.1:0").unwrap();
        l.set_nonblocking(true).unwrap();
        let line = format!(
            "curl.exe -s -m 1 http://127.0.0.1:{}/",
            l.local_addr().unwrap().port()
        );
        let accepted = || {
            let end = Instant::now() + Duration::from_secs(3);
            while Instant::now() < end {
                if l.accept().is_ok() {
                    return true;
                }
                std::thread::sleep(Duration::from_millis(50));
            }
            false
        };
        // control: the same line outside the container connects. It is short on purpose: a host process started by std
        // inherits any pipe a parallel test's sandbox has open at that moment, and a long one would swallow its output
        let words: Vec<&OsStr> = line.split(' ').map(OsStr::new).collect();
        host("curl.exe", &words[1..]);
        assert!(accepted());
        // the same program starts and works inside: the refusal below is not a curl that cannot run
        let v = sh(&work, "curl.exe --version");
        assert!(
            v["exit"] == 0 && text(&v, "stdout").starts_with("curl "),
            "{v}"
        );
        let (code, out) = marked(&work, &line);
        assert!(!accepted(), "{out}");
        assert_ne!(code, 0, "{out}");
    }

    #[test]
    fn a_time_limit_ends_the_whole_tree() {
        let (_t, work) = sandbox("sb-time");
        // a copy of cmd.exe under a name of its own, so the process list tells the child apart
        let name = format!("sb-child-{}.exe", std::process::id());
        std::fs::copy(
            system32().unwrap().join("cmd.exe"),
            work.join("tools").join(&name),
        )
        .unwrap();
        let forever = "for /l %i in (1,0,2) do @rem";
        let command = format!(
            r#"cmd.exe /c echo start& start /b tools\{name} /c "echo x>repo\child.txt& {forever}" & {forever}"#
        );
        let began = Instant::now();
        let v = go(&work, json!({"command": command, "seconds": 5}));
        assert!(began.elapsed() < Duration::from_secs(10), "{v}");
        assert_eq!(v["killed"], true, "{v}");
        assert!(text(&v, "stdout").contains("start"), "{v}");
        assert!(
            work.join("repo").join("child.txt").is_file(),
            "no child: {v}"
        );
        // the whole list, so this process in it shows that the listing worked; CSV does not shorten names
        let list = host("tasklist.exe", &["/NH", "/FO", "CSV"].map(OsStr::new));
        let out = String::from_utf8_lossy(&list.stdout);
        assert!(
            list.status.success() && out.contains(&format!("\"{}\"", std::process::id())),
            "{list:?}"
        );
        assert!(!out.contains(&name), "the child is still running");
    }

    #[test]
    fn long_output_is_cut() {
        let (_t, work) = sandbox("sb-long");
        let script = "$s = 'x' * 1MB; [Console]::Out.Write('BEGIN'); \
            1..50 | ForEach-Object { [Console]::Out.Write($s) }; [Console]::Out.Write('END')";
        let v = go(&work, json!({"command": ps(script), "resultChars": 2000}));
        let out = text(&v, "stdout");
        assert!(out.chars().count() <= 2000, "{}", out.len());
        assert!(out.starts_with("BEGIN") && out.ends_with("END"), "{out}");
    }

    #[test]
    fn stdin_reaches_the_program() {
        let (_t, work) = sandbox("sb-stdin");
        let v = go(
            &work,
            json!({"command": "cmd.exe /c findstr .", "stdin": "papaya\r\n"}),
        );
        assert!(text(&v, "stdout").contains("papaya"), "{v}");
    }

    #[test]
    fn a_failed_wait_is_no_result() {
        assert!(wait(null_mut(), 0).is_err());
    }

    #[test]
    fn exit_code_comes_back() {
        let (_t, work) = sandbox("sb-exit");
        let v = sh(&work, "cmd.exe /c exit 7");
        assert_eq!(
            (&v["exit"], &v["killed"]),
            (&json!(7), &json!(false)),
            "{v}"
        );
    }

    #[test]
    fn a_folder_is_named_by_hex_alone_or_after_a_name() {
        for name in ["0123456789ab", "мой_проект-0123456789ab"] {
            let got = profile_name(&Path::new(r"C:\x").join(name));
            assert_eq!(got.as_deref(), Ok("alethite.sandbox.0123456789ab"));
        }
        for name in [
            "a0123456789ab",
            "x-0123456789AB",
            "x-0123456789a",
            "ююююююю",
        ] {
            assert!(
                profile_name(&Path::new(r"C:\x").join(name)).is_err(),
                "{name}"
            );
        }
    }

    #[test]
    fn a_program_cannot_delete_the_folders_it_writes_to() {
        let (_t, work) = sandbox("sb-keep");
        for folder in WRITE {
            let v = sh(&work, &format!("cmd.exe /c rmdir {folder}"));
            assert!(work.join(folder).is_dir(), "{folder}: {v}");
        }
        // control: what is inside is made and deleted (files: the real test in Python, cmd's `del` is refused in a container)
        let v = sh(&work, r"cmd.exe /c mkdir tmp\d && rmdir tmp\d");
        assert_eq!(v["exit"], 0, "{v}");
        assert!(!work.join(r"tmp\d").exists(), "{v}");
    }

    #[test]
    fn a_new_grant_takes_the_old_rights_away() {
        let (_t, work) = sandbox("sb-regrant");
        let deep = work.join(r"tools\deep");
        std::fs::create_dir(&deep).unwrap();
        let name = profile_name(&work).unwrap();
        let rule = format!(
            "*{}:(OI)(CI)M",
            Sid::existing(&name).unwrap().text().unwrap()
        );
        let args = [deep.as_os_str(), OsStr::new("/grant"), OsStr::new(&rule)];
        assert!(host("icacls.exe", &args).status.success());
        let targets = [r"tmp\a.txt", r"tools\deep\a.txt"];
        for target in targets {
            let v = sh(&work, &format!("cmd.exe /c echo x> {target}"));
            assert_eq!(v["exit"], 0, "control {target}: {v}");
        }
        assert_eq!(give(&work, &["repo", "home"]), json!({"ok": true}));
        for target in targets {
            let v = sh(&work, &format!("cmd.exe /c echo x> {target}"));
            assert_ne!(v["exit"], 0, "{target}: {v}");
        }
    }

    #[test]
    fn paths_of_260_characters_and_more_are_granted_and_taken_back() {
        let (_t, work) = folders("sb-deep");
        let below = PathBuf::from_iter(vec!["d".repeat(50); 6]);
        let (kept, gone) = (
            work.join("repo").join(&below),
            work.join("tools").join(&below),
        );
        for d in [&kept, &gone] {
            std::fs::create_dir_all(d).unwrap();
            std::fs::write(d.join("a.txt"), "x").unwrap();
        }
        assert_eq!(give(&work, &WRITE), json!({"ok": true}));
        let sid = Sid::existing(&profile_name(&work).unwrap()).unwrap();
        let text = sid.text().unwrap();
        // the `\\?\` form, which the API and icacls take at any length
        let [kept, gone] = [kept, gone].map(|p| std::fs::canonicalize(p).unwrap());
        let rule = format!("*{text}:(OI)(CI)M");
        let args = [gone.as_os_str(), OsStr::new("/grant"), OsStr::new(&rule)];
        assert!(host("icacls.exe", &args).status.success());
        assert!(Rights::read(&gone).unwrap().grants(sid.0).unwrap());
        // what work and repo give is inherited all the way down
        for d in [&kept, &gone] {
            let out = host("icacls.exe", &[d.join("a.txt").as_os_str()]);
            let out = String::from_utf8_lossy(&out.stdout).into_owned();
            assert!(out.contains(&format!("{text}:(I)")), "{out}");
        }
        assert_eq!(give(&work, &["repo", "home"]), json!({"ok": true}));
        let sid = Sid::existing(&profile_name(&work).unwrap()).unwrap();
        assert!(
            !Rights::read(&gone).unwrap().grants(sid.0).unwrap(),
            "the old right is still there"
        );
    }

    #[test]
    fn a_grant_without_home_is_refused() {
        let (_t, work) = folders("sb-nohome");
        for write in [&[][..], &["repo", "tmp"]] {
            let v = give(&work, write);
            assert!(
                v["ok"] == false && text(&v, "error").contains("home"),
                "{v}"
            );
        }
    }

    #[test]
    fn cwd_outside_the_copy_is_refused() {
        let (_t, work) = sandbox("sb-cwd");
        for bad in [
            "..",
            r"repo\..\..",
            r"C:\Windows",
            r"\Windows",
            "C:x",
            "none",
        ] {
            let v = go(&work, json!({"command": "cmd.exe /c cd", "cwd": bad}));
            assert_eq!(v["ok"], false, "{bad}: {v}");
        }
        let v = go(&work, json!({"command": "cmd.exe /c cd", "cwd": "repo"}));
        assert!(
            text(&v, "stdout")
                .trim_end()
                .ends_with(&format!(r"\{}\repo", id(&work))),
            "{v}"
        );
    }

    #[test]
    fn a_bare_name_is_found_on_the_sandbox_path() {
        let (_t, work) = sandbox("sb-name");
        std::fs::write(work.join("tools").join("npm.cmd"), "@echo off").unwrap();
        assert_eq!(sh(&work, "cmd /c echo hi")["exit"], 0);
        let v = go(&work, json!({"command": r"tools\npm.cmd"}));
        assert_eq!(v["ok"], false, "{v}");
        assert!(text(&v, "error").contains("cmd /c"), "{v}");
    }

    #[test]
    fn leading_space_is_trimmed_and_a_nul_refused() {
        let (_t, work) = sandbox("sb-line");
        assert_eq!(sh(&work, " \n cmd.exe /c exit 0")["exit"], 0);
        let v = go(&work, json!({"command": "cmd.exe /c echo a\u{0} b"}));
        assert!(v["ok"] == false && text(&v, "error").contains("NUL"), "{v}");
    }

    #[test]
    fn a_dot_in_a_name_is_no_extension_and_a_typo_is_not_found() {
        let (_t, work) = sandbox("sb-dot");
        let python = work.join(r"tools\python");
        std::fs::create_dir(&python).unwrap();
        std::fs::copy(
            system32().unwrap().join("cmd.exe"),
            python.join("al-py3.11.exe"),
        )
        .unwrap();
        assert_eq!(sh(&work, "al-py3.11 /c exit 0")["exit"], 0);
        let v = go(&work, json!({"command": "al-pyhton -V"}));
        let why = text(&v, "error");
        assert!(
            why.contains("cannot find") && !why.contains("cmd /c"),
            "{v}"
        );
        std::fs::write(python.join("al-shim.cmd"), "@echo off").unwrap();
        let v = go(&work, json!({"command": "al-shim install"}));
        assert!(text(&v, "error").contains("cmd /c"), "{v}");
    }

    #[test]
    fn null_in_an_optional_field_is_no_field() {
        let (_t, work) = sandbox("sb-null");
        let task = json!({"command": "cmd.exe /c exit 0", "cwd": null, "stdin": null, "seconds": null, "resultChars": null, "path": null, "env": null});
        assert_eq!(go(&work, task)["ok"], true);
    }

    #[test]
    fn the_environment_points_into_the_copy() {
        let (_t, work) = sandbox("sb-env");
        let v = sh(&work, "cmd.exe /c set");
        let out = text(&v, "stdout");
        let w = work.display();
        // Windows itself moves LOCALAPPDATA, TEMP and TMP of a container below the LOCALAPPDATA it is given
        let local = format!(r"home\Packages\alethite.sandbox.{}\AC", id(&work));
        let temp = format!(r"{local}\Temp");
        for (name, value) in [
            ("TEMP", temp.as_str()),
            ("TMP", temp.as_str()),
            ("USERPROFILE", "home"),
            ("HOME", "home"),
            ("APPDATA", "home"),
            ("LOCALAPPDATA", local.as_str()),
        ] {
            let line = format!(r"{name}={w}\{value}");
            assert!(
                out.lines().any(|l| l.eq_ignore_ascii_case(&line)),
                "{line}\n{out}"
            );
        }
        let path = format!(r"PATH={w}\tools\python;").to_lowercase();
        assert!(
            out.lines().any(|l| l.to_lowercase().starts_with(&path)),
            "{out}"
        );
        assert!(out.lines().any(|l| l == "PYTHONUTF8=1"), "{out}");
        let v = sh(&work, r"cmd.exe /c echo x> %TEMP%\t.txt");
        assert_eq!(v["exit"], 0, "{v}");
    }

    #[test]
    fn a_task_adds_folders_to_path_and_variables() {
        let (_t, work) = sandbox("sb-add");
        let (python, more) = (work.join(r"tools\python"), work.join(r"tools\more"));
        for (dir, name, of) in [
            (&python, "al-both", "cmd.exe"),
            (&more, "al-both", "where.exe"),
            (&more, "al-more", "cmd.exe"),
        ] {
            std::fs::create_dir_all(dir).unwrap();
            let exe = dir.join(format!("{name}.exe"));
            std::fs::copy(system32().unwrap().join(of), exe).unwrap();
        }
        let task = |command: &str| {
            let v = go(
                &work,
                json!({"command": command, "path": [&more], "env": {"AL_ONE": "a b=c", "pythonutf8": "0"}}),
            );
            assert_eq!(v["ok"], true, "{v}");
            text(&v, "stdout").to_lowercase()
        };
        let out = task("al-more /c set");
        let order = format!(
            "path={};{};{};",
            python.display(),
            more.display(),
            system32().unwrap().display()
        )
        .to_lowercase();
        assert!(out.lines().any(|l| l.starts_with(&order)), "{out}");
        assert!(out.lines().any(|l| l == "al_one=a b=c"), "{out}");
        assert!(out.lines().any(|l| l == "pythonutf8=0"), "{out}");
        // the same name in both: the one of tools\python runs, a cmd.exe and not a where.exe
        assert!(task("al-both /c echo from-python").contains("from-python"));
    }

    #[test]
    fn a_task_cannot_move_the_sandboxes_folders() {
        let (_t, work) = folders("sb-refused");
        let refused = |field: &str, value: Value| {
            let mut task = json!({"command": "cmd.exe /c exit 0"});
            task[field] = value;
            let v = go(&work, task);
            assert_eq!(v["ok"], false, "{v}");
            assert!(text(&v, "error").starts_with(field), "{v}");
        };
        for dir in ["", "tools", r"C:tools", r"\tools", r"C:\a;b", "C:\\a\u{0}"] {
            refused("path", json!([dir]));
        }
        for name in [
            "",
            "A=B",
            "=C:",
            "A\u{0}",
            "Path",
            "temp",
            "TMP",
            "UserProfile",
            "home",
            "AppData",
            "LOCALAPPDATA",
        ] {
            refused("env", json!({ name: "x" }));
        }
        refused("env", json!({"A": "x\u{0}y"}));
    }

    #[test]
    fn a_link_in_place_of_the_temp_folder_stops_the_run() {
        let (t, work) = sandbox("sb-temp-link");
        let outside = t.tmp.0.join("outside");
        std::fs::create_dir(&outside).unwrap();
        junction(&work.join("home").join("Packages"), &outside);
        let v = go(&work, json!({"command": "cmd.exe /c exit 0"}));
        assert_eq!(v["ok"], false, "{v}");
        assert!(text(&v, "error").contains("temp folder"), "{v}");
        assert!(std::fs::read_dir(&outside).unwrap().next().is_none());
    }

    #[test]
    fn a_sandbox_cannot_read_another() {
        let (_a, a) = sandbox("sb-one");
        let (_b, b) = sandbox("sb-two");
        let secret = b.join("repo").join("secret.txt");
        std::fs::write(&secret, "kiwi").unwrap();
        let command = format!("cmd.exe /c type {}", secret.display());
        let v = sh(&b, &command);
        assert!(text(&v, "stdout").contains("kiwi"), "{v}");
        let (code, out) = marked(&a, &format!("type {}", secret.display()));
        assert!(code != 0 && !out.contains("kiwi"), "{code} {out}");
    }

    #[test]
    fn deep_folders_left_in_scenarios_do_not_stop_the_next_grant() {
        let (_t, work) = sandbox("sb-nested");
        let mut deep = work.join("scenarios");
        for _ in 0..1500 {
            deep.push("d");
            std::fs::create_dir(&deep).unwrap();
        }
        assert_eq!(give(&work, &WRITE), json!({"ok": true}));
        while deep != work {
            std::fs::remove_dir(&deep).unwrap();
            deep.pop();
        }
    }

    #[test]
    fn a_new_grant_empties_the_profile_folder() {
        let (t, work) = sandbox("sb-clean");
        let ac = profile_folder(&work).join("AC");
        let left = ac.join("left.txt");
        sh(&work, &format!("cmd.exe /c echo x> {}", left.display()));
        assert!(left.is_file(), "the container writes into its own folder");
        // a link left there must not take what it points to along
        let outside = t.tmp.0.join("outside");
        std::fs::create_dir(&outside).unwrap();
        std::fs::write(outside.join("keep.txt"), "keep").unwrap();
        junction(&ac.join("link"), &outside);
        assert_eq!(give(&work, &WRITE), json!({"ok": true}));
        assert!(!left.exists() && !ac.join("link").exists());
        assert_eq!(
            std::fs::read_to_string(outside.join("keep.txt")).unwrap(),
            "keep"
        );
        // the SID comes from the name: the rights on work still hold
        let v = sh(&work, r"cmd.exe /c echo x> repo\after.txt");
        assert_eq!(v["exit"], 0, "{v}");
    }

    #[test]
    fn without_a_profile_nothing_runs() {
        let (_t, work) = sandbox("sb-drop");
        let marker = work.join("repo").join("marker.txt");
        let command = r"cmd.exe /c echo x> repo\marker.txt";
        sh(&work, command);
        assert!(marker.is_file(), "control");
        std::fs::remove_file(&marker).unwrap();
        assert_eq!(forget(&work), json!({"ok": true}));
        assert_eq!(forget(&work), json!({"ok": true}));
        assert!(!profile_folder(&work).exists());
        assert!(work.join("repo").is_dir(), "drop leaves work alone");
        let v = go(&work, json!({"command": command}));
        assert_eq!(v["ok"], false, "{v}");
        assert!(text(&v, "error").contains("sandbox-grant"), "{v}");
        assert!(!marker.exists());
        assert!(!profile_folder(&work).exists(), "run made a profile");
    }

    #[test]
    fn a_refused_grant_leaves_nothing_to_run_in() {
        let (t, work) = folders("sb-refused");
        junction(&work.join("link"), &t.tmp.0);
        assert_eq!(give(&work, &["home", "link"])["ok"], false);
        let v = go(
            &work,
            json!({"command": r"cmd.exe /c echo x> repo\marker.txt"}),
        );
        assert_eq!(v["ok"], false, "{v}");
        assert!(!work.join("repo").join("marker.txt").exists());
    }

    const EVERYONE: &str = "*S-1-1-0";
    const MARK: &str = r"cmd.exe /c echo x> repo\marker.txt";

    fn icacls(path: &Path, args: &[&str]) {
        let mut all = vec![path.as_os_str()];
        all.extend(args.iter().map(OsStr::new));
        let out = host("icacls.exe", &all);
        assert!(out.status.success(), "{out:?}");
    }

    /// Nothing inherited: the current user, SYSTEM and Administrators alone.
    fn close(path: &Path) {
        let all = allowed().unwrap();
        let grants = [all.last().unwrap(), &all[0], &all[1]].map(|s| format!("*{s}:(OI)(CI)F"));
        let [a, b, c] = grants.each_ref().map(String::as_str);
        icacls(path, &["/inheritance:r", "/grant:r", a, b, c]);
    }

    fn open_to(path: &Path, who: &str, right: &str) {
        icacls(path, &["/grant", &format!("{who}:{right}")]);
    }

    fn check_of(work: &Path) -> Value {
        rights(serde_json::from_value(json!({"work": work})).unwrap())
    }

    /// The name Windows gives Everyone in its own language.
    fn everyone() -> String {
        let script = "[Console]::OutputEncoding = [Text.Encoding]::UTF8; \
            (New-Object Security.Principal.SecurityIdentifier 'S-1-1-0').Translate([Security.Principal.NTAccount]).Value";
        let out = host(
            "powershell.exe",
            &["-NoProfile", "-Command", script].map(OsStr::new),
        );
        String::from_utf8(out.stdout).unwrap().trim().to_owned()
    }

    fn refused_for(v: &Value, path: &Path) -> Vec<String> {
        assert_eq!(v["ok"], false, "{v}");
        assert_eq!(v["rights"]["path"], json!(path), "{v}");
        serde_json::from_value(v["rights"]["who"].clone()).unwrap()
    }

    #[test]
    fn a_folder_open_to_others_runs_nothing() {
        let (t, work) = sandbox("sb-open");
        let marker = work.join(r"repo\marker.txt");
        assert_eq!(check_of(&work), json!({"ok": true}), "clean folders pass");
        sh(&work, MARK);
        assert!(marker.is_file(), "control");
        std::fs::remove_file(&marker).unwrap();
        let folders = [
            t.tmp.0.clone(),
            work.clone(),
            work.join("scenarios"),
            work.join("tools"),
        ];
        for folder in folders {
            for right in ["(OI)(CI)F", "(OI)(CI)R", "(OI)(CI)(IO)R"] {
                open_to(&folder, EVERYONE, right);
                for v in [check_of(&work), go(&work, json!({"command": MARK}))] {
                    assert_eq!(refused_for(&v, &folder), [everyone()], "{v}");
                }
                assert!(!marker.exists(), "{}", folder.display());
                icacls(&folder, &["/remove", EVERYONE]);
            }
        }
        sh(&work, MARK);
        // a deny entry lets nobody in
        icacls(&work, &["/deny", &format!("{EVERYONE}:(DE)")]);
        assert_eq!(check_of(&work), json!({"ok": true}));
    }

    #[test]
    fn a_grant_looks_at_every_file_and_folder() {
        let (t, work) = folders("sb-open-grant");
        // every folder set aside, not the Python alone
        for name in ["node", "php", "rust", "crates"] {
            let mut aside = work.clone().into_os_string();
            aside.push(format!(".{name}"));
            let file = PathBuf::from(&aside).join("s");
            std::fs::create_dir_all(&aside).unwrap();
            std::fs::write(&file, "x").unwrap();
            open_to(&file, EVERYONE, "R");
            let named = work.join("tools").join(name).join("s");
            assert_eq!(refused_for(&give(&work, &WRITE), &named), [everyone()]);
            icacls(&file, &["/remove", EVERYONE]);
        }
        let deep = work.join(r"scenarios\a\b");
        let mut aside = work.clone().into_os_string();
        aside.push(".python");
        let aside = PathBuf::from(aside);
        for d in [&deep, &aside.join("Lib")] {
            std::fs::create_dir_all(d).unwrap();
            std::fs::write(d.join("s.py"), "x").unwrap();
        }
        let cases = [
            (t.tmp.0.clone(), t.tmp.0.clone()),
            (deep.join("s.py"), deep.join("s.py")),
            (work.join("tools"), work.join("tools")),
            (aside.join(r"Lib\s.py"), work.join(r"tools\python\Lib\s.py")),
        ];
        for (opened, named) in cases {
            open_to(&opened, EVERYONE, "R");
            assert_eq!(refused_for(&give(&work, &WRITE), &named), [everyone()]);
            assert!(!profile_folder(&work).exists());
            let v = go(&work, json!({"command": MARK}));
            assert_eq!(v["ok"], false, "{v}");
            assert!(!work.join(r"repo\marker.txt").exists());
            icacls(&opened, &["/remove", EVERYONE]);
        }
        assert_eq!(give(&work, &WRITE), json!({"ok": true}));
        // before a command the tree is not walked again
        open_to(&deep.join("s.py"), EVERYONE, "R");
        sh(&work, MARK);
    }

    #[test]
    fn a_container_has_no_right_on_the_folder_above_work() {
        let (t, work) = sandbox("sb-above");
        let own = Sid::derived(&profile_name(&work).unwrap()).unwrap();
        let other = Sid::derived("alethite.sandbox.0123456789ab").unwrap();
        for sid in [own.text().unwrap(), other.text().unwrap()] {
            let who = format!("*{sid}");
            open_to(&t.tmp.0, &who, "(OI)(CI)R");
            assert_eq!(refused_for(&check_of(&work), &t.tmp.0).len(), 1);
            icacls(&t.tmp.0, &["/remove", &who]);
        }
        // another sandbox's container is a stranger below the parent too
        let who = format!("*{}", other.text().unwrap());
        open_to(&work.join("tools"), &who, "R");
        refused_for(&check_of(&work), &work.join("tools"));
    }

    #[test]
    fn the_rights_are_checked_before_work_is_there() {
        let t = tmp("sb-early");
        close(&t.0);
        let work = t.0.join("0123456789cd");
        assert_eq!(check_of(&work), json!({"ok": true}));
        open_to(&t.0, EVERYONE, "R");
        assert_eq!(refused_for(&check_of(&work), &t.0), [everyone()]);
        icacls(&t.0, &["/remove", EVERYONE]);
        std::fs::write(&work, "").unwrap();
        assert_eq!(check_of(&work)["ok"], false, "work that is no folder");
        // rights that cannot be read: the folder of the place is not there
        assert_eq!(check_of(&t.0.join(r"none\0123456789cd"))["ok"], false);
    }

    #[test]
    fn a_place_that_is_a_junction_is_refused() {
        let t = tmp("sb-place");
        close(&t.0);
        let (real, link) = (t.0.join("real"), t.0.join("link"));
        std::fs::create_dir(&real).unwrap();
        junction(&link, &real);
        let work = link.join("0123456789cd");
        std::fs::create_dir_all(work.join("home")).unwrap();
        for v in [check_of(&work), give(&work, &["home"])] {
            assert!(
                v["ok"] == false && text(&v, "error").contains("junction"),
                "{v}"
            );
        }
        assert_eq!(check_of(&real.join("0123456789cd")), json!({"ok": true}));
    }

    #[test]
    fn a_folder_without_a_list_of_rights_is_open_to_everyone() {
        let t = tmp("sb-nulldacl");
        close(&t.0);
        let script = "$a = New-Object Security.AccessControl.DirectorySecurity; \
            $a.SetSecurityDescriptorSddlForm('D:NO_ACCESS_CONTROL', 'Access'); [IO.Directory]::SetAccessControl($env:SB_OPEN, $a)";
        let out = {
            let _starts = spawning();
            std::process::Command::new("powershell.exe")
                .args(["-NoProfile", "-Command", script])
                .env("SB_OPEN", &t.0)
                .output()
                .unwrap()
        };
        assert!(out.status.success(), "{out:?}");
        let v = check_of(&t.0.join("0123456789cd"));
        assert_eq!(refused_for(&v, &t.0), ["Everyone"]);
        icacls(&t.0, &["/reset"]);
    }

    /// Giving a folder a foreign owner takes an administrator: the list of the allowed is emptied instead.
    #[test]
    fn the_owner_of_the_folder_must_be_allowed_too() {
        let t = tmp("sb-owner");
        close(&t.0);
        let rights = Rights::read(&std::fs::canonicalize(&t.0).unwrap()).unwrap();
        let (who, owner) = rights.strangers(&[]).unwrap();
        assert!(owner && !who.is_empty(), "{who:?}");
        assert_eq!(
            rights.strangers(&allowed().unwrap()).unwrap(),
            (vec![], false)
        );
    }

    #[test]
    fn a_bad_id_is_refused() {
        let t = tmp("sb-id");
        for name in [
            "work",
            "0123456789a",
            "0123456789abc",
            "0123456789AB",
            "0123456789ag",
        ] {
            let work = t.0.join(name);
            std::fs::create_dir_all(work.join("repo")).unwrap();
            for v in [
                give(&work, &["repo"]),
                go(&work, json!({"command": "cmd.exe /c exit 0"})),
                forget(&work),
            ] {
                assert_eq!(v["ok"], false, "{name}: {v}");
                assert!(v["error"].as_str().unwrap().contains("12"), "{v}");
            }
            std::fs::remove_dir_all(&work).unwrap();
        }
    }
}
