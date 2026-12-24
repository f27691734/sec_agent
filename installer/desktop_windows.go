package main

import (
	"context"
	"os"
	"path/filepath"

	"github.com/wailsapp/wails/v2"
	"github.com/wailsapp/wails/v2/pkg/options"
	"github.com/wailsapp/wails/v2/pkg/options/assetserver"
	"github.com/wailsapp/wails/v2/pkg/options/windows"
	"github.com/wailsapp/wails/v2/pkg/runtime"
)

// WebView2 serves the UI and API in-process. The SSH tunnel, if requested,
// remains open while the window is minimised.
func runDesktop(d *desktop) {
	d.addr = nativeHost
	messages := windows.DefaultMessages()
	messages.Error = "SecLens 安装器"
	messages.ContactAdmin = "请通过公司软件中心安装或更新 Microsoft Edge WebView2 运行时，再打开 SecLens 安装器。"
	messages.Webview2NotInstalled = "未找到可用的 Microsoft Edge WebView2 运行时。"
	var profile string
	if dir, err := os.UserCacheDir(); err == nil {
		profile = filepath.Join(dir, "SecAgent", "Installer", "WebView2")
	}
	// Keep the native Windows 11 corner clipping and shadow. WebView2 draws
	// the single grey outline, so suppress the extra DWM border on both focus states.
	const dwmColorNone = -2 // DWMWA_COLOR_NONE (0xFFFFFFFE as int32)
	err := wails.Run(&options.App{
		Title: "SecLens · 个人版安装",
		Width: 1060, Height: 732, MinWidth: 660, MinHeight: 520,
		Frameless:                        true,
		BackgroundColour:                 options.NewRGB(251, 251, 250),
		EnableFraudulentWebsiteDetection: true,
		AssetServer:                      &assetserver.Options{Handler: d},
		Windows: &windows.Options{
			Theme: windows.Light,
			CustomTheme: &windows.ThemeSettings{
				LightModeBorder:         dwmColorNone,
				LightModeBorderInactive: dwmColorNone,
			},
			WebviewUserDataPath: profile,
			Messages:            messages,
		},
		OnBeforeClose: d.confirmClose,
		OnShutdown: func(context.Context) {
			if d.mu.TryLock() {
				d.close()
				d.mu.Unlock()
			}
		},
	})
	if err != nil {
		os.Exit(1)
	}
}

func (d *desktop) confirmClose(ctx context.Context) bool {
	message := ""
	if d.stage.Load() == 3 {
		message = "正在卸载，退出可能导致部分文件未清理。确定退出吗？"
	} else if d.stage.Load() != 0 {
		message = "正在安装，退出会中断传输或部署。确定退出吗？"
	} else if d.mu.TryLock() {
		if d.listener != nil {
			message = "退出后将断开 SSH 隧道，服务器上的服务仍会运行。可以最小化窗口保持连接。确定退出吗？"
		}
		d.mu.Unlock()
	}
	if message == "" {
		return false
	}
	choice, err := runtime.MessageDialog(ctx, runtime.MessageDialogOptions{
		Type: runtime.QuestionDialog, Title: "退出 SecLens 安装器", Message: message, DefaultButton: "No",
	})
	return err == nil && choice != "Yes"
}
