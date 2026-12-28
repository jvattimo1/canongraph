#[path = "src/engine_facts.rs"]
mod engine_facts;

fn main() {
    // The update feed is baked in at compile time (src/updater.rs): rebuild when it changes.
    println!("cargo:rerun-if-env-changed=CG_RELEASES_REPO");
    println!("cargo:rerun-if-env-changed=CG_UPDATE_FEED_URL");
    engine_identity();
    tauri_build::build()
}

/// Bake THIS tree's engine identity into the shell (src/plugin_check.rs compares another engine
/// against it). Two integers are embedded, never the source. A tree where either cannot be read
/// fails the build: a shell that cannot say which engine it ships would call every other engine
/// "unknown" and offer to replace it.
fn engine_identity() {
    let root = std::path::Path::new(env!("CARGO_MANIFEST_DIR")).join("../../canongraph");
    let compat = root.join("engine_compat.py");
    let log_base = root.join("backends/log_base.py");
    println!("cargo:rerun-if-changed={}", compat.display());
    println!("cargo:rerun-if-changed={}", log_base.display());
    let level = std::fs::read_to_string(&compat)
        .ok()
        .and_then(|t| engine_facts::parse_compat_level(&t))
        .unwrap_or_else(|| panic!("no COMPAT_LEVEL in {}", compat.display()));
    let schema = std::fs::read_to_string(&log_base)
        .ok()
        .and_then(|t| engine_facts::parse_schema_version(&t))
        .unwrap_or_else(|| panic!("no _MIGRATIONS list in {}", log_base.display()));
    println!("cargo:rustc-env=CG_ENGINE_COMPAT_LEVEL={level}");
    println!("cargo:rustc-env=CG_ENGINE_SCHEMA_VERSION={schema}");
}
