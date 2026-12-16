//! Paths the agent may touch: inside the project root, never secrets.
use std::path::{Component, Path, PathBuf, Prefix};

/// The name as NTFS compares it: Windows drops trailing dots and spaces (`x.pem.` is `x.pem`), and NTFS matches names
/// through its own upper-case table, so upper case (not lower: `ſ` and `ı` lower to themselves but upper to `S` and `I`).
fn win_name(name: &str) -> String {
    name.trim_end_matches(['.', ' ']).to_uppercase()
}

/// Secret by name (case-insensitive): `.git`, `.env*`, keys, credentials, cloud and .NET configuration, key stores. For a
/// file, or a name of unknown kind; a folder is `is_secret_dir`.
pub fn is_secret_name(name: &str) -> bool {
    let n = win_name(name);
    is_secret_common(&n) || is_secret_store(&n)
}

/// Secret by the name of a folder: as `is_secret_name`, but only a folder named as a store as a whole (`secrets`, `.secrets`,
/// `credentials`, `secrets_old`, `k8s-credentials`, `secrets.old`) is one. A .NET project folder named for what it handles (`SecretsManager`,
/// `Secrets.Api`) holds code and stays visible.
pub fn is_secret_dir(name: &str) -> bool {
    let n = win_name(name);
    let bare = n.strip_prefix('.').unwrap_or(&n);
    is_secret_common(&n)
        || (words(bare).any(is_store_word)
            && (!bare.contains('.') || words(bare).all(|w| is_store_word(w) || COPY.contains(&w))))
}

/// What hides a file and a folder alike; `n` in `win_name` form.
fn is_secret_common(n: &str) -> bool {
    n == ".GIT"
        || [
            ".ENV",
            "ID_RSA",
            "ID_ED25519",
            "ID_ECDSA",
            "ID_DSA",
            ".NPMRC",
            ".NETRC",
            ".PYPIRC",
            ".GIT-CREDENTIALS",
        ]
        .iter()
        .any(|p| n.starts_with(p))
        // whole names: a prefix would also hide `.dockerignore` or `.sshrc`-like project files
        || [
            ".SSH",
            ".AWS",
            ".AZURE",
            ".KUBE",
            "KUBECONFIG",
            ".DOCKER",
            ".GNUPG",
            "WEB.CONFIG",
            ".HTPASSWD",
            "USERSECRETS",
        ]
        .contains(&n)
        || [
            ".PEM", ".KEY", ".PFX", ".P12", ".KDBX", ".JKS", ".KEYSTORE", ".OVPN", ".PPK",
            ".TFVARS", ".TFSTATE",
        ]
        .iter()
        .any(|s| n.ends_with(s))
        || n.ends_with(".TFSTATE.BACKUP")
}

/// Extensions of source code and project files: a file named for what it handles (`SecretsManager.cs`, `AppSettings.razor`,
/// `SecretsManager.csproj`, `CredentialsProvider.ts`) is code, not a store of secrets. Any other extension (data,
/// configuration, a backup, a note) is a store.
const CODE: &[&str] = &[
    ".CS", ".VB", ".FS", ".FSX", ".RS", ".TS", ".TSX", ".MTS", ".CTS", ".JS", ".JSX", ".MJS",
    ".CJS", ".PY", ".GO", ".JAVA", ".KT", ".KTS", ".SCALA", ".GROOVY", ".SWIFT", ".M", ".MM", ".C",
    ".H", ".CC", ".CPP", ".CXX", ".HPP", ".HH", ".RB", ".PHP", ".DART", ".LUA", ".PL", ".PM", ".R",
    ".JL", ".EX", ".EXS", ".ERL", ".HS", ".ML", ".CLJ", ".VUE", ".SVELTE", ".ZIG", ".NIM",
    ".CSPROJ", ".FSPROJ", ".VBPROJ", ".RAZOR", ".CSHTML", ".XAML", ".PS1", ".PSM1", ".SH", ".SQL",
    ".VBS",
];

