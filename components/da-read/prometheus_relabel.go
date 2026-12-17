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
// "target" and "series" are what the probe itself comes out as. Whether a
// label of "labels" could come out otherwise is asked of every step: right
// before it, the probe is given what an outsider can put among what the step
// reads — spliced in as a constant `replace` — and the rest of both lists
// run by Prometheus again. A label any such run changes, in the target or in
// the series, is reported in "undecided": the caller cannot take it as
// copied. A change that reaches the label through other labels is run
// through to it, as the steps in between are Prometheus' own. What an
// outsider can put there:
//
//   - for a labelmap, a name the step maps onto the label or onto a label a
//     later step reads (labelmapWitnesses);
//   - for a replace, lowercase, uppercase or hashmod writing the label or a
//     label a later step reads, values of its one source label when an
//     outsider sets it (for a replace, values its regex matches and some it
//     may not);
//   - with honor_labels, the label itself on the sample.
//
// Where no such put is built — a labelmap replacement with more than one
// reference, more names than are listed, a step with more than one source
// label — values are put on what the step writes right after it instead,
// and the label is undecided outright when that is the label itself (or
// the step's target_label is a template).
//
// An outsider sets: in relabel_configs, a Kubernetes label or annotation of
// the discovered object (`__meta_kubernetes_<role>_label_…`, `…_annotation_…`,
// even one the probe carries), a label another service discovery hands over,
// one an earlier step may write the probe lacks, and one an earlier step
// wrote from what an outsider sets; in metric_relabel_configs, the metric
// name, any name not starting with `__` the sample lacks (what an exporter
// can expose), one an earlier step may write, one written from what an
// outsider sets (in either list), and with honor_labels any such name at all.
//
// What this does not decide: a step whose regex fires only on some values
// (`regex: kube-.*`) is run on the probe's values and the few above, not on
// all; a name the tenant gives an object other than a label or annotation
// (a Pod, container or port name) is taken as the probe's value alone. And
// where the names a labelmap maps are more than are listed, a value put on
// what it writes stands for all of them — so a step that cannot in fact
// write the label (`__meta_kubernetes_([a-z]+)_label_(.+)` onto
// `__meta_kubernetes_namespace`, which no Kubernetes label is named) may
// still make it undecided.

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
	// Undecided is the labels of "labels" an outsider can make come out
	// otherwise: the caller cannot take them as copied.
	Undecided []string `json:"undecided"`
}

// relabelForeignValue is the value of what an outsider puts on the probe:
// no caller's probe value is this.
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
	j := relabelRun{sc: sc, tSteps: writing(sc.RelabelConfigs), mSteps: writing(sc.MetricRelabelConfigs),
		probe: model.LabelSet{}, metric: req.Metric}
	for k, v := range req.Target {
		j.probe[model.LabelName(k)] = model.LabelValue(v)
	}
	target, series, problem := j.evaluate(j.tSteps, j.mSteps, nil)
	if problem != "" {
		res.Problem = &problem
		if target.IsEmpty() {
			return res
		}
		res.Target = target.Map()
		return res
	}
	res.Target, res.Series = target.Map(), series.Map()
	for _, l := range req.Labels {
		if j.outsiderWrites(l, target, series) {
			res.Undecided = append(res.Undecided, l)
		}
	}
	sort.Strings(res.Undecided)
	return res
}

// relabelRun is one scrape config's relabelling, filters taken out.
type relabelRun struct {
	sc             *config.ScrapeConfig
	tSteps, mSteps []*relabel.Config
	probe          model.LabelSet
	metric         string
}

// evaluate runs *tSteps* on the probe and *mSteps* on a sample carrying
// *exposed* besides its name, merged with the target. problem is why
// Prometheus keeps no target or no sample ("" when it keeps both).
func (j relabelRun) evaluate(tSteps, mSteps []*relabel.Config, exposed map[string]string) (target, series labels.Labels, problem string) {
	run := *j.sc
	run.RelabelConfigs, run.MetricRelabelConfigs = tSteps, mSteps
	target, err := scrape.PopulateLabels(labels.NewBuilder(labels.EmptyLabels()), &run, j.probe, nil)
	if err != nil {
		return labels.EmptyLabels(), labels.EmptyLabels(), err.Error()
	}
	if target.IsEmpty() {
		// Only a filtering step drops a target, and none is left.
		return target, labels.EmptyLabels(), "the target was dropped by relabelling"
	}
	sample := labels.NewBuilder(labels.FromStrings(model.MetricNameLabel, j.metric))
	for k, v := range exposed {
		sample.Set(k, v)
	}
	sb := labels.NewBuilder(mergeTarget(sample.Labels(), target, j.sc.HonorLabels))
	if !relabel.ProcessBuilder(sb, mSteps...) {
		return target, labels.EmptyLabels(), "the sample was dropped by metric relabelling"
	}
	return target, sb.Labels(), ""
}

