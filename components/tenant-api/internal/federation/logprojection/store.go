package logprojection

import (
	"context"
	"fmt"
	"time"

	corev1 "k8s.io/api/core/v1"
	metav1 "k8s.io/apimachinery/pkg/apis/meta/v1"
	"k8s.io/client-go/kubernetes"
)

// The keys of the output ConfigMap. Vector mounts the ConfigMap as a
// directory and loads ConfigKey; AccountsKey is the runner's record, and
// HashAnnotation names the config the data hold.
const (
	ConfigKey      = "vector.yaml"
	AccountsKey    = "accounts.json"
	HashAnnotation = "dynamic-alerting.io/log-projection-config-hash"
)

// ConfigMapStore is the output as one ConfigMap that already exists (the
// chart creates it without data; this writes only its data and one
// annotation, so labels and the annotations Helm owns stay). Each Put is an
// Update over the resourceVersion Get read: the API server refuses it when
// anything wrote the object since, so a second runner — a rollout that
// overlaps — cannot interleave its result with this one's.
type ConfigMapStore struct {
	Client    kubernetes.Interface
	Namespace string
	Name      string
	// Timeout bounds each API call (default 30s).
	Timeout time.Duration
}

func (s *ConfigMapStore) timeout() time.Duration {
	if s.Timeout > 0 {
		return s.Timeout
	}
	return 30 * time.Second
}

// Get reads the ConfigMap. A missing ConfigMap is an error, not "empty": the
// chart creates it, so its absence is a wrong name or namespace, and an
// output that is not the one Vector mounts must not be written to.
func (s *ConfigMapStore) Get(ctx context.Context) (Stored, error) {
	cctx, cancel := context.WithTimeout(ctx, s.timeout())
	defer cancel()
	cm, err := s.Client.CoreV1().ConfigMaps(s.Namespace).Get(cctx, s.Name, metav1.GetOptions{})
	if err != nil {
		return Stored{}, fmt.Errorf("get ConfigMap %s/%s: %w", s.Namespace, s.Name, err)
	}
	st := Stored{handle: cm}
	if v, ok := cm.Data[ConfigKey]; ok {
		st.Config = []byte(v)
		st.Hash = cm.Annotations[HashAnnotation]
	}
	if v, ok := cm.Data[AccountsKey]; ok {
		st.Accounts = []byte(v)
	}
	return st, nil
}

// MaxBytes is the most one ConfigMap may hold: the API server adds up the
// values of data and binaryData (not the keys) and refuses an object over
// 1 MiB (ValidateConfigMap, core.MaxSecretSize). An Update over it is
// refused on every run, whatever is retried.
const MaxBytes = 1 << 20

// Bytes is what the ConfigMap would hold, counted as the API server counts
// it, with next written over prev — keys this does not write included —
// and the most it may hold.
func (s *ConfigMapStore) Bytes(prev, next Stored) (size, limit int, err error) {
	cm, err := s.object(prev, next)
	if err != nil {
		return 0, MaxBytes, err
	}
	for _, v := range cm.Data {
		size += len(v)
	}
	for _, v := range cm.BinaryData {
		size += len(v)
	}
	return size, MaxBytes, nil
}

// Put writes next over prev, the version Get read.
func (s *ConfigMapStore) Put(ctx context.Context, prev, next Stored) error {
	cm, err := s.object(prev, next)
	if err != nil {
		return err
	}
	cctx, cancel := context.WithTimeout(ctx, s.timeout())
	defer cancel()
	if _, err := s.Client.CoreV1().ConfigMaps(s.Namespace).Update(cctx, cm, metav1.UpdateOptions{}); err != nil {
		return fmt.Errorf("update ConfigMap %s/%s: %w", s.Namespace, s.Name, err)
	}
	return nil
}

// object is prev's ConfigMap with next written into it: what Put sends.
func (s *ConfigMapStore) object(prev, next Stored) (*corev1.ConfigMap, error) {
	old, ok := prev.handle.(*corev1.ConfigMap)
	if !ok || old == nil {
		return nil, fmt.Errorf("ConfigMap %s/%s: no version read to write over", s.Namespace, s.Name)
	}
	cm := old.DeepCopy()
	if cm.Data == nil {
		cm.Data = map[string]string{}
	}
	cm.Data[ConfigKey] = string(next.Config)
	if next.Accounts != nil {
		cm.Data[AccountsKey] = string(next.Accounts)
	}
	if cm.Annotations == nil {
		cm.Annotations = map[string]string{}
	}
	cm.Annotations[HashAnnotation] = next.Hash
	return cm, nil
}
