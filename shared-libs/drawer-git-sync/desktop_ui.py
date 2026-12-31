"""Native desktop controls for the existing Drawer Git sync command."""
import argparse
from datetime import datetime
import json
import os
from pathlib import Path
from queue import Empty, SimpleQueue
import re
import subprocess
import sys
from tempfile import NamedTemporaryFile
from threading import Thread
from urllib.parse import urlsplit
from uuid import UUID


def local_path(path):
    path = Path(path)
    if not path.is_absolute() or path.anchor.startswith("\\\\") or ".." in path.parts:
        raise ValueError("请选择本机的专用同步目录。")
    for item in (path, *path.parents):
        if item.is_symlink() or item.is_junction():
            raise ValueError("同步路径不能包含目录联接或符号链接。")
    return path


def binding_for(origin, drawer, directory, branch):
    addr = urlsplit(origin)
    if addr.username or addr.password or addr.query or addr.fragment or addr.path not in ("", "/") or not (
        addr.scheme == "https" and addr.hostname or addr.scheme == "http"
        and addr.hostname in ("localhost", "127.0.0.1", "::1")
    ):
        raise ValueError("工作台地址必须是 HTTPS 根地址，或本机开发地址。")
    drawer = str(UUID(drawer))
    if not re.fullmatch(r"(?:main|submissions/[A-Za-z0-9_-]{1,64})", branch):
        raise ValueError("请输入 main 或 submissions/设备名。")
    folder = local_path(directory)
    if not folder.is_dir():
        raise ValueError("所选目录不存在。")
    return {"url": origin.rstrip("/"), "drawer": drawer, "directory": str(folder), "branch": branch}


def metadata(binding):
    folder = local_path(binding["directory"])
    marker = local_path(folder / ".git" / "drawer.json")
    if not marker.exists():
        if not folder.is_dir() or any(folder.iterdir()):
            raise ValueError("首次绑定必须选择一个空目录。")
        return None
    if not marker.is_file() or marker.stat().st_nlink != 1:
        raise ValueError("同步状态文件不安全。")
    state = json.loads(marker.read_text("utf-8"))
    if not isinstance(state, dict) or not isinstance(state.get("conflicts"), dict):
        raise ValueError("目录同步状态损坏，请重新选择目录。")
    if any(state.get(k) != binding[k] for k in ("url", "drawer", "branch")) or state.get("remote"):
        raise ValueError("目录绑定与当前抽屉、工作台或分支不符，或连接了外部仓库。")
    return state


def save_binding(path, binding):
    metadata(binding)
    path = local_path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    with NamedTemporaryFile(mode="w", encoding="utf-8", dir=path.parent, delete=False) as temporary:
        json.dump(binding, temporary, ensure_ascii=False)
    try:
        os.replace(temporary.name, path)
    finally:
        Path(temporary.name).unlink(missing_ok=True)


def command(binding, choice=None):
    state = metadata(binding)
    args = [sys.executable, "-I", "-B", str(Path(__file__).with_name("sync.py")), "--root", binding["directory"]]
    if choice:
        name, action = choice
        if not state or name not in state.get("conflicts", {}) or action not in {"local", "remote", "merge"}:
            raise ValueError("请选择当前目录中的有效冲突方案。")
        if name.startswith(("-", ".")) or re.search(r'[<>:"/\\|?*\x00-\x1f]', name):
            raise ValueError("冲突文件名不合法。")
        return args + ["resolve", name, action]
    return args + ["sync"] if state else args + [
        "init", binding["url"], binding["drawer"], "--branch", binding["branch"]
    ]