// outsiderWrites is whether something an outsider puts on the probe makes
// *label* come out other than in *target* and *series* (the probe's own).
// Every step is tried on what it reads (stageRun.outsiderChanges), first in
// relabel_configs, then in metric_relabel_configs.
func (j relabelRun) outsiderWrites(label string, target, series labels.Labels) bool {
	differs := func(t, s labels.Labels, problem string) bool {
		// A run Prometheus keeps nothing of is no label written.
		return problem == "" && (t.Get(label) != target.Get(label) || s.Get(label) != series.Get(label))
	}
	if j.sc.HonorLabels && differs(j.evaluate(j.tSteps, j.mSteps, map[string]string{label: relabelForeignValue})) {
		return true
	}
	run := *j.sc
	discovered := labels.NewBuilder(labels.EmptyLabels())
	scrape.PopulateDiscoveredLabels(discovered, &run, j.probe, nil)
	tStage := stageRun{
		steps: j.tSteps, start: discovered.Labels(), tainted: map[string]bool{}, later: sourcesOf(j.mSteps),
		supplied: func(name string) bool { return isOutsiderMeta(name) || isOtherMeta(name) },
		differs: func(steps []*relabel.Config) bool {
			return differs(j.evaluate(steps, j.mSteps, nil))
		},
	}
	tStage.start.Range(func(l labels.Label) {
		if isOutsiderMeta(l.Name) {
			tStage.tainted[l.Name] = true
		}
	})
	changes, tainted := tStage.outsiderChanges(label)
	if changes {
		return true
	}
	// The sample: the exporter names the metric, and with honor_labels its
	// labels win over the target's.
	merged := mergeTarget(labels.FromStrings(model.MetricNameLabel, j.metric), target, j.sc.HonorLabels)
	mStage := stageRun{
		steps: j.mSteps, start: merged, tainted: map[string]bool{model.MetricNameLabel: true},
		supplied: isExposableName,
		differs: func(steps []*relabel.Config) bool {
			sb := labels.NewBuilder(merged)
			return relabel.ProcessBuilder(sb, steps...) && sb.Get(label) != series.Get(label)
		},
	}
	merged.Range(func(l labels.Label) {
		if tainted[l.Name] || j.sc.HonorLabels && isExposableName(l.Name) {
			mStage.tainted[l.Name] = true
		}
	})
	changes, _ = mStage.outsiderChanges(label)
	return changes
}

// stageRun is one list of relabel steps, as outsiderWrites tries it.
type stageRun struct {
	steps []*relabel.Config
	// start is the labels the first step sees.
	start labels.Labels
	// tainted is the labels of *start* an outsider sets.
	tainted map[string]bool
	// supplied is whether an outsider sets a label so named the labels lack.
	supplied func(string) bool
	// later is the labels the steps after this list read.
	later []string
	// differs runs the steps given in place of *steps* and is whether the
	// label asked of comes out otherwise.
	differs func([]*relabel.Config) bool
}

// outsiderChanges is whether something an outsider puts right before a
// step, among what it reads, changes *label* — or, when that cannot be
// built, putting a value on what the step writes does. A step is tried on
// what it reads: a source label, or for a labelmap a name it maps onto
// *label* or onto a label a later step reads, so a change reaching *label*
// through other labels is run through to it. tainted is the labels an
// outsider sets after the last step.
func (s stageRun) outsiderChanges(label string) (changes bool, tainted map[string]bool) {
	tainted = map[string]bool{}
	for k := range s.tainted {
		tainted[k] = true
	}
	for i, c := range s.steps {
		lb := labels.NewBuilder(s.start)
		relabel.ProcessBuilder(lb, s.steps[:i]...)
		before := lb.Labels()
		outsider := func(name string) bool {
			if before.Has(name) {
				return tainted[name]
			}
			return s.supplied(name) || mayWrite(s.steps[:i], name)
		}
		want := append(append([]string{label}, sourcesOf(s.steps[i+1:])...), s.later...)
		undecided, pre, post := outsiderPuts(c, label, want, outsider)
		if undecided {
			return true, tainted
		}
		for _, put := range pre {
			if s.differs(spliced(s.steps, i, put)) {
				return true, tainted
			}
		}
		for _, put := range post {
			if s.differs(spliced(s.steps, i+1, put)) {
				return true, tainted
			}
		}
		taint(c, before, outsider, tainted)
	}
	return false, tainted
}

