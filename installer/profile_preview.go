//go:build !windows

package main

import "errors"

// The loopback UI test harness never persists passwords or user data.
func profilePath() string { return "" }
func protect(_, _ []byte, _ bool) ([]byte, error) {
	return nil, errors.New("Windows DPAPI unavailable")
}
