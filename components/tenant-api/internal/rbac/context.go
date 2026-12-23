package rbac

import (
	"context"
	"errors"
	"strings"
)

type contextKey int

const keyPrincipal contextKey = 0

// errMissingIdentity is returned by HeaderResolver.Resolve when the email
// header is absent; the RBAC gate answers a request with no principal 401
// with its message.
var errMissingIdentity = errors.New("missing identity: the request carries no authenticated caller (oauth2-proxy injected no email header)")

// parseForwardedGroups splits an X-Forwarded-Groups header value into a slice
// of non-empty, trimmed group names. Extracted verbatim from the middleware's
// former inline loop so HeaderResolver and any other caller parse groups
// identically (empty entries are dropped; an empty/absent header → nil).
func parseForwardedGroups(raw string) []string {
	var groups []string
	for _, g := range strings.Split(raw, ",") {
		g = strings.TrimSpace(g)
		if g != "" {
			groups = append(groups, g)
		}
	}
	return groups
}

// withPrincipal stores the caller in ctx. Only ResolveIdentity and the dev
// bypass call it (ADR-305 §2).
func withPrincipal(ctx context.Context, p *VerifiedPrincipal) context.Context {
	return context.WithValue(ctx, keyPrincipal, p)
}

// RequestEmail returns the caller's email — the email of RequestPrincipal —
// or "" when the request carries no principal.
func RequestEmail(r interface{ Context() context.Context }) string {
	if p := RequestPrincipal(r); p != nil {
		return p.Email
	}
	return ""
}

// RequestPrincipal returns the caller ResolveIdentity (or the dev bypass)
// attached, or nil when there is none — on the TCP listener there never is.
// It is set before the RBAC gate runs, so the rate limiter and the request
// log read it too (ADR-305 §2).
func RequestPrincipal(r interface{ Context() context.Context }) *VerifiedPrincipal {
	v, _ := r.Context().Value(keyPrincipal).(*VerifiedPrincipal)
	return v
}
