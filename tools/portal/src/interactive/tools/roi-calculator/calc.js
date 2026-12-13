---
title: "ROI Calculator — savings & reduction models"
purpose: |
  Pure functions behind the ROI calculator: the O(N×M)→O(M) rule-maintenance
  model, alert-storm reduction, time-to-market improvement, the recurring
  annual roll-up and the one-time onboarding saving. Each takes a plain config object and returns derived numbers only —
  no React, no DOM, no platform-data closure.

  Pre-PR-portal-13 these were inline in roi-calculator.jsx (689 LOC) with 0%
  coverage. Extracting them shrinks the component, isolates the empirical rates
  (dedup 40% / maintenance 25% / silent 15%, etc.) and makes the arithmetic
  directly unit-testable.

  Public API:
    calcRuleMaintenance({ tenants, packs, changeMinutes, changesPerMonth })
    calcAlertStormReduction({ stormsPerMonth, avgAlertsPerStorm })
    calcTimeToMarket({ tenants, manualOnboardMinutes })
    calcAnnualSavings({ ruleSavedHours, hourlyRate, alertReduction, oncallStaff })
    calcOneTimeSavings({ ttmSavedHours, hourlyRate })

  Closure deps: none. Pure functions; receive config as args.
---

/**
 * O(N×M) → O(M) rule maintenance model.
 * Without platform: each tenant needs individual rule config = N tenants × M packs × T minutes.
 * With platform: configure once per pack = M packs × T minutes (tenant inherits via profiles).
 */
function calcRuleMaintenance({ tenants, packs, changeMinutes, changesPerMonth }) {
  const withoutHours = (tenants * packs * changeMinutes * changesPerMonth) / 60;
  const withHours = (packs * changeMinutes * changesPerMonth) / 60;
  const savedHours = Math.max(withoutHours - withHours, 0);
  const reduction = withoutHours > 0 ? (savedHours / withoutHours) * 100 : 0;
  return { withoutHours, withHours, savedHours, reduction };
}

/**
 * Alert storm reduction via auto-suppression + maintenance mode.
 * Empirical model: severity dedup removes ~40% noise, maintenance mode removes ~25%,
 * silent mode removes ~15%. Combined effect with overlap adjustment.
 */
function calcAlertStormReduction({ stormsPerMonth, avgAlertsPerStorm }) {
  const dedupRate = 0.40;
  const maintenanceRate = 0.25;
  const silentRate = 0.15;
  // Combined reduction with diminishing returns
  const combined = 1 - (1 - dedupRate) * (1 - maintenanceRate) * (1 - silentRate);
  const totalAlertsMonth = stormsPerMonth * avgAlertsPerStorm;
  const reducedAlerts = Math.round(totalAlertsMonth * combined);
  return { totalAlertsMonth, reducedAlerts, reductionPct: combined * 100 };
}

/**
 * Time-to-market improvement: scaffold + migration automation.
 * Without: manual YAML authoring + validation + route config.
 * With: `da-tools scaffold` + `validate-config` + `generate-routes`.
 */
function calcTimeToMarket({ tenants, manualOnboardMinutes }) {
  const automatedMinutes = 5; // scaffold + validate + generate-routes
  const perTenantSaved = Math.max(manualOnboardMinutes - automatedMinutes, 0);
  const totalSavedHours = (tenants * perTenantSaved) / 60;
  const reduction = manualOnboardMinutes > 0
    ? (perTenantSaved / manualOnboardMinutes) * 100 : 0;
  return { manualHours: (tenants * manualOnboardMinutes) / 60, automatedHours: (tenants * automatedMinutes) / 60, totalSavedHours, reduction };
}

// Triage time one suppressed alert would have cost each on-call engineer it
// paged: 0.2 h (12 minutes). Every on-call engineer is assumed paged.
const TRIAGE_HOURS_PER_ALERT = 0.2;

/**
 * Recurring annual savings: rule maintenance and alert triage, both monthly
 * figures × 12. Onboarding is NOT in here — onboarding the current tenants
 * happens once (calcOneTimeSavings), so counting it every year overstated the
 * annual figure by the whole onboarding effort.
 *   ruleSavedHours  hours saved per month (calcRuleMaintenance.savedHours)
 *   alertReduction  alerts suppressed per month (calcAlertStormReduction.reducedAlerts)
 */
function calcAnnualSavings({ ruleSavedHours, hourlyRate, alertReduction, oncallStaff }) {
  const ruleAnnual = ruleSavedHours * 12 * hourlyRate;
  const alertAnnual = alertReduction * oncallStaff * TRIAGE_HOURS_PER_ALERT * hourlyRate * 12;
  return { ruleAnnual, alertAnnual, total: ruleAnnual + alertAnnual };
}

/**
 * One-time saving of onboarding the tenants with the scaffold tooling instead
 * of by hand (calcTimeToMarket.totalSavedHours × rate). Not annual.
 */
function calcOneTimeSavings({ ttmSavedHours, hourlyRate }) {
  return { onboarding: ttmSavedHours * hourlyRate };
}

export {
  calcRuleMaintenance,
  calcAlertStormReduction,
  calcTimeToMarket,
  calcAnnualSavings,
  calcOneTimeSavings,
};
