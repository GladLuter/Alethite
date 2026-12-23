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
    let secret = |n: &str| is_secret_common(n) || is_secret_store(n);
    // vim's swap file has a dot before the name, and a second and third one end in `.swo` and `.swn`: `.id_rsa.swp`
    secret(&n) || vim_swap(&n).is_some_and(secret)
}

/// The name a swap file of vim (`n` in `win_name` form) is a copy of, with its tail: `.APPSETTINGS.JSON.SWO` is
/// `APPSETTINGS.JSON.SWO`.
fn vim_swap(n: &str) -> Option<&str> {
    n.strip_prefix('.')
        .filter(|m| [".SWP", ".SWO", ".SWN"].iter().any(|t| m.ends_with(t)))
}

/// Secret by the name of a folder: the shared names of `is_secret_common`, or `secret` or `credential` anywhere once the
/// separators are taken out (`secrets`, `secrets.d`, `mysecrets`, `secret-manager`, `SecretsManager`). A folder of code
/// named so is hidden too: a store hides under too many names to tell them apart, and the owner reads it himself.
pub fn is_secret_dir(name: &str) -> bool {
    let n = win_name(name);
    is_secret_common(&n) || names_a_store(&n)
}

/// A folder is held to the folder rule (no template), a file or a name of unknown kind to the file rule.
pub fn is_secret_entry(name: &str, dir: bool) -> bool {
    if dir {
        is_secret_dir(name)
    } else {
        is_secret_name(name)
    }
}

/// `secret` or `credential` in `n` (`win_name` form) once `.`, `-`, `_` and spaces are taken out: `MY_SECRETS.D`,
/// `Secret.cs`, `client-secret.json`.
fn names_a_store(n: &str) -> bool {
    let c = compact(n);
    c.contains("SECRET") || c.contains("CREDENTIAL")
}

/// `n` without `.`, `-`, `_` and spaces.
fn compact(n: &str) -> String {
    n.chars()
        .filter(|c| !matches!(c, '.' | '-' | '_' | ' '))
        .collect()
}

/// What hides a file and a folder alike; `n` in `win_name` form.
fn is_secret_common(n: &str) -> bool {
    // a copy of `.git` (`.git.bak`) holds its `config`, with the credentials a remote URL may carry; Mercurial's `hgrc` too
    unbacked(n) == ".GIT"
        || unbacked(n) == ".HG"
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
            "_NETRC", // the name git and curl read on Windows
            ".PGPASS",
            "_PGPASS",
            ".MY.CNF",
            ".S3CFG",
            ".VAULT-TOKEN",
        ]
        .iter()
        .any(|p| n.starts_with(p))
        || is_key_file(n)
        || is_key_file(unbacked(n))
}

/// `n` without the tails a backup or an editor adds, as often as they come: `SERVER.KEY.BAK`, `MY.KEY~`, `CERT.PEM.OLD`,
/// `SERVER.KEY_OLD`, `.SERVER.KEY.SWP`.
fn unbacked(n: &str) -> &str {
    let mut n = n;
    loop {
        let m = n.trim_end_matches('~');
        let m = [
            ".BAK", ".OLD", ".ORIG", ".BACKUP", ".BKP", ".SWP", ".SWO", ".SWN", "_OLD", "-OLD",
        ]
        .iter()
        .find_map(|t| m.strip_suffix(t))
        .unwrap_or(m);
        if m == n {
            return n;
        }
        n = m;
    }
}

/// A key or credentials file by its whole name or its ending; `n` in `win_name` form.
fn is_key_file(n: &str) -> bool {
    // whole names: a prefix would also hide `.dockerignore` or `.sshrc`-like project files
    [
        ".SSH",
        ".AWS",
        ".AZURE",
        ".KUBE",
        "KUBECONFIG",
        ".DOCKER",
        ".GNUPG",
        "WEB.CONFIG",
        "NUGET.CONFIG", // may hold `ClearTextPassword`
        "CONNECTIONSTRINGS.CONFIG",
        "PIP.INI", // an index address may carry a login
        "PIP.CONF",
        ".HTPASSWD",
        "HTPASSWD",
        ".BOTO",
        "SECRING.GPG",
        "PRIVATE.ASC",
        ".TERRAFORMRC", // a Terraform Cloud token
        "TERRAFORM.RC",
        ".YARNRC.YML", // an npmAuthToken of yarn 2 and later
    ]
    .contains(&n)
    || [
        ".PEM", ".KEY", ".PFX", ".P12", ".PKCS12", ".P8", ".KDBX", ".JKS", ".KEYSTORE", ".OVPN",
        ".PPK", ".KEYTAB", ".PUBLISHSETTINGS", ".TFVARS", ".TFVARS.JSON", ".TFSTATE",
    ]
    .iter()
    .any(|s| n.ends_with(s))
    // `terraform.tfstate.backup`, and the copy `terraform state mv` and `rm` leave: `terraform.tfstate.1700000000.backup`
    || (n.contains(".TFSTATE.") && n.ends_with(".BACKUP"))
    || n.strip_suffix(".JSON").is_some_and(is_cloud_key_stem)
    // a host's private key; its `.pub` is public
    || (n.starts_with("SSH_HOST_") && n.ends_with("_KEY"))
}

