package config

import (
	"fmt"
	"reflect"
	"sort"
	"sync"
	"testing"
)

// customAlertMemoTree gives the memo every outcome of the walk: served rows,
// an slo objective, a rejected entry (logged), a duplicate (logged), a
// switched-off entry, a block that does not decode (logged), a scalar block,
// and a tenant without the key.
const customAlertMemoTree = `defaults:
  cpu: 80
tenants:
  t-served:
    _custom_alerts:
      - {recipe: threshold, name: q, metric: queue_depth, op: ">", window: 5m, threshold: "100:warning"}
      - {recipe: slo_burn_rate, name: s, metric: err, denominator_metric: req, objective: "99.9", min_events: 20}
  t-rejected:
    _custom_alerts:
      - {recipe: threshold, name: bad, metric: queue_depth, op: "~", window: 5m, threshold: "100:warning"}
      - {recipe: threshold, name: q, metric: queue_depth, op: ">", window: 5m, threshold: "100:warning"}
      - {recipe: threshold, name: q2, metric: queue_depth, op: ">", window: 5m, threshold: "100:warning"}
      - {recipe: threshold, name: off, metric: queue_depth, op: ">", window: 5m, threshold: "disable"}
  t-block:
    _custom_alerts:
      - [not, a, mapping]
  t-scalar:
    _custom_alerts: "- recipe: threshold"
  t-none:
    cpu: "70"
`

func parseMemoTree(t *testing.T, body string) *ThresholdConfig {
	t.Helper()
	cfg, err := ParseConfigFile([]byte(body))
	if err != nil {
		t.Fatal(err)
	}
	return &cfg
}

// resolveCA resolves cfg's custom alerts, through memo when it is non-nil,
// returning per tenant the rows (sorted), the objectives, the count and the
// lines logged.
func resolveCA(cfg *ThresholdConfig, memo *CustomAlertMemo) map[string]string {
	out := map[string]string{}
	for tenant, overrides := range cfg.Tenants {
		var lines []string
		logf := func(format string, args ...any) { lines = append(lines, fmt.Sprintf(format, args...)) }
		var rows []ResolvedThreshold
		var objs []ResolvedSloObjective
		var n int
		if memo != nil {
			rows, objs, n = memo.resolve(tenant, overrides, logf)
		} else {
			rows, objs, n = resolveTenantCustomAlertsLogf(tenant, overrides, logf)
		}
		keys := make([]string, 0, len(rows))
		for _, r := range rows {
			keys = append(keys, fmt.Sprintf("%+v", r))
		}
		sort.Strings(keys)
		out[tenant] = fmt.Sprintf("rows=%v objs=%+v errs=%d lines=%q", keys, objs, n, lines)
	}
	return out
}

// The memo answers what a walk of the same value answers — rows,
// objectives, count, and the lines, written again on every call.
func TestCustomAlertMemoMatchesTheWalk(t *testing.T) {
	t.Parallel()
	cfg := parseMemoTree(t, customAlertMemoTree)
	want := resolveCA(cfg, nil)
	if !reflect.DeepEqual(want["t-none"], "rows=[] objs=[] errs=0 lines=[]") {
		t.Fatalf("fixture: t-none resolves to %s", want["t-none"])
	}
	for _, tenant := range []string{"t-rejected", "t-block"} {
		if want[tenant] == resolveCA(parseMemoTree(t, "tenants:\n  "+tenant+":\n    cpu: \"1\"\n"), nil)[tenant] {
			t.Fatalf("fixture: %s logs nothing", tenant)
		}
	}
	memo := NewCustomAlertMemo()
	for pass := 0; pass < 3; pass++ {
		if got := resolveCA(cfg, memo); !reflect.DeepEqual(got, want) {
			t.Fatalf("pass %d through the memo:\n%v\nwant the walk's\n%v", pass, got, want)
		}
	}
}

