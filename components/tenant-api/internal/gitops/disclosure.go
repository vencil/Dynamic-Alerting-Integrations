package gitops

import (
	"context"
	"log/slog"
	"sort"

	cfg "github.com/vencil/threshold-exporter/pkg/config"
)

// replaceUnparseableKey is the context key WithReplaceUnparseable sets.
type replaceUnparseableKey struct{}

// WithReplaceUnparseable marks ctx as carrying a caller with platform-wide
// write permission, allowing Put / PutPR / PreviewPut to
// replace a current tenant file that cannot be parsed
// (#2405). Absent the mark, such a write is refused. The permission decision is
// the handler's (rbac.PlatformUnrestricted); the Writer only reads the bit, so
// the check stays under the writer lock, on the file the write lands on.
func WithReplaceUnparseable(ctx context.Context) context.Context {
	return context.WithValue(ctx, replaceUnparseableKey{}, true)
}

func replaceUnparseableAllowed(ctx context.Context) bool {
	ok, _ := ctx.Value(replaceUnparseableKey{}).(bool)
	return ok
}

// TenantNames answers, for one caller, whether a message may name a tenant
// other than the one being written: a file can declare several tenants, and
// a validation message about one of them names it and its keys (#3039). The
// handler builds it (the one rule it shares with the partial-write refusal
// and the generator findings, #1530); the Writer reads it off the context
// (WithTenantNames).
type TenantNames func(tenantID string) bool

// Shown reports whether a message may name tenantID. A nil TenantNames names
// none: a path that forgets to set it withholds rather than discloses.
func (n TenantNames) Shown(tenantID string) bool {
	return n != nil && n(tenantID)
}

// tenantNamesKey is the context key WithTenantNames sets.
type tenantNamesKey struct{}

// WithTenantNames marks ctx with the caller's TenantNames, read by every
// validation the Writer runs for the request (Put / WriteBatch / PutPR /
// WritePRBatch / PreviewPut).
func WithTenantNames(ctx context.Context, n TenantNames) context.Context {
	return context.WithValue(ctx, tenantNamesKey{}, n)
}

// TenantNamesOf is the TenantNames WithTenantNames set on ctx, or nil.
func TenantNamesOf(ctx context.Context) TenantNames {
	n, _ := ctx.Value(tenantNamesKey{}).(TenantNames)
	return n
}

// The texts standing in for validation messages about a tenant the caller
// may not be told about (DiscloseKeyValidation); the messages stay in the
// server log. No count: like the group endpoints' "another member you cannot
// view" (#1530), they say only that there is something.
const (
	msgOtherPlaceErrors  = "another place in the file has problems (the details are in the server log)"
	msgOtherPlaceNotices = "another place in the file has notices (the details are in the server log)"
)

// DiscloseKeyValidation flattens kv for the writer or reader of tenantID:
// the platform's and tenantID's messages, then those of each other tenant
// names shows, in tenant order. The messages about any other tenant are
// replaced by one line per channel, and logged — they still block a write
// as before; only the text changes (#3039).
func DiscloseKeyValidation(tenantID string, kv cfg.KeyValidationByTenant, names TenantNames) (errs, notices []string) {
	errs = append(errs, kv.Platform.Errors...)
	notices = append(notices, kv.Platform.Notices...)
	errs = append(errs, kv.Tenants[tenantID].Errors...)
	notices = append(notices, kv.Tenants[tenantID].Notices...)
	others := make([]string, 0, len(kv.Tenants))
	for tid := range kv.Tenants {
		if tid != tenantID {
			others = append(others, tid)
		}
	}
	sort.Strings(others)
	var hiddenErrs, hiddenNotices bool
	for _, tid := range others {
		v := kv.Tenants[tid]
		// Before Shown, not after: each Shown is an RBAC org-read check that
		// logs and counts a deny (tenant_api_scope_denied_total), so asking about a tenant with nothing to say would
		// count a deny no message depended on — O(tenants) of them, under
		// the writer lock, for a large flat file.
		if len(v.Errors)+len(v.Notices) == 0 {
			continue
		}
		if names.Shown(tid) {
			errs = append(errs, v.Errors...)
			notices = append(notices, v.Notices...)
			continue
		}
		hiddenErrs = hiddenErrs || len(v.Errors) > 0
		hiddenNotices = hiddenNotices || len(v.Notices) > 0
		slog.Warn("tenant config validation: messages about another tenant in the file withheld from the caller",
			"tenant", tenantID, "about", tid, "errors", v.Errors, "notices", v.Notices)
	}
	if hiddenErrs {
		errs = append(errs, msgOtherPlaceErrors)
	}
	if hiddenNotices {
		notices = append(notices, msgOtherPlaceNotices)
	}
	return errs, notices
}
