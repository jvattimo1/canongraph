// The local-model manager (Phase 5, part A): a compiled-in catalog of downloadable models,
// resumable + sha256-verified downloads into `<app data>/models`, "use a local file", and the RAM
// arithmetic that decides which model this machine should run.
//
// THE RULES THIS MODULE EXISTS TO KEEP:
//
//   * A model file is never trusted by name. Every catalog entry is pinned to a Hugging Face COMMIT
//     (never `main`, which the repo owner can move under us) and to the sha256 the Hub's LFS
//     metadata reports for that file. A download is hashed as it streams and is only renamed into
//     place — atomically, in the same directory — once the digest matches. A `.gguf` that exists
//     under its final name was verified (or explicitly imported as unverified, which its manifest
//     says in so many words).
//
//   * The webview names things; Rust touches the disk. The page may ask for "qwen3.5-4b-q4km" or
//     hand over a path the user chose; it never gets a filesystem permission of its own, exactly as
//     `cg_expand_paths` and `cg_pick_files` already work. No capability is granted for any of this:
//     these are app commands (`generate_handler!`), which the ACL does not gate — see
//     `acl::cg_call_stays_reachable_without_being_named_in_a_capability`.
//
//   * An interrupted download is resumed, not restarted. 2.7 GB on a hotel connection must not be
//     lost to one dropped socket, so the `.part` survives cancellation and failure (except a
//     digest mismatch, where the bytes are provably wrong and resuming would only preserve them).

use super::lock;
use serde::{Deserialize, Serialize};
use sha2::{Digest, Sha256};
use std::collections::HashMap;
use std::fs::{self, File, OpenOptions};
use std::io::{Read, Seek, SeekFrom, Write};
use std::path::{Path, PathBuf};
use std::sync::atomic::{AtomicBool, Ordering};
use std::sync::{Arc, Mutex};
use std::time::{Duration, Instant, SystemTime, UNIX_EPOCH};
use tauri::{Emitter, Manager};

/// The event the webview subscribes to for download / import progress. Listening needs only the
/// already-granted `core:event:allow-listen`; nothing new is added to capabilities/main.toml.
pub const PROGRESS_EVENT: &str = "models://progress";

/// The catalog, compiled into the binary. Changing a model is a code change with a review, not a
/// file someone can edit on disk next to the app.
const CATALOG_JSON: &str = include_str!("model_catalog.json");

/// How often, at most, a progress event is emitted while bytes are flowing. A 2.7 GB download in
/// 64 KB chunks is ~42,000 chunks; emitting per chunk would flood the IPC bridge for nothing.
const PROGRESS_EVERY: Duration = Duration::from_millis(250);

/// Headroom when the model's own runtime overhead cannot be read from the catalog (an imported,
/// unverified file): KV cache + compute buffers + the server itself.
const UNKNOWN_MODEL_OVERHEAD: u64 = 3 << 29; // 1.5 GiB

/// What every CONDUCTOR must be able to do. Only `conductor` exists today; the field is there so
/// the UI can group models by job and a second job can be added without a schema change.
const PURPOSES: &[&str] = &["conductor"];

/// The runtimes a catalog model can be served by (Track C). `llama` = the bundled llama-server
/// (GGUF, Metal). `colibri` = the EXPERIMENTAL Colibri engine (safetensors, experts streamed from
/// disk) — opt-in, overnight batch only; see llm_server.rs.
pub const RUNTIMES: &[&str] = &["llama", "colibri"];
/// Tiers, smallest first. `overnight` is never auto-recommended: it is an experimental opt-in.
pub const TIERS: &[&str] = &["lite", "standard", "max", "overnight"];
const SPEED_CLASSES: &[&str] = &["fast", "moderate", "slow", "batch"];
/// What a model is used FOR — shown per tier, and what the scheduler keys on.
const USES: &[&str] = &["answers", "extraction", "schema_design", "overnight_batch"];
/// Licences a catalog entry may carry. Anything not Apache-2.0 must be marked experimental (the
/// shipped default path stays Apache-2.0 end to end).
// Qwen Community License 1.0 was REMOVED (2026-09-27 licence audit): its §2 requires a separate
// licence for "AI Work Assistant" products, which CanonGraph is. Nothing under it ships, in any build.
const LICENSES: &[&str] = &["Apache-2.0", "MIT"];

// ── the catalog ────────────────────────────────────────────────────────────────────────────────

#[derive(Clone, Debug, Serialize, Deserialize, PartialEq)]
pub struct CatalogEntry {
    pub id: String,
    pub display_name: String,
    pub purpose: String,
    pub params: String,
    pub quant: String,
    pub license: String,
    pub license_url: String,
    pub base_model: String,
    pub repo: String,
    pub commit: String,
    pub file: String,
    pub url: String,
    pub size_bytes: u64,
    pub sha256: String,
    pub context: u32,
    /// KV cache + compute buffers + process, on top of the weights. Used by the RAM gate.
    pub runtime_overhead_bytes: u64,
    /// Below this much TOTAL memory the model is not recommended (the UI still lets the user pick
    /// it; the RAM gate at start-time is what actually refuses).
    pub recommended_min_total_ram_bytes: u64,
    #[serde(default)]
    pub default: bool,
    // ── Track C: tiers ──
    /// "llama" | "colibri".
    #[serde(default = "default_runtime")]
    pub runtime: String,
    /// One of `TIERS`.
    pub tier: String,
    /// The model the tier recommends (exactly one per non-empty tier).
    #[serde(default)]
    pub tier_default: bool,
    /// "fast" | "moderate" | "slow" | "batch" — measured where the report says so, not guessed.
    pub speed_class: String,
    /// Subset of `USES`.
    pub uses: Vec<String>,
    /// One sentence the UI shows under the model.
    pub summary: String,
    #[serde(default)]
    pub experimental: bool,
    /// RAM kept RESIDENT when that is less than the weights (Colibri streams experts from disk).
    /// `None` = the whole file is resident (llama.cpp mmaps and wires all of it).
    #[serde(default)]
    pub resident_bytes: Option<u64>,
    /// A model that is more than one file (a split GGUF, a safetensors container). Empty = the
    /// single `file`. When present: `file` is the basename of parts[0], `url` is parts[0]'s URL,
    /// `size_bytes` is the sum, and `sha256` is `parts_digest(parts)` — the digest of the
    /// `"<sha256>  <path>\n"` listing, so ONE pinned hash still names the whole set.
    #[serde(default)]
    pub parts: Vec<Part>,
    /// Can the runtime constrain output to a JSON schema (OpenAI `response_format`)? Every
    /// conductor call depends on it. MEASURED: Colibri v1.12.1 answers HTTP 400 "`response_format`
    /// grammars are not supported by the qwen36 engine yet" — only its GLM engine has them.
    #[serde(default = "yes")]
    pub json_schema: bool,
}

fn yes() -> bool {
    true
}

fn default_runtime() -> String {
    "llama".into()
}

#[derive(Clone, Debug, Serialize, Deserialize, PartialEq)]
pub struct Part {
    /// Path inside the repo at `commit` (may include ONE directory, e.g. `Q4_K_M/x-00001-of-00003.gguf`).
    pub path: String,
    pub size_bytes: u64,
    pub sha256: String,
}

impl Part {
    pub fn basename(&self) -> &str {
        self.path.rsplit('/').next().unwrap_or(&self.path)
    }
}

/// The digest that names a multi-file model: sha256 over `"<sha256>  <path>\n"` per part, in order.
pub fn parts_digest(parts: &[Part]) -> String {
    let mut h = Sha256::new();
    for p in parts {
        h.update(format!("{}  {}\n", p.sha256, p.path).as_bytes());
    }
    hex(&h.finalize())
}

pub fn hf_url(repo: &str, commit: &str, path: &str) -> String {
    format!("https://huggingface.co/{repo}/resolve/{commit}/{path}")
}

impl CatalogEntry {
    /// What must be free to start it: resident weights + runtime overhead.
    pub fn memory_needed(&self) -> u64 {
        self.resident_bytes.unwrap_or(self.size_bytes) + self.runtime_overhead_bytes
    }
    pub fn multi_part(&self) -> bool {
        !self.parts.is_empty()
    }
}

/// A tier as the catalog describes it. The RAM bands are the tier's promise; each model's own
/// `recommended_min_total_ram_bytes` is still what `fits` is computed from.
#[derive(Clone, Debug, Serialize, Deserialize, PartialEq)]
pub struct Tier {
    pub id: String,
    pub label: String,
    /// Auto-recommended when total RAM is at least this (never, for an experimental tier).
    pub min_total_ram_bytes: u64,
    /// One sentence: what this tier is for.
    pub summary: String,
    /// The tail of the recommendation sentence, e.g. "holds the 35B MoE on the GPU with room to spare".
    pub why: String,
    #[serde(default)]
    pub experimental: bool,
}

#[derive(Deserialize)]
struct CatalogFile {
    version: u32,
    tiers: Vec<Tier>,
    models: Vec<CatalogEntry>,
}

fn is_lower_hex(s: &str, len: usize) -> bool {
    s.len() == len && s.bytes().all(|b| b.is_ascii_digit() || (b'a'..=b'f').contains(&b))
}

/// A model id doubles as a FILE NAME (`<id>.gguf`), so its alphabet is what keeps a catalog typo
/// — or a crafted id from the webview — from ever naming a path outside the models directory.
pub fn valid_id(id: &str) -> bool {
    !id.is_empty()
        && id.len() <= 64
        && !id.starts_with('.')
        && id.bytes().all(|b| b.is_ascii_lowercase() || b.is_ascii_digit() || b"._-".contains(&b))
}

