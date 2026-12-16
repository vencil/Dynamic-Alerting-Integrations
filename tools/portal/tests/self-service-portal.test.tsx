/**
 * Tenant Self-Service Portal (#4783): the three tabs are a WAI-ARIA tablist,
 * what is typed in one tab survives switching tabs, and the alert preview
 * keeps an edited config when the Rule Pack selection changes.
 */
import { describe, it, expect, afterEach, vi, beforeEach } from 'vitest';
import { render, screen, fireEvent, within } from '@testing-library/react';
import SelfServicePortal from '../src/interactive/tools/self-service-portal.jsx';
import { AlertPreviewTab } from '../src/interactive/tools/AlertPreviewTab.jsx';
import { RULE_PACK_DATA } from '../src/interactive/tools/_common/data/rule-packs.js';
import { generateSampleYaml } from '../src/interactive/tools/_common/sim/alert-engine.js';

beforeEach(() => {
  // recommendation-data.json / platform data: not needed here
  vi.stubGlobal('fetch', vi.fn(() => Promise.reject(new Error('offline test'))));
  vi.spyOn(console, 'error').mockImplementation(() => {});
});

afterEach(() => {
  vi.unstubAllGlobals();
  vi.restoreAllMocks();
  window.history.replaceState(null, '', '/');
});

describe('SelfServicePortal — tabs', () => {
  it('is a tablist: one selected tab, its panel labelled by it, arrows move the selection', () => {
    render(<SelfServicePortal />);
    const list = screen.getByRole('tablist');
    const tabs = within(list).getAllByRole('tab');
    expect(tabs).toHaveLength(3);
    expect(tabs.map((tab) => tab.getAttribute('aria-selected'))).toEqual(['true', 'false', 'false']);
    const panel = screen.getByRole('tabpanel');
    expect(panel.getAttribute('aria-labelledby')).toBe(tabs[0].id);
    tabs[0].focus();
    fireEvent.keyDown(tabs[0], { key: 'ArrowRight' });
    expect(tabs[1].getAttribute('aria-selected')).toBe('true');
    expect(document.activeElement).toBe(tabs[1]);
    fireEvent.keyDown(tabs[1], { key: 'ArrowLeft' });
    expect(tabs[0].getAttribute('aria-selected')).toBe('true');
  });

  it('text typed in the YAML tab survives a switch to another tab and back', () => {
    render(<SelfServicePortal />);
    const [validate, alerts] = screen.getAllByRole('tab');
    const editor = screen.getByPlaceholderText('Paste tenant YAML...') as HTMLTextAreaElement;
    fireEvent.change(editor, { target: { value: 'tenants:\n  my-edit: {}\n' } });
    fireEvent.click(alerts);
    fireEvent.click(validate);
    expect((screen.getByPlaceholderText('Paste tenant YAML...') as HTMLTextAreaElement).value)
      .toBe('tenants:\n  my-edit: {}\n');
  });
});

describe('SelfServicePortal — ?tab= deep link', () => {
  const selected = () => within(screen.getByRole('tablist')).getAllByRole('tab')
    .find((tab) => tab.getAttribute('aria-selected') === 'true')!.id;

  it('opens the tab named in the URL', () => {
    window.history.replaceState(null, '', '/?component=self-service-portal&tab=routing');
    render(<SelfServicePortal />);
    expect(selected()).toBe('ssp-tab-routing');
    expect(screen.getByRole('tabpanel').id).toBe('ssp-panel-routing');
  });

  it('an unknown or missing tab opens the first one', () => {
    window.history.replaceState(null, '', '/?tab=nope');
    const { unmount } = render(<SelfServicePortal />);
    expect(selected()).toBe('ssp-tab-validate');
    unmount();
    window.history.replaceState(null, '', '/');
    render(<SelfServicePortal />);
    expect(selected()).toBe('ssp-tab-validate');
  });

  it('switching tabs writes ?tab= and keeps the other parameters', () => {
    window.history.replaceState(null, '', '/?component=self-service-portal');
    render(<SelfServicePortal />);
    fireEvent.click(screen.getByRole('tab', { name: /Alert Preview/ }));
    const params = new URLSearchParams(window.location.search);
    expect(params.get('tab')).toBe('alerts');
    expect(params.get('component')).toBe('self-service-portal');
  });
});

describe('AlertPreviewTab — a pack change does not overwrite an edited config', () => {
  const otherPack = Object.keys(RULE_PACK_DATA).find(
    (id) => !['mariadb', 'kubernetes'].includes(id) && !(RULE_PACK_DATA as any)[id].required,
  ) as string;

  function packButton(id: string) {
    return screen.getByRole('button', { name: new RegExp((RULE_PACK_DATA as any)[id].label) });
  }

  it('unedited: the sample follows the selected packs', () => {
    render(<AlertPreviewTab />);
    fireEvent.click(packButton(otherPack));
    const editor = screen.getByLabelText('Tenant Config YAML') as HTMLTextAreaElement;
    expect(editor.value).toBe(generateSampleYaml(['mariadb', 'kubernetes', otherPack], false));
    expect(screen.queryByTestId('alert-preview-sample-offer')).toBeNull();
  });

  it('edited: the text is kept and the new sample is offered instead', () => {
    render(<AlertPreviewTab />);
    const editor = screen.getByLabelText('Tenant Config YAML') as HTMLTextAreaElement;
    fireEvent.change(editor, { target: { value: 'tenants:\n  mine: {}\n' } });
    fireEvent.click(packButton(otherPack));
    expect(editor.value).toBe('tenants:\n  mine: {}\n');
    const offer = screen.getByTestId('alert-preview-sample-offer');
    fireEvent.click(within(offer).getByRole('button'));
    expect(editor.value).toBe(generateSampleYaml(['mariadb', 'kubernetes', otherPack], false));
    expect(screen.queryByTestId('alert-preview-sample-offer')).toBeNull();
  });
});

describe('AlertPreviewTab — the status bar of a value past the bar (#4838)', () => {
  it('aria-valuenow stays within [0, aria-valuemax]; aria-valuetext reads the real value', () => {
    render(<AlertPreviewTab />);
    // Every slider to its top: for a non-% metric that is max(threshold*2, 200),
    // past the bar's threshold*1.5.
    const sliders = screen.getAllByRole('slider') as HTMLInputElement[];
    for (const s of sliders) fireEvent.change(s, { target: { value: s.max } });
    fireEvent.click(screen.getByText('Simulate All Alerts'));

    let past = 0;
    for (const s of sliders) {
      const bar = screen.queryByRole('progressbar', { name: s.getAttribute('aria-label') as string });
      if (!bar) continue;
      const now = Number(bar.getAttribute('aria-valuenow'));
      const max = Number(bar.getAttribute('aria-valuemax'));
      expect(now).toBeGreaterThanOrEqual(0);
      expect(now).toBeLessThanOrEqual(max);
      expect(bar.getAttribute('aria-valuetext')).toBe(s.max);
      if (Number(s.max) > max) {
        expect(now).toBe(max);
        past += 1;
      }
    }
    // the case this guards must have occurred at least once
    expect(past).toBeGreaterThan(0);
  });
});
