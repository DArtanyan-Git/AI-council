// Desktop shell: starts the Python backend, waits for its sign-in link and opens it in a native window.
#![cfg_attr(not(debug_assertions), windows_subsystem = "windows")]

use std::error::Error;
use std::io::{BufRead, BufReader};
use std::path::PathBuf;
use std::process::{Child, Command, Stdio};
use std::sync::Mutex;

use tauri::{AppHandle, Manager, RunEvent, WebviewUrl, WebviewWindowBuilder};

struct Backend(Mutex<Option<Child>>);

fn backend_path(app: &AppHandle) -> Result<PathBuf, Box<dyn Error>> {
    let name = if cfg!(windows) { "council-sidecar.exe" } else { "council-sidecar" };
    Ok(app.path().resource_dir()?.join("sidecar").join(name))
}

fn start_backend(app: &AppHandle) -> Result<(), Box<dyn Error>> {
    let mut command = Command::new(backend_path(app)?);
    // Our end of stdin stays open while we live: the backend exits when it closes, even after a crash here.
    command.stdin(Stdio::piped()).stdout(Stdio::piped()).stderr(Stdio::null());
    #[cfg(windows)]
    {
        use std::os::windows::process::CommandExt;
        command.creation_flags(0x0800_0000); // CREATE_NO_WINDOW
    }
    let mut child = command.spawn()?;
    let stdout = child.stdout.take().ok_or("backend stdout is not available")?;
    app.state::<Backend>().0.lock().unwrap().replace(child);

    let app = app.clone();
    std::thread::spawn(move || {
        let mut opened = false;
        // Keep reading after the window opens, or the backend would block on a full pipe.
        for line in BufReader::new(stdout).lines().map_while(Result::ok) {
            if let (false, Some(payload)) = (opened, line.strip_prefix("AIC_READY ")) {
                match open_main_window(&app, payload) {
                    Ok(()) => opened = true,
                    Err(err) => show_error(&app, &err.to_string()),
                }
            }
        }
        if !opened {
            show_error(&app, "Локальный сервер не запустился. Закройте приложение и откройте его снова.");
        }
    });
    Ok(())
}

fn open_main_window(app: &AppHandle, payload: &str) -> Result<(), Box<dyn Error>> {
    let ready: serde_json::Value = serde_json::from_str(payload)?;
    let url: tauri::Url = ready["url"].as_str().ok_or("backend sent no url")?.parse()?;
    let port = url.port();
    WebviewWindowBuilder::new(app, "main", WebviewUrl::External(url))
        .title("AI Council")
        .inner_size(1420.0, 900.0)
        .min_inner_size(380.0, 560.0)
        // The app window never leaves the local server.
        .on_navigation(move |to| to.host_str() == Some("127.0.0.1") && to.port() == port)
        .build()?;
    if let Some(splash) = app.get_webview_window("splash") {
        splash.close()?;
    }
    Ok(())
}

fn show_error(app: &AppHandle, message: &str) {
    if let Some(splash) = app.get_webview_window("splash") {
        let text = serde_json::Value::from(message).to_string();
        let _ = splash.eval(format!("document.getElementById('status').textContent = {text}").as_str());
    }
}

fn main() {
    tauri::Builder::default()
        .manage(Backend(Mutex::new(None)))
        .setup(|app| {
            if let Err(err) = start_backend(app.handle()) {
                show_error(app.handle(), &format!("Не удалось запустить локальный сервер: {err}"));
            }
            Ok(())
        })
        .build(tauri::generate_context!())
        .expect("failed to build the AI Council window")
        .run(|app, event| {
            if let RunEvent::Exit = event {
                if let Some(mut child) = app.state::<Backend>().0.lock().unwrap().take() {
                    drop(child.stdin.take()); // asks the backend to stop
                    let _ = child.wait();
                }
            }
        });
}
