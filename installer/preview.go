//go:build !windows

package main

import (
	"fmt"
	"net"
	"net/http"
	"time"
)

// Local browser harness used by the cross-platform UI regression tests.
func runDesktop(d *desktop) {
	l, err := net.Listen("tcp4", "127.0.0.1:0")
	if err != nil {
		panic(err)
	}
	d.addr = l.Addr().String()
	d.last.Store(time.Now().Unix())
	srv := http.Server{Handler: d, ReadHeaderTimeout: 8 * time.Second, IdleTimeout: 90 * time.Second}
	go func() {
		for range time.Tick(15 * time.Second) {
			if time.Now().Unix()-d.last.Load() > 120 && d.mu.TryLock() {
				d.close()
				d.mu.Unlock()
				srv.Close()
				return
			}
		}
	}()
	fmt.Println("http://" + d.addr + "/#" + d.token)
	if err := srv.Serve(l); err != nil && err != http.ErrServerClosed {
		panic(err)
	}
}
