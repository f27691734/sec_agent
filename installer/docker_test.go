package main

import (
	"context"
	"crypto/tls"
	"crypto/x509"
	"fmt"
	"io"
	"net/http"
	"os"
	"os/exec"
	"path/filepath"
	"strings"
	"testing"
	"time"
)

// Exercise only on a disposable local Docker host with a synthetic CLI image.
type localShell struct{}

func (localShell) run(ctx context.Context, s string, r io.Reader) (string, error) {
	c := exec.CommandContext(ctx, "bash", "-c", "set -euo pipefail\numask 077\n"+s)
	c.Stdin = r
	c.Stderr = os.Stderr
	b, e := c.Output()
	return strings.TrimSpace(string(b)), e
}

func TestPersonalDockerInstall(t *testing.T) {
	file := os.Getenv("SEC_AGENT_SYNTHETIC_DOCKER_SAVE")
	if file == "" {
		t.Skip("No synthetic Docker archive supplied")
	}
	ctx := context.Background()
	shell := localShell{}
	dir := t.TempDir()
	cfg := settings{"127.0.0.1", "root", 22, filepath.Join(dir, "test space"), "0.0.0.0", 19351}
	if found, err := check(ctx, shell, cfg); found || err != nil {
		t.Fatal("expected a clean test host", err)
	}
	f, err := os.Open(file)
	if err != nil {
		t.Fatal(err)
	}
	defer f.Close()
	image, err := acquire(ctx, shell, "", f)
	if err != nil {
		t.Fatal(err)
	}
	t.Log("loaded test image")
	target := filepath.Join(cfg.Work, "sec-agent-codeagent")
	// Return only this disposable test directory to its original owner for t.TempDir cleanup.
	defer func() {
		if _, e := os.Stat(filepath.Join(target, "access")); e != nil {
			return
		}
		cmd := exec.Command("docker", "run", "--rm", "--network", "none", "--pull=never", "--user", "0:0", "--entrypoint", "python",
			"--mount", "type=bind,src="+target+",dst=/test", image, "-c",
			"import os; s=os.stat('/test'); os.chown('/test/access',s.st_uid,s.st_gid,follow_symlinks=False)")
		if err := cmd.Run(); err != nil {
			t.Error(err)
		}
	}()
	res, err := deploy(ctx, shell, cfg, image)
	if err != nil {
		if b, e := os.ReadFile(filepath.Join(target, "install.log")); e == nil {
			t.Log(string(b))
		}
		t.Fatal(err)
	}
	defer func() {
		if err := exec.Command("bash", filepath.Join(target, "manage.sh"), "stop").Run(); err != nil {
			t.Error(err)
		}
	}()
	cert, err := exec.Command("docker", "exec", "secagent-ca-web", "cat", "/access/cert.pem").Output()
	if err != nil {
		t.Fatal(err)
	}
	pool := x509.NewCertPool()
	if !pool.AppendCertsFromPEM(cert) {
		t.Fatal("invalid cert")
	}
	client := http.Client{Transport: &http.Transport{TLSClientConfig: &tls.Config{RootCAs: pool}}, Timeout: 10 * time.Second}
	for _, code := range []int{401, 200} {
		req, _ := http.NewRequest("GET", res.URL+"/api/health", nil)
		if code == 200 {
			req.SetBasicAuth("secagent", res.Password)
		}
		response, err := client.Do(req)
		if err != nil {
			t.Fatal(err)
		}
		response.Body.Close()
		if response.StatusCode != code {
			t.Fatalf("got %d, expected %d", response.StatusCode, code)
		}
	}
	if found, err := check(ctx, shell, cfg); !found || err != nil {
		t.Fatal("reconnect", err)
	}
	if o, err := exec.Command("bash", filepath.Join(target, "manage.sh"), "verify").CombinedOutput(); err != nil {
		t.Fatal(fmt.Sprintf("verify %v %s", err, o))
	}
}
