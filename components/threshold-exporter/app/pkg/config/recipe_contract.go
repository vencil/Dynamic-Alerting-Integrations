//config:layer value

package config

// The custom-alert recipe contract (ADR-105): recipe_contract.json is
// the one place the recipe enums, patterns, bands, per-recipe fields,
// lifecycle and SLO windows/multipliers are written. The exporter reads it here; tenant-api
// reads it through the exported accessors below; every other copy (schema,
// portal, _lib_constants.py's GENERATED block, rule-packs/recipes/*.yaml) is generated
// from it by scripts/tools/dx/gen_recipe_contract.py, whose --check is the
// drift gate.

import (
	"bytes"
	_ "embed"
	"encoding/json"
	"fmt"
	"reflect"
	"regexp"
	"sort"
	"strings"
)

//go:embed recipe_contract.json
var recipeContractJSON []byte

// A field tagged optional:"true" may be absent or empty; every other string,
// slice and map in the contract must be present and non-empty (checked by
// requireNonEmpty, so a dropped key cannot zero a validator).
type recipeContractRecipe struct {
	Name   string `json:"name"`
	Status string `json:"status"`
	// Params are the fields a declaration of this recipe may carry (besides
	// recipe and name); Required the ones it must, on top of base_required.
	Params   []string `json:"params"`
	Required []string `json:"required"`
	// Forbidden maps a field the recipe refuses to the hint its error gives.
	Forbidden map[string]string `json:"forbidden" optional:"true"`
	// FixedOp is the only op the recipe takes ("" = any of op.enum).
	FixedOp string `json:"fixed_op" optional:"true"`
	// GroupBy says whether group_by (per-dimension eval) applies.
	GroupBy bool `json:"group_by"`
	// Instances is the recipe's instance semantics per mode: what
	// the alert is judged on when the metric has several series in one
	// group. Key "default", or the field whose presence switches the mode
	// (instanceModeFields); value instancePerInstanceAny or
	// instanceTenantTotal. See instanceSemantics.
	Instances map[string]string `json:"instances"`
	// ParamDesc is the recipe's own one-line description of a param, where
	// the field's generic Desc does not fit it. Documentation only: nothing
	// here reads it; gen_recipe_contract.py writes it into the recipe yaml.
	ParamDesc map[string]string `json:"param_desc" optional:"true"`
	// RefusedMetricSuffixes are the name endings metric and
	// denominator_metric may not carry: on gauge_ratio, a counter's or a
	// histogram's (its value only grows, so its ratio measures uptime). The
	// exporter refuses them and the portal form says so before submit.
	RefusedMetricSuffixes []string `json:"refused_metric_suffixes" optional:"true"`
	// WindowEnum, where set, is the only windows the recipe takes (change:
	// the window is an offset, and a bounded set keeps it inside what
	// Prometheus retains and `for` comparable to it); without it a window
	// is any duration of patterns.window.
	WindowEnum []string `json:"window_enum" optional:"true"`
}

// The instance semantics a recipe mode declares.
const (
	// instancePerInstanceAny: the alert fires when ANY one instance crosses
	// the threshold. Under one threshold, `max > t` ⇔ some instance > t and
	// `min < t` ⇔ some instance < t, so the aggregation follows from the op.
	instancePerInstanceAny = "per_instance_any"
	// instanceTenantTotal: the tenant's aggregate is compared.
	instanceTenantTotal = "tenant_total"
)

// instanceModeFields are the fields that switch a recipe's mode and so may
// key its instances map besides "default": capacity_metric by its presence,
// instances by naming the semantic that is not the recipe's default (the
// shape holds the default materialised, so its presence alone says nothing).
// Each is given the shape and the semantic of the recipe's default mode.
var instanceModeFields = map[string]func(sh customAlertShape, defaultSemantic string) bool{
	"capacity_metric": func(sh customAlertShape, _ string) bool { return sh.Capacity != "" },
	instancesField: func(sh customAlertShape, defaultSemantic string) bool {
		return sh.Instances != "" && sh.Instances != defaultSemantic
	},
}