/// A Google Cloud key as it is downloaded: `<project>-<12 hex>`. A UUID ends so too, and a timestamp of 12 digits is
/// hex as well: neither is one (a real id is all digits once in 280).
fn is_cloud_key_stem(s: &str) -> bool {
    let uuid = s.len() >= 36
        && s.bytes().skip(s.len() - 36).enumerate().all(|(i, b)| {
            if matches!(i, 8 | 13 | 18 | 23) {
                b == b'-'
            } else {
                b.is_ascii_hexdigit()
            }
        });
    !uuid
        && s.rsplit_once('-').is_some_and(|(project, id)| {
            !project.is_empty()
                && id.len() == 12
                && id.bytes().all(|b| b.is_ascii_hexdigit())
                && id.bytes().any(|b| b.is_ascii_alphabetic())
        })
}

/// Extensions of source code and project files: a file named for settings or keys it handles (`AppSettings.razor`,
/// `ApiKeyService.ts`) is code, not a store. Any other extension (data, configuration, a backup, a note) may be one.
const CODE: &[&str] = &[
    ".CS", ".VB", ".FS", ".FSX", ".RS", ".TS", ".TSX", ".MTS", ".CTS", ".JS", ".JSX", ".MJS",
    ".CJS", ".PY", ".GO", ".JAVA", ".KT", ".KTS", ".SCALA", ".GROOVY", ".SWIFT", ".M", ".MM", ".C",
    ".H", ".CC", ".CPP", ".CXX", ".HPP", ".HH", ".RB", ".PHP", ".DART", ".LUA", ".PL", ".PM", ".R",
    ".JL", ".EX", ".EXS", ".ERL", ".HS", ".ML", ".CLJ", ".VUE", ".SVELTE", ".ZIG", ".NIM",
    ".CSPROJ", ".FSPROJ", ".VBPROJ", ".RAZOR", ".CSHTML", ".XAML", ".PS1", ".PSM1", ".SH", ".SQL",
    ".VBS",
];

/// Words after a dot that mark a template (`secrets.example.yaml`, `appsettings.sample.json`), which holds no secret.
const TEMPLATE: &[&str] = &["EXAMPLE", "SAMPLE", "TEMPLATE", "DIST"];

/// Named as a store of secrets, `n` in `win_name` form. A template (`TEMPLATE` after a dot) is none. Otherwise any name
/// that holds `secret` or `credential` once the separators are taken out, code too (`secrets.py`, `Secret.cs`,
/// `test_secrets.py`, `CredentialsProvider.ts`). A file of source code (`CODE`) is none otherwise (`AppSettings.cs`,
/// `ApiKeyService.ts`). Any other: a dotenv file under another name (`prod.env`), `apikey` or `vault_pass` anywhere
/// (`api_keys.json`, `.vault_pass`, `vault-password.txt`), `password`, `passwd` or `privatekey` anywhere
/// (`passwords.txt`, `private_key.xml`), `key` or `token` as the word before the extension
/// (`key.json`, `sa-key.json`, `tokens.json`, `oauth-token.txt`), `.dockercfg`, `auth.json` (Composer), known key files
/// (`serviceAccountKey.json`, `*-firebase-adminsdk-*.json`, `local.settings.json`, `client_secret_*.json`) and
/// `appsettings*` (`appsettings.json.bak`). A file with no extension whose last word is `token` (`github_token`). A file
/// with `kubeconfig` (or `kube_config`, `kube-config`) as a word of its name (`kubeconfig.yaml`, `admin.kubeconfig`,
/// `kube_config_cluster.yml`), but a note about one (`kubeconfig.md`, `.rst`).
fn is_secret_store(n: &str) -> bool {
    if n.split('.').skip(1).any(|w| TEMPLATE.contains(&w)) {
        return false;
    }
    if names_a_store(n) {
        return true;
    }
    if n.rfind('.').is_some_and(|i| CODE.contains(&&n[i..])) {
        return false;
    }
    // `word` as the last word of the part just before the extension part `ext`: `SA-KEY.JSON`, `SA KEY.JSON`,
    // `TOKEN.JSON.BAK`; the extension part without an editor's `~` or a tail after `-` or `_` (`TOKEN.JSON_OLD`)
    let parts: Vec<&str> = n.split('.').collect();
    let before = |word: &[&str], ext: &[&str]| {
        parts.windows(2).any(|p| {
            p[1].trim_end_matches('~')
                .split(['-', '_'])
                .next()
                .is_some_and(|e| ext.contains(&e))
                && p[0]
                    .rsplit(['-', '_', ' '])
                    .next()
                    .is_some_and(|w| word.contains(&w))
        })
    };
    let words: Vec<&str> = n.split(['-', '_', ' ']).collect();
    let c = compact(n);
    let stem = n.split('.').next().unwrap_or("");
    n.split('.').skip(1).any(|w| w == "ENV")
        || c.contains("APIKEY")
        || c.contains("VAULTPASS")
        || ["PASSWORD", "PASSWD", "PRIVATEKEY"]
            .iter()
            .any(|w| c.contains(w))
        || before(&["KEY", "KEYS"], &["JSON"])
        || before(&["TOKEN", "TOKENS"], &["JSON", "TXT", "YAML", "YML"])
        || (!n.contains('.') && words.len() > 1 && words.last() == Some(&"TOKEN"))
        || (![".MD", ".RST"].iter().any(|e| n.ends_with(e))
            && n.replace("KUBE_CONFIG", "KUBECONFIG")
                .replace("KUBE-CONFIG", "KUBECONFIG")
                .split(['.', '-', '_', ' '])
                .any(|w| w == "KUBECONFIG"))
        || [
            ".DOCKERCFG",
            "AUTH.JSON",
            "LOCAL.SETTINGS.JSON",
            "TOKEN.JSON",
            "ENV.JSON",
        ]
        .iter()
        .any(|w| n.starts_with(w))
        || ["SERVICEACCOUNT", "FIREBASE-ADMINSDK"]
            .iter()
            .any(|w| n.contains(w))
        || (n.contains('.')
            && ["APPSETTINGS", "SERVICE-ACCOUNT", "SERVICE_ACCOUNT"]
                .iter()
                .any(|w| stem.starts_with(w)))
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
        ".OVERCOMMIT.YML",
        ".PRE-COMMIT-CONFIG.YAML",
        // build tools that run what their settings name: a cargo alias or toolchain, yarn 1's yarn-path (.yarnrc.yml is a secret)
        ".CARGO",
        "RUST-TOOLCHAIN",
        "RUST-TOOLCHAIN.TOML",
        ".YARNRC",
    ]
    .contains(&n.as_str())
        // VS Code opens a workspace file with its own settings and tasks (`runOn: folderOpen`)
        || n.ends_with(".CODE-WORKSPACE")
        || is_hook_config(n.trim_start_matches('.'))
}

