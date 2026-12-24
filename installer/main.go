// Sec Agent single-user desktop installer. No web assets are fetched at runtime.
package main

import (
	"bytes"
	"embed"
	"encoding/json"
	"io"
	"net"
	"net/http"
	"os"
	"path/filepath"
	"strings"
	"sync"
	"sync/atomic"
	"time"
)

//go:generate go tool go-winres make --in windows.json --arch amd64

//go:embed ui/*
var assets embed.FS

const nativeHost = "wails.localhost"

type desktop struct {
	token, addr, defaultRef string
	mu                      sync.Mutex
	ssh                     *connection
	config                  settings
	profiles                profiles
	removal                 removal
	canInstall              bool
	finished                bool
	listener                net.Listener
	stage                   atomic.Int32
	last                    atomic.Int64
}

func (d *desktop) close() {
	d.finished = false
	d.canInstall = false
	d.removal = removal{}
	if d.listener != nil {
		d.listener.Close()
		d.listener = nil
	}
	if d.ssh != nil {
		d.ssh.Close()
		d.ssh = nil
	}
}

func (d *desktop) finish(res result) (result, error) {
	if d.config.Bind == "127.0.0.1" {
		var err error
		d.listener, res.URL, err = d.ssh.tunnel(d.config.Port)
		if err != nil {
			return result{}, err
		}
	}
	d.canInstall = false
	d.finished = true
	return res, nil
}

func reply(w http.ResponseWriter, v any) {
	w.Header().Set("Content-Type", "application/json")
	json.NewEncoder(w).Encode(v)
}
func failure(w http.ResponseWriter, msg string) { reply(w, map[string]string{"error": msg}) }