/// The words of a name in `win_name` form, split at `.`, `-` and `_`: `PROD.SECRETS.JSON` is `PROD`, `SECRETS`, `JSON`.
fn words(n: &str) -> impl Iterator<Item = &str> {
    n.split(['.', '-', '_'])
}

fn is_store_word(w: &str) -> bool {
    ["SECRET", "SECRETS", "CREDENTIAL", "CREDENTIALS"].contains(&w)
}

/// Words that name a copy of a store for a place or a time (`secrets_dev.py`, `credentials-prod.js`).
const COPY: &[&str] = &[
    "DEV",
    "DEVELOPMENT",
    "PROD",
    "PRODUCTION",
    "PREPROD",
    "LOCAL",
    "TEST",
    "TESTING",
    "STAGE",
    "STAGING",
    "QA",
    "UAT",
    "CI",
    "BACKUP",
    "BAK",
    "OLD",
];

/// Named as a store of secrets, `n` in `win_name` form. With a code extension (`CODE`) only a name of the store word and
/// copy words (`secrets.py`, `Credentials.ps1`, `secrets_dev.py`) is one; `secrets_manager.py` and `SecretsManager.cs` are
/// code. With none: the store word as a word (`secrets_old`, `credentials-aws`); `SecretsManager` is more likely a folder of
/// code. With any other: the store word anywhere as a word (`secret.yaml`, `prod.secrets.json`, `gcp-credentials-prod.json`),
/// a part before the first dot that starts or ends with it (`mysecrets.yml`), known key files (`serviceAccountKey.json`,
/// `*-firebase-adminsdk-*.json`, `local.settings.json`, `token.json`, `client_secret_*.json`) and `appsettings*`
/// (`appsettings.json.bak`). A template (`secrets.example.yaml`) holds none.
fn is_secret_store(n: &str) -> bool {
    if let Some(stem) = n
        .rfind('.')
        .filter(|&i| CODE.contains(&&n[i..]))
        .map(|i| &n[..i])
    {
        return words(stem).any(is_store_word)
            && words(stem).all(|w| is_store_word(w) || COPY.contains(&w));
    }
    if words(n).any(|w| ["EXAMPLE", "SAMPLE", "TEMPLATE", "DIST"].contains(&w)) {
        return false;
    }
    if words(n).any(is_store_word) {
        return true;
    }
    let stem = n.split('.').next().unwrap_or("");
    n.contains('.')
        && (["CREDENTIALS", "SECRETS"]
            .iter()
            .any(|w| stem.starts_with(w) || stem.ends_with(w))
            || [
                "APPSETTINGS",
                "CLIENT_SECRET",
                "CLIENT-SECRET",
                "SERVICE-ACCOUNT",
                "SERVICE_ACCOUNT",
            ]
            .iter()
            .any(|w| stem.starts_with(w))
            || ["SERVICEACCOUNT", "FIREBASE-ADMINSDK"]
                .iter()
                .any(|w| n.contains(w))
            || ["LOCAL.SETTINGS.JSON", "TOKEN.JSON"]
                .iter()
                .any(|w| n.starts_with(w)))
}

