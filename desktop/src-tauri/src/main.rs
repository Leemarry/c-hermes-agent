#![cfg_attr(not(debug_assertions), windows_subsystem = "windows")]

mod bridge;
mod guardrails;

use std::{
    fs,
    path::{Path, PathBuf},
    process::{Child, Command},
    sync::Mutex,
};

use serde::Serialize;
use tauri::{
    menu::MenuBuilder, path::BaseDirectory, Manager, State, Url, WebviewUrl, WebviewWindowBuilder,
};
use tauri_plugin_dialog::{DialogExt, MessageDialogButtons};

use bridge::{
    authorize_scoped_command, build_outbound_ws_url, execute_scoped_write,
    format_native_approval_prompt, run_three_step_env_check, save_annotated_screenshot,
    ApprovalDecision, ApprovalRequest, BridgePolicy, EnvCheckReport,
};
use guardrails::{
    collect_local_files, validate_scoped_path, validate_whitelist_root, MAX_LOCAL_FILE_BYTES,
};

struct LocalWorkspaceRoot(Mutex<Option<PathBuf>>);
struct DesktopBridgeState {
    origin: Url,
    policy: Mutex<BridgePolicy>,
}

#[derive(Debug, Clone, Serialize)]
struct DesktopBridgeStatus {
    workspace_mode: String,
    require_confirm_write: bool,
    require_confirm_exec: bool,
    authorized_root: Option<String>,
    outbound_ws_url: Option<String>,
}

fn confirm_with_native_dialog(app: &tauri::AppHandle, req: &ApprovalRequest) -> ApprovalDecision {
    let prompt = format_native_approval_prompt(req);
    let approved = app
        .dialog()
        .message(prompt)
        .title("桌面安全确认 · 请核对后决定")
        .buttons(MessageDialogButtons::OkCancelCustom("允许".into(), "拒绝".into()))
        .blocking_show();
    if approved {
        ApprovalDecision::Allow
    } else {
        ApprovalDecision::Deny
    }
}

#[tauri::command]
fn pick_local_workspace(
    app: tauri::AppHandle,
    state: State<'_, LocalWorkspaceRoot>,
) -> Result<Option<String>, String> {
    let picked = app
        .dialog()
        .file()
        .set_title("选择允许访问的单个本地工作目录（禁止全盘与系统目录）")
        .blocking_pick_folder();
    let Some(file_path) = picked else { return Ok(None) };
    let path_buf = file_path
        .into_path()
        .map_err(|_| "无法读取所选目录路径".to_owned())?;
    let canon = validate_whitelist_root(&path_buf).map_err(str::to_owned)?;
    let mut guard = state.0.lock().map_err(|_| "目录状态锁定失败".to_owned())?;
    let display = canon.to_string_lossy().into_owned();
    *guard = Some(canon);
    Ok(Some(display))
}

#[tauri::command]
fn list_local_workspace_files(state: State<'_, LocalWorkspaceRoot>) -> Result<Vec<String>, String> {
    let guard = state.0.lock().map_err(|_| "目录状态锁定失败".to_owned())?;
    let Some(root) = guard.as_ref() else {
        return Err("请先显式选择一个授权目录".into());
    };
    let mut files = Vec::new();
    collect_local_files(root, root, 0, &mut files);
    files.sort();
    Ok(files)
}

#[tauri::command]
fn read_local_workspace_file(
    relative_path: String,
    state: State<'_, LocalWorkspaceRoot>,
) -> Result<String, String> {
    let guard = state.0.lock().map_err(|_| "目录状态锁定失败".to_owned())?;
    let Some(root) = guard.as_ref() else {
        return Err("请先显式选择一个授权目录".into());
    };
    let target = validate_scoped_path(root, &relative_path, true).map_err(str::to_owned)?;
    let meta = fs::metadata(&target).map_err(|_| "无法读取文件信息".to_owned())?;
    if meta.len() > MAX_LOCAL_FILE_BYTES {
        return Err("本地文件超过 512 KiB 只读预览上限".into());
    }
    fs::read_to_string(&target).map_err(|_| "仅支持读取 UTF-8 文本文件".to_owned())
}