// taint marks in *tainted* the labels step *c* writes from what an outsider
// sets, and unmarks one it writes from nothing an outsider sets.
func taint(c *relabel.Config, before labels.Labels, outsider func(string) bool, tainted map[string]bool) {
	switch c.Action {
	case relabel.LabelMap:
		lb := labels.NewBuilder(labels.EmptyLabels())
		before.Range(func(l labels.Label) {
			if tainted[l.Name] {
				lb.Set(l.Name, l.Value)
			}
		})
		from := lb.Labels()
		relabel.ProcessBuilder(lb, c)
		lb.Labels().Range(func(l labels.Label) {
			if !from.Has(l.Name) {
				tainted[l.Name] = true
			}
		})
	case relabel.Replace, relabel.Lowercase, relabel.Uppercase, relabel.HashMod:
		if c.Action == relabel.Replace && hasRef(c.TargetLabel) {
			return
		}
		from := false
		for _, s := range c.SourceLabels {
			from = from || outsider(string(s))
		}
		tainted[c.TargetLabel] = from
	}
}

// sourcesOf is the source labels *steps* read.
func sourcesOf(steps []*relabel.Config) []string {
	var out []string
	for _, c := range steps {
		for _, s := range c.SourceLabels {
			out = append(out, string(s))
		}
	}
	return out
}

// outsiderMetaName is a Kubernetes label or annotation of a discovered
// object, as service discovery names it: the object's owner sets it. A
// Kubernetes label or annotation name starts with a letter or digit.
var outsiderMetaName = regexp.MustCompile(`^__meta_kubernetes_[a-z]+_(label|annotation)(present)?_[A-Za-z0-9]`)

// isOutsiderMeta is whether an outsider sets the label so named on a
// target: a Kubernetes label or annotation.
func isOutsiderMeta(name string) bool { return outsiderMetaName.MatchString(name) }

// isOtherMeta is whether a label so named comes from a service discovery
// other than Kubernetes, which da-read does not tell apart: what it hands
// over is taken as an outsider's.
func isOtherMeta(name string) bool {
	return isMetaName(name) && !strings.HasPrefix(name, "__meta_kubernetes_")
}

// spliced is *steps* with a constant `replace` of *put* right before step *i*.
func spliced(steps []*relabel.Config, i int, put labels.Label) []*relabel.Config {
	out := make([]*relabel.Config, 0, len(steps)+1)
	out = append(out, steps[:i]...)
	out = append(out, &relabel.Config{
		Action:      relabel.Replace,
		Separator:   relabel.DefaultRelabelConfig.Separator,
		Regex:       relabel.DefaultRelabelConfig.Regex,
		TargetLabel: put.Name,
		// `$` would be read as a reference: `$$` is one.
		Replacement:          strings.ReplaceAll(put.Value, "$", "$$"),
		NameValidationScheme: model.UTF8Validation,
	})
	return append(out, steps[i:]...)
}

// outsiderValues is what an outsider is tried with as a label's value: more
// than one, so a hashmod cannot land on the probe's own bucket by chance.
var outsiderValues = []string{relabelForeignValue, relabelForeignValue + "-1", relabelForeignValue + "-2",
	relabelForeignValue + "-3", relabelForeignValue + "-4", relabelForeignValue + "-5"}

