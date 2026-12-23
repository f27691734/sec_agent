// Sec Agent single-user desktop installer. No web assets are fetched at runtime.
package main

import (
	"embed"
	"encoding/json"
	"fmt"
	"io"
	"net"
	"net/http"
	"os"
	"os/exec"
	"path/filepath"
	"runtime"
	"strings"
	"sync"
	"sync/atomic"
	"time"
)

//go:generate go tool rsrc -arch amd64 -ico app.ico -o rsrc_windows_amd64.syso

//go:embed ui/*
var assets embed.FS

type desktop struct {
	token, addr, defaultRef string
	mu                      sync.Mutex
	ssh                     *connection
	config                  settings
	listener                net.Listener
	stage                   atomic.Int32
	last                    atomic.Int64
}

func (d *desktop) close() {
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
	} else {
		d.close()
	}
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
		mime := map[string]string{"/index.html": "text/html; charset=utf-8", "/app.js": "text/javascript; charset=utf-8", "/style.css": "text/css; charset=utf-8", "/icon.svg": "image/svg+xml"}[p]
		if mime == "" {
			http.NotFound(w, r)
			return
		}
		b, err := assets.ReadFile("ui" + p)
		if err != nil {
			http.NotFound(w, r)
			return
		}
		w.Header().Set("Content-Type", mime)
		w.Write(b)
		return
	}
	if r.Method != "POST" || r.Header.Get("Origin") != "http://"+d.addr || r.Header.Get("X-Installer") != d.token {
		http.Error(w, "forbidden", 403)
		return
	}
	d.last.Store(time.Now().Unix())
	if r.URL.Path == "/api/state" {
		reply(w, map[string]any{"step": d.stage.Load(), "image": d.defaultRef})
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
			Password, Fingerprint string
		}
		if json.NewDecoder(io.LimitReader(r.Body, 16384)).Decode(&v) != nil || v.Password == "" {
			failure(w, "请输入 SSH 登录信息。")
			return
		}
		if err := v.validate(); err != nil {
			failure(w, err.Error())
			return
		}
		d.close()
		c, fp, err := connect(ctx, v.settings, v.Password, v.Fingerprint)
		v.Password = ""
		if err != nil {
			failure(w, err.Error())
			return
		}
		if fp != "" {
			reply(w, map[string]string{"key": fp})
			return
		}
		existing, err := check(ctx, c, v.settings)
		if err != nil {
			c.Close()
			failure(w, err.Error())
			return
		}
		d.config, d.ssh = v.settings, c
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

func launch(url string) error {
	if runtime.GOOS != "windows" {
		fmt.Println(url)
		return nil
	}
	for _, root := range []string{os.Getenv("ProgramFiles(x86)"), os.Getenv("ProgramFiles"), os.Getenv("LocalAppData")} {
		if !filepath.IsAbs(root) {
			continue
		}
		edge := filepath.Join(root, "Microsoft", "Edge", "Application", "msedge.exe")
		if exec.Command(edge, "--app="+url, "--window-size=1060,800", "--no-first-run").Start() == nil {
			return nil
		}
	}
	return exec.Command(filepath.Join(os.Getenv("SystemRoot"), "System32", "rundll32.exe"), "url.dll,FileProtocolHandler", url).Start()
}

func main() {
	l, err := net.Listen("tcp4", "127.0.0.1:0")
	if err != nil {
		panic(err)
	}
	d := &desktop{addr: l.Addr().String(), token: randomSecret()}
	if exe, err := os.Executable(); err == nil {
		if b, err := os.ReadFile(filepath.Join(filepath.Dir(exe), "image.txt")); err == nil {
			if ref := strings.TrimSpace(string(b)); imageRef.MatchString(ref) && len(ref) <= 512 {
				d.defaultRef = ref
			}
		}
	}
	d.last.Store(time.Now().Unix())
	srv := http.Server{Handler: d, ReadHeaderTimeout: 8 * time.Second, IdleTimeout: 90 * time.Second}
	go func() {
		for range time.Tick(15 * time.Second) {
			if time.Now().Unix()-d.last.Load() > 120 && d.mu.TryLock() {
				d.close()
				d.mu.Unlock()
				srv.Close()
				return
			}
		}
	}()
	if err := launch("http://" + d.addr + "/#" + d.token); err != nil {
		panic(err)
	}
	if err := srv.Serve(l); err != nil && err != http.ErrServerClosed {
		panic(err)
	}
}
