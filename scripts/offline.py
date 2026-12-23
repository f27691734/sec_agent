"""Native Windows build tools for Sec Agent. Uses the standard library and Node/npm."""
from __future__ import annotations

import argparse
import hashlib
import io
import json
import os
import platform
import re
import shlex
import shutil
import subprocess
import sys
import tarfile
import tempfile
import zipfile
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
WORK = ROOT / "work"
OFFLINE = ROOT / "deploy/offline"
DEPLOY = ROOT / "deploy/codeagent"
CONFIG = ROOT / "deploy.local.json"
BUNDLE = "sec-agent-codeagent"
BACKEND = ("__init__", "archive", "contracts", "dashboard", "main", "sixphase", "threat",
           "codeagent", "policy", "review", "skill", "activity", "login")


def sha256(path: Path):
    with path.open("rb") as stream:
        return hashlib.file_digest(stream, "sha256").hexdigest()


def dependencies(prefix=""):
    hashes = json.loads((OFFLINE / "sha256.json").read_bytes())
    hashes = {name: digest for name, digest in hashes.items() if name.startswith(prefix)}
    for name, digest in hashes.items():
        path = OFFLINE / name
        if not path.is_file() or sha256(path) != digest:
            raise ValueError(f"依赖缺失或校验失败，请从 Git 恢复 deploy/offline/{name}")
    return hashes


def build_frontend(stage: Path, hashes: dict):
    node = shutil.which("node")
    npm = shutil.which("npm.cmd" if os.name == "nt" else "npm")
    if not node or not npm:
        raise ValueError("请安装 Node.js 22.12+（含 npm），重新打开终端。")
    node_version = subprocess.check_output([node, "-p", "process.versions.node"], text=True)
    if tuple(map(int, node_version.strip().split(".")[:2])) < (22, 12):
        raise ValueError("请使用 Node.js 22.12 或更高版本。")
    if subprocess.check_output([node, "-p", "process.arch"], text=True).strip() != "x64":
        raise ValueError("离线前端依赖需要 x64 版本 Node.js。")
    source = ROOT / "frontend"
    web = stage / "web"
    web.mkdir()
    for name in ("index.html", "package.json", "vite.config.js"):
        shutil.copyfile(source / name, web / name)
    shutil.copytree(source / "src", web / "src")
    # Rewrite only the disposable lockfile. npm verifies the original lock's SRI.
    lock = json.loads((source / "package-lock.json").read_bytes())
    os_name = "win32" if os.name == "nt" else "linux"
    for key, dep in lock["packages"].items():
        if not key:
            continue
        filename = "npm/" + dep["resolved"].rsplit("/", 1)[-1]
        if filename in hashes:
            dep["resolved"] = "file:" + os.path.relpath(OFFLINE / filename, web).replace("\\", "/")
        elif (os_name in dep.get("os", [os_name]) and "x64" in dep.get("cpu", ["x64"])
              and "musl" not in key):
            raise ValueError(f"离线依赖未包含 {key}，请同步前端锁文件和依赖包。")
    (web / "package-lock.json").write_text(json.dumps(lock), encoding="utf-8")
    env = dict(os.environ, VITE_CODEAGENT_BUNDLE="", npm_config_offline="true", npm_config_update_notifier="false")
    print("正在离线构建前端…", flush=True)
    subprocess.run([npm, "ci", "--offline", "--ignore-scripts", "--no-audit", "--no-fund",
                    "--include=dev", "--include=optional", "--cache", "../npm-cache"],
                   cwd=web, env=env, check=True)
    subprocess.run([node, "node_modules/vite/bin/vite.js", "build"], cwd=web, env=env, check=True)
    if not (web / "dist/index.html").is_file():
        raise ValueError("未生成前端入口。")
    return web / "dist"


