# Customer anonymized fixture (gitignored)

This directory holds customer-provided anonymized rule samples used by
the e2e harness's **calibration gate** (compares run measurements
against a customer baseline within ±30%). The actual sample files are
**never** committed (`fixture/customer-anon/conf.d/` is in
`.gitignore`); this README is the only file checked in.

## What to ask the customer for

| Item | Requirement | Why |
|---|---|---|
| Tenant IDs | Replace with a deterministic hash: the same real ID gives the same anonymized ID in every file | Keeps the relations between files |
| Threshold values | Replace commercially sensitive values with random ones in a realistic range | The order of magnitude is enough |
| Secrets | Redact everything secret, `_metadata` blocks included | |
| Size | At least 1000 tenants; 2000–5000 preferred | Matches the synthetic baselines |
| `_defaults.yaml` chain | Keep the full depth, do not simplify | Depth is what the synthetic fixture is calibrated on |
| Metric kinds | Keep all of them | Drives export cardinality |

## How customer samples arrive

1. Customer Ops anonymizes their production `conf.d/` tree (see
   the table above).
2. Sample is delivered out-of-band (encrypted artifact, not via PR).
3. Maintainer extracts to `fixture/customer-anon/conf.d/`:

   ```bash
   tar -xzf customer-sample.tar.gz -C tests/e2e-bench/fixture/customer-anon/
   ```

4. Run e2e harness with `E2E_FIXTURE_KIND=customer-anon`.
5. Compare to most recent `synthetic-v2` baseline; if P95 is within
   ±30%, mark `gate_status: passed`.

## Why not in version control

Even fully anonymized configs may leak structural fingerprints
(domain count, region naming pattern) that a customer considers
sensitive. Out-of-band delivery + local-only fixture is the contract.

## Cross-refs

- `docs/internal/benchmark-playbook.md` §端到端告警延遲
