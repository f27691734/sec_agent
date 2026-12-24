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

// Substitute a fresh instance name only in the embedded scripts under test.
// Never touch reserved deployment names or pre-existing volumes on this host.
type testInstance struct{ name string }

func (r testInstance) run(ctx context.Context, s string, in io.Reader) (string, error) {
	return (localShell{}).run(ctx, strings.ReplaceAll(s, "secagent-ca", r.name), in)
}

func TestDockerRemoval(t *testing.T) {
	ref := os.Getenv("SECLENS_TEST_IMAGE")
	if ref == "" {
		t.Skip("requires a local synthetic SecLens image")
	}
	ctx := context.Background()
	instance := testInstance{fmt.Sprintf("sl-test-%x", time.Now().UnixNano())}
	t.Log("temporary instance", instance.name)
	dir := t.TempDir()
	s := settings{"127.0.0.1", "root", 22, filepath.Join(dir, "test 'space"), "0.0.0.0", 19353}
	target := filepath.Join(s.Work, "sec-agent-codeagent")
	image, err := exec.Command("docker", "image", "inspect", "--format", "{{.Id}}", ref).Output()
	id := strings.TrimSpace(string(image))
	if err != nil || !imageID.MatchString(id) {
		t.Fatal("no synthetic image", err)
	}
	defer func() {
		// Failed assertions must not leave a test service or test credentials behind.
		if t.Failed() {
			name := instance.name
			for _, kind := range []string{"container", "network", "volume"} {
				args := []string{kind, "ls", "--filter", "label=secagent.ca.instance=" + name, "--format", "{{.Name}}"}
				if kind == "container" {
					args = []string{"ps", "-a", "--filter", "label=secagent.ca.instance=" + name, "--format", "{{.Names}}"}
				}
				ids, _ := exec.Command("docker", args...).Output()
				for _, v := range strings.Fields(string(ids)) {
					if strings.HasPrefix(v, name+"-") {
						exec.Command("docker", kind, "rm", "-f", v).Run()
					}
				}
			}
		}
		if _, err := os.Stat(filepath.Join(target, "access")); err == nil {
			// Same cleanup as TestPersonalDockerInstall if a test assertion failed.
			exec.Command("docker", "run", "--rm", "--network", "none", "--pull=never", "--user", "0:0", "--entrypoint", "python",
				"--mount", "type=bind,src="+target+",dst=/test", id, "-c", "import os; s=os.stat('/test'); os.chown('/test/access',s.st_uid,s.st_gid,follow_symlinks=False)").Run()
		}
	}()
	for _, purge := range []bool{false, true} {
		if old, err := check(ctx, instance, s); old || err != nil {
			t.Fatal("preflight", err)
		}
		if _, err := deploy(ctx, instance, s, id); err != nil {
			if log, e := os.ReadFile(filepath.Join(target, "install.log")); e == nil {
				t.Log(string(log))
			}
			t.Fatal(err)
		}
		mode := "w"
		if purge {
			mode = "r"
		}
		for role, path := range map[string]string{"-web": "/data/db/keep", "-cli": "/home/runner/.cac/keep"} {
			if output, err := exec.Command("docker", "exec", instance.name+role, "python", "-c", "open('"+path+"','"+mode+"').close()").CombinedOutput(); err != nil {
				t.Fatal("test volume", string(output), err)
			}
		}
		if !purge {
			// Simulate a 1.0.3 installation with no receipt.
			if err := os.Remove(filepath.Join(target, "installer.resources")); err != nil {
				t.Fatal(err)
			}
		} else {
			if err := exec.Command("bash", filepath.Join(target, "manage.sh"), "stop").Run(); err != nil {
				t.Fatal(err)
			}
		}
		t.Log("installed; purge =", purge)
		key, err := removeRemote(ctx, instance, s, "", false)
		if err != nil {
			t.Fatal(err)
		}
		if _, err = removeRemote(ctx, instance, s, strings.Repeat("0", 64), purge); err == nil {
			t.Fatal("accepted changed target")
		}
		if _, err = removeRemote(ctx, instance, s, key, purge); err != nil {
			t.Fatal(err)
		}
		if _, err = os.Stat(target); !os.IsNotExist(err) {
			t.Fatal("installation left on disk")
		}
		for _, suffix := range []string{"-login", "-data"} {
			_, err := exec.Command("docker", "volume", "inspect", instance.name+suffix).Output()
			if (err == nil) == purge {
				t.Fatal("unexpected volume state", suffix, err)
			}
		}
		if err := exec.Command("docker", "network", "inspect", instance.name+"-net").Run(); err == nil {
			t.Fatal("network remains")
		}
	}
}
