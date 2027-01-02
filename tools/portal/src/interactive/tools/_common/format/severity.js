/**
 * severityBadgeClass — the token colour-pair for a severity badge
 * (health-dashboard / migration-simulator).
 *
 * 'critical' → error, every other value (warning / info / undefined) →
 * warning. Warning and info sharing a colour is intentional here: giving
 * them distinct colours is a design change, tracked separately.
 *
 * Returns ONLY the colour classes; callers keep their own padding / rounding
 * / font wrappers (they differ per site), so this helper never dictates
 * layout.
 */
function severityBadgeClass(severity) {
  return severity === 'critical' ? 'bg-[color:var(--da-color-error-soft)] text-[color:var(--da-color-error-text)]' : 'bg-[color:var(--da-color-warning-soft)] text-[color:var(--da-color-warning-text)]';
}

export { severityBadgeClass };
