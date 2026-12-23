package main

import (
	"context"
	"crypto/ed25519"
	"crypto/rand"
	"crypto/tls"
	"encoding/json"
	"errors"
	"golang.org/x/crypto/ssh"
	"io"
	"net"
	"net/http"
	"net/http/httptest"
	"strings"
	"sync/atomic"
	"testing"
	"time"
)

func TestAddressAndCredentials(t *testing.T) {
	s := settings{"192.0.2.20", "root", 22, "/opt/个人 空间", "0.0.0.0", 8089}
	if s.validate() != nil || s.origin() != "https://192.0.2.20:8089" {
		t.Fatal("wildcard must advertise the reachable IP")
	}
	s.Bind = s.Host
	s.Port = 443
	if s.validate() != nil || s.origin() != "https://192.0.2.20" {
		t.Fatal("default TLS port")
	}
	s.Bind = "127.0.0.1"
	if s.origin() != "http://127.0.0.1:443" {
		t.Fatal("loopback address")
	}
	for _, dir := range []string{"/", "var", "/a/../b", "/tmp/a,b", "/opt/x\nfoo"} {
		s.Work = dir
		if s.validate() == nil {
			t.Fatalf("accepted %q", dir)
		}
	}
	if quote("a'b") != "'a'\"'\"'b'" {
		t.Fatal("unexpected shell quoting")
	}
	data, res, err := credentials(s.Host)
	if err != nil {
		t.Fatal(err)
	}
	var files map[string]string
	json.Unmarshal(data, &files)
	cert, err := tls.X509KeyPair([]byte(files["cert.pem"]), []byte(files["key.pem"]))
	if err != nil || len(res.Password) < 24 || res.Password != files["password"] || len(res.Fingerprint) != 64 {
		t.Fatal("bad credentials")
	}
	for _, host := range []string{s.Host, "127.0.0.1"} {
		if err := cert.Leaf.VerifyHostname(host); err != nil {
			t.Fatal(err)
		}
	}
}

type stub func(string, io.Reader) (string, error)

func (f stub) run(_ context.Context, cmd string, r io.Reader) (string, error) { return f(cmd, r) }

func TestRegistryPullAndUpload(t *testing.T) {
	ref := "registry.example.org:8443/team/agent-base:sec-agent-v1.0.0"
	id := "sha256:" + strings.Repeat("a", 64)
	ctx := context.Background()
	for code, expected := range map[string]string{"200": "online", "401": "auth", "403": "auth", "nocurl": "unknown", "503": "offline"} {
		status, err := registry(ctx, stub(func(cmd string, _ io.Reader) (string, error) {
			if !strings.Contains(cmd, "https://registry.example.org:8443/v2/") {
				t.Fatal(cmd)
			}
			return code, nil
		}), ref)
		if err != nil || status != expected {
			t.Fatal(status, err)
		}
	}
	for _, bad := range []string{"https://host/harbor/projects/21", ref + ";id", ref + "\nxx", "--file"} {
		if _, err := registry(ctx, nil, bad); err == nil {
			t.Fatal("unsafe ref accepted")
		}
	}
	for _, upload := range []io.Reader{nil, strings.NewReader("sample")} {
		got, err := acquire(ctx, stub(func(cmd string, r io.Reader) (string, error) {
			switch {
			case strings.HasPrefix(cmd, "docker pull "):
				return "", nil
			case cmd == "docker load --quiet":
				b, _ := io.ReadAll(r)
				if string(b) != "sample" {
					t.Fatal("stream missing")
				}
				return "Loaded image: " + ref, nil
			case strings.HasPrefix(cmd, "docker image inspect"):
				return id + " linux/amd64 Sec Agent", nil
			}
			return "", errors.New("unexpected operation")
		}), ref, upload)
		if got != id || err != nil {
			t.Fatal(got, err)
		}
	}
}

func TestLoopbackOriginAndSession(t *testing.T) {
	d := desktop{addr: "127.0.0.1:44444", token: randomSecret()}
	for _, tc := range []struct {
		host, origin, token string
		code                int
	}{
		{d.addr, "http://" + d.addr, d.token, 200},
		{d.addr, "http://" + d.addr, "", 403},
		{d.addr, "https://example.org", d.token, 403},
		{"example.org", "http://" + d.addr, d.token, 403},
	} {
		req := httptest.NewRequest(http.MethodPost, "http://"+tc.host+"/api/state", nil)
		req.Header.Set("Origin", tc.origin)
		req.Header.Set("X-Installer", tc.token)
		w := httptest.NewRecorder()
		d.ServeHTTP(w, req)
		if w.Code != tc.code || strings.Contains(w.Body.String(), d.token) {
			t.Fatal("bad loopback access control")
		}
	}
}

