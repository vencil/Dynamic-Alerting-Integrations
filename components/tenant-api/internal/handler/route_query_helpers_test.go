package handler

import "net/http"

// The handlers that read Query(r), each behind the query its route declares
// (cmd/server routes.go): Query(r) returns only what AcceptQuery let through,
// so a test that calls the handler bare would read no query at all.

func searchRoute(d *Deps) http.HandlerFunc {
	return AcceptQuery(SearchQuery...)(SearchTenants(d)).ServeHTTP
}

func discoverRoute(d *Deps) http.HandlerFunc {
	return AcceptQuery(DiscoverQuery...)(DiscoverMetrics(d)).ServeHTTP
}

func listPRsRoute(d *Deps) http.HandlerFunc {
	return AcceptQuery(PRQuery...)(ListPRs(d)).ServeHTTP
}

func accessReportRoute(d *Deps) http.HandlerFunc {
	return AcceptQuery(AccessReportQuery...)(GetTenantAccessReport(d)).ServeHTTP
}

func dryRunAccessReportRoute(d *Deps) http.HandlerFunc {
	return AcceptQuery(AccessReportQuery...)(DryRunTenantAccessReport(d)).ServeHTTP
}

func batchRoute(d *Deps) http.HandlerFunc {
	return AcceptQuery(BatchQuery...)(BatchTenants(d)).ServeHTTP
}

func groupBatchRoute(d *Deps) http.HandlerFunc {
	return AcceptQuery(BatchQuery...)(GroupBatch(d)).ServeHTTP
}