fn validate_entry(e: &CatalogEntry) -> Result<(), String> {
    let who = &e.id;
    if !valid_id(&e.id) {
        return Err(format!("model id {who:?} is not a safe file name"));
    }
    if !PURPOSES.contains(&e.purpose.as_str()) {
        return Err(format!("{who}: unknown purpose {:?}", e.purpose));
    }
    if !is_lower_hex(&e.sha256, 64) {
        return Err(format!("{who}: sha256 must be 64 lowercase hex characters"));
    }
    // A 40-hex commit, not a branch. `main` is the one spelling this check most needs to refuse:
    // the owner of the repo can move it, and then "the pinned model" is whatever they pushed last.
    if !is_lower_hex(&e.commit, 40) {
        return Err(format!("{who}: commit must be a 40-hex Hugging Face commit, got {:?}", e.commit));
    }
    if !RUNTIMES.contains(&e.runtime.as_str()) {
        return Err(format!("{who}: unknown runtime {:?}", e.runtime));
    }
    if !TIERS.contains(&e.tier.as_str()) {
        return Err(format!("{who}: unknown tier {:?}", e.tier));
    }
    if !SPEED_CLASSES.contains(&e.speed_class.as_str()) {
        return Err(format!("{who}: unknown speed_class {:?}", e.speed_class));
    }
    if e.uses.is_empty() || e.uses.iter().any(|u| !USES.contains(&u.as_str())) {
        return Err(format!("{who}: uses must be a non-empty subset of {USES:?}"));
    }
    if e.summary.trim().is_empty() {
        return Err(format!("{who}: summary is required"));
    }
    if !LICENSES.contains(&e.license.as_str()) {
        return Err(format!("{who}: licence {:?} is not on the allow-list", e.license));
    }
    if e.license != "Apache-2.0" && !e.experimental {
        return Err(format!("{who}: a non-Apache-2.0 model may only ship as experimental"));
    }
    // A second runtime is a second packaging surface; it stays behind the experimental flag, and
    // only the overnight tier may use it (it is 1–10 tok/s with no SLA — never interactive).
    if e.runtime == "colibri" && !(e.experimental && e.tier == "overnight") {
        return Err(format!("{who}: a colibri model must be experimental and in the overnight tier"));
    }
    if e.runtime == "colibri" && e.uses.iter().any(|u| u == "answers") {
        return Err(format!("{who}: an overnight model is never used for interactive answers"));
    }
    if e.repo.split('/').count() != 2 || e.repo.split('/').any(|p| p.is_empty() || p == "..") {
        return Err(format!("{who}: repo must be owner/name"));
    }
    let ext_ok = |name: &str| match e.runtime.as_str() {
        "llama" => name.ends_with(".gguf"),
        _ => [".safetensors", ".json", ".txt", ".jinja", ".model"].iter().any(|x| name.ends_with(x)),
    };
    if e.parts.is_empty() {
        if e.file.is_empty() || e.file.contains('/') || e.file.contains('\\') || !ext_ok(&e.file) || e.runtime != "llama" {
            return Err(format!("{who}: file must be a bare *.gguf name"));
        }
        // The URL is DERIVED, then compared, rather than parsed apart: a URL that says one commit
        // in the `commit` field and resolves another in `url` would be a catalog that lies.
        let expected = hf_url(&e.repo, &e.commit, &e.file);
        if e.url != expected {
            return Err(format!("{who}: url must be exactly {expected}"));
        }
    } else {
        let mut names = std::collections::HashSet::new();
        for p in &e.parts {
            let segs: Vec<&str> = p.path.split('/').collect();
            // At most one directory, no empty/dot segments, no backslash: a part path becomes a
            // FILE NAME under the model's own directory (its basename) and part of a URL.
            if segs.len() > 2
                || segs.iter().any(|s| s.is_empty() || s.starts_with('.'))
                || p.path.contains('\\')
                || !ext_ok(p.basename())
            {
                return Err(format!("{who}: bad part path {:?}", p.path));
            }
            if !names.insert(p.basename().to_string()) {
                return Err(format!("{who}: two parts share the file name {:?}", p.basename()));
            }
            if !is_lower_hex(&p.sha256, 64) || p.size_bytes == 0 {
                return Err(format!("{who}: part {:?} needs a sha256 and a size", p.path));
            }
        }
        let first = &e.parts[0];
        if e.file != first.basename() || e.url != hf_url(&e.repo, &e.commit, &first.path) {
            return Err(format!("{who}: file/url must name the first part"));
        }
        if e.runtime == "llama" && !first.basename().contains("-00001-of-") {
            return Err(format!("{who}: a split GGUF must list its -00001-of- shard first"));
        }
        if e.size_bytes != e.parts.iter().map(|p| p.size_bytes).sum::<u64>() {
            return Err(format!("{who}: size_bytes must be the sum of the parts"));
        }
        if e.sha256 != parts_digest(&e.parts) {
            return Err(format!("{who}: sha256 must be parts_digest(parts) = {}", parts_digest(&e.parts)));
        }
    }
    if e.size_bytes == 0 {
        return Err(format!("{who}: size_bytes must be > 0"));
    }
    Ok(())
}

/// Parse AND validate. A catalog that fails here is a build-time bug (the test suite parses the
/// shipped one), so the app refuses to offer any model rather than offering a half-checked list.
pub fn parse_catalog(json: &str) -> Result<Vec<CatalogEntry>, String> {
    parse_catalog_full(json).map(|(_, m)| m)
}

pub fn parse_catalog_full(json: &str) -> Result<(Vec<Tier>, Vec<CatalogEntry>), String> {
    let file: CatalogFile =
        serde_json::from_str(json).map_err(|e| format!("model catalog is not valid JSON: {e}"))?;
    if file.version != 2 {
        return Err(format!("unsupported model catalog version {}", file.version));
    }
    let mut seen = std::collections::HashSet::new();
    for e in &file.models {
        validate_entry(e)?;
        if !seen.insert(e.id.clone()) {
            return Err(format!("duplicate model id {:?}", e.id));
        }
    }
    for purpose in PURPOSES {
        let defaults = file.models.iter().filter(|e| e.purpose == *purpose && e.default).count();
        let any = file.models.iter().any(|e| e.purpose == *purpose);
        if any && defaults != 1 {
            return Err(format!("purpose {purpose:?} must have exactly one default, has {defaults}"));
        }
        // The purpose default is the fallback when RAM cannot be read: it must be a plain,
        // non-experimental llama model.
        if let Some(d) = file.models.iter().find(|e| e.purpose == *purpose && e.default) {
            if d.runtime != "llama" || d.experimental {
                return Err(format!("{}: the default must be a non-experimental llama model", d.id));
            }
        }
    }
    let ids: Vec<&str> = file.tiers.iter().map(|t| t.id.as_str()).collect();
    if ids != TIERS {
        return Err(format!("tiers must be exactly {TIERS:?} in that order, got {ids:?}"));
    }
    for w in file.tiers.windows(2) {
        if !w[1].experimental && w[1].min_total_ram_bytes <= w[0].min_total_ram_bytes {
            return Err(format!("tier {} must need more RAM than {}", w[1].id, w[0].id));
        }
    }
    for t in &file.tiers {
        let n = file.models.iter().filter(|e| e.tier == t.id).count();
        let d = file.models.iter().filter(|e| e.tier == t.id && e.tier_default).count();
        if n > 0 && d != 1 {
            return Err(format!("tier {:?} must have exactly one tier_default, has {d}", t.id));
        }
        if file.models.iter().any(|e| e.tier == t.id && e.experimental != t.experimental) {
            return Err(format!("tier {:?}: its models' experimental flag must match the tier's", t.id));
        }
    }
    Ok((file.tiers, file.models))
}

type Parsed = Result<(Vec<Tier>, Vec<CatalogEntry>), String>;

fn parsed() -> &'static Parsed {
    static CATALOG: std::sync::OnceLock<Parsed> = std::sync::OnceLock::new();
    CATALOG.get_or_init(|| parse_catalog_full(CATALOG_JSON))
}

pub fn catalog() -> Result<&'static [CatalogEntry], String> {
    parsed().as_ref().map(|(_, m)| m.as_slice()).map_err(|e| e.clone())
}

pub fn tiers() -> Result<&'static [Tier], String> {
    parsed().as_ref().map(|(t, _)| t.as_slice()).map_err(|e| e.clone())
}

pub fn find_entry<'a>(catalog: &'a [CatalogEntry], id: &str) -> Option<&'a CatalogEntry> {
    catalog.iter().find(|e| e.id == id)
}

// ── memory ─────────────────────────────────────────────────────────────────────────────────────

#[derive(Clone, Copy, Debug, Serialize, PartialEq)]
pub struct MemInfo {
    pub total_bytes: u64,
    /// What could be handed to a new process without swapping: free + inactive + speculative +
    /// purgeable pages. `free` alone badly understates it on macOS, which keeps "free" near zero
    /// on purpose and reclaims inactive file cache on demand.
    pub available_bytes: u64,
}

/// Parse `vm_stat` output into available bytes. Pure, so the arithmetic is testable on any host.
pub fn parse_vm_stat(text: &str) -> Option<u64> {
    let mut page: Option<u64> = None;
    let mut pages: u64 = 0;
    let mut matched = 0;
    for line in text.lines() {
        if let Some(rest) = line.split("page size of ").nth(1) {
            page = rest.split_whitespace().next().and_then(|n| n.parse().ok());
            continue;
        }
        let Some((key, value)) = line.split_once(':') else { continue };
        let key = key.trim();
        if ["Pages free", "Pages inactive", "Pages speculative", "Pages purgeable"].contains(&key) {
            let n: u64 = value.trim().trim_end_matches('.').parse().ok()?;
            pages += n;
            matched += 1;
        }
    }
    if matched == 0 {
        return None;
    }
    Some(pages * page?)
}

/// This machine's memory, or `None` when it cannot be measured (the RAM gate then allows the
/// start and says it could not check — refusing on a machine we simply cannot read would make the
/// feature unusable there for no reason anyone could fix).
pub fn mem_info() -> Option<MemInfo> {
    #[cfg(target_os = "macos")]
    {
        let run = |prog: &str, args: &[&str]| -> Option<String> {
            let out = std::process::Command::new(prog).args(args).output().ok()?;
            out.status.success().then(|| String::from_utf8_lossy(&out.stdout).into_owned())
        };
        let total = run("/usr/sbin/sysctl", &["-n", "hw.memsize"])?.trim().parse().ok()?;
        let available = parse_vm_stat(&run("/usr/bin/vm_stat", &[])?)?;
        Some(MemInfo { total_bytes: total, available_bytes: available })
    }
    #[cfg(not(target_os = "macos"))]
    {
        None
    }
}

/// Refuse to start a model that would not fit in memory NOW.
///
/// A 4B model that starts on a machine without room for it does not fail cleanly — it drives the
/// whole machine into swap, and the user's experience is "CanonGraph froze my Mac". Refusing with
/// a sentence that names both numbers is strictly better. `need` is weights + runtime overhead.
pub fn ram_gate(mem: Option<MemInfo>, need: u64, what: &str) -> Result<(), String> {
    let Some(mem) = mem else { return Ok(()) };
    if need > mem.total_bytes {
        return Err(format!(
            "{what} needs about {} of memory and this computer has {} in total. Choose a smaller model.",
            gib(need),
            gib(mem.total_bytes)
        ));
    }
    if need > mem.available_bytes {
        return Err(format!(
            "{what} needs about {} of free memory and only {} is available right now. \
             Close some apps and try again, or choose a smaller model.",
            gib(need),
            gib(mem.available_bytes)
        ));
    }
    Ok(())
}

pub fn gib(bytes: u64) -> String {
    format!("{:.1} GB", bytes as f64 / (1u64 << 30) as f64)
}

/// Which conductor this machine should run: the default of the recommended TIER (Track C) when it
/// clears its own RAM bar; inside Lite, the default when total RAM clears its bar, otherwise the
/// largest Lite model that does (the fallback is sized for machines under 16 GB).
pub fn recommend(catalog: &[CatalogEntry], total: Option<u64>) -> Option<String> {
    let tiers = tiers().ok()?;
    recommend_in(tiers, catalog, total).map(|r| r.model_id)
}

#[derive(Clone, Debug, Serialize, PartialEq)]
pub struct Recommendation {
    pub tier: String,
    pub model_id: String,
    /// One sentence: why this tier, in terms of this machine.
    pub why: String,
}

/// The tier-aware recommendation. Experimental tiers are never recommended — they are opt-in.
///
/// A tier is recommended when total RAM clears its band AND its default model clears its own
/// `recommended_min_total_ram_bytes`; otherwise the next tier down. Unknown RAM → the purpose
/// default (a Lite model), because recommending a 22 GB download on a guess is not a kindness.
pub fn recommend_in(tiers: &[Tier], catalog: &[CatalogEntry], total: Option<u64>) -> Option<Recommendation> {
    let conductors: Vec<&CatalogEntry> = catalog.iter().filter(|e| e.purpose == "conductor").collect();
    let default = conductors.iter().find(|e| e.default)?;
    let Some(total) = total else {
        return Some(Recommendation {
            tier: default.tier.clone(),
            model_id: default.id.clone(),
            why: "This computer's memory could not be read, so the small default model is suggested.".into(),
        });
    };
    for t in tiers.iter().rev().filter(|t| !t.experimental) {
        if total < t.min_total_ram_bytes {
            continue;
        }
        let in_tier: Vec<&&CatalogEntry> = conductors.iter().filter(|e| e.tier == t.id).collect();
        let pick = in_tier
            .iter()
            .find(|e| e.tier_default && total >= e.recommended_min_total_ram_bytes)
            .or_else(|| {
                in_tier.iter().filter(|e| total >= e.recommended_min_total_ram_bytes).max_by_key(|e| e.size_bytes)
            });
        if let Some(e) = pick {
            let why = match in_tier.iter().find(|d| d.tier_default) {
                Some(d) if d.id != e.id => format!(
                    "This Mac has {} of memory, so the smaller {} is suggested — {} wants {} or more.",
                    gib_round(total),
                    e.display_name,
                    d.display_name,
                    gib_round(d.recommended_min_total_ram_bytes)
                ),
                _ => format!("This Mac has {} of memory, which {}.", gib_round(total), t.why),
            };
            return Some(Recommendation { tier: t.id.clone(), model_id: e.id.clone(), why });
        }
    }
    None
}