/// A config of lefthook (any of its names and formats) or simple-git-hooks; `n` in `win_name` form, leading dots off.
fn is_hook_config(n: &str) -> bool {
    n.rsplit_once('.').is_some_and(|(stem, ext)| {
        (stem.starts_with("LEFTHOOK") && ["YML", "YAML", "TOML", "JSON"].contains(&ext))
            || (stem == "SIMPLE-GIT-HOOKS" && ["JS", "CJS", "MJS", "JSON"].contains(&ext))
    })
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

/// Files of the project that its CLAUDE.md files, nested ones too, import with `@path` (relative to the importing file,
/// absolute or `~`, up to 5 hops), as upper-case paths below the root, each also as the canonical path it resolves to:
/// Claude Code loads them as memory too. shortcut: an import outside the project is not read for imports back into it.
pub fn memory_imports(root: &Path) -> Vec<String> {
    use std::io::Read;
    let mut found: Vec<String> = Vec::new();
    let mut todo: Vec<(String, usize)> = memory_files(root).into_iter().map(|f| (f, 0)).collect();
    while let Some((rel, hop)) = todo.pop() {
        let mut b = Vec::new();
        let Ok(f) = open(root, &rel) else { continue };
        if hop > 5 || f.take(1_000_000).read_to_end(&mut b).is_err() {
            continue;
        }
        // every `@path` counts, in code too: telling code apart can lose a real import, and a needless refusal is cheap
        // lossy: one stray byte must not switch the guard off; `\ ` is a space inside a path, kept whole through the split
        let text = String::from_utf8_lossy(&b).replace("\\ ", "\0");
        let dir = rel.rsplit_once('/').map_or("", |(d, _)| d);
        for w in text.split_whitespace() {
            // marks around an import (`**@x.md**`, a BOM) and the heading after `#` are no part of the file's name
            let w = w.trim_start_matches(|c: char| !c.is_alphanumeric() && c != '@');
            let Some(t) = w.strip_prefix('@') else {
                continue;
            };
            let t = t.split('#').next().unwrap_or("").replace('\0', " ");
            let t = t.trim_end_matches(['.', ',', ';', ':', ')', ']', '*', '_', '~', '`']);
            for p in imported(root, dir, t) {
                if !found.contains(&p) && found.len() < 1000 {
                    found.push(p.clone());
                    todo.push((p, hop + 1));
                }
            }
        }
    }
    found
}

/// The imports of a run, walked for once: the coder's writes change no CLAUDE.md and no imported file (both refused), a
/// command may, so it empties this.
pub type Imports = std::cell::RefCell<Option<Vec<String>>>;

pub fn imports_of<'a>(cache: &'a Imports, root: &Path) -> std::cell::RefMut<'a, Vec<String>> {
    std::cell::RefMut::map(cache.borrow_mut(), |c| {
        c.get_or_insert_with(|| memory_imports(root))
    })
}

/// The root's memory files and every CLAUDE.md below it. Links and `skip_dir` folders are not entered.
/// shortcut: the walk stops after 200 000 entries; a project that large loses the guard of the folders not reached.
fn memory_files(root: &Path) -> Vec<String> {
    let mut out: Vec<String> = ["CLAUDE.md", "CLAUDE.local.md", ".claude/CLAUDE.md"]
        .map(String::from)
        .to_vec();
    let mut dirs = vec![String::new()];
    let mut left = 200_000u32;
    while let Some(dir) = dirs.pop() {
        let Ok(entries) = std::fs::read_dir(root.join(&dir)) else {
            continue;
        };
        let entries: Vec<_> = entries.flatten().collect();
        let names: Vec<String> = entries
            .iter()
            .map(|e| e.file_name().to_string_lossy().into_owned())
            .collect();
        for (e, name) in entries.iter().zip(&names) {
            let Some(n) = left.checked_sub(1) else {
                return out;
            };
            left = n;
            let path = if dir.is_empty() {
                name.clone()
            } else {
                format!("{dir}/{name}")
            };
            if e.file_type().is_ok_and(|t| t.is_dir()) {
                if !crate::tools::skip_dir(name, &names) && win_name(name) != ".GIT" {
                    dirs.push(path);
                }
            } else if ["CLAUDE.MD", "CLAUDE.LOCAL.MD"].contains(&win_name(name).as_str()) {
                out.push(path);
            }
        }
    }
    out
}

