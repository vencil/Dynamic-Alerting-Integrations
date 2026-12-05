package logprojection

import (
	"bytes"
	"context"
	"encoding/json"
	"fmt"
	"io"
	"log/slog"
	"net/http"
	"strconv"
	"strings"
	"sync"
	"time"

	cfg "github.com/vencil/threshold-exporter/pkg/config"
)

// Source reads the inputs of one run. Each read is the whole input as it is
// now; an error means "unusable this time", never "empty".
type Source struct {
	// State is tenant-api's records (the ledger, the visibility selections).
	State func(ctx context.Context) (map[string][]byte, error)
	// Confd is conf.d, loaded by the exporter's loader.
	Confd func(ctx context.Context) (*cfg.ThresholdConfig, error)
}

// The `source` label of a read failure.
const (
	SourceState = "state"
	SourceConfd = "confd"
	// SourceOutput: the output (Store) cannot be read, or the record of the
	// AccountIDs written, kept in it, is damaged.
	SourceOutput = "output"
)

// The `reason` label of a refused result.
const (
	RefusedAccountChanged = "account_changed"
	RefusedRender         = "render"
	// RefusedTooLarge: the output would hold more than the Store admits
	// (Store.Bytes); the API server would refuse every write of it.
	RefusedTooLarge = "too_large"
)

// Stored is what a Store holds: the config Vector loads, its hash, and the
// record of every tenant → AccountID ever written (JSON). A Store replaces
// all three at once or none.
type Stored struct {
	Config   []byte // nil: nothing written yet
	Hash     string
	Accounts []byte // nil: none written yet
	// handle is the Store's own note of the version read; Put compares it.
	handle any
}

// Store is the output: one object, read whole and replaced whole only over
// the version read (compare-and-swap), so what it holds is always one run's
// result, whichever process wrote it.
type Store interface {
	Get(ctx context.Context) (Stored, error)
	// Put replaces prev (as Get returned it) by next; an error, and no
	// change, when the object is no longer the one prev read.
	Put(ctx context.Context, prev, next Stored) error
	// Bytes is what the object would hold, counted as its limit is, with
	// next written over prev; and that limit.
	Bytes(prev, next Stored) (size, limit int, err error)
}

// Runner keeps Vector's tenant projection config (in Out) equal to what the
// inputs say, one run at a time. A run that cannot use its inputs, or whose
// result contradicts an AccountID written before (Conflicts), writes
// nothing: the last result stays in force. Only when Out holds no config yet
// is the template written with no tenant in it (the platform copy only).
//
// The record of every tenant → AccountID ever written is kept in Out with
// the config and replaced with it, so a restarted runner still refuses a
// moved id; the record only grows.
type Runner struct {
	Source   Source
	Template []byte
	Out      Store
	Logger   *slog.Logger
	Now      func() time.Time

	mu sync.Mutex
	m  metrics
}

type metrics struct {
	lastSuccess   float64
	projected     int
	findings      map[string]int
	readFailures  map[string]float64
	refused       map[string]float64
	writes        float64
	writeFailures float64
	emptyFallback float64
	hash          string // of the config in Out, as last read or written
	outputBytes   int    // the last result's size in Out (Store.Bytes), written or not
	outputLimit   int
}

func (r *Runner) logger() *slog.Logger {
	if r.Logger != nil {
		return r.Logger
	}
	return slog.Default()
}

func (r *Runner) now() time.Time {
	if r.Now != nil {
		return r.Now()
	}
	return time.Now()
}

// Once does one run. The error says why nothing was written; the run is
// recorded in the metrics either way.
func (r *Runner) Once(ctx context.Context) error {
	r.mu.Lock()
	defer r.mu.Unlock()
	if r.m.findings == nil {
		r.m.findings = map[string]int{}
		r.m.readFailures = map[string]float64{}
		r.m.refused = map[string]float64{}
	}
	return r.once(ctx)
}

func decodeAccounts(b []byte) (map[string]uint32, error) {
	seen := map[string]uint32{}
	if b == nil {
		return seen, nil
	}
	dec := json.NewDecoder(bytes.NewReader(b))
	dec.DisallowUnknownFields()
	if err := dec.Decode(&seen); err != nil {
		return nil, fmt.Errorf("the record of written AccountIDs: %w", err)
	}
	// `null` decodes to a nil map and text after the object is ignored by
	// Decode: neither is a record this wrote.
	if seen == nil {
		return nil, fmt.Errorf("the record of written AccountIDs: null, not an object")
	}
	if _, err := dec.Token(); err != io.EOF {
		return nil, fmt.Errorf("the record of written AccountIDs: more than one JSON value")
	}
	return seen, nil
}

