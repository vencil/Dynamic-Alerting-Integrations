package main

import (
	"net/http"
	"strings"
	"testing"

	"github.com/vencil/tenant-api/internal/handler"
)

// TestCheckAPIRoute: the rows registerAPIRoutes refuses at startup.
func TestCheckAPIRoute(t *testing.T) {
	t.Parallel()
	ep := handler.WithQuery(handler.NoQuery, http.NotFoundHandler())
	id := []func(http.Handler) http.Handler{handler.AcceptPathID(handler.TenantRead)}
	ok := apiRoute{Method: http.MethodGet, Mount: "/tenants/{id}", Path: "/", Params: id, Gate: gateTenantRead, Endpoint: ep}
	if err := checkAPIRoute(ok); err != nil {
		t.Fatalf("a well-formed row: %v", err)
	}
	for name, tc := range map[string]struct {
		edit func(*apiRoute)
		want string
	}{
		"gate left out":        {func(r *apiRoute) { r.Gate = 0 }, "no gate"},
		"gate out of range":    {func(r *apiRoute) { r.Gate = gateCount }, "no gate"},
		"no endpoint":          {func(r *apiRoute) { r.Endpoint = nil }, "no endpoint"},
		"param not declared":   {func(r *apiRoute) { r.Params = nil }, "{id} declared 0 times"},
		"param declared twice": {func(r *apiRoute) { r.Params = append(id, id...) }, "{id} declared 2 times"},
		"stray declaration":    {func(r *apiRoute) { r.Params = append(id, handler.AcceptPathParam("tenant", handler.TenantRead)) }, "declares {tenant}"},
		"star parameter":       {func(r *apiRoute) { r.Path = "/*" }, "* parameter"},
		"not a declaration":    {func(r *apiRoute) { r.Params = append(id, handler.SecurityHeaders) }, "declares no path parameter"},
		"gate first reads id":  {func(r *apiRoute) { r.GateFirst = true }, "GateFirst"},
		"audit not first":      {func(r *apiRoute) { r.Gate = gateAudit }, "must run first"},
		"tenant gate without {id}": {func(r *apiRoute) {
			r.Mount, r.Params = "/example/{tenant}", []func(http.Handler) http.Handler{handler.AcceptPathParam("tenant", handler.TenantRead)}
		}, "declares no {id}"},
	} {
		rt := ok
		tc.edit(&rt)
		if err := checkAPIRoute(rt); err == nil || !strings.Contains(err.Error(), tc.want) {
			t.Errorf("%s: %v, want an error naming %q", name, err, tc.want)
		}
	}
}

// TestRouteTableRowsAreWellFormed: every row of the shipped table passes
// checkAPIRoute and every gate mounts something — so registerAPIRoutes
// cannot panic in production on a row these tests did not build.
func TestRouteTableRowsAreWellFormed(t *testing.T) {
	t.Parallel()
	seen := map[string]bool{}
	for _, rt := range apiRoutes(&handler.Deps{}) {
		if err := checkAPIRoute(rt); err != nil {
			t.Error(err)
		}
		key := rt.Method + " " + rt.Mount + rt.Path
		if seen[key] {
			t.Errorf("%s: two rows", key)
		}
		seen[key] = true
	}
	for g := gateAuthenticated; g < gateCount; g++ {
		func() {
			defer func() {
				if r := recover(); r != nil {
					t.Errorf("gate %d: %v", g, r)
				}
			}()
			if len(g.middlewares(nil)) == 0 {
				t.Errorf("gate %d mounts nothing", g)
			}
		}()
	}
}
