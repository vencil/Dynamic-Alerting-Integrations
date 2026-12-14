package history

import (
	"bytes"
	"context"
	"encoding/json"
	"errors"
	"log/slog"
	"strings"
	"sync"
	"testing"
	"time"

	corev1 "k8s.io/api/core/v1"
	apierrors "k8s.io/apimachinery/pkg/api/errors"
	metav1 "k8s.io/apimachinery/pkg/apis/meta/v1"
	"k8s.io/apimachinery/pkg/runtime"
	"k8s.io/apimachinery/pkg/runtime/schema"
	"k8s.io/client-go/kubernetes/fake"
	k8stesting "k8s.io/client-go/testing"

	"github.com/vencil/tenant-api/internal/federation/token"
)

var t0 = time.Date(2026, 12, 10, 12, 0, 0, 0, time.UTC)

func entry(id, tenant string, reason EndReason, ended time.Time) Entry {
	return Entry{TokenID: id, TenantID: tenant, Capability: "metrics", EndedAt: ended, EndReason: reason}
}

func ids(es []Entry) []string {
	out := make([]string, 0, len(es))
	for _, e := range es {
		out = append(out, e.TokenID+":"+string(e.EndReason))
	}
	return out
}

func TestMerge_RevokedWinsDedup(t *testing.T) {
	t.Parallel()
	lim := DefaultLimits()
	got, _ := merge(nil, []Entry{entry("ftk_1", "a", ReasonExpired, t0)}, t0, lim)
	got, _ = merge(got, []Entry{entry("ftk_1", "a", ReasonRevoked, t0.Add(-time.Minute))}, t0, lim)
	if s := strings.Join(ids(got), ","); s != "ftk_1:revoked" {
		t.Fatalf("revoked after expired = %s, want the revoked entry to replace it", s)
	}
	got, _ = merge(got, []Entry{entry("ftk_1", "a", ReasonExpired, t0)}, t0, lim)
	if s := strings.Join(ids(got), ","); s != "ftk_1:revoked" {
		t.Fatalf("expired after revoked = %s, want the revoked entry kept", s)
	}
	got, _ = merge(got, []Entry{entry("ftk_1", "a", ReasonRevoked, t0.Add(time.Minute))}, t0, lim)
	if len(got) != 1 || !got[0].EndedAt.Equal(t0.Add(-time.Minute)) {
		t.Fatalf("a duplicate revocation replaced the first: %+v", got)
	}
}

// The two kinds have separate caps: however many tokens expire, no
// revocation is evicted to make room for them.
func TestMerge_SeparateCaps(t *testing.T) {
	t.Parallel()
	lim := Limits{Retention: 7 * 24 * time.Hour, MaxRevoked: 2, MaxExpired: 2}
	got, drops := merge(nil, []Entry{
		entry("ftk_r1", "a", ReasonRevoked, t0.Add(-3*time.Hour)),
		entry("ftk_r2", "a", ReasonRevoked, t0.Add(-2*time.Hour)),
	}, t0, lim)
	if drops != (dropCounts{}) {
		t.Fatalf("drops = %+v, want none", drops)
	}
	var expired []Entry
	for i, id := range []string{"ftk_e1", "ftk_e2", "ftk_e3", "ftk_e4", "ftk_e5"} {
		expired = append(expired, entry(id, "a", ReasonExpired, t0.Add(-time.Duration(i)*time.Minute)))
	}
	got, drops = merge(got, expired, t0, lim)
	if s := strings.Join(ids(got), ","); s != "ftk_e1:expired,ftk_e2:expired,ftk_r2:revoked,ftk_r1:revoked" {
		t.Fatalf("after 5 expiries = %s, want both revocations kept and the 2 newest expiries", s)
	}
	if drops != (dropCounts{expired: 3}) {
		t.Fatalf("drops = %+v, want 3 expired, 0 revoked", drops)
	}
	got, drops = merge(got, []Entry{entry("ftk_r3", "a", ReasonRevoked, t0)}, t0, lim)
	if s := strings.Join(ids(got), ","); s != "ftk_e1:expired,ftk_r3:revoked,ftk_e2:expired,ftk_r2:revoked" { // ftk_e1 and ftk_r3 tie on ended_at; token_id breaks it
		t.Fatalf("after a 3rd revocation = %s, want the oldest revocation evicted, expiries untouched", s)
	}
	if drops != (dropCounts{revoked: 1}) {
		t.Fatalf("drops = %+v, want 1 revoked", drops)
	}
}

