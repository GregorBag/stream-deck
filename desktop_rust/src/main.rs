#![cfg_attr(not(debug_assertions), windows_subsystem = "windows")]
mod audio;
mod dsp;
mod engine;
mod lighting;
mod midi;
mod mixer;
mod model;
mod pads;
mod panel;
mod performance;
mod profile;
use serde_json::{json, Value};
use std::{
    fs,
    sync::{
        mpsc::{self, Sender},
        Arc,
    },
    thread,
    time::Instant,
};
use tauri::{
    tray::{MouseButton, MouseButtonState, TrayIconBuilder, TrayIconEvent},
    AppHandle, Emitter, Manager,
};

enum Event {
    Midi(usize, u8, u8),
    Ui(String, Value, Instant),
    Ports(Vec<String>),
    Connected(bool, String),
    Sample {
        pos: [f32; 4],
        pressed: u16,
        released: u16,
        at: Instant,
    },
    Cal(String),
    Devices(audio::Devices),
    Decoded(usize, u64, Result<Arc<audio::Clip>, String>),
}
#[cfg(test)]
#[test]
#[ignore = "read-only timing on a Windows machine with audio devices"]
fn windows_scan_cost() {
    use std::time::Instant;
    let mut mixer = mixer::Mixer::new();
    for _ in 0..5 {
        let start = Instant::now();
        mixer.refresh();
        let sessions = start.elapsed();
        let start = Instant::now();
        drop(audio::Devices::scan());
        let devices = start.elapsed();
        let start = Instant::now();
        let _ = serialport::available_ports();
        println!(
            "mixer {sessions:?}, devices {devices:?}, port discovery {:?}",
            start.elapsed()
        );
    }
}
#[tauri::command]
fn dispatch(op: String, data: Value, tx: tauri::State<'_, Sender<Event>>) -> Result<(), String> {
    tx.send(Event::Ui(op, data, Instant::now()))
        .map_err(|_| "Служба панели остановлена".into())
}
#[tauri::command]
fn lighting_preview(palette: Value, brightness: u8) -> (u32, Vec<[[u8; 3]; 8]>) {
    lighting::preview(&palette, brightness)
}
#[tauri::command]
async fn choose_sound() -> Result<Option<Value>, String> {
    let Some(path) = rfd::FileDialog::new()
        .add_filter("Аудиозаписи", &["wav", "mp3"])
        .pick_file()
    else {
        return Ok(None);
    };
    let name = path
        .file_stem()
        .unwrap_or_default()
        .to_string_lossy()
        .to_string();
    let ext = path
        .extension()
        .unwrap_or_default()
        .to_string_lossy()
        .to_lowercase();
    if !matches!(ext.as_str(), "wav" | "mp3") {
        return Err("Выберите WAV или MP3".into());
    }
    audio::decode(&path)?;
    let root = model::Store::new().root.join("sounds");
    fs::create_dir_all(&root).map_err(|e| e.to_string())?;
    let id = format!("{}.{ext}", uuid::Uuid::new_v4().simple());
    fs::copy(path, root.join(&id)).map_err(|e| e.to_string())?;
    Ok(Some(json!({"sound_id":id,"display_name":name})))
}
#[tauri::command]
async fn choose_exe() -> Option<String> {
    rfd::FileDialog::new()
        .add_filter("Программы", &["exe"])
        .pick_file()
        .map(|p| p.to_string_lossy().to_string())
}
#[tauri::command]
async fn installed() -> Vec<String> {
    mixer::installed().into_iter().collect()
}
#[tauri::command]
fn fl_setup(app: AppHandle) -> Result<String, String> {
    let dir = app
        .path()
        .document_dir()
        .map_err(|e| e.to_string())?
        .join(r"Image-Line\FL Studio\Settings\Hardware\DJ Poltorashka");
    fs::create_dir_all(&dir).map_err(|e| e.to_string())?;
    let path = dir.join("device_DJPoltorashka.py");
    install_script(&path, include_bytes!("../fl/device_DJPoltorashka.py"))
        .map_err(|e| format!("Не удалось установить {}. {e}", path.display()))?;
    Ok(dir.display().to_string())
}

