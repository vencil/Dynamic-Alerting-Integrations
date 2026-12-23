/**
 * Unit tests for recipe-builder's pure engine (extracted from
 * recipe-builder.jsx into recipe-builder/engine.js this PR).
 *
 * Before the split these ~14 functions were inline in the 720-LOC JSX
 * monolith, covered only via slower .tsx lifecycle/UI tests. These tests
 * pin the recipe/validation/YAML behavior directly with real golden values
 * (the RecipeObject + emitted YAML are consumed by the S5 Go preflight, so
 * they must be byte-stable across the refactor). Golden strings are the
 * actual current output — not empty-vs-empty — to avoid the false-green trap.
 *
 * recipeSummary / yamlSnippet read window.__t (English via test-setup.ts).
 */
import { describe, it, expect, vi } from 'vitest';
import ENUMS from '../src/interactive/tools/_common/data/recipe-enums.json';
import {
  recipeStatus,
  formSupported,
  isValidName,
  isValidMetric,
  parseThresholdValue,
  composeThreshold,
  requiredFields,
  isFieldValid,
  opOptions,
  opFor,
  recipeRuleError,
  windowOptions,
  windowError,
  formForRecipe, withField,
  recipeFields,
  FIELDS_BY_RECIPE,
  allRequiredValid,
  recipeSummary,
  buildRecipeObject,
  initialFormState,
  FORM_OWNED_KEYS,
  yamlSnippet,
} from '../src/interactive/tools/recipe-builder/engine.js';

const validThreshold = {
  name: 'high_cpu',
  metric: 'cpu_usage',
  threshold: '80',
  severity: 'critical',
  op: '>',
  window: '5m',
};

describe('recipeStatus', () => {
  it('falls back to "active" for an unknown recipe id', () => {
    expect(recipeStatus('__does_not_exist__')).toBe('active');
  });
});

describe('formSupported', () => {
  it('is true for every recipe with a field layout', () => {
    for (const r of ['threshold', 'rate', 'ratio', 'absence', 'p99_latency', 'forecast', 'gauge_ratio', 'change']) {
      expect(formSupported(r)).toBe(true);
    }
  });
  it('is false for a schema recipe without a form (e.g. slo_burn_rate)', () => {
    expect(formSupported('slo_burn_rate')).toBe(false);
    expect(formSupported('nonsense')).toBe(false);
  });
});

describe('field validators', () => {
  it('name/metric validators reject non-strings via the typeof guard', () => {
    expect(isValidName(null as unknown as string)).toBe(false);
    expect(isValidMetric(123 as unknown as string)).toBe(false);
  });
  it('accept a plain identifier and reject one with a space/bang', () => {
    expect(isValidName('high_cpu')).toBe(true);
    expect(isValidMetric('cpu_usage')).toBe(true);
    expect(isValidName('bad name!')).toBe(false);
  });
});

describe('parseThresholdValue', () => {
  it('takes the leading numeric before any ":severity" suffix', () => {
    expect(parseThresholdValue('80')).toBe(80);
    expect(parseThresholdValue('80:critical')).toBe(80);
    expect(parseThresholdValue(' 5 ')).toBe(5);
  });
  it('returns NaN for empty/whitespace/non-numeric/non-string', () => {
    expect(parseThresholdValue('')).toBeNaN();
    expect(parseThresholdValue('   ')).toBeNaN();
    expect(parseThresholdValue('abc')).toBeNaN();
    expect(parseThresholdValue(42 as unknown as string)).toBeNaN();
  });
});

describe('composeThreshold', () => {
  it('folds the value with the severity dropdown (dropdown wins over a stray :sev)', () => {
    expect(composeThreshold({ threshold: '80:critical', severity: 'warning' })).toBe('80:warning');
    expect(composeThreshold({ threshold: ' 80 : Critical ', severity: 'warning' })).toBe('80:warning');
    // #3457: a suffix the exporter refuses is not cut off to make a readable
    // value — the composed text stays one the exporter refuses.
    expect(composeThreshold({ threshold: '80:foo', severity: 'warning' })).toBe('80:foo:warning');
    expect(composeThreshold({ threshold: '90', severity: 'critical' })).toBe('90:critical');
  });
});

describe('requiredFields', () => {
  it('threshold requires name/metric/threshold/window', () => {
    expect(requiredFields('threshold')).toEqual(['name', 'metric', 'window', 'threshold']);
  });
  it('forecast swaps window for horizon', () => {
    expect(requiredFields('forecast')).toEqual(['name', 'metric', 'horizon', 'threshold']);
  });
  it('ratio additionally requires denominator_metric', () => {
    expect(requiredFields('ratio')).toEqual(['name', 'metric', 'denominator_metric', 'window', 'threshold']);
  });
});

