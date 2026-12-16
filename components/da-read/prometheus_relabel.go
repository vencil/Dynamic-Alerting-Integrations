package main

import (
	"bytes"
	"encoding/json"
	"fmt"
	"regexp"
	"regexp/syntax"
	"sort"
	"strings"

	"github.com/prometheus/common/model"
	"github.com/prometheus/prometheus/config"
	"github.com/prometheus/prometheus/model/labels"
	"github.com/prometheus/prometheus/model/relabel"
	"github.com/prometheus/prometheus/scrape"
)

// `da-read prometheus-relabel -`: what labels a scrape job's relabelling
// leaves on a target and on its samples, run by Prometheus' own code.
//
// The scrape-contract lint (scripts/tools/lint/check_scrape_reachability.py)
// asks whether a job ends with `namespace`, `pod` and `job` copied from the
// target. It used to answer by modelling relabel semantics in Python, and
// each review round found another variant the model missed (a target_label
// written through a template, a source label rewritten by an earlier step, a
// labelmap whose regex cannot spell the label). Here the job's
// relabel_configs run through scrape.PopulateLabels — what Prometheus' scrape
// manager calls for every discovered target — and its metric_relabel_configs
// through relabel.ProcessBuilder on a sample merged with the target's labels
// as the scrape loop merges them (scrape.go mutateSampleLabels).
//
// Standard input is one JSON object:
//
//	{"config": <prometheus.yml text>,
//	 "target": {<label>: <value>, …},   the discovered target (__meta_*, __address__)
//	 "metric": <a metric name>,         the sample's __name__
//	 "labels": [<label>, …]}            the labels the caller judges
//
// and stdout, one entry per scrape config in the file's order:
//
//	{"documents": [[{"job_name": <name>,
//	                 "target": {<label>: <value>} or null,
//	                 "series": {<label>: <value>} or null,
//	                 "problem": null or <why Prometheus drops the target>,
//	                 "undecided": [<label>, …]}, …]]}
//
// ⛔ The filtering actions (keep, drop, keepequal, dropequal) are taken out
// of both lists before they run. They never change a label, so the labels a
// target that survives them carries are exactly what the other steps, in
// order, make of it; leaving them in would only tell whether this one probe
// is selected, which the caller judges elsewhere. "series" is null only when
// "target" is (a problem).
//
// A labelmap reads label NAMES, and a real target's names are not the
// probe's. So for every labelmap step (and every label in "labels") the
// probe gains a label that step would map onto that label, when one can be
// built from its regex and replacement (labelmapWitness), with a value no
// other label has: then whether the mapped value survives is again
// Prometheus' answer. A step in relabel_configs is given only `__meta_*`
// names (what service discovery hands a target); one in
// metric_relabel_configs any name not starting with `__` (what an exporter
// can expose). For a replacement with more than one reference to a group
// the regex has no such name is built: a label it can spell is reported in
// "undecided" instead, which the caller cannot take as copied.
//
// What this does not decide: a step whose regex fires only on some values
// (`regex: kube-.*`) is run on the probe's values alone.

// relabelRequest is the standard input of `prometheus-relabel`.
type relabelRequest struct {
	Config string            `json:"config"`
	Target map[string]string `json:"target"`
	Metric string            `json:"metric"`
	Labels []string          `json:"labels"`
}

// relabelResult is one scrape config's answer.
type relabelResult struct {
	JobName string            `json:"job_name"`
	Target  map[string]string `json:"target"`
	Series  map[string]string `json:"series"`
	Problem *string           `json:"problem"`
	// Undecided is the labels of "labels" some labelmap step may map
	// another name onto without da-read building such a name (a replacement
	// with more than one reference): the caller cannot take them as copied.
	Undecided []string `json:"undecided"`
}

// relabelForeignValue is the value of every label the probe gains for a
// labelmap step: no caller's probe value is this.
const relabelForeignValue = "da-read-relabel-foreign"