#[tauri::command]
fn get_desktop_bridge_status(
    root_state: State<'_, LocalWorkspaceRoot>,
    bridge_state: State<'_, DesktopBridgeState>,
) -> Result<DesktopBridgeStatus, String> {
    let root_guard = root_state.0.lock().map_err(|_| "目录状态锁定失败".to_owned())?;
    let policy_guard = bridge_state.policy.lock().map_err(|_| "策略锁定失败".to_owned())?;
    Ok(DesktopBridgeStatus {
        workspace_mode: "single_dir_whitelist".into(),
        require_confirm_write: policy_guard.require_confirm_write,
        require_confirm_exec: policy_guard.require_confirm_exec,
        authorized_root: root_guard.as_ref().map(|p| p.to_string_lossy().into_owned()),
        outbound_ws_url: build_outbound_ws_url(&bridge_state.origin).ok(),
    })
}

#[tauri::command]
fn run_desktop_env_check(
    root_state: State<'_, LocalWorkspaceRoot>,
    bridge_state: State<'_, DesktopBridgeState>,
) -> Result<EnvCheckReport, String> {
    let root_guard = root_state.0.lock().map_err(|_| "目录状态锁定失败".to_owned())?;
    let policy_guard = bridge_state.policy.lock().map_err(|_| "策略锁定失败".to_owned())?;
    let configured = std::env::var_os("DRAWER_SYNC_PYTHON").unwrap_or_default();
    let py_ok = python_path(Path::new(&configured)).is_ok();
    Ok(run_three_step_env_check(
        Ok(&bridge_state.origin),
        py_ok,
        root_guard.as_deref(),
        &policy_guard,
    ))
}

#[tauri::command]
fn request_scoped_write_with_confirm(
    app: tauri::AppHandle,
    request_id: String,
    relative_path: String,
    content: String,
    root_state: State<'_, LocalWorkspaceRoot>,
    bridge_state: State<'_, DesktopBridgeState>,
) -> Result<String, String> {
    let root_guard = root_state.0.lock().map_err(|_| "目录状态锁定失败".to_owned())?;
    let Some(root) = root_guard.as_ref() else {
        return Err("请先显式选择一个授权目录".into());
    };
    let policy = bridge_state
        .policy
        .lock()
        .map_err(|_| "策略锁定失败".to_owned())?
        .clone();
    let written = execute_scoped_write(
        root,
        &policy,
        &relative_path,
        content.as_bytes(),
        &request_id,
        |req| confirm_with_native_dialog(&app, req),
    )
    .map_err(str::to_owned)?;
    Ok(written.to_string_lossy().into_owned())
}

#[tauri::command]
fn request_scoped_command_with_confirm(
    app: tauri::AppHandle,
    request_id: String,
    command: String,
    root_state: State<'_, LocalWorkspaceRoot>,
    bridge_state: State<'_, DesktopBridgeState>,
) -> Result<ApprovalRequest, String> {
    let root_guard = root_state.0.lock().map_err(|_| "目录状态锁定失败".to_owned())?;
    let Some(root) = root_guard.as_ref() else {
        return Err("请先显式选择一个授权目录".into());
    };
    let policy = bridge_state
        .policy
        .lock()
        .map_err(|_| "策略锁定失败".to_owned())?
        .clone();
    authorize_scoped_command(root, &policy, &command, &request_id, |req| {
        confirm_with_native_dialog(&app, req)
    })
    .map_err(str::to_owned)
}

