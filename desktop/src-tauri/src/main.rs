#![cfg_attr(not(debug_assertions), windows_subsystem = "windows")]

use std::{
    fs,
    path::{Component, Path, PathBuf},
    process::{Child, Command},
    sync::Mutex,
};

use tauri::{Manager, State, Url, WebviewUrl, WebviewWindowBuilder, menu::MenuBuilder, path::BaseDirectory};
use tauri_plugin_dialog::DialogExt;

const MAX_LOCAL_FILES: usize = 200;
const MAX_LOCAL_FILE_BYTES: u64 = 512 * 1024;

struct LocalWorkspaceRoot(Mutex<Option<PathBuf>>);

fn is_blocked_segment(name: &str) -> bool {
    let lower = name.to_ascii_lowercase();
    matches!(lower.as_str(), ".git" | "node_modules" | ".env" | ".ssh")
        || lower.starts_with(".env.")
        || lower.ends_with(".local.md")
        || lower.ends_with(".pem")
        || lower.ends_with(".key")
        || lower.starts_with("id_rsa")
        || lower.starts_with("id_ed25519")
}

fn safe_child_path(root: &Path, relative: &str) -> Result<PathBuf, &'static str> {
    if relative.is_empty() || relative.contains('\0') {
        return Err("无效的相对路径");
    }
    let rel_path = Path::new(relative);
    if rel_path.is_absolute() {
        return Err("禁止访问授权目录以外的绝对路径");
    }
    for comp in rel_path.components() {
        match comp {
            Component::Normal(seg) => {
                let s = seg.to_str().ok_or("路径包含非法字符")?;
                if is_blocked_segment(s) {
                    return Err("敏感文件或系统目录已拦截");
                }
            }
            _ => return Err("禁止路径穿越"),
        }
    }
    let root_canon = fs::canonicalize(root).map_err(|_| "无法解析授权目录")?;
    let candidate = fs::canonicalize(root_canon.join(rel_path)).map_err(|_| "文件不存在")?;
    if !candidate.starts_with(&root_canon) || !candidate.is_file() {
        return Err("禁止越出授权目录读取文件");
    }
    Ok(candidate)
}

fn collect_local_files(root: &Path, dir: &Path, depth: usize, out: &mut Vec<String>) {
    if depth > 2 || out.len() >= MAX_LOCAL_FILES {
        return;
    }
    let Ok(entries) = fs::read_dir(dir) else { return };
    for entry in entries.flatten() {
        if out.len() >= MAX_LOCAL_FILES {
            break;
        }
        let path = entry.path();
        let Some(name) = path.file_name().and_then(|s| s.to_str()) else { continue };
        if is_blocked_segment(name) {
            continue;
        }
        if path.is_dir() {
            collect_local_files(root, &path, depth + 1, out);
        } else if path.is_file() {
            if let Ok(rel) = path.strip_prefix(root) {
                out.push(rel.to_string_lossy().replace('\\', "/"));
            }
        }
    }
}

#[tauri::command]
fn pick_local_workspace(app: tauri::AppHandle, state: State<'_, LocalWorkspaceRoot>) -> Result<Option<String>, String> {
    let picked = app.dialog().file().set_title("选择允许读取的单个本地目录").blocking_pick_folder();
    let Some(file_path) = picked else { return Ok(None) };
    let path_buf = file_path.into_path().map_err(|_| "无法读取所选目录路径".to_owned())?;
    let canon = fs::canonicalize(&path_buf).map_err(|_| "无法解析所选目录".to_owned())?;
    if !canon.is_dir() {
        return Err("所选路径不是有效目录".into());
    }
    let mut guard = state.0.lock().map_err(|_| "目录状态锁定失败".to_owned())?;
    let display = canon.to_string_lossy().into_owned();
    *guard = Some(canon);
    Ok(Some(display))
}

#[tauri::command]
fn list_local_workspace_files(state: State<'_, LocalWorkspaceRoot>) -> Result<Vec<String>, String> {
    let guard = state.0.lock().map_err(|_| "目录状态锁定失败".to_owned())?;
    let Some(root) = guard.as_ref() else { return Err("请先显式选择一个授权目录".into()) };
    let mut files = Vec::new();
    collect_local_files(root, root, 0, &mut files);
    files.sort();
    Ok(files)
}

#[tauri::command]
fn read_local_workspace_file(relative_path: String, state: State<'_, LocalWorkspaceRoot>) -> Result<String, String> {
    let guard = state.0.lock().map_err(|_| "目录状态锁定失败".to_owned())?;
    let Some(root) = guard.as_ref() else { return Err("请先显式选择一个授权目录".into()) };
    let target = safe_child_path(root, &relative_path).map_err(str::to_owned)?;
    let meta = fs::metadata(&target).map_err(|_| "无法读取文件信息".to_owned())?;
    if meta.len() > MAX_LOCAL_FILE_BYTES {
        return Err("本地文件超过 512 KiB 只读预览上限".into());
    }
    fs::read_to_string(&target).map_err(|_| "仅支持读取 UTF-8 文本文件".to_owned())
}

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
        .manage(LocalWorkspaceRoot(Mutex::new(None)))
        .plugin(tauri_plugin_dialog::init())
        .invoke_handler(tauri::generate_handler![
            pick_local_workspace,
            list_local_workspace_files,
            read_local_workspace_file
        ])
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

    #[test]
    fn local_workspace_blocks_traversal_and_secrets() {
        let base = std::env::temp_dir().join(format!("dh_local_test_{}", std::process::id()));
        let _ = fs::remove_dir_all(&base);
        fs::create_dir_all(&base).unwrap();
        fs::write(base.join("notes.md"), "hello").unwrap();
        fs::write(base.join(".env"), "SECRET=1").unwrap();
        fs::write(base.join("secret.local.md"), "PRIVATE").unwrap();
        assert!(safe_child_path(&base, "notes.md").is_ok());
        assert!(safe_child_path(&base, "../outside.txt").is_err());
        assert!(safe_child_path(&base, ".env").is_err());
        assert!(safe_child_path(&base, "secret.local.md").is_err());
        let mut listed = Vec::new();
        collect_local_files(&base, &base, 0, &mut listed);
        assert_eq!(listed, vec!["notes.md".to_owned()]);
        let _ = fs::remove_dir_all(&base);
    }
}
