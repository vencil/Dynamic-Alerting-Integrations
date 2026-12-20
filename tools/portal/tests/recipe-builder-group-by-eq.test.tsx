/**
 * #3958: the exporter refuses a non-empty group_by with op `==`
 * (pkg/config/custom_alert.go). The form has no group_by field and an edit
 * carries the stored one over (#3920), so offering `==` there produced a
 * record the save refuses for a reason the form does not show. With D9
 * undecided, the handoff's recommendation (a) is taken: while the record keeps
 * a stored group_by, the op select does not offer `==` and says why.
 */
import { describe, it, expect, vi } from 'vitest';
import { render, screen, fireEvent, within } from '@testing-library/react';
import RecipeBuilder from '../src/interactive/tools/recipe-builder.jsx';
import ENUMS from '../src/interactive/tools/_common/data/recipe-enums.json';
import {
  opOptions, opFor, eqBlockedByGroupBy, eqBlockedByReduce, allRequiredValid, recipeSummary, initialFormState, buildRecipeObject,
} from '../src/interactive/tools/recipe-builder/engine.js';

const stored = { recipe: 'threshold', name: 'a1', metric: 'm', threshold: '80:warning', window: '5m', group_by: ['pod'] };

describe('engine: no == while the record keeps a stored group_by', () => {
  it('the ticket case: the form never produces a record with both', () => {
    const f = { ...initialFormState(stored), op: '==' };
    expect(opOptions('threshold', stored)).not.toContain('==');
    expect(opOptions('threshold', stored)).toContain('>');
    expect(eqBlockedByGroupBy('threshold', stored)).toBe(true);
    expect(allRequiredValid('threshold', f, stored)).toBe(false);
    expect(recipeSummary('threshold', f, stored)).toBeNull();
    expect(opFor('threshold', '==', stored)).toBe('>');
  });

  it('== stays offered when nothing carries a group_by (the controls)', () => {
    expect(opOptions('threshold')).toContain('==');
    expect(opOptions('threshold', { ...stored, group_by: undefined })).toContain('==');
    const { group_by: _g, ...noGroupBy } = stored;
    expect(opOptions('threshold', noGroupBy)).toContain('==');
    expect(opOptions('threshold', { ...stored, group_by: [] })).toContain('=='); // the exporter's len(...) > 0
    expect(opOptions('threshold', { ...stored, group_by: null })).toContain('==');
    const f = { ...initialFormState(noGroupBy), op: '==' };
    expect(allRequiredValid('threshold', f, noGroupBy)).toBe(true);
    expect(buildRecipeObject('threshold', f, noGroupBy).op).toBe('==');
  });

  it('every eq recipe takes group_by, so a kind change carries the stored one (eqBlockedByGroupBy relies on it)', () => {
    for (const r of ENUMS.eqRecipes) expect((ENUMS.recipeSpecs as any)[r].groupBy, r).toBe(true);
  });

  it('a kind change judges the group_by the new kind would carry', () => {
    // From rate (takes group_by) to threshold: carried over, so no ==.
    const rate = { ...stored, recipe: 'rate' };
    expect(buildRecipeObject('threshold', initialFormState(rate), rate).group_by).toEqual(['pod']);
    expect(opOptions('threshold', rate)).not.toContain('==');
    // To a kind that is not an eq recipe nothing changes.
    expect(opOptions('rate', stored)).toEqual(opOptions('rate'));
  });
});