#[tauri::command]
fn save_annotated_screenshot_to_workspace(
    app: tauri::AppHandle,
    request_id: String,
    relative_path: String,
    png_bytes: Vec<u8>,
    annotation_note: String,
    root_state: State<'_, LocalWorkspaceRoot>,
    bridge_state: State<'_, DesktopBridgeState>,
) -> Result<String, String> {
    let root_guard = root_state.0.lock().map_err(|_| "目录状态锁定失败".to_owned())?;
    let Some(root) = root_guard.as_ref() else {
        return Err("请先显式选择一个授权目录".into());
    };
    let policy = bridge_state
        .policy
        .lock()
        .map_err(|_| "策略锁定失败".to_owned())?
        .clone();
    let saved = save_annotated_screenshot(
        root,
        &policy,
        &relative_path,
        &png_bytes,
        &annotation_note,
        &request_id,
        |req| confirm_with_native_dialog(&app, req),
    )
    .map_err(str::to_owned)?;
    Ok(saved.to_string_lossy().into_owned())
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
        || value
            .file_name()
            .and_then(|s| s.to_str())
            .map(str::to_ascii_lowercase)
            .as_deref()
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
    let mut script = app
        .path()
        .resolve("drawer-sync/desktop_ui.py", BaseDirectory::Resource)
        .map_err(|_| "无法读取桌面同步资源。".to_owned())?;
    if cfg!(debug_assertions) && !script.is_file() {
        script = Path::new(env!("CARGO_MANIFEST_DIR"))
            .join("../../shared-libs/drawer-git-sync/desktop_ui.py");
    }
    if !script.is_file() {
        return Err("缺少本机同步组件，请重新安装桌面应用。".into());
    }
    let preferences = app
        .path()
        .app_config_dir()
        .map_err(|_| "无法读取桌面设置目录。".to_owned())?;
    let mut command = Command::new(python);
    command
        .args(["-I", "-B"])
        .arg(&script)
        .arg("--origin")
        .arg(origin.as_str())
        .arg("--preferences")
        .arg(preferences)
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
    let address =
        std::env::var("DRAWER_HUB_URL").unwrap_or_else(|_| "http://127.0.0.1:3100".into());
    let url = workspace_url(&address).expect("Check DRAWER_HUB_URL");
    let origin = url.origin();
    let sync_url = url.clone();
    let bridge_origin = url.clone();
    let sync_window = Mutex::new(None::<Child>);
    tauri::Builder::default()
        .manage(LocalWorkspaceRoot(Mutex::new(None)))
        .manage(DesktopBridgeState {
            origin: bridge_origin,
            policy: Mutex::new(BridgePolicy::default()),
        })
        .plugin(tauri_plugin_dialog::init())
        .invoke_handler(tauri::generate_handler![
            pick_local_workspace,
            list_local_workspace_files,
            read_local_workspace_file,
            get_desktop_bridge_status,
            run_desktop_env_check,
            request_scoped_write_with_confirm,
            request_scoped_command_with_confirm,
            save_annotated_screenshot_to_workspace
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
    use bridge::{validate_policy, WorkspaceScopeMode};

    fn test_sandbox_dir(label: &str) -> PathBuf {
        let dir = Path::new(env!("CARGO_MANIFEST_DIR"))
            .join("target")
            .join("test-tmp")
            .join(format!("{}_{}", label, std::process::id()));
        let _ = fs::remove_dir_all(&dir);
        fs::create_dir_all(&dir).unwrap();
        dir
    }

    #[test]
    fn workspace_is_one_trusted_origin() {
        assert!(workspace_url("http://127.0.0.1:3100").is_ok());
        assert!(workspace_url("https://hub.example").is_ok());
        for url in [
            "http://hub.example",
            "file:///etc/",
            "https://user@hub.example",
            "https://hub.example/?key=hidden",
            "https://hub.example/path",
            "https://hub.example/#fragment",
            "http://localhost.example",
        ] {
            assert!(workspace_url(url).is_err());
        }
    }

    #[test]
    fn refuses_relative_shell_and_missing_interpreters() {
        for path in [
            "python.exe",
            "C:\\Windows\\System32\\cmd.exe",
            "C:\\missing\\python.exe",
        ] {
            assert!(python_path(Path::new(path)).is_err());
        }
    }

    #[test]
    fn local_workspace_10_layer_guardrails_block_traversal_and_secrets() {
        let base = test_sandbox_dir("dh_10layer");
        fs::write(base.join("notes.md"), "hello").unwrap();
        fs::write(base.join(".env"), "SECRET=1").unwrap();
        fs::write(base.join("secret.local.md"), "PRIVATE").unwrap();
        fs::write(base.join("server.pem"), "KEY").unwrap();
        fs::write(base.join("id_ed25519"), "SSH").unwrap();

        assert!(validate_scoped_path(&base, "notes.md", true).is_ok());
        for bad in [
            "",
            "../outside.txt",
            "sub/../../outside.txt",
            "/etc/passwd",
            "C:\\Windows\\win.ini",
            "\\\\server\\share\\file.txt",
            "~/.ssh/id_rsa",
            "%USERPROFILE%/notes.md",
            "CON.txt",
            "notes.md:hidden",
            ".git/config",
            "node_modules/pkg/index.js",
            ".env",
            ".env.production",
            "secret.local.md",
            "server.pem",
            "id_ed25519",
        ] {
            assert!(validate_scoped_path(&base, bad, false).is_err(), "expected block for {bad}");
        }

        let mut listed = Vec::new();
        collect_local_files(&base, &base, 0, &mut listed);
        assert_eq!(listed, vec!["notes.md".to_owned()]);
        let _ = fs::remove_dir_all(&base);
    }

    #[test]
    fn rejects_full_disk_and_system_roots() {
        #[cfg(windows)]
        {
            assert!(validate_whitelist_root(Path::new("C:\\")).is_err());
            assert!(validate_whitelist_root(Path::new("C:\\Windows")).is_err());
        }
        let mut bad_policy = BridgePolicy::default();
        bad_policy.workspace_mode = WorkspaceScopeMode::FullDisk;
        assert!(validate_policy(&bad_policy).is_err());

        let mut auto_write = BridgePolicy::default();
        auto_write.require_confirm_write = false;
        assert!(validate_policy(&auto_write).is_err());

        let mut auto_exec = BridgePolicy::default();
        auto_exec.require_confirm_exec = false;
        assert!(validate_policy(&auto_exec).is_err());
    }

    #[test]
    fn write_and_command_require_explicit_native_approval() {
        let base = test_sandbox_dir("dh_approval");
        let policy = BridgePolicy::default();

        // Denied write MUST NOT create the file
        let denied = execute_scoped_write(&base, &policy, "draft.md", b"secret", "req-1", |req| {
            let prompt = format_native_approval_prompt(req);
            assert!(prompt.contains("工作目录："));
            assert!(prompt.contains("目标文件：draft.md"));
            ApprovalDecision::Deny
        });
        assert!(denied.is_err());
        assert!(!base.join("draft.md").exists());

        // Approved write creates the file strictly inside whitelist root
        let allowed = execute_scoped_write(&base, &policy, "sub/report.md", b"# OK", "req-2", |_| {
            ApprovalDecision::Allow
        });
        assert!(allowed.is_ok());
        assert_eq!(fs::read_to_string(base.join("sub/report.md")).unwrap(), "# OK");

        // Shell chaining & destructive commands blocked even before confirmation
        assert!(authorize_scoped_command(&base, &policy, "git status && rm -rf /", "req-3", |_| ApprovalDecision::Allow).is_err());
        assert!(authorize_scoped_command(&base, &policy, "rm -rf .", "req-4", |_| ApprovalDecision::Allow).is_err());

        // Denied safe command fails closed
        assert!(authorize_scoped_command(&base, &policy, "git status", "req-5", |_| ApprovalDecision::Deny).is_err());

        // Approved safe command succeeds and carries working_dir & command
        let approved_cmd = authorize_scoped_command(&base, &policy, "git status", "req-6", |req| {
            let prompt = format_native_approval_prompt(req);
            assert!(prompt.contains("执行命令：git status"));
            ApprovalDecision::Allow
        });
        assert!(approved_cmd.is_ok());
        let _ = fs::remove_dir_all(&base);
    }

    #[test]
    fn env_check_wizard_and_screenshot_annotation_enforced() {
        let base = test_sandbox_dir("dh_wizard");
        let policy = BridgePolicy::default();
        let origin = workspace_url("https://hub.example").unwrap();
        assert_eq!(
            build_outbound_ws_url(&origin).unwrap(),
            "wss://hub.example/api/harness/desktop/ws"
        );

        let before_pick = run_three_step_env_check(Ok(&origin), false, None, &policy);
        assert_eq!(before_pick.steps.len(), 3);
        assert!(!before_pick.ready);

        let after_pick = run_three_step_env_check(Ok(&origin), true, Some(&base), &policy);
        assert!(after_pick.ready);

        // Non-PNG bytes rejected
        assert!(save_annotated_screenshot(&base, &policy, "cap.png", b"not-a-png", "note", "req-7", |_| ApprovalDecision::Allow).is_err());

        // Valid PNG saved only upon explicit Allow
        let fake_png = b"\x89PNG\r\n\x1a\n\x00\x00\x00\rIHDR";
        assert!(save_annotated_screenshot(&base, &policy, "shots/a.png", fake_png, "框选标注", "req-8", |_| ApprovalDecision::Deny).is_err());
        assert!(save_annotated_screenshot(&base, &policy, "shots/a.png", fake_png, "框选标注", "req-9", |_| ApprovalDecision::Allow).is_ok());
        assert!(base.join("shots/a.png").is_file());
        let _ = fs::remove_dir_all(&base);
    }
}
