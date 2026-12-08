use tauri::{Manager, Runtime, WebviewWindow};
use tauri_plugin_shell::process::{CommandChild, CommandEvent};
use tauri_plugin_shell::ShellExt;

mod config_store;
use config_store::{AppConfig, ConfigError};

#[derive(Clone)]
struct SidecarAuthToken(String);

/// Keeps the sidecar's stdin open for as long as the app runs. The sidecar
/// exits when its stdin closes, which happens when this is dropped or when
/// the app exits for any reason, crashes included.
struct SidecarChild {
    _child: CommandChild,
}

// ---------------------------------------------------------------------------
// Screen-capture exclusion
// ---------------------------------------------------------------------------

/// Exclude the overlay window from all screen captures, OBS, and video calls.
/// Must be called after the window is created.
#[allow(unused_variables)]
pub fn exclude_from_capture<R: Runtime>(window: &WebviewWindow<R>) {
    #[cfg(target_os = "windows")]
    {
        use windows::Win32::Foundation::HWND;
        use windows::Win32::UI::WindowsAndMessaging::{
            SetWindowDisplayAffinity, WDA_EXCLUDEFROMCAPTURE,
        };

        let hwnd = HWND(window.hwnd().unwrap().0);
        unsafe {
            let _ = SetWindowDisplayAffinity(hwnd, WDA_EXCLUDEFROMCAPTURE);
        }
        log::info!("Screen-capture exclusion applied (Windows)");
    }

    #[cfg(target_os = "macos")]
    {
        use objc2_app_kit::{NSWindow, NSWindowSharingType};

        let ns_window = window.ns_window().unwrap();
        let window: &NSWindow = unsafe { &*ns_window.cast::<NSWindow>() };
        window.setSharingType(NSWindowSharingType::None);
        log::info!("Screen-capture exclusion applied (macOS)");
    }
}

fn should_exclude_from_capture() -> bool {
    if std::env::var_os("CF_DISABLE_CAPTURE_EXCLUSION").is_some() {
        return false;
    }

    if cfg!(debug_assertions) {
        return std::env::var_os("CF_ENABLE_CAPTURE_EXCLUSION").is_some();
    }

    true
}

// ---------------------------------------------------------------------------
// Tauri commands
// ---------------------------------------------------------------------------

/// Show the overlay window. Called from JS when an answer is ready to stream.
#[tauri::command]
fn show_overlay(window: tauri::WebviewWindow) {
    let _ = window.show();
}

/// Hide the overlay window. Called from JS after the answer fades out.
#[tauri::command]
fn hide_overlay(window: tauri::WebviewWindow) {
    let _ = window.hide();
}

/// Move the overlay to a specific screen position.
#[tauri::command]
fn set_overlay_position(window: tauri::WebviewWindow, x: i32, y: i32) {
    let _ = window.set_position(tauri::PhysicalPosition::new(x, y));
}

// ---------------------------------------------------------------------------
// Persistence commands — non-secret config to JSON, secrets to OS keystore
// ---------------------------------------------------------------------------

#[tauri::command]
fn load_config(app: tauri::AppHandle) -> Result<AppConfig, ConfigError> {
    config_store::load(&app)
}

#[tauri::command]
fn save_config(app: tauri::AppHandle, config: AppConfig) -> Result<(), ConfigError> {
    config_store::save(&app, &config)
}

#[tauri::command]
fn set_secret(name: String, value: String) -> Result<(), ConfigError> {
    config_store::set_secret(&name, &value)
}

#[tauri::command]
fn get_secret(name: String) -> Result<Option<String>, ConfigError> {
    config_store::get_secret(&name)
}

#[tauri::command]
fn delete_secret(name: String) -> Result<(), ConfigError> {
    config_store::delete_secret(&name)
}

#[tauri::command]
fn get_sidecar_auth_token(app: tauri::AppHandle) -> String {
    app.state::<SidecarAuthToken>().0.clone()
}

// ---------------------------------------------------------------------------
// App entry point
// ---------------------------------------------------------------------------