def synchronize(binding, credential, choice=None):
    if not credential or not credential.isascii() or len(credential) > 4096 or not credential.isprintable():
        raise ValueError("请输入 Web 授权台签发的同步专用凭证。")
    args = command(binding, choice)
    env = {k: os.environ[k] for k in ("PATH", "SYSTEMROOT", "WINDIR", "TEMP", "TMP", "HOME", "USERPROFILE",
                                      "APPDATA", "LOCALAPPDATA", "PATHEXT", "COMSPEC") if k in os.environ}
    env["DRAWER_TOKEN"] = credential
    env["PYTHONIOENCODING"] = "utf-8"
    actions = [args] if args[6] != "init" else [args, args[:6] + ["sync"]]
    for arguments in actions:
        result = subprocess.run(arguments, cwd=Path(__file__).parent, env=env, shell=False, stdout=subprocess.DEVNULL,
                                stderr=subprocess.DEVNULL, timeout=300,
                                creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
        if result.returncode:
            message = {
                10: "同步凭证无效或已过期，请在授权台重新获取。",
                11: "同步权限不足，请检查抽屉成员资格和凭证的授权范围。",
                12: "无法更新文件版本。编辑员只能修改自己上传的文件，请核对成员角色和上传授权。",
                13: "同步时云端内容发生变化，请重新同步并核对版本。",
            }.get(result.returncode)
            if message:
                raise ValueError(message)
            if (metadata(binding) or {}).get("conflicts"):
                raise ValueError("检测到冲突，请选择处理方式。")
            raise ValueError("同步失败。请检查授权、连接和待审核文件后重试。")


def parse_setup(text, origin):
    if not text.startswith("drawer-sync:") or len(text) > 4096:
        raise ValueError("请先在工作台的「本地同步」页面复制同步配置。")
    data = json.loads(text.removeprefix("drawer-sync:"))
    if (not isinstance(data, dict) or set(data) != {"url", "drawer", "name", "branch"}
            or not all(isinstance(value, str) for value in data.values())
            or not data["name"].strip() or not data["name"].isprintable()
            or not re.fullmatch(r"main|submissions/[A-Za-z0-9_-]{1,64}", data["branch"])):
        raise ValueError("同步配置无效。")
    if data["url"] != origin.rstrip("/"):
        raise ValueError("配置来自其他工作台。")
    data["drawer"] = str(UUID(data["drawer"]))
    return data


def main():
    from tkinter import BooleanVar, StringVar, Tk, TclError, filedialog, messagebox, ttk
    parser = argparse.ArgumentParser()
    parser.add_argument("--origin", required=True)
    parser.add_argument("--preferences", type=Path, required=True)
    options = parser.parse_args()
    settings = options.preferences / "drawer-sync.json"
    window = Tk()
    window.title("知识抽屉 · 本地同步")
    window.configure(bg="#f1f5fb")
    style = ttk.Style(window)
    style.theme_use("clam")
    ink, blue, muted = "#182c4d", "#265bd7", "#536782"
    style.configure(".", background="white", foreground=ink, font=("Microsoft YaHei UI", 10))
    style.configure("TLabel", foreground=ink)
    style.configure("Note.TLabel", foreground=muted, font=("Microsoft YaHei UI", 9))
    style.configure("Title.TLabel", font=("Microsoft YaHei UI", 19, "bold"))
    style.configure("Step.TLabel", font=("Microsoft YaHei UI", 11, "bold"))
    style.configure("Number.TLabel", foreground=blue, background="#eaf1ff", padding=(8, 4))
    style.configure("TButton", padding=(14, 8), borderwidth=1, bordercolor="#cedbf1",
                    lightcolor="white", darkcolor="white", foreground=blue)
    style.map("TButton", background=[("active", "#edf4ff")])
    style.configure("Go.TButton", background=blue, bordercolor=blue, lightcolor=blue,
                    darkcolor=blue, foreground="white", padding=(24, 10))
    style.map("Go.TButton", background=[("active", "#1843b2")])
    style.configure("TEntry", padding=8, bordercolor="#cbd7ec", lightcolor="white", darkcolor="white")
    style.map("TCheckbutton", background=[("active", "white")])
    panel = ttk.Frame(window, padding=(30, 22))
    panel.pack(fill="both", expand=True, padx=16, pady=16)
    panel.columnconfigure(1, weight=1)
    drawer, branch, credential = StringVar(), StringVar(value="main"), StringVar()
    name = StringVar(value="在工作台选择抽屉，复制同步配置后粘贴到这里。")
    directory = StringVar(value="首次使用请选择一个空文件夹。")
    status = StringVar(value="尚未连接")
    automatic = BooleanVar()
    active = None
    busy = False
    result = SimpleQueue()
    ttk.Label(panel, text="本地同步", style="Title.TLabel").grid(row=0, column=0, columnspan=2, sticky="w")
    ttk.Label(panel, text="知识抽屉", style="Number.TLabel").grid(row=0, column=2, sticky="e")
    ttk.Label(panel, text="将云端的文件同步到这台电脑，方便在本地编辑。", style="Note.TLabel").grid(
        row=1, column=0, columnspan=3, sticky="w", pady=(4, 14))

    def step(number, title, detail, action=None, callback=None):
        row = number * 3
        ttk.Separator(panel).grid(row=row-1, column=0, columnspan=3, sticky="ew")
        ttk.Label(panel, text=str(number), style="Number.TLabel").grid(row=row, column=0, sticky="w", padx=(0, 12), pady=(14, 4))
        ttk.Label(panel, text=title, style="Step.TLabel").grid(row=row, column=1, sticky="w", pady=(14, 4))
        ttk.Label(panel, textvariable=detail, style="Note.TLabel", wraplength=360).grid(
            row=row+1, column=1, columnspan=1 if action else 2, sticky="w", pady=(0, 14))
        if action:
            ttk.Button(panel, text=action, command=callback).grid(row=row, rowspan=2, column=2, sticky="e", padx=(16, 0))

    def paste_setup():
        nonlocal active
        if busy:
            return
        try:
            setup = parse_setup(window.clipboard_get(), options.origin)
        except (TclError, ValueError, RecursionError):
            status.set("请从当前工作台重新复制同步配置。")
            return
        active = None
        drawer.set(setup["drawer"])
        branch.set(setup["branch"])
        name.set(setup["name"])
        directory.set("请选择一个专用文件夹。")
        status.set("已选择抽屉，请选择文件夹。")
        show_conflicts()

    step(1, "选择知识抽屉", name, "粘贴配置", paste_setup)
    step(2, "选择本地文件夹", directory, "选择文件夹", lambda: choose())
    hint = StringVar(value="输入授权台签发的同步凭证。凭证只在本次窗口中使用。")
    step(3, "确认同步授权", hint)
    ttk.Entry(panel, textvariable=credential, show="•").grid(row=11, column=1, columnspan=2, sticky="ew")
    ttk.Checkbutton(panel, text="窗口打开时，每 30 秒自动同步", variable=automatic).grid(
        row=12, column=1, columnspan=2, sticky="w", pady=12)
    conflicts = ttk.Frame(panel)
    conflicts.grid(row=13, column=0, columnspan=3, sticky="ew")
    ttk.Label(panel, textvariable=status, foreground=blue, wraplength=390).grid(
        row=14, column=0, columnspan=2, sticky="w", pady=8)
    ttk.Button(panel, text="立即同步", style="Go.TButton", command=lambda: start()).grid(row=14, column=2, sticky="e")
    ttk.Label(panel, text="撤销授权后，这台电脑上已下载的文件仍会保留。", style="Note.TLabel").grid(
        row=15, column=0, columnspan=3, sticky="w", pady=(12, 0))
    history = ttk.Treeview(panel, columns=("result",), show="headings", height=2)
    history.heading("result", text="最近同步记录")
    window.minsize(640, 480)

    def show_conflicts():
        for widget in conflicts.winfo_children():
            widget.destroy()
        if not active:
            return
        state = metadata(active)
        for filename in (state or {}).get("conflicts", {}):
            line = ttk.Frame(conflicts)
            line.pack(fill="x", pady=2)
            ttk.Label(line, text=filename, wraplength=270).pack(side="left")
            for label, choice in (("保留本地", "local"), ("采用云端", "remote"), ("人工合并", "merge")):
                ttk.Button(line, text=label, command=lambda n=filename, a=choice: resolve(n, a)).pack(side="right", padx=2)

    def choose():
        nonlocal active
        if busy:
            return
        if not drawer.get():
            status.set("请先粘贴工作台的同步配置。")
            return
        folder = filedialog.askdirectory(title="选择专用同步目录", mustexist=True)
        if not folder:
            return
        try:
            new = binding_for(options.origin, drawer.get().strip(), folder, branch.get().strip())
            new["name"] = name.get()
            if not messagebox.askyesno("确认同步位置", f"工作台  {options.origin}\n抽屉  {name.get()}\n编号  {drawer.get()}\n文件夹  {folder}\n\n允许同步工具读写这个文件夹？"):
                return
            save_binding(settings, new)
            automatic.set(False)
            credential.set("")
            active = new
            directory.set(str(folder))
            status.set("目录已绑定，请输入同步专用凭证。")
            show_conflicts()
        except (ValueError, OSError, TypeError) as error:
            status.set(str(error))

    def start(choice=None):
        nonlocal busy
        if busy:
            return
        if not active or active["drawer"] != drawer.get().strip() or active["branch"] != branch.get().strip():
            status.set("请先粘贴同步配置，再选择本地文件夹。")
            automatic.set(False)
            return
        secret = credential.get().strip()
        if not secret:
            status.set("请先输入授权台签发的同步凭证。")
            automatic.set(False)
            return
        snapshot = active.copy()
        busy = True
        status.set("同步中…")

        def worker():
            try:
                synchronize(snapshot, secret, choice)
            except (ValueError, OSError, subprocess.SubprocessError) as error:
                result.put((False, str(error)))
            else:
                result.put((True, "同步完成。"))

        Thread(target=worker, daemon=True).start()

    def resolve(name, action):
        if action == "merge" and not messagebox.askyesno("确认合并", "请先将手动合并的内容保存回原文件。是否已保存？"):
            return
        start((name, action))

    def collect():
        nonlocal busy
        try:
            ok, info = result.get_nowait()
        except Empty:
            pass
        else:
            busy = False
            status.set(info)
            history.grid(row=16, column=0, columnspan=3, sticky="ew", pady=(10, 0))
            history.insert("", 0, values=(datetime.now().strftime("%H:%M:%S") + "  " + info,))
            for entry in history.get_children()[20:]:
                history.delete(entry)
            if not ok:
                automatic.set(False)
            if not automatic.get():
                credential.set("")
            try:
                show_conflicts()
            except (ValueError, OSError) as error:
                status.set(str(error))
        window.after(250, collect)

    def tick():
        if automatic.get():
            start()
        window.after(30_000, tick)

    def changed(*_):
        credential.set("")
        automatic.set(False)

    drawer.trace_add("write", changed)
    branch.trace_add("write", changed)
    try:
        if local_path(settings).is_file():
            saved = json.loads(settings.read_text("utf-8"))
            if saved["url"] == options.origin.rstrip("/"):
                active = binding_for(options.origin, saved["drawer"], saved["directory"], saved["branch"])
                metadata(active)
                name.set(saved.get("name") or active["drawer"])
                drawer.set(active["drawer"])
                branch.set(active["branch"])
                directory.set(active["directory"])
                status.set("已载入本机目录绑定。")
                show_conflicts()
    except (ValueError, KeyError, TypeError, OSError):
        active = None
        status.set("上次目录绑定不可用，请重新选择。")
    window.after(250, collect)
    window.after(30_000, tick)
    window.protocol("WM_DELETE_WINDOW", lambda: status.set("同步执行中，结束后可关闭窗口。") if busy else window.destroy())
    window.mainloop()


if __name__ == "__main__":
    main()
