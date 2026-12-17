@echo off
setlocal DisableDelayedExpansion
cd /d "%~dp0" || exit /b 1
rem Type the password after = without quotes. Leave blank for normal SSH login.
goto :run
SSH_PASSWORD=
:run
python -X utf8 -c "from pathlib import Path; header, body = Path('push.bat').read_bytes().replace(b'\r\n',b'\n').split(b'\n# PYTHON\n',1); exec(body)" %*
set "rc=%errorlevel%"
if not defined SEC_AGENT_NO_PAUSE pause
exit /b %rc%

# PYTHON
import os
import shutil
import subprocess
import sys
import tempfile

def git_ssh():
    git = shutil.which("git.exe")
    candidates = []
    if git:
        candidates.append(Path(git).resolve().parent.parent / "usr/bin/ssh.exe")
    for folder in ("ProgramFiles", "LOCALAPPDATA"):
        if folder in os.environ:
            base = Path(os.environ[folder])
            if folder == "LOCALAPPDATA":
                base = base / "Programs"
            candidates.append(base / "Git/usr/bin/ssh.exe")
    for exe in candidates:
        if exe.is_file():
            return exe
    sys.exit("Saved passwords require Git for Windows. Install it or clear SSH_PASSWORD in push.bat.")

def push():
    command = [sys.executable, "-X", "utf8", "scripts/offline.py", "push", *sys.argv[1:]]
    fields = [line for line in header.splitlines() if line.startswith(b"SSH_PASSWORD=")]
    if len(fields) != 1:
        sys.exit("Expected one SSH_PASSWORD= line in push.bat.")
    if fields[0] == b"SSH_PASSWORD=":
        print("[push.bat] SSH_PASSWORD is empty. Using interactive SSH or your key.", flush=True)
        return subprocess.call(command)
    ssh = git_ssh()
    print("[push.bat] Saved password enabled (Git for Windows).", flush=True)
    with tempfile.TemporaryDirectory() as tmp:
        helper = Path(tmp) / "askpass.sh"
        # Read only the literal line. Never interpolate the secret into shell code.
        helper.write_bytes(br"""#!/bin/sh
case "$1" in
  *"password:"|*"password: "|"Password:"|"Password: ")
    sed -n 's/^SSH_PASSWORD=//p' "$SEC_AGENT_PUSH_FILE" | tr -d '\r' ;;
  *) echo "Check the server fingerprint with Git SSH before using a saved password." >&2; exit 1 ;;
esac
""")
        helper.chmod(0o700)
        env = dict(os.environ, PATH=str(ssh.parent) + os.pathsep + os.environ["PATH"],
                   SSH_ASKPASS=helper.as_posix(), SSH_ASKPASS_REQUIRE="force", DISPLAY=":0",
                   SEC_AGENT_PUSH_FILE=Path("push.bat").resolve().as_posix())
        return subprocess.call(command, env=env)

sys.exit(push())
