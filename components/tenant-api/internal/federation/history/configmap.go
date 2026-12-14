package history

import (
	"context"
	"encoding/json"
	"fmt"
	"strings"
	"time"

	corev1 "k8s.io/api/core/v1"
	apierrors "k8s.io/apimachinery/pkg/api/errors"
	metav1 "k8s.io/apimachinery/pkg/apis/meta/v1"
	"k8s.io/client-go/kubernetes"
	"k8s.io/client-go/util/retry"
)

// schemaVersion tags the document in the history ConfigMap. As with the
// token store, a binary that reads a NEWER version refuses to write it back,
// so a rolling update cannot drop fields a newer replica added.
const schemaVersion = "v1"

// cmKey is the one runtime key tenant-api writes. The Helm chart pre-creates
// the ConfigMap with no data and never templates this key.
const cmKey = "history.json"

// k8sCallTimeout bounds one ConfigMap call when the caller's context has no
// shorter deadline.
const k8sCallTimeout = 10 * time.Second

// maxDocBytes is the most the history document may take. A ConfigMap holds
// at most 1 MiB (data and metadata together); this leaves the rest for the
// object's metadata, and fitBytes trims to it whatever the count caps allow.
const maxDocBytes = 900 * 1024

// doc is the JSON document under cmKey.
type doc struct {
	SchemaVersion string  `json:"schema_version"`
	Entries       []Entry `json:"entries"`
}

func parseDoc(raw string) (*doc, error) {
	d := &doc{SchemaVersion: schemaVersion}
	if strings.TrimSpace(raw) == "" {
		return d, nil
	}
	if err := json.Unmarshal([]byte(raw), d); err != nil {
		return nil, fmt.Errorf("parse %s: %w", cmKey, err)
	}
	if d.SchemaVersion == "" {
		d.SchemaVersion = schemaVersion
	}
	return d, nil
}

// ConfigMapStore is the production Store: one ConfigMap, separate from the
// token store, read and written by tenant-api only (gateway and reconciler
// do not mount it).
//
// It is opened lazily: the constructor makes no API call, so a missing
// ConfigMap or missing RBAC never stops tenant-api from starting. Each call
// maps a NotFound or Forbidden answer to ErrUnavailable.
type ConfigMapStore struct {
	client    kubernetes.Interface
	namespace string
	name      string
	limits    Limits
	metrics   *Metrics
	now       func() time.Time
	maxBytes  int // maxDocBytes; tests lower it
}

// NewConfigMapStore returns the store over namespace/name. m receives the
// cap-eviction counts; nil counts into the process-wide Metrics.
func NewConfigMapStore(client kubernetes.Interface, namespace, name string, lim Limits, m *Metrics) *ConfigMapStore {
	return &ConfigMapStore{client: client, namespace: namespace, name: name, limits: lim.normalized(), metrics: m, now: time.Now, maxBytes: maxDocBytes}
}

// unavailable maps the two answers that mean "this deployment has no usable
// history" to ErrUnavailable; every other error is returned as is.
func (s *ConfigMapStore) unavailable(err error) error {
	if apierrors.IsNotFound(err) || apierrors.IsForbidden(err) {
		return fmt.Errorf("%w (%s/%s: %v)", ErrUnavailable, s.namespace, s.name, err)
	}
	return err
}

func (s *ConfigMapStore) load(ctx context.Context) (*corev1.ConfigMap, *doc, error) {
	cm, err := s.client.CoreV1().ConfigMaps(s.namespace).Get(ctx, s.name, metav1.GetOptions{})
	if err != nil {
		return nil, nil, s.unavailable(err)
	}
	d, err := parseDoc(cm.Data[cmKey])
	if err != nil {
		return nil, nil, err
	}
	return cm, d, nil
}

// Append merges entries under RetryOnConflict. The eviction counts are
// re-derived on every attempt and counted only once an update has landed —
// an attempt that lost a conflict evicted nothing.
//
// A document this binary cannot parse is NOT overwritten (the error is
// returned and counted by the Recorder): an unreadable history is left for a
// human rather than silently reset.
func (s *ConfigMapStore) Append(ctx context.Context, entries []Entry) error {
	if len(entries) == 0 {
		return nil
	}
	var drops dropCounts
	err := retry.RetryOnConflict(retry.DefaultRetry, func() error {
		drops = dropCounts{} // reset per attempt — RetryOnConflict may re-run this closure
		cctx, cancel := context.WithTimeout(ctx, k8sCallTimeout)
		defer cancel()
		cm, d, err := s.load(cctx)
		if err != nil {
			return err
		}
		if d.SchemaVersion != schemaVersion {
			return fmt.Errorf("federation history: schema %q is newer than this binary supports (%q); refusing to write",
				d.SchemaVersion, schemaVersion)
		}
		merged, dc := merge(d.Entries, entries, s.now(), s.limits)
		d.Entries = merged
		raw, err := json.Marshal(d)
		if err != nil {
			return err
		}
		// Sizing entry by entry only when the whole document is over budget:
		// the usual write marshals once.
		if len(raw) > s.maxBytes {
			var bc dropCounts
			d.Entries, bc = fitBytes(merged, s.maxBytes)
			dc.revoked += bc.revoked
			dc.expired += bc.expired
			if raw, err = json.Marshal(d); err != nil {
				return err
			}
		}
		if cm.Data == nil {
			cm.Data = map[string]string{}
		}
		cm.Data[cmKey] = string(raw)
		if _, err := s.client.CoreV1().ConfigMaps(s.namespace).Update(cctx, cm, metav1.UpdateOptions{}); err != nil {
			return s.unavailable(err)
		}
		drops = dc
		return nil
	})
	if err != nil {
		return err
	}
	metricsOr(s.metrics).addDropped(drops)
	return nil
}

// List returns tenantID's entries within the retention, newest first.
func (s *ConfigMapStore) List(ctx context.Context, tenantID string) ([]Entry, error) {
	cctx, cancel := context.WithTimeout(ctx, k8sCallTimeout)
	defer cancel()
	_, d, err := s.load(cctx)
	if err != nil {
		return nil, err
	}
	return forTenant(d.Entries, tenantID, s.now(), s.limits), nil
}
