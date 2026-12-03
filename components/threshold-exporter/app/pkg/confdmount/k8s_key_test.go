package confdmount

import (
	"math/rand"
	"strings"
	"testing"

	"k8s.io/apimachinery/pkg/util/validation"
)

// Every key the encoder produces is one Kubernetes accepts — asked of the
// API server's own validator (validation.IsConfigMapKey, the function
// `kubectl create configmap` and ValidateConfigMap call), not of a copy of
// its rules. In particular a `..` INSIDE a key is legal (only a key that is
// `.`, `..` or starts with `..` is not: hasChDirPrefix), which the whole
// encoding rests on.
func TestEncodedKeysAreConfigMapKeys(t *testing.T) {
	t.Parallel()
	fixed := []string{
		"finance/us/_defaults.yaml", "a/b/c/d/e/f.yaml", "x.yaml",
		"team-a/db_b.v2.yml", strings.Repeat("a", 120) + "/" + strings.Repeat("b", 125) + ".yaml",
	}
	for _, rel := range fixed {
		key, err := EncodeKey(rel)
		if err != nil {
			t.Fatalf("EncodeKey(%q): %v", rel, err)
		}
		if errs := validation.IsConfigMapKey(key); len(errs) > 0 {
			t.Errorf("key %q of %q refused by Kubernetes: %v", key, rel, errs)
		}
	}
	r := rand.New(rand.NewSource(253))
	alpha := "aZ09-_."
	accepted := 0
	for range 20000 {
		var segs []string
		for range 1 + r.Intn(5) {
			var b strings.Builder
			for range 1 + r.Intn(60) {
				b.WriteByte(alpha[r.Intn(len(alpha))])
			}
			segs = append(segs, b.String())
		}
		key, err := EncodeKey(strings.Join(segs, "/"))
		if err != nil {
			continue
		}
		accepted++
		if errs := validation.IsConfigMapKey(key); len(errs) > 0 {
			t.Fatalf("key %q refused by Kubernetes: %v", key, errs)
		}
	}
	if accepted < 1000 {
		t.Fatalf("only %d random paths encoded: the generator no longer exercises the encoder", accepted)
	}
}
