import { describe, it, expect, vi } from 'vitest';
import { render, screen, fireEvent, waitFor } from '@testing-library/react';
import RecipeBuilder from '../src/interactive/tools/recipe-builder.jsx';

/** A mock S6a fetcher: returns names that start with the query prefix. */
function mockFetch(catalog: string[]) {
  return vi.fn((_tenant: string, q: string) =>
    Promise.resolve(catalog.filter((m) => m.startsWith(q || ''))));
}

function fill(testid: string, value: string) {
  fireEvent.change(screen.getByTestId(testid), { target: { value } });
}

describe('RecipeBuilder', () => {
  it('renders recipe + name fields', () => {
    render(<RecipeBuilder tenantId="db-a" fetchMetrics={mockFetch([])} />);
    expect(screen.getByTestId('recipe-builder')).toBeInTheDocument();
    expect(screen.getByTestId('field-recipe')).toBeInTheDocument();
    expect(screen.getByTestId('field-name')).toBeInTheDocument();
  });

  it('switching to change moves the window onto one change takes, not the 5m default', () => {
    render(<RecipeBuilder tenantId="db-a" fetchMetrics={mockFetch([])} />);
    fireEvent.change(screen.getByTestId('field-recipe'), { target: { value: 'change' } });
    expect((screen.getByTestId('field-window') as HTMLSelectElement).value).toBe('15m');
  });

  it('conditional fields: ratio shows denominator_metric; forecast shows horizon not window', () => {
    const { rerender } = render(<RecipeBuilder tenantId="db-a" fetchMetrics={mockFetch([])} />);
    // default threshold: window present, no denominator/horizon
    expect(screen.getByTestId('field-window')).toBeInTheDocument();
    expect(screen.queryByTestId('field-denominator_metric')).toBeNull();

    fireEvent.change(screen.getByTestId('field-recipe'), { target: { value: 'ratio' } });
    expect(screen.getByTestId('field-denominator_metric')).toBeInTheDocument();

    fireEvent.change(screen.getByTestId('field-recipe'), { target: { value: 'forecast' } });
    expect(screen.getByTestId('field-horizon')).toBeInTheDocument();
    expect(screen.queryByTestId('field-window')).toBeNull();
    expect(screen.getByTestId('field-capacity_metric')).toBeInTheDocument();
    rerender(<RecipeBuilder tenantId="db-a" fetchMetrics={mockFetch([])} />);
  });

  it('summary is a state machine: placeholder until required filled, then dynamic', () => {
    render(<RecipeBuilder tenantId="db-a" fetchMetrics={mockFetch(['queue_depth'])} />);
    expect(screen.getByTestId('summary').textContent).toMatch(/Waiting for required/i);

    fill('field-name', 'queue_high');
    fill('field-metric', 'queue_depth');
    fill('field-window', '5m');
    fill('field-threshold', '100:warning');

    expect(screen.getByTestId('summary').textContent).toMatch(/fires warning when the current value of queue_depth > 100/);
  });

  it('ghost soft-warn: a metric absent from discovery warns on blur (decoupled validation)', async () => {
    render(<RecipeBuilder tenantId="db-a" fetchMetrics={mockFetch(['real_metric'])} />);
    const input = screen.getByTestId('field-metric');
    fireEvent.change(input, { target: { value: 'ghost_metric' } });
    fireEvent.blur(input, { target: { value: 'ghost_metric' } });
    await waitFor(() =>
      expect(screen.getByTestId('field-metric-ghost')).toBeInTheDocument());
  });

  it('no ghost-warn when the metric exists in discovery', async () => {
    render(<RecipeBuilder tenantId="db-a" fetchMetrics={mockFetch(['real_metric'])} />);
    const input = screen.getByTestId('field-metric');
    fireEvent.change(input, { target: { value: 'real_metric' } });
    fireEvent.blur(input, { target: { value: 'real_metric' } });
    // the check ran (blur shows "Validating..." until it answers); no ghost-warn
    expect(screen.getByText('Validating...')).toBeInTheDocument();
    await waitFor(() => expect(screen.queryByText('Validating...')).toBeNull());
    expect(screen.queryByTestId('field-metric-ghost')).toBeNull();
  });

  it('discovery unavailable: a rejected fetch degrades to a non-blocking note (no ghost)', async () => {
    const failing = vi.fn(() => Promise.reject(new Error('discovery HTTP 503')));
    render(<RecipeBuilder tenantId="db-a" fetchMetrics={failing} />);
    const input = screen.getByTestId('field-metric');
    fireEvent.change(input, { target: { value: 'anything' } });
    fireEvent.blur(input, { target: { value: 'anything' } });
    // it must NOT raise a hard ghost-warn when discovery itself is down
    await screen.findByText('Discovery unavailable — manual entry is fine');
    expect(screen.queryByTestId('field-metric-ghost')).toBeNull();
    // and authoring is not blocked: filling the rest still yields YAML
    fill('field-name', 'q'); fill('field-window', '5m'); fill('field-threshold', '1:warning');
    expect(screen.getByTestId('yaml-output').textContent).toContain('metric: anything');
  });

  it('GitOps persona (no onSubmit): emits a YAML snippet with the full wrapper', () => {
    render(<RecipeBuilder tenantId="db-a" fetchMetrics={mockFetch(['queue_depth'])} />);
    fill('field-name', 'queue_high');
    fill('field-metric', 'queue_depth');
    fill('field-window', '5m');
    fill('field-threshold', '100:warning');
    const yaml = screen.getByTestId('yaml-output').textContent || '';
    expect(yaml).toContain('tenants:');
    expect(yaml).toContain('db-a:');
    expect(yaml).toContain('_custom_alerts:');
    expect(yaml).toContain('- recipe: threshold');
    expect(yaml).toContain('name: queue_high');
  });

  it('#1017: number-looking values (quantile) are QUOTED in the YAML snippet; unit-suffixed stay bare', () => {
    // A bare `quantile: 0.99` pasted into conf.d is read as a NUMBER — the Go
    // and Python readers can then disagree on its text (recipe_id parity) and
    // the conf.d schema (quantile type: string) rejects it in CI. The snippet
    // must emit it quoted; dotless exponents like 95e-2 are the nastiest case
    // (PyYAML 1.1 reads them as a string, yaml.v3 as a float).
    render(<RecipeBuilder tenantId="db-a" fetchMetrics={mockFetch(['lat'])} />);
    fireEvent.change(screen.getByTestId('field-recipe'), { target: { value: 'p99_latency' } });
    fill('field-name', 'lat_p99');
    fill('field-metric', 'lat');
    fill('field-window', '5m');
    fill('field-threshold', '2');
    let yaml = screen.getByTestId('yaml-output').textContent || '';
    expect(yaml).toContain('quantile: "0.99"'); // default quantile, quoted
    expect(yaml).toContain('window: 5m');       // unit suffix → not number-like → bare
    expect(yaml).toContain('threshold: "2:warning"');
    fill('field-quantile', '95e-2');            // form validator accepts (Number() = 0.95)
    yaml = screen.getByTestId('yaml-output').textContent || '';
    expect(yaml).toContain('quantile: "95e-2"');
  });

  it('tenant-manager persona (onSubmit): hands off the recipe object, no YAML', () => {
    const onSubmit = vi.fn();
    render(<RecipeBuilder tenantId="db-a" fetchMetrics={mockFetch(['queue_depth'])} onSubmit={onSubmit} />);
    expect(screen.queryByTestId('yaml-output')).toBeNull();

    fill('field-name', 'queue_high');
    fill('field-metric', 'queue_depth');
    fill('field-window', '5m');
    fill('field-threshold', '100:warning');
    fireEvent.click(screen.getByTestId('submit'));

    expect(onSubmit).toHaveBeenCalledTimes(1);
    expect(onSubmit.mock.calls[0][0]).toMatchObject({
      recipe: 'threshold', name: 'queue_high', metric: 'queue_depth',
      window: '5m', threshold: '100:warning',
    });
  });

  // #3826: a stored alert carries its severity inside `threshold`
  // ('70:critical') and has no `severity` member. The form used to open with
  // the dropdown on the default and write an untouched critical alert back as
  // a warning one.
  const stored = (threshold: string) => ({
    recipe: 'threshold', name: 'queue_high', metric: 'queue_depth', window: '5m', op: '>', threshold,
  });

  it.each([
    ['70:critical', '70', 'critical', '70:critical'],
    ['70:warning', '70', 'warning', '70:warning'],
    ['70', '70', 'warning', '70:warning'],
    [' 70 : CRITICAL ', '70', 'critical', '70:critical'],
    // split at the LAST ':', as the exporter does
    ['disable:critical', 'disable', 'critical', 'disable:critical'],
  ])('#3826: editing %j and saving without touching a field writes the same alert back', (threshold, field, severity, emitted) => {
    const onSubmit = vi.fn();
    render(<RecipeBuilder tenantId="db-a" fetchMetrics={mockFetch([])} onSubmit={onSubmit} initialValue={stored(threshold)} />);
    expect((screen.getByTestId('field-threshold') as HTMLInputElement).value).toBe(field);
    expect((screen.getByTestId('field-severity') as HTMLSelectElement).value).toBe(severity);
    if (field === 'disable') return; // not a number: the form does not submit it
    fireEvent.click(screen.getByTestId('submit'));
    expect(onSubmit).toHaveBeenCalledTimes(1);
    expect(onSubmit.mock.calls[0][0]).toMatchObject({ ...stored(threshold), threshold: emitted });
    expect(onSubmit.mock.calls[0][1]).toBe('queue_high');
  });

  it('#3826: the dropdown still decides after the form has opened on a stored critical alert', () => {
    const onSubmit = vi.fn();
    render(<RecipeBuilder tenantId="db-a" fetchMetrics={mockFetch([])} onSubmit={onSubmit} initialValue={stored('70:critical')} />);
    fill('field-severity', 'warning');
    fireEvent.click(screen.getByTestId('submit'));
    expect(onSubmit.mock.calls[0][0]).toMatchObject({ threshold: '70:warning' });
  });

  it('severity dropdown is honored in the emitted threshold (not a no-op)', () => {
    const onSubmit = vi.fn();
    render(<RecipeBuilder tenantId="db-a" fetchMetrics={mockFetch(['queue_depth'])} onSubmit={onSubmit} />);
    fill('field-name', 'queue_high');
    fill('field-metric', 'queue_depth');
    fill('field-window', '5m');
    fill('field-threshold', '100');
    fireEvent.change(screen.getByTestId('field-severity'), { target: { value: 'critical' } });
    fireEvent.click(screen.getByTestId('submit'));
    expect(onSubmit.mock.calls[0][0].threshold).toBe('100:critical');
  });

  it('optional capacity_metric: a malformed value blocks readiness (not just required fields)', () => {
    const onSubmit = vi.fn();
    render(<RecipeBuilder tenantId="db-a" fetchMetrics={mockFetch(['avail'])} onSubmit={onSubmit} />);
    fireEvent.change(screen.getByTestId('field-recipe'), { target: { value: 'forecast' } });
    fill('field-name', 'disk');
    fill('field-metric', 'avail');
    fill('field-threshold', '50'); // raw mode (no capacity) → any number ok
    expect((screen.getByTestId('submit') as HTMLButtonElement).disabled).toBe(false);
    // now a garbage OPTIONAL capacity_metric must block (it would emit bad YAML)
    fill('field-capacity_metric', 'bad!@#');
    expect((screen.getByTestId('submit') as HTMLButtonElement).disabled).toBe(true);
    expect(screen.getByTestId('field-capacity_metric-badformat')).toBeInTheDocument();
  });

  it('p99_latency quantile: out-of-range / non-numeric blocks readiness', () => {
    const onSubmit = vi.fn();
    render(<RecipeBuilder tenantId="db-a" fetchMetrics={mockFetch(['lat'])} onSubmit={onSubmit} />);
    fireEvent.change(screen.getByTestId('field-recipe'), { target: { value: 'p99_latency' } });
    fill('field-name', 'lat_p99');
    fill('field-metric', 'lat');
    fill('field-window', '5m');
    fill('field-threshold', '2');
    expect((screen.getByTestId('submit') as HTMLButtonElement).disabled).toBe(false); // default quantile 0.99
    fill('field-quantile', '9'); // not in (0,1)
    expect((screen.getByTestId('submit') as HTMLButtonElement).disabled).toBe(true);
    fill('field-quantile', 'abc'); // non-numeric
    expect((screen.getByTestId('submit') as HTMLButtonElement).disabled).toBe(true);
  });

  it('switching recipe drops an op the new recipe does not take (== on threshold → rate)', () => {
    const onSubmit = vi.fn();
    render(<RecipeBuilder tenantId="db-a" fetchMetrics={mockFetch(['reqs'])} onSubmit={onSubmit} />);
    fireEvent.change(screen.getByTestId('field-op'), { target: { value: '==' } });
    fireEvent.change(screen.getByTestId('field-recipe'), { target: { value: 'rate' } });
    fill('field-name', 'r');
    fill('field-metric', 'reqs');
    fill('field-window', '5m');
    fill('field-threshold', '1');
    expect((screen.getByTestId('field-op') as HTMLSelectElement).value).toBe('>');
    expect((screen.getByTestId('submit') as HTMLButtonElement).disabled).toBe(false);
    fireEvent.click(screen.getByTestId('submit'));
    expect(onSubmit.mock.calls[0][0].op).toBe('>');
  });

  it('forecast ratio mode: a floor at or above the band says why it is refused', () => {
    render(<RecipeBuilder tenantId="db-a" fetchMetrics={mockFetch(['avail', 'cap'])} onSubmit={vi.fn()} />);
    fireEvent.change(screen.getByTestId('field-recipe'), { target: { value: 'forecast' } });
    fill('field-name', 'disk_fill');
    fill('field-metric', 'avail');
    fill('field-capacity_metric', 'cap');
    fill('field-threshold', '0.8:warning');
    expect(screen.getByTestId('recipe-rule-error').textContent).toMatch(/\(0, 0\.5\)/);
    fill('field-threshold', '0.15:warning');
    expect(screen.queryByTestId('recipe-rule-error')).toBeNull();
  });

  it('forecast ratio mode: floor outside (0, band) blocks readiness', () => {
    const onSubmit = vi.fn();
    render(<RecipeBuilder tenantId="db-a" fetchMetrics={mockFetch(['avail', 'cap'])} onSubmit={onSubmit} />);
    fireEvent.change(screen.getByTestId('field-recipe'), { target: { value: 'forecast' } });
    fill('field-name', 'disk_fill');
    fill('field-metric', 'avail');
    fill('field-capacity_metric', 'cap');
    fill('field-threshold', '5:warning'); // not below the current-state band → invalid floor
    expect((screen.getByTestId('submit') as HTMLButtonElement).disabled).toBe(true);

    fill('field-threshold', '0.15:warning');
    expect((screen.getByTestId('submit') as HTMLButtonElement).disabled).toBe(false);
  });
});