describe('isFieldValid', () => {
  it('threshold accepts a numeric, rejects junk', () => {
    expect(isFieldValid('threshold', '80')).toBe(true);
    expect(isFieldValid('threshold', 'abc')).toBe(false);
  });
  it('quantile must be a decimal in (0,1)', () => {
    expect(isFieldValid('quantile', '0.99')).toBe(true);
    expect(isFieldValid('quantile', '.5')).toBe(true);
    expect(isFieldValid('quantile', '95e-2')).toBe(true);
    expect(isFieldValid('quantile', '1.5')).toBe(false);
    expect(isFieldValid('quantile', '0')).toBe(false);
    // the exporter's decimal charset: Number() accepts these, the exporter does not
    expect(isFieldValid('quantile', '+0.5')).toBe(false);
    expect(isFieldValid('quantile', ' 0.5')).toBe(false);
    expect(isFieldValid('quantile', '0x0.8p0')).toBe(false);
  });
  it('an unknown field is permissive (returns true)', () => {
    expect(isFieldValid('unknown_field', 'anything')).toBe(true);
  });
});

describe('the field model comes from the recipe contract', () => {
  it('absence has no op field; the form fields follow the contract order', () => {
    expect(FIELDS_BY_RECIPE.absence).not.toContain('op');
    expect(FIELDS_BY_RECIPE.ratio).toEqual(
      ['metric', 'denominator_metric', 'op', 'window', 'threshold', 'severity', 'mode', 'for']);
  });
  it('a recipe whose required fields the form cannot render has no layout', () => {
    expect(FIELDS_BY_RECIPE).not.toHaveProperty('slo_burn_rate');
  });
});

describe('opFor', () => {
  it('keeps an op the recipe takes, else falls back to the default', () => {
    expect(opFor('threshold', '==')).toBe('==');
    expect(opFor('rate', '==')).toBe('>');
    expect(opFor('rate', '<')).toBe('<');
  });
  it('a fixed-op recipe only offers its op', () => {
    expect(opOptions('slo_burn_rate')).toEqual(['>']);
    expect(opFor('slo_burn_rate', '<')).toBe('>');
  });
});

describe('formForRecipe (recipe change)', () => {
  const start = initialFormState();
  it('moves a new change form off the default 5m onto a window it takes', () => {
    expect(formForRecipe('change', 'threshold', start).window).toBe('15m');
    expect(formForRecipe('change', 'threshold', { ...start, window: '1h' }).window).toBe('1h');
    expect(formForRecipe('threshold', 'change', { ...start, window: '30m' }).window).toBe('30m');
  });

  it('keeps the instance semantic in effect when the two defaults differ, and writes it out', () => {
    // gauge_ratio without `instances` judges each instance; change's default is the total.
    const stored = { recipe: 'gauge_ratio', name: 'g', metric: 'used', denominator_metric: 'cap', threshold: '0.9:warning' };
    const f = initialFormState(stored);
    expect(f.instances).toBe('per_instance_any');
    const next = formForRecipe('change', 'gauge_ratio', f, stored);
    expect(next.instances).toBe('per_instance_any');
    expect(buildRecipeObject('change', next, stored)).toMatchObject({ recipe: 'change', instances: 'per_instance_any' });
    const back = initialFormState({ recipe: 'change', name: 'c', metric: 'm', window: '1h', threshold: '1:warning' });
    expect(formForRecipe('gauge_ratio', 'change', back).instances).toBe('tenant_total');
  });

  it('opens on the recipe default where the recipe before left nothing chosen', () => {
    expect(formForRecipe('gauge_ratio', 'threshold', start).instances).toBe('per_instance_any');
    expect(formForRecipe('change', 'threshold', start).instances).toBe('tenant_total');
  });

  it('returns to the stored semantic on the way back to the stored recipe', () => {
    const stored = { recipe: 'gauge_ratio', name: 'g', metric: 'used', denominator_metric: 'cap', threshold: '0.9', instances: 'tenant_total' };
    const away = formForRecipe('rate', 'gauge_ratio', initialFormState(stored), stored);
    expect(formForRecipe('gauge_ratio', 'rate', away, stored).instances).toBe('tenant_total');
  });

  it('a choice survives a detour through recipes that do not take it', () => {
    const walk = (stored: any, path: string[], edit = (f: any) => f) => {
      let f = edit(initialFormState(stored)); let at = stored.recipe;
      for (const next of path) { f = formForRecipe(next, at, f, stored); at = next; }
      return f;
    };
    const ratio = { recipe: 'gauge_ratio', name: 'g', metric: 'u', denominator_metric: 'c', threshold: '0.9' };
    expect(walk(ratio, ['rate', 'change']).instances).toBe('per_instance_any');
    expect(walk(ratio, ['rate', 'threshold', 'change']).instances).toBe('per_instance_any');
    const change = { recipe: 'change', name: 'c', metric: 'm', window: '1h', threshold: '1' };
    expect(walk(change, ['rate', 'change'], (f) => withField(f, 'instances', 'per_instance_any')).instances).toBe('per_instance_any');
    // picked by hand over the stored one
    expect(walk({ ...ratio, instances: 'tenant_total' }, ['threshold', 'gauge_ratio'],
      (f) => withField(f, 'instances', 'per_instance_any')).instances).toBe('per_instance_any');
    const threshold = { recipe: 'threshold', name: 't', metric: 'm', window: '5m', threshold: '3', op: '==' };
    expect({ ...walk(threshold, ['change', 'rate', 'threshold']), kept: undefined }).toEqual(initialFormState(threshold));
    expect(walk(threshold, ['change'])).toMatchObject({ window: '15m', op: '>' });
  });

  it('a value set by hand after the detour is not replaced by the one put aside', () => {
    const threshold = { recipe: 'threshold', name: 't', metric: 'm', window: '5m', threshold: '3' };
    const onChange = withField(formForRecipe('change', 'threshold', initialFormState(threshold), threshold), 'window', '1h');
    expect(formForRecipe('threshold', 'change', onChange, threshold).window).toBe('1h');
  });
});

