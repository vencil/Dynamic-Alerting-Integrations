package handler

import (
	"errors"
	"strings"
	"testing"
	"time"

	"github.com/vencil/tenant-api/internal/boundedcall"
	cfg "github.com/vencil/threshold-exporter/pkg/config"
)

// TestReadRootPlatform: load's own error comes back as it is; the bound's
// says what was being read and still matches its boundedcall sentinel —
// timed out, then stuck while the first read stays blocked, then panicked.
func TestReadRootPlatform(t *testing.T) {
	t.Parallel()
	loadErr := errors.New("walk failed")
	if _, err := readRootPlatform(&boundedcall.Guard{}, t.TempDir(), func(string) (cfg.RootPlatform, error) {
		return cfg.RootPlatform{}, loadErr
	}); err != loadErr {
		t.Fatalf("load error: %v, want it unchanged", err)
	}

	guard := &boundedcall.Guard{Timeout: 10 * time.Millisecond}
	release := make(chan struct{})
	t.Cleanup(func() { close(release) })
	blocked := func(string) (cfg.RootPlatform, error) { <-release; return cfg.RootPlatform{}, nil }
	for _, want := range []error{boundedcall.ErrTimedOut, boundedcall.ErrStuck} {
		_, err := readRootPlatform(guard, t.TempDir(), blocked)
		if !errors.Is(err, want) || !strings.HasPrefix(err.Error(), "reading the conf.d root platform files: ") {
			t.Fatalf("blocked read: %v, want %v under the read's prefix", err, want)
		}
	}

	if _, err := readRootPlatform(&boundedcall.Guard{}, t.TempDir(), func(string) (cfg.RootPlatform, error) {
		panic("boom")
	}); !errors.Is(err, boundedcall.ErrPanicked) {
		t.Fatalf("panicking read: %v, want ErrPanicked", err)
	}
}
