/**
 * capacity-planner/cost.js — the Cost tab prices the capacity estimate.
 *
 * The former cost-estimator sized the deployment with a model of its own
 * (series = tenants × packs × 12 × 3; Prometheus memory `series × 0.1 × 2 / 1024`
 * MB, which matched neither its "~2× active series × 2KB" comment nor the
 * capacity planner). Merged into the planner, cost reads its memory and TSDB
 * size from computeCapacityEstimates, so the two tabs cannot disagree.
 */
import { describe, it, expect } from 'vitest';
import { computeCapacityEstimates } from '../src/interactive/tools/capacity-planner/calc.js';
import { computeCostEstimates, PRICING } from '../src/interactive/tools/capacity-planner/cost.js';

const PACKS = [
  { recording: 11, alerts: 8, metrics: 6, seriesPerInstance: 80 },
  { recording: 7, alerts: 4, metrics: 4, seriesPerInstance: 40 },
];
const sized = (tenantCount: number) => computeCapacityEstimates({
  packs: PACKS, tenantCount, instancesPerTenant: 3, scrapeInterval: 15, retentionDays: 15,
});

describe('computeCostEstimates', () => {
  it('takes exporter / Prometheus memory and TSDB size from the sizing model, per replica', () => {
    const est = sized(20);
    const r = computeCostEstimates(est, { tenantCount: 20, replicas: 2, mode: 'configmap' });
    expect(r.components.exporter.memoryMB).toBeCloseTo(est.exporterMB * 2, 9);
    expect(r.components.prometheus.memoryMB).toBeCloseTo(est.promMemMB * 2, 9);
    expect(r.components.prometheus.storageGB).toBeCloseTo(est.tsdbGB * 2, 9);
  });

  it('counts Prometheus CPU per replica', () => {
    const est = sized(5);
    const one = computeCostEstimates(est, { tenantCount: 5, replicas: 1, mode: 'configmap' });
    const three = computeCostEstimates(est, { tenantCount: 5, replicas: 3, mode: 'configmap' });
    expect(three.components.prometheus.cpuCores).toBeCloseTo(one.components.prometheus.cpuCores * 3, 9);
    expect(three.summary.totalCpuCores).toBeCloseTo(one.summary.totalCpuCores * 3, 9);
  });

  it('prices CPU and memory at PRICING over 730 hours', () => {
    const est = sized(10);
    const r = computeCostEstimates(est, { tenantCount: 10, replicas: 1, mode: 'configmap' });
    expect(r.costs.cpuCost).toBeCloseTo(r.summary.totalCpuCores * 730 * PRICING.cpuPerHour, 9);
    expect(r.costs.memoryCost).toBeCloseTo((r.summary.totalMemoryMB / 1024) * 730 * PRICING.memoryPerGBHour, 9);
    expect(r.costs.totalMonthlyCost).toBeCloseTo(r.costs.cpuCost + r.costs.memoryCost, 9);
  });

  it('operator mode adds exactly one operator instance, whatever the replicas', () => {
    const est = sized(10);
    for (const replicas of [1, 3]) {
      const cm = computeCostEstimates(est, { tenantCount: 10, replicas, mode: 'configmap' });
      const op = computeCostEstimates(est, { tenantCount: 10, replicas, mode: 'operator' });
      expect(op.summary.totalMemoryMB - cm.summary.totalMemoryMB).toBeCloseTo(128, 9);
      expect(op.summary.totalCpuCores - cm.summary.totalCpuCores).toBeCloseTo(0.1, 9);
    }
  });

  it('cost rises with the tenant count', () => {
    const small = computeCostEstimates(sized(5), { tenantCount: 5, replicas: 2, mode: 'configmap' });
    const big = computeCostEstimates(sized(500), { tenantCount: 500, replicas: 2, mode: 'configmap' });
    expect(big.costs.totalMonthlyCost).toBeGreaterThan(small.costs.totalMonthlyCost);
  });
});
