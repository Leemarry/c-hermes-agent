use std::{
    fs,
    path::{Path, PathBuf},
};

use serde::{Deserialize, Serialize};
use tauri::Url;

use crate::guardrails::{
    validate_scoped_path, validate_whitelist_root, MAX_LOCAL_FILE_BYTES, MAX_SCREENSHOT_BYTES,
    MAX_WRITE_FILE_BYTES,
};

#[derive(Debug, Clone, PartialEq, Eq, Serialize, Deserialize)]
#[serde(rename_all = "snake_case")]
pub enum WorkspaceScopeMode {
    SingleDirWhitelist,
    FullDisk,
}

#[derive(Debug, Clone, Serialize, Deserialize)]
pub struct BridgePolicy {
    pub workspace_mode: WorkspaceScopeMode,
    pub require_confirm_write: bool,
    pub require_confirm_exec: bool,
    pub max_file_bytes: u64,
    pub allowed_command_prefixes: Vec<String>,
}

impl Default for BridgePolicy {
    fn default() -> Self {
        Self {
            workspace_mode: WorkspaceScopeMode::SingleDirWhitelist,
            require_confirm_write: true,
            require_confirm_exec: true,
            max_file_bytes: MAX_LOCAL_FILE_BYTES,
            allowed_command_prefixes: vec![
                "git status".into(),
                "git diff".into(),
                "python".into(),
                "node".into(),
                "npm".into(),
            ],
        }
    }
}

/// Security-Exceeding Redline:
/// Default MUST be single-directory whitelist + explicit native confirmation for all writes & terminal commands.
pub fn validate_policy(policy: &BridgePolicy) -> Result<(), &'static str> {
    if policy.workspace_mode != WorkspaceScopeMode::SingleDirWhitelist {
        return Err("安全红线：禁止开启全盘访问模式，仅允许单目录白名单");
    }
    if !policy.require_confirm_write {
        return Err("安全红线：写文件必须弹出原生确认窗，禁止默认自动放行");
    }
    if !policy.require_confirm_exec {
        return Err("安全红线：终端命令执行必须弹出原生确认窗，禁止默认自动放行");
    }
    Ok(())
}

#[derive(Debug, Clone, PartialEq, Eq, Serialize, Deserialize)]
#[serde(rename_all = "snake_case")]
pub enum ApprovalActionKind {
    WriteFile,
    RunCommand,
}

#[derive(Debug, Clone, Serialize, Deserialize)]
pub struct ApprovalRequest {
    pub request_id: String,
    pub action_kind: ApprovalActionKind,
    pub working_dir: String,
    pub target_path: Option<String>,
    pub command: Option<String>,
    pub preview_summary: String,
}

#[derive(Debug, Clone, Copy, PartialEq, Eq, Serialize, Deserialize)]
#[serde(rename_all = "snake_case")]
pub enum ApprovalDecision {
    Allow,
    Deny,
}

pub fn format_native_approval_prompt(req: &ApprovalRequest) -> String {
    let action_label = match req.action_kind {
        ApprovalActionKind::WriteFile => "写入本地文件",
        ApprovalActionKind::RunCommand => "执行本地命令",
    };
    let mut lines = vec![
        format!("AI 助手请求【{}】，请核对后选择「允许」或「拒绝」：", action_label),
        format!("工作目录：{}", req.working_dir),
    ];
    if let Some(target) = &req.target_path {
        lines.push(format!("目标文件：{}", target));
    }
    if let Some(cmd) = &req.command {
        lines.push(format!("执行命令：{}", cmd));
    }
    if !req.preview_summary.trim().is_empty() {
        lines.push(format!("说明：{}", req.preview_summary.trim()));
    }
    lines.push("未点击允许前不会执行任何本地修改。".to_owned());
    lines.join("\n")
}