func (r *Runner) once(ctx context.Context) error {
	cur, err := r.Out.Get(ctx)
	if err != nil {
		r.m.readFailures[SourceOutput]++
		return fmt.Errorf("%s: %w", SourceOutput, err)
	}
	if cur.Config != nil {
		r.m.hash = cur.Hash
	}
	// A config with no record is a record lost (the ConfigMap replaced, the
	// key removed), not a first run: every write here carries the record, so
	// trusting the next ledger read would disarm the AccountID guard.
	if cur.Config != nil && cur.Accounts == nil {
		r.m.readFailures[SourceOutput]++
		return fmt.Errorf("%s: %s holds %s but not %s, the record of written AccountIDs; restore it (see the runbook)",
			SourceOutput, "the output", ConfigKey, AccountsKey)
	}
	seen, err := decodeAccounts(cur.Accounts)
	if err != nil {
		r.m.readFailures[SourceOutput]++
		return fmt.Errorf("%s: %w", SourceOutput, err)
	}
	state, err := r.Source.State(ctx)
	if err != nil {
		return r.readFailed(ctx, cur, SourceState, err)
	}
	c, err := r.Source.Confd(ctx)
	if err != nil {
		return r.readFailed(ctx, cur, SourceConfd, err)
	}
	res, err := Compute(state, c)
	if err != nil {
		return r.readFailed(ctx, cur, SourceState, err)
	}
	if bad := Conflicts(seen, res.Projections); len(bad) > 0 {
		r.m.refused[RefusedAccountChanged]++
		return fmt.Errorf("refused: %s; the ledger never moves or reuses an id, so this read is kept out",
			strings.Join(bad, "; "))
	}
	out, hash, err := Render(r.Template, res.Projections)
	if err != nil {
		r.m.refused[RefusedRender]++
		return fmt.Errorf("refused: %w", err)
	}
	for _, f := range res.Findings {
		r.logger().Warn("log projection: tenant not projected", "tenant", f.TenantID, "reason", f.Reason)
	}
	r.m.findings = map[string]int{}
	for _, f := range res.Findings {
		r.m.findings[f.Reason]++
	}
	for _, p := range res.Projections {
		if _, ok := seen[p.TenantID]; !ok {
			seen[p.TenantID] = p.AccountID
		}
	}
	accounts, err := json.Marshal(seen)
	if err != nil {
		return err
	}
	accounts = append(accounts, '\n')
	next := Stored{Config: out, Hash: hash, Accounts: accounts}
	// Measured on every run, written or not: the size grows with the
	// tenants, and the warning has to come before the refusal. An error
	// here is Put's own (no version read) and is recorded when Put returns it.
	if size, limit, err := r.Out.Bytes(cur, next); err == nil {
		r.m.outputBytes, r.m.outputLimit = size, limit
		if size > limit {
			r.m.refused[RefusedTooLarge]++
			return fmt.Errorf("refused: the output would hold %d bytes, over its limit of %d; the API server would refuse it (see the runbook)", size, limit)
		}
	}
	if !bytes.Equal(cur.Config, next.Config) || cur.Hash != next.Hash || !bytes.Equal(cur.Accounts, next.Accounts) {
		if err := r.put(ctx, cur, next); err != nil {
			return err
		}
	}
	r.m.projected = len(res.Projections)
	r.m.lastSuccess = float64(r.now().UnixNano()) / 1e9
	r.m.emptyFallback = 0
	return nil
}

func (r *Runner) put(ctx context.Context, prev, next Stored) error {
	if err := r.Out.Put(ctx, prev, next); err != nil {
		r.m.writeFailures++
		return fmt.Errorf("write: %w", err)
	}
	r.m.writes++
	r.m.hash = next.Hash
	return nil
}

// readFailed records the failure. When Out holds no config yet, it writes
// the template with no tenant (the platform copy only), so Vector can start.
func (r *Runner) readFailed(ctx context.Context, cur Stored, source string, err error) error {
	r.m.readFailures[source]++
	empty, hash, rerr := Render(r.Template, nil)
	if rerr != nil {
		return fmt.Errorf("%s: %w", source, err)
	}
	if cur.Config == nil {
		accounts := cur.Accounts
		if accounts == nil {
			accounts = []byte("{}\n")
		}
		if r.put(ctx, cur, Stored{Config: empty, Hash: hash, Accounts: accounts}) == nil {
			r.m.emptyFallback = 1
		}
	} else if bytes.Equal(cur.Config, empty) {
		// Judged by what Vector is given, not by who wrote it: a restarted
		// generator finds the fallback it wrote before and still reports it.
		r.m.emptyFallback = 1
	}
	return fmt.Errorf("%s: %w", source, err)
}