func TestMerge_RetentionAgesOutUncounted(t *testing.T) {
	t.Parallel()
	lim := Limits{Retention: 7 * 24 * time.Hour, MaxRevoked: 10, MaxExpired: 10}
	got, drops := merge(nil, []Entry{
		entry("ftk_old", "a", ReasonRevoked, t0.Add(-7*24*time.Hour-time.Second)),
		entry("ftk_edge", "a", ReasonRevoked, t0.Add(-7*24*time.Hour)),
		entry("ftk_new", "a", ReasonExpired, t0),
	}, t0, lim)
	if s := strings.Join(ids(got), ","); s != "ftk_new:expired,ftk_edge:revoked" {
		t.Fatalf("got %s, want the entry older than 7 days dropped", s)
	}
	if drops != (dropCounts{}) {
		t.Fatalf("ageing out was counted as a drop: %+v", drops)
	}
}

func TestForTenant_NewestFirstAndFiltered(t *testing.T) {
	t.Parallel()
	es := []Entry{
		entry("ftk_1", "a", ReasonExpired, t0.Add(-2*time.Hour)),
		entry("ftk_2", "b", ReasonRevoked, t0.Add(-time.Hour)),
		entry("ftk_3", "a", ReasonRevoked, t0.Add(-time.Minute)),
		entry("ftk_4", "a", ReasonRevoked, t0.Add(-8*24*time.Hour)),
	}
	got := forTenant(es, "a", t0, DefaultLimits())
	if s := strings.Join(ids(got), ","); s != "ftk_3:revoked,ftk_1:expired" {
		t.Fatalf("got %s", s)
	}
}

func TestEntriesFromRecords(t *testing.T) {
	t.Parallel()
	r := token.Record{TokenID: "ftk_1", TenantID: "a", IssuedBy: "ops@x", Description: "secret label",
		Capability: token.CapLogs, AccountID: 7, IssuedAt: t0.Add(-time.Hour), ExpiresAt: t0.Add(time.Hour)}
	rv := Revoked(r, "admin@x", t0)
	if rv.EndReason != ReasonRevoked || rv.RevokedBy != "admin@x" || !rv.EndedAt.Equal(t0) || rv.AccountID != 7 || rv.Capability != "logs" {
		t.Errorf("Revoked = %+v", rv)
	}
	ex := Expired([]token.Record{{TokenID: "ftk_2", TenantID: "a", AccountID: 9, ExpiresAt: t0}})[0]
	if ex.EndReason != ReasonExpired || !ex.EndedAt.Equal(t0) || ex.Capability != "metrics" || ex.AccountID != 0 || ex.RevokedBy != "" {
		t.Errorf("Expired = %+v", ex)
	}
	raw, _ := json.Marshal(rv)
	if strings.Contains(string(raw), "secret label") || strings.Contains(string(raw), "description") {
		t.Errorf("an entry carries the description: %s", raw)
	}
}

// ── ConfigMapStore ─────────────────────────────────────────────────────

const (
	testNS   = "monitoring"
	testName = "tenant-federation-history"
)

func newCMStore(t *testing.T, data map[string]string, lim Limits) (*ConfigMapStore, *fake.Clientset, *Metrics) {
	t.Helper()
	cm := &corev1.ConfigMap{ObjectMeta: metav1.ObjectMeta{Name: testName, Namespace: testNS}, Data: data}
	client := fake.NewSimpleClientset(cm)
	m := &Metrics{}
	s := NewConfigMapStore(client, testNS, testName, lim, m)
	s.now = func() time.Time { return t0 }
	return s, client, m
}