/// Files that steer Claude Code, another coding agent, an editor, CI or a build tool: writing one would run code or plant
/// instructions in a later, stronger session (`.claude/settings.json` hooks, `.mcp.json` servers, `CLAUDE.md`, tasks,
/// workflows, git hooks managers, a cargo alias). The agent may read them; it may not write them. Checked on every path
/// component, case-insensitive.
pub fn is_control_name(name: &str) -> bool {
    let n = win_name(name);
    [
        // Claude Code and other coding agents
        ".CLAUDE",
        ".CLAUDE-PLUGIN",
        ".MCP.JSON",
        "CLAUDE.MD",
        "CLAUDE.LOCAL.MD",
        "AGENTS.MD",
        "GEMINI.MD",
        ".GEMINI",
        ".CURSOR",
        ".CURSORRULES",
        ".WINDSURF",
        ".WINDSURFRULES",
        ".CLINERULES",
        ".ROO",
        ".CONTINUE",
        ".AIDER.CONF.YML",
        ".JUNIE",
        ".KIRO",
        ".AMAZONQ",
        ".CODEX",
        // editors
        ".VSCODE",
        ".IDEA",
        ".VS",
        ".DEVCONTAINER",
        ".DEVCONTAINER.JSON",
        // CI
        ".GITHUB",
        ".GITLAB",
        ".GITLAB-CI.YML",
        ".CIRCLECI",
        "AZURE-PIPELINES.YML",
        "AZURE-PIPELINES.YAML",
        ".AZURE-PIPELINES",
        "JENKINSFILE",
        "BITBUCKET-PIPELINES.YML",
        ".TRAVIS.YML",
        "APPVEYOR.YML",
        ".APPVEYOR.YML",
        ".BUILDKITE",
        ".DRONE.YML",
        // git and its hook managers
        ".GITATTRIBUTES",
        ".GITMODULES",
        ".GITHOOKS",
        ".HUSKY",
        ".LEFTHOOK.YML",
        "LEFTHOOK.YML",
        ".LEFTHOOK.YAML",
        "LEFTHOOK.YAML",
        "LEFTHOOK-LOCAL.YML",
        ".LEFTHOOK-LOCAL.YML",
        "LEFTHOOK-LOCAL.YAML",
        ".LEFTHOOK-LOCAL.YAML",
        ".SIMPLE-GIT-HOOKS.JSON",
        ".SIMPLE-GIT-HOOKS.CJS",
        ".SIMPLE-GIT-HOOKS.JS",
        ".OVERCOMMIT.YML",
        ".PRE-COMMIT-CONFIG.YAML",
        // build tools that run what their settings name: a cargo alias or toolchain, yarn's yarnPath
        ".CARGO",
        "RUST-TOOLCHAIN",
        "RUST-TOOLCHAIN.TOML",
        ".YARNRC",
        ".YARNRC.YML",
    ]
    .contains(&n.as_str())
        // VS Code opens a workspace file with its own settings and tasks (`runOn: folderOpen`)
        || n.ends_with(".CODE-WORKSPACE")
}

/// Any normal component of `p` passes `f` (given the component as text).
fn any_component(p: &Path, f: impl Fn(&str) -> bool) -> bool {
    p.components()
        .any(|c| matches!(c, Component::Normal(s) if f(&s.to_string_lossy())))
}

fn control_in(p: &Path) -> bool {
    any_component(p, is_control_name)
}

/// What cmd.exe runs by a bare name (the default PATHEXT, and PowerShell's .ps1). `.js` is left out: `eslint.config.js`
/// at the root is ordinary code.
const RUNNABLE: &[&str] = &[
    ".COM", ".EXE", ".BAT", ".CMD", ".VBS", ".VBE", ".JSE", ".WSF", ".WSH", ".MSC", ".PS1",
];

/// Why the coder may not write this path below the root, if it may not.
fn write_refusal(inside: &Path) -> Option<&'static str> {
    if control_in(inside) {
        return Some("a file that steers Claude Code, a coding agent, an editor, CI or a build tool; the owner edits it");
    }
    // An installed package runs when a tool from it runs (`node_modules/.bin/tsc.cmd` runs `typescript/lib/tsc.js`).
    if any_component(inside, |n| win_name(n) == "NODE_MODULES") {
        return Some("an installed package (node_modules); the package manager installs packages, change the project's own files");
    }
    // A command runs in the root, and cmd.exe looks there first: an npm shim calling a bare `node` would run `node.cmd`.
    let mut c = inside.components();
    if let (Some(Component::Normal(n)), None) = (c.next(), c.next()) {
        if is_runnable_name(&n.to_string_lossy()) {
            return Some("a program or script at the project root, which a command could run in place of a tool of the same name");
        }
    }
    None
}

/// A program or script cmd.exe would run by its bare name (`RUNNABLE`).
pub fn is_runnable_name(name: &str) -> bool {
    let n = win_name(name);
    RUNNABLE.iter().any(|e| n.ends_with(e))
}

