use std::io::{BufRead, BufReader};
use std::path::PathBuf;
use std::process::{Child, Command, Stdio};
use std::sync::Mutex;
use tauri::{Emitter, Manager, RunEvent, State};

struct EngineState {
    port: Mutex<Option<u16>>,
    child: Mutex<Option<Child>>,
}

/// Dev builds run the venv interpreter directly; packaged builds run the
/// PyInstaller onedir bundle copied into the resource directory.
fn engine_command(app: &tauri::AppHandle) -> Option<Command> {
    if cfg!(debug_assertions) {
        let backend = PathBuf::from(env!("CARGO_MANIFEST_DIR"))
            .parent()?
            .join("backend");
        let python = backend.join(".venv").join("Scripts").join("python.exe");
        if python.exists() {
            let mut cmd = Command::new(python);
            cmd.arg(backend.join("server.py")).current_dir(&backend);
            return Some(cmd);
        }
        eprintln!("[localshelf] dev interpreter missing at {}", python.display());
        return None;
    }

    let exe = app
        .path()
        .resource_dir()
        .ok()?
        .join("engine")
        .join("localshelf-engine.exe");
    if !exe.exists() {
        eprintln!("[localshelf] engine bundle missing at {}", exe.display());
        return None;
    }
    let mut cmd = Command::new(&exe);
    if let Some(parent) = exe.parent() {
        cmd.current_dir(parent);
    }
    Some(cmd)
}

fn start_engine(app: &tauri::AppHandle) {
    let state = app.state::<EngineState>();
    let Some(mut command) = engine_command(app) else {
        return;
    };

    command
        .stdin(Stdio::piped())
        .stdout(Stdio::piped())
        .stderr(Stdio::piped());

    #[cfg(windows)]
    {
        use std::os::windows::process::CommandExt;
        const CREATE_NO_WINDOW: u32 = 0x0800_0000;
        command.creation_flags(CREATE_NO_WINDOW);
    }

    match command.spawn() {
        Ok(mut child) => {
            let stdout = child.stdout.take();
            let stderr = child.stderr.take();
            *state.child.lock().unwrap() = Some(child);

            if let Some(stdout) = stdout {
                let app_handle = app.clone();
                std::thread::spawn(move || {
                    let reader = BufReader::new(stdout);
                    for line in reader.lines().map_while(Result::ok) {
                        if let Ok(payload) = serde_json::from_str::<serde_json::Value>(&line) {
                            if let Some(port) = payload.get("port").and_then(|v| v.as_u64()) {
                                let state = app_handle.state::<EngineState>();
                                *state.port.lock().unwrap() = Some(port as u16);
                                let _ = app_handle.emit("engine-ready", port);
                            }
                        }
                    }
                });
            }

            if let Some(stderr) = stderr {
                std::thread::spawn(move || {
                    let reader = BufReader::new(stderr);
                    for line in reader.lines().map_while(Result::ok) {
                        eprintln!("[engine] {line}");
                    }
                });
            }
        }
        Err(error) => eprintln!("[localshelf] failed to start engine: {error}"),
    }
}

fn stop_engine(state: &EngineState) {
    if let Some(mut child) = state.child.lock().unwrap().take() {
        // Closing stdin is the engine's graceful signal; kill covers hard cases.
        drop(child.stdin.take());
        std::thread::sleep(std::time::Duration::from_millis(150));
        let _ = child.kill();
        let _ = child.wait();
    }
    *state.port.lock().unwrap() = None;
}

#[tauri::command]
fn get_api_base(state: State<'_, EngineState>) -> Result<String, String> {
    match *state.port.lock().unwrap() {
        Some(port) => Ok(format!("http://127.0.0.1:{port}")),
        None => Err("engine-not-ready".into()),
    }
}

#[tauri::command]
fn engine_status(state: State<'_, EngineState>) -> serde_json::Value {
    serde_json::json!({ "port": *state.port.lock().unwrap() })
}

#[cfg_attr(mobile, tauri::mobile_entry_point)]
pub fn run() {
    tauri::Builder::default()
        .plugin(tauri_plugin_dialog::init())
        .manage(EngineState {
            port: Mutex::new(None),
            child: Mutex::new(None),
        })
        .invoke_handler(tauri::generate_handler![get_api_base, engine_status])
        .setup(|app| {
            start_engine(app.handle());
            Ok(())
        })
        .build(tauri::generate_context!())
        .expect("error while building LocalShelf")
        .run(|app, event| {
            if let RunEvent::Exit = event {
                let state = app.state::<EngineState>();
                stop_engine(&state);
            }
        });
}