// Run runs Once every interval until ctx ends.
func (r *Runner) Run(ctx context.Context, interval time.Duration) {
	for {
		if err := r.Once(ctx); err != nil {
			r.logger().Error("log projection: run kept the last result", "error", err)
		}
		select {
		case <-ctx.Done():
			return
		case <-time.After(interval):
		}
	}
}

// metric names, served by WriteMetrics.
const (
	metricPrefix = "da_log_projection_"
)

// WriteMetrics writes the runner's metrics in the Prometheus text format.
func (r *Runner) WriteMetrics(w io.Writer) {
	r.mu.Lock()
	defer r.mu.Unlock()
	b := &strings.Builder{}
	gauge := func(name, help string, v float64) {
		fmt.Fprintf(b, "# HELP %s%s %s\n# TYPE %s%s gauge\n%s%s %s\n",
			metricPrefix, name, help, metricPrefix, name, metricPrefix, name, fmtFloat(v))
	}
	counter := func(name, help, label string, vals map[string]float64, keys []string) {
		fmt.Fprintf(b, "# HELP %s%s %s\n# TYPE %s%s counter\n", metricPrefix, name, help, metricPrefix, name)
		for _, k := range keys {
			fmt.Fprintf(b, "%s%s{%s=%q} %s\n", metricPrefix, name, label, k, fmtFloat(vals[k]))
		}
	}
	gauge("last_success_timestamp_seconds", "Unix time of the last run whose result is in force (0: none yet).", r.m.lastSuccess)
	gauge("projected_tenants", "Tenants in the result in force.", float64(r.m.projected))
	fmt.Fprintf(b, "# HELP %sunprojected_tenants Tenants the last usable run did not project although their flag asks for it, by reason.\n# TYPE %sunprojected_tenants gauge\n", metricPrefix, metricPrefix)
	for _, k := range []string{ReasonFlagUnread, ReasonNoAccount, ReasonTenantIDInvalid} {
		fmt.Fprintf(b, "%sunprojected_tenants{reason=%q} %d\n", metricPrefix, k, r.m.findings[k])
	}
	counter("read_failures_total", "Runs that could not use an input; the last result stayed in force.", "source",
		r.m.readFailures, []string{SourceState, SourceConfd, SourceOutput})
	counter("refused_total", "Runs whose result was refused; the last result stayed in force.", "reason",
		r.m.refused, []string{RefusedAccountChanged, RefusedRender, RefusedTooLarge})
	fmt.Fprintf(b, "# HELP %swrites_total Times the output was replaced.\n# TYPE %swrites_total counter\n%swrites_total %s\n",
		metricPrefix, metricPrefix, metricPrefix, fmtFloat(r.m.writes))
	fmt.Fprintf(b, "# HELP %swrite_failures_total Writes of the output that failed (another writer, an API error); the last result stayed in force.\n# TYPE %swrite_failures_total counter\n%swrite_failures_total %s\n",
		metricPrefix, metricPrefix, metricPrefix, fmtFloat(r.m.writeFailures))
	gauge("output_bytes", "What the last result holds in the output ConfigMap, counted as the API server counts it against output_limit_bytes; a result over the limit is refused (refused_total{reason=\"too_large\"}).", float64(r.m.outputBytes))
	gauge("output_limit_bytes", "The most the output ConfigMap may hold (0: no result measured yet).", float64(r.m.outputLimit))
	gauge("empty_fallback", "1 while the config in force is the template with no tenant, written because the output held none and no input was usable.", r.m.emptyFallback)
	fmt.Fprintf(b, "# HELP %sconfig_info The hash of the config in the output; every Vector pod should report the same (vector_projection_config_info).\n# TYPE %sconfig_info gauge\n", metricPrefix, metricPrefix)
	if r.m.hash != "" {
		fmt.Fprintf(b, "%sconfig_info{config_hash=%q} 1\n", metricPrefix, r.m.hash)
	}
	_, _ = io.WriteString(w, b.String())
}

func fmtFloat(v float64) string { return strconv.FormatFloat(v, 'g', -1, 64) }

// MetricsHandler serves WriteMetrics.
func (r *Runner) MetricsHandler() http.Handler {
	return http.HandlerFunc(func(w http.ResponseWriter, _ *http.Request) {
		w.Header().Set("Content-Type", "text/plain; version=0.0.4")
		r.WriteMetrics(w)
	})
}
