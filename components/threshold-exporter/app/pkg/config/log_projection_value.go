package config

import "strings"

// `_log_projection` (#4212, #4358): whether Vector copies a tenant's own
// platform logs into its log partition. Its reader is the tenant log
// projection generator (`tenant-api log-projection`, registry reader
// `log_projection`), not the exporter; the reading lives here, beside the
// other readings the write gate judges values by, so the generator and the
// gate share one (logprojection.FlagOf is this).
const (
	LogProjectionKey     = "_log_projection"
	LogProjectionEnable  = "enable"
	LogProjectionDisable = "disable"
)

// LogProjectionOf is the one reading of a `_log_projection` value: on for
// `enable`, off for `disable` or a null (no value), and ok=false for anything
// else — another spelling or case, surrounding space, a boolean, a mapping
// leaves the tenant unprojected: only the one word turns it on. A reserved
// key has no schedule (#3269): only the default is read.
func LogProjectionOf(sv ScheduledValue) (enabled, ok bool) {
	switch sv.Default {
	case LogProjectionEnable:
		return true, true
	case LogProjectionDisable, "":
		return false, true
	}
	return false, false
}

func logProjectionProblem(sv ScheduledValue) string {
	if _, ok := LogProjectionOf(sv); ok {
		return ""
	}
	return "it reads `" + LogProjectionEnable + "` or `" + LogProjectionDisable + "` only, exactly: lower case, no surrounding space"
}

func logProjectionReading(sv ScheduledValue) any {
	on, ok := LogProjectionOf(sv)
	switch {
	case !ok:
		return "unread:" + strings.TrimSpace(sv.Default)
	case on:
		return LogProjectionEnable
	}
	return LogProjectionDisable
}