/// "36 GB" — whole gigabytes, as a person reads their Mac's spec.
pub fn gib_round(bytes: u64) -> String {
    format!("{} GB", (bytes as f64 / (1u64 << 30) as f64).round() as u64)
}

// ── on-disk layout ─────────────────────────────────────────────────────────────────────────────

pub fn model_path(dir: &Path, id: &str) -> PathBuf {
    dir.join(format!("{id}.gguf"))
}
pub fn part_path(dir: &Path, id: &str) -> PathBuf {
    dir.join(format!("{id}.gguf.part"))
}
pub fn manifest_path(dir: &Path, id: &str) -> PathBuf {
    dir.join(format!("{id}.manifest.json"))
}
/// A multi-part model lives in its own directory, `<dir>/<id>/`, under each part's basename.
pub fn bundle_dir(dir: &Path, id: &str) -> PathBuf {
    dir.join(id)
}
/// Where a multi-part download is assembled. Renamed to `bundle_dir` — one atomic rename — only
/// once EVERY part has been verified, exactly as a `.gguf.part` becomes a `.gguf`.
pub fn staging_dir(dir: &Path, id: &str) -> PathBuf {
    dir.join(format!("{id}.parts"))
}

/// What the runtime is pointed at: the `.gguf`; for a split GGUF its first shard (llama.cpp finds
/// the siblings by name); for a Colibri container, the directory.
pub fn runtime_model_path(dir: &Path, entry: Option<&CatalogEntry>, id: &str) -> PathBuf {
    match entry {
        Some(e) if e.multi_part() && e.runtime == "llama" => bundle_dir(dir, id).join(&e.file),
        Some(e) if e.multi_part() => bundle_dir(dir, id),
        _ => model_path(dir, id),
    }
}

/// Written next to every installed model. `verified: false` is the ONLY way an unhashed-against-
/// the-catalog file gets in, and it is a field the UI shows, not a detail it can lose.
#[derive(Clone, Debug, Serialize, Deserialize, PartialEq)]
pub struct Manifest {
    pub id: String,
    pub display_name: String,
    pub sha256: String,
    pub size_bytes: u64,
    pub verified: bool,
    /// "download" or "import".
    pub source: String,
    pub installed_at: u64,
}

fn now_secs() -> u64 {
    SystemTime::now().duration_since(UNIX_EPOCH).map(|d| d.as_secs()).unwrap_or(0)
}

/// Write-then-rename, so a crash leaves either the old manifest or the new one, never half.
fn write_atomic(path: &Path, bytes: &[u8]) -> std::io::Result<()> {
    let tmp = path.with_extension("tmp");
    {
        let mut f = File::create(&tmp)?;
        f.write_all(bytes)?;
        f.sync_all()?;
    }
    fs::rename(&tmp, path)
}

pub fn read_manifest(dir: &Path, id: &str) -> Option<Manifest> {
    let text = fs::read_to_string(manifest_path(dir, id)).ok()?;
    let m: Manifest = serde_json::from_str(&text).ok()?;
    (m.id == id).then_some(m)
}

/// Move a fully verified `.part` into place and record it.
///
/// ORDER IS THE POINT. The `.gguf` rename is the atomic commit: before it, nothing is installed;
/// after it, the model is. `rename(2)` within one directory is atomic on every filesystem this
/// app runs on, so a reader can never see a half-written model under its final name. The manifest
/// is written first (to its own atomic rename) so an installed `.gguf` is never without one; a
/// crash between the two leaves an orphan manifest, which `installed()` ignores because it keys on
/// the `.gguf` existing.
pub fn finalize(dir: &Path, part: &Path, manifest: &Manifest) -> Result<PathBuf, String> {
    let final_path = model_path(dir, &manifest.id);
    let body = serde_json::to_vec_pretty(manifest).map_err(|e| e.to_string())?;
    write_atomic(&manifest_path(dir, &manifest.id), &body)
        .map_err(|e| format!("could not record the model manifest: {e}"))?;
    fs::rename(part, &final_path).map_err(|e| format!("could not move the model into place: {e}"))?;
    Ok(final_path)
}

/// An installed model: the `.gguf` (or, for a multi-part model, its directory) is there AND a
/// manifest names it.
pub fn installed(dir: &Path, id: &str) -> Option<Manifest> {
    if !valid_id(id) || !(model_path(dir, id).is_file() || bundle_dir(dir, id).is_dir()) {
        return None;
    }
    read_manifest(dir, id)
}

/// Commit a fully verified staging directory: manifest first, then ONE directory rename.
pub fn finalize_bundle(dir: &Path, staging: &Path, manifest: &Manifest) -> Result<PathBuf, String> {
    let final_dir = bundle_dir(dir, &manifest.id);
    let body = serde_json::to_vec_pretty(manifest).map_err(|e| e.to_string())?;
    write_atomic(&manifest_path(dir, &manifest.id), &body)
        .map_err(|e| format!("could not record the model manifest: {e}"))?;
    fs::rename(staging, &final_dir).map_err(|e| format!("could not move the model into place: {e}"))?;
    Ok(final_dir)
}

/// Bytes already on disk for an unfinished multi-part download (verified parts + `.part` files).
pub fn staged_bytes(dir: &Path, id: &str) -> u64 {
    fs::read_dir(staging_dir(dir, id))
        .map(|rd| rd.flatten().filter_map(|d| d.metadata().ok()).filter(|m| m.is_file()).map(|m| m.len()).sum())
        .unwrap_or(0)
}

/// Download every part of a multi-part model into its staging directory, each one through
/// `download_file` (resumable, hashed as it streams, renamed out of `.part` only once verified).
///
/// A part already present under its final name in staging was verified by an earlier run — the
/// same trust a `.gguf` under its final name gets — so a resumed 47-file download skips it.
/// `progress(received_total, total)` counts across all parts.
pub async fn download_parts(
    client: &reqwest::Client,
    entry: &CatalogEntry,
    dir: &Path,
    cancel: &AtomicBool,
    progress: &mut (dyn FnMut(u64, u64) + Send),
) -> Result<PathBuf, DlError> {
    download_parts_from(client, "https://huggingface.co", entry, dir, cancel, progress).await
}

/// `download_parts` with the origin as a parameter, so the tests drive THIS loop against a local
/// mirror rather than a copy of it.
pub async fn download_parts_from(
    client: &reqwest::Client,
    origin: &str,
    entry: &CatalogEntry,
    dir: &Path,
    cancel: &AtomicBool,
    progress: &mut (dyn FnMut(u64, u64) + Send),
) -> Result<PathBuf, DlError> {
    let staging = staging_dir(dir, &entry.id);
    fs::create_dir_all(&staging).map_err(|e| DlError::msg(format!("could not create {}: {e}", staging.display())))?;
    let total = entry.size_bytes;
    let mut base = 0u64;
    for p in &entry.parts {
        let done = staging.join(p.basename());
        if fs::metadata(&done).map(|m| m.len() == p.size_bytes).unwrap_or(false) {
            base += p.size_bytes;
            progress(base, total);
            continue;
        }
        let part = staging.join(format!("{}.part", p.basename()));
        let url = format!("{origin}/{}/resolve/{}/{}", entry.repo, entry.commit, p.path);
        let offset = base;
        let mut inner = |got: u64, _t: u64| progress(offset + got, total);
        download_file(client, &url, &part, p.size_bytes, &p.sha256, cancel, &mut inner).await?;
        fs::rename(&part, &done).map_err(|e| DlError::msg(format!("could not keep {}: {e}", p.basename())))?;
        base += p.size_bytes;
    }
    Ok(staging)
}

// ── resumable download ─────────────────────────────────────────────────────────────────────────

/// What to do with a `.part` of `existing` bytes when the file should be `expected` bytes.
#[derive(Debug, PartialEq, Clone, Copy)]
pub enum Resume {
    /// Nothing on disk: a plain GET.
    Fresh,
    /// Ask for `bytes=<n>-` and append.
    From(u64),
    /// Already the full size: skip the network, go straight to verification.
    Complete,
    /// LONGER than the real file — cannot be a prefix of it. Throw it away.
    Discard,
}

pub fn plan_resume(existing: u64, expected: u64) -> Resume {
    match existing {
        0 => Resume::Fresh,
        n if n == expected => Resume::Complete,
        n if n > expected => Resume::Discard,
        n => Resume::From(n),
    }
}

/// `bytes a-b/total` → (a, b, total). `total` may be `*`.
pub fn parse_content_range(value: &str) -> Option<(u64, u64, Option<u64>)> {
    let rest = value.trim().strip_prefix("bytes ")?;
    let (range, total) = rest.split_once('/')?;
    let (a, b) = range.split_once('-')?;
    let a: u64 = a.trim().parse().ok()?;
    let b: u64 = b.trim().parse().ok()?;
    if b < a {
        return None;
    }
    let total = match total.trim() {
        "*" => None,
        t => Some(t.parse().ok()?),
    };
    Some((a, b, total))
}

/// How to treat a response to a request made from `offset`.
#[derive(Debug, PartialEq)]
pub enum Accept {
    /// Append the body to what is on disk.
    Append,
    /// The body is the WHOLE file (the server ignored our Range): truncate, then write.
    Restart,
    /// A range request the server says cannot be satisfied: the `.part` is not a prefix of this
    /// file (the file changed, or the part is corrupt). Truncate and ask again without a Range.
    RetryFresh,
}

/// Decide what a response means BEFORE a single byte of it is written.
///
/// ⚠️ THE 206 CHECK IS THE ONE THAT MATTERS. Appending a 206 whose Content-Range does not start at
/// our offset would splice the wrong bytes into the middle of the file. The sha256 would catch it
/// at the end — after 2.7 GB — and the retry would then have to throw everything away. Checking
/// the start here costs nothing and fails in the first millisecond instead.
pub fn accept_response(
    status: u16,
    content_range: Option<&str>,
    offset: u64,
    expected: u64,
) -> Result<Accept, String> {
    match status {
        206 => {
            let (a, _b, total) = content_range
                .and_then(parse_content_range)
                .ok_or_else(|| "the server sent a partial response without a usable Content-Range".to_string())?;
            if a != offset {
                return Err(format!("the server resumed at byte {a}, not at byte {offset}"));
            }
            if let Some(total) = total {
                if total != expected {
                    return Err(format!(
                        "the server says this file is {total} bytes; the catalog says {expected} — refusing"
                    ));
                }
            }
            Ok(Accept::Append)
        }
        200 if offset == 0 => Ok(Accept::Append),
        200 => Ok(Accept::Restart),
        416 => Ok(Accept::RetryFresh),
        s => Err(format!("the download server answered HTTP {s}")),
    }
}

#[derive(Debug, PartialEq)]
pub enum DlError {
    Cancelled,
    Failed(String),
}

impl DlError {
    fn msg(s: impl Into<String>) -> Self {
        DlError::Failed(s.into())
    }
}

/// Hash the first `len` bytes already on disk, so a resumed download ends with ONE digest over the
/// whole file without re-reading it afterwards.
fn hash_prefix(path: &Path, len: u64, cancel: &AtomicBool) -> Result<Sha256, DlError> {
    let mut hasher = Sha256::new();
    let mut f = File::open(path).map_err(|e| DlError::msg(format!("could not reopen the partial download: {e}")))?;
    let mut buf = vec![0u8; 1 << 20];
    let mut left = len;
    while left > 0 {
        if cancel.load(Ordering::SeqCst) {
            return Err(DlError::Cancelled);
        }
        let want = buf.len().min(left as usize);
        let n = f.read(&mut buf[..want]).map_err(|e| DlError::msg(e.to_string()))?;
        if n == 0 {
            return Err(DlError::msg("the partial download shrank while it was being read"));
        }
        hasher.update(&buf[..n]);
        left -= n as u64;
    }
    Ok(hasher)
}

