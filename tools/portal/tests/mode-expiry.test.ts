/** End times of the timed modes: always from `now`, RFC3339 UTC, and the datetime-local round trip. */
import { describe, it, expect } from 'vitest';
import {
  silentModeExpires, rfc3339After, toLocalInput, fromLocalInput,
} from '../src/interactive/tools/tenant-manager/utils/mode-expiry.js';

const NOW = new Date('2026-09-25T10:00:00.123Z');

describe('mode-expiry', () => {
  it('counts from now, without milliseconds', () => {
    expect(silentModeExpires(NOW)).toBe('2026-09-26T10:00:00Z');
    expect(rfc3339After(NOW, 3600_000)).toBe('2026-09-25T11:00:00Z');
  });

  it('a datetime-local value is the same moment in the browser zone', () => {
    const local = toLocalInput('2026-09-26T10:00:00Z');
    expect(new Date(local).getTime()).toBe(Date.parse('2026-09-26T10:00:00Z'));
    expect(fromLocalInput(local)).toBe('2026-09-26T10:00:00Z');
  });

  it.each(['', 'soon'])('%j is no time', (value) => {
    expect(fromLocalInput(value)).toBe('');
  });
});