// relabelRequestOf decodes the standard input of `prometheus-relabel`.
func relabelRequestOf(data []byte) (relabelRequest, error) {
	var req relabelRequest
	dec := json.NewDecoder(bytes.NewReader(data))
	dec.DisallowUnknownFields()
	if err := dec.Decode(&req); err != nil {
		return req, err
	}
	if dec.More() {
		return req, fmt.Errorf("more than one JSON value")
	}
	if req.Config == "" {
		return req, fmt.Errorf(`"config" is missing or empty`)
	}
	if req.Metric == "" {
		return req, fmt.Errorf(`"metric" is missing or empty`)
	}
	if req.Target == nil {
		return req, fmt.Errorf(`"target" is missing`)
	}
	return req, nil
}

// readPrometheusRelabel answers `prometheus-relabel` for *req*. An error is
// the config refused, as `prometheus` refuses it.
func readPrometheusRelabel(req relabelRequest) ([]byte, error) {
	cfg, err := loadPrometheusChecked([]byte(req.Config))
	if err != nil {
		return nil, err
	}
	results := make([]relabelResult, 0, len(cfg.ScrapeConfigs))
	for _, sc := range cfg.ScrapeConfigs {
		results = append(results, relabelJob(sc, req))
	}
	return json.Marshal(struct {
		Documents [][]relabelResult `json:"documents"`
	}{Documents: [][]relabelResult{results}})
}

// isFilter is whether a relabel action only selects (never writes a label).
func isFilter(a relabel.Action) bool {
	switch a {
	case relabel.Keep, relabel.Drop, relabel.KeepEqual, relabel.DropEqual:
		return true
	}
	return false
}

// writing is *cfgs* without its filtering steps.
func writing(cfgs []*relabel.Config) []*relabel.Config {
	out := make([]*relabel.Config, 0, len(cfgs))
	for _, c := range cfgs {
		if !isFilter(c.Action) {
			out = append(out, c)
		}
	}
	return out
}

// relabelJob runs one scrape config on the probe of *req*.
func relabelJob(sc *config.ScrapeConfig, req relabelRequest) relabelResult {
	res := relabelResult{JobName: sc.JobName, Undecided: []string{}}
	run := *sc
	run.RelabelConfigs = writing(sc.RelabelConfigs)
	run.MetricRelabelConfigs = writing(sc.MetricRelabelConfigs)

	tLabels := model.LabelSet{}
	for k, v := range req.Target {
		tLabels[model.LabelName(k)] = model.LabelValue(v)
	}
	targetProbes, undecided := labelmapProbes(run.RelabelConfigs, req.Labels, isMetaName)
	sampleProbes, undecidedToo := labelmapProbes(run.MetricRelabelConfigs, req.Labels, isExposableName)
	res.Undecided = unionSorted(undecided, undecidedToo)
	for _, name := range targetProbes {
		if _, ok := tLabels[model.LabelName(name)]; !ok {
			tLabels[model.LabelName(name)] = relabelForeignValue
		}
	}

	lb := labels.NewBuilder(labels.EmptyLabels())
	target, err := scrape.PopulateLabels(lb, &run, tLabels, nil)
	if err != nil {
		p := err.Error()
		res.Problem = &p
		return res
	}
	if target.IsEmpty() {
		// Only a filtering step drops a target, and none is left.
		p := "the target was dropped by relabelling"
		res.Problem = &p
		return res
	}
	res.Target = target.Map()

	sample := labels.NewBuilder(labels.FromStrings(model.MetricNameLabel, req.Metric))
	for _, name := range sampleProbes {
		if name != model.MetricNameLabel && sample.Get(name) == "" {
			sample.Set(name, relabelForeignValue)
		}
	}
	series := mergeTarget(sample.Labels(), target, sc.HonorLabels)
	sb := labels.NewBuilder(series)
	if relabel.ProcessBuilder(sb, run.MetricRelabelConfigs...) {
		res.Series = sb.Labels().Map()
	} else {
		p := "the sample was dropped by metric relabelling"
		res.Problem = &p
	}
	return res
}