pub fn hex(bytes: &[u8]) -> String {
    bytes.iter().map(|b| format!("{b:02x}")).collect()
}

/// Download `url` into `part`, resuming whatever is already there, and verify it.
///
/// On `Ok` the `.part` holds exactly `expected_size` bytes whose sha256 is `expected_sha` and has
/// been fsync'd — the caller's only remaining step is `finalize`. On `Cancelled` or a network
/// failure the `.part` is KEPT for the next attempt. On a digest mismatch it is DELETED: the bytes
/// are provably not the file, and resuming would only preserve the corruption.
pub async fn download_file(
    client: &reqwest::Client,
    url: &str,
    part: &Path,
    expected_size: u64,
    expected_sha: &str,
    cancel: &AtomicBool,
    progress: &mut (dyn FnMut(u64, u64) + Send),
) -> Result<(), DlError> {
    if let Some(parent) = part.parent() {
        fs::create_dir_all(parent).map_err(|e| DlError::msg(format!("could not create {}: {e}", parent.display())))?;
    }
    // Two passes at most: one resume attempt, and one clean restart if the server refuses it.
    let mut attempts = 0;
    let hasher = 'fetch: loop {
        attempts += 1;
        let existing = fs::metadata(part).map(|m| m.len()).unwrap_or(0);
        let offset = match plan_resume(existing, expected_size) {
            Resume::Complete => break 'fetch hash_prefix(part, existing, cancel)?,
            Resume::Discard => {
                File::create(part).map_err(|e| DlError::msg(e.to_string()))?;
                0
            }
            Resume::Fresh => 0,
            Resume::From(n) => n,
        };

        let mut req = client.get(url);
        if offset > 0 {
            req = req.header(reqwest::header::RANGE, format!("bytes={offset}-"));
        }
        let mut resp = req.send().await.map_err(|e| DlError::msg(format!("could not reach the download server: {e}")))?;
        let content_range = resp
            .headers()
            .get(reqwest::header::CONTENT_RANGE)
            .and_then(|v| v.to_str().ok())
            .map(str::to_owned);
        let verdict = accept_response(resp.status().as_u16(), content_range.as_deref(), offset, expected_size)
            .map_err(DlError::Failed)?;

        let (mut file, mut hasher, mut received) = match verdict {
            Accept::RetryFresh => {
                File::create(part).map_err(|e| DlError::msg(e.to_string()))?;
                if attempts >= 2 {
                    return Err(DlError::msg("the server refused to serve this file from the start"));
                }
                continue 'fetch;
            }
            Accept::Restart => {
                let f = File::create(part).map_err(|e| DlError::msg(e.to_string()))?;
                (f, Sha256::new(), 0u64)
            }
            Accept::Append => {
                let hasher = if offset > 0 { hash_prefix(part, offset, cancel)? } else { Sha256::new() };
                let mut f = OpenOptions::new()
                    .create(true)
                    .write(true)
                    .truncate(offset == 0)
                    .open(part)
                    .map_err(|e| DlError::msg(format!("could not open {}: {e}", part.display())))?;
                // Seek, don't trust O_APPEND: the part could have grown between the metadata read
                // and here only if something else is writing it, and then we want to overwrite
                // from the offset we VERIFIED rather than append after bytes nobody hashed.
                f.set_len(offset).map_err(|e| DlError::msg(e.to_string()))?;
                f.seek(SeekFrom::Start(offset)).map_err(|e| DlError::msg(e.to_string()))?;
                (f, hasher, offset)
            }
        };

        progress(received, expected_size);
        loop {
            if cancel.load(Ordering::SeqCst) {
                let _ = file.flush();
                return Err(DlError::Cancelled);
            }
            let chunk = match resp.chunk().await {
                Ok(Some(c)) => c,
                Ok(None) => break,
                // The connection dropped. The bytes written so far are a valid prefix: keep them.
                Err(e) => {
                    let _ = file.flush();
                    return Err(DlError::msg(format!("the download was interrupted: {e}")));
                }
            };
            received += chunk.len() as u64;
            if received > expected_size {
                // More bytes than the catalog's file has: this is some other file. Nothing about it
                // is worth resuming.
                drop(file);
                let _ = fs::remove_file(part);
                return Err(DlError::msg("the server sent more data than this model's known size"));
            }
            file.write_all(&chunk).map_err(|e| DlError::msg(format!("could not write the model to disk: {e}")))?;
            hasher.update(&chunk);
            progress(received, expected_size);
        }
        file.sync_all().map_err(|e| DlError::msg(e.to_string()))?;
        if received != expected_size {
            return Err(DlError::msg(format!(
                "the download ended early ({received} of {expected_size} bytes); it will resume from here"
            )));
        }
        break 'fetch hasher;
    };

    let digest = hex(&hasher.finalize());
    if digest != expected_sha {
        let _ = fs::remove_file(part);
        return Err(DlError::msg(format!(
            "the downloaded file failed verification (sha256 {digest}, expected {expected_sha}); it was deleted"
        )));
    }
    Ok(())
}

// ── import a local file ────────────────────────────────────────────────────────────────────────

/// Copy a user-chosen file into the models directory, hashing it in the same pass.
///
/// ONE pass is a correctness choice, not just a speed one: hashing the source and then copying it
/// would verify one read of a file the user can still be changing and install a different one.
/// What we hash is exactly what we wrote.
///
/// A file whose digest matches a catalog entry is installed AS that entry, verified. Anything else
/// is refused unless `accept_unverified`, and then it is installed under `local-<sha12>` — NEVER
/// under a catalog id, where an unverified file would masquerade as the pinned one.
pub fn import_file(
    dir: &Path,
    src: &Path,
    catalog: &[CatalogEntry],
    accept_unverified: bool,
    cancel: &AtomicBool,
    progress: &mut dyn FnMut(u64, u64),
) -> Result<Manifest, DlError> {
    if !src.is_absolute() {
        return Err(DlError::msg("choose the model file by its full path"));
    }
    let meta = fs::metadata(src).map_err(|e| DlError::msg(format!("cannot read {}: {e}", src.display())))?;
    if !meta.is_file() {
        return Err(DlError::msg(format!("{} is not a file", src.display())));
    }
    let size = meta.len();
    let mut input = File::open(src).map_err(|e| DlError::msg(format!("cannot open {}: {e}", src.display())))?;
    let mut magic = [0u8; 4];
    input.read_exact(&mut magic).map_err(|_| DlError::msg("that file is too small to be a model"))?;
    if &magic != b"GGUF" {
        return Err(DlError::msg("that file is not a GGUF model (llama.cpp's format)"));
    }
    input.seek(SeekFrom::Start(0)).map_err(|e| DlError::msg(e.to_string()))?;

    fs::create_dir_all(dir).map_err(|e| DlError::msg(e.to_string()))?;
    // A private staging name: the final id is unknown until the digest is.
    let staging = dir.join(format!("import-{}.part", std::process::id()));
    let result = (|| {
        let mut out = File::create(&staging).map_err(|e| DlError::msg(e.to_string()))?;
        let mut hasher = Sha256::new();
        let mut buf = vec![0u8; 1 << 20];
        let mut done = 0u64;
        let mut last = Instant::now();
        loop {
            if cancel.load(Ordering::SeqCst) {
                return Err(DlError::Cancelled);
            }
            let n = input.read(&mut buf).map_err(|e| DlError::msg(e.to_string()))?;
            if n == 0 {
                break;
            }
            out.write_all(&buf[..n]).map_err(|e| DlError::msg(e.to_string()))?;
            hasher.update(&buf[..n]);
            done += n as u64;
            if last.elapsed() >= PROGRESS_EVERY {
                progress(done, size);
                last = Instant::now();
            }
        }
        out.sync_all().map_err(|e| DlError::msg(e.to_string()))?;
        progress(done, size);
        Ok((hex(&hasher.finalize()), done))
    })();
    let (digest, written) = match result {
        Ok(v) => v,
        Err(e) => {
            let _ = fs::remove_file(&staging);
            return Err(e);
        }
    };

    let matched = catalog.iter().find(|e| e.sha256 == digest && e.size_bytes == written);
    let manifest = match matched {
        Some(entry) => Manifest {
            id: entry.id.clone(),
            display_name: entry.display_name.clone(),
            sha256: digest,
            size_bytes: written,
            verified: true,
            source: "import".into(),
            installed_at: now_secs(),
        },
        None if accept_unverified => Manifest {
            id: format!("local-{}", &digest[..12]),
            display_name: src.file_name().map(|n| n.to_string_lossy().into_owned()).unwrap_or_else(|| "Local model".into()),
            sha256: digest,
            size_bytes: written,
            verified: false,
            source: "import".into(),
            installed_at: now_secs(),
        },
        None => {
            let _ = fs::remove_file(&staging);
            return Err(DlError::msg(format!(
                "this file (sha256 {digest}) is not one of the models this app knows. \
                 It can still be used, marked as unverified, if you confirm that."
            )));
        }
    };
    finalize(dir, &staging, &manifest).map_err(|e| {
        let _ = fs::remove_file(&staging);
        DlError::Failed(e)
    })?;
    Ok(manifest)
}

// ── the manager, as Tauri state + commands ─────────────────────────────────────────────────────

pub struct ModelManager {
    pub dir: PathBuf,
    /// One cancel flag per in-flight download or import, keyed by model id (imports by "import").
    jobs: Mutex<HashMap<String, Arc<AtomicBool>>>,
}

impl ModelManager {
    pub fn new(dir: PathBuf) -> Self {
        ModelManager { dir, jobs: Mutex::new(HashMap::new()) }
    }

    fn begin(&self, key: &str) -> Result<Arc<AtomicBool>, String> {
        let mut jobs = lock(&self.jobs);
        if jobs.contains_key(key) {
            return Err(format!("{key} is already in progress"));
        }
        let flag = Arc::new(AtomicBool::new(false));
        jobs.insert(key.to_string(), flag.clone());
        Ok(flag)
    }

    fn end(&self, key: &str) {
        lock(&self.jobs).remove(key);
    }

    pub fn busy(&self, key: &str) -> bool {
        lock(&self.jobs).contains_key(key)
    }
}

/// `CG_MODELS_DIR` overrides for development; otherwise `<app data dir>/models`, which on macOS is
/// `~/Library/Application Support/com.canongraph.desktop/models`.
pub fn resolve_models_dir(app: &tauri::AppHandle) -> PathBuf {
    if let Ok(dir) = std::env::var("CG_MODELS_DIR") {
        if !dir.is_empty() {
            return PathBuf::from(dir);
        }
    }
    match app.path().app_data_dir() {
        Ok(d) => d.join("models"),
        Err(_) => std::env::temp_dir().join("canongraph-models"),
    }
}

#[derive(Clone, Serialize)]
pub struct ProgressPayload {
    pub id: String,
    /// "downloading" | "verifying" | "done" | "cancelled" | "error"
    pub state: &'static str,
    pub received: u64,
    pub total: u64,
    pub bytes_per_sec: u64,
    pub error: Option<String>,
}

#[derive(Serialize)]
pub struct ModelView {
    #[serde(flatten)]
    pub entry: Option<CatalogEntry>,
    pub id: String,
    /// "not_installed" | "partial" | "downloading" | "installed"
    pub state: &'static str,
    pub partial_bytes: u64,
    pub verified: Option<bool>,
    pub path: Option<String>,
    pub recommended: bool,
    pub fits: Option<bool>,
}

#[derive(Serialize)]
pub struct ModelsList {
    pub dir: String,
    pub memory: Option<MemInfo>,
    pub recommended_id: Option<String>,
    pub models: Vec<ModelView>,
    /// Track C: the tiers, what this machine is recommended, and what the user chose instead.
    pub tiers: Vec<Tier>,
    pub recommendation: Option<Recommendation>,
    pub tier_override: Option<String>,
}