// instancesField is the field whose value is the instance semantic itself
// (contract.Instances.Enum), on the recipes that let the tenant choose it.
const instancesField = "instances"

type recipeContractField struct {
	Name          string `json:"name"`
	QuotedExample string `json:"quoted_example" optional:"true"`
	// DataPlane marks a required field the shape slug does not need (it
	// rides the user_threshold series, not the rule identity): RecipeID skips
	// it, so a declaration's slug is the same with or without it. Only a
	// required field can carry it observably.
	DataPlane bool `json:"data_plane"`
	// Desc is the field's one-line description in every recipe that gives
	// no param_desc of its own. Documentation only, like ParamDesc.
	Desc string `json:"desc" optional:"true"`
}

type recipeContractEnum struct {
	Enum    []string `json:"enum"`
	Default string   `json:"default"`
}

// recipeContractValues is an enum with no default (the field is required, or
// absent means "none").
type recipeContractValues struct {
	Enum []string `json:"enum"`
}

type recipeContractInterval struct {
	ExclusiveMinimum float64 `json:"exclusive_minimum"`
	ExclusiveMaximum float64 `json:"exclusive_maximum"`
}

type recipeContract struct {
	Comment      string                 `json:"_comment" optional:"true"`
	BaseRequired []string               `json:"base_required"`
	Recipes      []recipeContractRecipe `json:"recipes"`
	Lifecycle    []string               `json:"lifecycle"`
	Cap          int                    `json:"custom_alert_cap"`
	Fields       []recipeContractField  `json:"fields"`
	Patterns     struct {
		Name    string `json:"name"`
		Metric  string `json:"metric"`
		Label   string `json:"label"`
		Window  string `json:"window"`
		Decimal string `json:"decimal"`
		// MinBase is the spelling of change's min_base: a decimal above 0
		// with no leading or trailing zero, so its text is its number and
		// enters the recipe_id as it is.
		MinBase string `json:"minBase"`
		// ThresholdNumber is the one grammar of a threshold number:
		// see thresholdNumberRe.
		ThresholdNumber string `json:"thresholdNumber"`
	} `json:"patterns"`
	// EditNumber is the one grammar of a number the conf.d writer takes
	// (pkg/confedit): see EditIntRe / EditFloatRe / EditIntMaxLength.
	EditNumber struct {
		Comment      string `json:"_comment" optional:"true"`
		Int          string `json:"int"`
		Float        string `json:"float"`
		IntMaxLength int    `json:"int_max_length"`
	} `json:"edit_number"`
	Op struct {
		Enum      []string          `json:"enum"`
		Default   string            `json:"default"`
		Slug      map[string]string `json:"slug"`
		EqRecipes []string          `json:"eq_recipes"`
	} `json:"op"`
	For recipeContractEnum `json:"for"`
	// Reduce is how the threshold recipe reads each instance's series:
	// the default is the instant value, every other value names the
	// <value>_over_time function run over the window (reduceOverTime).
	Reduce recipeContractEnum `json:"reduce"`
	// Instances is the one list of instance semantics: the values the
	// `instances` field takes, and the only ones a recipe's instances map
	// may declare.
	Instances recipeContractValues `json:"instances"`
	// Measure is what the change recipe compares (changeDelta or
	// changePercent).
	Measure  recipeContractEnum   `json:"measure"`
	Mode     recipeContractEnum   `json:"mode"`
	Horizon  recipeContractValues `json:"horizon"`
	GroupBy  recipeContractValues `json:"group_by"`
	Quantile struct {
		Default string `json:"default"`
		recipeContractInterval
	} `json:"quantile"`
	ReservedLabels    []string `json:"reserved_labels"`
	TemplateMetachars []string `json:"template_metachars"`
	Forecast          struct {
		CurrentBand float64 `json:"current_band"`
		// RatioFloorExclusiveMinimum is the lower bound of a ratio-mode
		// threshold; current_band is its (exclusive) upper bound.
		RatioFloorExclusiveMinimum float64 `json:"ratio_floor_exclusive_minimum"`
		// The lookback is max(LookbackFactor·horizon, LookbackFloor):
		// platform-derived, never tenant-set (ADR-105 §Forecast Recipe).
		LookbackFactor int    `json:"lookback_factor"`
		LookbackFloor  string `json:"lookback_floor"`
	} `json:"forecast"`
	SloBurnRate struct {
		Objective struct {
			recipeContractInterval
			Disable string `json:"disable"`
		} `json:"objective"`
		SloPeriod recipeContractEnum `json:"slo_period"`
		MinEvents struct {
			Default int `json:"default"`
			Minimum int `json:"minimum"`
			Maximum int `json:"maximum"`
		} `json:"min_events"`
		Tiers []struct {
			Severity        string `json:"severity"`
			Long            string `json:"long"`
			Short           string `json:"short"`
			MinEventsFactor int    `json:"min_events_factor"`
		} `json:"tiers"`
		Multipliers map[string]map[string]float64 `json:"multipliers"`
	} `json:"slo_burn_rate"`
}

