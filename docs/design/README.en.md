---
title: "Design Deep-Dives — Architecture spoke documents"
tags: [design, architecture, navigation]
audience: [platform-engineer, devops]
version: v2.9.0
lang: en
---

# Design Deep-Dives

> **Language / 語言：** **English (Current)** | [中文](./README.md)

This directory holds the **deep-dive spoke documents** for [Architecture & Design](../architecture-and-design.en.md) (the hub). Each one focuses on a single design facet, for readers who already grasp the overall picture and want to go deeper into one area.

> **Suggested reading order:** start with [Architecture & Design](../architecture-and-design.en.md) for the full picture, then deep-dive any spoke below by interest. For the *why* behind each decision (trade-offs, alternatives), see the [ADR index](../adr/README.en.md).

## Spoke documents

| Document | Focus | When to come here |
|------|------|-----------|
| [Config-Driven Architecture](config-driven.en.md) | Tri-state config, dynamic routing, Tenant API, SHA-256 hot-reload | Understand how YAML drives the whole chain |
| [conf.d Reading and Writing Specification](conf-d-reading-and-writing.en.md) | Parse-result JSON, unreadable spellings, write validation, error codes and limits | Changing code that reads or writes conf.d, or finding out why tenant-api refused a write |
| [conf.d Shard Specification](conf-d-configmap-shards.en.md) | How shards are split, path encoding, permissions, collecting old shards and handling the alert | Changing the splitting or decoding code, handling `ConfigShardsNotOwned`, or cleaning up shards by hand |
| [Shared Database Partition Specification](shared-database-partitions.en.md) | Fields and errors of `_partition_owners`, where `db_name` comes from, the join expression, and when the four alerts fire | Declaring who owns a shared database's tablespaces, or handling a `PartitionOwner*` alert |
| [Custom Alert Specification](custom-alerts.en.md) | How a tenant's `_custom_alerts` is declared, written and validated, each recipe's conditions, gates and allowed values, and when the related alerts fire | Writing or debugging a custom alert, or changing the recipe code |
| [Tenant Log Isolation and Projection Specification](tenant-log-isolation.en.md) | How audit rows enter a tenant partition, which log queries the gateway refuses, and how AccountIDs are allocated and restored: criteria, fields, defaults and examples | Operating or changing tenant log queries, the log projection or AccountID allocation |
| [Tenant Metrics Federation Specification](tenant-metrics-federation.en.md) | Fields, values, verdict tables and alert thresholds for tokens, whitelist admission, the gateway, the proxy and the audit when tenants pull their own metrics back | Operating or changing the federation gateway, proxy, tokens or whitelist |
| [Multi-Cluster Tenant Specification](multi-cluster-tenants.en.md) | Cluster identity, how rules are written, presence, the per-cluster meaning of each alert and recipe, and the known false and missed alerts when one tenant runs in several clusters | A tenant runs in several clusters, or you write or change rules that read tenant exporter series |
| [conf.d Inheritance and Merge Specification](conf-d-inheritance.en.md) | What `null` and `"disable"` do at each level, who reads the main top-level keys, how the two hashes are computed, the routing limits, and how the built-in layer is written and drifts | Writing or debugging `_defaults.yaml` inheritance, or changing the merge and hash code |
| [High Availability (HA) Design](high-availability.en.md) | Replicas, PodDisruptionBudget, double-counting prevention | Planning a production-grade HA deployment |
| [Rule Packs & Projected Volume](rule-packs.en.md) | Independent rule-pack delivery, zero PR conflicts, on-demand evaluation | Understand how each Rule Pack is delivered in isolation |
| [Alert Scope & Coverage Baseline](alert-coverage.en.md) | What is monitored, what is delegated to kube-prometheus, failure modes and gaps per technology | Find out which failures alert today and which do not yet |
| [Future Roadmap](roadmap-future.en.md) | K8s Operator, Design System, Auto-Discovery | Understand the mid/long-term direction |

## Next steps

- Want the decision rationale (trade-offs / alternatives)? → [ADR index](../adr/README.en.md)
- Ready to deploy? → [Integration Guides](../integration/README.en.md) · [Platform Engineer Quickstart](../getting-started/for-platform-engineers.en.md)
- Want measured numbers? → [Benchmarks](../benchmarks.en.md)
