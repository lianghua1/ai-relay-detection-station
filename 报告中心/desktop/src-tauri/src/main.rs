#![cfg_attr(not(debug_assertions), windows_subsystem = "windows")]

use std::net::TcpStream;
use std::process::{Child, Command, Stdio};
use std::sync::Mutex;
use std::time::{Duration, Instant};
use tauri::{Manager, RunEvent, WebviewUrl, WebviewWindowBuilder};

struct Sidecar(Mutex<Option<Child>>);

fn port_open(port: u16) -> bool {
    let addr = format!("127.0.0.1:{port}");
    match addr.parse() {
        Ok(sock) => TcpStream::connect_timeout(&sock, Duration::from_millis(250)).is_ok(),
        Err(_) => false,
    }
}

fn wait_for_port(port: u16, timeout: Duration) -> bool {
    let start = Instant::now();
    while start.elapsed() < timeout {
        if port_open(port) {
            return true;
        }
        std::thread::sleep(Duration::from_millis(150));
    }
    false
}

fn station_root() -> String {
    if let Ok(value) = std::env::var("REPORT_CENTER_STATION_ROOT") {
        if !value.trim().is_empty() {
            return value;
        }
    }
    if let Ok(exe_path) = std::env::current_exe() {
        if let Some(dir) = exe_path.parent() {
            for candidate in [dir.join("station-root.txt"), dir.join("resources").join("station-root.txt")] {
                if let Ok(text) = std::fs::read_to_string(candidate) {
                    let text = text.trim().trim_start_matches('\u{feff}');
                    if !text.is_empty() {
                        return text.to_string();
                    }
                }
            }
        }
    }
    let default_root = "D:\\检测站";
    if std::path::Path::new(default_root).is_dir() {
        return default_root.to_string();
    }
    std::env::current_exe()
        .ok()
        .and_then(|p| p.parent().map(|d| d.to_string_lossy().to_string()))
        .unwrap_or_else(|| default_root.to_string())
}

fn spawn_sidecar() -> Option<Child> {
    let exe = std::env::current_exe().ok()?;
    let dir = exe.parent()?;
    let sidecar = dir.join("report-center.exe");
    if !sidecar.is_file() {
        eprintln!("[client] sidecar not found: {}", sidecar.display());
        return None;
    }
    let mut command = Command::new(&sidecar);
    command
        .arg("--no-browser")
        .arg("--station-root")
        .arg(station_root())
        .stdout(Stdio::null())
        .stderr(Stdio::null());
    #[cfg(windows)]
    {
        use std::os::windows::process::CommandExt;
        command.creation_flags(0x08000000);
    }
    match command.spawn() {
        Ok(child) => Some(child),
        Err(err) => {
            eprintln!("[client] spawn sidecar failed: {err}");
            None
        }
    }
}

fn main() {
    tauri::Builder::default()
        .manage(Sidecar(Mutex::new(None)))
        .setup(|app| {
            let mut child = None;
            if !port_open(8790) {
                child = spawn_sidecar();
                if !wait_for_port(8790, Duration::from_secs(20)) {
                    eprintln!("[client] report center did not become ready in 20s");
                }
            }
            if let Some(state) = app.try_state::<Sidecar>() {
                *state.0.lock().unwrap() = child;
            }
            let url = "http://127.0.0.1:8790".parse().expect("valid url");
            WebviewWindowBuilder::new(app, "main", WebviewUrl::External(url))
                .title("检测站 · 报告中心")
                .inner_size(1360.0, 900.0)
                .min_inner_size(960.0, 640.0)
                .center()
                .build()?;
            Ok(())
        })
        .build(tauri::generate_context!())
        .expect("error while building tauri application")
        .run(|app_handle, event| {
            if let RunEvent::Exit = event {
                if let Some(state) = app_handle.try_state::<Sidecar>() {
                    if let Some(mut child) = state.0.lock().unwrap().take() {
                        let _ = child.kill();
                        let _ = child.wait();
                    }
                }
            }
        });
}