// contract is the parsed recipe_contract.json. It is a build-time embedded
// artifact, not runtime input, so an invalid one is a build bug: fail loud at
// startup rather than run with a degraded validator.
var contract = mustParseRecipeContract(recipeContractJSON)

func mustParseRecipeContract(data []byte) recipeContract {
	c, err := parseRecipeContract(data)
	if err != nil {
		panic("config: recipe_contract.json: " + err.Error())
	}
	return c
}

// parseRecipeContract decodes the contract and checks the cross-references a
// typo would silently break (an unknown field is rejected; every enum default
// must be in its enum; every lifecycle status must be one of lifecycle; every
// slo_period must have both tier multipliers; every op must have a slug).
func parseRecipeContract(data []byte) (recipeContract, error) {
	var c recipeContract
	dec := json.NewDecoder(bytes.NewReader(data))
	dec.DisallowUnknownFields()
	if err := dec.Decode(&c); err != nil {
		return c, err
	}
	if err := requireNonEmpty(reflect.ValueOf(c), "contract"); err != nil {
		return c, err
	}
	if c.Cap < 1 {
		return c, fmt.Errorf("custom_alert_cap %d must be >= 1", c.Cap)
	}
	fieldNames := map[string]bool{}
	for _, f := range c.Fields {
		fieldNames[f.Name] = true
	}
	for _, f := range c.BaseRequired {
		if !fieldNames[f] {
			return c, fmt.Errorf("base_required %q is not a field", f)
		}
	}
	// A duplicate name would make the generated schema rules disagree with
	// contractRecipe's first-match lookup; an eq recipe that is not a recipe
	// would put a name the exporter does not know into the schema and portal.
	recipeNames := map[string]bool{}
	for _, r := range c.Recipes {
		if recipeNames[r.Name] {
			return c, fmt.Errorf("recipe %q is listed twice", r.Name)
		}
		recipeNames[r.Name] = true
	}
	for _, r := range c.Op.EqRecipes {
		if !recipeNames[r] {
			return c, fmt.Errorf("op.eq_recipes %q is not a recipe", r)
		}
	}
	for _, r := range c.Recipes {
		if !contains(c.Lifecycle, r.Status) {
			return c, fmt.Errorf("recipe %q status %q is not one of %v", r.Name, r.Status, c.Lifecycle)
		}
		for _, f := range r.Params {
			if !fieldNames[f] {
				return c, fmt.Errorf("recipe %q param %q is not a field", r.Name, f)
			}
		}
		for _, f := range r.Required {
			if !contains(r.Params, f) {
				return c, fmt.Errorf("recipe %q requires %q, which is not one of its params", r.Name, f)
			}
		}
		for f := range r.Forbidden {
			if !fieldNames[f] || contains(r.Params, f) {
				return c, fmt.Errorf("recipe %q forbids %q, which is not a field or is one of its params", r.Name, f)
			}
		}
		if r.FixedOp != "" && !contains(c.Op.Enum, r.FixedOp) {
			return c, fmt.Errorf("recipe %q fixed_op %q is not in %v", r.Name, r.FixedOp, c.Op.Enum)
		}
		if err := checkInstances(r, c.Op.EqRecipes); err != nil {
			return c, err
		}
		if len(r.WindowEnum) > 0 && !contains(r.Params, "window") {
			return c, fmt.Errorf("recipe %q has a window_enum but does not take window", r.Name)
		}
		for _, w := range r.WindowEnum {
			if re, err := regexp.Compile(c.Patterns.Window); err != nil || !re.MatchString(w) {
				return c, fmt.Errorf("recipe %q window_enum %q does not match patterns.window", r.Name, w)
			}
			if _, err := durationSeconds(w); err != nil {
				return c, fmt.Errorf("recipe %q window_enum: %w", r.Name, err)
			}
		}
	}
	// The semantics the compiler implements are exactly these two
	// (instanceAgg); the instances field's values are the same words.
	semantics := append([]string(nil), c.Instances.Enum...)
	sort.Strings(semantics)
	if strings.Join(semantics, ",") != instancePerInstanceAny+","+instanceTenantTotal {
		return c, fmt.Errorf("instances enum %v must be [%s %s]", c.Instances.Enum, instancePerInstanceAny, instanceTenantTotal)
	}
	for _, iv := range []struct {
		what   string
		lo, hi float64
	}{
		{"quantile", c.Quantile.ExclusiveMinimum, c.Quantile.ExclusiveMaximum},
		{"objective", c.SloBurnRate.Objective.ExclusiveMinimum, c.SloBurnRate.Objective.ExclusiveMaximum},
		{"forecast ratio floor", c.Forecast.RatioFloorExclusiveMinimum, c.Forecast.CurrentBand},
	} {
		if !(iv.lo < iv.hi) {
			return c, fmt.Errorf("%s interval (%v,%v) is empty", iv.what, iv.lo, iv.hi)
		}
	}
	for _, e := range []struct {
		what string
		enum recipeContractEnum
	}{{"for", c.For}, {"reduce", c.Reduce}, {"measure", c.Measure}, {"mode", c.Mode}, {"slo_period", c.SloBurnRate.SloPeriod}} {
		if !contains(e.enum.Enum, e.enum.Default) {
			return c, fmt.Errorf("%s default %q is not in %v", e.what, e.enum.Default, e.enum.Enum)
		}
	}
	// The default reduce is the instant read; every other value must be a
	// range function the compiler emits (and the CI policy and VictoriaMetrics
	// accept).
	if c.Reduce.Default != reduceInstant {
		return c, fmt.Errorf("reduce default %q must be %q (the instant read existing rules compile to)", c.Reduce.Default, reduceInstant)
	}
	for _, r := range c.Reduce.Enum {
		if r != reduceInstant && !reduceOverTime[r] {
			return c, fmt.Errorf("reduce %q is not one the compiler emits (%s or one of %s)", r, reduceInstant, reduceOverTimeNames)
		}
	}
	if !contains(c.Op.Enum, c.Op.Default) {
		return c, fmt.Errorf("op default %q is not in %v", c.Op.Default, c.Op.Enum)
	}
	for _, op := range c.Op.Enum {
		if c.Op.Slug[op] == "" {
			return c, fmt.Errorf("op %q has no slug", op)
		}
	}
	// sloBurnMultipliers reads the critical (fast) and warning (slow) tiers by
	// name, so the tiers must be exactly those two.
	var tiers []string
	for _, t := range c.SloBurnRate.Tiers {
		tiers = append(tiers, t.Severity)
	}
	if strings.Join(tiers, ",") != "critical,warning" {
		return c, fmt.Errorf("slo_burn_rate tiers %v must be [critical warning]", tiers)
	}
	for _, p := range c.SloBurnRate.SloPeriod.Enum {
		for _, t := range c.SloBurnRate.Tiers {
			if _, ok := c.SloBurnRate.Multipliers[p][t.Severity]; !ok {
				return c, fmt.Errorf("slo_period %q has no %s multiplier", p, t.Severity)
			}
		}
	}
	md := c.SloBurnRate.MinEvents
	if md.Default < md.Minimum || md.Default > md.Maximum {
		return c, fmt.Errorf("min_events default %d is outside [%d, %d]", md.Default, md.Minimum, md.Maximum)
	}
	if c.Forecast.LookbackFactor < 1 {
		return c, fmt.Errorf("forecast lookback_factor %d must be at least 1", c.Forecast.LookbackFactor)
	}
	for _, d := range append([]string{c.Forecast.LookbackFloor}, c.Horizon.Enum...) {
		if _, err := durationSeconds(d); err != nil {
			return c, fmt.Errorf("forecast lookback: %w", err)
		}
	}
	// The change recipe compiles exactly these two measures (changeKind).
	measures := append([]string(nil), c.Measure.Enum...)
	sort.Strings(measures)
	if strings.Join(measures, ",") != changeDelta+","+changePercent {
		return c, fmt.Errorf("measure enum %v must be [%s %s]", c.Measure.Enum, changeDelta, changePercent)
	}
	for _, p := range []string{c.Patterns.Name, c.Patterns.Metric, c.Patterns.Label, c.Patterns.Window, c.Patterns.Decimal, c.Patterns.MinBase, c.Patterns.ThresholdNumber,
		c.EditNumber.Int, c.EditNumber.Float} {
		if _, err := regexp.Compile(p); err != nil || p == "" {
			return c, fmt.Errorf("pattern %q does not compile: %v", p, err)
		}
	}
	if c.EditNumber.IntMaxLength < 1 {
		return c, fmt.Errorf("edit_number int_max_length %d must be at least 1", c.EditNumber.IntMaxLength)
	}
	return c, nil
}