describe('reduce, instances, measure and min_base', () => {
  const change = { name: 'c', metric: 'm', window: '1h', threshold: '-0.3', severity: 'warning', op: '<', for: '1m' };
  it('are shown where the recipe takes them, min_base with percent only', () => {
    expect(recipeFields('threshold', initialFormState())).toContain('reduce');
    expect(recipeFields('rate', initialFormState())).not.toContain('reduce');
    expect(recipeFields('gauge_ratio', initialFormState())).toContain('instances');
    expect(recipeFields('change', { measure: 'delta' })).not.toContain('min_base');
    expect(recipeFields('change', { measure: 'percent' })).toContain('min_base');
  });
  it('a min_base typed under percent is not written once measure is delta', () => {
    const f = { ...initialFormState(), ...change, instances: 'tenant_total', min_base: '100' };
    expect(buildRecipeObject('change', { ...f, measure: 'percent' }).min_base).toBe('100');
    const delta = buildRecipeObject('change', { ...f, measure: 'delta' });
    expect(delta).not.toHaveProperty('min_base');
    expect(delta.measure).toBe('delta');
    const stored = { recipe: 'change', ...change, threshold: '-0.3:warning', measure: 'percent', min_base: '100' };
    expect(buildRecipeObject('change', { ...initialFormState(stored), measure: 'delta' }, stored)).not.toHaveProperty('min_base');
  });
  it('gates a min_base the exporter refuses and a value outside its enum', () => {
    const f = { ...initialFormState(), ...change, measure: 'percent', instances: 'tenant_total' };
    expect(allRequiredValid('change', { ...f, min_base: '100' })).toBe(true);
    for (const bad of ['0', '-1', '1e3', '0100']) expect(allRequiredValid('change', { ...f, min_base: bad })).toBe(false);
    expect(allRequiredValid('change', { ...f, measure: 'rate' })).toBe(false);
    expect(allRequiredValid('threshold', { ...validThreshold, reduce: 'median' })).toBe(false);
  });
  it('an untouched edit of a declaration without them writes none of them', () => {
    for (const stored of [
      { recipe: 'threshold', name: 't', metric: 'm', window: '5m', threshold: '1:warning' },
      { recipe: 'gauge_ratio', name: 'g', metric: 'u', denominator_metric: 'c', threshold: '0.9:warning' },
      { recipe: 'change', name: 'c', metric: 'm', window: '1h', threshold: '-2:warning', op: '<' },
    ]) expect(buildRecipeObject(stored.recipe, initialFormState(stored), stored)).toEqual(stored);
  });
});

