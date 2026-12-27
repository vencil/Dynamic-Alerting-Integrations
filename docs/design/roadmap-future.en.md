---
title: "Future Roadmap"
tags: [architecture, roadmap, design]
audience: [platform-engineer, devops, decision-maker]
version: v2.9.0
lang: en
parent: architecture-and-design.en.md
---
# Future Roadmap

> **Language / 語言：** [中文](./roadmap-future.md) | **English (Current)**

This page lists only what is **not done yet**, and what would make us start. No row is a commitment and none has a date.

- What has been released: see the [CHANGELOG](../CHANGELOG.md).
- Progress on the next version: see the [GitHub milestones](https://github.com/vencil/Dynamic-Alerting-Integrations/milestones).
- Merged but not released yet: see [`changelog.d/`](https://github.com/vencil/Dynamic-Alerting-Integrations/tree/main/changelog.d) in the repository.

## Directions

| Direction | What you would get | What would make us start |
|---|---|---|
| **Designed, waiting for a trigger** | | |
| Writes stay available while the management service updates | No more short gap in which changes cannot be saved during a tenant-api update | Writes must survive updates without interruption, or two replicas writing at once becomes a real risk ([ADR-304](../adr/304-tenant-api-has-exactly-one-writer.en.md)) |
| Managing tenant configuration with kubectl | Teams used to Kubernetes objects need not switch to YAML files in Git | A customer clearly needs it; it would live inside tenant-api, not in a separate operator ([ADR-403](../adr/403-operator-native-integration-path.en.md)) |
| Thresholds per version for more metrics | Only container CPU and memory support this today; database and other metrics would follow | A customer needs it on another metric ([#716](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/716)) |
| Permissions per field within a tenant | For example, a role that may change thresholds but not receivers | Two or more users ask for it ([#441](https://github.com/vencil/Dynamic-Alerting-Integrations/issues/441)) |
| **Ideas without a design** | | |
| Maintenance mode for a single cluster | While one cluster is under maintenance, the same tenant still gets alerts from its other clusters. Today maintenance mode covers the whole tenant; silencing one cluster takes a manual Alertmanager silence on selected alerts ([on some, the cluster label is not where the problem is](multi-cluster-tenants.en.md#5-the-cluster-on-alerts-dedup-and-notifications)) | A tenant runs in several clusters and maintains them one at a time ([ADR-107](../adr/107-alerts-during-planned-maintenance-and-operations.en.md)) |
| Thresholds that adjust themselves | Thresholds follow past usage and its cycles, with the manual value as a safety floor | Time-series analysis and seasonality detection come first |
| Exporting to other monitoring platforms | The same configuration also produces Datadog or Terraform alerts | A decision on how alert rule expressions translate to the other platform comes first |
| Working from Slack or Teams | Check a tenant or start a silence from the chat | A decision on how the bot maps to tenant permissions comes first |
| PR check results in the management UI | See whether a change passed its checks without opening the Git platform | tenant-api has to read check status from the Git platform first |
| Tracking how an alert was handled | A record from firing and acknowledgement to investigation and review | An alert lifecycle model comes first |

To push a direction forward, or to describe a need that is not listed, [open an issue](https://github.com/vencil/Dynamic-Alerting-Integrations/issues). Developer tooling has its own list in the [tooling backlog](../internal/dx-tooling-backlog.md).
