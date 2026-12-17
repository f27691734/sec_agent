# 企业规范来源

以下文件逐字节取自 [f27691734/sn0w1e_skill 的固定版本](https://github.com/f27691734/sn0w1e_skill/tree/16b7c530eba29db290328b6752ad70491d7d84bd)。

- LICENSE
- skills/security-audit/SECURITY-STANDARDS.md
- skills/security-audit/standards-coverage.cjs

服务端校验规范和脚本的 SHA-256。该脚本需要的 safe-open、safe-git 和 target-files 与本项目固定的 Cloudflare 副本一致。scripts/standards.cjs 直接使用其覆盖校验器导出的路径和 JSON 检查函数。升级时需同步检查这些依赖、规范编号、摘要和集成测试。