pub fn list_models(dir: &Path, catalog: &[CatalogEntry], busy: &dyn Fn(&str) -> bool, mem: Option<MemInfo>) -> ModelsList {
    let tier_list = tiers().map(|t| t.to_vec()).unwrap_or_default();
    let recommendation = recommend_in(&tier_list, catalog, mem.map(|m| m.total_bytes));
    let recommended = recommendation.as_ref().map(|r| r.model_id.clone());
    let mut models = Vec::new();
    for e in catalog {
        let manifest = installed(dir, &e.id);
        let partial = if e.multi_part() {
            staged_bytes(dir, &e.id)
        } else {
            fs::metadata(part_path(dir, &e.id)).map(|m| m.len()).unwrap_or(0)
        };
        let state = if busy(&e.id) {
            "downloading"
        } else if manifest.is_some() {
            "installed"
        } else if partial > 0 {
            "partial"
        } else {
            "not_installed"
        };
        models.push(ModelView {
            id: e.id.clone(),
            state,
            partial_bytes: partial,
            verified: manifest.as_ref().map(|m| m.verified),
            path: manifest.as_ref().map(|_| runtime_model_path(dir, Some(e), &e.id).display().to_string()),
            recommended: recommended.as_deref() == Some(e.id.as_str()),
            fits: mem.map(|m| e.memory_needed() <= m.total_bytes),
            entry: Some(e.clone()),
        });
    }
    // Imported, unverified files: they have no catalog entry, only a manifest.
    if let Ok(rd) = fs::read_dir(dir) {
        let mut locals: Vec<String> = rd
            .flatten()
            .filter_map(|d| d.file_name().to_str().and_then(|n| n.strip_suffix(".manifest.json")).map(str::to_owned))
            .filter(|id| id.starts_with("local-") && valid_id(id))
            .collect();
        locals.sort();
        for id in locals {
            if let Some(m) = installed(dir, &id) {
                models.push(ModelView {
                    id: id.clone(),
                    state: "installed",
                    partial_bytes: 0,
                    verified: Some(m.verified),
                    path: Some(model_path(dir, &id).display().to_string()),
                    recommended: false,
                    fits: mem.map(|mm| m.size_bytes + UNKNOWN_MODEL_OVERHEAD <= mm.total_bytes),
                    entry: None,
                });
            }
        }
    }
    let tier_override = crate::llm_server::read_settings(dir).tier;
    ModelsList {
        dir: dir.display().to_string(),
        memory: mem,
        recommended_id: recommended,
        models,
        tiers: tier_list,
        recommendation,
        tier_override,
    }
}

/// Weights + runtime overhead for an installed model id — what the RAM gate compares.
pub fn memory_needed(dir: &Path, id: &str) -> Option<u64> {
    let cat = catalog().ok()?;
    if let Some(e) = find_entry(cat, id) {
        return Some(e.memory_needed());
    }
    installed(dir, id).map(|m| m.size_bytes + UNKNOWN_MODEL_OVERHEAD)
}

fn emit(app: &tauri::AppHandle, p: ProgressPayload) {
    let _ = app.emit(PROGRESS_EVENT, p);
}

#[tauri::command]
pub fn cg_models_list(state: tauri::State<'_, ModelManager>) -> Result<ModelsList, String> {
    let cat = catalog()?;
    Ok(list_models(&state.dir, cat, &|id| state.busy(id), mem_info()))
}

/// Start a download and return at once; progress arrives as `models://progress` events.
#[tauri::command]
pub async fn cg_models_download(app: tauri::AppHandle, id: String) -> Result<(), String> {
    let cat = catalog()?;
    let entry = find_entry(cat, &id).ok_or_else(|| format!("unknown model {id:?}"))?.clone();
    let manager = app.state::<ModelManager>();
    let dir = manager.dir.clone();
    if installed(&dir, &id).is_some() {
        return Err(format!("{} is already installed", entry.display_name));
    }
    let cancel = manager.begin(&id)?;
    let client = download_client()?;
    let handle = app.clone();
    tauri::async_runtime::spawn(async move {
        let part = part_path(&dir, &entry.id);
        let started = Instant::now();
        let mut start_bytes: Option<u64> = None;
        let mut last: Option<Instant> = None;
        let id_for_progress = entry.id.clone();
        let progress_app = handle.clone();
        let mut on_progress = move |received: u64, total: u64| {
            let base = *start_bytes.get_or_insert(received);
            if last.is_some_and(|t| t.elapsed() < PROGRESS_EVERY) && received != total {
                return;
            }
            last = Some(Instant::now());
            let secs = started.elapsed().as_secs_f64().max(0.001);
            emit(&progress_app, ProgressPayload {
                id: id_for_progress.clone(),
                state: if received == total { "verifying" } else { "downloading" },
                received,
                total,
                bytes_per_sec: ((received - base) as f64 / secs) as u64,
                error: None,
            });
        };
        let outcome = if entry.multi_part() {
            download_parts(&client, &entry, &dir, &cancel, &mut on_progress).await.map(Some)
        } else {
            download_file(&client, &entry.url, &part, entry.size_bytes, &entry.sha256, &cancel, &mut on_progress).await.map(|_| None)
        };
        let (state, error) = match outcome {
            Ok(staged) => {
                let manifest = Manifest {
                    id: entry.id.clone(),
                    display_name: entry.display_name.clone(),
                    sha256: entry.sha256.clone(),
                    size_bytes: entry.size_bytes,
                    verified: true,
                    source: "download".into(),
                    installed_at: now_secs(),
                };
                let committed = match staged {
                    Some(staging) => finalize_bundle(&dir, &staging, &manifest),
                    None => finalize(&dir, &part, &manifest),
                };
                match committed {
                    Ok(_) => ("done", None),
                    Err(e) => ("error", Some(e)),
                }
            }
            Err(DlError::Cancelled) => ("cancelled", None),
            Err(DlError::Failed(e)) => ("error", Some(e)),
        };
        handle.state::<ModelManager>().end(&entry.id);
        let received = if entry.multi_part() {
            if state == "done" { entry.size_bytes } else { staged_bytes(&dir, &entry.id) }
        } else {
            fs::metadata(if state == "done" { model_path(&dir, &entry.id) } else { part.clone() })
                .map(|m| m.len())
                .unwrap_or(0)
        };
        emit(&handle, ProgressPayload { id: entry.id.clone(), state, received, total: entry.size_bytes, bytes_per_sec: 0, error });
    });
    Ok(())
}

#[tauri::command]
pub fn cg_models_cancel(state: tauri::State<'_, ModelManager>, id: String) -> bool {
    match lock(&state.jobs).get(&id) {
        Some(flag) => {
            flag.store(true, Ordering::SeqCst);
            true
        }
        None => false,
    }
}

#[tauri::command]
pub fn cg_models_delete(app: tauri::AppHandle, id: String) -> Result<(), String> {
    if !valid_id(&id) {
        return Err(format!("unknown model {id:?}"));
    }
    let manager = app.state::<ModelManager>();
    if manager.busy(&id) {
        return Err("that model is still downloading — cancel it first".into());
    }
    if crate::llm_server::model_in_use(&app, &id) {
        return Err("that model is running — stop the local model first".into());
    }
    let dir = &manager.dir;
    for p in [model_path(dir, &id), part_path(dir, &id), manifest_path(dir, &id)] {
        match fs::remove_file(&p) {
            Ok(()) => {}
            Err(e) if e.kind() == std::io::ErrorKind::NotFound => {}
            Err(e) => return Err(format!("could not delete {}: {e}", p.display())),
        }
    }
    // A multi-part model's directory and its unfinished staging. `id` passed `valid_id`, so both
    // are direct children of the models directory — never a path the page could steer.
    for d in [bundle_dir(dir, &id), staging_dir(dir, &id)] {
        match fs::remove_dir_all(&d) {
            Ok(()) => {}
            Err(e) if e.kind() == std::io::ErrorKind::NotFound => {}
            Err(e) => return Err(format!("could not delete {}: {e}", d.display())),
        }
    }
    Ok(())
}

/// "Use a file I already have." Blocking work on a worker thread; progress under id "import".
#[tauri::command]
pub async fn cg_models_import_file(
    app: tauri::AppHandle,
    path: String,
    accept_unverified: bool,
) -> Result<Manifest, String> {
    let cat = catalog()?;
    let manager = app.state::<ModelManager>();
    let dir = manager.dir.clone();
    let cancel = manager.begin("import")?;
    let handle = app.clone();
    let result = tauri::async_runtime::spawn_blocking(move || {
        let progress_app = handle.clone();
        let mut on_progress = |done: u64, total: u64| {
            emit(&progress_app, ProgressPayload { id: "import".into(), state: "verifying", received: done, total, bytes_per_sec: 0, error: None });
        };
        import_file(&dir, Path::new(&path), cat, accept_unverified, &cancel, &mut on_progress)
    })
    .await;
    // Released on EVERY path, the join error included — a leaked "import" key would refuse every
    // later import with "already in progress" until the app restarts.
    app.state::<ModelManager>().end("import");
    match result.map_err(|e| e.to_string())? {
        Ok(m) => Ok(m),
        Err(DlError::Cancelled) => Err("the import was cancelled".into()),
        Err(DlError::Failed(e)) => Err(e),
    }
}

/// The client for the Hub: TLS, redirects (the Hub 302s to its CDN), a connect timeout, and NO
/// overall timeout — a 2.7 GB body legitimately takes longer than any fixed deadline. A stalled
/// connection is caught by the read timeout instead.
pub fn download_client() -> Result<reqwest::Client, String> {
    reqwest::Client::builder()
        .connect_timeout(Duration::from_secs(15))
        .read_timeout(Duration::from_secs(60))
        .user_agent(concat!("CanonGraph/", env!("CARGO_PKG_VERSION")))
        .build()
        .map_err(|e| format!("could not build the download client: {e}"))
}

// ── tests ──────────────────────────────────────────────────────────────────────────────────────
//
// Against a REAL local HTTP server (std TcpListener on a thread), not a mocked reader: every
// property worth testing here — whether a Range header was sent, what a 206 vs 200 does to the
// file on disk, what a socket closed mid-body leaves behind — is a property of the wire.
#[cfg(test)]
mod tests {
    use super::*;
    use std::io::{BufRead, BufReader};
    use std::net::TcpListener;
    use std::sync::atomic::AtomicUsize;

    fn sha(bytes: &[u8]) -> String {
        hex(&Sha256::digest(bytes))
    }

    fn body(n: usize) -> Vec<u8> {
        (0..n).map(|i| (i * 7 % 251) as u8).collect()
    }

    fn tmpdir(tag: &str) -> PathBuf {
        let d = std::env::temp_dir().join(format!("cg-models-{tag}-{}-{}", std::process::id(), now_nanos()));
        fs::create_dir_all(&d).unwrap();
        d
    }
    fn now_nanos() -> u128 {
        SystemTime::now().duration_since(UNIX_EPOCH).unwrap().as_nanos()
    }

    #[derive(Clone, Copy, PartialEq)]
    enum Mode {
        /// Honour Range with a correct 206.
        Honest,
        /// Ignore Range: always 200 with the whole file.
        IgnoreRange,
        /// Answer a Range with a 206 that starts at byte 0.
        WrongOffset,
        /// Send only this many body bytes, then hang up (Content-Length still claims the rest).
        DropAfter(usize),
        /// Answer every Range with 416.
        Refuse416,
    }