// mergeTarget attaches the target's labels to a sample's as the scrape loop
// does (scrape.go mutateSampleLabels, which is not exported): labels
// starting with `__` stay off; with honor_labels the sample's own win, else
// the target's do and a clashing sample label is kept as exported_<name>.
func mergeTarget(sample, target labels.Labels, honor bool) labels.Labels {
	lb := labels.NewBuilder(sample)
	var clashing []labels.Label
	target.Range(func(l labels.Label) {
		if strings.HasPrefix(l.Name, model.ReservedLabelPrefix) {
			return
		}
		if honor {
			if !sample.Has(l.Name) {
				lb.Set(l.Name, l.Value)
			}
			return
		}
		if v := sample.Get(l.Name); v != "" {
			clashing = append(clashing, labels.Label{Name: l.Name, Value: v})
		}
		lb.Set(l.Name, l.Value)
	})
	// resolveConflictingExposedLabels: shortest name first, each prefixed
	// until the name is free.
	for i := 1; i < len(clashing); i++ {
		for j := i; j > 0 && len(clashing[j].Name) < len(clashing[j-1].Name); j-- {
			clashing[j], clashing[j-1] = clashing[j-1], clashing[j]
		}
	}
	for _, l := range clashing {
		name := l.Name
		for {
			name = model.ExportedLabelPrefix + name
			if lb.Get(name) == "" {
				lb.Set(name, l.Value)
				break
			}
		}
	}
	return lb.Labels()
}

// isMetaName is whether service discovery can hand a target a label so named.
func isMetaName(name string) bool { return strings.HasPrefix(name, model.MetaLabelPrefix) }

// isExposableName is whether an exporter can expose a label so named.
func isExposableName(name string) bool {
	return name != "" && !strings.HasPrefix(name, model.ReservedLabelPrefix)
}

// labelmapProbes is, for every labelmap step of *cfgs* and every label of
// *want*, a label name *allowed* admits that the step maps onto that label —
// checked by running the step on it, so a name that does not is never
// returned.
//
// A name equal to the label itself is no probe: mapping a label onto itself
// changes nothing, and a sample carrying it would be judged by honor_labels,
// not by this step. *undecided* is the labels of *want* a step with more
// than one reference may spell (mayMapOnto) — no name is built for those.
func labelmapProbes(cfgs []*relabel.Config, want []string, allowed func(string) bool) (out, undecided []string) {
	seen := map[string]bool{}
	for _, c := range cfgs {
		if c.Action != relabel.LabelMap {
			continue
		}
		for _, l := range want {
			if multiRef(c) {
				if mayMapOnto(c, l) {
					undecided = append(undecided, l)
				}
				continue
			}
			name, ok := labelmapWitness(c, l)
			if !ok || name == l || !allowed(name) || seen[name] {
				continue
			}
			lb := labels.NewBuilder(labels.FromStrings(name, relabelForeignValue))
			relabel.ProcessBuilder(lb, c)
			if lb.Get(l) == relabelForeignValue {
				seen[name] = true
				out = append(out, name)
			}
		}
	}
	return out, undecided
}

// liveParts is the replacement of *c* as regexp.Expand reads it, without
// references to groups its regex does not have (they expand to nothing);
// nil when the regex does not parse.
func liveParts(c *relabel.Config) (*syntax.Regexp, []templatePart) {
	re, err := syntax.Parse(c.Regex.String(), syntax.Perl)
	if err != nil {
		return nil, nil
	}
	var parts []templatePart
	for _, p := range parseTemplate(c.Replacement) {
		if p.isRef && groupIndex(re, p.ref) < 0 {
			continue
		}
		parts = append(parts, p)
	}
	return re, parts
}

