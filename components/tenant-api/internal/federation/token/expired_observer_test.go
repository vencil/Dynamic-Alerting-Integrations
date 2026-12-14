package token

// The token history (#4828) learns of tokens that expired unrevoked from the
// store's own prune. These tests pin the four properties that keep that
// side channel off the revocation path:
//   - only records a COMMITTED write pruned are reported (a lost conflict
//     attempt pruned nothing — the collection is reset per attempt);
//   - nothing is reported for a write that failed;
//   - a panicking observer changes nothing a caller of put / revoke sees,
//     and the revocation event is emitted before the observer runs;
//   - the JSON-file test store explicitly does not support it.

import (
	"bytes"
	"context"
	"encoding/json"
	"errors"
	"fmt"
	"log/slog"
	"sync"
	"testing"
	"time"

	corev1 "k8s.io/api/core/v1"
	apierrors "k8s.io/apimachinery/pkg/api/errors"
	metav1 "k8s.io/apimachinery/pkg/apis/meta/v1"
	"k8s.io/apimachinery/pkg/runtime"
	"k8s.io/apimachinery/pkg/runtime/schema"
	"k8s.io/client-go/kubernetes"
	"k8s.io/client-go/kubernetes/fake"
	k8stesting "k8s.io/client-go/testing"
)

// seedStoreDoc writes doc straight into the store ConfigMap (bypassing
// put, whose own prune would drop an expired fixture before the test sees it).
func seedStoreDoc(t *testing.T, client kubernetes.Interface, doc *storeDoc) {
	t.Helper()
	ctx := context.Background()
	raw, err := json.Marshal(doc)
	if err != nil {
		t.Fatal(err)
	}
	cm, err := client.CoreV1().ConfigMaps(testCMNamespace).Get(ctx, testCMName, metav1.GetOptions{})
	if err != nil {
		t.Fatal(err)
	}
	cm.Data[cmKeyStore] = string(raw)
	if _, err := client.CoreV1().ConfigMaps(testCMNamespace).Update(ctx, cm, metav1.UpdateOptions{}); err != nil {
		t.Fatal(err)
	}
}

type observed struct {
	mu    sync.Mutex
	calls [][]Record
}

func (o *observed) fn(recs []Record) {
	o.mu.Lock()
	defer o.mu.Unlock()
	o.calls = append(o.calls, append([]Record(nil), recs...))
}

func (o *observed) ids() []string {
	o.mu.Lock()
	defer o.mu.Unlock()
	var out []string
	for _, c := range o.calls {
		for _, r := range c {
			out = append(out, r.TokenID)
		}
	}
	return out
}

func TestConfigMapStore_ReportsExpiredAfterCommit(t *testing.T) {
	t.Parallel()
	st, client := newFakeConfigMapStore(t)
	now := time.Now()
	seedStoreDoc(t, client, &storeDoc{SchemaVersion: storeSchemaVersion, Records: []Record{
		{TokenID: "ftk_0d", TenantID: "tenant-a", IssuedAt: now.Add(-5 * time.Hour), ExpiresAt: now.Add(-time.Hour)},
		{TokenID: "ftk_11", TenantID: "tenant-a", IssuedAt: now, ExpiresAt: now.Add(time.Hour)},
	}})
	var o observed
	st.(*configMapStore).SetExpiredObserver(o.fn)

	if err := st.put(Record{TokenID: "ftk_4e", TenantID: "tenant-b", IssuedAt: now, ExpiresAt: now.Add(time.Hour)}); err != nil {
		t.Fatalf("put: %v", err)
	}
	if got := o.ids(); len(got) != 1 || got[0] != "ftk_0d" {
		t.Fatalf("observer got %v, want exactly [ftk_0d]", got)
	}
	// The next write prunes nothing more: the expired record is gone.
	if _, err := st.revoke("ftk_11", now.Add(time.Hour)); err != nil {
		t.Fatalf("revoke: %v", err)
	}
	if got := o.ids(); len(got) != 1 {
		t.Fatalf("observer got %v after a write that pruned nothing, want still [ftk_0d]", got)
	}
}

func TestConfigMapStore_NoExpiredReportOnFailedWrite(t *testing.T) {
	t.Parallel()
	st, client := newFakeConfigMapStore(t)
	now := time.Now()
	recs := []Record{{TokenID: "ftk_0d", TenantID: "tenant-a", IssuedAt: now.Add(-5 * time.Hour), ExpiresAt: now.Add(-time.Hour)}}
	for i := 0; i < maxTokensPerTenant; i++ {
		recs = append(recs, Record{TokenID: fmt.Sprintf("ftk_f%x", i), TenantID: "tenant-full", IssuedAt: now, ExpiresAt: now.Add(time.Hour)})
	}
	seedStoreDoc(t, client, &storeDoc{SchemaVersion: storeSchemaVersion, Records: recs})
	var o observed
	st.(*configMapStore).SetExpiredObserver(o.fn)

	err := st.put(Record{TokenID: "ftk_0e", TenantID: "tenant-full", IssuedAt: now, ExpiresAt: now.Add(time.Hour)})
	if !errors.Is(err, ErrTokenLimitReached) {
		t.Fatalf("put over the cap = %v, want ErrTokenLimitReached", err)
	}
	if got := o.ids(); len(got) != 0 {
		t.Fatalf("a refused write reported %v as expired; nothing was committed", got)
	}
}

