package rbac

// Dev-auth-bypass: a LOCAL-DEV-ONLY substitute for the oauth2-proxy identity
// layer. See ADR-022 for the decision + the five-layer safety rationale.
//
// Layers:
//  1. Default OFF — the middleware is only mounted when --dev-bypass-auth is set.
//  2. Observability tripwire — every response carries `X-Dev-Auth-Bypass: active`,
//     /metrics exposes `tenant_api_dev_auth_bypass_active 1`, and startup logs a
//     loud WARN, so the mode is impossible to run unnoticed in ANY environment.
//  3. Runtime poison pill — DevBypassK8sGuard panics if the flag is set inside a
//     Kubernetes cluster (production), which SAST cannot see at deploy time.
//  4. SAST block — #448 IaC lint forbids TA_DEV_BYPASS_AUTH in helm/k8s manifests.
//  5. Loopback Host only — the identity is injected only when the request's
//     Host names this machine (see isLoopbackHost). The bypass needs no
//     cookie, so without this any page whose name the attacker re-points at
//     127.0.0.1 (DNS rebinding) is same-origin with it and reads and writes
//     as the dev administrator; such a request names the attacker's host.
//
// Identity-only: this injects an identity when the upstream proxy did not; RBAC
// is still fully enforced against the injected group. It does NOT grant extra
// permissions — the injected group's access comes from _rbac.yaml as usual.
//
// ADR-027 §2, §3: the bypass injects an identity OBJECT, never a header, and
// only on the UDS plane: it is mounted after ResolveIdentity on the router the
// UDS listener serves, so the TCP listener (no identity at all) never sees it.

import (
	"log/slog"
	"net"
	"net/http"
	"net/netip"
	"strings"
)

// DevBypassMiddleware attaches a dev identity (email + groups) to a request
// that ResolveIdentity gave none and whose Host is a loopback name (Layer 5),
// and marks every response with the `X-Dev-Auth-Bypass: active` tripwire
// header (Layer 2). A request with another Host gets no identity, so RBAC
// answers it 401 as for any caller without one, and a WARN line names the
// Host. A real identity from the oauth2-proxy headers is never overridden.
// Mounted only when --dev-bypass-auth is set, and only after ResolveIdentity.
func DevBypassMiddleware(devEmail, devGroups string) func(http.Handler) http.Handler {
	dev := VerifiedPrincipal{
		Subject:   devEmail,
		Email:     devEmail,
		Groups:    parseForwardedGroups(devGroups),
		Source:    SourceDevBypass,
		Assurance: AssuranceHopAttested,
	}
	return func(next http.Handler) http.Handler {
		return http.HandlerFunc(func(w http.ResponseWriter, r *http.Request) {
			// Layer 2 tripwire: make the dangerous mode detectable on every
			// response (monitoring / proxies / curl -I), in any environment.
			w.Header().Set("X-Dev-Auth-Bypass", "active")

			if RequestPrincipal(r) == nil {
				if !isLoopbackHost(r.Host) {
					// The request log names the path; this line names the Host.
					slog.Warn("dev bypass: non-loopback Host, no identity injected",
						"host", r.Host, "method", r.Method)
					next.ServeHTTP(w, r)
					return
				}
				p := dev
				p.Groups = append([]string(nil), dev.Groups...)
				r = r.WithContext(withPrincipal(r.Context(), &p))
			}
			next.ServeHTTP(w, r)
		})
	}
}

// isLoopbackHost reports whether host, a request's Host, names this machine:
// localhost or a name under it (RFC 6761: they resolve to loopback, and
// browsers do not ask DNS for them), or a loopback address (127.0.0.0/8,
// ::1). Any port is dropped, case is ignored, and one trailing dot is
// allowed. Only the Host is read, never X-Forwarded-Host or Forwarded: the
// browser sets Host from the name it resolved, and the forwarding headers
// are whatever the page chose to send. An empty Host is not loopback.
func isLoopbackHost(host string) bool {
	if h, _, err := net.SplitHostPort(host); err == nil {
		host = h
	} else if strings.HasPrefix(host, "[") && strings.HasSuffix(host, "]") {
		host = host[1 : len(host)-1]
	}
	host = strings.TrimSuffix(strings.ToLower(host), ".")
	if host == "localhost" || (strings.HasSuffix(host, ".localhost") && len(host) > len(".localhost")) {
		return true
	}
	addr, err := netip.ParseAddr(host)
	return err == nil && addr.Unmap().IsLoopback()
}

// InKubernetes reports whether the process is running inside a Kubernetes
// cluster. Signals: the kubelet-injected KUBERNETES_SERVICE_HOST env var
// (present in every normal pod) and the default service-account token mount.
// The funcs are injectable so the guard is unit-testable without a cluster.
func InKubernetes(getenv func(string) string, exists func(string) bool) bool {
	if getenv("KUBERNETES_SERVICE_HOST") != "" {
		return true
	}
	return exists("/var/run/secrets/kubernetes.io")
}

// DevBypassK8sGuard panics if --dev-bypass-auth is requested inside a
// Kubernetes cluster (Layer 3 runtime poison pill). Fail-closed: an auth
// bypass must NEVER run in a production cluster. SAST (Layer 4) blocks the
// env var from manifests at deploy time; this is the runtime backstop for
// manual or extreme misconfiguration that SAST cannot see.
func DevBypassK8sGuard(getenv func(string) string, exists func(string) bool) {
	if InKubernetes(getenv, exists) {
		panic("FATAL: --dev-bypass-auth is strictly forbidden inside Kubernetes clusters " +
			"(KUBERNETES_SERVICE_HOST or serviceaccount mount detected). This flag is local-dev-only.")
	}
}