// Local SSH protocol fixture. Only responds to a single canned request.
func TestVerifyHostBeforePassword(t *testing.T) {
	_, private, err := ed25519.GenerateKey(rand.Reader)
	if err != nil {
		t.Fatal(err)
	}
	signer, _ := ssh.NewSignerFromKey(private)
	var attempts atomic.Int32
	cfg := &ssh.ServerConfig{PasswordCallback: func(_ ssh.ConnMetadata, b []byte) (*ssh.Permissions, error) {
		attempts.Add(1)
		if string(b) != "test-only" {
			return nil, errors.New("test password mismatch")
		}
		return nil, nil
	}}
	cfg.AddHostKey(signer)
	l, err := net.Listen("tcp4", "127.0.0.1:0")
	if err != nil {
		t.Fatal(err)
	}
	defer l.Close()
	go func() {
		for {
			socket, err := l.Accept()
			if err != nil {
				return
			}
			go func() {
				defer socket.Close()
				socket.SetDeadline(time.Now().Add(8 * time.Second))
				server, channels, requests, err := ssh.NewServerConn(socket, cfg)
				if err != nil {
					return
				}
				defer server.Close()
				go ssh.DiscardRequests(requests)
				for ch := range channels {
					c, reqs, err := ch.Accept()
					if err != nil {
						return
					}
					for req := range reqs {
						if req.Type != "exec" {
							req.Reply(false, nil)
							continue
						}
						req.Reply(true, nil)
						b, _ := io.ReadAll(c)
						if string(b) == "sample" {
							io.WriteString(c, "ready\n")
						}
						c.SendRequest("exit-status", false, ssh.Marshal(struct{ Status uint32 }{0}))
						c.Close()
						break
					}
				}
			}()
		}
	}()
	s := settings{"127.0.0.1", "root", l.Addr().(*net.TCPAddr).Port, "/opt/demo", "127.0.0.1", 8089}
	ctx := context.Background()
	_, fp, err := connect(ctx, s, "test-only", "")
	if err != nil || fp != ssh.FingerprintSHA256(signer.PublicKey()) || attempts.Load() != 0 {
		t.Fatal("host challenge", err)
	}
	if _, _, err := connect(ctx, s, "test-only", "wrong"); err == nil || attempts.Load() != 0 {
		t.Fatal("key mismatch must abort before auth")
	}
	c, _, err := connect(ctx, s, "test-only", fp)
	if err != nil || attempts.Load() != 1 {
		t.Fatal("SSH login", err)
	}
	defer c.Close()
	result, err := c.run(ctx, "echo ready", strings.NewReader("sample"))
	if err != nil || result != "ready" {
		t.Fatal("SSH stream", err)
	}
}

func TestPrivateWebViewSession(t *testing.T) {
	d := desktop{addr: nativeHost, token: randomSecret()}
	base := "http://" + nativeHost
	request := func(method, path, origin, token string) *httptest.ResponseRecorder {
		req := httptest.NewRequest(method, base+path, nil)
		req.Header.Set("Origin", origin)
		req.Header.Set("X-Installer", token)
		w := httptest.NewRecorder()
		d.ServeHTTP(w, req)
		return w
	}
	body := request("GET", "/", "", "").Body.String()
	if !strings.Contains(body, `name="installer-session" content="`+d.token+`"`) {
		t.Fatal("missing bootstrap token")
	}
	for _, tc := range []struct {
		origin, token string
		code          int
	}{
		{base, d.token, 200}, {"", d.token, 200}, {"", "", 403}, {"https://other.example.org", d.token, 403},
	} {
		w := request("POST", "/api/state", tc.origin, tc.token)
		if w.Code != tc.code || strings.Contains(w.Body.String(), d.token) {
			t.Fatal("bad private handler session state")
		}
	}
	d.addr = "127.0.0.1:44444"
	base = "http://" + d.addr
	if strings.Contains(request("GET", "/", "", "").Body.String(), d.token) {
		t.Fatal("must not inject tokens into preview server responses")
	}
}