describe('the form covers the recipe contract', () => {
  // What the form deliberately leaves to the YAML. A field the contract gains
  // goes into the form or here: left out of both, the user is not told it exists.
  const YAML_ONLY = ['objective', 'slo_period', 'min_events', 'selectors', 'selectors_re', 'group_by'];
  const filled: any = {
    ...initialFormState(), name: 'n', metric: 'm', denominator_metric: 'd', threshold: '0.5', window: '1h', for: '1m',
  };
  const formRecipes = ENUMS.recipe.filter(formSupported);

  it('every contract field is in the form or listed as YAML-only', () => {
    const inForm = new Set(Object.values(FIELDS_BY_RECIPE).flat().filter((f) => f !== 'severity'));
    expect([...inForm, 'recipe', 'name', ...YAML_ONLY].sort()).toEqual([...ENUMS.fields].sort());
  });

  it('every form recipe has a summary once it is complete', () => {
    for (const recipe of formRecipes) {
      const f = { ...filled, instances: (ENUMS.recipeSpecs as any)[recipe].instancesDefault };
      expect(recipeSummary(recipe, f), recipe).toBeTruthy();
    }
  });

  it('every reduce, instances and measure value has its own words, in both languages', async () => {
    for (const lang of ['en', 'zh']) {
      // The engine binds window.__t when it loads, so each language loads its own.
      vi.stubGlobal('__t', (zh: string, en: string) => (lang === 'zh' ? zh : en));
      vi.resetModules();
      const { recipeSummary: summary } = await import('../src/interactive/tools/recipe-builder/engine.js');
      for (const [recipe, field] of [['threshold', 'reduce'], ['change', 'instances'], ['change', 'measure']]) {
        const values: string[] = (ENUMS as any)[field];
        const said = values.map((v) => summary(recipe, { ...filled, instances: 'tenant_total', [field]: v }) || '');
        expect(new Set(said).size, `${field}: ${said}`).toBe(values.length);
        for (const text of said) {
          expect(text).not.toMatch(/undefined|^$/);
          expect(/[\u4e00-\u9fff]/.test(text), `${lang}: ${text}`).toBe(lang === 'zh');
        }
      }
    }
    vi.unstubAllGlobals();
    vi.resetModules();
  });
});

describe('a typed-in value that is refused says why', () => {
  const change = { recipe: 'change', name: 'c', metric: 'm', window: '1h', threshold: '-0.3', measure: 'percent' };
  it('min_base, quantile and window', () => {
    const f: any = initialFormState(change);
    for (const bad of ['1.50', '0100', '1e3']) expect(recipeRuleError('change', { ...f, min_base: bad })).toMatch(/smallest earlier value/);
    expect(recipeRuleError('change', { ...f, min_base: '1.5' })).toBeNull();
    expect(recipeRuleError('change', { ...f, measure: 'delta', min_base: '1.50' })).toBeNull(); // not shown, not written
    expect(recipeRuleError('p99_latency', { ...f, quantile: '99' })).toMatch(/quantile/);
    expect(recipeRuleError('rate', { ...f, window: '0s' })).toMatch(/window/);
  });
  it('a stored unquoted min_base is taken and written back as text', () => {
    const stored = { ...change, min_base: 100 };
    const f = initialFormState(stored);
    expect(allRequiredValid('change', f, stored)).toBe(true);
    expect(buildRecipeObject('change', f, stored).min_base).toBe('100');
  });
});

describe('the summary of a record that keeps a group_by', () => {
  it('says the total is per label value', () => {
    const stored = { recipe: 'change', name: 'c', metric: 'm', window: '1h', threshold: '1', group_by: ['persistentvolumeclaim'] };
    expect(recipeSummary('change', initialFormState(stored), stored)).toContain('(total per persistentvolumeclaim)');
  });
});

describe('recipeRuleError (change percent threshold)', () => {
  const f = { metric: 'ready', window: '30m', op: '<', measure: 'percent' };
  it('refuses a threshold no gauge can cross, as the exporter does', () => {
    expect(recipeRuleError('change', { ...f, threshold: '-1.5' })).not.toBeNull();
    expect(recipeRuleError('change', { ...f, threshold: '-1' })).not.toBeNull();
    expect(recipeRuleError('change', { ...f, op: '>=', threshold: '-1' })).not.toBeNull();
    expect(recipeRuleError('change', { ...f, op: '>', threshold: '-1.5' })).not.toBeNull();
  });
  it('takes a fraction above -1 and -1 with <= (fell to 0)', () => {
    expect(recipeRuleError('change', { ...f, threshold: '-0.3' })).toBeNull();
    expect(recipeRuleError('change', { ...f, op: '<=', threshold: '-1' })).toBeNull();
  });
  it('leaves a delta alone, whatever its size', () => {
    expect(recipeRuleError('change', { ...f, measure: 'delta', threshold: '-50' })).toBeNull();
  });
});