// Deliberate: the denied names apply to every path component, so folders such as `secrets/`,
// `.env.d/` and `credentials/` are hidden too. The last one may be a file and is held to the file rule, stricter in the safe
// direction; the ones before it are folders (`SecretsManager/SecretsManager.cs` is code).
fn secret_in(p: &Path) -> bool {
    let normal: Vec<String> = p
        .components()
        .filter_map(|c| match c {
            Component::Normal(s) => Some(s.to_string_lossy().into_owned()),
            _ => None,
        })
        .collect();
    let Some((last, dirs)) = normal.split_last() else {
        return false;
    };
    // `:` is an NTFS alternate data stream (`x.pem::$DATA`).
    normal.iter().any(|n| n.contains(':'))
        || is_secret_name(last)
        || dirs.iter().any(|n| is_secret_dir(n))
}

/// Canonical root.
pub fn canon_root(root: &str) -> Result<PathBuf, String> {
    Path::new(root)
        .canonicalize()
        .map_err(|e| format!("bad root: {e}"))
}

fn no(why: &str) -> String {
    format!("refused: {why}")
}

/// Pure string check, no file-system call: only plain drive prefixes pass. UNC, device and
/// verbatim non-disk paths are refused first, so Windows never resolves them (no SMB, no named pipe).
fn check_prefix(p: &str) -> Result<(), String> {
    match Path::new(p).components().next() {
        Some(Component::Prefix(x))
            if !matches!(x.kind(), Prefix::Disk(_) | Prefix::VerbatimDisk(_)) =>
        {
            Err(no("network or device path"))
        }
        _ => Ok(()),
    }
}

/// DOS device names (`NUL`, `CON`, `COM1`...) open a device on Windows, with or without an extension.
fn is_device_name(c: &str) -> bool {
    // `NUL.txt` and the stream form `nul:x` both open the device; COM and LPT also take the superscript digits.
    let n: Vec<char> = win_name(c)
        .split(['.', ':'])
        .next()
        .unwrap_or("")
        .trim_end()
        .chars()
        .collect();
    let s: String = n.iter().collect();
    matches!(
        s.as_str(),
        "NUL" | "CON" | "AUX" | "PRN" | "CONIN$" | "CONOUT$"
    ) || (n.len() == 4
        && (s.starts_with("COM") || s.starts_with("LPT"))
        && matches!(n[3], '1'..='9' | '\u{b9}' | '\u{b2}' | '\u{b3}'))
}

/// Lower-case, forward slashes to backslashes, no `\?\` prefix, no trailing separator.
fn norm(p: &str) -> String {
    p.replace('/', "\\")
        .to_lowercase()
        .trim_start_matches("\\\\?\\")
        .trim_end_matches('\\')
        .to_string()
}

/// String-only checks, run before any file-system call: no network/device prefix, absolute input must
/// start with the root (so a mapped drive is never asked), no DOS device name below the root.
fn pre_check(root: &Path, rel: &str) -> Result<(), String> {
    check_prefix(rel)?;
    // A verbatim path is never normalised by Windows: `/` stays a character and `inner` would not resolve.
    if rel.starts_with(r"\\?\") && rel.contains('/') {
        return Err(no("not a path inside the project"));
    }
    let p = Path::new(rel);
    let mut rest = rel.to_string();
    if p.has_root()
        || p.is_absolute()
        || matches!(p.components().next(), Some(Component::Prefix(_)))
    {
        let (r, n) = (norm(&root.to_string_lossy()), norm(rel));
        match n.strip_prefix(&r) {
            Some(t) if t.is_empty() || t.starts_with('\\') => rest = t.to_string(),
            _ => return Err(no("not a path inside the project")),
        }
    }
    if rest.split(['/', '\\']).any(is_device_name) {
        return Err(no("device name"));
    }
    Ok(())
}