func TestConfigMapStore_AppendListRoundTrip(t *testing.T) {
	t.Parallel()
	s, client, _ := newCMStore(t, nil, DefaultLimits())
	ctx := context.Background()
	if err := s.Append(ctx, []Entry{entry("ftk_1", "a", ReasonRevoked, t0.Add(-time.Hour)), entry("ftk_2", "b", ReasonExpired, t0)}); err != nil {
		t.Fatal(err)
	}
	if err := s.Append(ctx, []Entry{entry("ftk_3", "a", ReasonExpired, t0)}); err != nil {
		t.Fatal(err)
	}
	got, err := s.List(ctx, "a")
	if err != nil {
		t.Fatal(err)
	}
	if s := strings.Join(ids(got), ","); s != "ftk_3:expired,ftk_1:revoked" {
		t.Fatalf("List(a) = %s", s)
	}
	cm, _ := client.CoreV1().ConfigMaps(testNS).Get(ctx, testName, metav1.GetOptions{})
	if len(cm.Data) != 1 || !strings.Contains(cm.Data[cmKey], `"schema_version":"v1"`) {
		t.Errorf("ConfigMap data = %v, want only %s with a schema version", cm.Data, cmKey)
	}
}

func TestConfigMapStore_MissingOrForbiddenIsUnavailable(t *testing.T) {
	t.Parallel()
	ctx := context.Background()
	// Missing ConfigMap: constructing the store made no call and did not fail.
	missing := NewConfigMapStore(fake.NewSimpleClientset(), testNS, testName, DefaultLimits(), &Metrics{})
	if err := missing.Append(ctx, []Entry{entry("ftk_1", "a", ReasonRevoked, t0)}); !errors.Is(err, ErrUnavailable) {
		t.Errorf("Append on a missing ConfigMap = %v, want ErrUnavailable", err)
	}
	if _, err := missing.List(ctx, "a"); !errors.Is(err, ErrUnavailable) {
		t.Errorf("List on a missing ConfigMap = %v, want ErrUnavailable", err)
	}

	s, client, _ := newCMStore(t, nil, DefaultLimits())
	client.PrependReactor("*", "configmaps", func(a k8stesting.Action) (bool, runtime.Object, error) {
		return true, nil, apierrors.NewForbidden(schema.GroupResource{Resource: "configmaps"}, testName, errors.New("no RBAC"))
	})
	if err := s.Append(ctx, []Entry{entry("ftk_1", "a", ReasonRevoked, t0)}); !errors.Is(err, ErrUnavailable) {
		t.Errorf("Append when forbidden = %v, want ErrUnavailable", err)
	}
	if _, err := s.List(ctx, "a"); !errors.Is(err, ErrUnavailable) {
		t.Errorf("List when forbidden = %v, want ErrUnavailable", err)
	}
}

func TestConfigMapStore_RefusesNewerSchemaAndCorruptDoc(t *testing.T) {
	t.Parallel()
	ctx := context.Background()
	for name, raw := range map[string]string{
		"newer schema": `{"schema_version":"v2","entries":[]}`,
		"corrupt":      `{not json`,
	} {
		s, client, _ := newCMStore(t, map[string]string{cmKey: raw}, DefaultLimits())
		if err := s.Append(ctx, []Entry{entry("ftk_1", "a", ReasonRevoked, t0)}); err == nil || errors.Is(err, ErrUnavailable) {
			t.Errorf("%s: Append = %v, want a write error", name, err)
		}
		cm, _ := client.CoreV1().ConfigMaps(testNS).Get(ctx, testName, metav1.GetOptions{})
		if cm.Data[cmKey] != raw {
			t.Errorf("%s: the document was overwritten: %q", name, cm.Data[cmKey])
		}
	}
}