/// Whether `full`, a path on a drive, may lie in `base`: the same drive, or a `base` that is a share (the root of a
/// project on a mapped drive reads `UNC\...`). A string check, no file-system call.
fn on_drive(full: &str, base: &str) -> bool {
    full.as_bytes().get(1) == Some(&b':')
        && (base.starts_with("UNC\\")
            || full
                .get(..2)
                .zip(base.get(..2))
                .is_some_and(|(a, b)| a.eq_ignore_ascii_case(b)))
}

/// What the import `t`, written in a file of the folder `dir`, names inside the project: the path as written and the one
/// it resolves to (a write target is compared in its canonical form, so a link or 8.3 name must match it).
fn imported(root: &Path, dir: &str, t: &str) -> Vec<String> {
    let text = root.to_string_lossy();
    let base = text.strip_prefix(r"\\?\").unwrap_or(&text);
    let drive = |p: &str| p.as_bytes().get(1) == Some(&b':');
    let full = if let Some(rest) = t.strip_prefix("~/").or_else(|| t.strip_prefix("~\\")) {
        match std::env::var("USERPROFILE") {
            Ok(home) => format!("{home}/{rest}"),
            Err(_) => return Vec::new(),
        }
    } else if drive(t) {
        t.to_owned()
    } else if t.is_empty() || t.contains(':') || t.starts_with('~') {
        return Vec::new();
    } else if t.starts_with(['/', '\\']) {
        // from the root of the project's drive
        format!("{}{t}", base.get(..2).filter(|_| drive(base)).unwrap_or(""))
    } else {
        format!("{base}/{dir}/{t}")
    };
    let parts = |p: &str| {
        let mut out: Vec<String> = Vec::new();
        for c in p.split(['/', '\\']) {
            match c {
                "" | "." => {}
                ".." => {
                    out.pop();
                }
                c => out.push(win_name(c)),
            }
        }
        out
    };
    let (there, here) = (parts(&full), parts(base));
    let written = there
        .strip_prefix(&here[..])
        .filter(|rest| !rest.is_empty())
        .map(|rest| rest.join("/"));
    // only a path on the project's drive is looked up (any drive for a project on a share): no other can lie inside it,
    // and a share named in a file is never asked, nor a mapped drive while the project is on a local one. shortcut: an import through a `subst` drive or a folder another drive is mounted in that leads
    // into the project is seen as written only; resolve those if anyone links a project so
    let real = on_drive(&full, base)
        .then(|| Path::new(&full).canonicalize().ok())
        .flatten()
        .and_then(|r| r.strip_prefix(root).ok().map(upper_rel))
        .filter(|r| !r.is_empty());
    written.into_iter().chain(real).collect()
}

/// `inside` in the form `memory_imports` gives.
fn upper_rel(inside: &Path) -> String {
    inside
        .components()
        .filter_map(|c| match c {
            Component::Normal(s) => Some(win_name(&s.to_string_lossy())),
            _ => None,
        })
        .collect::<Vec<_>>()
        .join("/")
}

/// A program or script cmd.exe would run by its bare name (`RUNNABLE`).
pub fn is_runnable_name(name: &str) -> bool {
    let n = win_name(name);
    RUNNABLE.iter().any(|e| n.ends_with(e))
}

/// `docker/config.json`, which may hold registry logins; the folder itself holds Dockerfiles and stays visible.
pub fn is_docker_config(p: &Path) -> bool {
    let mut up = p
        .components()
        .rev()
        .map(|c| win_name(&c.as_os_str().to_string_lossy()));
    up.next().is_some_and(|n| unbacked(&n) == "CONFIG.JSON")
        && up.next().as_deref() == Some("DOCKER")
}

// Deliberate: the denied names apply to every path component, so folders such as `secrets/`,
// `.env.d/` and `credentials/` are hidden too. The last one may be a file and is held to the file rule (a template
// is visible); the ones before it are folders, held to the folder rule.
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
        || is_docker_config(p)
        || is_secret_entry(last, false)
        || dirs.iter().any(|n| is_secret_entry(n, true))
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

/// `rel` below the root as the task gave it (through a junction or a mapped drive) as a relative path, else unchanged.
/// A string check: what it opens is still checked by its real path.
pub fn under<'a>(given: &Path, rel: &'a str) -> std::borrow::Cow<'a, str> {
    let low = |c: Component| c.as_os_str().to_string_lossy().to_lowercase();
    let mut at = Path::new(rel).components();
    if given
        .components()
        .all(|g| at.next().is_some_and(|c| low(c) == low(g)))
    {
        let tail = at.as_path().to_string_lossy();
        if !tail.is_empty() {
            return tail.into_owned().into();
        }
    }
    rel.into()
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
    // under the `\\?\` root Windows keeps a trailing dot or space, and such a file opens in no ordinary program
    if rest
        .split(['/', '\\'])
        .any(|c| c.ends_with(['.', ' ']) && c != "." && c != "..")
    {
        return Err(no("a name that ends with a dot or a space"));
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
            parent
                .canonicalize()
                // said only when the nearest folder that is there lies in the project
                .map_err(
                    |_| match parent.ancestors().find_map(|a| a.canonicalize().ok()) {
                        Some(a) if a.starts_with(root) => no("the folder does not exist"),
                        _ => outside(),
                    },
                )?
                .join(name)
        }
    };
    let inside = real.strip_prefix(root).map_err(|_| outside())?;
    if secret_in(inside) {
        return Err(no("secret file"));
    }
    Ok(real)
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
    inside_root(root, &final_path(&f))?;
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

