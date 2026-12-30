// Desktop shell: starts the Python backend, waits for its sign-in link, opens the native window,
// and keeps the server alive in the system tray when a remote tunnel or Telegram bot is active (SPEC §9).
#![cfg_attr(not(debug_assertions), windows_subsystem = "windows")]

use std::error::Error;
use std::io::{BufRead, BufReader};
use std::path::PathBuf;
use std::process::{Child, Command, Stdio};
use std::sync::Mutex;

use tauri::menu::{Menu, MenuItem};
use tauri::tray::{MouseButton, MouseButtonState, TrayIconBuilder, TrayIconEvent};
use tauri::{AppHandle, Manager, RunEvent, WebviewUrl, WebviewWindowBuilder, WindowEvent};

struct Backend(Mutex<Option<Child>>);
struct ServerBase(Mutex<Option<String>>);

fn data_dir() -> PathBuf {
    if let Ok(override_dir) = std::env::var("AI_COUNCIL_DATA_DIR") {
        if !override_dir.trim().is_empty() {
            return PathBuf::from(override_dir);
        }
    }
    #[cfg(windows)]
    {
        if let Ok(appdata) = std::env::var("APPDATA") {
            return PathBuf::from(appdata).join("AI Council");
        }
    }
    #[cfg(target_os = "macos")]
    {
        if let Ok(home) = std::env::var("HOME") {
            return PathBuf::from(home).join("Library/Application Support/AI Council");
        }
    }
    if let Ok(xdg) = std::env::var("XDG_DATA_HOME") {
        return PathBuf::from(xdg).join("ai-council");
    }
    PathBuf::from(".")
}

fn remote_access_active() -> bool {
    data_dir().join("remote_active.flag").is_file()
}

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
    if let Some(p) = port {
        app.state::<ServerBase>().0.lock().unwrap().replace(format!("http://127.0.0.1:{p}"));
    }
    let window = WebviewWindowBuilder::new(app, "main", WebviewUrl::External(url))
        .title("AI Council")
        .inner_size(1420.0, 900.0)
        .min_inner_size(380.0, 560.0)
        // The app window never leaves the local server.
        .on_navigation(move |to| to.host_str() == Some("127.0.0.1") && to.port() == port)
        .build()?;
    let win_handle = window.clone();
    let app_for_close = app.clone();
    window.on_window_event(move |event| {
        if let WindowEvent::CloseRequested { api, .. } = event {
            let has_overlay = app_for_close.get_webview_window("ywon-overlay").is_some();
            if remote_access_active() || has_overlay {
                api.prevent_close();
                let _ = win_handle.hide();
            }
        }
    });
    if let Some(widget_url_str) = ready.get("widget_url").and_then(|v| v.as_str()) {
        if let Ok(wurl) = widget_url_str.parse::<tauri::Url>() {
            let _ = spawn_ywon_overlay(app, wurl, port);
        }
    }
    if let Some(splash) = app.get_webview_window("splash") {
        splash.close()?;
    }
    Ok(())
}

fn spawn_ywon_overlay(app: &AppHandle, url: tauri::Url, port: Option<u16>) -> Result<(), Box<dyn Error>> {
    if let Some(existing) = app.get_webview_window("ywon-overlay") {
        let _ = existing.show();
        let _ = existing.set_focus();
        return Ok(());
    }
    let _overlay = WebviewWindowBuilder::new(app, "ywon-overlay", WebviewUrl::External(url))
        .title("Ywon Screen Assistant")
        .inner_size(540.0, 420.0)
        .decorations(false)
        .transparent(true)
        .always_on_top(true)
        .skip_taskbar(true)
        .shadow(false)
        .resizable(false)
        .on_navigation(move |to| to.host_str() == Some("127.0.0.1") && to.port() == port)
        .build()?;
    Ok(())
}

fn setup_tray(app: &AppHandle) -> Result<(), Box<dyn Error>> {
    let show_item = MenuItem::with_id(app, "show", "Открыть AI Council", true, None::<&str>)?;
    let toggle_ywon = MenuItem::with_id(app, "toggle_ywon", "Показать / скрыть виджет Ювона", true, None::<&str>)?;
    let quit_item = MenuItem::with_id(app, "quit", "Выйти", true, None::<&str>)?;
    let menu = Menu::with_items(app, &[&show_item, &toggle_ywon, &quit_item])?;

    let mut builder = TrayIconBuilder::new()
        .menu(&menu)
        .tooltip("AI Council + Ювон")
        .on_menu_event(|app, event| match event.id().as_ref() {
            "show" => {
                if let Some(w) = app.get_webview_window("main") {
                    let _ = w.show();
                    let _ = w.set_focus();
                }
            }
            "toggle_ywon" => {
                if let Some(w) = app.get_webview_window("ywon-overlay") {
                    if w.is_visible().unwrap_or(false) {
                        let _ = w.hide();
                    } else {
                        let _ = w.show();
                    }
                } else if let Some(base) = app.state::<ServerBase>().0.lock().unwrap().clone() {
                    if let Ok(u) = format!("{base}/?widget=1").parse::<tauri::Url>() {
                        let p = u.port();
                        let _ = spawn_ywon_overlay(app, u, p);
                    }
                }
            }
            "quit" => {
                app.exit(0);
            }
            _ => {}
        })
        .on_tray_icon_event(|tray, event| {
            if let TrayIconEvent::Click {
                button: MouseButton::Left,
                button_state: MouseButtonState::Up,
                ..
            } = event
            {
                if let Some(w) = tray.app_handle().get_webview_window("main") {
                    let _ = w.show();
                    let _ = w.set_focus();
                }
            }
        });
    if let Some(icon) = app.default_window_icon().cloned() {
        builder = builder.icon(icon);
    }
    builder.build(app)?;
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
        .manage(ServerBase(Mutex::new(None)))
        .setup(|app| {
            let _ = setup_tray(app.handle());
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