    /// A tiny HTTP/1.1 file server. Returns its URL and a log of the Range header of every request
    /// ("" when none was sent).
    fn serve(data: Vec<u8>, mode: Mode, max_requests: usize) -> (String, Arc<Mutex<Vec<String>>>) {
        let listener = TcpListener::bind("127.0.0.1:0").unwrap();
        let port = listener.local_addr().unwrap().port();
        let seen = Arc::new(Mutex::new(Vec::new()));
        let log = seen.clone();
        std::thread::spawn(move || {
            for stream in listener.incoming().take(max_requests) {
                let mut stream = stream.unwrap();
                let mut reader = BufReader::new(stream.try_clone().unwrap());
                let mut range = String::new();
                loop {
                    let mut line = String::new();
                    if reader.read_line(&mut line).unwrap_or(0) == 0 || line == "\r\n" {
                        break;
                    }
                    if let Some(v) = line.to_ascii_lowercase().strip_prefix("range:") {
                        range = v.trim().to_string();
                    }
                }
                lock(&log).push(range.clone());
                let start: Option<usize> =
                    range.strip_prefix("bytes=").and_then(|r| r.trim_end_matches('-').parse().ok());
                let total = data.len();
                let (status, from, cr) = match (mode, start) {
                    (Mode::Refuse416, Some(_)) => {
                        let _ = write!(stream, "HTTP/1.1 416 Range Not Satisfiable\r\nContent-Length: 0\r\nConnection: close\r\n\r\n");
                        continue;
                    }
                    (Mode::IgnoreRange, _) | (_, None) => ("200 OK", 0, None),
                    (Mode::WrongOffset, Some(_)) => ("206 Partial Content", 0, Some(format!("bytes 0-{}/{total}", total - 1))),
                    (_, Some(s)) => ("206 Partial Content", s, Some(format!("bytes {s}-{}/{total}", total - 1))),
                };
                let slice = &data[from..];
                let mut head = format!("HTTP/1.1 {status}\r\nContent-Length: {}\r\nConnection: close\r\n", slice.len());
                if let Some(cr) = cr {
                    head.push_str(&format!("Content-Range: {cr}\r\n"));
                }
                head.push_str("\r\n");
                let _ = stream.write_all(head.as_bytes());
                let send = match mode {
                    Mode::DropAfter(n) => &slice[..n.min(slice.len())],
                    _ => slice,
                };
                let _ = stream.write_all(send);
                let _ = stream.flush();
            }
        });
        (format!("http://127.0.0.1:{port}/model.gguf"), seen)
    }

    fn fetch(url: &str, part: &Path, size: u64, digest: &str, cancel: &AtomicBool) -> Result<(), DlError> {
        let client = reqwest::Client::builder().build().unwrap();
        let calls = AtomicUsize::new(0);
        let mut progress = |_: u64, _: u64| {
            calls.fetch_add(1, Ordering::SeqCst);
        };
        tauri::async_runtime::block_on(download_file(&client, url, part, size, digest, cancel, &mut progress))
    }

    // ── catalog ──

    #[test]
    fn the_shipped_catalog_parses_and_every_url_is_pinned_to_a_commit() {
        let cat = catalog().expect("shipped catalog must validate");
        assert!(cat.len() >= 2);
        for e in cat {
            assert!(e.url.contains(&format!("/resolve/{}/", e.commit)), "{}", e.id);
            assert!(!e.url.contains("/resolve/main/"), "{}", e.id);
            // The shipped path is Apache-2.0 end to end; anything else is an experimental opt-in.
            assert!(e.license == "Apache-2.0" || e.experimental, "{}", e.id);
            for p in &e.parts {
                assert!(!p.path.contains(".."), "{}", e.id);
            }
        }
        assert_eq!(cat.iter().filter(|e| e.default).count(), 1);
        // Every non-experimental tier offers at least one model; Colibri is overnight-only.
        for t in tiers().unwrap() {
            assert!(cat.iter().any(|e| e.tier == t.id), "tier {} is empty", t.id);
        }
        assert!(cat.iter().filter(|e| e.runtime == "colibri").all(|e| e.tier == "overnight" && e.experimental));
    }

    fn with(mutate: impl Fn(&mut serde_json::Value)) -> Result<Vec<CatalogEntry>, String> {
        let mut v: serde_json::Value = serde_json::from_str(CATALOG_JSON).unwrap();
        mutate(&mut v);
        parse_catalog(&v.to_string())
    }

    fn model_idx(v: &serde_json::Value, id: &str) -> usize {
        v["models"].as_array().unwrap().iter().position(|m| m["id"] == id).unwrap()
    }

    /// The tier rules that keep the second runtime and the non-Apache licence behind the flag.
    ///
    /// DELIBERATE-BREAK (applied, failed, restored): deleting the `e.runtime == "colibri" &&
    /// !(e.experimental && e.tier == "overnight")` check let the first mutation below parse — a
    /// Colibri model could have become an ordinary Standard-tier choice.
    #[test]
    fn colibri_and_non_apache_models_stay_experimental_and_overnight() {
        let id = "qwen3.6-35b-a3b-colibri";
        let e = with(|v| { let i = model_idx(v, id); v["models"][i]["tier"] = "standard".into(); }).unwrap_err();
        assert!(e.contains("colibri") || e.contains("experimental"), "{e}");
        let e = with(|v| { let i = model_idx(v, id); v["models"][i]["uses"] = serde_json::json!(["answers", "overnight_batch"]); }).unwrap_err();
        assert!(e.contains("interactive"), "{e}");
        // A non-Apache licence on the allow-list is accepted only on an experimental entry…
        let e = with(|v| { let i = model_idx(v, "qwen3.5-4b-q4km"); v["models"][i]["license"] = "MIT".into(); }).unwrap_err();
        assert!(e.contains("experimental"), "{e}");
        assert!(with(|v| { let i = model_idx(v, id); v["models"][i]["license"] = "MIT".into(); }).is_ok());
        // …and the Qwen Community licence is off the list entirely, experimental or not.
        let e = with(|v| { let i = model_idx(v, id); v["models"][i]["license"] = "Qwen-Community-1.0".into(); }).unwrap_err();
        assert!(e.contains("allow-list"), "{e}");
        let e = with(|v| { let i = model_idx(v, "qwen3.5-4b-q4km"); v["models"][i]["license"] = "Llama-4".into(); }).unwrap_err();
        assert!(e.contains("allow-list"), "{e}");
        let e = with(|v| { v["tiers"].as_array_mut().unwrap().swap(1, 2); }).unwrap_err();
        assert!(e.contains("tiers must be exactly"), "{e}");
    }

    /// A streaming (Colibri) model needs its RESIDENT set free, not its size on disk. No shipped
    /// entry streams since Qwen3.8 was removed for its licence, so a synthetic one keeps this.
    ///
    /// DELIBERATE-BREAK (applied, failed, restored): `memory_needed` returning
    /// `size_bytes + runtime_overhead_bytes` failed the first assertion (186 GB "needed").
    #[test]
    fn a_streamed_model_needs_its_resident_set_not_its_disk_size() {
        let mut e = catalog().unwrap()[0].clone();
        e.size_bytes = 186_000_000_000;
        e.resident_bytes = Some(17 * GB);
        e.runtime_overhead_bytes = GB;
        assert_eq!(e.memory_needed(), 18 * GB);
        e.resident_bytes = None;
        assert_eq!(e.memory_needed(), 186_000_000_000 + GB);
    }

    /// A multi-part model is named by ONE digest over its part listing, and a part path can never
    /// climb out of the model's directory.
    ///
    /// DELIBERATE-BREAK (applied, failed, restored): dropping the `e.sha256 != parts_digest(..)`
    /// comparison let the swapped-sha mutation parse — a part could have been replaced in the
    /// catalog without the model's pinned identity changing.
    #[test]
    fn multi_part_entries_are_pinned_as_a_set_and_confined() {
        let id = "qwen3.5-122b-a10b-q4km";
        let e = with(|v| { let i = model_idx(v, id); v["models"][i]["parts"][1]["sha256"] = "0".repeat(64).into(); }).unwrap_err();
        assert!(e.contains("parts_digest"), "{e}");
        let e = with(|v| { let i = model_idx(v, id); v["models"][i]["parts"][2]["path"] = "../../evil-00003-of-00003.gguf".into(); }).unwrap_err();
        assert!(e.contains("bad part path"), "{e}");
        let e = with(|v| { let i = model_idx(v, id); v["models"][i]["parts"][2]["path"] = "a/b/c.gguf".into(); }).unwrap_err();
        assert!(e.contains("bad part path"), "{e}");
        let e = with(|v| { let i = model_idx(v, id); v["models"][i]["parts"].as_array_mut().unwrap().swap(0, 1); }).unwrap_err();
        assert!(e.contains("first part") || e.contains("-00001-of-"), "{e}");
        let e = with(|v| { let i = model_idx(v, id); v["models"][i]["size_bytes"] = 5.into(); }).unwrap_err();
        assert!(e.contains("sum"), "{e}");
    }

    fn one(mutate: impl Fn(&mut serde_json::Value)) -> Result<Vec<CatalogEntry>, String> {
        let mut v: serde_json::Value = serde_json::from_str(CATALOG_JSON).unwrap();
        mutate(&mut v["models"][0]);
        parse_catalog(&v.to_string())
    }

    /// DELIBERATE-BREAK (applied, failed, restored): replacing the `is_lower_hex(&e.commit, 40)`
    /// check with `true` made the `main` case below parse — the URL comparison alone does not catch
    /// it, because a catalog that says `main` in BOTH fields is self-consistent.
    #[test]
    fn a_catalog_entry_that_tracks_a_branch_is_refused() {
        let err = one(|m| {
            let repo = m["repo"].as_str().unwrap().to_string();
            let file = m["file"].as_str().unwrap().to_string();
            m["commit"] = "main".into();
            m["url"] = format!("https://huggingface.co/{repo}/resolve/main/{file}").into();
        })
        .unwrap_err();
        assert!(err.contains("commit"), "{err}");
    }

    #[test]
    fn a_url_that_disagrees_with_its_commit_is_refused() {
        let err = one(|m| {
            let url = m["url"].as_str().unwrap().replace("/resolve/", "/resolve/0");
            m["url"] = url.into();
        })
        .unwrap_err();
        assert!(err.contains("url must be exactly"), "{err}");
    }

    #[test]
    fn malformed_digests_ids_and_duplicates_are_refused() {
        assert!(one(|m| m["sha256"] = "ABC".into()).unwrap_err().contains("sha256"));
        assert!(one(|m| m["sha256"] = "00FE7986FF5F6B463E62455821146049DB6F9313603938A70800D1FB69EF11A4".into()).is_err());
        assert!(one(|m| m["id"] = "../../etc".into()).unwrap_err().contains("safe file name"));
        assert!(one(|m| m["id"] = "qwen3.5-2b-q4km".into()).unwrap_err().contains("duplicate"));
        assert!(one(|m| m["default"] = false.into()).unwrap_err().contains("exactly one default"));
        assert!(one(|m| m["file"] = "x/../y.gguf".into()).is_err());
        assert!(one(|m| m["purpose"] = "chat".into()).is_err());
        assert!(one(|m| m["size_bytes"] = 0.into()).is_err());
    }

    // ── resume math + Range handling ──

    #[test]
    fn resume_planning_covers_every_relation_between_part_and_file() {
        assert_eq!(plan_resume(0, 100), Resume::Fresh);
        assert_eq!(plan_resume(40, 100), Resume::From(40));
        assert_eq!(plan_resume(100, 100), Resume::Complete);
        assert_eq!(plan_resume(101, 100), Resume::Discard);
    }

    #[test]
    fn content_range_parsing() {
        assert_eq!(parse_content_range("bytes 40-99/100"), Some((40, 99, Some(100))));
        assert_eq!(parse_content_range("bytes 0-0/*"), Some((0, 0, None)));
        assert_eq!(parse_content_range("bytes 9-3/100"), None);
        assert_eq!(parse_content_range("items 0-1/2"), None);
        assert_eq!(parse_content_range("bytes x-1/2"), None);
    }

