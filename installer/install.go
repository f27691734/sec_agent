package main

import (
	"bytes"
	"context"
	"crypto/ecdsa"
	"crypto/elliptic"
	"crypto/rand"
	"crypto/sha256"
	"crypto/x509"
	"crypto/x509/pkix"
	_ "embed"
	"encoding/base64"
	"encoding/json"
	"encoding/pem"
	"errors"
	"fmt"
	"io"
	"math/big"
	"net"
	"regexp"
	"strings"
	"time"
)

//go:embed setup.sh
var setupScript string

var imageRef = regexp.MustCompile(`^([a-z0-9][a-z0-9.-]*(?::[0-9]{1,5})?)(?:/[a-z0-9][a-z0-9._-]*)+(?::[a-zA-Z0-9_][a-zA-Z0-9_.-]{0,127}|@sha256:[0-9a-f]{64})$`)
var imageID = regexp.MustCompile(`^sha256:[0-9a-f]{64}$`)
var loadResult = regexp.MustCompile(`(?m)^Loaded image(?: ID)?: ([^ \r\n]+)\r?$`)

func registry(ctx context.Context, r remote, ref string) (string, error) {
	parts := imageRef.FindStringSubmatch(ref)
	if len(parts) != 2 || len(ref) > 512 {
		return "", errors.New("请填写包含标签或摘要的完整镜像地址，不要粘贴 Harbor 网页链接。")
	}
	out, err := r.run(ctx, `command -v curl >/dev/null || { echo nocurl; exit 0; }
curl -sS --proto '=https' --connect-timeout 6 --max-time 12 -o /dev/null -w '%{http_code}' `+quote("https://"+parts[1]+"/v2/"), nil)
	if err != nil {
		return "offline", nil
	}
	switch out {
	case "200":
		return "online", nil
	case "401", "403":
		return "auth", nil
	case "nocurl":
		return "unknown", nil
	}
	return "offline", nil
}

func vars(s settings) string {
	return fmt.Sprintf("base=%s\nbind=%s\nport=%d\norigin=%s\n", quote(s.Work), quote(s.Bind), s.Port, quote(s.origin()))
}

const preflight = `
command -v docker >/dev/null || { echo missing; exit 0; }
platform=$(docker version --format '{{.Server.Os}}/{{.Server.Arch}}') || { echo daemon; exit 0; }
[[ $platform == linux/amd64 ]] || { echo platform; exit 0; }
target="$base/sec-agent-codeagent"
if [[ -e $target || -L $target ]]; then
 if [[ -f $target/installer.info ]] && [[ $(cat "$target/installer.info") == "$bind $port $origin" ]] &&
    [[ $(docker inspect --format '{{range .Mounts}}{{if eq .Destination "/app"}}{{.Source}}{{end}}{{end}}' secagent-ca-web 2>/dev/null) == "$target/app" ]] &&
    docker exec secagent-ca-web python launcher.py status >/dev/null 2>&1; then
    echo existing
 else
    echo directory
 fi
 exit 0
fi
for item in secagent-ca-web secagent-ca-cli; do
 if docker container inspect "$item" >/dev/null 2>&1; then echo conflict; exit 0; fi
done
if command -v ss >/dev/null && [[ -n $(ss -H -ltn "sport = :$port") ]]; then echo port; exit 0; fi
p=$base
while [[ ! -e $p ]]; do p=$(dirname "$p"); done
[[ -d $p && -w $p ]] || { echo denied; exit 0; }
echo ready
`

func check(ctx context.Context, r remote, s settings) (bool, error) {
	code, err := r.run(ctx, vars(s)+preflight, nil)
	if err != nil {
		return false, errors.New("检查服务器失败，请确认已安装 Bash 和 Docker。")
	}
	if code == "ready" || code == "existing" {
		return code == "existing", nil
	}
	msg := map[string]string{
		"missing":   "服务器未安装 Docker，请先安装 Docker Engine。",
		"daemon":    "当前账号无法访问 Docker。请检查服务和账号权限。",
		"platform":  "个人版镜像需要 Linux x86_64 服务器。",
		"directory": "工作目录中已有安装文件，未覆盖。请核对原 IP、端口和服务状态，或更换工作目录。",
		"conflict":  "服务器已有 Sec Agent 容器。请使用原安装目录和监听设置重新连接。",
		"denied":    "当前账号不能写入工作目录，请更换目录或账号。",
		"port":      "服务端口已被占用，请更换端口。",
	}[code]
	if msg == "" {
		msg = "无法确认服务器环境，请检查 SSH 终端启动配置。"
	}
	return false, errors.New(msg)
}

