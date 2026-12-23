"""Build a personal Sec Agent distribution from a local CodeAgent runtime. Never push."""
import argparse
import os
from pathlib import Path
import re
import shutil
import subprocess
import sys
import tempfile

if __package__ in (None, ""):
    sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from ca_bridge.login import allowed_hosts
from scripts import offline


def release_tag(repository, version):
    if not re.fullmatch(r"[a-z0-9][a-z0-9.-]*(?::[0-9]{1,5})?(?:/[a-z0-9][a-z0-9._-]*)+", repository):
        raise ValueError("请传入 Harbor 镜像仓库路径，不含协议、标签或页面地址。")
    if not re.fullmatch(r"[0-9]+\.[0-9]+\.[0-9]+(?:-rc\.[0-9]+)?", version):
        raise ValueError("版本示例 1.0.0-rc.1 或 1.0.0")
    return f"{repository}:sec-agent-v{version}"


def build(base, repository, version, login_hosts):
    tag = release_tag(repository, version)
    hosts = sorted(allowed_hosts(login_hosts))
    if not hosts:
        raise ValueError("请填写企业登录链接的 HTTPS 主机名。")
    if base == tag or not re.fullmatch(r"[a-z0-9][a-zA-Z0-9./_:@-]*", base):
        raise ValueError("请指定与发布目标不同的本地基础镜像。")
    meta = subprocess.check_output(
        ["docker", "image", "inspect", "--format", "{{.Os}}/{{.Architecture}} {{.Id}}", base],
        text=True).strip()
    if not meta.startswith("linux/amd64 sha256:"):
        raise ValueError("基础镜像必须是 linux/amd64。")
    # Catch a common packaging mistake. Image provenance and past layers still
    # need review by the publisher, even when the final filesystem is clean.
    subprocess.run(["docker", "run", "--rm", "--pull=never", "--network", "none",
                    "--user", "0:0", "--entrypoint", "python", base, "-c", """
import os, sys
if sys.version_info[:2] != (3, 12) or not os.path.isfile('/home/runner/codeagentcli/codeagent'):
    raise SystemExit('Expected Python 3.12 and CodeAgent CLI')
for path in ('/home/runner/.cac', '/root/.cac'):
    if os.path.lexists(path) and (os.path.islink(path) or os.listdir(path)):
        raise SystemExit('Use a clean base image without login state')
"""], check=True)
    offline.WORK.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(dir=offline.WORK) as tmp:
        package, checksum = offline.pack(login_hosts=",".join(hosts), output_dir=Path(tmp))
        context = Path(tmp) / "context"
        context.mkdir()
        shutil.move(package, context / "bundle.tar.gz")
        revision = offline.version()
        (context / "Dockerfile").write_text(f"""FROM {base}
LABEL org.opencontainers.image.title="Sec Agent" \
      org.opencontainers.image.version="{version}" \
      org.opencontainers.image.revision="{revision}" \
      secagent.package.sha256="{checksum}" \
      secagent.base.id="{meta.split()[1]}"
ADD bundle.tar.gz /opt/
USER 10001:10001
ENTRYPOINT ["python"]
CMD ["--version"]
""", encoding="utf-8", newline="\n")
        subprocess.run(["docker", "build", "--network=none", "--pull=false", "-t", tag, "."],
                       cwd=context, check=True)
    print(f"已在本机构建 {tag}，未推送。请在发布前验证安装与本人登录。")
    return tag


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--base", required=True, help="已经拉取且未登录的本地 CodeAgent 镜像")
    parser.add_argument("--repository", required=True, help="例如 registry.example.org/team/agent-base")
    parser.add_argument("--version", required=True, help="例如 1.0.0-rc.1")
    parser.add_argument("--login-hosts", default=os.getenv("SEC_AGENT_LOGIN_HOSTS", ""),
                        help="逗号分隔的 HTTPS 登录主机名，可带端口，不含 URL 路径")
    try:
        build(**vars(parser.parse_args()))
    except (OSError, ValueError, subprocess.CalledProcessError) as exc:
        parser.exit(1, f"构建失败，{exc}\n")


if __name__ == "__main__":
    main()