// Drops are counted once, for the attempt that landed.
func TestConfigMapStore_DropsCountedOnlyOnCommit(t *testing.T) {
	t.Parallel()
	lim := Limits{Retention: 7 * 24 * time.Hour, MaxRevoked: 1, MaxExpired: 1}
	s, client, m := newCMStore(t, nil, lim)
	ctx := context.Background()
	if err := s.Append(ctx, []Entry{entry("ftk_1", "a", ReasonRevoked, t0.Add(-time.Hour))}); err != nil {
		t.Fatal(err)
	}
	var once sync.Once
	client.PrependReactor("update", "configmaps", func(k8stesting.Action) (bool, runtime.Object, error) {
		conflict := false
		once.Do(func() { conflict = true })
		if conflict {
			return true, nil, apierrors.NewConflict(schema.GroupResource{Resource: "configmaps"}, testName, errors.New("race"))
		}
		return false, nil, nil
	})
	if err := s.Append(ctx, []Entry{entry("ftk_2", "a", ReasonRevoked, t0)}); err != nil {
		t.Fatal(err)
	}
	if c := m.Snapshot(); c.DroppedRevoked != 1 || c.DroppedExpired != 0 {
		t.Fatalf("counts = %+v, want exactly 1 revoked drop across a conflict and a retry", c)
	}
}

// ── Recorder ───────────────────────────────────────────────────────────

type fakeStore struct {
	append func(ctx context.Context, es []Entry) error
}

func (f fakeStore) Append(ctx context.Context, es []Entry) error { return f.append(ctx, es) }
func (f fakeStore) List(context.Context, string) ([]Entry, error) {
	return nil, nil
}

func newTestRecorder(st Store, timeout time.Duration) (*Recorder, *Metrics, *bytes.Buffer) {
	m := &Metrics{}
	var buf bytes.Buffer
	r := NewRecorder(st, timeout, m).WithLogger(slog.New(slog.NewJSONHandler(&lockedBuf{b: &buf}, nil)))
	return r, m, &buf
}

type lockedBuf struct {
	mu sync.Mutex
	b  *bytes.Buffer
}

func (l *lockedBuf) Write(p []byte) (int, error) {
	l.mu.Lock()
	defer l.mu.Unlock()
	return l.b.Write(p)
}

func TestRecorder_SwallowsErrorPanicAndTimeout(t *testing.T) {
	t.Parallel()
	one := []Entry{entry("ftk_1", "tenant-secret", ReasonRevoked, t0)}
	cases := map[string]Store{
		"error": fakeStore{append: func(context.Context, []Entry) error { return errors.New("etcd on fire") }},
		"panic": fakeStore{append: func(context.Context, []Entry) error { panic("boom") }},
		// ignores its context entirely: only the Recorder's own select bounds it
		"hang": fakeStore{append: func(context.Context, []Entry) error { select {} }},
	}
	for name, st := range cases {
		r, m, buf := newTestRecorder(st, 50*time.Millisecond)
		start := time.Now()
		r.Record("revoked", one)
		if el := time.Since(start); el > 2*time.Second {
			t.Errorf("%s: Record took %s, want it bounded by the timeout", name, el)
		}
		if c := m.Snapshot(); c.WriteErrors != 1 || c.WritesSkipped != 0 {
			t.Errorf("%s: counts = %+v, want 1 write error", name, c)
		}
		if strings.Contains(buf.String(), "tenant-secret") {
			t.Errorf("%s: the log names the tenant: %s", name, buf.String())
		}
	}
}

func TestRecorder_UnavailableIsSkippedAndLoggedOnce(t *testing.T) {
	t.Parallel()
	st := fakeStore{append: func(context.Context, []Entry) error { return ErrUnavailable }}
	r, m, buf := newTestRecorder(st, time.Second)
	one := []Entry{entry("ftk_1", "a", ReasonRevoked, t0)}
	r.Record("revoked", one)
	r.Record("expired", one)
	if c := m.Snapshot(); c.WritesSkipped != 2 || c.WriteErrors != 0 {
		t.Fatalf("counts = %+v, want 2 skipped", c)
	}
	if n := strings.Count(buf.String(), "federation_token_history_unavailable"); n != 1 {
		t.Errorf("unavailable warning logged %d times, want once", n)
	}
}

func TestRecorder_NilIsANoOp(t *testing.T) {
	t.Parallel()
	var r *Recorder
	r.Record("revoked", []Entry{entry("ftk_1", "a", ReasonRevoked, t0)})
	if _, err := r.List(context.Background(), "a"); !errors.Is(err, ErrUnavailable) {
		t.Errorf("nil Recorder List = %v, want ErrUnavailable", err)
	}
}
