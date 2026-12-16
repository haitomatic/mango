#![cfg_attr(not(debug_assertions), windows_subsystem = "windows")]

mod session;
#[cfg(all(feature = "smoke", debug_assertions))]
mod smoke;

use session::{Failure, Session};
use std::{
    io::Read,
    path::PathBuf,
    sync::{
        atomic::{AtomicBool, Ordering},
        Mutex,
    },
    thread,
};
use tauri::{
    menu::{Menu, MenuItem, SubmenuBuilder},
    webview::{DownloadEvent, NewWindowResponse},
    AppHandle, Manager, RunEvent, Url, WebviewUrl, WebviewWindow, WebviewWindowBuilder, Wry,
};

#[derive(Default)]
struct Host {
    active: Mutex<Option<Session>>,
    opening: AtomicBool,
}

enum Selection {
    Folder,
    File,
    Path(PathBuf),
}

fn home() -> Url {
    // Tauri serves bundled pages on a distinct local origin on Windows.
    if cfg!(windows) {
        "http://tauri.localhost/"
    } else {
        "tauri://localhost/"
    }
    .parse()
    .unwrap()
}

fn runtime(app: &AppHandle) -> Result<PathBuf, Failure> {
    let executable = if cfg!(windows) {
        "python.exe"
    } else {
        "bin/python3"
    };
    let bundled = app
        .path()
        .resource_dir()
        .map_err(|_| Failure::Service)?
        .join("runtime")
        .join(executable);
    #[cfg(debug_assertions)]
    if !bundled.is_file() {
        let bin = if cfg!(windows) {
            "Scripts/python.exe"
        } else {
            "bin/python"
        };
        return Ok(PathBuf::from(env!("CARGO_MANIFEST_DIR"))
            .join("../.venv")
            .join(bin));
    }
    Ok(bundled)
}

fn message(window: &WebviewWindow, reason: Failure) {
    let description = match reason {
        Failure::Project => {
            "Choose a Mango project folder with a saved build, or select its plan.json file."
        }
        Failure::Service => "The local preview stopped. Reopen the project to try again.",
    };
    rfd::MessageDialog::new()
        .set_parent(window)
        .set_title("Mango")
        .set_description(description)
        .show();
}

fn install(window: &WebviewWindow, next: Session) -> Result<(), Failure> {
    let host = window.state::<Host>();
    let root = next.root.clone();
    // Pin navigation before the first request. Never hold the lock across a webview call.
    let previous = host.active.lock().unwrap().replace(next);
    if window.navigate(root).is_err() {
        *host.active.lock().unwrap() = previous;
        return Err(Failure::Service);
    }
    drop(previous);
    Ok(())
}

fn lost(app: &AppHandle, root: Url) {
    let host = app.state::<Host>();
    let mut active = host.active.lock().unwrap();
    // A previous child can exit after a replacement has already reached Studio.
    if active.as_ref().is_none_or(|session| session.root != root) {
        return;
    }
    let closed = active.take();
    drop(active);
    drop(closed);
    if let Some(window) = app.get_webview_window("main") {
        let _ = window.navigate(home());
        message(&window, Failure::Service);
    }
}

fn open(app: &AppHandle, selection: Selection) {
    if app.state::<Host>().opening.swap(true, Ordering::AcqRel) {
        return;
    }
    let app = app.clone();
    tauri::async_runtime::spawn(async move {
        let Some(window) = app.get_webview_window("main") else {
            return;
        };
        let path = match selection {
            Selection::Path(path) => std::path::absolute(&path).ok(),
            Selection::Folder => rfd::AsyncFileDialog::new()
                .set_parent(&window)
                .set_title("Open a Mango project folder")
                .pick_folder()
                .await
                .map(|f| f.path().to_owned()),
            Selection::File => rfd::AsyncFileDialog::new()
                .set_parent(&window)
                .set_title("Choose the project's plan.json")
                .add_filter("Project", &["json"])
                .pick_file()
                .await
                .map(|f| f.path().to_owned()),
        };
        let Some(path) = path else {
            app.state::<Host>().opening.store(false, Ordering::Release);
            return;
        };
        let _ = window.set_title("Opening project…");
        let python = runtime(&app);
        let started = tauri::async_runtime::spawn_blocking(move || Session::open(&python?, &path))
            .await
            .unwrap_or(Err(Failure::Service));
        let _ = app.run_on_main_thread(move || {
            let host = window.state::<Host>();
            let opened = started.and_then(|(session, mut output)| {
                let root = session.root.clone();
                install(&window, session)?;
                let app = window.app_handle().clone();
                // A successful child stays silent. EOF signals an exit or a lost pipe.
                thread::spawn(move || {
                    let _ = output.read(&mut [0]);
                    let handle = app.clone();
                    let _ = app.run_on_main_thread(move || lost(&handle, root));
                });
                Ok(())
            });
            let reviewing = host.active.lock().unwrap().is_some();
            let _ = window.set_title(if reviewing { "Mango Studio" } else { "Mango" });
            if let Err(reason) = opened {
                message(&window, reason);
            }
            host.opening.store(false, Ordering::Release);
        });
    });
}

