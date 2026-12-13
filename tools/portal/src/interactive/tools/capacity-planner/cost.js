---
title: "Capacity Planner — monthly cost of the sized deployment"
purpose: |
  Prices what computeCapacityEstimates (./calc.js) sized. The memory of the
  exporter and of Prometheus and the TSDB size are taken from that one sizing
  model, multiplied by the HA replica count; this module adds only what the
  sizing model does not cover — CPU, Alertmanager, the operator's overhead —
  and the unit prices.

  Public API:
    computeCostEstimates(estimates, { tenantCount, replicas, mode })
      estimates: the object computeCapacityEstimates returns
      mode: 'configmap' | 'operator'
    PRICING  unit prices (AWS on-demand defaults), shown in the methodology note

  Closure deps: none. Pure function.
---

const PRICING = {
  cpuPerHour: 0.05,       // $ per CPU core-hour
  memoryPerGBHour: 0.005, // $ per GB-hour
};

const HOURS_PER_MONTH = 730;

// Heuristics for what the sizing model does not size. Per replica unless noted.
const EXPORTER_CPU_BASE = 0.1;          // cores
const EXPORTER_CPU_PER_TENANT = 0.01;   // cores
const PROMETHEUS_CPU = 0.25;            // cores
const ALERTMANAGER_MEMORY_BASE_MB = 64;
const ALERTMANAGER_MEMORY_PER_100_TENANTS_MB = 1;
const ALERTMANAGER_CPU = 0.05;          // cores
const OPERATOR = { memoryMB: 128, cpuCores: 0.1 }; // one instance, not per replica

function computeCostEstimates(estimates, { tenantCount, replicas, mode }) {
  const exporter = {
    memoryMB: estimates.exporterMB * replicas,
    cpuCores: (EXPORTER_CPU_BASE + tenantCount * EXPORTER_CPU_PER_TENANT) * replicas,
    storageGB: 0,
  };
  // Every HA replica scrapes every target and keeps its own TSDB.
  const prometheus = {
    memoryMB: estimates.promMemMB * replicas,
    cpuCores: PROMETHEUS_CPU * replicas,
    storageGB: estimates.tsdbGB * replicas,
  };
  const alertmanager = {
    memoryMB: (ALERTMANAGER_MEMORY_BASE_MB + (tenantCount / 100) * ALERTMANAGER_MEMORY_PER_100_TENANTS_MB) * replicas,
    cpuCores: ALERTMANAGER_CPU * replicas,
    storageGB: 0,
  };
  const operator = mode === 'operator'
    ? { ...OPERATOR, storageGB: 0 }
    : { memoryMB: 0, cpuCores: 0, storageGB: 0 };

  const parts = [exporter, prometheus, alertmanager, operator];
  const totalMemoryMB = parts.reduce((s, p) => s + p.memoryMB, 0);
  const totalCpuCores = parts.reduce((s, p) => s + p.cpuCores, 0);
  const storageGB = parts.reduce((s, p) => s + p.storageGB, 0);

  // Storage is shown, not priced: its price depends on the storage class.
  const cpuCost = totalCpuCores * HOURS_PER_MONTH * PRICING.cpuPerHour;
  const memoryCost = (totalMemoryMB / 1024) * HOURS_PER_MONTH * PRICING.memoryPerGBHour;

  return {
    components: { exporter, prometheus, alertmanager, operator },
    summary: { totalMemoryMB, totalCpuCores, storageGB },
    costs: { cpuCost, memoryCost, totalMonthlyCost: cpuCost + memoryCost },
  };
}

export { PRICING, computeCostEstimates };
