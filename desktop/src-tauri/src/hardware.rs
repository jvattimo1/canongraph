// Hardware detection (CanonGraph 2.1, Track C): what this Mac can run, and whether heavy
// background model work should run RIGHT NOW.
//
// TWO QUESTIONS, TWO COSTS.
//
//   * `detect()` — the full picture for Settings → AI and the tier recommendation: RAM, chip,
//     performance cores, GPU cores / Metal, free disk where models live, power, thermal state,
//     memory pressure. It spawns a handful of short system tools (sysctl, vm_stat, pmset, df,
//     ioreg), so it is called when the page asks, not in a loop.
//
//   * `power_state()` — only what the SCHEDULER needs every few seconds: AC vs battery, memory
//     pressure, thermal throttling. Three cheap probes.
//
// EVERYTHING HERE IS BEST-EFFORT AND NEVER BLOCKS A FEATURE ON ITS OWN. A field that cannot be
// read is `None`, and `None` is treated as "no reason to pause" — refusing to run on a machine we
// merely cannot read would disable the feature for a reason nobody could fix (the same rule the
// RAM gate in models.rs follows). The parsers are pure so every branch is testable on any host.

use serde::Serialize;
use std::path::Path;

#[derive(Clone, Debug, Serialize, PartialEq, Default)]
pub struct Chip {
    /// `machdep.cpu.brand_string`, e.g. "Apple M5 Max".
    pub name: Option<String>,
    pub apple_silicon: bool,
    /// 1 for M1 … 5 for M5. `None` on Intel or an unrecognised name.
    pub generation: Option<u8>,
    /// "base" | "Pro" | "Max" | "Ultra".
    pub variant: Option<String>,
    pub performance_cores: Option<u32>,
    pub efficiency_cores: Option<u32>,
    pub gpu_cores: Option<u32>,
    /// Every Apple Silicon GPU speaks Metal; llama.cpp's Metal backend is what runs the model.
    pub metal: bool,
}

#[derive(Clone, Debug, Serialize, PartialEq, Default)]
pub struct PowerState {
    /// `Some(true)` on AC, `Some(false)` on battery, `None` = unknown (a desktop Mac reports
    /// "AC Power" and no battery; an unreadable pmset is unknown).
    pub on_ac: Option<bool>,
    pub battery_percent: Option<u8>,
    /// "normal" | "warn" | "critical" (kern.memorystatus_vm_pressure_level 1/2/4).
    pub memory_pressure: Option<String>,
    /// "nominal" | "throttled" — from `pmset -g therm`. Cheap, but coarse: macOS only records a
    /// level once it has actually limited the CPU.
    pub thermal: Option<String>,
}

#[derive(Clone, Debug, Serialize, PartialEq)]
pub struct HardwareInfo {
    pub total_ram_bytes: Option<u64>,
    pub available_ram_bytes: Option<u64>,
    /// What the GPU may map: `iogpu.wired_limit_mb` when the user raised it, else the macOS
    /// default working-set estimate (see `gpu_budget`). The number the tier arithmetic uses.
    pub gpu_budget_bytes: Option<u64>,
    pub chip: Chip,
    pub free_disk_bytes: Option<u64>,
    pub power: PowerState,
}

// ── pure parsers ───────────────────────────────────────────────────────────────────────────────

/// "Apple M5 Max" → (generation 5, "Max"); "Apple M2" → (2, "base"); anything else → None.
pub fn parse_chip_name(name: &str) -> (bool, Option<u8>, Option<String>) {
    let n = name.trim();
    let Some(rest) = n.strip_prefix("Apple M") else { return (false, None, None) };
    let digits: String = rest.chars().take_while(|c| c.is_ascii_digit()).collect();
    let generation = digits.parse::<u8>().ok();
    let tail = rest[digits.len()..].trim();
    let variant = match tail {
        "" => "base",
        t if t.eq_ignore_ascii_case("pro") => "Pro",
        t if t.eq_ignore_ascii_case("max") => "Max",
        t if t.eq_ignore_ascii_case("ultra") => "Ultra",
        _ => return (true, generation, None),
    };
    (true, generation, Some(variant.to_string()))
}