func (d *desktop) ServeHTTP(w http.ResponseWriter, r *http.Request) {
	w.Header().Set("Cache-Control", "no-store")
	w.Header().Set("X-Content-Type-Options", "nosniff")
	w.Header().Set("Referrer-Policy", "no-referrer")
	w.Header().Set("Content-Security-Policy", "default-src 'self'; object-src 'none'; base-uri 'none'; frame-ancestors 'none'; form-action 'none'")
	if r.Host != d.addr {
		http.Error(w, "invalid host", 403)
		return
	}
	if r.Method == "GET" {
		p := r.URL.Path
		if p == "/" {
			p = "/index.html"
		}
		mime := map[string]string{"/index.html": "text/html; charset=utf-8", "/app.js": "text/javascript; charset=utf-8", "/style.css": "text/css; charset=utf-8", "/icon.svg": "image/svg+xml", "/layers.svg": "image/svg+xml"}[p]
		if mime == "" {
			http.NotFound(w, r)
			return
		}
		b, err := assets.ReadFile("ui" + p)
		if err != nil {
			http.NotFound(w, r)
			return
		}
		if p == "/index.html" && d.addr == nativeHost {
			// Only WebView2's private, in-process asset handler gets the session token.
			b = bytes.Replace(b, []byte(`name="installer-session" content=""`),
				[]byte(`name="installer-session" content="`+d.token+`"`), 1)
		}
		w.Header().Set("Content-Type", mime)
		w.Write(b)
		return
	}
	origin := r.Header.Get("Origin")
	// WebView2 may intercept a request before it adds Origin. The development
	// HTTP server always requires the matching loopback origin.
	local := origin == "http://"+d.addr || (d.addr == nativeHost && origin == "")
	if r.Method != "POST" || !local || d.token == "" || r.Header.Get("X-Installer") != d.token {
		http.Error(w, "forbidden", 403)
		return
	}
	d.last.Store(time.Now().Unix())
	if r.URL.Path == "/api/state" {
		reply(w, map[string]any{"step": d.stage.Load(), "image": d.defaultRef})
		return
	}
	if r.URL.Path == "/api/preferences" {
		reply(w, d.profiles.public())
		return
	}
	if r.URL.Path == "/api/save" {
		var v struct {
			settings
			Image  string
			Forget bool
		}
		if json.NewDecoder(io.LimitReader(r.Body, 16384)).Decode(&v) != nil || d.profiles.save(v.settings, v.Image, v.Forget) != nil {
			failure(w, "无法保存设置，请检查本机配置目录权限。")
			return
		}
		reply(w, true)
		return
	}
	if !d.mu.TryLock() {
		failure(w, "正在执行上一步，请稍候。")
		return
	}
	defer d.mu.Unlock()
	defer func() { d.last.Store(time.Now().Unix()); d.stage.Store(0) }()
	ctx := r.Context()
	if r.URL.Path == "/api/connect" {
		var v struct {
			settings
			Password, Fingerprint      string
			Remember, Saved, Uninstall bool
		}
		if json.NewDecoder(io.LimitReader(r.Body, 16384)).Decode(&v) != nil {
			failure(w, "请输入 SSH 登录信息。")
			return
		}
		if err := v.validate(); err != nil {
			failure(w, err.Error())
			return
		}
		if v.Saved {
			var err error
			// The web view cannot override the pinned host key for a saved credential.
			v.Password, v.Fingerprint, err = d.profiles.passwordFor(v.settings)
			if err != nil || !v.Remember {
				failure(w, "保存的密码不可用，请取消记住密码后重新输入。")
				return
			}
		}
		if v.Password == "" {
			failure(w, "请输入 SSH 密码。")
			return
		}
		d.close()
		c, fp, err := connect(ctx, v.settings, v.Password, v.Fingerprint)
		if err != nil {
			failure(w, err.Error())
			return
		}
		if fp != "" {
			reply(w, map[string]string{"key": fp})
			return
		}
		if err := d.profiles.authenticated(v.settings, v.Password, v.Fingerprint, v.Remember); err != nil {
			c.Close()
			failure(w, "本机无法保存设置或加密密码。请检查用户目录权限，或取消记住密码后重试。")
			return
		}
		v.Password = ""
		d.config, d.ssh = v.settings, c
		if v.Uninstall {
			d.prepareRemoval(ctx, w)
			return
		}
		existing, err := check(ctx, c, v.settings)
		if err != nil {
			d.close()
			failure(w, err.Error())
			return
		}
		d.canInstall = !existing
		if existing {
			res, err := d.finish(result{URL: d.config.origin(), Existing: true})
			if err != nil {
				failure(w, err.Error())
				return
			}
			reply(w, res)
			return
		}
		reply(w, map[string]string{"ready": "ok"})
		return
	}
	if r.URL.Path == "/api/disconnect" {
		d.close()
		reply(w, true)
		return
	}
	if d.ssh == nil {
		failure(w, "SSH 连接已关闭，请返回上一步重新连接。")
		return
	}
	switch r.URL.Path {
	case "/api/cancel-uninstall":
		d.removal = removal{}
		if !d.canInstall && !d.finished {
			d.close()
		}
		reply(w, true)
		return
	case "/api/prepare-uninstall":
		d.prepareRemoval(ctx, w)
		return
	case "/api/uninstall":
		d.confirmRemoval(ctx, w, r)
		return
	}
	if !d.canInstall {
		failure(w, "请先检查安装目录。")
		return
	}
	ref := strings.TrimSpace(r.Header.Get("X-Image"))
	switch r.URL.Path {
	case "/api/check":
		status, err := registry(ctx, d.ssh, ref)
		if err != nil {
			failure(w, err.Error())
			return
		}
		reply(w, map[string]string{"status": status})
	case "/api/install":
		var input io.Reader
		if r.Header.Get("X-Upload") == "true" {
			if r.ContentLength == 0 {
				failure(w, "镜像文件为空。")
				return
			}
			input = r.Body
		}
		d.stage.Store(1)
		id, err := acquire(ctx, d.ssh, ref, input)
		if err != nil {
			failure(w, err.Error())
			return
		}
		d.stage.Store(2)
		res, err := deploy(ctx, d.ssh, d.config, id)
		if err != nil {
			failure(w, err.Error())
			return
		}
		res, err = d.finish(res)
		if err != nil {
			failure(w, err.Error())
			return
		}
		reply(w, res)
	default:
		http.NotFound(w, r)
	}
}

func main() {
	d := &desktop{token: randomSecret()}
	d.profiles.path = profilePath()
	d.profiles.load()
	if exe, err := os.Executable(); err == nil {
		if b, err := os.ReadFile(filepath.Join(filepath.Dir(exe), "image.txt")); err == nil {
			if ref := strings.TrimSpace(string(b)); imageRef.MatchString(ref) && len(ref) <= 512 {
				d.defaultRef = ref
			}
		}
	}
	runDesktop(d)
}
