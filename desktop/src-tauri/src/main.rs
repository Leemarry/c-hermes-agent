#![cfg_attr(not(debug_assertions), windows_subsystem = "windows")]

use std::{path::{Path, PathBuf}, process::{Child, Command}, sync::Mutex};

use tauri::{Manager, Url, WebviewUrl, WebviewWindowBuilder, menu::MenuBuilder, path::BaseDirectory};
use tauri_plugin_dialog::DialogExt;

fn workspace_url(value: &str) -> Result<Url, &'static str> {
    let url = Url::parse(value).map_err(|_| "Invalid DRAWER_HUB_URL")?;
    let local = matches!(url.host_str(), Some("127.0.0.1" | "localhost" | "[::1]"));
    if !(url.scheme() == "https" || (local && url.scheme() == "http"))
        || url.host_str().is_none()
        || !url.username().is_empty()
        || url.password().is_some()
        || url.path() != "/"
        || url.query().is_some()
        || url.fragment().is_some()
    {
        return Err("Expected an HTTPS workspace origin or HTTP loopback origin");
    }
    Ok(url)
}

fn python_path(value: &Path) -> Result<PathBuf, &'static str> {
    if !value.is_absolute()
        || value.file_name().and_then(|s| s.to_str()).map(str::to_ascii_lowercase).as_deref()
            != Some("python.exe")
        || !value.is_file()
    {
        return Err("请将 DRAWER_SYNC_PYTHON 设置为可信 Python 的绝对路径。");
    }
    Ok(value.to_path_buf())
}

fn start_sync_window(app: &tauri::AppHandle, origin: &Url) -> Result<Child, String> {
    let configured = std::env::var_os("DRAWER_SYNC_PYTHON").unwrap_or_default();
    let python = python_path(Path::new(&configured)).map_err(str::to_owned)?;
    let mut script = app.path().resolve("drawer-sync/desktop_ui.py", BaseDirectory::Resource)
        .map_err(|_| "无法读取桌面同步资源。".to_owned())?;
    if cfg!(debug_assertions) && !script.is_file() {
        script = Path::new(env!("CARGO_MANIFEST_DIR")).join("../../packages/drawer-git-sync/desktop_ui.py");
    }
    if !script.is_file() {
        return Err("缺少本机同步组件，请重新安装桌面应用。".into());
    }
    let preferences = app.path().app_config_dir()
        .map_err(|_| "无法读取桌面设置目录。".to_owned())?;
    let mut command = Command::new(python);
    command.args(["-I", "-B"]).arg(&script)
        .arg("--origin").arg(origin.as_str()).arg("--preferences").arg(preferences)
        .current_dir(script.parent().expect("script contains a parent directory"))
        .env_remove("DRAWER_TOKEN");
    #[cfg(windows)]
    {
        use std::os::windows::process::CommandExt;
        command.creation_flags(0x08000000); // CREATE_NO_WINDOW
    }
    command.spawn().map_err(|_| "无法打开独立同步窗口。".into())
}

fn main() {
    let address = std::env::var("DRAWER_HUB_URL").unwrap_or_else(|_| "http://127.0.0.1:3100".into());
    let url = workspace_url(&address).expect("Check DRAWER_HUB_URL");
    let origin = url.origin();
    let sync_url = url.clone();
    let sync_window = Mutex::new(None::<Child>);
    tauri::Builder::default()
        .plugin(tauri_plugin_dialog::init())
        .menu(|app| MenuBuilder::new(app).text("local-sync", "本地同步").build())
        .on_menu_event(move |app, event| {
            if event.id() != "local-sync" {
                return;
            }
            let Ok(mut window) = sync_window.lock() else { return };
            if let Some(child) = window.as_mut() {
                if matches!(child.try_wait(), Ok(None)) {
                    return;
                }
            }
            match start_sync_window(app, &sync_url) {
                Ok(child) => *window = Some(child),
                Err(message) => app.dialog().message(message).title("本地同步").show(|_| {}),
            }
        })
        .setup(move |app| {
            WebviewWindowBuilder::new(app, "main", WebviewUrl::External(url))
                .title("知识抽屉中枢")
                .inner_size(1440.0, 900.0)
                .min_inner_size(850.0, 600.0)
                .on_navigation(move |next| next.origin() == origin)
                .build()?;
            Ok(())
        })
        .run(tauri::generate_context!())
        .expect("Failed to launch Drawer Hub");
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn workspace_is_one_trusted_origin() {
        assert!(workspace_url("http://127.0.0.1:3100").is_ok());
        assert!(workspace_url("https://hub.example").is_ok());
        for url in ["http://hub.example", "file:///etc/", "https://user@hub.example",
                    "https://hub.example/?key=hidden", "https://hub.example/path",
                    "https://hub.example/#fragment", "http://localhost.example"] {
            assert!(workspace_url(url).is_err());
        }
    }

    #[test]
    fn refuses_relative_shell_and_missing_interpreters() {
        for path in ["python.exe", "C:\\Windows\\System32\\cmd.exe", "C:\\missing\\python.exe"] {
            assert!(python_path(Path::new(path)).is_err());
        }
    }
}