/// `pmset -g batt` → (on_ac, battery_percent).
///
///   Now drawing from 'Battery Power'
///    -InternalBattery-0 (id=35782755)	92%; discharging; 0:55 remaining present: true
pub fn parse_pmset_batt(text: &str) -> (Option<bool>, Option<u8>) {
    let mut on_ac = None;
    let mut pct = None;
    for line in text.lines() {
        if let Some(src) = line.split("drawing from '").nth(1) {
            let src = src.split('\'').next().unwrap_or("");
            on_ac = match src {
                "AC Power" => Some(true),
                "Battery Power" => Some(false),
                // "UPS Power" and anything new: not a battery we should protect, not AC either.
                _ => None,
            };
        }
        if pct.is_none() && line.contains("InternalBattery") {
            pct = line
                .split(|c: char| c.is_whitespace() || c == ';')
                .find_map(|tok| tok.strip_suffix('%').and_then(|n| n.parse::<u8>().ok()));
        }
    }
    (on_ac, pct)
}

/// `kern.memorystatus_vm_pressure_level` → "normal" | "warn" | "critical".
pub fn pressure_name(level: u32) -> Option<&'static str> {
    match level {
        1 => Some("normal"),
        2 => Some("warn"),
        4 => Some("critical"),
        _ => None,
    }
}

/// `pmset -g therm`. With nothing recorded it says "No thermal warning level has been recorded";
/// under load it prints `CPU_Speed_Limit = 80` (percent) and/or a non-zero warning level.
pub fn parse_pmset_therm(text: &str) -> Option<String> {
    let mut saw_anything = false;
    for line in text.lines() {
        let l = line.trim();
        if l.is_empty() {
            continue;
        }
        saw_anything = true;
        if let Some((k, v)) = l.split_once('=') {
            let k = k.trim();
            let v: i64 = match v.trim().parse() {
                Ok(v) => v,
                Err(_) => continue,
            };
            if k.eq_ignore_ascii_case("CPU_Speed_Limit") && v < 100 {
                return Some("throttled".into());
            }
            if k.to_ascii_lowercase().contains("warning") && v > 0 {
                return Some("throttled".into());
            }
        }
    }
    saw_anything.then(|| "nominal".to_string())
}

/// `df -Pk <dir>` → available bytes on that filesystem.
pub fn parse_df(text: &str) -> Option<u64> {
    let line = text.lines().nth(1)?;
    let kb: u64 = line.split_whitespace().nth(3)?.parse().ok()?;
    Some(kb * 1024)
}

/// `"gpu-core-count" = 32` somewhere in `ioreg -rc AGXAccelerator -d1`.
pub fn parse_gpu_cores(text: &str) -> Option<u32> {
    text.lines().find_map(|l| {
        let (k, v) = l.split_once('=')?;
        (k.trim_start_matches(|c: char| c == '|' || c.is_whitespace()).trim() == "\"gpu-core-count\"").then(|| v.trim().parse().ok())?
    })
}

/// How much of unified memory Metal will let one process wire. macOS's default
/// `recommendedMaxWorkingSetSize` is roughly two thirds of RAM on smaller machines and three
/// quarters from 36 GB up (llama.cpp prints it at load: 36 GB M-series → ~27 GB). A user who raised
/// `iogpu.wired_limit_mb` gets that number instead.
pub fn gpu_budget(total: u64, wired_limit_mb: Option<u64>) -> u64 {
    if let Some(mb) = wired_limit_mb.filter(|m| *m > 0) {
        return (mb << 20).min(total);
    }
    const GB36: u64 = 36 << 30;
    if total >= GB36 { total / 4 * 3 } else { total / 3 * 2 }
}

// ── probes ─────────────────────────────────────────────────────────────────────────────────────

#[cfg(target_os = "macos")]
fn run(prog: &str, args: &[&str]) -> Option<String> {
    let out = std::process::Command::new(prog).args(args).output().ok()?;
    out.status.success().then(|| String::from_utf8_lossy(&out.stdout).into_owned())
}

#[cfg(target_os = "macos")]
fn sysctl(name: &str) -> Option<String> {
    run("/usr/sbin/sysctl", &["-n", name]).map(|s| s.trim().to_string()).filter(|s| !s.is_empty())
}

/// The scheduler's probe: AC/battery, memory pressure, thermal. Cheap enough to poll.
pub fn power_state() -> PowerState {
    #[cfg(target_os = "macos")]
    {
        let (on_ac, battery_percent) = run("/usr/bin/pmset", &["-g", "batt"]).map(|t| parse_pmset_batt(&t)).unwrap_or((None, None));
        let memory_pressure = sysctl("kern.memorystatus_vm_pressure_level")
            .and_then(|s| s.parse().ok())
            .and_then(pressure_name)
            .map(str::to_string);
        let thermal = run("/usr/bin/pmset", &["-g", "therm"]).and_then(|t| parse_pmset_therm(&t));
        PowerState { on_ac, battery_percent, memory_pressure, thermal }
    }
    #[cfg(not(target_os = "macos"))]
    {
        PowerState::default()
    }
}

