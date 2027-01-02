use std::{
    fs,
    path::{Component, Path, PathBuf},
};

pub const MAX_LOCAL_FILES: usize = 200;
pub const MAX_LOCAL_FILE_BYTES: u64 = 512 * 1024;
pub const MAX_WRITE_FILE_BYTES: usize = 2 * 1024 * 1024;
pub const MAX_SCREENSHOT_BYTES: usize = 5 * 1024 * 1024;
pub const MAX_RELATIVE_PATH_LEN: usize = 512;

const WINDOWS_RESERVED_STEMS: &[&str] = &[
    "con", "prn", "aux", "nul",
    "com1", "com2", "com3", "com4", "com5", "com6", "com7", "com8", "com9",
    "lpt1", "lpt2", "lpt3", "lpt4", "lpt5", "lpt6", "lpt7", "lpt8", "lpt9",
];

const BLOCKED_DIR_SEGMENTS: &[&str] = &[
    ".git",
    "node_modules",
    ".ssh",
    ".aws",
    ".gnupg",
    ".kube",
    "windows",
    "system32",
    "syswow64",
    "appdata",
    "programdata",
    "etc",
    "proc",
    "sys",
    "dev",
];

/// Layer 6 & 7: Sensitive file and system directory segment filter.
pub fn is_blocked_segment(name: &str) -> bool {
    let lower = name.trim().to_ascii_lowercase();
    if lower.is_empty() {
        return true;
    }
    if BLOCKED_DIR_SEGMENTS.contains(&lower.as_str()) {
        return true;
    }
    let stem = lower.split('.').next().unwrap_or("");
    if WINDOWS_RESERVED_STEMS.contains(&stem) {
        return true;
    }
    lower == ".env"
        || lower.starts_with(".env.")
        || lower.ends_with(".env")
        || lower.ends_with(".local.md")
        || lower.ends_with(".pem")
        || lower.ends_with(".key")
        || lower.ends_with(".p12")
        || lower.ends_with(".pfx")
        || lower.ends_with(".kdbx")
        || lower.starts_with("id_rsa")
        || lower.starts_with("id_ed25519")
        || lower.starts_with("credentials")
        || lower.starts_with("secrets")
        || lower == ".npmrc"
        || lower == ".netrc"
        || lower == "ntuser.dat"
}

fn strip_win_extended_prefix(p: &Path) -> String {
    let raw = p.to_string_lossy().replace('\\', "/");
    raw.strip_prefix("//?/").unwrap_or(&raw).to_owned()
}

/// Layer 8 (Security-Exceeding Redline): Reject full-disk roots, user home root, and OS system directories.
pub fn validate_whitelist_root(root: &Path) -> Result<PathBuf, &'static str> {
    let canon = fs::canonicalize(root).map_err(|_| "无法解析授权目录")?;
    if !canon.is_dir() {
        return Err("所选路径不是有效目录");
    }
    let normalized = strip_win_extended_prefix(&canon).trim_end_matches('/').to_ascii_lowercase();
    if normalized.is_empty() || normalized == "/" {
        return Err("安全红线：禁止授权根目录或全盘访问，请选择单个专用工作文件夹");
    }
    // Reject Windows drive roots such as "c:" or "d:"
    if normalized.len() == 2 && normalized.as_bytes()[1] == b':' {
        return Err("安全红线：禁止授权整块磁盘根目录，请选择单个专用工作文件夹");
    }
    // Reject user home root directly
    for env_key in ["USERPROFILE", "HOME"] {
        if let Some(home) = std::env::var_os(env_key) {
            if let Ok(home_canon) = fs::canonicalize(PathBuf::from(home)) {
                if home_canon == canon {
                    return Err("安全红线：禁止直接授权用户主目录，请选择其下的单个专用子目录");
                }
            }
        }
    }
    // Reject OS system directories
    let forbidden_prefixes = [
        "/etc", "/usr", "/bin", "/sbin", "/proc", "/sys", "/dev", "/boot", "/root", "/system",
        "c:/windows", "c:/program files", "c:/program files (x86)", "c:/programdata",
    ];
    for prefix in forbidden_prefixes {
        if normalized == prefix || normalized.starts_with(&format!("{prefix}/")) {
            return Err("安全红线：禁止授权操作系统目录，请选择专用工作目录");
        }
    }
    Ok(canon)
}