describe('windowError (change)', () => {
  it('offers the contract windows for change and any duration elsewhere', () => {
    expect(windowOptions('change')).toEqual(['15m', '30m', '1h', '6h', '24h']);
    expect(windowOptions('threshold')).toBeNull();
  });
  it('refuses a window outside the enum and a for not shorter than the window', () => {
    expect(windowError('change', { window: '5m' })).toMatch(/15m, 30m, 1h, 6h, 24h/);
    expect(windowError('change', { window: '1h', for: '1h' })).toMatch(/1h/);
    expect(windowError('change', { window: '15m', for: '30m' })).not.toBeNull();
    expect(windowError('change', { window: '1h', for: '30m' })).toBeNull();
    expect(windowError('change', { window: '15m' })).toBeNull(); // the default for (1m) is shorter
    expect(windowError('threshold', { window: '5m', for: '1h' })).toBeNull();
  });
  it('keeps the summary back until the window is one the exporter takes', () => {
    const f = { name: 'c', metric: 'replicas', threshold: '-2', severity: 'critical', op: '<', window: '5m' };
    expect(allRequiredValid('change', f)).toBe(false);
    expect(allRequiredValid('change', { ...f, window: '1h' })).toBe(true);
    expect(allRequiredValid('change', { ...f, window: '1h', for: '1h' })).toBe(false);
  });
});

describe('recipeRuleError (gauge_ratio)', () => {
  it('refuses a gauge_ratio threshold at or below 0, the exporter takes a fraction above 0', () => {
    expect(recipeRuleError('gauge_ratio', { threshold: '0' })).not.toBeNull();
    expect(recipeRuleError('gauge_ratio', { threshold: '-0.5:warning' })).not.toBeNull();
    expect(recipeRuleError('gauge_ratio', { threshold: '0.9:critical' })).toBeNull();
    expect(recipeRuleError('gauge_ratio', { threshold: '1.5' })).toBeNull();
    expect(recipeRuleError('threshold', { threshold: '0' })).toBeNull();
  });
});

describe('recipeRuleError (gauge_ratio metric suffixes)', () => {
  const base = { threshold: '0.9' };
  it('refuses a counter or histogram name on either side, as the exporter does', () => {
    expect(recipeRuleError('gauge_ratio', { ...base, metric: 'http_requests_total', denominator_metric: 'pool_capacity' }))
      .toMatch(/_total.*ratio/);
    expect(recipeRuleError('gauge_ratio', { ...base, metric: 'used', denominator_metric: 'lat_bucket' })).toMatch(/_bucket/);
    expect(recipeRuleError('gauge_ratio', { ...base, metric: 'start_created', denominator_metric: 'cap' })).toMatch(/_created/);
    expect(recipeRuleError('gauge_ratio', { ...base, metric: 'used', denominator_metric: 'cap' })).toBeNull();
  });
  it('refuses a counter on change too, which reads the same contract list', () => {
    expect(recipeRuleError('change', { metric: 'restarts_total', window: '1h', threshold: '3' })).toMatch(/_total.*rate/);
  });
  it('reads only the fields the recipe takes: a denominator kept from ratio does not block change', () => {
    const f = { metric: 'queue_depth', denominator_metric: 'http_requests_total', window: '1h', threshold: '3' };
    expect(recipeRuleError('change', f)).toBeNull();
    expect(recipeRuleError('gauge_ratio', { ...f, threshold: '0.9' })).toMatch(/denominator_metric/);
  });
  it('leaves the other recipes alone', () => {
    expect(recipeRuleError('ratio', { ...base, metric: 'err_total', denominator_metric: 'req_total' })).toBeNull();
  });
  it('blocks readiness, so no summary or YAML is offered', () => {
    const f = { ...initialFormState(), name: 'gr', metric: 'http_requests_total', denominator_metric: 'pool_capacity', threshold: '0.9' };
    expect(allRequiredValid('gauge_ratio', f)).toBe(false);
    expect(allRequiredValid('gauge_ratio', { ...f, metric: 'pool_active' })).toBe(true);
  });
});

describe('recipeRuleError (forecast)', () => {
  const base = { capacity_metric: 'cap' };
  it('names the band for a floor at or above it, nothing inside', () => {
    expect(recipeRuleError('forecast', { ...base, threshold: '0.5' })).toMatch(/0\.5/);
    expect(recipeRuleError('forecast', { ...base, threshold: '0' })).not.toBeNull();
    expect(recipeRuleError('forecast', { ...base, threshold: '0.2' })).toBeNull();
    expect(recipeRuleError('forecast', { threshold: '9' })).toBeNull(); // raw mode
    expect(recipeRuleError('rate', { ...base, threshold: '9' })).toBeNull();
  });
});

describe('opOptions', () => {
  // `==` is threshold-only (#810); the exporter refuses it on every other recipe.
  it('offers == only on the eq recipes', () => {
    expect(opOptions('threshold')).toContain('==');
    for (const r of ['rate', 'ratio', 'p99_latency', 'forecast']) {
      expect(opOptions(r)).not.toContain('==');
      expect(opOptions(r)).toContain('>');
    }
  });
  it('a form carrying == on a non-eq recipe is never ready', () => {
    const rate = { name: 'r', metric: 'reqs', threshold: '1', op: '==', window: '5m' };
    expect(allRequiredValid('rate', rate)).toBe(false);
    expect(allRequiredValid('threshold', { ...validThreshold, op: '==' })).toBe(true);
  });
});

