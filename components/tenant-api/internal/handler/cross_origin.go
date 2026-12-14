package handler

import (
	"net/http"

	"github.com/vencil/tenant-api/internal/errkind"
)

// msgCrossOriginRefused is the fixed text of the 403 CrossOriginProtection
// answers. It echoes nothing of the request.
const msgCrossOriginRefused = "cross-origin request refused: a browser sent this request from another origin; " +
	"send it from the API's own origin, or not from a browser"

// CrossOriginProtection refuses a browser's cross-origin request with an
// unsafe method (#4831), with net/http's CrossOriginProtection: GET, HEAD and
// OPTIONS pass; any other method needs Sec-Fetch-Site same-origin or none
// (any other value is refused), and without it Origin's host must be the
// request's Host. A request with
// neither header is not a browser's (curl, da-tools, scripts) and passes.
//
// The identity is the oauth2-proxy session cookie, and whether a browser
// attaches it to a cross-origin request depends only on its SameSite
// attribute: lax still sends it from a sibling subdomain (same-site), none
// from any site, an unset attribute from any site in Firefox and Safari (as
// lax in Chromium), and try-local's dev bypass needs no cookie at all. No trusted-origin setting: the portal is served from the
// same origin as /api/ (ADR-027 §5), and no other browser caller exists.
//
// It runs before routing, so a refused request to a path no route serves is
// a 403 too, never a 404: the answer says nothing about which routes exist.
func CrossOriginProtection(next http.Handler) http.Handler {
	p := http.NewCrossOriginProtection()
	p.SetDenyHandler(http.HandlerFunc(crossOriginRefused))
	return p.Handler(next)
}

func crossOriginRefused(w http.ResponseWriter, r *http.Request) {
	WriteKind(w, r, errkind.CrossOriginRefused, msgCrossOriginRefused)
}