/// The real path of `rel` when the coder may write it; every refusal of a write but the last checks of the temp file.
pub fn writable(root: &Path, rel: &str, imports: &Imports) -> Result<PathBuf, String> {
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
    // an imported file plants instructions in a later session just as CLAUDE.md itself would
    if imports_of(imports, root).contains(&upper_rel(inside)) {
        return Err(no("a file that CLAUDE.md imports with @, which Claude Code loads as memory; the owner edits it"));
    }
    Ok(real)
}

/// Write a project file all-or-nothing: a new temp file next to the target (`create_new`, never follows a
/// link, final path re-checked), then a rename over the target, which replaces a link instead of following it.
/// Any failure removes the temp file and leaves the original. Returns the path below the root (forward slashes).
pub fn write_atomic(
    root: &Path,
    rel: &str,
    content: &[u8],
    imports: &Imports,
) -> Result<String, String> {
    use std::io::Write;
    let real = writable(root, rel, imports)?;
    let inside = real
        .strip_prefix(root)
        .map_err(|_| no("not a path inside the project"))?;
    let tmp = real.with_file_name(temp_name());
    let was = real.exists();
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
        put(&tmp, &real).map_err(bad)
    })();
    done.map_err(|e| failed(&tmp, &real, was, e))?;
    Ok(inside.to_string_lossy().replace('\\', "/"))
}

/// Removes the temp file of a write that failed, unless the target was there and is gone: then it may be the only copy.
fn failed(tmp: &Path, real: &Path, was: bool, why: String) -> String {
    if was && !real.exists() {
        return format!("{why}; the new text is in {}", tmp.display());
    }
    let _ = std::fs::remove_file(tmp);
    why
}

