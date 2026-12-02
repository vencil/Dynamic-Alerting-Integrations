package confdmount

import (
	"fmt"
	"os"
	"path/filepath"
	"strings"
	"testing"
)

// BenchmarkMaterializeUnchanged is the per-tick cost of decode mode on a
// mount that did not change — what every watch tick pays once
// thresholdConfig.pathEncoded is on: one read of every key, nothing written.
// 1000 flat keys of ~800 bytes (a ConfigMap near its 1 MiB limit).
func BenchmarkMaterializeUnchanged(b *testing.B) {
	src, dst := b.TempDir(), filepath.Join(b.TempDir(), "d")
	gen := filepath.Join(src, "..g1")
	if err := os.Mkdir(gen, 0o755); err != nil {
		b.Fatal(err)
	}
	for i := range 1000 {
		k := fmt.Sprintf("t-%04d.yaml", i)
		if err := os.WriteFile(filepath.Join(gen, k), []byte(strings.Repeat("x", 780)), 0o644); err != nil {
			b.Fatal(err)
		}
		if err := os.Symlink(filepath.Join("..data", k), filepath.Join(src, k)); err != nil {
			b.Fatal(err)
		}
	}
	if err := os.Symlink("..g1", filepath.Join(src, "..data")); err != nil {
		b.Fatal(err)
	}
	if _, err := Materialize(src, dst); err != nil {
		b.Fatal(err)
	}
	b.ResetTimer()
	for range b.N {
		res, err := Materialize(src, dst)
		if err != nil || res.Changed() {
			b.Fatalf("%+v %v", res, err)
		}
	}
}