pub fn detect(models_dir: &Path) -> HardwareInfo {
    let mem = crate::models::mem_info();
    #[cfg(target_os = "macos")]
    let (chip, free_disk_bytes, wired) = {
        let name = sysctl("machdep.cpu.brand_string");
        let (apple_silicon, generation, variant) = name.as_deref().map(parse_chip_name).unwrap_or((false, None, None));
        let num = |k: &str| sysctl(k).and_then(|s| s.parse::<u32>().ok());
        let gpu_cores = if apple_silicon {
            run("/usr/sbin/ioreg", &["-rc", "AGXAccelerator", "-d1"]).and_then(|t| parse_gpu_cores(&t))
        } else {
            None
        };
        // The models dir may not exist yet; its nearest existing ancestor is on the same volume.
        let mut probe = models_dir.to_path_buf();
        while !probe.exists() {
            if !probe.pop() {
                break;
            }
        }
        let free = run("/bin/df", &["-Pk", &probe.display().to_string()]).and_then(|t| parse_df(&t));
        let chip = Chip {
            name,
            apple_silicon,
            generation,
            variant,
            performance_cores: num("hw.perflevel0.physicalcpu"),
            efficiency_cores: num("hw.perflevel1.physicalcpu"),
            gpu_cores,
            metal: apple_silicon,
        };
        (chip, free, sysctl("iogpu.wired_limit_mb").and_then(|s| s.parse::<u64>().ok()))
    };
    #[cfg(not(target_os = "macos"))]
    let (chip, free_disk_bytes, wired): (Chip, Option<u64>, Option<u64>) = {
        let _ = models_dir;
        (Chip::default(), None, None)
    };
    HardwareInfo {
        total_ram_bytes: mem.map(|m| m.total_bytes),
        available_ram_bytes: mem.map(|m| m.available_bytes),
        gpu_budget_bytes: mem.map(|m| gpu_budget(m.total_bytes, wired)),
        chip,
        free_disk_bytes,
        power: power_state(),
    }
}

// ── the scheduling policy ──────────────────────────────────────────────────────────────────────

/// Should HEAVY BACKGROUND model work (relation/property filling, schema design, re-extraction,
/// spot-check scoring, overnight batch) wait? `Some(reason)` = paused, and the reason is the
/// sentence the UI shows ("paused: on battery"). Interactive answers are never paused by this —
/// the user asked for them — and ingest never waits on a model at all.
///
/// Order is the order a user would want to hear it: battery first (the most common, and the one
/// they can fix by plugging in), then memory pressure, then heat.
pub fn background_pause(p: &PowerState) -> Option<String> {
    if p.on_ac == Some(false) {
        return Some("on battery".into());
    }
    match p.memory_pressure.as_deref() {
        Some("warn") | Some("critical") => return Some("memory pressure".into()),
        _ => {}
    }
    if p.thermal.as_deref() == Some("throttled") {
        return Some("the Mac is running hot".into());
    }
    None
}

