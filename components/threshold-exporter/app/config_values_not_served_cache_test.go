package main

// valuesNotServedCache recomputes only the tenants whose resolver
// inputs moved. The property: after any sequence of reloads (tenant values,
// subtree defaults, profiles, root platform entries, root defaults and
// optional_overrides, tenants added and removed) and of clock moves across
// `expires:`, the cached verdicts equal a recompute of everything.

import (
	"fmt"
	"io"
	"log"
	"maps"
	"math/rand"
	"os"
	"path/filepath"
	"reflect"
	"slices"
	"strings"
	"testing"
	"time"

	"github.com/jonboulle/clockwork"

	"github.com/vencil/threshold-exporter/pkg/config"
)

var cacheStart = time.Date(2026, 7, 1, 1, 30, 0, 0, time.UTC)

// cacheTenantValues are the values a tenant key takes: served, unparsed, a
// window the exporter refuses, a valid schedule, and time-boxed bad values.
var cacheTenantValues = []string{
	`"70"`, `"abc"`, `"7O:critical"`, `disable`,
	"{default: \"70\", overrides: [{window: \"05:00-05:00\", value: \"1\"}]}",
	"{default: \"70\", overrides: [{window: \"02:00-03:00\", value: \"abc\"}]}",
	"{default: \"60\", overrides: [{window: \"22:00-06:00\", value: \"90\"}]}",
	"{default: \"abc\", expires: \"2026-07-01T06:00:00Z\", reason: r}",
	"{default: \"abc\", expires: \"2026-07-03T00:00:00Z\", reason: r}",
	"{default: \"55\", expires: \"2026-07-02T00:00:00Z\", reason: r}",
}

type cacheTree struct {
	dir string
	r   *rand.Rand
	// where is each tenant's file directory (relative), "" when absent.
	where map[string]string
}

// cacheTenantDirs are the directories a tenant file moves between: under
// one subtree defaults level, under two, and under none.
var cacheTenantDirs = []string{"team", "team/sub", "other"}

func (c *cacheTree) pick(xs []string) string { return xs[c.r.Intn(len(xs))] }

func (c *cacheTree) write(t *testing.T, rel, body string) {
	t.Helper()
	p := filepath.Join(c.dir, rel)
	if err := os.MkdirAll(filepath.Dir(p), 0o755); err != nil {
		t.Fatal(err)
	}
	writeTestYAML(t, p, body)
}

func (c *cacheTree) remove(t *testing.T, rel string) {
	t.Helper()
	if err := os.Remove(filepath.Join(c.dir, rel)); err != nil && !os.IsNotExist(err) {
		t.Fatal(err)
	}
}

func (c *cacheTree) tenantBody(id string) string {
	body := fmt.Sprintf("tenants:\n  %s:\n    mysql_connections: %s\n", id, c.pick(cacheTenantValues))
	if c.r.Intn(2) == 0 {
		body += "    mysql_connections_critical: " + c.pick(cacheTenantValues) + "\n"
	}
	if c.r.Intn(2) == 0 {
		body += "    redis_memory: " + c.pick(cacheTenantValues) + "\n"
	}
	if c.r.Intn(3) == 0 {
		body += "    _profile: gold\n"
	}
	return body
}

// tenant (re)writes id's file, in its current directory or a new one: a
// move removes the old file in the same step, so no id is declared twice.
func (c *cacheTree) tenant(t *testing.T, id string) {
	t.Helper()

	dir := c.where[id]
	if dir == "" || c.r.Intn(4) == 0 {
		if dir != "" {
			c.remove(t, filepath.Join(dir, id+".yaml"))
		}
		dir = c.pick(cacheTenantDirs)
		c.where[id] = dir
	}
	c.write(t, filepath.Join(dir, id+".yaml"), c.tenantBody(id))
}