def unpack_wheels(target: Path, hashes: dict, windows: bool):
    # These locked wheels have only flat purelib/platlib contents; no installation
    # hooks, .data mappings, OS-specific pip launchers or absolute host paths.
    native = "cp313-cp313-win_amd64" if windows else "cp312-cp312-manylinux"
    selected = [name for name in hashes if name.endswith(".whl") and
                (native in name or name.endswith("-none-any.whl") and
                 (windows or not name.startswith("wheels/colorama-")))]
    if sum(native in name for name in selected) != 1:
        raise ValueError(f"缺少唯一匹配的原生依赖 {native}")
    for name in selected:
        with zipfile.ZipFile(OFFLINE / name) as wheel:
            for member in wheel.namelist():
                if ".data/" in member or ".." in member.split("/") or "\\" in member or ":" in member or member.startswith("/"):
                    raise ValueError(f"无法直接展开 {name}")
            wheel.extractall(target)


def assemble(stage: Path, windows: bool):
    hashes = dependencies()
    dist = build_frontend(stage, hashes)
    bundle = stage / BUNDLE
    app = bundle / "app"
    (app / "backend").mkdir(parents=True)
    for name in BACKEND:
        shutil.copyfile(ROOT / f"backend/{name}.py", app / f"backend/{name}.py")
    for relative in ("deploy/offline/planner.zip", "scripts/skill.lock", "knowledge/controls.json"):
        (app / relative).parent.mkdir(parents=True, exist_ok=True)
        shutil.copyfile(ROOT / relative, app / relative)
    shutil.copytree(dist, app / "frontend/dist")
    unpack_wheels(app / "deps", hashes, windows)
    return bundle


def version():
    if (ROOT / ".git").exists() and shutil.which("git"):
        result = subprocess.run(["git", "describe", "--always", "--dirty", "--exclude=*"],
                                cwd=ROOT, capture_output=True, text=True)
        if result.returncode == 0 and re.fullmatch(r"[0-9a-f]+(-dirty)?", result.stdout.strip()):
            return result.stdout.strip()
    return "local"


def linux_permissions(info):
    info.uid = info.gid = info.mtime = 0
    info.uname = info.gname = ""
    info.mode = 0o755 if info.isdir() or info.name.endswith("/run.sh") else 0o644
    return info


def frontend_archive():
    """Build only the static site. No server code, wheels or local settings."""
    stream = io.BytesIO()
    with tempfile.TemporaryDirectory(dir=WORK) as temp:
        dist = build_frontend(Path(temp), dependencies("npm/"))
        with tarfile.open(fileobj=stream, mode="w:gz") as tar:
            for path in sorted(dist.rglob("*")):
                if path.is_dir():
                    continue
                name = path.relative_to(dist).as_posix()
                if path.is_symlink() or not re.fullmatch(r"index\.html|assets/[A-Za-z0-9_-][A-Za-z0-9._-]*", name):
                    raise ValueError(f"不支持的前端构建文件：{name}")
                tar.add(path, arcname=name, recursive=False, filter=linux_permissions)
    return stream.getvalue()


def pack(*, login_hosts="", output_dir=None):
    revision = version()
    WORK.mkdir(parents=True, exist_ok=True)
    releases = output_dir or WORK / "releases"
    releases.mkdir(parents=True, exist_ok=True)
    output = releases / f"{BUNDLE}-{revision}.tar.gz"
    with tempfile.TemporaryDirectory(dir=WORK) as temp:
        bundle = assemble(Path(temp), windows=False)
        (bundle / "cli/ca_bridge").mkdir(parents=True)
        for name in ("__init__.py", "cli.py", "server.py", "telemetry.py", "login.py"):
            shutil.copyfile(ROOT / "ca_bridge" / name, bundle / "cli/ca_bridge" / name)
        for name, relative in (("run.sh", "run.sh"), ("README.md", "README.md"), ("launcher.py", "app/launcher.py")):
            (bundle / relative).write_bytes((DEPLOY / name).read_bytes().replace(b"\r\n", b"\n"))
        (bundle / "revision.txt").write_bytes((revision + "\n").encode())
        if login_hosts:
            (bundle / "login-hosts.txt").write_bytes((login_hosts + "\n").encode("ascii"))
        lines = [f"{sha256(p)}  ./{p.relative_to(bundle).as_posix()}\n"
                 for p in sorted(bundle.rglob("*")) if p.is_file()]
        (bundle / "SHA256SUMS").write_bytes("".join(lines).encode())
        archive = Path(temp) / output.name
        with tarfile.open(archive, "w:gz", compresslevel=6) as tar:
            tar.add(bundle, arcname=BUNDLE, filter=linux_permissions)
        archive.replace(output)
    checksum = sha256(output)
    output.with_suffix(".gz.sha256").write_bytes(f"{checksum}  {output.name}\n".encode())
    print(f"离线包 {output}\nSHA-256 {checksum}", flush=True)
    return output, checksum