fn install_script(path: &std::path::Path, script: &[u8]) -> std::io::Result<()> {
    use std::io::{ErrorKind, Write};
    let id = uuid::Uuid::new_v4();
    match fs::read(path) {
        Ok(old) if old == script => return Ok(()),
        Ok(old) => {
            let backup = path.with_file_name(format!("DJPoltorashka-{id}.bak"));
            fs::File::create_new(backup)?.write_all(&old)?;
        }
        Err(e) if e.kind() == ErrorKind::NotFound => (),
        Err(e) => return Err(e),
    }
    let staged = path.with_file_name(format!("DJPoltorashka-{id}.tmp"));
    fs::File::create_new(&staged)?.write_all(script)?;
    fs::rename(staged, path)
}

#[test]
fn controller_upgrade_keeps_previous_script_once() {
    let dir = std::env::temp_dir().join(uuid::Uuid::new_v4().to_string());
    fs::create_dir(&dir).unwrap();
    let path = dir.join("device_DJPoltorashka.py");
    install_script(&path, b"old").unwrap();
    install_script(&path, b"new").unwrap();
    install_script(&path, b"new").unwrap();
    assert_eq!(fs::read(&path).unwrap(), b"new");
    fs::remove_file(path).unwrap();
    let backup = fs::read_dir(&dir).unwrap().next().unwrap().unwrap().path();
    assert_eq!(fs::read(&backup).unwrap(), b"old");
    fs::remove_file(backup).unwrap();
    fs::remove_dir(dir).unwrap();
}

// Saving from FL Trial can replace the starter with a project Trial cannot reopen.
// Always launch the bundled set and preserve edits, including earlier copies.
fn starter_project(
    dir: &std::path::Path,
    set: &performance::LiveSet,
) -> std::io::Result<std::path::PathBuf> {
    use std::io::{ErrorKind, Write};
    let original = set.project;
    for number in 1.. {
        let path = dir.join(if number == 1 {
            format!("{}.flp", set.title)
        } else {
            format!("{} - Live {number}.flp", set.title)
        });
        match fs::metadata(&path) {
            Ok(info) => {
                if info.len() == original.len() as u64 && fs::read(&path)? == original {
                    return Ok(path);
                }
            }
            Err(e) if e.kind() == ErrorKind::NotFound => {
                fs::File::create_new(&path)?.write_all(original)?;
                return Ok(path);
            }
            Err(e) => return Err(e),
        }
    }
    unreachable!()
}

#[test]
fn opening_starter_keeps_edited_projects() {
    let root = std::env::temp_dir().join(uuid::Uuid::new_v4().to_string());
    fs::create_dir(&root).unwrap();
    for set in &performance::SETS {
        let first = starter_project(&root, set).unwrap();
        fs::write(&first, b"saved in FL").unwrap();
        let second = starter_project(&root, set).unwrap();
        assert_ne!(first, second);
        assert_eq!(fs::read(&first).unwrap(), b"saved in FL");
        assert_eq!(fs::read(&second).unwrap(), set.project);
        assert_eq!(starter_project(&root, set).unwrap(), second);
        fs::remove_file(first).unwrap();
        fs::remove_file(second).unwrap();
    }
    fs::remove_dir(root).unwrap();
}

fn bank_dir(
    exe: &std::path::Path,
    set: &performance::LiveSet,
) -> Result<std::path::PathBuf, String> {
    let relative = std::path::Path::new("fl").join("banks").join(set.folder);
    let mut dir = exe.with_file_name(&relative);
    // cargo run places the binary under desktop_rust/target/{debug,release}.
    if !dir.is_dir() {
        if let Some(target) = exe.ancestors().nth(2).filter(|p| p.ends_with("target")) {
            dir = target.with_file_name(&relative);
        }
    }
    if !dir.is_dir() {
        return Err(format!(
            "Не найдена папка {} с проектом и лупами.",
            relative.display()
        ));
    }
    if set.folder == "Stronger" {
        for track in ["All Drums", "Instruments", "Daft Punk", "Acapella"] {
            for pad in 1..=8 {
                let name = format!("Stronger-{track}-{pad}.wav");
                if !dir.join(&name).is_file() {
                    return Err(format!(
                        "Для Stronger нужны 32 локальных WAV. Скопируйте их в {}. Отсутствует {name}.",
                        dir.display()
                    ));
                }
            }
        }
    }
    Ok(dir)
}