/// 10-Layer Path Guardrail for reading or writing a relative path strictly inside an authorized single directory.
pub fn validate_scoped_path(root: &Path, relative: &str, must_exist: bool) -> Result<PathBuf, &'static str> {
    // Layer 1: Non-empty, length limit, no NUL or control characters
    if relative.is_empty()
        || relative.len() > MAX_RELATIVE_PATH_LEN
        || relative.bytes().any(|b| b < 0x20 || b == 0x7f)
    {
        return Err("无效的相对路径");
    }
    // Layer 2: Block absolute paths, UNC prefixes, drive prefixes, and alternate data streams
    if relative.starts_with('/')
        || relative.starts_with('\\')
        || relative.contains(':')
        || relative.starts_with("//")
        || relative.starts_with("\\\\")
    {
        return Err("禁止访问授权目录以外的绝对路径或盘符路径");
    }
    // Layer 4: Block home tilde and shell/env expansions
    if relative.starts_with('~') || relative.contains('%') || relative.contains('$') {
        return Err("禁止在路径中使用环境变量或主目录展开");
    }
    let rel_path = Path::new(relative);
    if rel_path.is_absolute() {
        return Err("禁止访问授权目录以外的绝对路径");
    }
    // Layer 3, 5, 6, 7: Component-by-component validation (no `..`, no reserved names, no system/secret segments)
    let mut clean_rel = PathBuf::new();
    for comp in rel_path.components() {
        match comp {
            Component::Normal(seg) => {
                let s = seg.to_str().ok_or("路径包含非法字符")?;
                if s.ends_with(' ') || s.ends_with('.') {
                    return Err("路径片段末尾不允许包含空格或点号");
                }
                if is_blocked_segment(s) {
                    return Err("敏感文件或系统目录已拦截");
                }
                clean_rel.push(s);
            }
            _ => return Err("禁止路径穿越"),
        }
    }
    if clean_rel.as_os_str().is_empty() {
        return Err("无效的相对路径");
    }

    // Layer 8: Canonicalize & verify whitelist root itself obeys security redlines
    let root_canon = validate_whitelist_root(root)?;
    let joined = root_canon.join(&clean_rel);

    // Layer 9: Canonicalize target (or nearest existing ancestor for writes) to block symlink escape
    if must_exist {
        let candidate = fs::canonicalize(&joined).map_err(|_| "文件不存在")?;
        if !candidate.starts_with(&root_canon) || !candidate.is_file() {
            return Err("禁止越出授权目录读取文件");
        }
        Ok(candidate)
    } else {
        // Walk ancestors up to the nearest existing directory and ensure it stays inside root_canon
        let mut cursor = joined.as_path();
        while !cursor.exists() {
            cursor = cursor.parent().ok_or("无法解析目标父目录")?;
        }
        let existing_canon = fs::canonicalize(cursor).map_err(|_| "无法解析目标目录")?;
        if !existing_canon.starts_with(&root_canon) {
            return Err("禁止通过符号链接越出授权目录写入文件");
        }
        // If final file already exists, check symlink metadata too
        if joined.exists() {
            let meta = fs::symlink_metadata(&joined).map_err(|_| "无法读取目标文件属性")?;
            if meta.file_type().is_symlink() {
                return Err("禁止向符号链接目标写入文件");
            }
            let target_canon = fs::canonicalize(&joined).map_err(|_| "无法解析目标路径")?;
            if !target_canon.starts_with(&root_canon) {
                return Err("禁止越出授权目录写入文件");
            }
        }
        Ok(joined)
    }
}

pub fn collect_local_files(root: &Path, dir: &Path, depth: usize, out: &mut Vec<String>) {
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
        if let Ok(meta) = fs::symlink_metadata(&path) {
            if meta.file_type().is_symlink() {
                continue;
            }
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
