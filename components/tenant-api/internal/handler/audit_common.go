package handler

import (
	"net/http"

	"github.com/vencil/threshold-exporter/pkg/strictquery"
)

// The projection parameters of the two access-report endpoints — GET
// .../access-report and POST .../access-report/dry-run. Both are enums, so
// a typo'd ?view=redcated is a 400 at the route, never a fall back to the
// FULL report.
var (
	includeParam = strictquery.Enum("include", "org_values").
			Describe("Opt-in expansions: org_values adds the derived org identifiers.")
	viewParam = strictquery.Enum("view", "full", "redacted").Default("full").
			Describe("Report projection.")
)

// AccessReportQuery is the query both access-report routes take.
var AccessReportQuery = strictquery.Declare(includeParam, viewParam)

// accessReportProjection is the projection the request asked for.
func accessReportProjection(r *http.Request) (includeOrgValues, redacted bool) {
	q := QueryValues(r)
	_, includeOrgValues = includeParam.From(q) // org_values is its one value
	return includeOrgValues, viewParam.Get(q) == "redacted"
}