func (c *cacheTree) root(t *testing.T) {
	t.Helper()

	body := "defaults:\n  mysql_connections: 80\n"
	if c.r.Intn(2) == 0 {
		body += "  mysql_threads_running: 30\n"
	}
	if c.r.Intn(2) == 0 {
		body += "optional_overrides:\n  - redis_memory\n"
	}
	c.write(t, "_defaults.yaml", body)
}

func (c *cacheTree) subtree(t *testing.T, rel string) {
	t.Helper()

	switch c.r.Intn(3) {
	case 0:
		c.remove(t, rel)
	case 1:
		c.write(t, rel, "defaults:\n  mysql_threads_running: "+c.pick(cacheTenantValues)+"\n")
	default:
		c.write(t, rel, "defaults:\n  "+c.pick([]string{"mysql_threads_running", retiredCPUKey})+
			":\n    default: \"33\"\n    overrides: \"01:00-09:00\"\n")
	}
}

// clock moves the fake clock forward or back (a clock set back can
// un-expire a value the cache saw expired).
func (c *cacheTree) clock(fc *clockwork.FakeClock) string {
	d := time.Duration(1+c.r.Intn(30)) * time.Hour
	if c.r.Intn(2) == 0 {
		d = -d
	}
	fc.Advance(d)
	return "clock " + d.String()
}

func (c *cacheTree) step(t *testing.T, fc *clockwork.FakeClock) string {
	t.Helper()

	switch c.r.Intn(10) {
	case 0, 1:
		id := c.pick([]string{"tx", "ty", "tz"})
		c.tenant(t, id)
		return "tenant " + id + " in " + c.where[id]
	case 2:
		rel := c.pick([]string{"team/_defaults.yaml", "team/sub/_defaults.yaml"})
		c.subtree(t, rel)
		return "subtree defaults " + rel
	case 3:
		c.write(t, "_profiles.yaml", "profiles:\n  gold:\n    mysql_threads_running: "+c.pick(cacheTenantValues)+"\n")
		return "profile"
	case 4:
		// entries for any tenant, the ones no file declares included
		body := "tenants:\n"
		for _, id := range []string{"tx", "ty", "tz", "tw", "tq"} {
			if c.r.Intn(2) == 0 {
				body += "  " + id + ":\n    mysql_threads_running: " + c.pick(cacheTenantValues) + "\n"
			}
		}
		if body == "tenants:\n" {
			c.remove(t, "_platform.yaml")
		} else {
			c.write(t, "_platform.yaml", body)
		}
		return "platform"
	case 5:
		c.root(t)
		return "root defaults"
	case 6:
		id := c.pick([]string{"tw", "tv"})
		if c.where[id] != "" && c.r.Intn(2) == 0 {
			c.remove(t, filepath.Join(c.where[id], id+".yaml"))
			c.where[id] = ""
			return "remove " + id
		}
		c.tenant(t, id)
		return "add " + id
	default:
		return c.clock(fc)
	}
}

// underReload runs f holding reloadMu, the lock every reload of m holds
// (fireDebounced, the zero-window path, the single-file tick). A fake-clock
// Advance past a ValidUntil starts the manager's own expiry reload
// on a goroutine of its own; holding the same lock orders f against it.
// The pass counters read bare after such an Advance raced that
// reload's write in valuesNotServedCache.verdicts.
func underReload(m *ConfigManager, f func()) {
	m.reloadMu.Lock()
	defer m.reloadMu.Unlock()
	f()
}