describe('form: the op select on an edit with a stored group_by', () => {
  const onSubmit = vi.fn();
  const open = (initialValue: object) =>
    render(<RecipeBuilder tenantId="tenant-fixture" fetchMetrics={vi.fn(() => Promise.resolve([]))}
      onSubmit={onSubmit} initialValue={initialValue} />);
  const opValues = () => Array.from((screen.getByTestId('field-op') as HTMLSelectElement).options)
    .filter((o) => !o.disabled).map((o) => o.value);

  it('offers no == and says why, naming the group_by', () => {
    open(stored);
    expect(opValues()).not.toContain('==');
    const note = screen.getByTestId('note-op');
    expect(note.textContent).toContain('group_by (["pod"])');
    expect(note.textContent).toContain('does not accept group_by with ==');
    // read out with the select it explains
    expect(screen.getByTestId('field-op').getAttribute('aria-describedby')).toBe(note.id);
    expect(note.id).toBe('note-op');
  });

  it('a stored record already holding both shows its == as unavailable and cannot be saved until the op changes', () => {
    onSubmit.mockClear();
    open({ ...stored, op: '==' });
    const select = screen.getByTestId('field-op') as HTMLSelectElement;
    expect(select.value).toBe('==');
    expect(within(select).getByRole('option', { name: '==' })).toHaveProperty('disabled', true);
    expect((screen.getByTestId('submit') as HTMLButtonElement).disabled).toBe(true);
    fireEvent.change(select, { target: { value: '>=' } });
    fireEvent.click(screen.getByTestId('submit'));
    expect(onSubmit).toHaveBeenCalledTimes(1);
    expect(onSubmit.mock.calls[0][0]).toMatchObject({ op: '>=', group_by: ['pod'] });
  });

  it('without a group_by the select offers == and shows no note (the control)', () => {
    const { group_by: _g, ...noGroupBy } = stored;
    open(noGroupBy);
    expect(opValues()).toContain('==');
    expect(screen.queryByTestId('note-op')).toBeNull();
    expect(screen.getByTestId('field-op').hasAttribute('aria-describedby')).toBe(false);
  });

  it('switching kind to threshold drops a held == the new kind would refuse beside the group_by', () => {
    // A stored rate record with group_by and an `==` rate already refuses;
    // switched to threshold, opFor judges against the record it would hand off.
    open({ ...stored, recipe: 'rate', op: '==' });
    fireEvent.change(screen.getByTestId('field-recipe'), { target: { value: 'threshold' } });
    expect((screen.getByTestId('field-op') as HTMLSelectElement).value).toBe('>');
  });

  it('only the op select shows a held value: the other selects are as before', () => {
    open({ ...stored, for: '7m' });
    const forSelect = screen.getByTestId('field-for') as HTMLSelectElement;
    expect(Array.from(forSelect.options).map((o) => o.value)).not.toContain('7m');
  });
});

describe('engine: no == while the record keeps a stored non-instant reduce', () => {
  const reduced = { recipe: 'threshold', name: 'a1', metric: 'm', threshold: '80:warning', window: '5m', reduce: 'avg' };

  it('avg / max / min withhold == and the gate refuses it', () => {
    for (const reduce of ['avg', 'max', 'min']) {
      const rec = { ...reduced, reduce };
      expect(eqBlockedByReduce('threshold', rec)).toBe(true);
      expect(opOptions('threshold', rec)).not.toContain('==');
      const f = { ...initialFormState(rec), op: '==' };
      expect(allRequiredValid('threshold', f, rec)).toBe(false);
      expect(opFor('threshold', '==', rec)).toBe('>');
    }
  });

  it('the instant read keeps == (omitted, empty, or the contract default)', () => {
    const { reduce: _r, ...none } = reduced;
    for (const rec of [none, { ...reduced, reduce: '' }, { ...reduced, reduce: ENUMS.reduceDefault }]) {
      expect(eqBlockedByReduce('threshold', rec)).toBe(false);
      expect(opOptions('threshold', rec)).toContain('==');
    }
    const rec = { ...reduced, reduce: ENUMS.reduceDefault };
    const f = { ...initialFormState(rec), op: '==' };
    expect(allRequiredValid('threshold', f, rec)).toBe(true);
    expect(buildRecipeObject('threshold', f, rec).reduce).toBe(ENUMS.reduceDefault);
  });
});