    /// DELIBERATE-BREAK (applied, failed, restored): deleting the `if a != offset` branch in
    /// `accept_response` made the "wrong offset" assertion here AND
    /// `a_206_that_starts_somewhere_else_is_never_spliced_in` fail.
    #[test]
    fn a_response_is_judged_before_any_byte_is_written() {
        assert_eq!(accept_response(206, Some("bytes 40-99/100"), 40, 100), Ok(Accept::Append));
        assert!(accept_response(206, Some("bytes 0-99/100"), 40, 100).unwrap_err().contains("resumed at byte 0"));
        assert!(accept_response(206, Some("bytes 40-99/120"), 40, 100).is_err());
        assert!(accept_response(206, None, 40, 100).is_err());
        assert_eq!(accept_response(200, None, 0, 100), Ok(Accept::Append));
        assert_eq!(accept_response(200, None, 40, 100), Ok(Accept::Restart));
        assert_eq!(accept_response(416, None, 40, 100), Ok(Accept::RetryFresh));
        assert!(accept_response(404, None, 0, 100).is_err());
        assert!(accept_response(500, None, 40, 100).is_err());
    }

    #[test]
    fn a_fresh_download_is_verified_and_sends_no_range() {
        let data = body(300_000);
        let (url, seen) = serve(data.clone(), Mode::Honest, 1);
        let dir = tmpdir("fresh");
        let part = dir.join("m.gguf.part");
        fetch(&url, &part, data.len() as u64, &sha(&data), &AtomicBool::new(false)).unwrap();
        assert_eq!(fs::read(&part).unwrap(), data);
        assert_eq!(lock(&seen).as_slice(), [""]);
    }

    /// DELIBERATE-BREAK (applied, failed, restored): forcing `offset = 0` (ignoring the part on disk)
    /// failed this on the Range assertion — the resume silently became a re-download.
    #[test]
    fn a_partial_download_resumes_with_a_range_and_ends_with_the_whole_file() {
        let data = body(300_000);
        let (url, seen) = serve(data.clone(), Mode::Honest, 1);
        let dir = tmpdir("resume");
        let part = dir.join("m.gguf.part");
        fs::write(&part, &data[..123_456]).unwrap();
        fetch(&url, &part, data.len() as u64, &sha(&data), &AtomicBool::new(false)).unwrap();
        assert_eq!(fs::read(&part).unwrap(), data);
        assert_eq!(lock(&seen).as_slice(), ["bytes=123456-"]);
    }

    #[test]
    fn a_server_that_ignores_range_restarts_the_file_instead_of_appending_it() {
        let data = body(200_000);
        let (url, _) = serve(data.clone(), Mode::IgnoreRange, 1);
        let dir = tmpdir("ignore");
        let part = dir.join("m.gguf.part");
        fs::write(&part, &data[..50_000]).unwrap();
        fetch(&url, &part, data.len() as u64, &sha(&data), &AtomicBool::new(false)).unwrap();
        assert_eq!(fs::read(&part).unwrap(), data, "200 body must replace, not extend, the part");
    }

    #[test]
    fn a_206_that_starts_somewhere_else_is_never_spliced_in() {
        let data = body(200_000);
        let (url, _) = serve(data.clone(), Mode::WrongOffset, 1);
        let dir = tmpdir("wrongoff");
        let part = dir.join("m.gguf.part");
        fs::write(&part, &data[..50_000]).unwrap();
        let err = fetch(&url, &part, data.len() as u64, &sha(&data), &AtomicBool::new(false)).unwrap_err();
        assert!(matches!(err, DlError::Failed(ref m) if m.contains("resumed at byte 0")), "{err:?}");
        assert_eq!(fs::read(&part).unwrap(), &data[..50_000], "the verified prefix must be untouched");
    }

    #[test]
    fn a_416_throws_the_part_away_and_starts_clean() {
        let data = body(100_000);
        let (url, seen) = serve(data.clone(), Mode::Refuse416, 2);
        let dir = tmpdir("416");
        let part = dir.join("m.gguf.part");
        fs::write(&part, vec![9u8; 10]).unwrap();
        fetch(&url, &part, data.len() as u64, &sha(&data), &AtomicBool::new(false)).unwrap();
        assert_eq!(fs::read(&part).unwrap(), data);
        assert_eq!(lock(&seen).as_slice(), ["bytes=10-", ""]);
    }

    #[test]
    fn a_dropped_connection_keeps_the_prefix_and_the_next_attempt_finishes_it() {
        let data = body(300_000);
        let dir = tmpdir("drop");
        let part = dir.join("m.gguf.part");
        let (url, _) = serve(data.clone(), Mode::DropAfter(100_000), 1);
        let err = fetch(&url, &part, data.len() as u64, &sha(&data), &AtomicBool::new(false)).unwrap_err();
        assert!(matches!(err, DlError::Failed(_)), "{err:?}");
        let kept = fs::metadata(&part).unwrap().len();
        assert_eq!(kept, 100_000, "the bytes that arrived are a valid prefix and are kept");

        let (url, seen) = serve(data.clone(), Mode::Honest, 1);
        fetch(&url, &part, data.len() as u64, &sha(&data), &AtomicBool::new(false)).unwrap();
        assert_eq!(fs::read(&part).unwrap(), data);
        assert_eq!(lock(&seen).as_slice(), ["bytes=100000-"]);
    }

    /// DELIBERATE-BREAK (applied, failed, restored): replacing `digest != expected_sha` with
    /// `false` let the corrupted bytes through as Ok — this test is the only thing between a
    /// swapped file on the CDN and a model the app would load.
    #[test]
    fn a_digest_mismatch_fails_and_deletes_the_part() {
        let data = body(50_000);
        let (url, _) = serve(data.clone(), Mode::Honest, 1);
        let dir = tmpdir("sha");
        let part = dir.join("m.gguf.part");
        let wrong = sha(b"something else");
        let err = fetch(&url, &part, data.len() as u64, &wrong, &AtomicBool::new(false)).unwrap_err();
        assert!(matches!(err, DlError::Failed(ref m) if m.contains("failed verification")), "{err:?}");
        assert!(!part.exists(), "provably wrong bytes must not survive to be resumed");
    }

    #[test]
    fn a_complete_part_is_verified_without_touching_the_network() {
        let data = body(10_000);
        let dir = tmpdir("complete");
        let part = dir.join("m.gguf.part");
        fs::write(&part, &data).unwrap();
        // Nothing listens on this URL: any request would fail the test.
        fetch("http://127.0.0.1:9/never", &part, data.len() as u64, &sha(&data), &AtomicBool::new(false)).unwrap();
    }

    #[test]
    fn more_bytes_than_the_catalog_size_is_a_different_file() {
        let data = body(20_000);
        let (url, _) = serve(data.clone(), Mode::Honest, 1);
        let dir = tmpdir("long");
        let part = dir.join("m.gguf.part");
        let err = fetch(&url, &part, 10_000, &sha(&data[..10_000]), &AtomicBool::new(false)).unwrap_err();
        assert!(matches!(err, DlError::Failed(ref m) if m.contains("more data")), "{err:?}");
    }

    #[test]
    fn cancelling_stops_the_download_and_keeps_the_part() {
        let data = body(100_000);
        let (url, _) = serve(data.clone(), Mode::Honest, 1);
        let dir = tmpdir("cancel");
        let part = dir.join("m.gguf.part");
        fs::write(&part, &data[..1_000]).unwrap();
        let err = fetch(&url, &part, data.len() as u64, &sha(&data), &AtomicBool::new(true)).unwrap_err();
        assert_eq!(err, DlError::Cancelled);
        assert!(part.exists());
    }

    // ── atomic install ──

    fn manifest(id: &str, verified: bool) -> Manifest {
        Manifest { id: id.into(), display_name: id.into(), sha256: "0".repeat(64), size_bytes: 3, verified, source: "download".into(), installed_at: 0 }
    }

    /// DELIBERATE-BREAK (applied, failed, restored): making `finalize` `fs::copy` instead of
    /// `fs::rename` failed the "part is gone" assertion — a copy is neither atomic nor a move.
    #[test]
    fn finalizing_moves_the_part_into_place_and_records_it() {
        let dir = tmpdir("final");
        let part = part_path(&dir, "m");
        fs::write(&part, b"abc").unwrap();
        assert!(installed(&dir, "m").is_none());
        let path = finalize(&dir, &part, &manifest("m", true)).unwrap();
        assert_eq!(path, model_path(&dir, "m"));
        assert!(!part.exists());
        assert_eq!(fs::read(&path).unwrap(), b"abc");
        assert_eq!(installed(&dir, "m").unwrap(), manifest("m", true));
        assert!(!dir.join("m.manifest.tmp").exists(), "no temp file left behind");
    }

    #[test]
    fn a_model_file_without_a_manifest_is_not_installed() {
        let dir = tmpdir("orphan");
        fs::write(model_path(&dir, "m"), b"GGUF").unwrap();
        assert!(installed(&dir, "m").is_none());
        // And a manifest naming a DIFFERENT id is not accepted as this one's.
        fs::write(manifest_path(&dir, "m"), serde_json::to_vec(&manifest("other", true)).unwrap()).unwrap();
        assert!(installed(&dir, "m").is_none());
    }

    // ── import ──

    fn gguf(n: usize) -> Vec<u8> {
        let mut v = b"GGUF".to_vec();
        v.extend(body(n));
        v
    }

    fn entry_for(bytes: &[u8]) -> CatalogEntry {
        let mut e = catalog().unwrap()[0].clone();
        e.id = "test-model".into();
        e.sha256 = sha(bytes);
        e.size_bytes = bytes.len() as u64;
        e
    }

    #[test]
    fn importing_a_known_file_installs_it_as_that_model_verified() {
        let src_dir = tmpdir("imp-src");
        let dir = tmpdir("imp");
        let bytes = gguf(5_000);
        let src = src_dir.join("mine.gguf");
        fs::write(&src, &bytes).unwrap();
        let m = import_file(&dir, &src, &[entry_for(&bytes)], false, &AtomicBool::new(false), &mut |_, _| {}).unwrap();
        assert_eq!((m.id.as_str(), m.verified), ("test-model", true));
        assert_eq!(fs::read(model_path(&dir, "test-model")).unwrap(), bytes);
        assert!(src.exists(), "the user's own file is copied, never moved");
    }

    /// DELIBERATE-BREAK (applied, failed, restored): dropping the `None if accept_unverified` guard
    /// (so every unknown file took that arm) failed the first assertion here.
    #[test]
    fn an_unknown_file_needs_explicit_consent_and_never_takes_a_catalog_id() {
        let src_dir = tmpdir("unk-src");
        let dir = tmpdir("unk");
        let bytes = gguf(4_000);
        let src = src_dir.join("mystery.gguf");
        fs::write(&src, &bytes).unwrap();
        let cat = catalog().unwrap();
        let err = import_file(&dir, &src, cat, false, &AtomicBool::new(false), &mut |_, _| {}).unwrap_err();
        assert!(matches!(err, DlError::Failed(ref m) if m.contains("unverified")), "{err:?}");
        assert_eq!(fs::read_dir(&dir).unwrap().count(), 0, "a refused import leaves nothing behind");

        let m = import_file(&dir, &src, cat, true, &AtomicBool::new(false), &mut |_, _| {}).unwrap();
        assert!(!m.verified);
        assert_eq!(m.id, format!("local-{}", &sha(&bytes)[..12]));
        assert!(find_entry(cat, &m.id).is_none());
        let listed = list_models(&dir, cat, &|_| false, None);
        assert!(listed.models.iter().any(|v| v.id == m.id && v.verified == Some(false)));
    }