func TestValuesNotServedCache_MatchesFullRecomputeOverReloads(t *testing.T) {
	t.Parallel()
	var full, partial, resolves int
	for seed := int64(1); seed <= 16; seed++ {
		c := &cacheTree{dir: t.TempDir(), r: rand.New(rand.NewSource(seed)), where: map[string]string{}}
		c.root(t)
		c.write(t, "_profiles.yaml", "profiles:\n  gold:\n    mysql_threads_running: \"40\"\n")
		for _, id := range []string{"tx", "ty", "tz"} {
			c.tenant(t, id)
		}
		fc := clockwork.NewFakeClockAt(cacheStart)
		m, _, _ := newAuditedManager(t, c.dir)
		// The manager's log, readable while an expiry reload's goroutine
		// may still write it: a refused reload is logged, not returned.
		logs := &syncBuffer{}
		m.SetLogger(log.New(logs, "", 0))
		m.SetClock(fc)
		if err := m.Load(); err != nil {
			t.Fatalf("seed %d: Load: %v", seed, err)
		}
		var trail []string
		for i := 0; i < 50; i++ {
			what := c.step(t, fc)
			line := fmt.Sprintf("step %d: %s (clock %s)", i, what, fc.Now().Format(time.RFC3339))
			trail = append(trail, line)
			// The same marker in the manager's log, so each reload line
			// there reads against the step that caused it.
			fmt.Fprintf(logs, "--- %s\n", line)
			m.tickOnce()
			cfg, now := m.GetConfig(), fc.Now()
			got := m.valuesNotServedCache.verdicts(cfg, now)
			want := cfg.ValuesNotServed(now)
			if len(got) == 0 && len(want) == 0 {
				continue
			}
			if !reflect.DeepEqual(got, want) {
				t.Fatalf("seed %d step %d (%s) at %s:\ncached %v\nfull   %v", seed, i, what, now, got, want)
			}
			assertRejectedIsEffective(t, m, c.dir, fmt.Sprintf("seed %d step %d (%s)", seed, i, what), now,
				func() string { return strings.Join(trail, "\n") + "\nmanager log:\n" + logs.String() })
		}
		underReload(m, func() {
			resolves += m.rejectedShown.Resolves
			full += m.valuesNotServedCache.fullPasses
			partial += m.valuesNotServedCache.tenantPasses
		})
	}
	// The property is only worth something if the cache was actually used.
	if partial == 0 || full == 0 || resolves == 0 {
		t.Errorf("full passes %d, per-tenant passes %d, value_rejected resolves %d: want every path taken",
			full, partial, resolves)
	}
}

// assertRejectedIsEffective: the value_rejected pairs the last commit
// published (config.RejectedShownCache, which re-resolves only the tenants
// whose files moved) are the ones a cold effective resolve of the tree on
// disk names — checked only when the commit is of that tree.
//
// history is the run so far (the steps and the manager's log); it is
// read only when the commit is not of the tree on disk, to say which file
// the commit missed and whether a reload in flight was still to commit it.
func assertRejectedIsEffective(t *testing.T, m *ConfigManager, dir, step string, now time.Time, history func() string) {
	t.Helper()
	scan, err := config.ScanDirTree(dir, nil, nil, log.New(io.Discard, "", 0))
	if err != nil || scan.Conflict != nil {
		return
	}
	m.mu.RLock()
	committed, hash := m.flat.rejected, m.lastHash
	m.mu.RUnlock()
	if hash != scan.Composite {
		t.Fatalf("%s: the commit is not of the tree on disk (a reload was missed)\n%s",
			step, missedReloadReport(m, scan, hash, history()))
	}
	// The commit answers for the manager's clock; so must the
	// effective tree it is checked against.
	tree, err := config.EffectiveTree(dir, nil, config.ScanOptions{}, now)
	if err != nil {
		t.Fatalf("%s: EffectiveTree: %v", step, err)
	}
	want := map[string]string{}
	for _, ec := range tree.Tenants {
		for k, ns := range ec.NotServed {
			if ns.Reason == config.NotServedValueRejected || ns.Reason == config.NotServedSpellingDuplicate {
				want[ec.TenantID+"/"+k] = ns.Reason
			}
		}
	}
	got := map[string]string{}
	for id, keys := range committed {
		for k, f := range keys {
			got[id+"/"+k] = f
		}
	}
	if !reflect.DeepEqual(got, want) {
		t.Fatalf("%s: committed value_rejected %v, effective %v", step, got, want)
	}
}