fn navigate(app: &AppHandle, target: &Url) -> bool {
    let host = app.state::<Host>();
    if let Some(session) = host.active.lock().unwrap().as_ref() {
        return session::allowed(&session.root, target);
    }
    // Only the bundled start screen can request a picker. It cannot supply a path.
    let base = home();
    if target == &base || target == &base.join("index.html").unwrap() {
        return true;
    }
    if target == &base.join("open-folder").unwrap() {
        open(app, Selection::Folder);
    } else if target == &base.join("open-file").unwrap() {
        open(app, Selection::File);
    }
    false
}

fn menu(app: &AppHandle) -> tauri::Result<Menu<Wry>> {
    let folder = MenuItem::with_id(
        app,
        "folder",
        "Open Project Folder…",
        true,
        Some("CmdOrCtrl+O"),
    )?;
    let file = MenuItem::with_id(
        app,
        "file",
        "Open Project File…",
        true,
        Some("CmdOrCtrl+Shift+O"),
    )?;
    let projects = SubmenuBuilder::new(app, "File")
        .items(&[&folder, &file])
        .separator()
        .close_window()
        .build()?;
    let edit = SubmenuBuilder::new(app, "Edit")
        .copy()
        .select_all()
        .build()?;
    let window = SubmenuBuilder::new(app, "Window")
        .minimize()
        .fullscreen()
        .build()?;
    #[cfg(target_os = "macos")]
    let mango = SubmenuBuilder::new(app, "Mango")
        .hide()
        .hide_others()
        .separator()
        .quit()
        .build()?;
    Menu::with_items(
        app,
        &[
            #[cfg(target_os = "macos")]
            &mango,
            &projects,
            &edit,
            &window,
        ],
    )
}

fn main() {
    let app = tauri::Builder::default()
        .manage(Host::default())
        .menu(menu)
        .on_menu_event(|app, event| match event.id().as_ref() {
            "folder" => open(app, Selection::Folder),
            "file" => open(app, Selection::File),
            _ => {}
        })
        .setup(|app| {
            let handle = app.handle().clone();
            WebviewWindowBuilder::new(app, "main", WebviewUrl::App("index.html".into()))
                .title("Mango")
                .inner_size(1120., 700.)
                .min_inner_size(620., 460.)
                .center()
                .incognito(true)
                .devtools(false)
                .disable_drag_drop_handler()
                .on_navigation(move |url| navigate(&handle, url))
                .on_new_window(|_, _| NewWindowResponse::Deny)
                .on_download(|view, event| match event {
                    DownloadEvent::Requested { url, .. } => view
                        .state::<Host>()
                        .active
                        .lock()
                        .unwrap()
                        .as_ref()
                        .is_some_and(|session| session::allowed(&session.root, &url)),
                    _ => true,
                })
                .build()?
                .set_focus()?;
            #[cfg(all(feature = "smoke", debug_assertions))]
            smoke::start(app.handle().clone());
            #[cfg(not(all(feature = "smoke", debug_assertions)))]
            if let Some(path) = std::env::args_os().nth(1) {
                open(app.handle(), Selection::Path(path.into()));
            }
            Ok(())
        })
        .build(tauri::generate_context!())
        .expect("Could not initialize Mango");
    app.run(|app, event| {
        if let RunEvent::Exit = event {
            let active = app.state::<Host>().active.lock().unwrap().take();
            drop(active);
        }
    });
}
