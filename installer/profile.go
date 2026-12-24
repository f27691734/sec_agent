package main

import (
	"encoding/json"
	"errors"
	"fmt"
	"os"
	"path/filepath"
	"sync"
)

// Only the desktop process sees the protected blob. The web view gets a flag,
// never the saved password (including when clicking the eye icon).
type profile struct {
	settings
	Image       string
	Fingerprint string `json:",omitempty"`
	Sealed      []byte `json:",omitempty"`
}

type profiles struct {
	mu   sync.Mutex
	path string
	last profile
}

func (p *profiles) load() {
	if p.path == "" {
		return
	}
	b, err := os.ReadFile(p.path)
	var v profile
	if err == nil && json.Unmarshal(b, &v) == nil && v.validate() == nil {
		if len(v.Image) > 512 || !imageRef.MatchString(v.Image) {
			v.Image = ""
		}
		p.last = v
	}
}

func (p *profiles) public() map[string]any {
	p.mu.Lock()
	defer p.mu.Unlock()
	v := p.last
	return map[string]any{"server": v.settings, "image": v.Image, "saved": len(v.Sealed) > 0 && v.Fingerprint != "", "canRemember": p.path != ""}
}

func (p *profiles) write(v profile) error {
	if p.path != "" {
		if err := os.MkdirAll(filepath.Dir(p.path), 0700); err != nil {
			return err
		}
		file, err := os.CreateTemp(filepath.Dir(p.path), ".profile-*")
		if err != nil {
			return err
		}
		defer os.Remove(file.Name())
		err = json.NewEncoder(file).Encode(v)
		if e := file.Close(); err == nil {
			err = e
		}
		if err != nil {
			return err
		}
		if err = os.Rename(file.Name(), p.path); err != nil {
			return err
		}
	}
	p.last = v
	return nil
}

func sameSSH(a, b settings) bool {
	return a.Host == b.Host && a.User == b.User && a.SSHPort == b.SSHPort
}

func (p *profiles) save(s settings, image string, forget bool) error {
	p.mu.Lock()
	defer p.mu.Unlock()
	v := p.last
	if forget || (s.validate() == nil && !sameSSH(v.settings, s)) {
		v.Sealed = nil
		v.Fingerprint = ""
	}
	if s.validate() == nil {
		v.settings = s
	}
	if image == "" || (len(image) <= 512 && imageRef.MatchString(image)) {
		v.Image = image
	}
	return p.write(v)
}

func (v profile) binding() []byte {
	return []byte(fmt.Sprintf("SecLens/SSH/%s/%d/%s/%s", v.Host, v.SSHPort, v.User, v.Fingerprint))
}

func (p *profiles) authenticated(s settings, password, fingerprint string, remember bool) error {
	p.mu.Lock()
	defer p.mu.Unlock()
	v := profile{settings: s, Image: p.last.Image}
	if remember {
		if p.path == "" || fingerprint == "" || password == "" {
			return errors.New("cannot save credentials")
		}
		v.Fingerprint = fingerprint
		secret := []byte(password)
		defer clear(secret)
		blob, err := protect(secret, v.binding(), false)
		if err != nil {
			return err
		}
		v.Sealed = blob
	}
	return p.write(v)
}

func (p *profiles) passwordFor(s settings) (string, string, error) {
	p.mu.Lock()
	defer p.mu.Unlock()
	v := p.last
	if !sameSSH(v.settings, s) || v.Fingerprint == "" || len(v.Sealed) == 0 {
		return "", "", errors.New("no matching SSH credential")
	}
	b, err := protect(v.Sealed, v.binding(), true)
	if err != nil {
		return "", "", err
	}
	defer clear(b)
	return string(b), v.Fingerprint, nil
}