// TestValuesNotServedCache_SingleFileModeMatchesFullRecompute: the same
// property for a single-file config, rewritten and reloaded (Load), with the
// clock moving both ways.
func TestValuesNotServedCache_SingleFileModeMatchesFullRecompute(t *testing.T) {
	t.Parallel()
	var partial int
	for seed := int64(1); seed <= 12; seed++ {
		c := &cacheTree{dir: t.TempDir(), r: rand.New(rand.NewSource(seed)), where: map[string]string{}}
		path := filepath.Join(c.dir, "config.yaml")
		bodies := map[string]string{}
		render := func() string {
			b := "defaults:\n  mysql_connections: 80\n  mysql_threads_running: 30\n"
			if c.r.Intn(3) == 0 {
				b += "optional_overrides:\n  - redis_memory\n"
			}
			b += "profiles:\n  gold:\n    mysql_threads_running: " + c.pick(cacheTenantValues) + "\n"
			b += "tenants:\n"
			for _, id := range []string{"tx", "ty", "tz", "tw"} {
				if body, ok := bodies[id]; ok {
					b += strings.TrimPrefix(body, "tenants:\n")
				}
			}
			return b
		}
		for _, id := range []string{"tx", "ty", "tz"} {
			bodies[id] = c.tenantBody(id)
		}
		writeTestYAML(t, path, render())
		fc := clockwork.NewFakeClockAt(cacheStart)
		fresh, _ := freshMetrics(t)
		m := NewConfigManager(path)
		t.Cleanup(m.Close)
		m.SetMetrics(fresh)
		m.SetLogger(log.New(io.Discard, "", 0))
		m.SetClock(fc)
		if err := m.Load(); err != nil {
			t.Fatalf("seed %d: Load: %v", seed, err)
		}
		for i := 0; i < 40; i++ {
			what := "rewrite"
			switch c.r.Intn(4) {
			case 0:
				what = c.clock(fc)
			case 1:
				id := c.pick([]string{"tw", "tz"})
				if _, ok := bodies[id]; ok {
					delete(bodies, id)
				} else {
					bodies[id] = c.tenantBody(id)
				}
			default:
				id := c.pick([]string{"tx", "ty", "tz"})
				bodies[id] = c.tenantBody(id)
			}
			writeTestYAML(t, path, render())
			// A reload of a single-file config takes reloadMu around Load
			// (tickOnce); a bare Load is the cold path, run once.
			var err error
			underReload(m, func() { err = m.Load() })
			if err != nil {
				t.Fatalf("seed %d step %d: Load: %v", seed, i, err)
			}
			cfg, now := m.GetConfig(), fc.Now()
			got, want := m.valuesNotServedCache.verdicts(cfg, now), cfg.ValuesNotServed(now)
			if (len(got) != 0 || len(want) != 0) && !reflect.DeepEqual(got, want) {
				t.Fatalf("seed %d step %d (%s) at %s:\ncached %v\nfull   %v", seed, i, what, now, got, want)
			}
		}
		underReload(m, func() { partial += m.valuesNotServedCache.tenantPasses })
	}
	if partial == 0 {
		t.Error("no per-tenant pass: the cache was never used")
	}
}

