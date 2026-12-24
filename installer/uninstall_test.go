package main

import (
	"context"
	"io"
	"net/http/httptest"
	"os"
	"path/filepath"
	"strings"
	"testing"
	"time"
)

func TestPreviewNeverPurges(t *testing.T) {
	s := settings{"192.0.2.20", "root", 22, "/opt/a", "127.0.0.1", 8089}
	id := strings.Repeat("b", 64)
	preview := stub(func(cmd string, _ io.Reader) (string, error) {
		if !strings.Contains(cmd, "action=preview\npurge=no\n") || strings.Contains(cmd, "purge=yes\n") {
			t.Fatal("purge in preview")
		}
		return id, nil
	})
	if got, err := removeRemote(context.Background(), preview, s, "", true); got != id || err != nil {
		t.Fatal("preview failed", err)
	}
	if _, err := removeRemote(context.Background(), nil, s, "bad", true); err == nil {
		t.Fatal("invalid id accepted")
	}
}

func TestRequireFreshRemovalTicket(t *testing.T) {
	for _, tc := range []struct {
		token string
		ttl   time.Duration
	}{{"valid", -time.Second}, {"other", time.Minute}, {"", time.Minute}} {
		d := desktop{removal: removal{"valid", strings.Repeat("a", 64), time.Now().Add(tc.ttl)}}
		w := httptest.NewRecorder()
		req := httptest.NewRequest("POST", "/api/uninstall", strings.NewReader("{\"ticket\":\""+tc.token+"\",\"purge\":true}"))
		d.confirmRemoval(context.Background(), w, req)
		if !strings.Contains(w.Body.String(), "失效") || d.removal.token != "" {
			t.Fatal("ticket not rejected and consumed")
		}
	}
}

func TestRefuseAmbiguousDirectory(t *testing.T) {
	if os.PathSeparator != '/' {
		t.Skip("requires Linux shell")
	}
	dir := t.TempDir()
	s := settings{"192.0.2.20", "root", 22, dir, "127.0.0.1", 8089}
	target := filepath.Join(dir, "sec-agent-codeagent")
	original := filepath.Join(dir, "original")
	if err := os.Mkdir(original, 0700); err != nil {
		t.Fatal(err)
	}
	if err := os.Symlink(original, target); err != nil {
		t.Fatal(err)
	}
	if _, err := removeRemote(context.Background(), localShell{}, s, "", false); err == nil || !strings.Contains(err.Error(), "无法验证") {
		t.Fatal("symlink accepted", err)
	}
	if err := os.Remove(target); err != nil {
		t.Fatal(err)
	}
	for _, name := range []string{"installer.info", "image.id", "manage.sh", "run.sh", "SHA256SUMS", "app/launcher.py", "cli/ca_bridge/login.py", "unrelated"} {
		path := filepath.Join(target, name)
		if err := os.MkdirAll(filepath.Dir(path), 0700); err != nil {
			t.Fatal(err)
		}
		if err := os.WriteFile(path, []byte("sha256:"+strings.Repeat("a", 64)), 0600); err != nil {
			t.Fatal(err)
		}
	}
	if _, err := removeRemote(context.Background(), localShell{}, s, strings.Repeat("a", 64), true); err == nil || !strings.Contains(err.Error(), "其他文件") {
		t.Fatal("extra files not protected", err)
	}
	if _, err := os.Stat(filepath.Join(target, "unrelated")); err != nil {
		t.Fatal(err)
	}
}