#[test]
fn bank_paths_work_for_installed_and_cargo_builds() {
    let root = std::env::temp_dir().join(uuid::Uuid::new_v4().to_string());
    let exe = root.join("DJ Poltorashka.exe");
    let dev = root.join("target/release/dj-poltorashka.exe");
    let live = performance::live_set("Live").unwrap();
    let dir = root.join("fl/banks/Live");
    fs::create_dir_all(&dir).unwrap();
    assert_eq!(bank_dir(&exe, live).unwrap(), dir);
    assert_eq!(bank_dir(&dev, live).unwrap(), dir);
    let local = performance::live_set("Stronger").unwrap();
    fs::create_dir(dir.with_file_name("Stronger")).unwrap();
    assert!(bank_dir(&exe, local).unwrap_err().contains("32"));
    fs::remove_dir_all(root).unwrap();
}

#[tauri::command]
fn fl_project(folder: String) -> Result<(), String> {
    let set = performance::live_set(&folder)?;
    let exe = std::env::current_exe().map_err(|e| e.to_string())?;
    let dir = bank_dir(&exe, set)?;
    let path = starter_project(&dir, set)
        .map_err(|e| format!("Не удалось открыть исходный проект FL Studio. {e}"))?;
    std::process::Command::new("explorer.exe")
        .arg(path)
        .spawn()
        .map_err(|e| e.to_string())?;
    Ok(())
}
fn show(app: &AppHandle, page: &str) {
    if let Some(w) = app.get_webview_window("main") {
        let _ = w.show();
        let _ = w.unminimize();
        let _ = w.set_focus();
        if page != "open" {
            let _ = w.emit("navigation", page);
        }
    }
}
#[tauri::command]
fn tray_select(app: AppHandle, page: String) {
    if let Some(window) = app.get_webview_window("tray") {
        let _ = window.hide();
    }
    if matches!(page.as_str(), "open" | "fl" | "settings" | "exit") {
        show(&app, &page);
    }
}

fn popup(app: &AppHandle, point: tauri::PhysicalPosition<f64>) {
    let Some(window) = app.get_webview_window("tray") else {
        return;
    };
    let mut pos = point.cast::<i32>();
    if let Ok(Some(screen)) = app.monitor_from_point(point.x, point.y) {
        let area = screen.work_area();
        let width = (220. * screen.scale_factor()).round() as i32;
        let height = (180. * screen.scale_factor()).round() as i32;
        let right = area.position.x + area.size.width as i32;
        let bottom = area.position.y + area.size.height as i32;
        pos.x = pos.x.min(right - width).max(area.position.x);
        if pos.y + height > bottom {
            pos.y -= height;
        }
        pos.y = pos.y.min(bottom - height).max(area.position.y);
    }
    let _ = window.set_position(pos);
    let _ = window.show();
    let _ = window.set_focus();
}
fn main() {
    let (tx, rx) = mpsc::channel::<Event>();
    tauri::Builder::default()
        .manage(tx.clone())
        .plugin(tauri_plugin_single_instance::init(|app, args, _| {
            if !args.iter().any(|a| a == "--background") {
                show(app, "open")
            }
        }))
        .invoke_handler(tauri::generate_handler![
            dispatch,
            fl_setup,
            fl_project,
            lighting_preview,
            choose_sound,
            choose_exe,
            installed,
            tray_select
        ])
        .setup(move |app| {
            TrayIconBuilder::with_id("panel")
                .tooltip("DJ Poltorashka")
                .icon(app.default_window_icon().unwrap().clone())
                .on_tray_icon_event(|icon, event| {
                    if let TrayIconEvent::Click {
                        button,
                        button_state: MouseButtonState::Up,
                        position,
                        ..
                    } = event
                    {
                        match button {
                            MouseButton::Left => show(icon.app_handle(), "open"),
                            MouseButton::Right => popup(icon.app_handle(), position),
                            _ => (),
                        }
                    }
                })
                .build(app)?;

            let handle = app.handle().clone();
            thread::Builder::new()
                .name("mixer".into())
                .spawn(move || engine::run(handle, tx, rx))?;
            if !std::env::args().any(|a| a == "--background") {
                show(app.handle(), "open")
            }
            Ok(())
        })
        .on_window_event(|w, e| {
            if w.label() == "tray" && matches!(e, tauri::WindowEvent::Focused(false)) {
                let _ = w.hide();
            }
            if let tauri::WindowEvent::CloseRequested { api, .. } = e {
                api.prevent_close();
                let _ = w.hide();
            }
        })
        .run(tauri::generate_context!())
        .expect("Не удалось запустить DJ Poltorashka")
}
