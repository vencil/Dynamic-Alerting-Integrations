package handler

import "net/http"

// The handlers that read QueryValues(r), each behind the query its route
// declares (cmd/server routes_table.go): QueryValues(r) holds only what WithQuery
// judged, so a handler called bare would panic reading a parameter.

func searchRoute(d *Deps) http.HandlerFunc {
	return WithQuery(SearchQuery, SearchTenants(d)).ServeHTTP
}

func discoverRoute(d *Deps) http.HandlerFunc {
	return WithQuery(DiscoverQuery, DiscoverMetrics(d)).ServeHTTP
}

func listPRsRoute(d *Deps) http.HandlerFunc {
	return WithQuery(PRQuery, ListPRs(d)).ServeHTTP
}

func accessReportRoute(d *Deps) http.HandlerFunc {
	return WithQuery(AccessReportQuery, GetTenantAccessReport(d)).ServeHTTP
}

func dryRunAccessReportRoute(d *Deps) http.HandlerFunc {
	return WithQuery(AccessReportQuery, DryRunTenantAccessReport(d)).ServeHTTP
}

func batchRoute(d *Deps) http.HandlerFunc {
	return WithQuery(BatchQuery, BatchTenants(d)).ServeHTTP
}

func groupBatchRoute(d *Deps) http.HandlerFunc {
	return WithQuery(BatchQuery, GroupBatch(d)).ServeHTTP
}
