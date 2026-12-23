---
title: "Custom Alert Recipe Builder — pure recipe/validation/YAML engine"
purpose: |
  Pure functions extracted from recipe-builder.jsx (ADR-105 §3, #741):
  recipe lifecycle status, field-layout model, per-field + whole-recipe
  validation, plain-English summary, and the `_custom_alerts` recipe object
  + copy-paste YAML snippet (the "Dumb Handoff" payload).

  Pre-this-split these ~14 functions were inline at the top of
  recipe-builder.jsx (~200 LOC of the 720-LOC monolith), covered only via
  the slower .tsx lifecycle/UI tests. Splitting matches the
  capacity-planner/calc.js pattern and lets the recipe/validation/YAML logic
  be unit-tested directly. Behaviour is preserved verbatim — the functions
  are moved, not rewritten.

  All enums derive from recipe-enums.json (schema-extracted; a Vitest
  drift-guard keeps it honest) — NO hardcoded enums here. `recipeSummary`
  and `yamlSnippet` read window.__t for their user-facing strings (same
  live-global-with-fallback idiom as the rest of the portal).

  Public API:
    recipeStatus(r)                 ADR-105 §8 lifecycle status (advisory)
    formSupported(recipe)           does the recipe have a form (vs YAML-only)
    isValidName/Metric(s)           per-field structural validators (the
                                    window one is internal: isFieldValid)
    readThreshold(s)                a "value[:sev]" string as the exporter reads it
    parseThresholdValue(s)          its number, or NaN when the exporter reads none
    composeThreshold(f)             fold value + severity → "value:severity"
    initialFormState(initialValue)  the form's opening state; splits a stored
                                    "value:severity" into the two fields
    requiredFields(recipe)          required-field list for the state gate
    isFieldValid(field, value)      per-field validity
    opOptions(recipe[, original, reduce])
                                    the operators the op select offers; no `==`
                                    when the record keeps a stored group_by (#3958)
                                    or the form's reduce is not the instant read
    eqBlockedByGroupBy(recipe, original)
                                    whether `==` is withheld for that reason
    eqBlockedByReduce(recipe, reduce)
                                    the same for a non-instant reduce
    formForRecipe(next, recipe, f[, original])
                                    the form's state after a recipe change
    withField(f, key, value)        the form's state after a field is set by hand
    recipeFields(recipe, f)         the fields the form shows now, in order
    recipeRuleError(recipe, f)      the recipe-specific refusal, or null
    windowOptions(recipe)           the windows a recipe takes when the contract
                                    bounds them (change), else null
    windowError(recipe, f)          why a bounded window (or a `for` not shorter
                                    than it) is refused, or null
    allRequiredValid(recipe, f[, original])
                                    summary/submit gate
    recipeSummary(recipe, f[, original])
                                    plain-English summary (null until valid)
    buildRecipeObject(recipe, f[, original])
                                    the RecipeObject handoff payload; with the
                                    stored recipe an edit opened with, keeps
                                    the members the form does not own (#3920)
    yamlSnippet(tenantId, obj)      copy-paste _custom_alerts YAML block
    FIELDS_BY_RECIPE / METRIC_FIELDS  render-order field model
---

import ENUMS from '../_common/data/recipe-enums.json';
import RECIPE_STATUS from '../_common/data/recipe-status.json';
import { trimThreshold, readThreshold, thresholdScalarText } from '../_common/validation/threshold-value.js';
import { yamlScalar } from '../_common/format/yaml-scalar.js';

/* ── i18n helper ───────────────────────────────────────────────────── */
const t = window.__t || ((zh, en) => en);

/* Recipe lifecycle status (ADR-105 §8), generated from the exporter's recipe
 * contract (pkg/config/recipe_contract.json) into recipe-status.json. Unknown → active. This is ADVISORY UX only: the tenant-api
 * writer is the eol-expansion authority (B2-wide). */
function recipeStatus(r) {
  return (RECIPE_STATUS.statuses && RECIPE_STATUS.statuses[r]) || 'active';
}

/* The fields this form can render. Which of them a recipe takes, which it
 * requires and in which order they come is the recipe contract's
 * (recipe-enums.json recipeSpecs / fields / baseRequired, generated from the
 * exporter's pkg/config/recipe_contract.json, #3229); only "can the form
 * render it" is a UI fact.
 *
 * DEFERRED (S6b-1 scope): `selectors` / `selectors_re` (label filters) and
 * `group_by` are NOT yet surfaced — the MVP authors whole-metric recipes; a
 * dynamic key→value selectors editor is a fast-follow (the schema + compiler
 * already accept them). The form cannot AUTHOR them, but editing a stored
 * recipe that has them keeps them: buildRecipeObject carries every member the
 * form does not own back from the original (#3920). */
const FORM_FIELDS = [
  'metric', 'denominator_metric', 'capacity_metric', 'op', 'instances', 'measure',
  'window', 'reduce', 'horizon', 'quantile', 'threshold', 'min_base', 'mode', 'for',
];

/* The members of a stored recipe the form owns: what it renders (FORM_FIELDS),
 * the two it renders outside the per-recipe layout (the recipe select and the
 * name input) and `severity`, its half of threshold's value:severity. On an
 * edit these are the form's to write or to leave out; every other member is
 * carried back as stored (#3920). tests/recipe-builder-engine.test.ts holds
 * this set equal to the form state's keys, so a field added to the form
 * cannot stay "not the form's" here and come back after the user cleared it. */
const FORM_OWNED_KEYS = ['recipe', 'name', 'severity', ...FORM_FIELDS];

/* The form fields the exporter fills in when a declaration leaves them out,
 * with the value it fills in (the recipe contract's defaults). `instances`
 * has one per recipe: see contractDefault. */
const CONTRACT_DEFAULTS = {
  op: ENUMS.opDefault, quantile: ENUMS.quantileDefault,
  mode: ENUMS.modeDefault, for: ENUMS.forDefault,
  reduce: ENUMS.reduceDefault, measure: ENUMS.measureDefault,
};

const METRIC_FIELDS = ['metric', 'denominator_metric', 'capacity_metric'];

function recipeSpec(recipe) {
  return Object.prototype.hasOwnProperty.call(ENUMS.recipeSpecs, recipe)
    ? ENUMS.recipeSpecs[recipe] : null;
}

function contractDefault(recipe, field) {
  if (field !== 'instances') return CONTRACT_DEFAULTS[field];
  const spec = recipeSpec(recipe);
  return spec ? spec.instancesDefault : undefined;
}

/* Whether the declaration picks `field` for this recipe (its param). */
function takes(recipe, field) {
  const spec = recipeSpec(recipe);
  return !!spec && spec.params.includes(field);
}

/* A recipe the form cannot fully render (one of its required fields is not a
 * form field — e.g. slo_burn_rate's objective, ADR-105 §11) has no form support:
 * rendering the generic skeleton for it would be a dead end, so the builder
 * disables the option for NEW alerts and shows a YAML-only callout (an
 * existing declaration loaded via initialValue keeps its option selectable so
 * the callout — not a wrong form — renders). */
function formSupported(recipe) {
  const spec = recipeSpec(recipe);
  return !!spec && spec.required.every((field) => FORM_FIELDS.includes(field));
}

/* Render order per form-supported recipe: the contract's field order, the
 * recipe's params the form can render, with the severity dropdown (the UI
 * half of threshold's value:severity) right after threshold. */
const FIELDS_BY_RECIPE = Object.fromEntries(
  ENUMS.recipe.filter(formSupported).map((recipe) => {
    const { params } = recipeSpec(recipe);
    const order = ENUMS.fields.filter((field) => params.includes(field) && FORM_FIELDS.includes(field));
    return [recipe, order.flatMap((field) => (field === 'threshold' ? ['threshold', 'severity'] : [field]))];
  }),
);

/* The fields the form shows now: min_base is a floor on a percent change
 * only, and the exporter refuses it beside `measure: delta`. */
function recipeFields(recipe, f) {
  const fields = FIELDS_BY_RECIPE[recipe] || [];
  return f.measure === 'percent' ? fields : fields.filter((field) => field !== 'min_base');
}

const NAME_RE = new RegExp(ENUMS.patterns.name);
const METRIC_RE = new RegExp(ENUMS.patterns.metric);
const WINDOW_RE = new RegExp(ENUMS.patterns.window);
const DECIMAL_RE = new RegExp(ENUMS.patterns.decimal);
const MIN_BASE_RE = new RegExp(ENUMS.patterns.minBase);

/* ── validation (pure UX fast-feedback; the S5 Go preflight + CI are the
 * authority). Every enum, pattern and bound comes from recipe-enums.json,
 * which is GENERATED from the recipe contract the exporter embeds (#3229), so
 * the form cannot accept what the exporter refuses. ─── */
function isValidName(s) { return typeof s === 'string' && NAME_RE.test(s); }
function isValidMetric(s) { return typeof s === 'string' && METRIC_RE.test(s); }
function isValidWindow(s) { return typeof s === 'string' && WINDOW_RE.test(s); }

/* ── the threshold value, read as the exporter reads it (#3457) ───────
 * The reader itself is _common/validation/threshold-value.js, shared with
 * the simulators (#3865); this file's half of the table it is held to is
 * tests/threshold-value-matrix.test.ts. */

function parseThresholdValue(s) {
  const read = readThreshold(s);
  return read.ok && read.number !== null ? read.number : NaN;
}

/* The value half of what is typed in the threshold field, for display and
 * for composeThreshold. A field the exporter cannot read keeps its whole
 * text, so the composed value is one the exporter refuses too — never a
 * different, readable value cut out of it. */
function thresholdValuePart(s) {
  const read = readThreshold(s);
  return read.ok ? read.valuePart : trimThreshold(typeof s === 'string' ? s : '');
}

/* The threshold field holds the VALUE only; the severity dropdown is the
 * single source of severity (no dual-entry). composeThreshold folds them
 * back into the schema's `value:severity` string for the emitted recipe +
 * summary, so the dropdown is never a no-op. A ':warning' / ':critical'
 * typed into the value field is dropped (the dropdown wins). */
function composeThreshold(f) {
  const value = thresholdValuePart(f.threshold);
  const sev = f.severity || ENUMS.severityDefault;
  return `${value}:${sev}`;
}

/* The form's state when it opens (#3826). A stored recipe carries its
 * severity INSIDE `threshold` ('70:critical') and has no `severity` member,
 * while the form keeps the two apart and composeThreshold appends the
 * dropdown's. So the stored text is read the way the exporter reads it and
 * split into the two fields here.
 * ⛔ Spreading `initialValue` over a default severity instead leaves the
 * dropdown on the default, and saving an untouched critical alert writes it
 * back as a warning one.
 * A threshold the exporter cannot read ('70:high') stays whole in the value
 * field, so what the form would emit is refused too. */
function initialFormState(initialValue) {
  const base = {
    name: '', metric: '', denominator_metric: '', capacity_metric: '',
    op: ENUMS.opDefault, window: '5m', horizon: '4h', quantile: ENUMS.quantileDefault,
    threshold: '', severity: ENUMS.severityDefault,
    mode: ENUMS.modeDefault, for: ENUMS.forDefault,
    min_base: '',
    ...(initialValue || {}),
  };
  // Empty reads as not written, which is the contract's default: the selects
  // show the value the alert runs with.
  const recipe = (initialValue && initialValue.recipe) || ENUMS.recipe[0];
  for (const field of ['reduce', 'measure', 'instances']) {
    if (!base[field]) base[field] = contractDefault(recipe, field);
  }
  // Stored unquoted (min_base: 100) it is a number here, as it is in the
  // exporter before it takes the text; the field and what is written back are text.
  if (typeof base.min_base === 'number') base.min_base = String(base.min_base);
  const text = thresholdScalarText(base.threshold);
  if (text === null) return base;
  base.threshold = text;
  const read = readThreshold(text);
  if (!read.ok) return base;
  // A suffix in the stored text is the stored severity. Without one the
  // exporter reads the default, unless the caller named a severity itself.
  if (trimThreshold(text).includes(':')) base.severity = read.severity;
  // '70:warning:critical' reads as the value '70:warning' (no number) at
  // critical. Its value half is not put in the field alone: composeThreshold
  // would read THAT again and emit '70:critical', a value the exporter
  // serves. The whole text stays, and is emitted as the same reading.
  if (!read.valuePart.includes(':')) base.threshold = read.valuePart;
  return base;
}

function requiredFields(recipe) {
  const spec = recipeSpec(recipe);
  const all = [...ENUMS.baseRequired, ...(spec ? spec.required : [])].filter((field) => field !== 'recipe');
  return ENUMS.fields.filter((field) => all.includes(field));
}

/* Whether `==` is withheld from an eq recipe because the record the form
 * hands off keeps the stored recipe's group_by (#3958). The exporter refuses
 * group_by with op `==` (custom_alert.go: a non-empty group_by and `==`), the
 * form has no group_by field, and buildRecipeObject carries the stored one
 * over — so offering `==` would produce a record the save refuses for a
 * reason the form does not show. An empty list is no group_by there.
 * Every eq recipe takes group_by by the contract, so carriesOver always
 * carries it on a kind change; were one not to, this would withhold `==`
 * more often than needed, never less. */
function eqBlockedByGroupBy(recipe, original) {
  if (!original || !ownsKey(original, 'group_by') || !ENUMS.eqRecipes.includes(recipe)) return false;
  const g = original.group_by;
  return !(g === null || g === undefined || (Array.isArray(g) && g.length === 0));
}

/* eqBlockedByReduce: the same for the form's reduce. The exporter refuses `==`
 * with any reduce but the instant read (the contract default). */
function eqBlockedByReduce(recipe, reduce) {
  return ENUMS.eqRecipes.includes(recipe) && takes(recipe, 'reduce')
    && !!reduce && reduce !== ENUMS.reduceDefault;
}

/* The operators a recipe accepts: `==` only on the contract's eq recipes
 * (#810 — exact match on a raw gauge; computed floats reject it), and not
 * when an edit keeps a stored group_by (eqBlockedByGroupBy) or the form reads
 * a reduction (eqBlockedByReduce). */
function opOptions(recipe, original, reduce) {
  const spec = recipeSpec(recipe);
  if (spec && spec.fixedOp) return [spec.fixedOp];
  const eq = ENUMS.eqRecipes.includes(recipe) && !eqBlockedByGroupBy(recipe, original)
    && !eqBlockedByReduce(recipe, reduce);
  return ENUMS.op.filter((op) => op !== '==' || eq);
}

/* The op to keep when the recipe changes: the current one if the new recipe
 * takes it, else the default — so a `==` picked on threshold does not stay in
 * state (invisible behind a select showing ">") after switching to rate. */
function opFor(recipe, op, original, reduce) {
  const options = opOptions(recipe, original, reduce);
  if (options.includes(op)) return op;
  return options.includes(ENUMS.opDefault) ? ENUMS.opDefault : options[0];
}

/* Why a forecast ratio-mode floor is refused, or null: the exporter refuses a
 * floor outside (floor minimum, current band) — at or above the band the band
 * gate neuters it. */
function forecastFloorError(recipe, f) {
  if (recipe !== 'forecast' || !f.capacity_metric || !f.threshold) return null;
  const floor = parseThresholdValue(f.threshold);
  if (Number.isNaN(floor)) return null;
  const lo = ENUMS.forecastRatioFloorMin;
  const hi = ENUMS.forecastCurrentBand;
  if (floor > lo && floor < hi) return null;
  return t(`比例模式的閾值須在 (${lo}, ${hi}) 之間：達到或超過現狀 band 的下限會被 band 閘門抵銷`,
    `a ratio-mode floor must be in (${lo}, ${hi}): at or above the current-state band it is neutered by the band gate`);
}

/* Why a gauge_ratio threshold is refused, or null: the exporter takes a
 * fraction above 0 only (a ratio of two non-negative gauges is never below
 * 0, so 0 or less with `>` fires on every pair and with `<` never). */
function gaugeRatioThresholdError(recipe, f) {
  if (recipe !== 'gauge_ratio' || !f.threshold) return null;
  const v = parseThresholdValue(f.threshold);
  if (Number.isNaN(v) || v > 0) return null;
  return t('比值門檻須大於 0（分數，例如 0.9）', 'a ratio threshold must be above 0 (a fraction, e.g. 0.9)');
}

/* Why a metric name is refused, or null: the contract's
 * refusedMetricSuffixes (gauge_ratio, change: a counter's or a histogram's
 * ending, whose value only grows) — the exporter refuses them on submit. */
function metricSuffixError(recipe, f) {
  const spec = recipeSpec(recipe);
  const suffixes = spec?.refusedMetricSuffixes || [];
  // Only the fields this recipe takes: a value the form keeps from another
  // recipe (a ratio's denominator, then a switch to change) is not submitted.
  for (const field of ['metric', 'denominator_metric'].filter((name) => (spec?.params || []).includes(name))) {
    const name = f[field];
    const suffix = name && suffixes.find((s) => name.endsWith(s));
    if (suffix) {
      return t(`${field} ${name} 以 ${suffix} 結尾，是 counter 或 histogram：它的值只增不減，讀它的當下值量到的是程序運行多久；讀增率請改用 rate 或 ratio`,
        `${field} ${name} ends in ${suffix}, a counter or histogram: its value only grows, so reading its current value measures uptime; to read its rate use rate or ratio`);
    }
  }
  return null;
}

/* The windows a recipe takes when the contract bounds them (change: the
 * window is how far back the value is read), or null for any duration. */
function windowOptions(recipe) {
  const byRecipe = ENUMS.windowEnum || {};
  return Object.prototype.hasOwnProperty.call(byRecipe, recipe) ? byRecipe[recipe] : null;
}

const UNIT_SECONDS = { h: 3600, m: 60, s: 1 };

/* A one-unit duration (the window and for enums) in seconds, else NaN. */
function durationSeconds(d) {
  const m = /^([0-9]+)([hms])$/.exec(typeof d === 'string' ? d : '');
  return m ? Number(m[1]) * UNIT_SECONDS[m[2]] : NaN;
}

/* Why a bounded window is refused, or null: it must be one of the recipe's
 * windows, and `for` shorter than it (the exporter refuses a `for` as long
 * as the window: the value window ago would already be past the change). */
function windowError(recipe, f) {
  const options = windowOptions(recipe);
  if (!options || !f.window) return null;
  if (!options.includes(f.window)) {
    return t(`視窗須為 ${options.join(', ')} 之一`, `the window must be one of ${options.join(', ')}`);
  }
  const forVal = f.for || ENUMS.forDefault;
  if (durationSeconds(forVal) >= durationSeconds(f.window)) {
    return t(`持續時間 (for) ${forVal} 須短於視窗 ${f.window}`, `for ${forVal} must be shorter than the window ${f.window}`);
  }
  return null;
}

/* Why a change percent threshold is refused, or null: a gauge falls at most
 * to 0, a change of -1, so the exporter refuses a threshold under -1 and -1
 * with `<` or `>=` (never or always crossed). */
function changePercentThresholdError(recipe, f) {
  if (recipe !== 'change' || !f.threshold || f.measure !== 'percent') return null;
  const v = parseThresholdValue(f.threshold);
  const op = f.op || ENUMS.opDefault;
  if (Number.isNaN(v) || (v > -1 || (v === -1 && (op === '<=' || op === '>')))) return null;
  return t('比例門檻不能低於 -1（掉到 0 是 -1，寫 <= -1）：這樣的門檻永遠不會越過或永遠越過',
    'a percent threshold cannot go below -1 (falling to 0 is -1, write <= -1): such a threshold is never or always crossed');
}

/* Why a typed-in value is refused, or null: these fields are plain text, so
 * without a word the submit button would be grey for no visible reason. */
function formatError(recipe, f) {
  const messages = {
    window: t('視窗須為正的時間長度，單位 h、m、s、ms，由大到小（例如 5m、1h30m）',
      'the window must be a positive duration in h, m, s, ms, largest unit first (e.g. 5m, 1h30m)'),
    quantile: t(`分位數須在 ${ENUMS.quantileRange.join(' 與 ')} 之間，例如 0.99`,
      `the quantile must be between ${ENUMS.quantileRange.join(' and ')}, e.g. 0.99`),
    min_base: t('基準值下限須為大於 0 的數字，寫法不帶多餘的 0（例如 100、1.5）',
      'the smallest earlier value must be a number above 0 without extra zeros (e.g. 100, 1.5)'),
  };
  const shown = recipeFields(recipe, f);
  for (const field of Object.keys(messages)) {
    if (field === 'window' && windowOptions(recipe)) continue; // windowError says it
    if (shown.includes(field) && f[field] && !isFieldValid(field, f[field])) return messages[field];
  }
  return null;
}

/* The recipe-specific refusal the form shows (one that spans fields or reads
 * the contract beyond a field's format), or null. */
function recipeRuleError(recipe, f) {
  return formatError(recipe, f) || metricSuffixError(recipe, f) || forecastFloorError(recipe, f) || gaugeRatioThresholdError(recipe, f)
    || changePercentThresholdError(recipe, f);
}

/* The window for a recipe: the wanted one if the recipe takes it, else the
 * first of its bounded windows (a new change form would otherwise open on the
 * default 5m, which change refuses). */
function windowFor(recipe, window) {
  const options = windowOptions(recipe);
  return !options || options.includes(window) ? window : options[0];
}

/* The form's state after a recipe change. What the user (or the stored recipe)
 * chose stays chosen: a value the new recipe does not take is put aside in
 * `kept`, not lost, and comes back with the next recipe that takes it — going
 * through another recipe and back changes nothing. The form shows the value in
 * effect; picking one by hand ends the keeping (withField).
 *
 * `instances` counts as chosen where the recipe lets the declaration pick it,
 * its default included: gauge_ratio judges each instance by default and change
 * the tenant's total, so the one in effect is carried, and buildRecipeObject
 * writes it out where it is not the new recipe's default. A recipe that fixes
 * its semantic chooses nothing. */
function formForRecipe(next, recipe, f, original) {
  const kept = f.kept || {};
  const wanted = {
    op: ownsKey(kept, 'op') ? kept.op : f.op,
    window: ownsKey(kept, 'window') ? kept.window : f.window,
    instances: takes(recipe, 'instances') ? f.instances : kept.instances,
  };
  const now = {
    op: opFor(next, wanted.op, original, f.reduce),
    window: windowFor(next, wanted.window),
    instances: (takes(next, 'instances') && wanted.instances) || contractDefault(next, 'instances'),
  };
  const aside = Object.keys(wanted).filter((key) => wanted[key] !== undefined
    && (wanted[key] !== now[key] || (key === 'instances' && !takes(next, key))));
  return {
    ...f, ...now,
    kept: aside.length ? Object.fromEntries(aside.map((key) => [key, wanted[key]])) : undefined,
  };
}

/* The form's state after a field is set by hand. */
function withField(f, key, value) {
  const { [key]: _dropped, ...kept } = f.kept || {};
  return { ...f, [key]: value, kept: Object.keys(kept).length ? kept : undefined };
}

/* A decimal strictly inside the open interval (lo, hi). */
function inOpenRange(s, [lo, hi]) {
  if (typeof s !== 'string' || !DECIMAL_RE.test(s)) return false;
  const n = Number(s);
  return Number.isFinite(n) && n > lo && n < hi;
}

function isFieldValid(field, value) {
  switch (field) {
    case 'name': return isValidName(value);
    case 'metric':
    case 'denominator_metric':
    case 'capacity_metric': return isValidMetric(value);
    case 'window': return isValidWindow(value);
    case 'horizon': return ENUMS.horizon.includes(value);
    case 'quantile': return inOpenRange(value, ENUMS.quantileRange);
    case 'min_base': return typeof value === 'string' && MIN_BASE_RE.test(value);
    case 'reduce':
    case 'measure':
    case 'instances': return ENUMS[field].includes(value);
    case 'threshold': return !Number.isNaN(parseThresholdValue(value));
    default: return true;
  }
}

/* allRequiredValid — the state-machine gate for the summary + submit.
 * False until every required field is present and structurally valid, so
 * the plain-English summary never renders [undefined] (review Reef 4). */
function allRequiredValid(recipe, f, original) {
  if (!formSupported(recipe)) return false; // YAML-only recipe: never "ready"
  const required = requiredFields(recipe);
  // Required fields: must be present AND valid.
  for (const field of required) {
    if (!f[field] || !isFieldValid(field, f[field])) return false;
  }
  // Optional fields shown on THIS recipe's form: if filled, must also be
  // valid — else a garbage capacity_metric / quantile would slip through to
  // a YAML the S5 Go preflight then rejects, breaking the "validate up
  // front" promise. (name is checked via `required` above; it is rendered
  // outside FIELDS_BY_RECIPE, so iterating only the map would skip it.)
  for (const field of recipeFields(recipe, f)) {
    if (!required.includes(field) && f[field] && !isFieldValid(field, f[field])) return false;
  }
  if (f.op && !opOptions(recipe, original, f.reduce).includes(f.op)) return false;
  if (recipeRuleError(recipe, f)) return false;
  if (windowError(recipe, f)) return false;
  return true;
}

/* ── plain-English summary (dynamic, ZH-primary; NEVER exposes PromQL /
 * series / labels). null until allRequiredValid. ───────────────────── */
function recipeSummary(recipe, f, original) {
  if (!allRequiredValid(recipe, f, original)) return null;
  // Said only where the declaration picks it; elsewhere the recipe fixes it.
  const eachInstance = (f.instances || contractDefault(recipe, 'instances')) === 'per_instance_any';
  // A stored group_by the record keeps splits the total: one per label value.
  const groups = original && Array.isArray(original.group_by) && carriesOver(recipe, original, 'group_by')
    ? original.group_by : [];
  const totalZh = groups.length ? `每個 ${groups.join('、')} 合計的 ` : '整個租戶合計的 ';
  const totalEn = groups.length ? `(total per ${groups.join(', ')})` : '(tenant total)';
  const whoZh = eachInstance ? '任一實例的 ' : totalZh;
  const whoEn = eachInstance ? '(any instance)' : totalEn;
  const value = thresholdValuePart(f.threshold);
  const sev = f.severity || ENUMS.severityDefault; // dropdown is the SoT
  const op = f.op || ENUMS.opDefault;
  switch (recipe) {
    case 'threshold':
      if (f.reduce && f.reduce !== ENUMS.reduceDefault) {
        const zh = { avg: '平均值', max: '最大值', min: '最小值' }[f.reduce];
        return t(`當 ${f.metric} 在 ${f.window} 內的${zh} ${op} ${value} 時，觸發 ${sev} 告警`,
          `fires ${sev} when the ${f.reduce} of ${f.metric} over ${f.window} ${op} ${value}`);
      }
      return t(`當 ${f.metric} 的當下值 ${op} ${value} 時，觸發 ${sev} 告警`,
        `fires ${sev} when the current value of ${f.metric} ${op} ${value}`);
    case 'rate':
      return t(`當 ${f.metric} 的每秒速率在 ${f.window} 內 ${op} ${value} 時，觸發 ${sev} 告警`,
        `fires ${sev} when the per-second rate of ${f.metric} ${op} ${value} over ${f.window}`);
    case 'ratio':
      return t(`當 ${f.metric} / ${f.denominator_metric} 的比例在 ${f.window} 內 ${op} ${value} 時，觸發 ${sev} 告警`,
        `fires ${sev} when ${f.metric} / ${f.denominator_metric} ${op} ${value} over ${f.window}`);
    case 'gauge_ratio':
      return t(`當${whoZh}${f.metric} / ${f.denominator_metric} 的當下比值 ${op} ${value} 時，觸發 ${sev} 告警`,
        `fires ${sev} when ${f.metric} / ${f.denominator_metric} ${whoEn} ${op} ${value}`);
    case 'change': {
      if (f.measure === 'percent') {
        const floorZh = f.min_base ? `；${f.window} 前的值低於 ${f.min_base} 時不判斷` : '';
        const floorEn = f.min_base ? `; not judged where the value ${f.window} ago is below ${f.min_base}` : '';
        return t(`當${whoZh}${f.metric} 相對於 ${f.window} 前的變化比例 ${op} ${value} 時（-0.3 為下降 30%），觸發 ${sev} 告警${floorZh}`,
          `fires ${sev} when ${f.metric} ${whoEn} changed by ${op} ${value} of its value ${f.window} ago (-0.3 = dropped 30%)${floorEn}`);
      }
      return t(`當${whoZh}${f.metric} 與 ${f.window} 前相比的變化量 ${op} ${value} 時，觸發 ${sev} 告警`,
        `fires ${sev} when ${f.metric} ${whoEn} changed by ${op} ${value} since ${f.window} ago`);
    }
    case 'absence':
      return t(`當 ${f.metric} 連續 ${f.window} 無數據時，觸發 ${sev} 告警`,
        `fires ${sev} when ${f.metric} has no data for ${f.window}`);
    case 'p99_latency': {
      const q = f.quantile || ENUMS.quantileDefault;
      return t(`當 ${f.metric} 的 p${q} 延遲在 ${f.window} 內 ${op} ${value} 秒時，觸發 ${sev} 告警`,
        `fires ${sev} when the p${q} latency of ${f.metric} ${op} ${value}s over ${f.window}`);
    }
    case 'forecast':
      if (f.capacity_metric) {
        return t(`當 ${f.metric} / ${f.capacity_metric} 的比例預測在 ${f.horizon} 內 ${op} ${value} 時，觸發 ${sev} 告警`,
          `fires ${sev} when ${f.metric} / ${f.capacity_metric} is predicted to ${op} ${value} within ${f.horizon}`);
      }
      return t(`當 ${f.metric} 預測在 ${f.horizon} 內 ${op} ${value} 時，觸發 ${sev} 告警`,
        `fires ${sev} when ${f.metric} is predicted to ${op} ${value} within ${f.horizon}`);
    default: return null;
  }
}

/* ── recipe object + YAML snippet (the Dumb Handoff payload) ────────── */
function ownsKey(obj, k) { return Object.prototype.hasOwnProperty.call(obj, k); }

/* A copy that shares nothing mutable with the stored recipe (its values are
 * JSON: scalars, lists and maps). */
function cloneStored(v) {
  if (Array.isArray(v)) return v.map(cloneStored);
  if (v && typeof v === 'object') {
    return Object.fromEntries(Object.entries(v).map(([k, x]) => [k, cloneStored(x)]));
  }
  return v;
}

/* Whether a member the form does not own is carried from `original` into a
 * recipe of kind `recipe`. Same kind: always — it is what was stored. Kind
 * changed: only what the new kind takes by the recipe contract (its params;
 * group_by where the recipe takes it), so slo_burn_rate's objective does not
 * land on a threshold recipe and group_by does not land on absence, which the
 * exporter refuses. A member the contract does not list at all is not this
 * form's to judge and stays. */
function carriesOver(recipe, original, key) {
  if (original.recipe === recipe || !ENUMS.fields.includes(key)) return true;
  const spec = recipeSpec(recipe);
  if (!spec) return true;
  return key === 'group_by' ? !!spec.groupBy : spec.params.includes(key);
}

/* buildRecipeObject(recipe, f[, original]) — what the form hands off.
 *
 * `original` is the stored recipe an EDIT opened with (#3920). The caller
 * replaces the stored recipe with the result, so whatever is not in the
 * result is deleted from the tenant's file:
 *   - a member the form does not own (selectors, selectors_re, group_by, …)
 *     comes back as stored. Dropping it would widen what the alert matches
 *     without anyone having asked for that.
 *   - a member the form owns is the form's: its value, or absent when the
 *     form emits none (a cleared optional field is NOT restored from
 *     `original`).
 *   - a field `original` left to the exporter's default is not written back
 *     while the form still holds that default.
 *   - members keep `original`'s order; what the form adds comes after. */
function buildRecipeObject(recipe, f, original) {
  const obj = { recipe, name: f.name, metric: f.metric, threshold: composeThreshold(f) };
  const fields = recipeFields(recipe, f);
  for (const k of ['op', 'instances', 'measure', 'window', 'reduce', 'horizon', 'quantile', 'min_base',
    'denominator_metric', 'capacity_metric', 'mode', 'for']) {
    if (!fields.includes(k) || !f[k]) continue;
    if (original && !ownsKey(original, k) && f[k] === contractDefault(recipe, k)) continue;
    obj[k] = f[k];
  }
  if (!original) return obj;
  const out = {};
  for (const k of Object.keys(original)) {
    if (FORM_OWNED_KEYS.includes(k)) {
      if (ownsKey(obj, k)) out[k] = obj[k];
    } else if (carriesOver(recipe, original, k)) {
      out[k] = cloneStored(original[k]);
    }
  }
  for (const k of Object.keys(obj)) {
    if (!ownsKey(out, k)) out[k] = obj[k];
  }
  return out;
}

function yamlSnippet(tenantId, obj) {
  const id = tenantId || 'YOUR_TENANT_ID';
  const lines = [
    `# ${t('加入你的 conf.d 對應租戶檔', 'add under your conf.d tenant file')}`,
    'tenants:', `  ${id}:`, '    _custom_alerts:',
  ];
  Object.keys(obj).forEach((k, i) => {
    lines.push(`${i === 0 ? '      - ' : '        '}${k}: ${yamlScalar(obj[k])}`);
  });
  return lines.join('\n');
}

export {
  recipeStatus,
  formSupported,
  isValidName,
  isValidMetric,
  readThreshold,
  parseThresholdValue,
  composeThreshold,
  initialFormState,
  requiredFields,
  isFieldValid,
  opOptions,
  eqBlockedByGroupBy,
  eqBlockedByReduce,
  opFor,
  formForRecipe, withField,
  recipeFields,
  recipeRuleError,
  windowOptions,
  windowError,
  allRequiredValid,
  recipeSummary,
  buildRecipeObject,
  yamlSnippet,
  FIELDS_BY_RECIPE,
  METRIC_FIELDS,
  FORM_OWNED_KEYS,
};