describe('allRequiredValid', () => {
  it('is true for a fully-valid threshold recipe', () => {
    expect(allRequiredValid('threshold', validThreshold)).toBe(true);
  });
  it('is false when a required field is missing', () => {
    expect(allRequiredValid('threshold', { name: 'high_cpu', metric: 'cpu_usage' })).toBe(false);
  });
  it('is false for a YAML-only (form-unsupported) recipe', () => {
    expect(allRequiredValid('slo_burn_rate', validThreshold)).toBe(false);
  });
  it('forecast with a capacity_metric requires a floor below the current band (0.5)', () => {
    const base = { name: 'cap', metric: 'used', capacity_metric: 'total', horizon: '4h', op: '>' };
    expect(allRequiredValid('forecast', { ...base, threshold: '0.4' })).toBe(true);
    expect(allRequiredValid('forecast', { ...base, threshold: '0.5' })).toBe(false);
    expect(allRequiredValid('forecast', { ...base, threshold: '0.9' })).toBe(false);
    expect(allRequiredValid('forecast', { ...base, threshold: '5' })).toBe(false);
  });
});

describe('recipeSummary', () => {
  it('is null until the recipe is valid', () => {
    expect(recipeSummary('threshold', { name: 'x' })).toBeNull();
  });
  it('renders a plain-English summary for a valid threshold recipe', () => {
    expect(recipeSummary('threshold', validThreshold)).toBe(
      'fires critical when the current value of cpu_usage > 80',
    );
    expect(recipeSummary('threshold', { ...validThreshold, reduce: 'avg' })).toBe(
      'fires critical when the avg of cpu_usage over 5m > 80',
    );
  });
  it('renders the correct summary for every non-threshold branch (CodeRabbit PR #1160)', () => {
    // guards against a copy/paste slip in any of the switch templates
    expect(
      recipeSummary('rate', { name: 'r', metric: 'reqs', threshold: '100', severity: 'warning', op: '>', window: '5m' }),
    ).toBe('fires warning when the per-second rate of reqs > 100 over 5m');
    expect(
      recipeSummary('ratio', { name: 'ra', metric: 'err', denominator_metric: 'total', threshold: '0.1', severity: 'critical', op: '>', window: '10m' }),
    ).toBe('fires critical when err / total > 0.1 over 10m');
    expect(
      recipeSummary('gauge_ratio', { name: 'gr', metric: 'used', denominator_metric: 'cap', threshold: '0.9', severity: 'critical', op: '>' }),
    ).toBe('fires critical when used / cap (any instance) > 0.9');
    expect(
      recipeSummary('change', { name: 'c', metric: 'replicas', threshold: '-2', severity: 'critical', op: '<', window: '1h' }),
    ).toBe('fires critical when replicas (tenant total) changed by < -2 since 1h ago');
    expect(
      recipeSummary('change', { name: 'c', metric: 'replicas', threshold: '-0.3', severity: 'warning', op: '<', window: '30m', measure: 'percent', instances: 'per_instance_any', min_base: '100' }),
    ).toBe('fires warning when replicas (any instance) changed by < -0.3 of its value 30m ago (-0.3 = dropped 30%); not judged where the value 30m ago is below 100');
    expect(
      recipeSummary('absence', { name: 'ab', metric: 'heartbeat', threshold: '1', severity: 'warning', window: '15m' }),
    ).toBe('fires warning when heartbeat has no data for 15m');
    expect(
      recipeSummary('p99_latency', { name: 'p', metric: 'latency', threshold: '0.5', severity: 'critical', op: '>', window: '5m', quantile: '0.99' }),
    ).toBe('fires critical when the p0.99 latency of latency > 0.5s over 5m');
    expect(
      recipeSummary('forecast', { name: 'f', metric: 'disk', threshold: '0.9', severity: 'warning', op: '>', horizon: '4h' }),
    ).toBe('fires warning when disk is predicted to > 0.9 within 4h');
    expect(
      recipeSummary('forecast', { name: 'fc', metric: 'used', capacity_metric: 'total', threshold: '0.3', severity: 'critical', op: '>', horizon: '4h' }),
    ).toBe('fires critical when used / total is predicted to > 0.3 within 4h');
  });
});