// A tenant whose value's text moved is resolved again: the memo never
// answers for text other than the one its entry was taken from, and a
// caller writing into the slices it got does not reach the entry.
func TestCustomAlertMemoFollowsTheText(t *testing.T) {
	t.Parallel()
	memo := NewCustomAlertMemo()
	before := parseMemoTree(t, customAlertMemoTree)
	resolveCA(before, memo)
	rows, objs, _ := memo.resolve("t-served", before.Tenants["t-served"], nil)
	for i := range rows {
		rows[i].Value = -1
	}
	for i := range objs {
		objs[i].Objective = -1
	}
	if got, want := resolveCA(before, memo), resolveCA(before, nil); !reflect.DeepEqual(got, want) {
		t.Fatalf("after the caller wrote into its slices:\n%v\nwant\n%v", got, want)
	}

	after := parseMemoTree(t, `tenants:
  t-served:
    _custom_alerts:
      - {recipe: threshold, name: q, metric: queue_depth, op: ">", window: 5m, threshold: "250:critical"}
  t-rejected:
    _custom_alerts:
      - {recipe: threshold, name: q, metric: queue_depth, op: ">", window: 5m, threshold: "100:warning"}
  t-none:
    _custom_alerts:
      - {recipe: threshold, name: q, metric: queue_depth, op: ">", window: 5m, threshold: "1:warning"}
`)
	if got, want := resolveCA(after, memo), resolveCA(after, nil); !reflect.DeepEqual(got, want) {
		t.Fatalf("after the edit:\n%v\nwant a walk of the new text\n%v", got, want)
	}
	// The tenants the edited tree dropped leave the memo.
	memo.prune(after.Tenants)
	memo.mu.Lock()
	n := len(memo.m)
	memo.mu.Unlock()
	if n != len(after.Tenants) {
		t.Errorf("memo holds %d entries after the prune, want the %d tenants of the config", n, len(after.Tenants))
	}
}

// Concurrent readers of one memo (overlapping scrapes) each get the walk's
// answer. Run under -race.
func TestCustomAlertMemoConcurrentReaders(t *testing.T) {
	t.Parallel()
	cfg := parseMemoTree(t, customAlertMemoTree)
	want := resolveCA(cfg, nil)
	memo := NewCustomAlertMemo()
	var wg sync.WaitGroup
	errs := make(chan string, 8)
	for i := 0; i < 8; i++ {
		wg.Add(1)
		go func() {
			defer wg.Done()
			if got := resolveCA(cfg, memo); !reflect.DeepEqual(got, want) {
				errs <- fmt.Sprint(got)
			}
		}()
	}
	wg.Wait()
	close(errs)
	for e := range errs {
		t.Errorf("concurrent reader got %s", e)
	}
}

// Resolve with the memo serves what Resolve without it serves, over two
// calls (the second one answered from the memo).
func TestResolveWithCustomAlertMemo(t *testing.T) {
	t.Parallel()
	cfg := parseMemoTree(t, customAlertMemoTree)
	plain, err := cfg.Resolve(fixedNow, ResolveOptions{Silent: true})
	if err != nil {
		t.Fatal(err)
	}
	memo := NewCustomAlertMemo()
	for pass := 0; pass < 2; pass++ {
		got, err := cfg.Resolve(fixedNow, ResolveOptions{Silent: true, CustomAlerts: memo})
		if err != nil {
			t.Fatal(err)
		}
		if !reflect.DeepEqual(memoRowKeys(got.Rows), memoRowKeys(plain.Rows)) || !reflect.DeepEqual(got.Stats, plain.Stats) {
			t.Fatalf("pass %d: Resolve through the memo differs from Resolve without it", pass)
		}
	}
}

func memoRowKeys(rows []ResolvedThreshold) []string {
	out := make([]string, 0, len(rows))
	for _, r := range rows {
		out = append(out, fmt.Sprintf("%+v", r))
	}
	sort.Strings(out)
	return out
}
