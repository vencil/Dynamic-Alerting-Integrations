/**
 * What the alert preview RENDERS for a key whose alert fires below its
 * threshold (#5370); lower-bound-keys.test.ts holds the engine.
 */
import { describe, it, expect, beforeEach, vi } from 'vitest';
import { render, screen, fireEvent, within } from '@testing-library/react';

vi.mock('../src/interactive/tools/_common/api/api-fetch.js', async (orig) => ({
  ...(await orig() as object),
  fetchPageData: () => new Promise(() => {}),
}));

import { AlertPreviewTab } from '../src/interactive/tools/AlertPreviewTab.jsx';
import { RULE_PACK_DATA } from '../src/interactive/tools/_common/data/rule-packs.js';

describe('Alert Preview — a lower-bound key', () => {
  beforeEach(() => { (window as any).__t = (_zh: string, en: string) => en; });

  it('starts on the side that does not fire, fires below, and marks the threshold', () => {
    render(<AlertPreviewTab />);
    const pack = screen.queryByLabelText('kafka_broker_count');
    if (!pack) fireEvent.click(screen.getByText(RULE_PACK_DATA.kafka.label));
    fireEvent.change(screen.getByLabelText('Tenant Config YAML'), { target: { value: 'kafka_broker_count: "3"\n' } });

    const slider = screen.getByLabelText('kafka_broker_count') as HTMLInputElement;
    expect(Number(slider.value)).toBeGreaterThan(3);
    fireEvent.click(screen.getByText('Simulate All Alerts'));
    const mark = screen.getByTestId('lower-bound-kafka_broker_count');
    expect(mark.textContent).toBe('< ');
    expect(within(mark.closest('tr')!).queryByText('FIRING')).toBeNull();

    fireEvent.change(slider, { target: { value: '2' } });
    fireEvent.click(screen.getByText('Simulate All Alerts'));
    const row = screen.getByTestId('lower-bound-kafka_broker_count').closest('tr')!;
    expect(within(row).getByText('FIRING')).toBeInTheDocument();
  });
});
