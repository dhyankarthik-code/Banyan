use std::path::PathBuf;

fn main() {
    check_sidecar_binary();
    tauri_build::build()
}

// tauri-build refuses to build when an `externalBin` file is missing, but the
// sidecar binary is gitignored and only PyInstaller produces it. Dev builds
// never run it (lib.rs starts the sidecar from source), so a fresh clone gets
// an empty stand-in. A release must ship the real binary, so an empty or
// missing one fails the build there.
fn check_sidecar_binary() {
    let target = std::env::var("TARGET").expect("cargo sets TARGET");
    let ext = if target.contains("windows") {
        ".exe"
    } else {
        ""
    };
    let dir =
        PathBuf::from(std::env::var("CARGO_MANIFEST_DIR").expect("cargo sets CARGO_MANIFEST_DIR"))
            .join("binaries");
    let path = dir.join(format!("cf-sidecar-{target}{ext}"));
    println!("cargo:rerun-if-changed={}", path.display());

    let size = std::fs::metadata(&path).map(|m| m.len()).ok();
    let is_release = std::env::var("PROFILE").as_deref() == Ok("release");

    match (size, is_release) {
        (None, false) => {
            std::fs::create_dir_all(&dir).expect("create src-tauri/binaries");
            std::fs::File::create(&path).expect("create the dev sidecar stand-in");
        }
        (None | Some(0), true) => panic!(
            "{} is missing or empty. Release builds bundle the real sidecar: build it with \
             PyInstaller and copy it there first (\"Bundle sidecar for distribution\" in CLAUDE.md).",
            path.display()
        ),
        _ => {}
    }
}
