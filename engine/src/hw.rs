use crate::proto::{Gpu, Hardware};
use std::process::{Command, Stdio};

pub fn detect() -> Hardware {
    let mut gpus = nvidia();
    if gpus.is_empty() {
        gpus = registry();
    }
    Hardware {
        gpus,
        ram_mb: ram_mb(),
        cores: std::thread::available_parallelism().map_or(1, |n| n.get() as u64),
    }
}

fn nvidia() -> Vec<Gpu> {
    let mut c = Command::new("nvidia-smi");
    c.args(["--query-gpu=name,memory.total", "--format=csv,noheader,nounits"]);
    c.env_remove("ALETHITE_OPENROUTER_KEY");
    run_limited(&mut c).map(|s| parse_nvidia(&s)).unwrap_or_default()
}

pub fn parse_nvidia(s: &str) -> Vec<Gpu> {
    s.lines()
        .filter_map(|l| {
            let (n, m) = l.rsplit_once(',')?;
            Some(Gpu { name: n.trim().into(), vram_mb: m.trim().parse().ok()? })
        })
        .collect()
}

/// Display adapters' qwMemorySize (Win32_VideoController.AdapterRAM caps at 4 GB).
fn registry() -> Vec<Gpu> {
    let k = r"HKLM\SYSTEM\CurrentControlSet\Control\Class\{4d36e968-e325-11ce-bfc1-08002be10318}";
    let mut c = Command::new("reg");
    c.args(["query", k, "/s"]);
    c.env_remove("ALETHITE_OPENROUTER_KEY");
    run_limited(&mut c).map(|s| parse_reg(&s)).unwrap_or_default()
}

/// stdout of a successful command; killed after 10 s (None = no data).
fn run_limited(c: &mut Command) -> Option<String> {
    use std::io::Read;
    let mut ch = c.stdin(Stdio::null()).stdout(Stdio::piped()).stderr(Stdio::null()).spawn().ok()?;
    let mut out = ch.stdout.take()?;
    // Reader thread so a full pipe cannot block the child.
    let rd = std::thread::spawn(move || {
        let mut s = Vec::new();
        let _ = out.read_to_end(&mut s);
        s
    });
    let end = std::time::Instant::now() + std::time::Duration::from_secs(10);
    let ok = loop {
        match ch.try_wait() {
            Ok(Some(st)) => break st.success(),
            Ok(None) if std::time::Instant::now() < end => std::thread::sleep(std::time::Duration::from_millis(50)),
            _ => {
                let _ = ch.kill();
                let _ = ch.wait();
                break false;
            }
        }
    };
    let bytes = rd.join().ok()?;
    ok.then(|| String::from_utf8_lossy(&bytes).into_owned())
}

pub fn parse_reg(s: &str) -> Vec<Gpu> {
    let (mut out, mut name, mut mem) = (vec![], String::new(), 0u64);
    let mut flush = |name: &mut String, mem: &mut u64| {
        if *mem > 0 {
            out.push(Gpu { name: std::mem::take(name), vram_mb: *mem >> 20 });
        }
        name.clear();
        *mem = 0;
    };
    for l in s.lines() {
        let p: Vec<&str> = l.split_whitespace().collect();
        if l.starts_with("HKEY") {
            flush(&mut name, &mut mem);
        } else if p.len() >= 3 && p[0] == "DriverDesc" {
            name = p[2..].join(" ");
        } else if p.len() >= 3 && p[0] == "HardwareInformation.qwMemorySize" {
            let v = p[2..].join("");
            mem = if p[1] == "REG_QWORD" {
                u64::from_str_radix(v.trim_start_matches("0x"), 16).unwrap_or(0)
            } else {
                // REG_BINARY: little-endian hex bytes
                (0..v.len() / 2).rev().fold(0u64, |a, i| (a << 8) | u64::from_str_radix(&v[i * 2..i * 2 + 2], 16).unwrap_or(0))
            };
        }
    }
    flush(&mut name, &mut mem);
    out
}

#[cfg(windows)]
fn ram_mb() -> u64 {
    #[repr(C)]
    struct MemStatus {
        len: u32,
        load: u32,
        total_phys: u64,
        rest: [u64; 6],
    }
    extern "system" {
        fn GlobalMemoryStatusEx(s: *mut MemStatus) -> i32;
    }
    let mut s = MemStatus { len: std::mem::size_of::<MemStatus>() as u32, load: 0, total_phys: 0, rest: [0; 6] };
    // SAFETY: s is a valid MEMORYSTATUSEX-shaped struct (64 bytes) with len set.
    if unsafe { GlobalMemoryStatusEx(&mut s) } != 0 {
        s.total_phys >> 20
    } else {
        0
    }
}

#[cfg(not(windows))]
fn ram_mb() -> u64 {
    // shortcut: Windows-only product; Linux reads /proc/meminfo.
    std::fs::read_to_string("/proc/meminfo")
        .ok()
        .and_then(|s| s.lines().next()?.split_whitespace().nth(1)?.parse::<u64>().ok())
        .map_or(0, |kb| kb >> 10)
}

#[cfg(test)]
mod tests {
    use super::*;
    #[test]
    fn nvidia_lines() {
        let g = parse_nvidia("NVIDIA GeForce RTX 3060, 12288\n");
        assert_eq!((g[0].name.as_str(), g[0].vram_mb), ("NVIDIA GeForce RTX 3060", 12288));
    }
    #[test]
    fn reg_binary_and_qword() {
        let s = "HKEY_X\\0000\n    DriverDesc    REG_SZ    Card A\n    HardwareInformation.qwMemorySize    REG_QWORD    0x200000000\nHKEY_X\\0001\n    DriverDesc    REG_SZ    Card B\n    HardwareInformation.qwMemorySize    REG_BINARY    0000004000000000\nHKEY_X\\0002\n    DriverDesc    REG_SZ    Intel\n";
        let g = parse_reg(s);
        assert_eq!(g.len(), 2);
        assert_eq!((g[0].vram_mb, g[1].vram_mb), (8192, 1024));
        assert_eq!(g[1].name, "Card B");
    }
}
