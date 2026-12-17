# 离线依赖

本目录存放构建和运行所需的上游发布包。依赖包保留原始文件和各自的许可证。请使用 Git 完整检出，或解压完整的源代码 ZIP。

- `npm/` 包含 [frontend/package-lock.json](../../frontend/package-lock.json) 锁定的通用依赖、Windows x64 和 Linux x64 glibc 的 esbuild、Rollup 平台包。源地址和完整性摘要见锁文件。临时构建只替换包地址，保留原有 integrity，由 npm 在离线安装时校验。不会执行依赖安装脚本。
- `wheels/` 包含 [backend/requirements.txt](../../backend/requirements.txt) 及其运行依赖。各版本以 wheel 文件名为准。Windows 本机启动使用 cp313-win_amd64 和 colorama。Linux 离线包使用 cp312-manylinux x86_64。原始文件的 SHA-256 已与 PyPI 相应版本的发布记录核对。
- `planner.zip` 来自 [cloudflare/security-audit-skill 的固定提交](https://github.com/cloudflare/security-audit-skill/tree/512c2791ffe1cbef03f9bef93b028b100f1c9e4d)，包含原始 `LICENSE` 和 `skills/security-audit` 目录。服务按 `scripts/skill.lock` 校验文件树，仅使用 `unit-review/plan-units.cjs` 做文件规划。离线部署无需下载 Git 仓库。
- `sha256.json` 记录全部 tgz、wheel 和规划器压缩包 的 SHA-256。构建及启动前逐一校验。脚本只展开清单中的 wheel，所选 wheel 没有需要重定位的 .data 目录，无需跨平台运行 pip。

更新前端锁文件时，请同步从锁文件中的 npm URL 获取对应包并核对 integrity。更新 Python 时需同时核对两个目标平台的原生 wheel 和间接依赖。核对上游摘要后再更新清单，并复测本机启动、离线打包及容器检查。

本目录不含 Python、Node.js、npm、OpenSSH、Docker、服务器基础镜像和可选开发测试工具。使用说明见 [Windows 操作说明](../WINDOWS.md)。