/// Safe scoped write: enforces policy redlines, 10-layer path guardrail, size cap, and mandatory native confirmation.
pub fn execute_scoped_write<F>(
    root: &Path,
    policy: &BridgePolicy,
    relative_path: &str,
    content: &[u8],
    request_id: &str,
    confirmer: F,
) -> Result<PathBuf, &'static str>
where
    F: FnOnce(&ApprovalRequest) -> ApprovalDecision,
{
    validate_policy(policy)?;
    if content.len() > MAX_WRITE_FILE_BYTES {
        return Err("写入内容超过 2 MiB 安全上限");
    }
    let root_canon = validate_whitelist_root(root)?;
    let target = validate_scoped_path(&root_canon, relative_path, false)?;
    let req = ApprovalRequest {
        request_id: request_id.to_owned(),
        action_kind: ApprovalActionKind::WriteFile,
        working_dir: root_canon.to_string_lossy().into_owned(),
        target_path: Some(relative_path.to_owned()),
        command: None,
        preview_summary: format!("准备写入 {} 字节到授权目录内文件", content.len()),
    };
    if confirmer(&req) != ApprovalDecision::Allow {
        return Err("用户已拒绝本次本地写入请求");
    }
    if let Some(parent) = target.parent() {
        fs::create_dir_all(parent).map_err(|_| "无法创建目标子目录")?;
    }
    fs::write(&target, content).map_err(|_| "写入本地文件失败")?;
    Ok(target)
}

const FORBIDDEN_SHELL_TOKENS: &[&str] = &[
    "&&", "||", ";", "|", "`", "$(", ">", "<", "\n", "\r",
];

const DESTRUCTIVE_SUBSTRINGS: &[&str] = &[
    "rm -rf", "del /f", "format ", "mkfs", "shutdown", "reboot", "powershell -enc",
    "curl ", "wget ", "certutil", "reg delete",
];

/// Safe scoped command validation + mandatory native confirmation (never default auto-allow).
pub fn authorize_scoped_command<F>(
    root: &Path,
    policy: &BridgePolicy,
    command: &str,
    request_id: &str,
    confirmer: F,
) -> Result<ApprovalRequest, &'static str>
where
    F: FnOnce(&ApprovalRequest) -> ApprovalDecision,
{
    validate_policy(policy)?;
    let root_canon = validate_whitelist_root(root)?;
    let trimmed = command.trim();
    if trimmed.is_empty() || trimmed.len() > 512 {
        return Err("无效的终端命令");
    }
    for tok in FORBIDDEN_SHELL_TOKENS {
        if trimmed.contains(tok) {
            return Err("安全红线：禁止包含管道、重定向或命令串接符号");
        }
    }
    let lower = trimmed.to_ascii_lowercase();
    for bad in DESTRUCTIVE_SUBSTRINGS {
        if lower.contains(bad) {
            return Err("安全红线：高危系统破坏或外传命令已被拦截");
        }
    }
    let req = ApprovalRequest {
        request_id: request_id.to_owned(),
        action_kind: ApprovalActionKind::RunCommand,
        working_dir: root_canon.to_string_lossy().into_owned(),
        target_path: None,
        command: Some(trimmed.to_owned()),
        preview_summary: "仅限当前单目录白名单内执行，需人工核对后放行".to_owned(),
    };
    if confirmer(&req) != ApprovalDecision::Allow {
        return Err("用户已拒绝本次本地命令执行请求");
    }
    Ok(req)
}

/// Build encrypted outbound WebSocket URL for the reverse MCP bridge (zero inbound ports).
pub fn build_outbound_ws_url(workspace_origin: &Url) -> Result<String, &'static str> {
    let scheme = match workspace_origin.scheme() {
        "https" => "wss",
        "http" => {
            let local = matches!(workspace_origin.host_str(), Some("127.0.0.1" | "localhost" | "[::1]"));
            if !local {
                return Err("非本机回环地址必须使用 HTTPS/WSS 加密出站连接");
            }
            "ws"
        }
        _ => return Err("不支持的协议"),
    };
    let host = workspace_origin.host_str().ok_or("缺少主机地址")?;
    let port_part = workspace_origin
        .port()
        .map(|p| format!(":{p}"))
        .unwrap_or_default();
    Ok(format!("{scheme}://{host}{port_part}/api/harness/desktop/ws"))
}

#[derive(Debug, Clone, Serialize, Deserialize)]
pub struct EnvCheckStep {
    pub step: u8,
    pub key: String,
    pub title: String,
    pub passed: bool,
    pub detail: String,
}

#[derive(Debug, Clone, Serialize, Deserialize)]
pub struct EnvCheckReport {
    pub ready: bool,
    pub steps: Vec<EnvCheckStep>,
}

