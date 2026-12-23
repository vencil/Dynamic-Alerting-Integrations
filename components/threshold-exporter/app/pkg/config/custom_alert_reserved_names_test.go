package config

import (
	"sort"
	"strings"
	"testing"

	"github.com/prometheus/prometheus/promql/parser"
)

// Every word the lexer knows (ItemTypeStr holds the keywords once the package
// is initialised) plus the two number words, as a metric name: the gate
// refuses exactly the ones the parser does.
func TestPromQLReservedNames_MatchPrometheusParser(t *testing.T) {
	words := map[string]bool{"inf": true, "nan": true}
	for _, s := range parser.ItemTypeStr {
		if customAlertMetricRe.MatchString(s) {
			words[strings.ToLower(s)] = true
		}
	}
	if len(words) < 20 {
		t.Fatalf("only %d words read from the lexer: the corpus is hollow", len(words))
	}
	for w := range promqlReservedNames {
		words[w] = true
	}
	p := parser.NewParser(parser.Options{})
	names := make([]string, 0, len(words))
	for w := range words {
		names = append(names, w, strings.ToUpper(w[:1])+w[1:])
	}
	sort.Strings(names)
	for _, w := range names {
		_, bare := p.ParseExpr("sum by (tenant) (" + w + ")")
		_, rate := p.ParseExpr("rate(" + w + `{a="b"}[5m])`)
		refused := bare != nil || rate != nil
		if got := validateCustomAlertMetric(w, "metric") != nil; got != refused {
			t.Errorf("%q: gate refuses=%v, parser refuses=%v (%v / %v)", w, got, refused, bare, rate)
		}
	}
}