/// `rel` against the canonical `root`; a missing tail is allowed (new file) when its parent resolves inside.
/// Every failure reads the same, so nothing tells whether a path exists outside the root.
pub fn resolve(root: &Path, rel: &str) -> Result<PathBuf, String> {
    pre_check(root, rel)?; // before any file-system call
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
            let (parent, name) = (
                joined.parent().ok_or_else(outside)?,
                joined.file_name().ok_or_else(outside)?,
            );
            parent.canonicalize().map_err(|_| outside())?.join(name)
        }
    };
    let inside = real.strip_prefix(root).map_err(|_| outside())?;
    if secret_in(inside) {
        return Err(no("secret file"));
    }
    Ok(real)
}

/// The handle's final path must be inside the root and not secret.
fn check_final(root: &Path, f: &std::fs::File) -> Result<(), String> {
    inside_root(root, &final_path(f))
}

fn inside_root(root: &Path, fin: &Path) -> Result<(), String> {
    match fin.strip_prefix(root) {
        Ok(inside) if !secret_in(inside) => Ok(()),
        _ => Err(no("not a path inside the project")),
    }
}

/// A final path the coder may write: inside the root, not secret, and not refused by `write_refusal`.
fn writable_final(root: &Path, fin: &Path) -> Result<(), String> {
    inside_root(root, fin)?;
    match fin.strip_prefix(root).ok().and_then(write_refusal) {
        Some(why) => Err(no(why)),
        None => Ok(()),
    }
}

/// Open a project file. After opening, the handle's own final path is checked again, so a link
/// swapped in between the check and the open cannot lead outside or to a secret.
pub fn open(root: &Path, rel: &str) -> Result<std::fs::File, String> {
    let real = resolve(root, rel)?;
    let f = std::fs::File::open(&real).map_err(|e| format!("cannot read: {e}"))?;
    check_final(root, &f)?;
    Ok(f)
}

/// Unique per write (pid + counter + nanos), so a leftover from a killed engine never blocks a later write.
fn temp_name() -> String {
    static N: std::sync::atomic::AtomicU64 = std::sync::atomic::AtomicU64::new(0);
    let nanos = std::time::SystemTime::now()
        .duration_since(std::time::UNIX_EPOCH)
        .map(|d| d.subsec_nanos())
        .unwrap_or(0);
    format!(
        ".alethite-tmp-{}-{}-{nanos}",
        std::process::id(),
        N.fetch_add(1, std::sync::atomic::Ordering::Relaxed)
    )
}

/// Write a project file all-or-nothing: a new temp file next to the target (`create_new`, never follows a
/// link, final path re-checked), then a rename over the target, which replaces a link instead of following it.
/// Any failure removes the temp file and leaves the original. Returns the path below the root (forward slashes).
pub fn write_atomic(root: &Path, rel: &str, content: &[u8]) -> Result<String, String> {
    use std::io::Write;
    let real = resolve(root, rel)?;
    let inside = real
        .strip_prefix(root)
        .map_err(|_| no("not a path inside the project"))?;
    if inside.as_os_str().is_empty() {
        return Err(no("the target is the project folder itself")); // a temp file would land above the root
    }
    if let Some(why) = write_refusal(inside) {
        return Err(no(why));
    }
    let tmp = real.with_file_name(temp_name());
    let bad = |e: std::io::Error| format!("cannot write: {e}");
    let f = std::fs::OpenOptions::new()
        .write(true)
        .create_new(true)
        .open(&tmp)
        .map_err(bad)?;
    let done = (|| {
        // The temp file's own final path: a folder swapped for a link after `resolve` is caught here.
        writable_final(root, &final_path(&f))?;
        let mut f = f;
        f.write_all(content).and_then(|_| f.flush()).map_err(bad)?;
        drop(f);
        std::fs::rename(&tmp, &real).map_err(bad)
    })();
    if done.is_err() {
        let _ = std::fs::remove_file(&tmp);
    }
    done?;
    Ok(inside.to_string_lossy().replace('\\', "/"))
}