// checkInstances: a recipe's instances map has a "default", every other key
// is a mode-switching field the recipe takes, and every semantic is one the
// compiler emits for that mode (recipeKind.instances). A recipe that takes
// `==` (eqRecipes) and builds its metric side for every op
// (recipeKind.metricSideOnEveryOp) cannot declare per_instance_any:
// instanceAgg has no aggregation for `==`, so the compile would panic where
// the load should refuse the contract. A recipe the exporter has no kind for
// is refused here too.
func checkInstances(r recipeContractRecipe, eqRecipes []string) error {
	k, ok := recipeKinds[r.Name]
	if !ok {
		return fmt.Errorf("recipe %q has no recipe kind in the exporter (recipeKinds)", r.Name)
	}
	supported := k.instances()
	if _, ok := r.Instances["default"]; !ok {
		return fmt.Errorf("recipe %q instances has no \"default\"", r.Name)
	}
	for mode, sem := range r.Instances {
		if mode != "default" {
			if _, ok := instanceModeFields[mode]; !ok || !contains(r.Params, mode) {
				return fmt.Errorf("recipe %q instances key %q is neither \"default\" nor a mode field of the recipe", r.Name, mode)
			}
		}
		if !contains(supported[mode], sem) {
			return fmt.Errorf("recipe %q instances %q = %q: the compiler emits %v for that mode",
				r.Name, mode, sem, supported[mode])
		}
		// The instances field switches the mode by naming the semantic
		// other than the default: one equal to it would never switch.
		if mode == instancesField && sem == r.Instances["default"] {
			return fmt.Errorf("recipe %q instances %q = %q is its default: the field would never switch the mode", r.Name, mode, sem)
		}
		if sem == instancePerInstanceAny && k.metricSideOnEveryOp() && contains(eqRecipes, r.Name) {
			return fmt.Errorf("recipe %q instances %q = %q and op.eq_recipes lists it: per_instance_any "+
				"has no aggregation for == on a recipe whose metric side is built for every op", r.Name, mode, sem)
		}
	}
	return nil
}

