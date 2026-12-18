package history

import (
	"bytes"
	"context"
	"encoding/json"
	"errors"
	"fmt"
	"log/slog"
	"slices"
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
	lim := Limits{}.normalized()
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
	got := forTenant(es, "a", t0, Limits{}.normalized())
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
	s, client, _ := newCMStore(t, nil, Limits{}.normalized())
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
	missing := NewConfigMapStore(fake.NewSimpleClientset(), testNS, testName, Limits{}.normalized(), &Metrics{})
	if err := missing.Append(ctx, []Entry{entry("ftk_1", "a", ReasonRevoked, t0)}); !errors.Is(err, ErrUnavailable) {
		t.Errorf("Append on a missing ConfigMap = %v, want ErrUnavailable", err)
	}
	if _, err := missing.List(ctx, "a"); !errors.Is(err, ErrUnavailable) {
		t.Errorf("List on a missing ConfigMap = %v, want ErrUnavailable", err)
	}

	s, client, _ := newCMStore(t, nil, Limits{}.normalized())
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
		s, client, _ := newCMStore(t, map[string]string{cmKey: raw}, Limits{}.normalized())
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
	r := NewRecorder(st, timeout, m)
	r.logger = slog.New(slog.NewJSONHandler(&lockedBuf{b: &buf}, nil))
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

// Two history writes can follow one request (the revocation's own entry and
// the expired tokens its token-store write pruned), so together they must fit
// in half the server's write timeout.
func TestWriteTimeoutFor_FitsTwoWritesInHalfTheServerBudget(t *testing.T) {
	t.Parallel()
	cases := map[time.Duration]time.Duration{
		0:                DefaultWriteTimeout, // no server limit
		-time.Second:     DefaultWriteTimeout,
		30 * time.Second: DefaultWriteTimeout, // the server default leaves the cap in place
		20 * time.Second: DefaultWriteTimeout,
		8 * time.Second:  2 * time.Second,
		2 * time.Second:  500 * time.Millisecond,
	}
	for server, want := range cases {
		got := WriteTimeoutFor(server)
		if got != want {
			t.Errorf("WriteTimeoutFor(%s) = %s, want %s", server, got, want)
		}
		if server > 0 && 2*got > server/2 {
			t.Errorf("WriteTimeoutFor(%s) = %s: two writes exceed half the server budget", server, got)
		}
	}
}

// The count caps cannot bound the document's bytes (an entry's size follows
// its emails and tenant id); fitBytes does, dropping the oldest expired
// entries before any revoked one.
func TestFitBytes_TrimsOldestExpiredFirst(t *testing.T) {
	t.Parallel()
	var es []Entry // newest first, kinds interleaved
	for i := 0; i < 20; i++ {
		reason := ReasonExpired
		if i%2 == 0 {
			reason = ReasonRevoked
		}
		es = append(es, entry(fmt.Sprintf("ftk_%02d", i), "a", reason, t0.Add(-time.Duration(i)*time.Minute)))
	}
	full, _ := json.Marshal(doc{SchemaVersion: schemaVersion, Entries: es})
	if got, drops := fitBytes(es, len(full)+100); len(got) != len(es) || drops != (dropCounts{}) {
		t.Fatalf("under budget: kept %d, drops %+v; want everything kept", len(got), drops)
	}
	budget := len(full) * 2 / 3
	got, drops := fitBytes(es, budget)
	raw, _ := json.Marshal(doc{SchemaVersion: schemaVersion, Entries: got})
	if len(raw) > budget {
		t.Fatalf("trimmed document is %d bytes, budget %d", len(raw), budget)
	}
	if drops.revoked != 0 || drops.expired == 0 || drops.expired+len(got) != len(es) {
		t.Fatalf("drops %+v, kept %d of %d: want only expired entries dropped, each counted", drops, len(got), len(es))
	}
	// the expired entries kept are the newest ones, order unchanged
	lastExpired := -1
	for i, e := range es {
		if e.EndReason == ReasonExpired && slices.ContainsFunc(got, func(g Entry) bool { return g.TokenID == e.TokenID }) {
			lastExpired = i
		}
	}
	for i, e := range es[:lastExpired+1] {
		if !slices.ContainsFunc(got, func(g Entry) bool { return g.TokenID == e.TokenID }) {
			t.Errorf("entry %d (%s) dropped although an older expired one was kept", i, e.TokenID)
		}
	}
	// a budget no expired entry can meet eats into the revoked ones, oldest first
	got, drops = fitBytes(es, len(full)/4)
	if drops.expired != 10 || drops.revoked == 0 || got[0].TokenID != "ftk_00" {
		t.Fatalf("tight budget: drops %+v, kept %v; want every expired and the oldest revoked dropped", drops, ids(got))
	}
}

// At the schema's highest caps and long emails, an Append still produces a
// document the API server would accept.
func TestConfigMapStore_StaysUnderTheConfigMapCeiling(t *testing.T) {
	t.Parallel()
	lim := Limits{Retention: 7 * 24 * time.Hour, MaxRevoked: 2000, MaxExpired: 2000}
	s, client, m := newCMStore(t, nil, lim)
	long := strings.Repeat("x", 120) + "@example.com"
	var batch []Entry
	for i := 0; i < 4000; i++ {
		reason := ReasonExpired
		if i%2 == 0 {
			reason = ReasonRevoked
		}
		e := entry(fmt.Sprintf("ftk_%04d", i), "tenant-"+strings.Repeat("y", 40), reason, t0.Add(-time.Duration(i)*time.Second))
		e.IssuedBy, e.RevokedBy = long, long
		batch = append(batch, e)
	}
	if err := s.Append(context.Background(), batch); err != nil {
		t.Fatal(err)
	}
	cm, err := client.CoreV1().ConfigMaps(testNS).Get(context.Background(), testName, metav1.GetOptions{})
	if err != nil {
		t.Fatal(err)
	}
	if n := len(cm.Data[cmKey]); n > maxDocBytes {
		t.Fatalf("history document is %d bytes, over %d", n, maxDocBytes)
	}
	if c := m.Snapshot(); c.DroppedExpired == 0 {
		t.Fatalf("counts = %+v: the size trim should have dropped expired entries", c)
	}
}