// TestValuesNotServedCache_ClockSetBackUnexpires: a value the cache saw
// expired is recorded again once the clock is set back before its expires.
func TestValuesNotServedCache_ClockSetBackUnexpires(t *testing.T) {
	t.Parallel()
	dir := t.TempDir()
	writeTestYAML(t, filepath.Join(dir, "_defaults.yaml"), "defaults:\n  mysql_connections: 80\n")
	writeTestYAML(t, filepath.Join(dir, "tx.yaml"),
		"tenants:\n  tx:\n    mysql_connections: {default: \"abc\", expires: \"2026-07-01T06:00:00Z\", reason: r}\n")
	for _, id := range []string{"ty", "tz"} {
		writeTestYAML(t, filepath.Join(dir, id+".yaml"), "tenants:\n  "+id+":\n    mysql_connections: \"70\"\n")
	}
	m, _, _ := newAuditedManager(t, dir)
	fc := clockwork.NewFakeClockAt(cacheStart.Add(10 * time.Hour))
	m.SetClock(fc)
	if err := m.Load(); err != nil {
		t.Fatal(err)
	}
	if got := m.valuesNotServedCache.verdicts(m.GetConfig(), fc.Now()); len(got) != 0 {
		t.Fatalf("expired value recorded: %v", got)
	}
	// The committed config answers for the instant it was built at;
	// with the clock set back before the `expires:` it saw pass it no
	// longer does (ValidAt), and the next tick merges the tree again.
	fc.Advance(-10 * time.Hour)
	if m.GetConfig().ValidAt(fc.Now()) {
		t.Fatalf("the config built after the expiry claims to answer for %v, before it", fc.Now())
	}
	m.tickOnce()
	want := map[string]map[string]string{"tx": {"mysql_connections": "value_unparsed"}}
	if got := m.valuesNotServedCache.verdicts(m.GetConfig(), fc.Now()); !reflect.DeepEqual(got, want) {
		t.Errorf("clock set back before expires: %v, want %v", got, want)
	}
}

// TestValuesNotServedCache_RecomputesOnlyTheChangedTenant: an edit to one
// tenant of many re-resolves that tenant alone.
func TestValuesNotServedCache_RecomputesOnlyTheChangedTenant(t *testing.T) {
	t.Parallel()
	dir := t.TempDir()
	writeTestYAML(t, filepath.Join(dir, "_defaults.yaml"), "defaults:\n  mysql_connections: 80\n")
	for _, id := range []string{"tx", "ty", "tz"} {
		writeTestYAML(t, filepath.Join(dir, id+".yaml"), "tenants:\n  "+id+":\n    mysql_connections: \"70\"\n")
	}
	m, fresh, _ := newAuditedManager(t, dir)
	if err := m.Load(); err != nil {
		t.Fatal(err)
	}
	before := m.valuesNotServedCache.tenantPasses
	writeTestYAML(t, filepath.Join(dir, "ty.yaml"), "tenants:\n  ty:\n    mysql_connections: \"abc\"\n")
	m.tickOnce()
	if got := m.valuesNotServedCache.tenantPasses - before; got != 1 {
		t.Errorf("per-tenant recomputes = %d, want 1", got)
	}
	if v := valuesNotServedGauge(t, fresh)["value_unparsed"]; v != 1 {
		t.Errorf("value_unparsed = %v, want 1", v)
	}
}

// TestValuesNotServedCache_ExpiresOnlyEditIsSeen: moving only an `expires:`
// (same value) re-resolves the tenant — an expired unparseable value is not
// recorded, the same value time-boxed into the future is.
func TestValuesNotServedCache_ExpiresOnlyEditIsSeen(t *testing.T) {
	t.Parallel()
	dir := t.TempDir()
	writeTestYAML(t, filepath.Join(dir, "_defaults.yaml"), "defaults:\n  mysql_connections: 80\n")
	tx := filepath.Join(dir, "tx.yaml")
	box := func(expires string) string {
		return "tenants:\n  tx:\n    mysql_connections: {default: \"abc\", expires: \"" + expires + "\", reason: r}\n"
	}
	writeTestYAML(t, tx, box("2026-07-01T00:30:00Z"))
	writeTestYAML(t, filepath.Join(dir, "ty.yaml"), "tenants:\n  ty:\n    mysql_connections: \"70\"\n")
	writeTestYAML(t, filepath.Join(dir, "tz.yaml"), "tenants:\n  tz:\n    mysql_connections: \"70\"\n")
	m, _, _ := newAuditedManager(t, dir)
	m.SetClock(clockwork.NewFakeClockAt(cacheStart))
	if err := m.Load(); err != nil {
		t.Fatal(err)
	}
	if got := m.valuesNotServedCache.verdicts(m.GetConfig(), cacheStart); len(got) != 0 {
		t.Fatalf("expired value recorded: %v", got)
	}
	writeTestYAML(t, tx, box("2026-07-09T00:30:00Z"))
	m.tickOnce()
	if v := m.GetConfig().Tenants["tx"]["mysql_connections"].Expiry; v == nil || v.Expires != "2026-07-09T00:30:00Z" {
		t.Fatalf("precondition: the reload did not commit the new expires (%+v)", v)
	}
	want := map[string]map[string]string{"tx": {"mysql_connections": "value_unparsed"}}
	if got := m.valuesNotServedCache.verdicts(m.GetConfig(), cacheStart); !reflect.DeepEqual(got, want) {
		t.Errorf("after the expires-only edit: %v, want %v", got, want)
	}
}

