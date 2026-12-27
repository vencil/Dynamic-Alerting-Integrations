package handler

import (
	"fmt"
	"io"
	"strings"
)

// metricFamily is one family /metrics serves: its "# TYPE" line, spelled
// out as a literal because pkg/metricdecl reads the served families off
// those literals (scripts/tools/metric_labels.json), and its HELP text.
type metricFamily struct {
	typeLine string
	help     string
}

// name is the family's name, read off its "# TYPE" line.
func (f metricFamily) name() string { return strings.Fields(f.typeLine)[2] }

// writeHeader writes the family's "# HELP" and "# TYPE" lines.
func (f metricFamily) writeHeader(w io.Writer) {
	_, _ = fmt.Fprintf(w, "# HELP %s %s\n%s", f.name(), f.help, f.typeLine)
}

// The metric families /metrics serves, grouped by the file whose writer
// writes them (MetricsHandler and the write*Metrics functions). A family's
// HELP text is its one description: comments at the writers do not say again
// what it counts. The text is part of the exposition (testdata/metrics.golden).

var (
	famUp = metricFamily{"# TYPE tenant_api_up gauge\n",
		"Whether the tenant-api is up."}
	famUptimeSeconds = metricFamily{"# TYPE tenant_api_uptime_seconds gauge\n",
		"Seconds since tenant-api started."}
	famRequestsTotal = metricFamily{"# TYPE tenant_api_requests_total counter\n",
		"API requests served."}
	famErrorsTotal = metricFamily{"# TYPE tenant_api_errors_total counter\n",
		"API requests answered with a status of 400 or above."}
	famRateLimitRejectionsTotal = metricFamily{"# TYPE tenant_api_rate_limit_rejections_total counter\n",
		"Requests denied by the per-caller rate limiter; stays 0 when it is off."}
	famRateLimitActiveCallers = metricFamily{"# TYPE tenant_api_rate_limit_active_callers gauge\n",
		"Callers with at least one request inside the rolling window; 0 when the rate limiter is off. TenantApiReadHANeeded reads its 7-day average."}
	famFederationOrphanedTokens = metricFamily{"# TYPE tenant_api_federation_orphaned_tokens gauge\n",
		"Live federation token records whose tenant is no longer in conf.d."}
	famFederationOrphanedSubsetFiles = metricFamily{"# TYPE tenant_api_federation_orphaned_subset_files gauge\n",
		"Tenants no longer in conf.d that still have a federation subset record in the tenant-api state store (name kept from when subsets were conf.d/_federation/ files)."}
	famFederationOrphanUnreadFiles = metricFamily{"# TYPE tenant_api_federation_orphan_unread_files gauge\n",
		"conf.d files the orphan detector's latest pass that read conf.d could not read for their tenants; non-zero means that pass judged nothing and the orphan gauges are older than it (0 if no pass has judged yet)."}
	famDevAuthBypassActive = metricFamily{"# TYPE tenant_api_dev_auth_bypass_active gauge\n",
		"1 if --dev-bypass-auth is enabled (LOCAL DEV ONLY; must be 0 in production)."}
	famHumanSocketUp = metricFamily{"# TYPE tenant_api_human_socket_up gauge\n",
		"1 if the human-plane Unix socket answered the readiness self-dial (ADR-305 §2; only present when --human-socket is set)."}
	famForgeCircuitState = metricFamily{"# TYPE tenant_api_forge_circuit_state gauge\n",
		"PR mode only: circuit breaker of the forge API (0=closed, 1=half-open, 2=open). While open, writes answer 503."}
	famForgePrConflicts = metricFamily{"# TYPE tenant_api_forge_pr_conflicts gauge\n",
		"PR mode only, after the first sync: tracked PRs/MRs in merge conflict at the last tracker sync."}
	famBuiltinDefaultsInfo = metricFamily{"# TYPE tenant_api_builtin_defaults_info gauge\n",
		"The built-in defaults table this tenant-api was compiled with: the default-armed thresholds and their platform values its write check and /effective lay under the root _defaults.yaml. Info metric, always 1; digest names the table. The threshold-exporter serves its own as da_config_builtin_defaults_info; the platform rule pack fires BuiltinDefaultsDigestMismatch while it differs from the pack's."}
	famWritesTotal = metricFamily{"# TYPE tenant_api_writes_total counter\n",
		"Write attempts to the config repository by result: one per git commit or PR/MR attempt (a batch counts once). ok = 2xx, conflict = 409, error = server-side failure: 5xx/429, the forge refusing tenant-api's own token (403), a batch committed but not finished cleanly (409 committed: true; its commit is written). Requests refused as invalid or forbidden, and failures after the client went away, are not counted."}
	famFederationTokenHistoryWriteErrorsTotal = metricFamily{"# TYPE tenant_api_federation_token_history_write_errors_total counter\n",
		"Federation token history writes that failed, timed out or panicked. The revocation or issuance the write followed is unaffected; the entry is unconfirmed and may be missing (a timed-out write can still complete in the background)."}
	famFederationTokenHistoryWritesSkippedTotal = metricFamily{"# TYPE tenant_api_federation_token_history_writes_skipped_total counter\n",
		"Federation token history writes skipped because the history ConfigMap is missing or tenant-api has no access to it."}
	famFederationTokenHistoryDroppedTotal = metricFamily{"# TYPE tenant_api_federation_token_history_dropped_total counter\n",
		"Federation token history entries evicted by their kind's cap (revoked and expired are capped separately) or trimmed to keep the document within a ConfigMap's size limit (oldest expired first); entries ageing out of the retention are not counted."}
	famScopeDeniedTotal = metricFamily{"# TYPE tenant_api_scope_denied_total counter\n",
		"Decisions a scope axis denied, by axis: a rule matched the caller and the tenant but its environments/domains or org-scope did not pass, and no other rule granted (an unlabeled tenant fails every restricting rule; ADR-305 §7). The list plane counts each hidden tenant per list request."}
	famConfigReloadFailuresTotal = metricFamily{"# TYPE tenant_api_config_reload_failures_total counter\n",
		"Config reload failures by manager, from either reload path (periodic WatchLoop tick or post-write Reload). On failure the manager keeps serving the LAST-GOOD snapshot, so the edited config silently does not take effect — alert on a sustained increase() (monotonic counter)."}
	famConfigLastReloadSuccessful = metricFamily{"# TYPE tenant_api_config_last_reload_successful gauge\n",
		"Whether each config manager's LAST reload succeeded (1), or failed and is serving stale last-good config — or was never reported because the manager is not wired to the observer (0). Unlike the failure counter, whose growth depends on the retry cadence, it is 0 from the first failure and stays 0 until a load succeeds — alert on == 0."}
	famPolicyAvailable = metricFamily{"# TYPE tenant_api_policy_available gauge\n",
		"Whether the generator container can judge writes (1): its status endpoint reports the deployment policy file usable, da-read and da-guard present and the generator not older than the policy requires, nor than the key verdict tenant-api refuses on, nor without the render capability. 0 when it cannot, or when its status cannot be read: every content-changing write then answers 503 (POLICY_UNAVAILABLE / VALIDATOR_UNAVAILABLE). Alert on == 0."}
	famGeneratorRejectionsTotal = metricFamily{"# TYPE tenant_api_generator_rejections_total counter\n",
		"Writes the generator container gave no verdict on (GENERATOR_REJECTED, GENERATOR_BUSY), by reason; nothing of them was written."}
	famGeneratorScrapeSuccess = metricFamily{"# TYPE tenant_api_generator_scrape_success gauge\n",
		"Whether the generator container's /metrics was read on this scrape and appended (its da_generator_* families). 0: not appended."}
	famAsyncTaskPanicsTotal = metricFamily{"# TYPE tenant_api_async_task_panics_total counter\n",
		"Async batch tasks whose work panicked; each was marked failed and the worker went on. Should stay 0 (the tenant-api log has the panic and stack per task id)."}
	famStoreUnreadableEntries = metricFamily{"# TYPE tenant_api_store_unreadable_entries gauge\n",
		"Entries of tenant-api's own conf.d copy the server cannot read and git cannot hold (a FIFO/socket/device named like a config file, a failed read, an unlistable directory, a failed stat that is not an unresolvable link), by reason, from the last successful scrape-time walk (with a minimum interval; absent until one succeeds). While > 0 every write answers 500 TENANT_STORE_FAULT. Alert on > 0."}
	famStoreScanLastSuccessTimestampSeconds = metricFamily{"# TYPE tenant_api_store_scan_last_success_timestamp_seconds gauge\n",
		"Unix time of the last successful walk behind tenant_api_store_unreadable_entries (absent until one succeeds; a failed walk does not move it). Alert when old or absent while tenant-api is up."}
	famBaseSyncLastSuccessTimestampSeconds = metricFamily{"# TYPE tenant_api_base_sync_last_success_timestamp_seconds gauge\n",
		"PR mode only: Unix time tenant-api's copy of the config repository was last known to be at the remote base branch (0 = not since the start). While it stands still, reads may answer old content; a write fetches the remote base for itself. Alert when old."}
)

// metricFamilies is every family above, for the checks on them.
var metricFamilies = []metricFamily{
	famUp,
	famUptimeSeconds,
	famRequestsTotal,
	famErrorsTotal,
	famRateLimitRejectionsTotal,
	famRateLimitActiveCallers,
	famFederationOrphanedTokens,
	famFederationOrphanedSubsetFiles,
	famFederationOrphanUnreadFiles,
	famDevAuthBypassActive,
	famHumanSocketUp,
	famForgeCircuitState,
	famForgePrConflicts,
	famBuiltinDefaultsInfo,
	famWritesTotal,
	famFederationTokenHistoryWriteErrorsTotal,
	famFederationTokenHistoryWritesSkippedTotal,
	famFederationTokenHistoryDroppedTotal,
	famScopeDeniedTotal,
	famConfigReloadFailuresTotal,
	famConfigLastReloadSuccessful,
	famPolicyAvailable,
	famGeneratorRejectionsTotal,
	famGeneratorScrapeSuccess,
	famAsyncTaskPanicsTotal,
	famStoreUnreadableEntries,
	famStoreScanLastSuccessTimestampSeconds,
	famBaseSyncLastSuccessTimestampSeconds,
}