// outsiderPuts is what an outsider can put right before step *c* among
// what it reads (*pre*), each a label to set. *want* is *label* and the
// labels later steps read — a labelmap is tried with names it maps onto one
// of them, and a step writing none of them is not tried. *outsider* is
// whether an outsider sets a label so named before the step. Where no such
// put is built (a replacement with more than one reference, a step with
// more than one source label, names the regex has too many of to list),
// *post* is values to put on what the step writes right after it instead;
// undecided is true when *label* is what it writes and nothing is built.
func outsiderPuts(c *relabel.Config, label string, want []string, outsider func(string) bool) (undecided bool, pre, post []labels.Label) {
	switch c.Action {
	case relabel.LabelMap:
		seen := map[string]bool{}
		for _, w := range want {
			if seen[w] {
				continue
			}
			seen[w] = true
			found, complete := false, false
			if multiRef(c, c.Replacement) {
				complete = !maySpell(c, c.Replacement, w)
			} else {
				var names []string
				names, complete = labelmapWitnesses(c, w)
				for _, name := range names {
					if name == w || !outsider(name) {
						continue
					}
					lb := labels.NewBuilder(labels.FromStrings(name, relabelForeignValue))
					relabel.ProcessBuilder(lb, c)
					if lb.Get(w) == relabelForeignValue {
						pre = append(pre, labels.Label{Name: name, Value: relabelForeignValue})
						found = true
						break
					}
				}
			}
			if found || complete {
				continue
			}
			if w == label {
				return true, nil, nil
			}
			post = append(post, labels.Label{Name: w, Value: relabelForeignValue})
		}
		return false, pre, post
	case relabel.Replace, relabel.Lowercase, relabel.Uppercase, relabel.HashMod:
		templated := c.Action == relabel.Replace && hasRef(c.TargetLabel)
		writes := false
		for _, w := range want {
			if !templated && c.TargetLabel == w || templated && maySpell(c, c.TargetLabel, w) {
				writes = true
				break
			}
		}
		if !writes {
			return false, nil, nil
		}
		var from []string
		for _, s := range c.SourceLabels {
			if outsider(string(s)) {
				from = append(from, string(s))
			}
		}
		switch {
		case len(from) == 0:
			return false, nil, nil
		case templated:
			return true, nil, nil
		case len(c.SourceLabels) > 1:
			for _, v := range outsiderValues {
				post = append(post, labels.Label{Name: c.TargetLabel, Value: v})
			}
			return false, nil, post
		}
		values := outsiderValues
		if c.Action == relabel.Replace {
			re, err := syntax.Parse(c.Regex.String(), syntax.Perl)
			if err != nil {
				return true, nil, nil
			}
			// Values the regex matches (it fires on them), then ones it may
			// not. Not every value is tried: one the regex treats apart from
			// these is not decided (see the file comment).
			matching, _ := witnesses(re, -1, "")
			values = nil
			for _, v := range append(matching, outsiderValues...) {
				// "" is the source label absent: the probe's own run.
				if v != "" {
					values = append(values, v)
				}
			}
		}
		for _, v := range values {
			pre = append(pre, labels.Label{Name: from[0], Value: v})
		}
		return false, pre, nil
	}
	return false, nil, nil
}

// mayWrite is whether a step of *steps* may write a label named *name*.
func mayWrite(steps []*relabel.Config, name string) bool {
	for _, c := range steps {
		switch c.Action {
		case relabel.LabelMap:
			if maySpell(c, c.Replacement, name) {
				return true
			}
		case relabel.Replace:
			if c.TargetLabel == name || hasRef(c.TargetLabel) && maySpell(c, c.TargetLabel, name) {
				return true
			}
		case relabel.Lowercase, relabel.Uppercase, relabel.HashMod:
			if c.TargetLabel == name {
				return true
			}
		}
	}
	return false
}