// missedReloadReport says how the commit (whose composite is hash)
// differs from the cold scan of the tree on disk: per file, in the flat
// plane (root-relative keys) and the hierarchy plane (absolute paths), and
// whether the commit catches up with the disk within a grace period.
//
// The grace period is what tells a reload still on its way from one that
// never comes: a fake-clock Advance starts the expiry reload on a goroutine
// of its own (clockwork's AfterFunc), which may not have reached reloadMu
// yet when the assertion reads the commit, so one read under reloadMu does
// not prove no reload is coming. A commit that catches up points at that
// race; one that does not points at the reload being refused (an ERROR line
// in the manager's log) or never started.
func missedReloadReport(m *ConfigManager, scan *config.TreeScan, hash string, history string) string {
	var b strings.Builder
	fmt.Fprintf(&b, "committed composite %s\ndisk composite      %s\n", hash, scan.Composite)
	var flat, hier map[string]string
	var hierEnabled bool
	var settled string
	const grace = 2 * time.Second
	deadline := time.Now().Add(grace)
	for {
		underReload(m, func() {
			m.mu.RLock()
			defer m.mu.RUnlock()
			flat = maps.Clone(m.flat.hashes)
			hier = maps.Clone(m.hierarchy.hashes)
			hierEnabled = m.hierarchy.enabled
			settled = m.lastHash
		})
		if settled == scan.Composite || time.Now().After(deadline) {
			break
		}
		time.Sleep(10 * time.Millisecond)
	}
	fmt.Fprintf(&b, "within %s: committed composite %s (moved: %v; caught up with the disk: %v)\n",
		grace, settled, settled != hash, settled == scan.Composite)
	disk := map[string]string{}
	diskAbs := map[string]string{}
	for k, f := range scan.Files {
		disk[k] = f.Hash
		diskAbs[f.AbsPath] = f.Hash
	}
	fmt.Fprintf(&b, "flat plane, committed vs disk:\n%s", fileHashDiff(flat, disk))
	fmt.Fprintf(&b, "hierarchy plane (enabled %v), committed vs disk:\n%s", hierEnabled, fileHashDiff(hier, diskAbs))
	for _, u := range scan.Unreadable {
		fmt.Fprintf(&b, "unreadable on disk: %s (%s)\n", u.RelKey, u.Reason)
	}
	b.WriteString(history)
	return b.String()
}

// fileHashDiff lists the files present on one side only, or with another
// hash; "  (same)" when the two agree.
func fileHashDiff(committed, disk map[string]string) string {
	keys := map[string]bool{}
	for k := range committed {
		keys[k] = true
	}
	for k := range disk {
		keys[k] = true
	}
	var lines []string
	for _, k := range slices.Sorted(maps.Keys(keys)) {
		c, inC := committed[k]
		d, inD := disk[k]
		switch {
		case !inC:
			lines = append(lines, fmt.Sprintf("  %s: on disk only (%.12s)", k, d))
		case !inD:
			lines = append(lines, fmt.Sprintf("  %s: committed only (%.12s)", k, c))
		case c != d:
			lines = append(lines, fmt.Sprintf("  %s: committed %.12s, disk %.12s", k, c, d))
		}
	}
	if len(lines) == 0 {
		return "  (same)\n"
	}
	return strings.Join(lines, "\n") + "\n"
}