func acquire(ctx context.Context, r remote, ref string, upload io.Reader) (string, error) {
	if upload == nil {
		if !imageRef.MatchString(ref) || len(ref) > 512 {
			return "", errors.New("镜像路径无效，请检查仓库名称和版本。")
		}
		if _, err := r.run(ctx, "docker pull "+quote(ref)+" >/dev/null", nil); err != nil {
			return "", errors.New("拉取失败。请确认标签、内网证书和服务器上的 docker login，或选择本地镜像包。")
		}
	} else {
		out, err := r.run(ctx, "docker load --quiet", upload)
		if err != nil {
			return "", errors.New("导入失败。请检查磁盘空间和文件是否为 docker save 导出的镜像。")
		}
		hits := loadResult.FindAllStringSubmatch(out, -1)
		if len(hits) != 1 {
			return "", errors.New("请使用仅包含一个发行镜像和一个标签的 docker save 文件。")
		}
		ref = hits[0][1]
		if !imageID.MatchString(ref) && !imageRef.MatchString(ref) && !regexp.MustCompile(`^[a-z0-9][a-z0-9._-]*:[a-zA-Z0-9_.-]+$`).MatchString(ref) {
			return "", errors.New("无法识别镜像标签。")
		}
	}
	meta, err := r.run(ctx, `docker image inspect --format '{{.Id}} {{.Os}}/{{.Architecture}} {{index .Config.Labels "org.opencontainers.image.title"}}' `+quote(ref), nil)
	fields := strings.SplitN(meta, " ", 3)
	if err != nil || len(fields) != 3 || !imageID.MatchString(fields[0]) || fields[1] != "linux/amd64" || fields[2] != "Sec Agent" {
		return "", errors.New("镜像不匹配。需要 Sec Agent 个人版发行镜像，单独的 CodeAgent 基础镜像无法安装。")
	}
	return fields[0], nil
}

func randomSecret() string {
	b := make([]byte, 24)
	rand.Read(b)
	return base64.RawURLEncoding.EncodeToString(b)
}

type result struct {
	URL         string `json:"url"`
	Password    string `json:"password,omitempty"`
	Fingerprint string `json:"fingerprint,omitempty"`
	Existing    bool   `json:"existing,omitempty"`
}

func credentials(host string) ([]byte, result, error) {
	key, err := ecdsa.GenerateKey(elliptic.P256(), rand.Reader)
	if err != nil {
		return nil, result{}, err
	}
	sn, err := rand.Int(rand.Reader, new(big.Int).Lsh(big.NewInt(1), 128))
	if err != nil {
		return nil, result{}, err
	}
	now := time.Now()
	template := x509.Certificate{SerialNumber: sn, Subject: pkix.Name{CommonName: "Sec Agent Personal"},
		IPAddresses: []net.IP{net.ParseIP(host), net.ParseIP("127.0.0.1")},
		NotBefore:   now.Add(-5 * time.Minute), NotAfter: now.Add(365 * 24 * time.Hour),
		KeyUsage: x509.KeyUsageDigitalSignature, ExtKeyUsage: []x509.ExtKeyUsage{x509.ExtKeyUsageServerAuth},
		BasicConstraintsValid: true}
	cert, err := x509.CreateCertificate(rand.Reader, &template, &template, &key.PublicKey, key)
	if err != nil {
		return nil, result{}, err
	}
	der, err := x509.MarshalPKCS8PrivateKey(key)
	if err != nil {
		return nil, result{}, err
	}
	secrets := result{Password: randomSecret(), Fingerprint: fmt.Sprintf("%X", sha256.Sum256(cert))}
	contents, err := json.Marshal(map[string]string{
		"cert.pem": string(pem.EncodeToMemory(&pem.Block{Type: "CERTIFICATE", Bytes: cert})),
		"key.pem":  string(pem.EncodeToMemory(&pem.Block{Type: "PRIVATE KEY", Bytes: der})),
		"password": secrets.Password})
	return contents, secrets, err
}

func deploy(ctx context.Context, r remote, s settings, image string) (result, error) {
	var input []byte
	var response result
	var err error
	if s.Bind != "127.0.0.1" {
		input, response, err = credentials(s.Host)
		if err != nil {
			return result{}, errors.New("无法生成 HTTPS 证书。")
		}
	}
	script := vars(s) + "image=" + quote(image) + "\n" + setupScript
	out, err := r.run(ctx, script, bytes.NewReader(input))
	if err != nil || out != "ok" {
		msg := map[string]string{
			"old":      "此发行镜像未包含 HTTPS 入口。请使用最新版个人镜像，或选择 127.0.0.1 隧道。",
			"occupied": "已存在安装目录或容器，未覆盖现有实例。",
			"bundle":   "发行包缺少必要文件或校验失败。请核对镜像来源。",
			"access":   "配置 HTTPS 访问保护失败，请检查 Docker 挂载权限。",
			"start":    "启动或健康检查未通过。请在服务器安装目录执行 bash manage.sh status 检查。请勿直接重复覆盖。",
		}[out]
		if msg == "" {
			msg = "安装中断。请检查 SSH 连接、工作目录权限和可用空间。"
		}
		return result{}, errors.New(msg)
	}
	response.URL = s.origin()
	return response, nil
}