// hasRef is whether template *t* references a capture group.
func hasRef(t string) bool {
	for _, p := range parseTemplate(t) {
		if p.isRef {
			return true
		}
	}
	return false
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

// liveParts is template *t* of *c* as regexp.Expand reads it, without
// references to groups its regex does not have (they expand to nothing);
// nil when the regex does not parse.
func liveParts(c *relabel.Config, t string) (*syntax.Regexp, []templatePart) {
	re, err := syntax.Parse(c.Regex.String(), syntax.Perl)
	if err != nil {
		return nil, nil
	}
	var parts []templatePart
	for _, p := range parseTemplate(t) {
		if p.isRef && groupIndex(re, p.ref) < 0 {
			continue
		}
		parts = append(parts, p)
	}
	return re, parts
}

// multiRef is whether template *t* of *c* references more than one group
// occurrence of its regex.
func multiRef(c *relabel.Config, t string) bool {
	_, parts := liveParts(c, t)
	n := 0
	for _, p := range parts {
		if p.isRef {
			n++
		}
	}
	return n > 1
}

// maySpell is whether template *t* of *c* can expand to *label* at all:
// its literal runs in order, any text for each reference. A regex that does
// not parse may spell anything.
func maySpell(c *relabel.Config, t, label string) bool {
	re, parts := liveParts(c, t)
	if re == nil {
		return true
	}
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

// labelmapWitnesses is label names the labelmap step *c* maps onto
// *label*: strings its regex matches whose expansion of the replacement is
// *label* (none for a replacement with more than one reference to a group
// the regex has, or a group that cannot match the part *label* needs).
// complete is whether they are all such names; the caller runs the step on
// each to check.
func labelmapWitnesses(c *relabel.Config, label string) (names []string, complete bool) {
	// A reference to a group the regex does not have expands to nothing.
	re, parts := liveParts(c, c.Replacement)
	if re == nil {
		return nil, false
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
			return nil, true
		}
		return witnesses(re, -1, "")
	case 1:
	default:
		return nil, false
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
		return nil, true
	}
	part := label[len(before) : len(label)-len(after)]
	group := groupIndex(re, refs[0].ref)
	if group == 0 {
		return []string{part}, true
	}
	return witnesses(re, group, part)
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

// witnessLimit bounds how many strings witnesses builds.
const witnessLimit = 32

// witnesses is strings *re* matches, with capture group *group* matching
// exactly *part* (group -1: no constraint), shortest choices first.
// complete is whether they are every such string.
func witnesses(re *syntax.Regexp, group int, part string) ([]string, bool) {
	out, complete := gen(re, group, part)
	if len(out) > witnessLimit {
		out, complete = out[:witnessLimit], false
	}
	return out, complete
}

// gen is strings *re* matches, as witnesses builds them.
func gen(re *syntax.Regexp, group int, part string) ([]string, bool) {
	switch re.Op {
	case syntax.OpNoMatch:
		return nil, true
	case syntax.OpEmptyMatch, syntax.OpBeginLine, syntax.OpEndLine, syntax.OpBeginText,
		syntax.OpEndText, syntax.OpWordBoundary, syntax.OpNoWordBoundary:
		return []string{""}, true
	case syntax.OpLiteral:
		return []string{string(re.Rune)}, re.Flags&syntax.FoldCase == 0
	case syntax.OpCharClass:
		var out []string
		size := 0
		for i := 0; i+1 < len(re.Rune); i += 2 {
			size += int(re.Rune[i+1]-re.Rune[i]) + 1
			for r := re.Rune[i]; r <= re.Rune[i+1] && len(out) < 3; r++ {
				out = append(out, string(r))
			}
		}
		return out, size <= len(out)
	case syntax.OpAnyCharNotNL, syntax.OpAnyChar:
		return []string{"a", "b"}, false
	case syntax.OpCapture:
		if re.Cap == group {
			m, err := regexp.Compile(`^(?:` + re.Sub[0].String() + `)$`)
			if err != nil || !m.MatchString(part) {
				return nil, true
			}
			return []string{part}, true
		}
		return gen(re.Sub[0], group, part)
	case syntax.OpQuest:
		one, complete := gen(re.Sub[0], group, part)
		if containsCap(re.Sub[0], group) {
			return one, complete
		}
		return dedupe(append([]string{""}, one...)), complete
	case syntax.OpStar, syntax.OpPlus:
		// Zero or one time (one with the constrained group inside): more
		// is never tried.
		one, _ := gen(re.Sub[0], group, part)
		if re.Op == syntax.OpStar && !containsCap(re.Sub[0], group) {
			one = dedupe(append([]string{""}, one...))
		}
		return one, false
	case syntax.OpRepeat:
		times := re.Min
		if times == 0 && containsCap(re.Sub[0], group) {
			times = 1
		}
		// Only the last time's capture counts: with the group inside,
		// the times before it may match anything.
		out, complete := []string{""}, re.Max == re.Min && (times < 2 || !containsCap(re.Sub[0], group))
		for i := 0; i < times; i++ {
			next, ok := gen(re.Sub[0], group, part)
			out, ok = product(out, next, ok)
			complete = complete && ok
		}
		return out, complete
	case syntax.OpConcat:
		out, complete := []string{""}, true
		for _, s := range re.Sub {
			next, ok := gen(s, group, part)
			out, ok = product(out, next, ok)
			complete = complete && ok
		}
		return out, complete
	case syntax.OpAlternate:
		var out []string
		complete := true
		for _, s := range re.Sub {
			if group >= 0 && !containsCap(s, group) && containsCap(re, group) {
				continue
			}
			next, ok := gen(s, group, part)
			out = append(out, next...)
			complete = complete && ok
		}
		return dedupe(out), complete
	}
	return nil, false
}

// product is every string of *a* followed by one of *b*, at most
// witnessLimit of them; complete is *complete* unless some were left out.
func product(a, b []string, complete bool) ([]string, bool) {
	var out []string
	for _, x := range a {
		for _, y := range b {
			if len(out) == witnessLimit {
				return dedupe(out), false
			}
			out = append(out, x+y)
		}
	}
	return dedupe(out), complete
}

// dedupe is *xs* without repeats, in order.
func dedupe(xs []string) []string {
	seen := map[string]bool{}
	out := xs[:0:0]
	for _, x := range xs {
		if !seen[x] {
			seen[x] = true
			out = append(out, x)
		}
	}
	return out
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