#[cfg_attr(mobile, tauri::mobile_entry_point)]
pub fn run() {
    // Default to `info` so the drained sidecar stdout/stderr (logged as
    // `[sidecar] …`) is actually visible. Without this, env_logger defaults to
    // `error` only and the entire Python pipeline runs invisibly — which made
    // a dead session impossible to diagnose. RUST_LOG still overrides.
    env_logger::Builder::from_env(env_logger::Env::default().default_filter_or("info")).init();

    let sidecar_auth_token = uuid::Uuid::new_v4().simple().to_string();
    let sidecar_auth_token_for_env = sidecar_auth_token.clone();

    tauri::Builder::default()
        .manage(SidecarAuthToken(sidecar_auth_token))
        .plugin(tauri_plugin_shell::init())
        .plugin(tauri_plugin_dialog::init())
        .plugin(tauri_plugin_fs::init())
        .plugin(tauri_plugin_notification::init())
        .plugin(tauri_plugin_updater::Builder::new().build())
        .invoke_handler(tauri::generate_handler![
            show_overlay,
            hide_overlay,
            set_overlay_position,
            load_config,
            save_config,
            set_secret,
            get_secret,
            delete_secret,
            get_sidecar_auth_token,
        ])
        .setup(move |app| {
            let window = app.get_webview_window("overlay").unwrap();

            if should_exclude_from_capture() {
                exclude_from_capture(&window);
            } else {
                log::info!("Screen-capture exclusion disabled for this session");
            }

            // Resolve the per-user data dir and pass it to the sidecar
            // via env var. The sidecar keeps its vector index and model cache
            // under CF_DATA_DIR instead of a relative `sidecar/data/` path,
            // so install moves and parallel installs don't share state.
            let data_dir =
                config_store::data_dir(app.handle()).expect("failed to resolve app data dir");
            log::info!("Sidecar CF_DATA_DIR = {}", data_dir.display());

            let shell = app.shell();
            let data_dir_env = data_dir.to_string_lossy().to_string();

            #[cfg(debug_assertions)]
            let sidecar_command = {
                let repo_root = std::path::PathBuf::from(env!("CARGO_MANIFEST_DIR"))
                    .parent()
                    .expect("src-tauri should have a repo parent")
                    .to_path_buf();
                let sidecar_dir = repo_root.join("sidecar");
                let venv_python = if cfg!(windows) {
                    repo_root.join(".venv").join("Scripts").join("python.exe")
                } else {
                    repo_root.join(".venv").join("bin").join("python")
                };
                let python = if venv_python.exists() {
                    venv_python.into_os_string()
                } else {
                    std::ffi::OsString::from("python")
                };

                log::info!(
                    "Launching dev sidecar from source in {}",
                    sidecar_dir.display()
                );
                shell
                    .command(python)
                    .arg("main.py")
                    .current_dir(sidecar_dir)
                    .env("CF_DATA_DIR", data_dir_env)
                    .env("CF_SIDECAR_TOKEN", sidecar_auth_token_for_env.clone())
                    .env("CF_EXIT_WITH_PARENT", "1")
            };

            #[cfg(not(debug_assertions))]
            let sidecar_command = shell
                .sidecar("cf-sidecar")
                .expect("Failed to find cf-sidecar binary")
                .env("CF_DATA_DIR", data_dir_env)
                .env("CF_SIDECAR_TOKEN", sidecar_auth_token_for_env.clone())
                .env("CF_EXIT_WITH_PARENT", "1");

            let (mut rx, child) = sidecar_command.spawn().expect("Failed to spawn cf-sidecar");
            app.manage(SidecarChild { _child: child });

            // Drain sidecar stdout/stderr in a background task so the
            // pipe buffer never fills up and deadlocks the sidecar.
            tauri::async_runtime::spawn(async move {
                while let Some(event) = rx.recv().await {
                    match event {
                        CommandEvent::Stdout(line) => {
                            log::info!("[sidecar] {}", String::from_utf8_lossy(&line));
                        }
                        CommandEvent::Stderr(line) => {
                            log::warn!("[sidecar] {}", String::from_utf8_lossy(&line));
                        }
                        CommandEvent::Terminated(payload) => {
                            log::error!("[sidecar] terminated: {payload:?}");
                            break;
                        }
                        _ => {}
                    }
                }
            });

            log::info!("Banyan started. Sidecar spawned, overlay ready.");
            Ok(())
        })
        .run(tauri::generate_context!())
        .expect("error while running tauri application");
}
