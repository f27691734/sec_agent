package main

import (
	"bytes"
	"encoding/json"
	"os"
	"path/filepath"
	"testing"
)

func TestSaveAndReopenProfile(t *testing.T) {
	path := filepath.Join(t.TempDir(), "SecLens", "config.json")
	p := profiles{path: path}
	s := settings{"192.0.2.10", "root", 2222, "/opt/项目 A", "0.0.0.0", 8099}
	const image = "registry.example.org/test/agent-base:1.0"
	const password = "test-ssh-password"
	if err := p.save(s, image, false); err != nil {
		t.Fatal(err)
	}
	if err := p.authenticated(s, password, "SHA256:abc", false); err != nil {
		t.Fatal(err)
	}
	data, err := os.ReadFile(path)
	if err != nil || bytes.Contains(data, []byte(password)) || bytes.Contains(data, []byte("Sealed")) {
		t.Fatal("unexpected password storage", err)
	}
	reopened := profiles{path: path}
	reopened.load()
	if reopened.last.settings != s || reopened.last.Image != image || reopened.public()["saved"] != false {
		t.Fatal("wrong restored settings")
	}
	if err := reopened.save(s, "", false); err != nil || reopened.last.Image != "" {
		t.Fatal("image not cleared", err)
	}
	if err := reopened.save(s, "https://user:password@example.org", false); err != nil || reopened.last.Image != "" {
		t.Fatal("invalid reference stored", err)
	}
}

func TestCredentialScopeAndForgetting(t *testing.T) {
	s := settings{"192.0.2.10", "root", 22, "/opt/a", "127.0.0.1", 8089}
	for _, field := range []string{"host", "account", "sshPort", "forget", "work"} {
		t.Run(field, func(t *testing.T) {
			path := filepath.Join(t.TempDir(), "config.json")
			p := profiles{path: path}
			if err := p.write(profile{settings: s, Fingerprint: "fixture", Sealed: []byte("private")}); err != nil {
				t.Fatal(err)
			}
			b, err := json.Marshal(p.public())
			if err != nil || bytes.Contains(b, []byte("Sealed")) || bytes.Contains(b, []byte("fixture")) {
				t.Fatal("credential material exposed to webview")
			}
			next := s
			switch field {
			case "host":
				next.Host = "192.0.2.12"
			case "account":
				next.User = "other"
			case "sshPort":
				next.SSHPort = 2222
			case "work":
				next.Work = "/opt/b"
			case "forget":
				next.Work = "" // forgetting works even with invalid form values
			}
			if err := p.save(next, "", field == "forget"); err != nil {
				t.Fatal(err)
			}
			reopened := profiles{path: path}
			reopened.load()
			if reopened.public()["saved"] != (field == "work") {
				t.Fatal("incorrect secret lifetime")
			}
			if field != "work" && (reopened.last.Fingerprint != "" || len(reopened.last.Sealed) != 0) {
				t.Fatal("credential not cleared")
			}
		})
	}
}
