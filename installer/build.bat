@echo off
setlocal
cd /d "%~dp0"
go generate . || exit /b 1
go test ./... || exit /b 1
set "GOOS=windows"
set "GOARCH=amd64"
set "CGO_ENABLED=0"
go build -tags production,wv2runtime.error -trimpath -buildvcs=false -ldflags "-s -w -H=windowsgui" -o SecAgent-Setup.exe . || exit /b 1
certutil -hashfile SecAgent-Setup.exe SHA256