fn final_path(f: &std::fs::File) -> PathBuf {
    use std::os::windows::ffi::OsStringExt;
    use std::os::windows::io::AsRawHandle;
    use windows_sys::Win32::Storage::FileSystem::GetFinalPathNameByHandleW;
    let mut buf = vec![0u16; 1024];
    loop {
        // flags 0 = normalized name in DOS volume form (`\\?\C:\...`), as `canonicalize` gives.
        let n = unsafe {
            GetFinalPathNameByHandleW(
                f.as_raw_handle() as _,
                buf.as_mut_ptr(),
                buf.len() as u32,
                0,
            )
        } as usize;
        if n == 0 {
            return PathBuf::new(); // cannot tell: fail closed (never inside the root)
        }
        if n > buf.len() {
            buf.resize(n, 0);
            continue;
        }
        return std::ffi::OsString::from_wide(&buf[..n]).into();
    }
}

#[cfg(test)]
mod tests {
    use super::*;
    #[test]
    fn temp_names_are_unique_per_write() {
        assert_ne!(temp_name(), temp_name());
    }
    #[test]
    fn names() {
        for n in [
            ".git",
            ".ENV.local",
            "a.PEM",
            "ID_RSA.pub",
            "credentials.json",
            "Secrets.yml",
            "x.key",
            ".npmrc",
            "id_ecdsa",
            "ID_DSA.pub",
            ".git-credentials",
            ".NETRC",
            ".pypirc",
            "a.pem.",
            "appsettings.json",
            "AppSettings.Production.json",
            "Web.config",
            ".ssh",
            ".aws",
            ".kube",
            "kubeconfig",
            ".docker",
            "vault.kdbx",
            "prod.tfvars",
            "terraform.tfstate",
            "terraform.tfstate.backup",
            "release.jks",
            "putty.ppk",
            "UserSecrets",
            "appsettings.Development.yaml",
            "credentials",
            "secrets",
            "Secrets.json",
            "secrets.py",
            "\u{131}d_rsa", // dotless i: NTFS may match it as `id_rsa`
            // a store under a longer name, a backup of one, a folder of them
            "secrets-prod.yaml",
            "secrets_dev.json",
            "credentials-backup.json",
            "credentials_backup.json",
            "aws-credentials.json",
            "my_secrets.yml",
            "secrets_old",
            "credentials-aws",
            "appsettings.json.bak",
            "appsettings.Production.json.old",
            "client_secret_1234.apps.googleusercontent.com.json",
            "service-account.json",
            "service_account_prod.json",
            // keys under their usual names, the store word anywhere as a word, a code file that is a copy of a store
            "serviceAccountKey.json",
            "myproj-firebase-adminsdk-ab12c-0123456789.json",
            "secret.yaml",
            "db-secret.yaml",
            "prod.secrets.json",
            "app.secrets.yaml",
            "gcp-credentials-prod.json",
            "client-secret.json",
            "local.settings.json",
            "token.json",
            "secrets_dev.py",
            "credentials_prod.js",
            "Credentials.ps1", // the store word alone, as `secrets.py`: a script of that name holds keys as often as not
            "SECRETS.md",      // a note of that name may well list them
            "credentials.md",
            ".secrets",
            "Secrets.Api", // as a file: a folder of that name is `is_secret_dir`
        ] {
            assert!(is_secret_name(n), "{n}");
        }
        for n in [
            "main.rs",
            "keyboard.rs",
            ".dockerignore",
            "Dockerfile",
            "docker-compose.yml",
            "web.config.md",
            "settings.json",
            "AppSettings.cs",
            "AppSettingsService.cs",
            "CredentialsProvider.cs",
            "CredentialsProvider.ts",
            "SecretsManager.cs",
            "secrets_manager.py",
            "UserCredentials.java",
            "appsettings.vb",
            // project files and scripts of .NET named for what they handle, templates, and a folder of code
            "SecretsManager.csproj",
            "Secrets.Api.csproj",
            "AppSettings.razor",
            "AppSettings.cshtml",
            "CredentialsView.xaml",
            "Get-Credentials.psm1",
            "rotate-secrets.sh",
            "secrets_schema.sql",
            "secrets.example.yaml",
            "secrets.template.json",
            "appsettings.sample.json",
            "SecretsManager",
            "AppSettings",
        ] {
            assert!(!is_secret_name(n), "{n}");
        }
        for n in [
            "secrets",
            ".secrets",
            "Credentials",
            "secret",
            "secrets_old",
            "credentials-aws",
            "k8s-secrets",
            "secrets.old",
            ".ssh",
            ".aws",
            ".git",
            ".env.d",
            "UserSecrets",
        ] {
            assert!(is_secret_dir(n), "{n}");
        }
        for n in [
            "SecretsManager",
            "Secrets.Api",
            "CredentialsProvider",
            "AppSettings",
            "secrets.d",
            "src",
        ] {
            assert!(!is_secret_dir(n), "{n}");
        }
    }
    #[test]
    fn a_folder_of_code_named_for_secrets_does_not_hide_its_files() {
        let root = Path::new("C:/p/root");
        assert!(inside_root(
            root,
            Path::new("C:/p/root/SecretsManager/SecretsManager.cs")
        )
        .is_ok());
        assert!(inside_root(root, Path::new("C:/p/root/Secrets.Api/Program.cs")).is_ok());
        assert!(inside_root(root, Path::new("C:/p/root/SecretsManager/secrets.json")).is_err());
        assert!(inside_root(root, Path::new("C:/p/root/secrets/Program.cs")).is_err());
        assert!(inside_root(root, Path::new("C:/p/root/secrets_old/a.txt")).is_err());
        assert!(inside_root(root, Path::new("C:/p/root/x.pem::$DATA")).is_err());
    }
    #[test]
    fn control_files_are_not_written() {
        for p in [
            ".claude/settings.json",
            ".Claude/settings.local.json",
            ".mcp.json",
            "CLAUDE.md",
            "sub/claude.local.md",
            "AGENTS.md",
            ".vscode/tasks.json",
            ".github/workflows/ci.yml",
            ".husky/pre-commit",
            ".gitattributes",
            "pkg/.idea/workspace.xml",
            ".mcp.json. ",
            // long s and dotless i upper-case to S and I, as NTFS may compare them
            ".mcp.j\u{17f}on",
            "AGENT\u{17f}.md",
            ".g\u{131}thub/workflows/x.yml",
            "app.code-workspace",
            ".devcontainer.json",
            ".gitlab/ci/build.yml",
            "Jenkinsfile",
            "azure-pipelines.yml",
            ".circleci/config.yml",
            ".githooks/pre-commit",
            "lefthook.yaml",
            "GEMINI.md",
            ".cursor/rules/a.mdc",
            ".cursorrules",
            ".clinerules",
            ".continue/config.json",
            ".claude-plugin/plugin.json",
        ] {
            assert!(control_in(Path::new(p)), "{p}");
        }
        for p in [
            "src/claude.rs",
            "docs/agents.md.txt",
            "github/x.yml",
            "a/.vscode-like/x",
            "src/cursor.rs",
            "docs/jenkinsfile.md",
        ] {
            assert!(!control_in(Path::new(p)), "{p}");
        }
    }
    #[test]
    fn installed_packages_and_root_scripts_are_not_written() {
        for p in [
            "node_modules/typescript/lib/tsc.js",
            "pkg/Node_Modules/.bin/tsc.cmd",
            "node.cmd",
            "git.EXE",
            "build.bat. ",
            "run.ps1",
            "x.vbs",
            ".cargo/config.toml",
            "rust-toolchain.toml",
            ".yarnrc.yml",
        ] {
            assert!(write_refusal(Path::new(p)).is_some(), "{p}");
        }
        for p in [
            "eslint.config.js",
            "scripts/build.cmd",
            "tools/run.ps1",
            "src/node_modules.rs",
            "Cargo.toml",
            "src/main.rs",
        ] {
            assert!(write_refusal(Path::new(p)).is_none(), "{p}");
        }
    }
    #[test]
    fn write_refuses_control_files_but_read_allows_them() {
        let d = crate::testutil::tmp("fence-control");
        std::fs::create_dir_all(d.0.join(".claude")).unwrap();
        std::fs::write(d.0.join("CLAUDE.md"), "x").unwrap();
        let root = canon_root(d.0.to_str().unwrap()).unwrap();
        assert!(open(&root, "CLAUDE.md").is_ok());
        assert!(write_atomic(&root, ".claude/settings.json", b"{}").is_err());
        assert!(write_atomic(&root, "CLAUDE.md", b"y").is_err());
        assert!(!d.0.join(".claude/settings.json").exists());
        assert_eq!(std::fs::read_to_string(d.0.join("CLAUDE.md")).unwrap(), "x");
        assert!(write_atomic(&root, "a.txt", b"z").is_ok());
    }
    #[test]
    fn unc_and_device_refused_before_any_file_call() {
        // check_prefix is a pure string check and resolve calls it first, so these never reach the file system.
        for p in [
            r"\\localhost\C$\x",
            r"\\?\UNC\localhost\C$\x",
            r"\\.\pipe\x",
            r"\\?\GLOBALROOT\x",
        ] {
            assert!(check_prefix(p).is_err(), "{p}");
            assert!(resolve(Path::new("C:\\"), p).is_err(), "{p}");
        }
        assert!(check_prefix("a/b.rs").is_ok() && check_prefix(r"C:\x").is_ok());
    }
    #[test]
    fn open_checks_final_path() {
        let d = crate::testutil::tmp("fence");
        std::fs::write(d.0.join("a.txt"), "x").unwrap();
        let root = canon_root(d.0.to_str().unwrap()).unwrap();
        assert!(open(&root, "a.txt").is_ok());
        assert!(open(&root, "../a.txt").is_err());
    }
    #[test]
    fn final_path_outside_or_secret_is_refused() {
        // A fake final path: the real race (a link swapped after the check) cannot be run deterministically.
        let root = Path::new("C:/p/root");
        assert!(inside_root(root, Path::new("C:/p/root/src/a.rs")).is_ok());
        assert!(inside_root(root, Path::new("C:/p/other/a.rs")).is_err());
        assert!(inside_root(root, Path::new("C:/p/root/.env")).is_err());
        assert!(inside_root(root, Path::new("C:/")).is_err());
        // a temp file that a swapped link put into a control folder or node_modules
        assert!(writable_final(root, Path::new("C:/p/root/src/.alethite-tmp-1")).is_ok());
        assert!(writable_final(root, Path::new("C:/p/root/.claude/.alethite-tmp-1")).is_err());
        assert!(writable_final(root, Path::new("C:/p/root/node_modules/.alethite-tmp-1")).is_err());
        assert!(writable_final(root, Path::new("C:/p/root/.env/.alethite-tmp-1")).is_err());
    }
    #[test]
    fn outside_absolute_and_device_names_are_refused_before_any_lookup() {
        let root = Path::new(r"\\?\C:\p\root");
        for p in [
            r"Z:\x",
            "C:x",
            r"C:\p\rootx\a",
            r"C:\Windows\win.ini",
            r"\x",
            r"\\?\C:\other\a",
            "a/NUL",
            "con.txt",
            "sub/Aux.tar.gz",
            "COM1",
            "lpt9",
            r"a\PRN. ",
            r"C:\p\root\COM1",
            "../../COM3",
            r"\\?\C:\p\root/inner/x",
            "COM\u{b9}",
            "lpt\u{b3}",
            "nul:x",
            "NUL",
            "NUL.txt",
            "a/com\u{b2}.log",
        ] {
            assert!(pre_check(root, p).is_err(), "{p}");
        }
        for p in [
            r"C:\p\root\a.rs",
            r"c:/P/ROOT/a.rs",
            r"\\?\C:\p\root\sub\a",
            "src/a.rs",
            "com10.txt",
            "console.rs",
            "nulls",
        ] {
            assert!(pre_check(root, p).is_ok(), "{p}");
        }
    }
}