    #[test]
    fn a_file_that_is_not_gguf_or_not_absolute_is_refused() {
        let dir = tmpdir("notgguf");
        let src = dir.join("notes.txt");
        fs::write(&src, b"hello world").unwrap();
        let cat = catalog().unwrap();
        assert!(import_file(&dir, &src, cat, true, &AtomicBool::new(false), &mut |_, _| {}).is_err());
        assert!(import_file(&dir, Path::new("relative.gguf"), cat, true, &AtomicBool::new(false), &mut |_, _| {}).is_err());
        assert!(import_file(&dir, &dir, cat, true, &AtomicBool::new(false), &mut |_, _| {}).is_err());
    }

    // ── memory ──

    const VM_STAT: &str = "Mach Virtual Memory Statistics: (page size of 16384 bytes)\n\
        Pages free:                                    65301.\n\
        Pages active:                                 660821.\n\
        Pages inactive:                               627950.\n\
        Pages speculative:                             31306.\n\
        Pages throttled:                                   0.\n\
        Pages wired down:                             352464.\n\
        Pages purgeable:                                3924.\n";

    #[test]
    fn vm_stat_is_read_as_reclaimable_pages_times_page_size() {
        assert_eq!(parse_vm_stat(VM_STAT), Some((65301 + 627950 + 31306 + 3924) * 16384));
        assert_eq!(parse_vm_stat("nothing useful"), None);
    }

    const GB: u64 = 1 << 30;

    /// DELIBERATE-BREAK (applied, failed, restored): comparing against `total_bytes` only (dropping
    /// the `available_bytes` check) failed the second assertion — a 36 GB machine with 2 GB free
    /// would have been allowed to start a 4 GB model and swap.
    #[test]
    fn the_ram_gate_refuses_on_total_and_on_what_is_free_now() {
        let m = |t, a| Some(MemInfo { total_bytes: t * GB, available_bytes: a * GB });
        assert!(ram_gate(m(8, 7), 12 * GB, "X").unwrap_err().contains("in total"));
        assert!(ram_gate(m(36, 2), 4 * GB, "X").unwrap_err().contains("available right now"));
        assert!(ram_gate(m(36, 20), 4 * GB, "X").is_ok());
        assert!(ram_gate(None, 400 * GB, "X").is_ok(), "unmeasurable is not a reason to refuse");
    }

    /// The bands are MEASURED, not the plan's guess. The plan put Standard at 24–36 GB; on this
    /// 36 GB M5 Max the 35B MoE (a) failed the RAM gate under an ordinary working set (11.8 GB
    /// available vs 22.6 GB needed) and (b) hand-judged no better than the 4B at filling (79% vs
    /// 78%). So 36 GB is recommended Lite, with Standard one click away; Standard starts at 48 GB.
    ///
    /// DELIBERATE-BREAK (applied, failed, restored): iterating tiers smallest-first
    /// (`tiers.iter()` instead of `.rev()`) returned Lite everywhere and failed the 64 GB line.
    #[test]
    fn the_recommended_tier_follows_total_memory() {
        let cat = catalog().unwrap();
        assert_eq!(recommend(cat, Some(8 * GB)).as_deref(), Some("qwen3.5-2b-q4km"));
        assert_eq!(recommend(cat, Some(16 * GB)).as_deref(), Some("qwen3.5-4b-q4km"));
        assert_eq!(recommend(cat, Some(24 * GB)).as_deref(), Some("qwen3.5-4b-q4km"), "22 GB of weights do not fit a 24 GB Mac's GPU");
        assert_eq!(recommend(cat, Some(32 * GB)).as_deref(), Some("qwen3.5-4b-q4km"));
        assert_eq!(recommend(cat, Some(36 * GB)).as_deref(), Some("qwen3.5-4b-q4km"));
        assert_eq!(recommend(cat, Some(48 * GB)).as_deref(), Some("qwen3.6-35b-a3b-q4km"));
        assert_eq!(recommend(cat, Some(64 * GB)).as_deref(), Some("qwen3.6-35b-a3b-q4km"));
        assert_eq!(recommend(cat, Some(128 * GB)).as_deref(), Some("qwen3.5-122b-a10b-q4km"));
        assert_eq!(recommend(cat, None).as_deref(), Some("qwen3.5-4b-q4km"));
        let r = recommend_in(tiers().unwrap(), cat, Some(36 * GB)).unwrap();
        assert_eq!(r.tier, "lite");
        assert!(r.why.starts_with("This Mac has 36 GB of memory, which "), "{}", r.why);
        let r = recommend_in(tiers().unwrap(), cat, Some(64 * GB)).unwrap();
        assert_eq!(r.tier, "standard");
        let small = recommend_in(tiers().unwrap(), cat, Some(8 * GB)).unwrap();
        assert!(small.why.contains("smaller Qwen3.5 2B") && small.why.contains("16 GB"), "{}", small.why);
        // Experimental never auto-recommended, however big the machine.
        for gb in [24, 64, 192, 1024] {
            assert_ne!(recommend_in(tiers().unwrap(), cat, Some(gb * GB)).unwrap().tier, "overnight");
        }
    }

    // ── multi-part download ──

    /// A server for several files at once; logs every path requested.
    fn serve_many(files: Vec<(String, Vec<u8>)>, max_requests: usize) -> (String, Arc<Mutex<Vec<String>>>) {
        let listener = TcpListener::bind("127.0.0.1:0").unwrap();
        let port = listener.local_addr().unwrap().port();
        let seen = Arc::new(Mutex::new(Vec::new()));
        let log = seen.clone();
        std::thread::spawn(move || {
            for stream in listener.incoming().take(max_requests) {
                let mut stream = stream.unwrap();
                let mut reader = BufReader::new(stream.try_clone().unwrap());
                let mut first = String::new();
                reader.read_line(&mut first).unwrap();
                loop {
                    let mut line = String::new();
                    if reader.read_line(&mut line).unwrap_or(0) == 0 || line == "\r\n" {
                        break;
                    }
                }
                let path = first.split_whitespace().nth(1).unwrap_or("").to_string();
                lock(&log).push(path.clone());
                match files.iter().find(|(p, _)| path.ends_with(p.as_str())) {
                    Some((_, data)) => {
                        let _ = write!(stream, "HTTP/1.1 200 OK\r\nContent-Length: {}\r\nConnection: close\r\n\r\n", data.len());
                        let _ = stream.write_all(data);
                    }
                    None => {
                        let _ = write!(stream, "HTTP/1.1 404 Not Found\r\nContent-Length: 0\r\nConnection: close\r\n\r\n");
                    }
                }
            }
        });
        (format!("http://127.0.0.1:{port}"), seen)
    }

    fn parts_entry(parts: &[(&str, &[u8])]) -> CatalogEntry {
        let ps: Vec<Part> = parts.iter().map(|(p, b)| Part { path: p.to_string(), size_bytes: b.len() as u64, sha256: sha(b) }).collect();
        let mut e = catalog().unwrap()[0].clone();
        e.id = "multi-test".into();
        e.size_bytes = ps.iter().map(|p| p.size_bytes).sum();
        e.sha256 = parts_digest(&ps);
        e.file = ps[0].basename().to_string();
        e.parts = ps;
        e
    }

    /// DELIBERATE-BREAK (applied, failed, restored): removing the "already present under its final
    /// name" skip made the resumed run fetch shard 1 again, failing the request-log assertion.
    #[test]
    fn a_multi_part_model_downloads_verifies_resumes_and_installs_as_one_directory() {
        let a = body(3000);
        let b = body(5000).into_iter().rev().collect::<Vec<u8>>();
        let dir = tmpdir("multi");
        let files = vec![("x-00001-of-00002.gguf".to_string(), a.clone()), ("x-00002-of-00002.gguf".to_string(), b.clone())];
        let (base, log) = serve_many(files, 8);
        let mut e = parts_entry(&[("x-00001-of-00002.gguf", &a), ("x-00002-of-00002.gguf", &b)]);
        e.repo = "o/n".into();
        let client = reqwest::Client::builder().build().unwrap();
        let staging = staging_dir(&dir, &e.id);
        fs::create_dir_all(&staging).unwrap();
        // An earlier, interrupted run left shard 1 verified under its final name.
        let p1 = &e.parts[0];
        tauri::async_runtime::block_on(download_file(&client, &format!("{base}/{}", p1.path), &staging.join(format!("{}.part", p1.basename())), p1.size_bytes, &p1.sha256, &AtomicBool::new(false), &mut |_, _| {})).unwrap();
        fs::rename(staging.join(format!("{}.part", p1.basename())), staging.join(p1.basename())).unwrap();
        assert_eq!(staged_bytes(&dir, &e.id), 3000);
        assert!(installed(&dir, &e.id).is_none(), "nothing is installed until every part is verified");

        // Resume through the real loop, with the mirror standing in for huggingface.co.
        let mut seen_total = 0u64;
        let staged = tauri::async_runtime::block_on(download_parts_from(&client, &base, &e, &dir, &AtomicBool::new(false), &mut |got, _| seen_total = got)).unwrap();
        assert_eq!(seen_total, 8000, "progress counts across parts");
        let m = Manifest { id: e.id.clone(), display_name: "m".into(), sha256: e.sha256.clone(), size_bytes: e.size_bytes, verified: true, source: "download".into(), installed_at: 0 };
        let root = finalize_bundle(&dir, &staged, &m).unwrap();
        assert_eq!(fs::read(root.join("x-00001-of-00002.gguf")).unwrap(), a);
        assert_eq!(fs::read(root.join("x-00002-of-00002.gguf")).unwrap(), b);
        assert!(installed(&dir, &e.id).is_some());
        assert!(!staging.exists());
        assert_eq!(runtime_model_path(&dir, Some(&e), &e.id), root.join("x-00001-of-00002.gguf"));
        let reqs = lock(&log).clone();
        assert_eq!(reqs.iter().filter(|p| p.ends_with("x-00001-of-00002.gguf")).count(), 1, "{reqs:?}");
    }


    /// NOT a unit test: downloads the real default model (~2.7 GB) through `download_file` +
    /// `finalize`, into `CG_MODELS_DIR` or the app's real models dir. Run on purpose with
    /// `cargo test real_download -- --ignored --nocapture`.
    #[test]
    #[ignore]
    fn real_download_of_the_default_model() {
        let dir = std::env::var("CG_MODELS_DIR").map(PathBuf::from).unwrap_or_else(|_| {
            PathBuf::from(std::env::var("HOME").unwrap())
                .join("Library/Application Support/com.canongraph.desktop/models")
        });
        let cat = catalog().unwrap();
        let id = std::env::var("CG_MODEL_ID").unwrap_or_else(|_| cat.iter().find(|e| e.default).unwrap().id.clone());
        let e = find_entry(cat, &id).unwrap().clone();
        if installed(&dir, &e.id).is_some() {
            println!("already installed at {}", runtime_model_path(&dir, Some(&e), &e.id).display());
            return;
        }
        let part = part_path(&dir, &e.id);
        let t0 = Instant::now();
        let mut last = Instant::now();
        let mut progress = move |got: u64, total: u64| {
            if last.elapsed() > Duration::from_secs(10) {
                println!("{got}/{total} ({:.0}%)", got as f64 * 100.0 / total as f64);
                last = Instant::now();
            }
        };
        let client = download_client().unwrap();
        let m = Manifest { id: e.id.clone(), display_name: e.display_name.clone(), sha256: e.sha256.clone(), size_bytes: e.size_bytes, verified: true, source: "download".into(), installed_at: now_secs() };
        let path = if e.multi_part() {
            let staged = tauri::async_runtime::block_on(download_parts(&client, &e, &dir, &AtomicBool::new(false), &mut progress)).unwrap();
            finalize_bundle(&dir, &staged, &m).unwrap()
        } else {
            tauri::async_runtime::block_on(download_file(&client, &e.url, &part, e.size_bytes, &e.sha256, &AtomicBool::new(false), &mut progress)).unwrap();
            finalize(&dir, &part, &m).unwrap()
        };
        println!("installed {} in {:.1}s (sha256 verified)", path.display(), t0.elapsed().as_secs_f64());
    }
}