/// The temp file takes the target's place. An existing file is replaced so that it keeps its attributes (hidden) and its
/// access rights; a new one, or a link swapped in (replaced, not followed), by a rename.
fn put(tmp: &Path, real: &Path) -> std::io::Result<()> {
    use std::os::windows::ffi::OsStrExt;
    use windows_sys::Win32::Storage::FileSystem::{ReplaceFileW, REPLACEFILE_IGNORE_MERGE_ERRORS};
    if !std::fs::symlink_metadata(real).is_ok_and(|m| m.is_file()) {
        return std::fs::rename(tmp, real);
    }
    let wide = |p: &Path| p.as_os_str().encode_wide().chain([0]).collect::<Vec<u16>>();
    let ok = unsafe {
        ReplaceFileW(
            wide(real).as_ptr(),
            wide(tmp).as_ptr(),
            std::ptr::null(),
            REPLACEFILE_IGNORE_MERGE_ERRORS,
            std::ptr::null(),
            std::ptr::null(),
        )
    };
    if ok != 0 {
        return Ok(());
    }
    let e = std::io::Error::last_os_error();
    // one way it fails leaves no target at all: the temp file is then the only copy and must not be removed
    if real.exists() {
        Err(e)
    } else {
        std::fs::rename(tmp, real)
    }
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

    /// A write that walks for the imports itself, as the first write of a run does.
    fn write_atomic(root: &Path, rel: &str, content: &[u8]) -> Result<String, String> {
        super::write_atomic(root, rel, content, &Imports::default())
    }

    #[test]
    fn a_failed_write_keeps_the_temp_file_when_it_may_be_the_only_copy() {
        let d = crate::testutil::tmp("only-copy");
        let (tmp, real) = (d.0.join("new.tmp"), d.0.join("a.txt"));
        std::fs::write(&tmp, "new").unwrap();
        let said = failed(&tmp, &real, true, "cannot write".into());
        assert!(tmp.exists() && said.contains("new.tmp"), "{said}");
        std::fs::write(&real, "old").unwrap();
        assert_eq!(failed(&tmp, &real, true, "no".into()), "no");
        assert!(!tmp.exists());
        std::fs::write(&tmp, "new").unwrap();
        std::fs::remove_file(&real).unwrap();
        failed(&tmp, &real, false, "no".into()); // a new file that could not be made
        assert!(!tmp.exists());
    }

    #[test]
    fn temp_names_are_unique_per_write() {
        assert_ne!(temp_name(), temp_name());
    }
    #[test]
    fn a_rewritten_file_stays_hidden() {
        use std::os::windows::fs::MetadataExt;
        let t = crate::testutil::tmp("hidden");
        let root = canon_root(&t.0.to_string_lossy()).unwrap();
        let p = root.join("a.txt");
        std::fs::write(&p, "old").unwrap();
        let ok = std::process::Command::new("attrib")
            .arg("+h")
            .arg(t.0.join("a.txt"))
            .status()
            .unwrap();
        assert!(ok.success());
        write_atomic(&root, "a.txt", b"new").unwrap();
        assert_eq!(std::fs::read_to_string(&p).unwrap(), "new");
        assert_eq!(std::fs::metadata(&p).unwrap().file_attributes() & 2, 2);
        assert_eq!(std::fs::read_dir(&root).unwrap().count(), 1);
    }
    #[test]
    fn names() {
        for n in [
            ".git",
            ".hg",
            ".HG.bak",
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
            "Secrets.Api",
            // the safe side: `secret` or `credential` anywhere hides a file, code and tests too
            "SecretsManager.cs",
            "secrets_manager.py",
            "CredentialsProvider.cs",
            "CredentialsProvider.ts",
            "UserCredentials.java",
            "SecretsManager.csproj",
            "Secrets.Api.csproj",
            "CredentialsView.xaml",
            "Get-Credentials.psm1",
            "rotate-secrets.sh",
            "secrets_schema.sql",
            "SecretsManager",
            "Secret.cs",
            "Credential.cs",
            "Secret.java",
            "credential.go",
            "secret.rs",
            "credential.json",
            "credential-helper.md",
            "test_secrets.py",
            "secrets_test.go",
            ".secrets.baseline",
            "mysecrets.yml",
            // key files under their usual names
            "prod.env",
            "config.env",
            "app.env",
            "prod.env.bak",
            "key.json",
            "sa-key.json",
            "gcloud-key.json",
            "api_keys.json",
            "apikey.txt",
            "AuthKey_ABCD1234.p8",
            ".dockercfg",
            "auth.json",
            "tokens.json",
            "oauth-token.json",
            "token.json.bak",
            ".vault_pass",
            "vault-password.txt",
            ".pgpass",
            "_pgpass",
            "_netrc",
            ".my.cnf",
            ".s3cfg",
            ".boto",
            ".vault-token",
            "htpasswd",
            "krb5.keytab",
            "cert.pkcs12",
            "secring.gpg",
            "private.asc",
            "ssh_host_rsa_key",
            "ssh_host_ed25519_key",
            "env.json",
            "github_token",
            "refresh_token",
            "sa key.json",
            "token.json~",
            "token.json_old",
            "token.json-old",
            "key.json~",
            // the JSON form of tfvars, a kubeconfig under another name, a key file's backup, a Terraform Cloud token
            "terraform.tfvars.json",
            "prod.auto.tfvars.json",
            "kubeconfig.yaml",
            "kubeconfig.bak",
            "config-kubeconfig",
            "admin.kubeconfig",
            "server.key.bak",
            "cert.pem.old",
            "my.key~",
            "id.pfx.orig",
            "prod.tfvars.bak~",
            "secring.gpg.bak",
            ".htpasswd.bak",
            "web.config.bak",
            ".terraformrc",
            "terraform.rc",
            // the names the tools themselves give: Terraform's copy of a state, RKE's kubeconfig, yarn's token, a vim swap file
            "terraform.tfstate.1700000000.backup",
            "kube_config_cluster.yml",
            "kube-config.yaml",
            ".yarnrc.yml",
            "server.key.backup",
            "server.key.bkp",
            ".server.key.swp",
            ".web.config.swp",
            // vim's second and third swap file, and the swap of a secret that is no key file
            "server.key.swo",
            ".id_rsa.swn",
            ".id_rsa.swp",
            ".appsettings.json.swp",
            ".env.swo",
            "server.key_old",
            // passwords in a file that is no source code, and the files of the tools that hold them
            "passwords.txt",
            "password.json",
            "db-password.yaml",
            "my_passwd",
            "private_key.txt",
            "privatekey.xml",
            "NuGet.Config",
            "site.publishsettings",
            "pip.ini",
            "pip.conf.bak",
            "connectionStrings.config",
            "server.key-old",
            ".git.bak",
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
            "appsettings.vb",
            // code named for settings or keys, templates, and names close to a key file
            "AppSettings.razor",
            "AppSettings.cshtml",
            "ApiKeyService.ts",
            "TokenStore.cs",
            "env.ts",
            "vite-env.d.ts",
            "environment.prod.ts",
            "secrets.example.yaml",
            "secrets.template.json",
            "appsettings.sample.json",
            "config.env.example",
            "AppSettings",
            "package.json",
            "tokenizer.json",
            "monkey.json",
            "keyboard.json",
            "keys.ts",
            "ssh_host_rsa_key.pub",
            "pubring.gpg",
            "public.asc",
            "token",
            "tokens",
            "design_tokens",
            "token_test.go",
            "environment.json",
            "reset_password.ts",
            "PasswordHasher.cs",
            "private_key.rs",
            "passwords.example.txt",
            "json_token.ts",
            "kubeconfig.go",
            "kubeconfig_test.go",
            "kubectl.yaml",
            "monkey.bak",
            "main.tf",
            "variables.tf",
            "terraform.tfvars.example",
            ".terraform.tfstate.lock.info",
            "monkey.swp",
            ".monkey.swo",
            ".main.rs.swp",
            "monkey_old",
            // a note about a kubeconfig
            "kubeconfig.md",
            "kube_config.rst",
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
            // a store folder under any name, and on the safe side a folder of code named for secrets
            "secrets.d",
            "credentials.d",
            "secrets.enc",
            "secrets.encrypted",
            "secrets.new",
            "secrets.orig",
            "secrets.tmp",
            "credentials.save",
            "secrets.v2",
            "secrets.2024",
            "mysecrets",
            "secretstore",
            "prodsecrets",
            "appsecrets",
            "credentialstore",
            "secrets.example",
            "my secrets",
            "SecretsManager",
            "Secrets.Api",
            "CredentialsProvider",
            "secret-manager",
            "aws-secrets-manager",
            "credential-provider",
            "secret_sharing",
            "secret-scanner",
            ".ssh.bak", // a backup of a key folder
            ".git.bak",
            ".ssh_old",
        ] {
            assert!(is_secret_dir(n), "{n}");
        }
        for n in ["AppSettings", "src", "keys", "tokens", "docker", "env"] {
            assert!(!is_secret_dir(n), "{n}");
        }
    }
    #[test]
    fn a_folder_named_for_secrets_hides_its_files() {
        let root = Path::new("C:/p/root");
        assert!(inside_root(root, Path::new("C:/p/root/src/Program.cs")).is_ok());
        assert!(inside_root(root, Path::new("C:/p/root/AppSettings/Program.cs")).is_ok());
        assert!(inside_root(root, Path::new("C:/p/root/secrets.example.yaml")).is_ok());
        assert!(inside_root(root, Path::new("C:/p/root/SecretsManager/Program.cs")).is_err());
        assert!(inside_root(root, Path::new("C:/p/root/Secrets.Api/Program.cs")).is_err());
        assert!(inside_root(root, Path::new("C:/p/root/secrets.d/x.yaml")).is_err());
        assert!(inside_root(root, Path::new("C:/p/root/mysecrets/a.txt")).is_err());
        assert!(inside_root(root, Path::new("C:/p/root/pkg/secret/secret.go")).is_err());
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
            "lefthook.toml",
            ".lefthook.json",
            "lefthook-local.toml",
            "lefthook_ci.yaml",
            "simple-git-hooks.json",
            "simple-git-hooks.mjs",
            ".simple-git-hooks.cjs",
            "simple-git-hooks.js",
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
            "lefthook.md",
            "src/lefthook.rs",
            "simple-git-hooks.md",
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
    fn files_that_claude_md_imports_are_not_written() {
        let d = crate::testutil::tmp("fence-imports");
        for dir in ["docs", "notes", ".claude"] {
            std::fs::create_dir_all(d.0.join(dir)).unwrap();
        }
        std::fs::write(
            d.0.join("CLAUDE.md"),
            "See @docs/rules.md and @./notes/x.md.\n",
        )
        .unwrap();
        std::fs::write(d.0.join(".claude/CLAUDE.md"), "@../more.md").unwrap();
        std::fs::write(d.0.join("docs/rules.md"), "also @deep.md").unwrap();
        let root = canon_root(d.0.to_str().unwrap()).unwrap();
        for p in [
            "docs/rules.md",
            "Docs/Rules.md",
            "notes/x.md",
            "more.md",
            "docs/deep.md",
        ] {
            assert!(write_atomic(&root, p, b"y").is_err(), "{p}");
        }
        assert_eq!(
            std::fs::read_to_string(d.0.join("docs/rules.md")).unwrap(),
            "also @deep.md"
        );
        assert!(write_atomic(&root, "docs/other.md", b"z").is_ok());
        // the forms Claude Code follows too: a heading after `#`, an escaped space, marks around it, a BOM, a byte that is no UTF-8
        for (memory, file) in [
            (&b"@docs/a.md#style"[..], "docs/a.md"),
            (b"@docs/my\\ rules.md", "docs/my rules.md"),
            (b"**@docs/b.md**", "docs/b.md"),
            (b"\xef\xbb\xbf@docs/c.md", "docs/c.md"),
            (b"\xff\n@docs/d.md", "docs/d.md"),
        ] {
            std::fs::write(d.0.join("CLAUDE.md"), memory).unwrap();
            assert!(write_atomic(&root, file, b"y").is_err(), "{file}");
        }
        // an import that leaves the project names no file inside it
        std::fs::write(d.0.join("CLAUDE.md"), "@../../README.md").unwrap();
        assert!(write_atomic(&root, "README.md", b"z").is_ok());
    }
    #[test]
    fn an_import_written_in_code_stays_protected() {
        let d = crate::testutil::tmp("fence-imports-code");
        std::fs::write(d.0.join("a.md"), "x").unwrap();
        let root = canon_root(d.0.to_str().unwrap()).unwrap();
        // `B` stands for a backtick
        for memory in [
            // an unbalanced fence in a nested list: its closer stands deeper than 3 spaces
            "- item:\n  - BBB\n    code\n    BBB\nSee @a.md\nBBB\nexample\nBBB\n",
            "see B@a.mdB here",
            "BBB\n@a.md\nBBB\n",
        ] {
            std::fs::write(d.0.join("CLAUDE.md"), memory.replace('B', "\u{60}")).unwrap();
            assert!(write_atomic(&root, "a.md", b"y").is_err(), "{memory:?}");
        }
    }

    #[test]
    fn a_file_imported_through_a_link_is_not_written_by_its_real_path() {
        let d = crate::testutil::tmp("fence-imports-link");
        std::fs::create_dir_all(d.0.join("docs")).unwrap();
        std::fs::write(d.0.join("docs/rules.md"), "x").unwrap();
        let _starts = crate::testutil::spawning();
        let made = std::process::Command::new("cmd")
            .args(["/c", "mklink", "/J"])
            .arg(d.0.join("link"))
            .arg(d.0.join("docs"))
            .stdout(std::process::Stdio::null())
            .status()
            .is_ok_and(|s| s.success());
        if !made {
            return eprintln!("skip junction: mklink /J failed");
        }
        std::fs::write(d.0.join("CLAUDE.md"), "@link/rules.md").unwrap();
        let root = canon_root(d.0.to_str().unwrap()).unwrap();
        assert!(write_atomic(&root, "docs/rules.md", b"y").is_err());
        assert_eq!(
            std::fs::read_to_string(d.0.join("docs/rules.md")).unwrap(),
            "x"
        );
    }
    #[test]
    fn files_imported_by_absolute_path_home_or_a_nested_claude_md_are_not_written() {
        let d = crate::testutil::tmp("fence-imports-far");
        for f in [
            "docs/abs.md",
            "docs/home.md",
            "sub/deep/nested.md",
            "sub/own.md",
        ] {
            std::fs::create_dir_all(d.0.join(f).parent().unwrap()).unwrap();
            std::fs::write(d.0.join(f), "x").unwrap();
        }
        let path = |p: &Path| p.display().to_string().replace(' ', "\\ ");
        // the temp folder is below the profile on Windows; TEMP may name it in the 8.3 form (`RUNNER~1`), as the absolute import then does
        let home = Path::new(&std::env::var_os("USERPROFILE").unwrap())
            .canonicalize()
            .unwrap();
        let real = d.0.canonicalize().unwrap();
        let from_home = real.strip_prefix(home).unwrap().join("docs/home.md");
        std::fs::write(
            d.0.join("CLAUDE.md"),
            format!(
                "@{}\n@~/{}\n",
                path(&d.0.join("docs/abs.md")),
                path(&from_home)
            ),
        )
        .unwrap();
        std::fs::write(d.0.join("sub/CLAUDE.md"), "@deep/nested.md\n").unwrap();
        let root = canon_root(d.0.to_str().unwrap()).unwrap();
        for f in ["docs/abs.md", "docs/home.md", "sub/deep/nested.md"] {
            let got = write_atomic(&root, f, b"planted");
            assert!(got.is_err_and(|e| e.contains("CLAUDE.md imports")), "{f}");
        }
        assert!(write_atomic(&root, "sub/own.md", b"y").is_ok());
    }

    #[test]
    fn an_import_on_another_drive_is_not_looked_up() {
        assert!(on_drive("c:/p/a.md", "C:/p"));
        assert!(!on_drive("Z:/p/a.md", "C:/p"));
        assert!(!on_drive("//server/share/a.md", "C:/p"));
        // a project on a mapped drive has a UNC root: `Z:/proj/a.md` may lie inside it
        assert!(on_drive("Z:/proj/a.md", r"UNC\server\share\proj"));
        assert!(!on_drive("//server/share/a.md", r"UNC\server\share"));
    }

    #[test]
    fn docker_config_and_cloud_key_files_are_hidden() {
        for n in [
            "my-project-1a2b3c4d5e6f.json",
            "my-project-3f2a9c1b7d4e.json",
            "my-project-3F2A9C1B7D4E.json.bak",
        ] {
            assert!(is_secret_name(n), "{n}");
        }
        for n in [
            "chart-3f2a9c1b7d4.json",
            "3f2a9c1b7d4e.json",
            "my-project-3f2a9c1b7d4z.json",
            // a UUID and a timestamp are no key id
            "550e8400-e29b-41d4-a716-446655440000.json",
            "user-550E8400-E29B-41D4-A716-44665544abcd.json",
            "report-202612220325.json",
        ] {
            assert!(!is_secret_name(n), "{n}");
        }
        let d = crate::testutil::tmp("fence-docker");
        std::fs::create_dir(d.0.join("Docker")).unwrap();
        for f in [
            "Docker/config.json",
            "Docker/config.json.bak",
            "Docker/compose.yml",
            "config.json",
        ] {
            std::fs::write(d.0.join(f), "x").unwrap();
        }
        let root = canon_root(d.0.to_str().unwrap()).unwrap();
        for f in ["docker/config.json", "Docker/config.json.bak"] {
            assert!(open(&root, f).is_err(), "{f}");
            assert!(write_atomic(&root, f, b"y").is_err(), "{f}");
        }
        assert!(open(&root, "Docker/compose.yml").is_ok() && open(&root, "config.json").is_ok());
        let ctx = crate::tools::Ctx::new(
            root,
            1000,
            crate::limits::Deadline::new(60),
            crate::tools::MAX_ENTRIES,
            false,
            Vec::new(),
        );
        let listed = crate::tools::call(
            &ctx,
            "list_files",
            &serde_json::json!({"pattern": "*"}),
            1000,
        );
        assert!(
            listed.ends_with("answer]\nDocker/compose.yml\nconfig.json"),
            "{listed}"
        );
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
            "src/util.py ",
            "notes.",
            r"a.\b",
            "dir /x",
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
            "./src/../a.rs",
        ] {
            assert!(pre_check(root, p).is_ok(), "{p}");
        }
    }
}