// multiRef is whether the replacement of *c* references more than one
// group occurrence of its regex.
func multiRef(c *relabel.Config) bool {
	_, parts := liveParts(c)
	n := 0
	for _, p := range parts {
		if p.isRef {
			n++
		}
	}
	return n > 1
}

// mayMapOnto is whether the replacement of *c* can spell *label* at all:
// its literal runs in order, any text for each reference.
func mayMapOnto(c *relabel.Config, label string) bool {
	_, parts := liveParts(c)
	var pat strings.Builder
	pat.WriteString("^")
	for _, p := range parts {
		if p.isRef {
			pat.WriteString("(?s:.*)")
		} else {
			pat.WriteString(regexp.QuoteMeta(p.literal))
		}
	}
	pat.WriteString("$")
	m, err := regexp.Compile(pat.String())
	return err != nil || m.MatchString(label)
}

// unionSorted is the sorted union of *a* and *b*, without repeats.
func unionSorted(a, b []string) []string {
	set := map[string]bool{}
	for _, x := range append(append([]string{}, a...), b...) {
		set[x] = true
	}
	out := make([]string, 0, len(set))
	for x := range set {
		out = append(out, x)
	}
	sort.Strings(out)
	return out
}

// templatePart is a literal run of a replacement template, or a reference
// to a capture group (by number or name), as regexp.Expand reads it.
type templatePart struct {
	literal string
	ref     string
	isRef   bool
}

// parseTemplate splits a replacement into its parts as regexp.Expand does:
// `$$` is a `$`, `$name` / `${name}` a reference, any other `$` itself.
func parseTemplate(t string) []templatePart {
	var parts []templatePart
	var lit strings.Builder
	flush := func() {
		if lit.Len() > 0 {
			parts = append(parts, templatePart{literal: lit.String()})
			lit.Reset()
		}
	}
	for i := 0; i < len(t); {
		if t[i] != '$' || i+1 >= len(t) {
			lit.WriteByte(t[i])
			i++
			continue
		}
		if t[i+1] == '$' {
			lit.WriteByte('$')
			i += 2
			continue
		}
		rest, brace := t[i+1:], false
		if rest[0] == '{' {
			brace, rest = true, rest[1:]
		}
		n := 0
		for n < len(rest) && (rest[n] == '_' || rest[n] >= '0' && rest[n] <= '9' ||
			rest[n] >= 'a' && rest[n] <= 'z' || rest[n] >= 'A' && rest[n] <= 'Z') {
			n++
		}
		if n == 0 || (brace && (n >= len(rest) || rest[n] != '}')) {
			lit.WriteByte('$')
			i++
			continue
		}
		flush()
		parts = append(parts, templatePart{ref: rest[:n], isRef: true})
		i += 1 + n
		if brace {
			i += 2
		}
	}
	flush()
	return parts
}

// labelmapWitness builds a label name the labelmap step *c* maps onto
// *label*: a string its regex matches whose expansion of the replacement is
// *label*. ok is false when none is built (a replacement with more than one
// reference to a group the regex has, a group that cannot match the part
// *label* needs). The caller runs the step on it to check.
func labelmapWitness(c *relabel.Config, label string) (string, bool) {
	// A reference to a group the regex does not have expands to nothing.
	re, parts := liveParts(c)
	if re == nil {
		return "", false
	}
	var refs []templatePart
	for _, p := range parts {
		if p.isRef {
			refs = append(refs, p)
		}
	}
	switch len(refs) {
	case 0:
		literal := ""
		for _, p := range parts {
			literal += p.literal
		}
		if literal != label {
			return "", false
		}
		return witness(re, -1, "")
	case 1:
	default:
		return "", false
	}
	before, after := "", ""
	seenRef := false
	for _, p := range parts {
		switch {
		case p.isRef:
			seenRef = true
		case seenRef:
			after += p.literal
		default:
			before += p.literal
		}
	}
	if len(label) < len(before)+len(after) || !strings.HasPrefix(label, before) ||
		!strings.HasSuffix(label, after) {
		return "", false
	}
	part := label[len(before) : len(label)-len(after)]
	group := groupIndex(re, refs[0].ref)
	if group < 0 {
		return "", false
	}
	if group == 0 {
		return part, true
	}
	return witness(re, group, part)
}