def local(port):
    if not 1 <= port <= 65535:
        raise ValueError("端口应为 1 到 65535 的整数。")
    win = os.name == "nt"
    required = (3, 13) if win else (3, 12)
    if (sys.version_info[:2] != required or platform.machine().lower() not in {"amd64", "x86_64"}
            or sys.maxsize <= 2**32 or "t" in getattr(sys, "abiflags", "")):
        raise ValueError("本机启动支持 Windows x64 标准版 Python 3.13 或 Linux x64 Python 3.12。")
    with tempfile.TemporaryDirectory(dir=WORK) as temp:
        app = assemble(Path(temp), windows=win) / "app"
        env = dict(os.environ, PYTHONPATH=str(app / "deps"), PYTHONUTF8="1")
        env["AUDIT_DATA_DIR"] = str(Path(os.getenv("AUDIT_DATA_DIR", ROOT / ".audit-data")).resolve())
        print(f"本机地址 http://127.0.0.1:{port}，按 Ctrl+C 退出。", flush=True)
        server = subprocess.Popen([sys.executable, "-B", "-S", "-m", "uvicorn", "backend.main:app",
                                   "--host", "127.0.0.1", "--port", str(port)], cwd=app, env=env)
        try:
            if server.wait():
                raise ValueError("服务启动失败，请检查端口占用及上方日志。")
        except KeyboardInterrupt:
            # Ctrl+C is delivered to both processes. Let uvicorn finish before cleanup.
            try:
                server.wait(timeout=10)
            except subprocess.TimeoutExpired:
                server.terminate()
                server.wait()


def settings():
    defaults = json.loads((ROOT / "deploy.example.json").read_bytes())
    if CONFIG.exists():
        custom = json.loads(CONFIG.read_text(encoding="utf-8-sig"))
        if not isinstance(custom, dict) or custom.keys() - defaults.keys():
            raise ValueError("请按 deploy.example.json 填写配置，密码由 SSH 交互输入。")
        config = {**defaults, **custom}
    else:
        config = defaults.copy()
        config["host"] = input("服务器 IP 或主机名：").strip()
        config["user"] = input("SSH 用户 [root]：").strip() or defaults["user"]
        config["remote_dir"] = input("服务器部署父目录 [/srv/sec-agent]：").strip() or defaults["remote_dir"]
    for key, pattern in {
        "host": r"[A-Za-z0-9][A-Za-z0-9._-]*",
        "user": r"[A-Za-z_][A-Za-z0-9._-]*",
        "remote_dir": r"/[A-Za-z0-9._/-]+",
        "image": r"[A-Za-z0-9][A-Za-z0-9_./:@-]*",
        "instance": r"[a-z][a-z0-9-]{1,38}",
        "bind": r"127\.0\.0\.1|0\.0\.0\.0",
        "codeagent": r"auto|on|off",
        "login_dir": r"(?:/[A-Za-z0-9._/-]+)?",
    }.items():
        if not isinstance(config[key], str) or not re.fullmatch(pattern, config[key]):
            raise ValueError(f"deploy.local.json 配置项 {key} 无效。")
    for key in ("remote_dir", "login_dir"):
        if any(p in {"", ".", ".."} for p in config[key].split("/")[1:]):
            raise ValueError(f"{key} 必须为绝对目录，不含 .. 且结尾不带 /。")
    for key in ("ssh_port", "web_port"):
        if type(config[key]) is not int or not 1 <= config[key] <= 65535:
            raise ValueError(f"deploy.local.json 配置项 {key} 应为 1 到 65535 的整数。")
    if not CONFIG.exists():
        CONFIG.write_text(json.dumps(config, indent=2) + "\n", encoding="utf-8")
        print(f"连接设置已保存到 {CONFIG}，未保存密码。")
    return config


