package main

import (
	"context"
	_ "embed"
	"encoding/json"
	"errors"
	"io"
	"net/http"
	"regexp"
	"time"
)

//go:embed uninstall.sh
var uninstallScript string

var removalID = regexp.MustCompile("^[a-f0-9]{64}$")

type removal struct {
	token, identity string
	expires         time.Time
}

func removeRemote(ctx context.Context, r remote, s settings, expected string, purge bool) (string, error) {
	if err := s.validate(); err != nil {
		return "", err
	}
	mode := "action=preview\npurge=no\n"
	if expected != "" {
		if !removalID.MatchString(expected) {
			return "", errors.New("卸载确认信息无效，请重新连接。")
		}
		mode = "action=remove\nexpected=" + expected + "\npurge=no\n"
		if purge {
			mode += "purge=yes\n"
		}
	}
	out, err := r.run(ctx, vars(s)+mode+uninstallScript, nil)
	if err == nil && ((expected == "" && removalID.MatchString(out)) || (expected != "" && out == "ok")) {
		return out, nil
	}
	msg := map[string]string{
		"absent":    "未找到安装目录，请检查服务器和工作目录。",
		"directory": "安装目录无法验证，或没有写入权限。请检查工作目录和安装标记。",
		"extra":     "安装目录中还有其他文件，请先备份并移出，再重试。",
		"docker":    "无法访问 Docker，请检查服务和账号权限。",
		"conflict":  "容器挂载、镜像或资源标签与当前安装不符，已停止卸载。",
		"shared":    "数据卷或网络正在被其他容器使用，已停止卸载。",
		"detached":  "无法确认已分离的数据卷归属。请保留数据，或先恢复原实例再卸载。",
		"changed":   "确认后服务器资源发生变化，请重新连接并核对。",
		"access":    "无法安全清理 HTTPS 文件，请核对访问目录、权限和原发行镜像。",
		"partial":   "卸载未完成，请检查服务器上的剩余资源后重试。",
	}[out]
	if msg == "" {
		msg = "无法确认卸载状态，请检查 SSH 连接、Docker 权限和安装目录。"
	}
	return "", errors.New(msg)
}

// Bind the confirmation to one verified SSH connection and its read-only
// inventory. No path, resource name or SSH credential is taken on confirm.
func (d *desktop) prepareRemoval(ctx context.Context, w http.ResponseWriter) {
	d.removal = removal{}
	id, err := removeRemote(ctx, d.ssh, d.config, "", false)
	if err != nil {
		if !d.finished && !d.canInstall {
			d.close()
		}
		failure(w, err.Error())
		return
	}
	d.removal = removal{randomSecret(), id, time.Now().Add(5 * time.Minute)}
	reply(w, map[string]string{"ticket": d.removal.token, "peer": d.config.User + "@" + d.config.Host, "path": d.config.Work + "/sec-agent-codeagent"})
}

func (d *desktop) confirmRemoval(ctx context.Context, w http.ResponseWriter, r *http.Request) {
	var v struct {
		Ticket string
		Purge  bool
	}
	plan := d.removal
	d.removal = removal{}
	if json.NewDecoder(io.LimitReader(r.Body, 1024)).Decode(&v) != nil || v.Ticket == "" || plan.token != v.Ticket || !plan.expires.After(time.Now()) {
		failure(w, "卸载确认已失效，请重新检查服务器。")
		return
	}
	d.stage.Store(3)
	defer d.close()
	if _, err := removeRemote(ctx, d.ssh, d.config, plan.identity, v.Purge); err != nil {
		failure(w, err.Error())
		return
	}
	reply(w, map[string]bool{"removed": true, "purged": v.Purge})
}