describe('RecipeBuilder would-fire preview (#657)', () => {
  // threshold recipe ready = name + metric + window + threshold all valid
  function fillThresholdRecipe() {
    fill('field-name', 'queue_high');
    fill('field-metric', 'queue_depth');
    fill('field-window', '5m');
    fill('field-threshold', '100:warning');
  }

  it('firing verdict: renders the firing badge + backend reason verbatim (dumb handoff)', async () => {
    const previewFetch = vi.fn(() => Promise.resolve({
      supported: true, states: [{ state: 'firing', reason: 'value 1500 > threshold 100' }], warnings: [],
    }));
    render(<RecipeBuilder tenantId="db-a" fetchMetrics={mockFetch(['queue_depth'])} previewFetch={previewFetch} />);
    fillThresholdRecipe();
    fill('wouldfire-value', '1500');
    fireEvent.click(screen.getByTestId('wouldfire-run'));
    await waitFor(() => expect(screen.getByTestId('wouldfire-firing')).toBeInTheDocument());
    const txt = screen.getByTestId('wouldfire-firing').textContent || '';
    expect(txt).toMatch(/Would fire/);
    expect(txt).toMatch(/value 1500 > threshold 100/);          // backend reason shown verbatim
    expect(txt).toMatch(/not an environment prediction/i);      // firing-only scope qualifier
    // the recipe object + scenario were handed to the service (never re-derived here)
    expect(previewFetch).toHaveBeenCalledWith(
      'db-a', expect.objectContaining({ recipe: 'threshold', metric: 'queue_depth' }),
      { value: 1500 }, expect.anything());
  });

  it('#3920: on an edit the preview judges the recipe that gets saved, selectors included', async () => {
    const storedRecipe = {
      recipe: 'threshold', name: 'pvc_usage', metric: 'volume_used_ratio', window: '10m', threshold: '80:critical',
      selectors: { namespace: 'ns-one' }, selectors_re: { persistentvolumeclaim: 'data-.*' }, group_by: ['persistentvolumeclaim'],
    };
    const previewFetch = vi.fn(() => Promise.resolve({ supported: false, states: [], warnings: ['regex selectors'] }));
    const onSubmit = vi.fn();
    render(<RecipeBuilder tenantId="tenant-fixture" fetchMetrics={mockFetch([])} previewFetch={previewFetch}
      onSubmit={onSubmit} initialValue={storedRecipe} />);
    fill('wouldfire-value', '90');
    fireEvent.click(screen.getByTestId('wouldfire-run'));
    await waitFor(() => expect(previewFetch).toHaveBeenCalledTimes(1));
    const previewed = previewFetch.mock.calls[0][1];
    expect(previewed).toMatchObject({
      selectors: storedRecipe.selectors, selectors_re: storedRecipe.selectors_re, group_by: storedRecipe.group_by,
    });
    fireEvent.click(screen.getByTestId('submit'));
    expect(onSubmit.mock.calls[0][0]).toEqual(previewed);
  });

  it('inactive verdict: renders the neutral "would not fire"', async () => {
    const previewFetch = vi.fn(() => Promise.resolve({ supported: true, states: [{ state: 'inactive' }], warnings: [] }));
    render(<RecipeBuilder tenantId="db-a" fetchMetrics={mockFetch(['queue_depth'])} previewFetch={previewFetch} />);
    fillThresholdRecipe();
    fill('wouldfire-value', '5');
    fireEvent.click(screen.getByTestId('wouldfire-run'));
    await waitFor(() => expect(screen.getByTestId('wouldfire-inactive')).toBeInTheDocument());
    expect(screen.getByTestId('wouldfire-inactive').textContent).toMatch(/Would not fire/);
  });

  it('unsupported type: surfaces the backend warning verbatim, never blank/fake-OK (§7)', async () => {
    const previewFetch = vi.fn(() => Promise.resolve({
      supported: false, states: [], warnings: ['preview for rate is coming soon'],
    }));
    render(<RecipeBuilder tenantId="db-a" fetchMetrics={mockFetch(['http_requests_total'])} previewFetch={previewFetch} />);
    fireEvent.change(screen.getByTestId('field-recipe'), { target: { value: 'rate' } });
    fill('field-name', 'req_rate');
    fill('field-metric', 'http_requests_total');
    fill('field-window', '5m');
    fill('field-threshold', '100:warning');
    fill('wouldfire-value', '50');
    fireEvent.click(screen.getByTestId('wouldfire-run'));
    await waitFor(() => expect(screen.getByTestId('wouldfire-state-unsupported')).toBeInTheDocument());
    expect(screen.getByTestId('wouldfire-state-unsupported').textContent).toMatch(/coming soon/);
    // must NOT claim a firing/inactive verdict for an unsupported type
    expect(screen.queryByTestId('wouldfire-firing')).toBeNull();
    expect(screen.queryByTestId('wouldfire-inactive')).toBeNull();
  });

  it('a failed request surfaces the error with its HTTP status (visible, not blank)', async () => {
    const previewFetch = vi.fn(() => {
      const e = new Error('rate limit exceeded for this tenant') as Error & { status?: number };
      e.status = 429;
      return Promise.reject(e);
    });
    render(<RecipeBuilder tenantId="db-a" fetchMetrics={mockFetch(['queue_depth'])} previewFetch={previewFetch} />);
    fillThresholdRecipe();
    fill('wouldfire-value', '1500');
    fireEvent.click(screen.getByTestId('wouldfire-run'));
    await waitFor(() => expect(screen.getByTestId('wouldfire-state-error')).toBeInTheDocument());
    const txt = screen.getByTestId('wouldfire-state-error').textContent || '';
    expect(txt).toMatch(/429/);
    expect(txt).toMatch(/rate limit exceeded/);
  });

  it('Run is disabled with a reason until tenant + valid recipe + numeric value', () => {
    render(<RecipeBuilder tenantId="db-a" fetchMetrics={mockFetch(['queue_depth'])} previewFetch={vi.fn()} />);
    // recipe incomplete → disabled, reason names the missing fields
    expect((screen.getByTestId('wouldfire-run') as HTMLButtonElement).disabled).toBe(true);
    expect(screen.getByTestId('wouldfire-blocker').textContent).toMatch(/required fields/i);
    fillThresholdRecipe();
    // recipe ready but no test value → still disabled, reason updates
    expect((screen.getByTestId('wouldfire-run') as HTMLButtonElement).disabled).toBe(true);
    expect(screen.getByTestId('wouldfire-blocker').textContent).toMatch(/number/i);
    fill('wouldfire-value', '1500');
    expect((screen.getByTestId('wouldfire-run') as HTMLButtonElement).disabled).toBe(false);
  });

  it('shows a loading state while the request is in flight', async () => {
    let resolveIt: (v: unknown) => void = () => {};
    const previewFetch = vi.fn(() => new Promise((r) => { resolveIt = r; }));
    render(<RecipeBuilder tenantId="db-a" fetchMetrics={mockFetch(['queue_depth'])} previewFetch={previewFetch} />);
    fillThresholdRecipe();
    fill('wouldfire-value', '1500');
    fireEvent.click(screen.getByTestId('wouldfire-run'));
    await waitFor(() => expect(screen.getByTestId('wouldfire-state-loading')).toBeInTheDocument());
    resolveIt({ supported: true, states: [{ state: 'inactive' }], warnings: [] });
    await waitFor(() => expect(screen.getByTestId('wouldfire-inactive')).toBeInTheDocument());
  });

  it('invalidates a stale verdict when the recipe is edited after a run', async () => {
    const previewFetch = vi.fn(() => Promise.resolve({
      supported: true, states: [{ state: 'firing', reason: 'value 1500 > threshold 100' }], warnings: [],
    }));
    render(<RecipeBuilder tenantId="db-a" fetchMetrics={mockFetch(['queue_depth'])} previewFetch={previewFetch} />);
    fillThresholdRecipe();
    fill('wouldfire-value', '1500');
    fireEvent.click(screen.getByTestId('wouldfire-run'));
    await waitFor(() => expect(screen.getByTestId('wouldfire-firing')).toBeInTheDocument());
    // edit the threshold (raising it above the test value) without re-running:
    // the now-false "firing" verdict must clear — no preview beats a wrong preview
    fill('field-threshold', '2000:warning');
    expect(screen.queryByTestId('wouldfire-firing')).toBeNull();
    expect(screen.getByTestId('wouldfire-run')).not.toBeDisabled();   // recipe still valid → can re-run
  });

  it('shows a persistent scope note (verdict is a threshold-logic what-if, not an env prediction)', () => {
    render(<RecipeBuilder tenantId="db-a" fetchMetrics={mockFetch(['queue_depth'])} previewFetch={vi.fn()} />);
    const note = screen.getByTestId('wouldfire-scope-note');
    expect(note).toBeInTheDocument();
    // it must NOT let the user read the verdict as "my alert will fire in prod"
    expect(note.textContent).toMatch(/does NOT mean your environment will actually alert/i);
  });

  // ── absence recipe (#657 P3 / #891): presence-based, no scenario value ──
  function fillAbsenceRecipe() {
    fireEvent.change(screen.getByTestId('field-recipe'), { target: { value: 'absence' } });
    fill('field-name', 'metric_gone');
    fill('field-metric', 'up');
    fill('field-window', '10m');
    fill('field-threshold', '1:critical');
  }

  it('absence recipe: Run is enabled with NO test value, and the number input is hidden', () => {
    render(<RecipeBuilder tenantId="db-a" fetchMetrics={mockFetch(['up'])} previewFetch={vi.fn()} />);
    fillAbsenceRecipe();
    // presence-based → enabled without a test value; no numeric input; an explanatory hint instead
    expect((screen.getByTestId('wouldfire-run') as HTMLButtonElement).disabled).toBe(false);
    expect(screen.queryByTestId('wouldfire-value')).toBeNull();
    expect(screen.getByTestId('wouldfire-absence-hint')).toBeInTheDocument();
    expect(screen.queryByTestId('wouldfire-blocker')).toBeNull();    // no "test value must be a number" blocker
    // the hint is programmatically linked to Run so AT announces "why no value" (the a11y fix)
    expect(screen.getByTestId('wouldfire-run')).toHaveAttribute('aria-describedby', 'wouldfire-absence-hint');
  });

  it('absence recipe: Run sends an EMPTY scenario (not { value }), verdict shown verbatim', async () => {
    const previewFetch = vi.fn(() => Promise.resolve({ supported: true, states: [{ state: 'firing' }], warnings: [] }));
    render(<RecipeBuilder tenantId="db-a" fetchMetrics={mockFetch(['up'])} previewFetch={previewFetch} />);
    fillAbsenceRecipe();
    fireEvent.click(screen.getByTestId('wouldfire-run'));
    await waitFor(() => expect(screen.getByTestId('wouldfire-firing')).toBeInTheDocument());
    expect(previewFetch).toHaveBeenCalledWith(
      'db-a', expect.objectContaining({ recipe: 'absence', metric: 'up' }),
      {}, expect.anything());                                        // empty scenario — presence-based
  });

  it('absence recipe: the firing qualifier says "simulating absence", not "at this test value"', async () => {
    const previewFetch = vi.fn(() => Promise.resolve({ supported: true, states: [{ state: 'firing' }], warnings: [] }));
    render(<RecipeBuilder tenantId="db-a" fetchMetrics={mockFetch(['up'])} previewFetch={previewFetch} />);
    fillAbsenceRecipe();
    fireEvent.click(screen.getByTestId('wouldfire-run'));
    await waitFor(() => expect(screen.getByTestId('wouldfire-firing')).toBeInTheDocument());
    const txt = screen.getByTestId('wouldfire-firing').textContent || '';
    expect(txt).toMatch(/going silent/i);                            // absence-correct qualifier (no-data wording)
    expect(txt).not.toMatch(/at this test value/i);                  // the threshold wording must NOT leak
  });

  it('absence recipe: the persistent scope note drops "test value" wording (honesty)', () => {
    render(<RecipeBuilder tenantId="db-a" fetchMetrics={mockFetch(['up'])} previewFetch={vi.fn()} />);
    fillAbsenceRecipe();
    const note = screen.getByTestId('wouldfire-scope-note').textContent || '';
    expect(note).toMatch(/simulating the metric going silent/i);     // absence-correct synthetic-data wording
    expect(note).not.toMatch(/test value/i);                         // no stale threshold wording
  });
});