// groupIndex is the capture group a template reference names: a number, or
// a group's name; -1 when the regex has no such group.
func groupIndex(re *syntax.Regexp, ref string) int {
	n, isNum := 0, true
	for _, r := range ref {
		if r < '0' || r > '9' {
			isNum = false
			break
		}
		n = n*10 + int(r-'0')
	}
	if isNum {
		if n > re.MaxCap() {
			return -1
		}
		return n
	}
	for i, name := range re.CapNames() {
		if name == ref {
			return i
		}
	}
	return -1
}

// witness builds a string *re* matches, with capture group *group* matching
// exactly *part* (group -1: no constraint). ok is false when it cannot.
func witness(re *syntax.Regexp, group int, part string) (string, bool) {
	var b strings.Builder
	if !gen(re, group, part, &b) {
		return "", false
	}
	return b.String(), true
}

// gen writes a shortest-choice string *re* matches into *b*.
func gen(re *syntax.Regexp, group int, part string, b *strings.Builder) bool {
	switch re.Op {
	case syntax.OpNoMatch:
		return false
	case syntax.OpEmptyMatch, syntax.OpBeginLine, syntax.OpEndLine, syntax.OpBeginText,
		syntax.OpEndText, syntax.OpWordBoundary, syntax.OpNoWordBoundary:
		return true
	case syntax.OpLiteral:
		b.WriteString(string(re.Rune))
		return true
	case syntax.OpCharClass:
		if len(re.Rune) == 0 {
			return false
		}
		b.WriteRune(re.Rune[0])
		return true
	case syntax.OpAnyCharNotNL, syntax.OpAnyChar:
		b.WriteByte('a')
		return true
	case syntax.OpCapture:
		if re.Cap == group {
			sub := re.Sub[0].String()
			m, err := regexp.Compile(`^(?:` + sub + `)$`)
			if err != nil || !m.MatchString(part) {
				return false
			}
			b.WriteString(part)
			return true
		}
		return gen(re.Sub[0], group, part, b)
	case syntax.OpStar, syntax.OpQuest:
		// zero times — unless the constrained group is inside
		if containsCap(re.Sub[0], group) {
			return gen(re.Sub[0], group, part, b)
		}
		return true
	case syntax.OpPlus:
		return gen(re.Sub[0], group, part, b)
	case syntax.OpRepeat:
		times := re.Min
		if times == 0 && containsCap(re.Sub[0], group) {
			times = 1
		}
		for i := 0; i < times; i++ {
			if !gen(re.Sub[0], group, part, b) {
				return false
			}
		}
		return true
	case syntax.OpConcat:
		for _, s := range re.Sub {
			if !gen(s, group, part, b) {
				return false
			}
		}
		return true
	case syntax.OpAlternate:
		for _, s := range re.Sub {
			if group >= 0 && !containsCap(s, group) && containsCap(re, group) {
				continue
			}
			var sb strings.Builder
			if gen(s, group, part, &sb) {
				b.WriteString(sb.String())
				return true
			}
		}
		return false
	}
	return false
}

// containsCap is whether capture group *group* is inside *re*.
func containsCap(re *syntax.Regexp, group int) bool {
	if group < 0 {
		return false
	}
	if re.Op == syntax.OpCapture && re.Cap == group {
		return true
	}
	for _, s := range re.Sub {
		if containsCap(s, group) {
			return true
		}
	}
	return false
}