// instanceMode is the key of sh's recipe mode in the contract's instances
// map: the first mode field that switches sh, else "default".
func instanceMode(sh customAlertShape) string {
	r, _ := contractRecipe(sh.Recipe)
	keys := make([]string, 0, len(r.Instances))
	for k := range r.Instances {
		keys = append(keys, k)
	}
	sort.Strings(keys)
	for _, k := range keys {
		if switched := instanceModeFields[k]; switched != nil && switched(sh, r.Instances["default"]) {
			return k
		}
	}
	return "default"
}

// instanceSemantics is the semantic the contract declares for sh's recipe
// mode.
func instanceSemantics(sh customAlertShape) string {
	r, _ := contractRecipe(sh.Recipe)
	return r.Instances[instanceMode(sh)]
}

// The grammar of a number the conf.d writer takes (pkg/confedit),
// from the contract's edit_number: an {"int": ...} value's text matches
// EditIntRe and is at most EditIntMaxLength characters long; a {"float": ...}
// value's text matches EditFloatRe. Every such text is read as the same type
// and number by a YAML 1.1 reader and a 1.2 one.
var (
	EditIntRe        = regexp.MustCompile(contract.EditNumber.Int)
	EditFloatRe      = regexp.MustCompile(contract.EditNumber.Float)
	EditIntMaxLength = contract.EditNumber.IntMaxLength
)