describe('RecipeBuilder a11y — WCAG 2.1 AA audit fixes (PR #901 follow-up)', () => {
  // 1.4.3 contrast: the saturated stroke tokens --da-color-error / --da-color-warning
  // compute to 3.76:1 / 2.15:1 on the light-theme page background — below the 4.5:1 AA
  // floor. Inline validation NOTES must use the AA-verified -text variants
  // (#991b1b / #92400e); the border-l-2 accents may stay saturated (non-text). #885
  // fixed the would-fire verdict UI but missed these form-field spots.

  it('invalid-name note uses the AA error-text token, not the saturated stroke (1.4.3)', () => {
    render(<RecipeBuilder tenantId="db-a" fetchMetrics={mockFetch([])} />);
    fill('field-name', 'Bad Name');                 // space → fails ^[a-z][a-z0-9_]*$
    const note = screen.getByText(/name must match/i).closest('p')!;
    expect(note.className).toContain('text-[color:var(--da-color-error-text)]');
    expect(note.className).not.toMatch(/text-\[color:var\(--da-color-error\)\]/);
  });

  it('ghost soft-warn note uses the AA warning-text token, not the saturated stroke (1.4.3)', async () => {
    render(<RecipeBuilder tenantId="db-a" fetchMetrics={mockFetch(['real_metric'])} />);
    const input = screen.getByTestId('field-metric');
    fireEvent.change(input, { target: { value: 'ghost_metric' } });
    fireEvent.blur(input, { target: { value: 'ghost_metric' } });
    const note = await screen.findByTestId('field-metric-ghost');
    expect(note.className).toContain('text-[color:var(--da-color-warning-text)]');
    expect(note.className).not.toMatch(/text-\[color:var\(--da-color-warning\)\]/);
  });

  it('the test-value input has no redundant aria-label; its visible <label> is the accessible name (2.5.3)', () => {
    render(<RecipeBuilder tenantId="db-a" fetchMetrics={mockFetch(['queue_depth'])} previewFetch={vi.fn()} />);
    const input = screen.getByTestId('wouldfire-value');
    expect(input).not.toHaveAttribute('aria-label');
    expect(screen.getByLabelText(/Would it fire\?/i)).toBe(input);   // label htmlFor/id wins
  });

  it('the would-fire result region carries a visible focus ring for programmatic focus (2.4.7)', () => {
    render(<RecipeBuilder tenantId="db-a" fetchMetrics={mockFetch(['queue_depth'])} previewFetch={vi.fn()} />);
    const region = screen.getByRole('status');
    expect(region).toHaveAttribute('tabindex', '-1');                // run() focuses it
    expect(region.className).toContain('focus:ring-2');              // …with a visible indicator
  });
});
