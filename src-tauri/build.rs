use std::path::PathBuf;

fn main() {
    check_sidecar_binary();
    tauri_build::build()
}

// tauri-build refuses to build when an `externalBin` file is missing, but the
// sidecar binary is gitignored and only PyInstaller produces it. Builds with
// debug assertions never run it (lib.rs starts the sidecar from source), so a
// fresh clone gets an empty stand-in. Every other build runs the bundled
// binary, so an empty or missing one fails the build there.
fn check_sidecar_binary() {
    let target = std::env::var("TARGET").expect("cargo sets TARGET");
    let ext = if std::env::var("CARGO_CFG_TARGET_OS").as_deref() == Ok("windows") {
        ".exe"
    } else {
        ""
    };
    let dir =
        PathBuf::from(std::env::var("CARGO_MANIFEST_DIR").expect("cargo sets CARGO_MANIFEST_DIR"))
            .join("binaries");
    let path = dir.join(format!("cf-sidecar-{target}{ext}"));
    println!("cargo:rerun-if-changed={}", path.display());

    let runs_from_source = std::env::var_os("CARGO_CFG_DEBUG_ASSERTIONS").is_some();
    let size = std::fs::metadata(&path).map(|m| m.len()).ok();

    if runs_from_source {
        if size.is_none() {
            std::fs::create_dir_all(&dir).expect("create src-tauri/binaries");
            let created = std::fs::OpenOptions::new()
                .write(true)
                .create_new(true)
                .open(&path);
            if let Err(e) = created {
                if e.kind() != std::io::ErrorKind::AlreadyExists {
                    panic!("create the dev sidecar stand-in {}: {e}", path.display());
                }
            }
        }
    } else if matches!(size, None | Some(0)) {
        eprintln!(
            "error: {} is missing or empty. Release builds bundle the real sidecar: build it \
             with PyInstaller and copy it there first (\"Bundle sidecar for distribution\" in \
             CLAUDE.md).",
            path.display()
        );
        std::process::exit(1);
    }
}