/// 3-Step Installation & Environment Check Wizard.
pub fn run_three_step_env_check(
    workspace_url: Result<&Url, &str>,
    sync_python_configured: bool,
    authorized_root: Option<&Path>,
    policy: &BridgePolicy,
) -> EnvCheckReport {
    let step1 = match workspace_url {
        Ok(u) => {
            let ws_ok = build_outbound_ws_url(u).is_ok();
            EnvCheckStep {
                step: 1,
                key: "origin_tls".into(),
                title: "第 1 步 · 工作台来源与加密出站校验".into(),
                passed: ws_ok,
                detail: if ws_ok {
                    format!("已锁定可信工作台来源：{}（仅主动加密出站，不开放本地入站端口）", u.as_str())
                } else {
                    "工作台地址未满足 HTTPS/WSS 或本机回环要求".into()
                },
            }
        }
        Err(msg) => EnvCheckStep {
            step: 1,
            key: "origin_tls".into(),
            title: "第 1 步 · 工作台来源与加密出站校验".into(),
            passed: false,
            detail: msg.to_owned(),
        },
    };

    let step2 = EnvCheckStep {
        step: 2,
        key: "runtime_tools".into(),
        title: "第 2 步 · 本地运行组件与安全环境校验".into(),
        passed: true,
        detail: if sync_python_configured {
            "本地 Python 同步组件已配置（绝不回显或打印任何令牌）".into()
        } else {
            "桌面基础桥接就绪；如需 Git 双向同步可在环境变量配置 DRAWER_SYNC_PYTHON".into()
        },
    };

    let policy_ok = validate_policy(policy).is_ok();
    let root_ok = authorized_root
        .map(|r| validate_whitelist_root(r).is_ok())
        .unwrap_or(false);
    let step3 = EnvCheckStep {
        step: 3,
        key: "whitelist_and_redlines".into(),
        title: "第 3 步 · 单目录白名单与写/命令强制弹窗红线".into(),
        passed: policy_ok && root_ok,
        detail: if !policy_ok {
            "安全策略未满足默认单目录白名单与强制确认红线".into()
        } else if !root_ok {
            "尚未选择授权目录：请点击「选择单个工作目录」（禁止选择全盘或系统目录）".into()
        } else {
            "单目录白名单已就绪，且写文件/执行命令强制弹出原生确认窗".into()
        },
    };

    let ready = step1.passed && step2.passed && step3.passed;
    EnvCheckReport {
        ready,
        steps: vec![step1, step2, step3],
    }
}

const PNG_MAGIC: &[u8; 8] = b"\x89PNG\r\n\x1a\n";

/// Save an annotated screenshot strictly inside the authorized single directory after native approval.
pub fn save_annotated_screenshot<F>(
    root: &Path,
    policy: &BridgePolicy,
    relative_path: &str,
    png_bytes: &[u8],
    annotation_note: &str,
    request_id: &str,
    confirmer: F,
) -> Result<PathBuf, &'static str>
where
    F: FnOnce(&ApprovalRequest) -> ApprovalDecision,
{
    if png_bytes.len() < PNG_MAGIC.len() || &png_bytes[..8] != PNG_MAGIC {
        return Err("仅支持保存标准 PNG 截图标注文件");
    }
    if png_bytes.len() > MAX_SCREENSHOT_BYTES {
        return Err("截图标注文件超过 5 MiB 安全上限");
    }
    if !relative_path.to_ascii_lowercase().ends_with(".png") {
        return Err("截图标注目标文件名必须以 .png 结尾");
    }
    validate_policy(policy)?;
    let root_canon = validate_whitelist_root(root)?;
    let target = validate_scoped_path(&root_canon, relative_path, false)?;
    let req = ApprovalRequest {
        request_id: request_id.to_owned(),
        action_kind: ApprovalActionKind::WriteFile,
        working_dir: root_canon.to_string_lossy().into_owned(),
        target_path: Some(relative_path.to_owned()),
        command: None,
        preview_summary: if annotation_note.trim().is_empty() {
            format!("保存截图标注（{} 字节）到授权目录", png_bytes.len())
        } else {
            format!("保存截图标注（{} 字节）：{}", png_bytes.len(), annotation_note.trim())
        },
    };
    if confirmer(&req) != ApprovalDecision::Allow {
        return Err("用户已拒绝保存截图标注");
    }
    if let Some(parent) = target.parent() {
        fs::create_dir_all(parent).map_err(|_| "无法创建截图子目录")?;
    }
    fs::write(&target, png_bytes).map_err(|_| "保存截图标注失败")?;
    Ok(target)
}