// One attempt loses a conflict to another replica that has ALREADY pruned the
// expired record. The retry sees no expired record, so nothing may be
// reported: what the losing attempt collected must not leak into the result.
func TestConfigMapStore_ExpiredCollectionResetsPerAttempt(t *testing.T) {
	t.Parallel()
	now := time.Now()
	cm := &corev1.ConfigMap{ObjectMeta: metav1.ObjectMeta{Name: testCMName, Namespace: testCMNamespace}, Data: map[string]string{}}
	client := fake.NewSimpleClientset(cm)
	stIface, err := NewConfigMapStore(client, testCMNamespace, testCMName)
	if err != nil {
		t.Fatal(err)
	}
	st := stIface.(*configMapStore)
	seedStoreDoc(t, client, &storeDoc{SchemaVersion: storeSchemaVersion, Records: []Record{
		{TokenID: "ftk_0d", TenantID: "tenant-a", IssuedAt: now.Add(-5 * time.Hour), ExpiresAt: now.Add(-time.Hour)},
	}})
	var o observed
	st.SetExpiredObserver(o.fn)

	gvr := schema.GroupVersionResource{Version: "v1", Resource: "configmaps"}
	var once sync.Once
	updates := 0
	client.PrependReactor("update", "configmaps", func(k8stesting.Action) (bool, runtime.Object, error) {
		updates++
		conflicted := false
		once.Do(func() {
			// The other replica's write lands first and prunes ftk_0d.
			raw, _ := json.Marshal(&storeDoc{SchemaVersion: storeSchemaVersion})
			won := cm.DeepCopy()
			won.Data = map[string]string{cmKeyStore: string(raw)}
			if err := client.Tracker().Update(gvr, won, testCMNamespace); err != nil {
				t.Errorf("tracker update: %v", err)
			}
			conflicted = true
		})
		if conflicted {
			return true, nil, apierrors.NewConflict(schema.GroupResource{Resource: "configmaps"}, testCMName, errors.New("lost the race"))
		}
		return false, nil, nil
	})

	if _, err := st.revoke("ftk_a1", now.Add(time.Hour)); err != nil {
		t.Fatalf("revoke: %v", err)
	}
	if updates < 2 {
		t.Fatalf("the write was attempted %d times; the test needs a conflict and a retry", updates)
	}
	if got := o.ids(); len(got) != 0 {
		t.Fatalf("observer got %v: the losing attempt's prune leaked into the committed result", got)
	}
}

// A panicking observer must leave put and revoke exactly as they are: the
// same return values, the token in revoked.txt, and the revocation event —
// emitted BEFORE the observer ran.
func TestConfigMapStore_ExpiredObserverPanicChangesNothing(t *testing.T) {
	t.Parallel()
	st, client := newFakeConfigMapStore(t)
	cs := st.(*configMapStore)
	var buf bytes.Buffer
	var mu sync.Mutex
	cs.logger = slog.New(slog.NewJSONHandler(lockedWriter{&buf, &mu}, nil))
	now := time.Now()
	seedStoreDoc(t, client, &storeDoc{SchemaVersion: storeSchemaVersion, Records: []Record{
		{TokenID: "ftk_0d", TenantID: "tenant-a", IssuedAt: now.Add(-5 * time.Hour), ExpiresAt: now.Add(-time.Hour)},
		{TokenID: "ftk_11", TenantID: "tenant-a", IssuedAt: now, ExpiresAt: now.Add(time.Hour)},
	}})
	eventBeforeObserver := false
	cs.SetExpiredObserver(func([]Record) {
		mu.Lock()
		eventBeforeObserver = len(decodeRevocationEvents(t, &buf)) == 1
		mu.Unlock()
		panic("history exploded")
	})

	found, err := st.revoke("ftk_11", now.Add(time.Hour))
	if err != nil || !found {
		t.Fatalf("revoke = (%v, %v), want (true, nil) whatever the observer does", found, err)
	}
	if !eventBeforeObserver {
		t.Error("the revocation event was not emitted before the observer ran")
	}
	cm, err := client.CoreV1().ConfigMaps(testCMNamespace).Get(context.Background(), testCMName, metav1.GetOptions{})
	if err != nil {
		t.Fatal(err)
	}
	if cm.Data[cmKeyRevoked] != "ftk_11\n" {
		t.Errorf("revoked.txt = %q, want the revoked token", cm.Data[cmKeyRevoked])
	}

	// put after a panic: still nil, record persisted.
	seedStoreDoc(t, client, &storeDoc{SchemaVersion: storeSchemaVersion, Records: []Record{
		{TokenID: "ftk_0d2", TenantID: "tenant-a", IssuedAt: now.Add(-5 * time.Hour), ExpiresAt: now.Add(-time.Hour)},
	}, Revoked: []revokedEntry{{TokenID: "ftk_11", ExpiresAt: now.Add(time.Hour)}}})
	if err := st.put(Record{TokenID: "ftk_4e", TenantID: "tenant-a", IssuedAt: now, ExpiresAt: now.Add(time.Hour)}); err != nil {
		t.Fatalf("put = %v, want nil whatever the observer does", err)
	}
	if _, ok, _ := st.get("ftk_4e"); !ok {
		t.Error("put's record is missing")
	}
}

type lockedWriter struct {
	b  *bytes.Buffer
	mu *sync.Mutex
}

func (w lockedWriter) Write(p []byte) (int, error) {
	w.mu.Lock()
	defer w.mu.Unlock()
	return w.b.Write(p)
}

func TestJSONStore_DoesNotSupportExpiredObserver(t *testing.T) {
	t.Parallel()
	m := &Manager{store: &store{recs: map[string]Record{}}}
	if m.SetExpiredObserver(func([]Record) {}) {
		t.Fatal("the JSON-file store claims to report expired records; RecordStore documents that it does not")
	}
}
