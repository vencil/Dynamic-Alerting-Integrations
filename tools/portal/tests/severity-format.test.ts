/**
 * Unit tests for severityBadgeClass (_common/format/severity.js), portal ROI
 * refactor Cycle 5. Pins the behaviour-preserving binary mapping extracted
 * from the four hand-duplicated call sites: 'critical' → error, everything else
 * → warning. These assertions are the contract the four swapped sites rely on.
 */
import { describe, it, expect } from 'vitest';
import { severityBadgeClass } from '../src/interactive/tools/_common/format/severity.js';

describe('severityBadgeClass', () => {
  it('maps critical to the error token pair', () => {
    expect(severityBadgeClass('critical')).toBe('bg-[color:var(--da-color-error-soft)] text-[color:var(--da-color-error-text)]');
  });

  it('maps every non-critical value to the warning token pair', () => {
    for (const sev of ['warning', 'info', '', undefined, null]) {
      expect(severityBadgeClass(sev as unknown as string)).toBe('bg-[color:var(--da-color-warning-soft)] text-[color:var(--da-color-warning-text)]');
    }
  });

  it('returns only colour classes (no padding/rounding), so call sites keep their own layout', () => {
    expect(severityBadgeClass('critical')).not.toMatch(/\bp[xy]?-|\brounded\b|\btext-xs\b/);
  });
});
