// Package tokentest builds a token.Manager for tests: a generated signing key
// and the production ConfigMap store over a fake clientset whose store
// ConfigMap is pre-created, as the Helm chart does in a cluster.
package tokentest

import (
	"crypto/rand"
	"crypto/rsa"
	"testing"
	"time"

	corev1 "k8s.io/api/core/v1"
	metav1 "k8s.io/apimachinery/pkg/apis/meta/v1"
	"k8s.io/client-go/kubernetes/fake"

	"github.com/vencil/tenant-api/internal/federation/token"
)

// The store ConfigMap in the fake clientset NewManager builds.
const (
	namespace     = "monitoring"
	configMapName = "tenant-federation-store"
)

// NewManager returns a token.Manager with a one-hour TTL, signing with a fresh
// 2048-bit RSA key and keeping its Records in a ConfigMapStore over a fake
// clientset.
func NewManager(t testing.TB) *token.Manager {
	t.Helper()
	key, err := rsa.GenerateKey(rand.Reader, 2048)
	if err != nil {
		t.Fatalf("generate key: %v", err)
	}
	client := fake.NewSimpleClientset(&corev1.ConfigMap{
		ObjectMeta: metav1.ObjectMeta{Name: configMapName, Namespace: namespace},
		Data:       map[string]string{},
	})
	st, err := token.NewConfigMapStore(client, namespace, configMapName)
	if err != nil {
		t.Fatalf("token.NewConfigMapStore: %v", err)
	}
	return token.NewManagerWithKey(key, st, time.Hour)
}
