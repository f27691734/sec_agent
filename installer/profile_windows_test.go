package main

import (
	"bytes"
	"os"
	"path/filepath"
	"testing"
)

func TestWindowsDPAPIRoundTrip(t *testing.T) {
	s := settings{"192.0.2.10", "root", 22, "/opt/a", "127.0.0.1", 8089}
	const password = "test-password-测试"
	p := profiles{path: filepath.Join(t.TempDir(), "config.json")}
	if err := p.authenticated(s, password, "SHA256:fixture", true); err != nil {
		t.Fatal(err)
	}
	data, err := os.ReadFile(p.path)
	if err != nil || bytes.Contains(data, []byte(password)) {
		t.Fatal("plaintext or missing file", err)
	}
	reopened := profiles{path: p.path}
	reopened.load()
	value, key, err := reopened.passwordFor(s)
	if err != nil || value != password || key != "SHA256:fixture" {
		t.Fatal("decryption failed", err)
	}
	reopened.last.Fingerprint = "SHA256:different"
	if _, _, err := reopened.passwordFor(s); err == nil {
		t.Fatal("ignored changed SSH key")
	}
}
