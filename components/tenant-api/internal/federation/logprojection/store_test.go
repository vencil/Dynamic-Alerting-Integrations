package logprojection

import (
	"context"
	"errors"
	"fmt"
	"strconv"
	"testing"

	corev1 "k8s.io/api/core/v1"
	apierrors "k8s.io/apimachinery/pkg/api/errors"
	metav1 "k8s.io/apimachinery/pkg/apis/meta/v1"
	"k8s.io/apimachinery/pkg/runtime"
	"k8s.io/client-go/kubernetes/fake"
	k8stesting "k8s.io/client-go/testing"
)

// casClient is a fake API server with the API server's optimistic
// concurrency (the fake clientset has none): an update whose
// resourceVersion is not the stored one is a Conflict, and every update
// moves the version.
func casClient(objs ...runtime.Object) *fake.Clientset {
	c := fake.NewClientset(objs...)
	c.PrependReactor("update", "configmaps", func(a k8stesting.Action) (bool, runtime.Object, error) {
		cm := a.(k8stesting.UpdateAction).GetObject().(*corev1.ConfigMap)
		cur, err := c.Tracker().Get(corev1.SchemeGroupVersion.WithResource("configmaps"), cm.Namespace, cm.Name)
		if err != nil {
			return true, nil, err
		}
		have := cur.(*corev1.ConfigMap).ResourceVersion
		if cm.ResourceVersion != have {
			return true, nil, apierrors.NewConflict(corev1.Resource("configmaps"), cm.Name,
				fmt.Errorf("resourceVersion %q, stored %q", cm.ResourceVersion, have))
		}
		n, _ := strconv.Atoi(have)
		cm.ResourceVersion = strconv.Itoa(n + 1)
		return false, nil, nil
	})
	return c
}

// The compare-and-swap: a Put over a version that another write replaced is
// refused, and that write stays.
func TestConfigMapStore_PutOverAStaleVersionIsRefused(t *testing.T) {
	t.Parallel()
	ctx := context.Background()
	client := casClient(&corev1.ConfigMap{ObjectMeta: metav1.ObjectMeta{Name: "out", Namespace: "vector", ResourceVersion: "1"}})
	s := &ConfigMapStore{Client: client, Namespace: "vector", Name: "out"}
	prev, err := s.Get(ctx)
	if err != nil {
		t.Fatal(err)
	}
	if prev.Config != nil || prev.Accounts != nil {
		t.Fatalf("an empty ConfigMap read as %+v", prev)
	}
	if err := s.Put(ctx, prev, Stored{Config: []byte("a\n"), Hash: "ha", Accounts: []byte("{}\n")}); err != nil {
		t.Fatal(err)
	}
	if err := s.Put(ctx, prev, Stored{Config: []byte("b\n"), Hash: "hb"}); !apierrors.IsConflict(errors.Unwrap(err)) {
		t.Fatalf("a put over a stale version: %v", err)
	}
	got, err := s.Get(ctx)
	if err != nil {
		t.Fatal(err)
	}
	if string(got.Config) != "a\n" || got.Hash != "ha" || string(got.Accounts) != "{}\n" {
		t.Errorf("got %+v", got)
	}
}

// Bytes counts what the API server counts against MaxBytes: every value in
// data and binaryData — a key this does not write included — and no key.
func TestConfigMapStore_BytesCountsTheWholeObjectAsTheAPIServerDoes(t *testing.T) {
	t.Parallel()
	ctx := context.Background()
	client := casClient(&corev1.ConfigMap{ObjectMeta: metav1.ObjectMeta{Name: "out", Namespace: "vector", ResourceVersion: "1"},
		Data: map[string]string{"extra": "12345"}, BinaryData: map[string][]byte{"bin": {1, 2, 3}}})
	s := &ConfigMapStore{Client: client, Namespace: "vector", Name: "out"}
	prev, err := s.Get(ctx)
	if err != nil {
		t.Fatal(err)
	}
	size, limit, err := s.Bytes(prev, Stored{Config: []byte("abcd"), Hash: "h", Accounts: []byte("{}")})
	if err != nil || size != 5+3+4+2 || limit != 1<<20 {
		t.Errorf("Bytes = %d, %d, %v", size, limit, err)
	}
	if _, _, err := s.Bytes(Stored{}, Stored{Config: []byte("a")}); err == nil {
		t.Error("Bytes with no version read reported a size")
	}
}