describe('buildRecipeObject', () => {
  it('emits the RecipeObject with severity folded into threshold and only in-layout fields', () => {
    expect(buildRecipeObject('threshold', validThreshold)).toEqual({
      recipe: 'threshold',
      name: 'high_cpu',
      metric: 'cpu_usage',
      threshold: '80:critical',
      op: '>',
      window: '5m',
    });
  });
  it('drops fields not in the recipe layout (e.g. quantile on a threshold recipe)', () => {
    const obj = buildRecipeObject('threshold', { ...validThreshold, quantile: '0.99' });
    expect(obj).not.toHaveProperty('quantile');
  });
});

// #3920: the tenant-manager replaces the stored recipe with what the form
// hands back, so a member missing from it is deleted from the tenant's file.
describe('buildRecipeObject on an edit keeps what the form does not own (#3920)', () => {
  const stored = {
    recipe: 'threshold',
    name: 'pvc_usage',
    selectors: { namespace: 'ns-one' },
    metric: 'volume_used_ratio',
    selectors_re: { persistentvolumeclaim: 'data-.*' },
    group_by: ['persistentvolumeclaim'],
    threshold: '80:critical',
    window: '10m',
  };
  // what the form holds when it opens on `stored` and nothing is touched
  const untouched = () => initialFormState(stored);

  it('an untouched edit hands back the stored recipe: same members, same values, same order', () => {
    const out = buildRecipeObject('threshold', untouched(), stored);
    expect(out).toEqual(stored);
    expect(Object.keys(out)).toEqual(Object.keys(stored));
    expect(out.selectors).toEqual({ namespace: 'ns-one' });
    expect(out.selectors_re).toEqual({ persistentvolumeclaim: 'data-.*' });
    expect(out.group_by).toEqual(['persistentvolumeclaim']);
  });

  it('control: without the stored recipe (a new alert) only form fields are emitted', () => {
    const out = buildRecipeObject('threshold', untouched());
    expect(out).not.toHaveProperty('selectors');
    expect(out).not.toHaveProperty('selectors_re');
    expect(out).not.toHaveProperty('group_by');
    // and the defaults a new alert shows are written, as before
    expect(out).toMatchObject({ op: '>', mode: 'page', for: '1m' });
  });

  it('a field the form owns takes the form value, in the stored position', () => {
    const f = { ...untouched(), name: 'pvc_usage_v2', threshold: '90', severity: 'warning', window: '15m' };
    const out = buildRecipeObject('threshold', f, stored);
    expect(out).toEqual({ ...stored, name: 'pvc_usage_v2', threshold: '90:warning', window: '15m' });
    expect(Object.keys(out)).toEqual(Object.keys(stored));
  });

  it('a form field the user cleared is not restored from the stored recipe', () => {
    const fc = {
      recipe: 'forecast', name: 'disk_full', metric: 'used_bytes', capacity_metric: 'total_bytes',
      horizon: '4h', threshold: '0.3:warning', selectors: { namespace: 'ns-one' },
    };
    const out = buildRecipeObject('forecast', { ...initialFormState(fc), capacity_metric: '' }, fc);
    expect(out).not.toHaveProperty('capacity_metric');
    expect(out.selectors).toEqual({ namespace: 'ns-one' });
  });

  it('a stored form field its recipe does not take is the form\'s to drop, not carried back', () => {
    // `quantile` is a form field; threshold does not take it.
    const out = buildRecipeObject('threshold', initialFormState({ ...stored, quantile: '0.5' }), { ...stored, quantile: '0.5' });
    expect(out).not.toHaveProperty('quantile');
  });

  it('the copies share nothing mutable with the stored recipe', () => {
    const out = buildRecipeObject('threshold', untouched(), stored);
    expect(out.selectors).not.toBe(stored.selectors);
    expect(out.group_by).not.toBe(stored.group_by);
    out.selectors.namespace = 'changed';
    out.group_by.push('x');
    expect(stored.selectors).toEqual({ namespace: 'ns-one' });
    expect(stored.group_by).toEqual(['persistentvolumeclaim']);
  });

  it('a default the stored recipe left to the exporter is not written back; a stored one stays', () => {
    const out = buildRecipeObject('threshold', untouched(), stored);
    for (const k of ['op', 'mode', 'for', 'quantile']) expect(out).not.toHaveProperty(k);
    // stored explicitly, even at the default value: kept
    const explicit = { ...stored, op: '>', for: '1m' };
    expect(buildRecipeObject('threshold', initialFormState(explicit), explicit)).toEqual(explicit);
    // changed away from the default: written, after the stored members
    const changed = buildRecipeObject('threshold', { ...untouched(), op: '>=', mode: 'silent' }, stored);
    expect(changed).toEqual({ ...stored, op: '>=', mode: 'silent' });
    expect(Object.keys(changed)).toEqual([...Object.keys(stored), 'op', 'mode']);
  });

  it('quantile left to the exporter default is not written back on a recipe that takes it', () => {
    // threshold does not take quantile, so the check above says nothing about it.
    const p99 = { recipe: 'p99_latency', name: 'api_p99', metric: 'request_seconds_bucket', threshold: '0.5:warning', window: '5m' };
    const out = buildRecipeObject('p99_latency', initialFormState(p99), p99);
    expect(out).toEqual(p99);
    const moved = buildRecipeObject('p99_latency', { ...initialFormState(p99), quantile: '0.95' }, p99);
    expect(moved.quantile).toBe('0.95');
    // control: a new p99_latency alert writes the default, as before
    expect(buildRecipeObject('p99_latency', initialFormState(p99)).quantile).toBe('0.99');
  });

  describe('when the recipe kind changes', () => {
    it('keeps what the new kind takes and drops what it does not (group_by on absence)', () => {
      const out = buildRecipeObject('absence', untouched(), stored);
      expect(out.recipe).toBe('absence');
      expect(out.selectors).toEqual(stored.selectors);
      expect(out.selectors_re).toEqual(stored.selectors_re);
      expect(out).not.toHaveProperty('group_by'); // the exporter refuses group_by on absence
    });

    it('keeps group_by for a kind that takes it', () => {
      const out = buildRecipeObject('rate', untouched(), stored);
      expect(out.group_by).toEqual(['persistentvolumeclaim']);
    });

    it('does not put slo_burn_rate members on another kind', () => {
      const slo = {
        recipe: 'slo_burn_rate', name: 'api_slo', metric: 'errors_total', denominator_metric: 'requests_total',
        objective: '99.9', slo_period: '28d', min_events: 20, selectors: { job: 'api' },
      };
      const f = { ...initialFormState(slo), threshold: '0.05', window: '5m' };
      const out = buildRecipeObject('ratio', f, slo);
      for (const k of ['objective', 'slo_period', 'min_events']) expect(out).not.toHaveProperty(k);
      expect(out.selectors).toEqual({ job: 'api' });
      expect(out.denominator_metric).toBe('requests_total');
    });

    it('a member the recipe contract does not list stays (not this form\'s to judge)', () => {
      const withNote = { ...stored, x_owner_note: 'team-one' };
      const out = buildRecipeObject('absence', initialFormState(withNote), withNote);
      expect(out.x_owner_note).toBe('team-one');
    });
  });

  it('nested values are copied all the way down, not one level', () => {
    const nested = { ...stored, x_meta: { owners: ['team-one'], links: { runbook: 'r1' } } };
    const out = buildRecipeObject('threshold', initialFormState(nested), nested);
    expect(out.x_meta).toEqual(nested.x_meta);
    out.x_meta.owners.push('x');
    out.x_meta.links.runbook = 'changed';
    expect(nested.x_meta).toEqual({ owners: ['team-one'], links: { runbook: 'r1' } });
  });

  it('same kind: a stored member the kind does not take is still handed back as stored', () => {
    // absence takes no group_by, and the exporter refuses it. The form did not
    // put it there and cannot show it; dropping it on an unrelated edit would
    // be the silent deletion this fixes. The save is refused with the reason.
    const odd = { recipe: 'absence', name: 'heartbeat', metric: 'up', window: '10m', threshold: '1:critical',
      group_by: ['instance'], objective: '99.9' };
    const out = buildRecipeObject('absence', initialFormState(odd), odd);
    expect(out.group_by).toEqual(['instance']);
    expect(out.objective).toBe('99.9');
  });

  it('the owned set is exactly the form state plus the recipe select', () => {
    // A field added to the form state but not to FORM_OWNED_KEYS would be
    // carried back from the stored recipe after the user cleared it.
    expect([...FORM_OWNED_KEYS].sort()).toEqual(['recipe', ...Object.keys(initialFormState(null))].sort());
  });
});

describe('yamlSnippet', () => {
  it('emits the full _custom_alerts block for the tenant (golden)', () => {
    const obj = buildRecipeObject('threshold', validThreshold);
    expect(yamlSnippet('acme', obj)).toBe(
      [
        '# add under your conf.d tenant file',
        'tenants:',
        '  acme:',
        '    _custom_alerts:',
        '      - recipe: threshold',
        '        name: high_cpu',
        '        metric: cpu_usage',
        '        threshold: "80:critical"',
        '        op: ">"',
        '        window: 5m',
      ].join('\n'),
    );
  });
  it('falls back to a placeholder tenant id when none is given', () => {
    expect(yamlSnippet('', buildRecipeObject('threshold', validThreshold))).toContain('  YOUR_TENANT_ID:');
  });
});