def push(upload_only: bool, frontend_only: bool = False):
    ssh = shutil.which("ssh.exe" if os.name == "nt" else "ssh")
    if not ssh:
        raise ValueError("请在 Windows 的“可选功能”中安装 OpenSSH 客户端。")
    config = settings()
    target = config["user"] + "@" + config["host"]
    if frontend_only:
        remote = (DEPLOY / "receive-frontend.sh").read_text(encoding="utf-8")
        payload = frontend_archive()
        params = [config["instance"], hashlib.sha256(payload).hexdigest()]
        print(f"仅更新前端静态文件（{len(payload):,} 字节），保留运行中的容器。", flush=True)
    else:
        if not upload_only and config["bind"] == "0.0.0.0":
            print("注意：服务没有内置登录，请确认防火墙仅允许可信内网访问。")
        archive, checksum = pack()
        payload = archive.read_bytes()
        remote = (DEPLOY / "receive.sh").read_text(encoding="utf-8")
        action = "upload" if upload_only else "deploy"
        params = [archive.name, checksum, action, config["image"], config["instance"], str(config["web_port"]),
                  config["bind"], config["codeagent"], config["login_dir"]]
    command = shlex.join(["bash", "-c", remote, "sec-agent", config["remote_dir"], *params])
    print(f"正在通过 SSH 发送到 {target}，如有提示请在终端输入密码。", flush=True)
    # One SSH connection. Only bundle bytes travel on stdin. OpenSSH handles
    # host key verification, keys, and interactive passwords on the console.
    subprocess.run([ssh, "-T", "-o", "ConnectTimeout=15", "-o", "ServerAliveInterval=20",
                    "-p", str(config["ssh_port"]), target, command], input=payload, check=True)
    if frontend_only:
        print("前端已更新并通过校验，请在原页面按 Ctrl+F5 刷新。")
        return
    if not upload_only:
        port = config["web_port"]
        if config["bind"] == "127.0.0.1":
            print(f"本地访问请另开终端运行 ssh -p {config['ssh_port']} -N -L {port}:127.0.0.1:{port} {target}")
            print(f"http://127.0.0.1:{port}")
        else:
            print(f"http://{config['host']}:{port}")


def main():
    parser = argparse.ArgumentParser(description="Sec Agent 离线构建和部署")
    actions = parser.add_subparsers(dest="action", required=True)
    actions.add_parser("pack", help="生成 Linux amd64 离线包")
    actions.add_parser("local", help="启动本机服务").add_argument("--port", type=int, default=8765)
    options = actions.add_parser("push", help="打包并通过 SSH 部署").add_mutually_exclusive_group()
    options.add_argument("--upload-only", action="store_true")
    options.add_argument("--frontend-only", action="store_true", help="仅更新运行中的 Web 前端，不重启容器")
    args = parser.parse_args()
    WORK.mkdir(exist_ok=True)
    if args.action == "pack":
        pack()
    elif args.action == "local":
        local(args.port)
    else:
        push(args.upload_only, args.frontend_only)


if __name__ == "__main__":
    try:
        main()
    except (OSError, ValueError, zipfile.BadZipFile, subprocess.CalledProcessError) as exc:
        # Do not echo a full remote command or environment on failure.
        message = f"子进程退出码 {exc.returncode}，请检查上方日志。" if isinstance(exc, subprocess.CalledProcessError) else str(exc)
        sys.exit(f"失败：{message}")