#[tauri::command]
pub fn cg_hardware(state: tauri::State<'_, crate::models::ModelManager>) -> HardwareInfo {
    detect(&state.dir)
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn chip_names_become_generation_and_variant() {
        assert_eq!(parse_chip_name("Apple M5 Max"), (true, Some(5), Some("Max".into())));
        assert_eq!(parse_chip_name("Apple M1"), (true, Some(1), Some("base".into())));
        assert_eq!(parse_chip_name("Apple M3 Pro"), (true, Some(3), Some("Pro".into())));
        assert_eq!(parse_chip_name("Apple M2 Ultra"), (true, Some(2), Some("Ultra".into())));
        assert_eq!(parse_chip_name("Intel(R) Core(TM) i9-9980HK CPU @ 2.40GHz"), (false, None, None));
    }

    /// The literal output of this M5 Max on battery, and a desktop on AC.
    ///
    /// DELIBERATE-BREAK (applied, failed, restored): matching `"Battery"` instead of the exact
    /// `'Battery Power'` source made the AC fixture below — whose battery line also contains the
    /// word — read as on-battery, and this test failed.
    #[test]
    fn pmset_batt_reads_the_power_source_and_percent() {
        let batt = "Now drawing from 'Battery Power'\n -InternalBattery-0 (id=35782755)\t92%; discharging; 0:55 remaining present: true\n";
        assert_eq!(parse_pmset_batt(batt), (Some(false), Some(92)));
        let ac = "Now drawing from 'AC Power'\n -InternalBattery-0 (id=1)\t100%; charged; 0:00 remaining present: true\n";
        assert_eq!(parse_pmset_batt(ac), (Some(true), Some(100)));
        assert_eq!(parse_pmset_batt("Now drawing from 'AC Power'\n"), (Some(true), None), "a desktop: no battery");
        assert_eq!(parse_pmset_batt(""), (None, None));
    }

    #[test]
    fn thermal_pressure_df_and_gpu_parsers() {
        let quiet = "Note: No thermal warning level has been recorded\nNote: No performance warning level has been recorded\n";
        assert_eq!(parse_pmset_therm(quiet).as_deref(), Some("nominal"));
        assert_eq!(parse_pmset_therm("CPU_Scheduler_Limit \t= 100\nCPU_Available_CPUs \t= 18\nCPU_Speed_Limit \t= 70\n").as_deref(), Some("throttled"));
        assert_eq!(parse_pmset_therm("CPU_Speed_Limit \t= 100\n").as_deref(), Some("nominal"));
        assert_eq!(parse_pmset_therm(""), None);
        assert_eq!(pressure_name(1), Some("normal"));
        assert_eq!(pressure_name(4), Some("critical"));
        assert_eq!(pressure_name(0), None);
        let df = "Filesystem 1024-blocks Used Available Capacity Mounted on\n/dev/disk3s1s1 1942700360 12345 1500000000 1% /\n";
        assert_eq!(parse_df(df), Some(1_500_000_000 * 1024));
        assert_eq!(parse_gpu_cores("  | \"model\" = \"Apple M5 Max\"\n  | \"gpu-core-count\" = 32\n"), Some(32));
    }

    #[test]
    fn the_gpu_budget_follows_macos_defaults_unless_raised() {
        const GB: u64 = 1 << 30;
        assert_eq!(gpu_budget(36 * GB, None), 27 * GB);
        assert_eq!(gpu_budget(16 * GB, None), 16 * GB / 3 * 2);
        assert_eq!(gpu_budget(36 * GB, Some(0)), 27 * GB, "0 = the default is in force");
        assert_eq!(gpu_budget(64 * GB, Some(60 * 1024)), 60 * GB);
        assert_eq!(gpu_budget(16 * GB, Some(64 * 1024)), 16 * GB, "never more than the machine has");
    }

    /// DELIBERATE-BREAK (applied, failed, restored): returning `None` for `on_ac == Some(false)`
    /// (i.e. pausing only on memory pressure) failed the first assertion — heavy passes would have
    /// drained the battery.
    #[test]
    fn background_work_pauses_on_battery_pressure_and_heat_but_not_on_unknown() {
        let p = |ac: Option<bool>, mp: Option<&str>, th: Option<&str>| PowerState {
            on_ac: ac,
            battery_percent: None,
            memory_pressure: mp.map(str::to_string),
            thermal: th.map(str::to_string),
        };
        assert_eq!(background_pause(&p(Some(false), Some("normal"), None)).as_deref(), Some("on battery"));
        assert_eq!(background_pause(&p(Some(true), Some("warn"), None)).as_deref(), Some("memory pressure"));
        assert_eq!(background_pause(&p(Some(true), Some("critical"), None)).as_deref(), Some("memory pressure"));
        assert_eq!(background_pause(&p(Some(true), Some("normal"), Some("throttled"))).as_deref(), Some("the Mac is running hot"));
        assert_eq!(background_pause(&p(Some(true), Some("normal"), Some("nominal"))), None);
        assert_eq!(background_pause(&p(None, None, None)), None, "unreadable is not a reason to pause");
        assert_eq!(background_pause(&p(Some(false), Some("critical"), None)).as_deref(), Some("on battery"), "battery is named first");
    }

    /// Not a unit test: prints what this machine reports. `cargo test print_this_machine -- --ignored --nocapture`.
    #[test]
    #[ignore]
    fn print_this_machine() {
        let hw = detect(std::path::Path::new("/"));
        println!("{}", serde_json::to_string_pretty(&hw).unwrap());
        println!("background pause: {:?}", background_pause(&hw.power));
    }
}