// requireNonEmpty reports the first string, slice or map under v that is
// empty and not tagged optional:"true" — a key dropped from the contract, or
// written as null / "" / [] / {}, decodes to that zero value.
func requireNonEmpty(v reflect.Value, path string) error {
	switch v.Kind() {
	case reflect.String:
		if v.Len() == 0 {
			return fmt.Errorf("%s is missing or empty", path)
		}
	case reflect.Slice, reflect.Map:
		if v.Len() == 0 {
			return fmt.Errorf("%s is missing or empty", path)
		}
		if v.Kind() == reflect.Slice {
			for i := 0; i < v.Len(); i++ {
				if err := requireNonEmpty(v.Index(i), fmt.Sprintf("%s[%d]", path, i)); err != nil {
					return err
				}
			}
			return nil
		}
		iter := v.MapRange()
		for iter.Next() {
			if err := requireNonEmpty(iter.Value(), fmt.Sprintf("%s.%v", path, iter.Key())); err != nil {
				return err
			}
		}
	case reflect.Struct:
		t := v.Type()
		for i := 0; i < t.NumField(); i++ {
			f := t.Field(i)
			if f.Tag.Get("optional") == "true" {
				continue
			}
			name := strings.Split(f.Tag.Get("json"), ",")[0]
			if f.Anonymous {
				name = ""
			}
			sub := path
			if name != "" {
				sub = path + "." + name
			}
			if err := requireNonEmpty(v.Field(i), sub); err != nil {
				return err
			}
		}
	}
	return nil
}

func contains(xs []string, x string) bool {
	for _, v := range xs {
		if v == x {
			return true
		}
	}
	return false
}

func stringSet(xs []string) map[string]bool {
	m := make(map[string]bool, len(xs))
	for _, x := range xs {
		m[x] = true
	}
	return m
}

// oneOf renders an enum for an error message: "1h/2h/4h".
func oneOf(xs []string) string { return strings.Join(xs, "/") }

// contractRecipe returns the contract's entry for recipe.
func contractRecipe(recipe string) (recipeContractRecipe, bool) {
	for _, r := range contract.Recipes {
		if r.Name == recipe {
			return r, true
		}
	}
	return recipeContractRecipe{}, false
}

// RecipeStatus returns a recipe's lifecycle status (one of the contract's
// lifecycle values). An unknown recipe reports "active": RecipeID is the
// authority that rejects unknown recipes, so this accessor never blocks on an
// unknown name.
func RecipeStatus(recipe string) string {
	for _, r := range contract.Recipes {
		if r.Name == recipe {
			return r.Status
		}
	}
	return "active"
}

// RecipeFieldOrder returns the canonical order of a recipe declaration's keys
// (recipe → identity → metric(s) → params → routing).
func RecipeFieldOrder() []string {
	out := make([]string, 0, len(contract.Fields))
	for _, f := range contract.Fields {
		out = append(out, f.Name)
	}
	return out
}

// RecipeQuotedTextFields returns the recipe fields whose TEXT is part of the
// contract and so must be a quoted YAML string (schema type: string), each
// mapped to the example a violation message quotes, plus the field names
// sorted for a deterministic report.
func RecipeQuotedTextFields() (map[string]string, []string) {
	m := map[string]string{}
	var names []string
	for _, f := range contract.Fields {
		if f.QuotedExample != "" {
			m[f.Name] = f.QuotedExample
			names = append(names, f.Name)
		}
	}
	sort.Strings(names)
	return m, names
}
