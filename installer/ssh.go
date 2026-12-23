package main

import (
	"context"
	"crypto/subtle"
	"errors"
	"fmt"
	"io"
	"net"
	"net/netip"
	"path"
	"regexp"
	"strconv"
	"strings"
	"time"

	"golang.org/x/crypto/ssh"
)

type settings struct {
	Host    string
	User    string
	SSHPort int
	Work    string
	Bind    string
	Port    int
}

func (s settings) validate() error {
	ip, err := netip.ParseAddr(s.Host)
	if err != nil || !ip.Is4() || ip.IsUnspecified() || ip.IsMulticast() || s.Host == "255.255.255.255" {
		return errors.New("请输入服务器的 IPv4 地址。")
	}
	if !regexp.MustCompile(`^[a-zA-Z_][a-zA-Z0-9_.-]{0,63}$`).MatchString(s.User) {
		return errors.New("请检查 SSH 账号。")
	}
	if s.SSHPort < 1 || s.SSHPort > 65535 || s.Port < 1 || s.Port > 65535 || s.Port == s.SSHPort {
		return errors.New("请输入不同的 SSH 和服务端口，范围为 1–65535。")
	}
	if s.Bind != "127.0.0.1" && s.Bind != "0.0.0.0" && s.Bind != s.Host {
		return errors.New("请选择有效的监听地址。")
	}
	if !path.IsAbs(s.Work) || s.Work == "/" || path.Clean(s.Work) != s.Work || strings.ContainsAny(s.Work, ",:\r\n\x00") || len(s.Work) > 3500 {
		return errors.New("请填写 Linux 绝对工作目录，例如 /opt/sec-agent。请勿包含逗号、冒号或上级目录。")
	}
	return nil
}

func (s settings) origin() string {
	if s.Bind == "127.0.0.1" {
		return fmt.Sprintf("http://127.0.0.1:%d", s.Port)
	}
	if s.Port == 443 {
		return "https://" + s.Host
	}
	return fmt.Sprintf("https://%s:%d", s.Host, s.Port)
}

func quote(s string) string { return "'" + strings.ReplaceAll(s, "'", "'\"'\"'") + "'" }

type remote interface {
	run(context.Context, string, io.Reader) (string, error)
}
type connection struct{ *ssh.Client }

// Ask the person operating the installer to verify the host before password auth.
func connect(ctx context.Context, s settings, password, expected string) (*connection, string, error) {
	address := net.JoinHostPort(s.Host, strconv.Itoa(s.SSHPort))
	d := net.Dialer{Timeout: 10 * time.Second}
	socket, err := d.DialContext(ctx, "tcp", address)
	if err != nil {
		return nil, "", errors.New("无法连接服务器，请核对 IP、SSH 端口和网络。")
	}
	socket.SetDeadline(time.Now().Add(25 * time.Second))
	var got string
	cfg := &ssh.ClientConfig{User: s.User, Auth: []ssh.AuthMethod{ssh.Password(password)},
		HostKeyCallback: func(_ string, _ net.Addr, k ssh.PublicKey) error {
			got = ssh.FingerprintSHA256(k)
			if subtle.ConstantTimeCompare([]byte(got), []byte(expected)) != 1 {
				return errors.New("unconfirmed host")
			}
			return nil
		}}
	c, ch, req, err := ssh.NewClientConn(socket, address, cfg)
	if err != nil {
		socket.Close()
		if got != "" && expected == "" {
			return nil, got, nil
		}
		if got != "" && got != expected {
			return nil, "", errors.New("服务器指纹已变化，已停止。请向管理员核实。")
		}
		if got != "" {
			return nil, "", errors.New("SSH 登录失败。请核对账号、密码以及服务器的密码登录策略。")
		}
		return nil, "", errors.New("SSH 握手失败，请确认服务器连接及 SSH 服务。")
	}
	socket.SetDeadline(time.Time{})
	return &connection{ssh.NewClient(c, ch, req)}, "", nil
}

type tail struct{ b []byte }

func (t *tail) Write(p []byte) (int, error) {
	t.b = append(t.b, p...)
	if len(t.b) > 8192 {
		t.b = t.b[len(t.b)-8192:]
	}
	return len(p), nil
}

func (c *connection) run(ctx context.Context, script string, input io.Reader) (string, error) {
	session, err := c.NewSession()
	if err != nil {
		return "", errors.New("SSH 连接已断开，请重新连接。")
	}
	defer session.Close()
	var output tail
	session.Stdin = input
	session.Stdout = &output
	session.Stderr = io.Discard
	stop := context.AfterFunc(ctx, func() { session.Close() })
	defer stop()
	err = session.Run("bash -c " + quote("set -euo pipefail\numask 077\n"+script))
	return strings.TrimSpace(string(output.b)), err
}

// One local port, one fixed remote destination. Never listen on other interfaces.
func (c *connection) tunnel(port int) (net.Listener, string, error) {
	local, err := net.Listen("tcp4", "127.0.0.1:"+strconv.Itoa(port))
	if err != nil {
		local, err = net.Listen("tcp4", "127.0.0.1:0")
	}
	if err != nil {
		return nil, "", errors.New("无法建立本机监听端口。")
	}
	dest := "127.0.0.1:" + strconv.Itoa(port)
	test, err := c.Dial("tcp", dest)
	if err != nil {
		local.Close()
		return nil, "", errors.New("服务已安装，但 SSH 转发不可用。请检查工作目录和服务器转发策略。")
	}
	test.Close()
	go func() {
		for {
			incoming, err := local.Accept()
			if err != nil {
				return
			}
			go func() {
				defer incoming.Close()
				dst, err := c.Dial("tcp", dest)
				if err != nil {
					return
				}
				defer dst.Close()
				go func() { io.Copy(dst, incoming); dst.Close() }()
				io.Copy(incoming, dst)
			}()
		}
	}()
	return local, "http://" + local.Addr().String(), nil
}
