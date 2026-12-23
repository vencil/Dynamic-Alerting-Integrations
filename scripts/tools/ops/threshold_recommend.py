#!/usr/bin/env python3
"""threshold_recommend.py — 閾值推薦引擎。

根據 Prometheus 歷史 metrics 的 P50/P95/P99 百分位數，
為每個 tenant 的每個 metric key 產生閾值推薦。

#719 資料源（重要）：本工具查每個閾值 key 在 rule-pack alert 中**實際比對**的
觀測 recording rule（透過 observed-map，`scripts/tools/ops/metric_observed_map.yaml`），
而非 `user_threshold`（那是已設定的閾值值 → 回音室；且 prod label 不符回傳空集合）。
無對映 / 下界(<) / 不支援 scope / needs_review 的 key 一律 fail-loud skip。

領域邊界（Day 0 vs Day N，#719）：
  本工具是 **Day N / 上線後精確微調** —— 查 normalized recording rule（同閾值單位）。
  **Day 0 / 冷啟動粗估**請用 `baseline_discovery.py`（查 raw exporter metric）。
  ⛔ 兩者勿合併（資料源 + 時空背景皆不同）。

Usage:
  # Recommend thresholds for all tenants
  da-tools threshold-recommend --config-dir ./conf.d/ --prometheus http://localhost:9090

  # Recommend for a specific tenant with custom lookback
  da-tools threshold-recommend --config-dir ./conf.d/ --prometheus http://localhost:9090 \
    --tenant db-a --lookback 14d

  # Dry-run: show PromQL queries without executing
  da-tools threshold-recommend --config-dir ./conf.d/ --dry-run

  # JSON output for pipeline integration
  da-tools threshold-recommend --config-dir ./conf.d/ --prometheus http://localhost:9090 --json

用法:
  # 推薦所有租戶閾值
  da-tools threshold-recommend --config-dir ./conf.d/ --prometheus http://localhost:9090

  # 指定租戶與自訂回溯期間
  da-tools threshold-recommend --config-dir ./conf.d/ --prometheus http://localhost:9090 \
    --tenant db-a --lookback 14d

  # 乾跑：僅顯示 PromQL 查詢，不實際執行
  da-tools threshold-recommend --config-dir ./conf.d/ --dry-run

  # JSON 輸出
  da-tools threshold-recommend --config-dir ./conf.d/ --prometheus http://localhost:9090 --json
"""

from __future__ import annotations

import argparse
import math
import os
import re
import sys
import urllib.parse
from dataclasses import asdict, dataclass, field, fields, replace
from datetime import datetime, timezone
from decimal import ROUND_CEILING, ROUND_FLOOR, Decimal
from typing import Any, Iterator, Optional

_THIS_DIR = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, _THIS_DIR)
sys.path.insert(0, os.path.join(_THIS_DIR, '..'))
from _lib_constants import VALID_RESERVED_KEYS, VALID_RESERVED_PREFIXES  # noqa: E402
from _lib_io import add_prometheus_arg, prometheus_url, exit_on_yaml_file_error  # noqa: E402
from _lib_i18n import detect_cli_lang  # noqa: E402
from _lib_validation import parse_duration_seconds  # noqa: E402
# #3133: a query not answered raises QueryError — never an empty result; a
# sample is read once, by the lib (#3213).
from _lib_prometheus import (  # noqa: E402
    QueryError, finite_row_samples, prometheus_instant, row_samples, vector_sample)
from _lib_cluster_identity import (  # noqa: E402  (#1200: one statistic per cluster)
    cluster_text, in_time_order, markdown_text, repeated_rows, rows_by_cluster)
# #2116: the tenants, their values and who owns each key come from Go
# (`da-guard effective`); the #1231 spellings from `da-guard key-spellings`.
from _lib_parse_tree import KeySpellings  # noqa: E402
from _lib_i18n import lookup  # noqa: E402  (the one text-table lookup)
from _lib_exitcodes import add_json_arg  # noqa: E402  (--json, one definition)
from _lib_tenant_values import (  # noqa: E402
    KeySchedule,
    KeySource,
    NotServedKey,
    UngatheredPart,
    exit_on_served_values_error,
    key_spellings,
    load_effective_tree,
    load_served_schedules,
    print_load_warnings,
)
from _lib_io import OutputWriteError, safe_label  # noqa: E402  (#1538; #1641; #3276)
from _lib_exitcodes import (  # noqa: E402
    EXIT_CALLER_ERROR, EXIT_OK, Report, partial_answer)
from _lib_exitcodes import ToolArgumentParser  # noqa: E402  (#4056)
import _lib_input  # noqa: E402
import _lib_parse_cache  # noqa: E402
import _observed_map_lib as observed_map_lib  # noqa: E402
from _lib_constants import RETIRED_RESERVED_KEYS, _DISABLED_VALUES  # noqa: E402
from _lib_validation import (  # noqa: E402  (#3457)
    is_threshold_number_text, threshold_number_text, threshold_trim, written_threshold_number)

_LANG = detect_cli_lang()

_HELP = {
    'description': {
        'zh': '閾值推薦引擎 — 基於歷史 P50/P95/P99 數據推薦最佳閾值',
        'en': 'Threshold Recommendation Engine — recommend optimal thresholds from historical P50/P95/P99 data',
    },
    'config_dir': {
        'zh': '租戶配置目錄路徑（conf.d/）',
        'en': 'Path to tenant config directory (conf.d/)',
    },
    'prometheus': {
        'zh': 'Prometheus Query API URL',
        'en': 'Prometheus Query API URL',
    },
    'tenant': {
        'zh': '只分析指定租戶（省略則分析全部）',
        'en': 'Analyze only this tenant (omit for all)',
    },
    'lookback': {
        'zh': '回溯期間（預設 7d；下界/percentile-lower key 建議 14d——需 ≥5 完整 UTC 日，7d 邊際薄）',
        'en': 'Lookback period (default: 7d; use 14d for lower-bound/percentile-lower keys — needs ≥5 full UTC days, 7d is marginal)',
    },
    'min_samples': {
        'zh': '最低樣本數門檻：MEDIUM 與 HIGH 都至少要這麼多樣本（預設 100，不得小於 100；'
              'HIGH 另需 ≥ 1000）',
        'en': 'Minimum sample count: both MEDIUM and HIGH need at least this many '
              'samples (default: 100, may not be below 100; HIGH also needs >= 1000)',
    },
    'dry_run': {
        'zh': '僅顯示 PromQL 查詢，不實際執行',
        'en': 'Show PromQL queries without executing',
    },
    'json_flag': {
        'zh': 'JSON 格式輸出',
        'en': 'Output as JSON',
    },
    'markdown': {
        'zh': 'Markdown 格式輸出',
        'en': 'Output as Markdown',
    },
}


# ---------------------------------------------------------------------------
# Constants
# ---------------------------------------------------------------------------
CONFIDENCE_HIGH = "HIGH"
CONFIDENCE_MEDIUM = "MEDIUM"
CONFIDENCE_LOW = "LOW"
# An inherited key (#2116): not queried, so no confidence at all — not LOW,
# which would read as "too few samples".
CONFIDENCE_NOT_QUERIED = "n/a"
# The confidences a recommendation may act on: an --export-patch value line
# (`_exportable`) and the governance report (threshold_govern) both read this (#2969).
ACTIONABLE_CONFIDENCES = (CONFIDENCE_HIGH, CONFIDENCE_MEDIUM)


def confidence_actionable(confidence: Any) -> bool:
    """True iff a recommendation of this confidence may be applied (HIGH /
    MEDIUM). A LOW one rests on too thin a sample; any other value (an
    inherited key's `n/a`, empty, None) was never graded. `_exportable` and
    `threshold_govern.is_governance_actionable` share it so the two floors
    cannot drift apart (#2969)."""
    return confidence in ACTIONABLE_CONFIDENCES

# Percentile queries via Prometheus quantile_over_time
PERCENTILES = {
    "p50": 0.50,
    "p95": 0.95,
    "p99": 0.99,
}

# Sample count thresholds for confidence grading
SAMPLE_THRESHOLD_HIGH = 1000
SAMPLE_THRESHOLD_MEDIUM = 100
# #2941: an upper-bound key with samples in fewer distinct UTC hours than this
# is graded LOW whatever its sample count (1000 points of a 15s rule are ~4h of
# data). Hours covered, not first-to-last span: one stray early sample, or two
# short series far apart, must not make a few hours of data look like a day.
MIN_UPPER_COVERAGE_HOURS = 24

# ---------------------------------------------------------------------------
# #916 Item A — lower-bound (percentile-lower) engine tunables
# ---------------------------------------------------------------------------
# A lower-bound threshold (e.g. a hit-ratio / availability FLOOR in the ratio
# domain (0,1)) recommends a LOW percentile: we want the floor to sit just under
# routine dips so real drops still fire. The engine measures rot in COMPLEMENT
# (miss-rate) space — m = 1 - value — because a floor at 0.95 vs 0.97 is a 40%
# change in tolerated miss-rate, not the ~2% the raw values suggest.
LOWER_PERCENTILE = 0.05          # P5 of the observed floor series
LOWER_MARGIN = 0.10              # |rho-1| below this (tighten side) = no change
LOWER_CLAMP_FRACTION = 0.25      # don't tighten miss-rate below 25% of current
# Estimator-divergence gate: if the pooled-P5's miss-rate is >= K x the
# daily-median-P5's, a recurring trough is hiding in the pooled low tail that the
# daily median smooths over — auto-tightening would false-alarm on it every cycle,
# so defer to a human. K=1.5 is deliberately conservative: missing one genuine
# tighten only DEFERS it (cheap), whereas auto-tightening into a weekly trough is
# a recurring false page (expensive). Owner-tunable.
LOWER_DIVERGENCE_K = 1.5
MIN_POINTS_PER_DAY = 60          # a UTC day with fewer points is not a valid day
MIN_VALID_DAYS = 5               # need this many valid full days for an extreme pct
MIN_TOTAL_SAMPLES = 60           # and this many samples overall
# Stable reason token: formatters append a " miss" suffix to a lower-bound key's
# delta so an operator never misreads the sign/direction as value-space.
_MISS_RATE_MARKER = "miss-rate"


# ---------------------------------------------------------------------------
# Data models
# ---------------------------------------------------------------------------
@dataclass
class KeyRecommendation:
    """Recommendation for a single metric key."""

    key: str
    current_value: Any
    p50: Optional[float] = None
    p95: Optional[float] = None
    p99: Optional[float] = None
    recommended: Optional[float] = None
    delta_pct: Optional[float] = None
    confidence: str = CONFIDENCE_LOW
    sample_count: int = 0
    reason: str = ""
    promql: str = ""
    # This key needs a human; set by the lower-bound engine's guardrails (#916
    # Item A: relaxation / out-of-domain / thin sample), for an upper-bound key
    # whose current is 0 (#2997), and for any key whose recommendation raised
    # (_recommend_key). recommended stays None; _exportable /
    # is_governance_actionable exclude it; govern surfaces it in a
    # manual-review section keyed on guardrail_reason.
    force_manual: bool = False
    guardrail_reason: str = ""
    # #3133: the query for this key was not answered (QueryError's text); the
    # key has no measurement, and the run is partial (rc 2).
    query_error: str = ""
    # #3617: the key's query was sent to Prometheus (answered or not). False
    # for an inherited, unmapped, skipped or dry-run key — none of those can
    # go unanswered, so they are not parts of the answer.
    queried: bool = False
    # #2116: who owns the value, as `da-guard effective` reports it. `key` is
    # the spelling the config writes (the one a write-back must match);
    # `canonical_key` is set only when that spelling is a retired one.
    # `source_layer` is "tenant" for a key the tenant's own file writes, else
    # "defaults" / "platform" / "profile" (the value is inherited);
    # `source_file` is relative to --config-dir.
    source_layer: str = "tenant"
    source_file: str = ""
    canonical_key: str = ""
    # #3990: the value the recommendation was computed relative to — what
    # /metrics serves for the key over the whole day (served-values
    # --schedules-only); `current_value` stays as written. None when the key
    # was not compared.
    served_value: Optional[float] = None


@dataclass
class ClusteredKeyRecommendation(KeyRecommendation):
    """#1200 (ADR-401): the recommendation of a key whose series has a row in
    more than one cluster. `clusters` is every cluster's own statistic and
    recommendation (`_cluster_entry`), and the inherited fields are those of
    ONE cluster — `conservative_cluster`, the one `_most_conservative` took —
    never of the clusters' samples put together. A key measured in one
    cluster stays a plain `KeyRecommendation`, so its --json document has
    none of these fields."""

    conservative_cluster: str = ""
    clusters: list[dict[str, Any]] = field(default_factory=list)
    # The alert's comparison (">" / "<"): a lower-bound key's `p95` is its P5
    # floor and its delta a miss-rate one, and the reports label them so.
    direction: str = ">"
    # A cluster the engine recommended NO value for (idle, within margin)
    # whose samples changed the outcome all the same: the candidate would
    # have started firing on them, so an upper-bound value was raised to
    # cover them, or a lower-bound floor was not recommended at all
    # (`_fit_unrecommended`). Never a cluster with a recommendation of its
    # own — those are covered by taking the most conservative value. ""
    # when none did.
    held_by_cluster: "str | None" = None   # None: no cluster held it ("" is the unlabelled one)


@dataclass
class TenantRecommendation:
    """Recommendation report for one tenant.

    `keys` are the threshold keys the tenant's own file writes (the ones a
    tenant change can act on); `inherited` the ones it inherits from a
    defaults / platform / profile file — listed for reference only, never
    exported as a tenant patch or governed (#2116). `total_keys` /
    `recommended_changes` count `keys` only. `source_file` is the tenant's
    own file, relative to --config-dir.

    #2969: `recommended_changes` counts only the changes that may be applied
    (`_exportable`: HIGH / MEDIUM confidence, past the margin);
    `low_confidence_changes` counts the ones past the margin but graded LOW,
    which are listed and never exported."""

    tenant: str
    keys: list[KeyRecommendation] = field(default_factory=list)
    total_keys: int = 0
    recommended_changes: int = 0
    source_file: str = ""
    inherited: list[KeyRecommendation] = field(default_factory=list)
    low_confidence_changes: int = 0


# ---------------------------------------------------------------------------
# Percentile calculation (pure Python, no numpy)
# ---------------------------------------------------------------------------
def percentile(values: list[float], q: float) -> float:
    """Calculate the q-th percentile of a sorted list (linear interpolation).

    Args:
        values: Sorted list of numeric values (must not be empty).
        q: Percentile as a fraction (0.0 to 1.0).

    Returns:
        Interpolated percentile value.
    """
    n = len(values)
    if n == 0:
        return 0.0
    if n == 1:
        return values[0]
    pos = q * (n - 1)
    lo = int(math.floor(pos))
    hi = int(math.ceil(pos))
    if lo == hi:
        return values[lo]
    frac = pos - lo
    return values[lo] * (1 - frac) + values[hi] * frac


def compute_percentiles(values: list[float]) -> dict[str, float]:
    """Compute P50, P95, P99 from a list of values.

    Args:
        values: Raw metric values (unsorted, may contain NaN).

    Returns:
        Dict with 'p50', 'p95', 'p99' keys.
    """
    clean = sorted(v for v in values if not math.isnan(v) and not math.isinf(v))
    if not clean:
        return {"p50": 0.0, "p95": 0.0, "p99": 0.0}
    return {
        label: round(percentile(clean, q), 2)
        for label, q in PERCENTILES.items()
    }


# ---------------------------------------------------------------------------
# Confidence grading
# ---------------------------------------------------------------------------
def grade_confidence(sample_count: int, min_samples: int) -> str:
    """Grade confidence based on sample count.

    Args:
        sample_count: Number of data points.
        min_samples: User-configured minimum threshold.

    Returns:
        CONFIDENCE_HIGH, CONFIDENCE_MEDIUM, or CONFIDENCE_LOW.
    """
    # #2941: --min-samples raises every level, HIGH included; it cannot lower
    # them (the CLI refuses a value below SAMPLE_THRESHOLD_MEDIUM).
    if sample_count >= max(min_samples, SAMPLE_THRESHOLD_HIGH):
        return CONFIDENCE_HIGH
    if sample_count >= max(min_samples, SAMPLE_THRESHOLD_MEDIUM):
        return CONFIDENCE_MEDIUM
    return CONFIDENCE_LOW


def min_samples_arg(value: str) -> int:
    """argparse ``type=`` for --min-samples (#2941): an integer of at least
    SAMPLE_THRESHOLD_MEDIUM. The confidence floors cannot be lowered, so a
    smaller value used to be accepted and silently change nothing."""
    try:
        n = int(value)
    except ValueError:
        raise argparse.ArgumentTypeError(f"not an integer: {value!r}") from None
    if n < SAMPLE_THRESHOLD_MEDIUM:
        raise argparse.ArgumentTypeError(
            f"must be at least {SAMPLE_THRESHOLD_MEDIUM} (the MEDIUM floor): {value!r}")
    return n


# ---------------------------------------------------------------------------
# Recommendation logic
# ---------------------------------------------------------------------------
def is_reserved_key(key: str) -> bool:
    """Check if a key is a platform reserved key (not a threshold metric).

    Args:
        key: Configuration key name.

    Returns:
        True if the key is reserved.
    """
    # A retired one (`_namespaces`) is no threshold either.
    if key in VALID_RESERVED_KEYS or key in RETIRED_RESERVED_KEYS:
        return True
    for prefix in VALID_RESERVED_PREFIXES:
        if key.startswith(prefix):
            return True
    return False


def _decimals(current_value: Any) -> int:
    """Decimal places a recommendation keeps, following how current is
    written. 0 for an ``int`` or for a string with no '.' whose value is a
    whole number (``"80"``, ``"1e3"``). Anything else keeps the places its
    text is written to, at least 2: ``"0.8"`` → 2, ``"0.001"`` and ``"1e-3"``
    → 3, ``"1.5e2"`` → 2 (a '.' means the author wrote a decimal), and a
    non-string such as the float ``80.0`` or ``Decimal("1E+3")`` → 2.
    Judged on the value, not on a '.' alone: ``"1e-3"`` has none and is not
    a whole number. Callers pass a finite value the exporter reads: the
    number /metrics serves (#3990: an int when whole), which ``Decimal``
    accepts too."""
    if isinstance(current_value, int):
        return 0
    text = threshold_trim(str(current_value))
    if (isinstance(current_value, str) and '.' not in text
            and written_threshold_number(current_value).is_integer()):
        return 0
    exp = Decimal(text).as_tuple().exponent
    return max(2, -exp) if isinstance(exp, int) else 2


def _ceil_to(x: Any, places: int) -> Any:
    """Round ``x`` UP to ``places`` decimals (an int at 0), in decimal (a
    float ``2.2 * 0.5 * 100`` is 110.00000000000001 and would ceil to 1.11)."""
    d = (x if isinstance(x, Decimal) else Decimal(str(x))).quantize(
        Decimal(1).scaleb(-places), rounding=ROUND_CEILING)
    return int(d) if places == 0 else float(d)


#: Why a current threshold no number is read from is routed to manual review.
_UNREAD_CURRENT_REASON = (
    "the current value is not a number this tool reads as the exporter does (a finite decimal "
    "of at most 20 mantissa digits, e.g. not `1_000` or `0x1F`; a value with a `:severity` "
    "suffix is not read here either) — no recommendation can be made from it")


def _is_disable_word(value: Any) -> bool:
    """Whether *value* is written as one of the words that switch a key off
    (`_DISABLED_VALUES`, the exporter's own list — the threshold value
    matrix's `disable_words`), trimmed as the exporter trims, in ASCII
    letters of either case. Only to tell a switched-off key from an
    unreadable one in this tool's report: whether the exporter serves the
    key is the exporter's answer."""
    if not isinstance(value, str):
        return False
    word = threshold_trim(value)
    return word.isascii() and word.lower() in _DISABLED_VALUES


def recommend_threshold(
    key: str,
    current_value: Any,
    pcts: dict[str, float],
    sample_count: int,
    min_samples: int,
    values: Optional[list[float]] = None,
) -> KeyRecommendation:
    """Generate a threshold recommendation for one upper-bound (``>``) key.

    Strategy (#2964):
      - P95 <= 0 (judged unrounded): no recommendation. P95 = 0 need not mean
        idle — the reason carries the window max so the operator can tell.
      - P95 below current → tighten, but to no less than the floor
        ``max(P95, ceil(half of current), ceil(highest point <= current))``,
        capped at current: one round tightens at most 50%, and it starts no
        alert on any point the current value did not already fire on (one
        spike above current does not hold it up).
      - P95 above current → relax to P99, rounded UP (P95 would leave ~5% of
        points over; rounding to the nearest could land at or under current).
      - Rounding keeps current's style: an int for a whole number (``"1e3"``
        too), else current's own decimal places, at least 2 (``_decimals``).
      - current == 0 with P95 > 0 (#2997): no recommendation; ``force_manual``
        with ``delta_pct`` None (a change from 0 has no relative size). The
        reason names the observed P99 (and its round-up to current's
        precision when that differs) and the window max.
      - Delta < 5%: no change recommended (within noise margin).

    Args:
        key: Metric key name.
        current_value: Current threshold from config.
        pcts: Dict with p50, p95, p99 values (2-dp, as shown).
        sample_count: Number of data points.
        min_samples: Minimum sample threshold for confidence.
        values: The raw points ``pcts`` came from. Gives the unrounded
            P95 / P99 and the window max; without them the 2-dp ``pcts`` are
            used and the tighten floor is half of current alone.

    Returns:
        KeyRecommendation with recommended value and rationale.
    """
    confidence = grade_confidence(sample_count, min_samples)

    # The current threshold as the exporter reads it (#3457): `float()` also
    # reads `1_000`, ` ١٢٣ ` and `inf`, none of which the exporter serves —
    # a recommendation computed from one would be relative to a threshold
    # that is not in force.
    current_float = written_threshold_number(current_value)
    if current_float is None:
        # A key switched off is skipped, as it always was. Any other value no
        # number is read from goes to manual review (`force_manual`), so the
        # governance run lists it: before #3457 `float()` read `1_000` and
        # recommended from it, and a key that silently stops being
        # recommended for is the failure this tool exists to surface.
        unread = not _is_disable_word(current_value)
        return KeyRecommendation(
            key=key,
            current_value=current_value,
            p50=pcts.get("p50"),
            p95=pcts.get("p95"),
            p99=pcts.get("p99"),
            confidence=confidence,
            sample_count=sample_count,
            reason="non-numeric current value, manual review needed",
            force_manual=unread,
            guardrail_reason=_UNREAD_CURRENT_REASON if unread else "",
        )
    # YAML .inf / .nan parse, but no arithmetic below can work with them.
    if not math.isfinite(current_float):
        return KeyRecommendation(
            key=key,
            current_value=current_value,
            p50=pcts.get("p50"),
            p95=pcts.get("p95"),
            p99=pcts.get("p99"),
            confidence=confidence,
            sample_count=sample_count,
            reason="non-finite current value — manual review needed",
        )

    clean = sorted(v for v in values if math.isfinite(v)) if values else []
    if clean:
        p95 = percentile(clean, PERCENTILES["p95"])
        p99 = percentile(clean, PERCENTILES["p99"])
    else:
        p95 = pcts.get("p95", current_float)
        p99 = pcts.get("p99", p95)

    if p95 <= 0:
        seen = (f" (max in window {_format_threshold_value(clean[-1])})"
                if clean else "")
        return KeyRecommendation(
            key=key,
            current_value=current_value,
            p50=pcts.get("p50"),
            p95=pcts.get("p95"),
            p99=pcts.get("p99"),
            confidence=confidence,
            sample_count=sample_count,
            reason=f"P95 is non-positive{seen} — no recommendation",
        )

    places = _decimals(current_value)

    if current_float == 0:
        # #2997: a 0 threshold fires on any positive value and is often meant
        # (kafka_under_replicated_partitions "should be 0"). A change relative
        # to 0 is undefined, so no value is proposed: the key goes to govern's
        # manual-review section rather than vanishing into "skipped".
        # delta_pct stays None — govern tags a number with the lower-bound
        # "% miss". P99 is also shown rounded UP in current's format, as a
        # relax would be — named as such, since it can exceed the max. The
        # confidence stays the sample-count grade (not used for gating here).
        raw, up = f"{p99:.6g}", _format_threshold_value(_ceil_to(p99, places))
        shown = raw if raw == up else f"{raw} (rounded up to current's precision: {up})"
        seen = f", max {_format_threshold_value(clean[-1])}" if clean else ""
        why = ("current threshold is 0 (fires on any positive value) — manual "
               f"review; observed P99 {shown}{seen}")
        return KeyRecommendation(
            key=key,
            current_value=current_value,
            p50=pcts.get("p50"),
            p95=pcts.get("p95"),
            p99=pcts.get("p99"),
            confidence=confidence,
            sample_count=sample_count,
            reason=why,
            force_manual=True,
            guardrail_reason=why,
        )

    def _round(x: float) -> Any:
        return round(x) if places == 0 else round(x, places)

    floored = ""
    if p95 > current_float:
        # Up, never to the nearest: rounding P99 to current's precision could
        # land at or under current (0.001 → 0.0 was a "-100% relax").
        target = _ceil_to(p99, places)
        reason_prefix = "relaxed to P99"
        if target <= current_float:
            # Defence only (ceil keeps target >= P99 > current): a relax
            # must never come out as a decrease.
            target = current_float
    else:
        target = _round(p95)
        reason_prefix = "recommended at P95"
        if p95 < current_float:
            half = _ceil_to(Decimal(str(current_float)) * Decimal("0.5"), places)
            holds = {("one round tightens at most 50% (half of current, rounded up, "
                      f"is {_format_threshold_value(half)})"): half}
            below = [v for v in clean if v <= current_float]
            if below:
                top = _ceil_to(below[-1], places)
                holds[f"highest in-window value at or below current is "
                      f"{_format_threshold_value(below[-1])} — no new firing"] = top
            floor = max(holds.values())
            if floor > target:
                cap = (int(current_float) if places == 0 and current_float.is_integer()
                       else current_float)
                target = min(floor, cap)
                reason_prefix = (f"tighten floored at {_format_threshold_value(target)} above "
                                 f"P95 {p95:.6g}")
                floored = ": " + "; ".join(w for w, v in holds.items() if v == floor)

    if target <= 0:
        # Defence only: every branch above keeps target > 0 once P95 > 0.
        return KeyRecommendation(
            key=key, current_value=current_value, p50=pcts.get("p50"),
            p95=pcts.get("p95"), p99=pcts.get("p99"), confidence=confidence,
            sample_count=sample_count,
            reason=(f"recommended value {_format_threshold_value(target)} "
                    "is non-positive — no recommendation"),
        )

    # Calculate delta (current is non-zero here: 0 returned above)
    delta_pct = round(((target - current_float) / current_float) * 100, 1)

    # Skip if delta is within noise margin
    if abs(delta_pct) < 5.0:
        reason = "within 5% margin, no change needed"
    elif confidence == CONFIDENCE_LOW:
        reason = f"{reason_prefix} (low confidence — insufficient samples){floored}"
    else:
        direction = "increase" if delta_pct > 0 else "decrease"
        reason = f"{reason_prefix} ({direction} {abs(delta_pct):.1f}%){floored}"

    return KeyRecommendation(
        key=key,
        current_value=current_value,
        p50=pcts.get("p50"),
        p95=pcts.get("p95"),
        p99=pcts.get("p99"),
        recommended=target,
        delta_pct=delta_pct,
        confidence=confidence,
        sample_count=sample_count,
        reason=reason,
    )


# ---------------------------------------------------------------------------
# #916 Item A — lower-bound (percentile-lower) recommendation engine
# ---------------------------------------------------------------------------
def _median_upper(values: list[float]) -> float:
    """Median with the UPPER-middle element on an even count.

    ``statistics.median`` averages the two middle values; here the estimand is a
    conservative floor and the daily-P5 series can be contaminated DOWNWARD by an
    outage echo, so on a tie we take the higher of the two middles (more robust
    against downward pollution). ``sorted[n // 2]`` is the upper-middle for even n
    and the exact median for odd n.
    """
    s = sorted(values)
    return s[len(s) // 2]


def _force_manual(
    key: str, current_value: Any, why: str, *,
    sample_count: int = 0, delta_pct: Optional[float] = None,
    p05: Optional[float] = None,
) -> "KeyRecommendation":
    """A lower-bound recommendation that a guardrail routed to manual review."""
    return KeyRecommendation(
        key=key, current_value=current_value, recommended=None,
        delta_pct=delta_pct, sample_count=sample_count, p95=p05,
        confidence=grade_confidence(sample_count, SAMPLE_THRESHOLD_MEDIUM),
        reason=f"lower-bound floor → manual review: {why}",
        force_manual=True, guardrail_reason=why,
    )


def recommend_threshold_lower(
    key: str,
    current_value: Any,
    samples_ts: list[tuple[float, float]],
    min_samples: int,
) -> KeyRecommendation:
    """Recommend a lower-bound (floor) threshold from a timestamped P5 series.

    Domain: a ratio-space floor in (0,1) (hit-ratio / availability). Guardrails
    run in order, ALL evaluated against the final 4-dp-floored target:

      guard 0 (domain, first): a non-numeric current (incl. the legal conf.d
        "disable") or a current / candidate outside the open interval (0,1) →
        force_manual (never divide-by-zero on current==1.0).
      estimator (anti-contamination): bucket by COMPLETE UTC day (drop the two
        partial boundary days); a day needs ≥MIN_POINTS_PER_DAY points to count;
        ``daily = median(valid days' daily-P5)`` (robust to a few polluted days)
        and ``pooled = P5(all samples)`` (sees the whole low tail);
        ``candidate = min(daily, pooled)``.
      precision: 4-dp ROUND_FLOOR (floor so rounding never loosens the floor).
      metric: complement (miss-rate) space — m_c=1-current, m_t=1-target,
        rho=m_t/m_c, delta_pct=(rho-1)*100.
      guard order (blocker): relaxation BEFORE margin, else a sub-10% loosen
        slips through as "no change"; divergence AFTER relaxation so a DEEP
        trough is claimed by relaxation and the SHALLOW (above-current) trough by
        divergence:
        1. sample gate → force_manual.
        2. relaxation (rho>1 → target below current) → force_manual, no exemption.
        3. divergence: (1-pooled) >= K*(1-daily) → force_manual (a recurring
           trough the daily median smooths over sits in the pooled low tail;
           auto-tightening would false-alarm on it each cycle). A transient
           outage (<5% of samples) leaves pooled ≈ daily so it does not trip.
        4. clamp: m_t < 0.25*m_c → target = 1 - 0.25*m_c, re-floor.
        5. margin (tighten side only): |rho-1| < 0.10 → recommended=None.
        6. tighten → auto-exportable.
    """
    # guard 0 — non-numeric current (e.g. "disable"): reuse the upper-bound early
    # exit, but as force_manual so it surfaces in the govern manual-review section.
    current_float = written_threshold_number(current_value)  # the exporter's reading (#3457)
    if current_float is None:
        return _force_manual(
            key, current_value,
            "non-numeric current threshold (e.g. 'disable') — manual review",
        )
    total = len(samples_ts)
    confidence = grade_confidence(total, min_samples)

    # guard 0 — current must be a ratio strictly inside (0,1); current==1.0 would
    # divide by zero in miss-rate space and 95 means the units are wrong.
    if not (0.0 < current_float < 1.0):
        return _force_manual(
            key, current_value,
            "current threshold outside ratio domain (0,1) — check units",
            sample_count=total,
        )

    # estimator — bucket by COMPLETE UTC day.
    by_day: dict[Any, list[float]] = {}
    for ts, val in samples_ts:
        day = datetime.fromtimestamp(ts, tz=timezone.utc).date()
        by_day.setdefault(day, []).append(val)
    boundary = {min(by_day), max(by_day)} if by_day else set()
    full_days = [d for d in by_day if d not in boundary]           # partials dropped
    valid_days = [d for d in full_days if len(by_day[d]) >= MIN_POINTS_PER_DAY]

    # guard 1 — sample gate (a distinct message when the LOOKBACK itself is short).
    if len(full_days) < MIN_VALID_DAYS:
        return _force_manual(
            key, current_value, "lookback < 5 full UTC days",
            sample_count=total,
        )
    if len(valid_days) < MIN_VALID_DAYS or total < MIN_TOTAL_SAMPLES:
        return _force_manual(
            key, current_value, "insufficient samples for extreme percentile",
            sample_count=total,
        )

    all_values = [v for _, v in samples_ts]
    daily = _median_upper([percentile(sorted(by_day[d]), LOWER_PERCENTILE)
                           for d in valid_days])
    pooled = percentile(sorted(all_values), LOWER_PERCENTILE)
    candidate = min(daily, pooled)

    # guard 0 (candidate) — a floor recommendation must itself stay in (0,1].
    if not (0.0 < candidate <= 1.0):
        return _force_manual(
            key, current_value,
            "computed floor outside ratio domain (0,1] — check units",
            sample_count=total, p05=round(candidate, 4),
        )

    def _floor4(x: float) -> float:
        return float(Decimal(str(x)).quantize(Decimal("0.0001"), rounding=ROUND_FLOOR))

    target = _floor4(candidate)
    m_c = 1.0 - current_float
    m_t = 1.0 - target
    rho = m_t / m_c
    delta_pct = round((rho - 1.0) * 100.0, 1)

    # guard 2 — relaxation (lowering the floor) has NO magnitude exemption: a
    # sub-10% loosen would otherwise ride the govern loop into an auto floor-drop.
    if rho > 1.0:
        return _force_manual(
            key, current_value,
            "would relax the floor (lower it) — miss-rate rises; manual review",
            sample_count=total, delta_pct=delta_pct, p05=target,
        )

    # guard 2.5 — estimator DIVERGENCE (real, not just an min()): the pooled-P5's
    # miss-rate materially exceeds the daily-median-P5's, i.e. a recurring trough
    # the daily median smooths over is hiding in the pooled low tail. Here
    # candidate>current (tighten side — a DEEP trough already fell to relaxation
    # above), so without this gate the engine would auto-tighten to a floor the
    # trough breaches every cycle (a weekly false page). Compared against `daily`
    # (NOT current), so it fires on the SHALLOW above-current trough the min()
    # alone silently tightened. A transient outage (<5% of samples) leaves
    # pooled ≈ daily → ratio ≈ 1 < K → does not trip.
    if (1.0 - pooled) >= LOWER_DIVERGENCE_K * (1.0 - daily):
        return _force_manual(
            key, current_value,
            "daily-P5 and pooled-P5 diverge (recurring trough) — manual review",
            sample_count=total, delta_pct=delta_pct, p05=target,
        )

    # guard 3 — clamp: never tighten tolerated miss-rate below 25% of current
    # (a P5 that collapses to ~0 miss usually means a quiet week, not a safe
    # floor at ~1.0). Re-floor because 1 - 0.25*m_c need not be 4-dp exact.
    if m_t < LOWER_CLAMP_FRACTION * m_c:
        target = _floor4(1.0 - LOWER_CLAMP_FRACTION * m_c)
        m_t = 1.0 - target
        rho = m_t / m_c
        delta_pct = round((rho - 1.0) * 100.0, 1)

    # guard 4 — within-margin (tighten side): recommended=None so _exportable
    # rejects it structurally (a reason string alone would still export).
    if abs(rho - 1.0) < LOWER_MARGIN:
        return KeyRecommendation(
            key=key, current_value=current_value, recommended=None,
            delta_pct=delta_pct, sample_count=total, p95=target,
            confidence=confidence,
            reason=f"within {int(LOWER_MARGIN*100)}% {_MISS_RATE_MARKER} margin, no change needed",
        )

    # guard 5 — tighten (raise the floor): auto-exportable.
    return KeyRecommendation(
        key=key, current_value=current_value, recommended=target,
        delta_pct=delta_pct, sample_count=total, p95=target,
        confidence=confidence,
        reason=(f"lower-bound P5 floor → tighten (raise floor); "
                f"{_MISS_RATE_MARKER} {delta_pct:+.1f}%"),
    )


# ---------------------------------------------------------------------------
# Prometheus query helpers
# ---------------------------------------------------------------------------
def build_metric_query(observed_series: str, tenant: str, lookback: str) -> str:
    """Build a PromQL range query for an OBSERVED-workload recording rule.

    #719: recommendations must come from the observed workload series that the
    threshold is actually compared against in the rule-pack alert (e.g.
    ``tenant:mysql_connection_usage:percent``), NOT from ``user_threshold`` — that
    metric is the operator-CONFIGURED threshold value (collector.go: a gauge of
    ``ResolvedThreshold.Value``), so querying it gave an echo chamber
    (recommending future settings from past settings). It was also broken in
    prod: ``user_threshold`` has no ``key`` label (its labels are
    ``{tenant, metric, component, severity}``), so ``{key="..."}`` matched
    nothing and every key returned "no data points".

    The observed recording rule is, by construction, in the same unit/topology as
    the threshold (the alert compares them directly), so P95(observed) is a
    directly-usable threshold value — no unit conversion needed.

    Args:
        observed_series: Observed recording-rule series name (from the
            #719 observed-map), e.g. ``tenant:mysql_connection_usage:percent``.
        tenant: Tenant identifier.
        lookback: Lookback duration (e.g., '7d').

    Returns:
        PromQL range-query string.
    """
    # Escape the tenant for a PromQL string label value (backslash first, then
    # double-quote) so a tenant id containing " or \ can't break out of the
    # selector or produce invalid PromQL.
    safe_tenant = tenant.replace("\\", "\\\\").replace('"', '\\"')
    return f'{observed_series}{{tenant="{safe_tenant}"}}[{lookback}]'


def query_prometheus_range_rows(
    prometheus_url: str,
    promql: str,
    *,
    timeout: int = 30,
) -> "list[tuple[dict[str, Any], list[tuple[float, float]], tuple[float, float]]]":
    """The series a range-vector PromQL selects, one ``(labels, samples,
    span)`` per row: its label set, its finite ``(ts, value)`` samples, and
    the ``(first, last)`` timestamps of ALL its float samples — a row that
    is NaN throughout still occupies its time range, which is what tells
    two rows of one cluster at the same time from one after the other.

    Row by row, never one list (#1200): a tenant's observed series has one
    row per cluster, and samples of two rows put together describe neither.
    The lower-bound engine (#916) buckets samples by UTC day to compute a
    daily-P5, and the upper-bound path counts the UTC hours its samples cover
    (#2941), so both need ``(ts, value)`` pairs.

    NaN/Inf are left out (parity with ``compute_percentiles``): a hit-ratio
    recording rule can emit ``NaN`` while idle (0/0), and an unfiltered NaN would
    sort to an arbitrary index and yield a silently-wrong percentile. A
    series left with no finite sample is still a row here (an idle cluster
    is a cluster); a row with no float sample at all (a native-histogram
    one) is not a series of the alert's and is left out. A filtered series
    that ends up too thin then hits the engine's own sample gate.

    Raises ``QueryError`` (#3133) when the query was not answered — no
    connection, an HTTP error, an ``error`` status, or a body that is not a
    matrix of readable samples. It used to come back as ``([], err)`` and the
    key as a ``query error`` reason in a run that exited 0.
    """
    rows = prometheus_instant(prometheus_url, promql, timeout=timeout,
                              result_type="matrix")
    out = []
    for row in rows:
        stamps = [ts for ts, _ in row_samples(row)]
        if stamps:
            out.append((row.get("metric") if isinstance(row.get("metric"), dict) else {},
                        finite_row_samples(row)[0], (min(stamps), max(stamps))))
    return out


#: The samples one batched range query may hold (`RangeBatches`). The
#: client parses an answer whole, and its cost is linear in samples:
#: measured (#4764) at about 350 bytes of peak memory and 1.6 µs a sample
#: (1M samples: 340 MB, 1.6 s; 4M: 1.3 GB, 6.2 s), while a request's fixed
#: cost is small beside that — so a smaller budget costs little time and
#: bounds the memory. A tenant whose own rows hold more is asked alone,
#: as it always was.
RANGE_SAMPLE_BUDGET = 1_000_000

#: The longest a batched query may be once URL-encoded: it is sent in the
#: request line of a GET, which common front proxies cap at 8 KiB (nginx
#: ``large_client_header_buffers``, Apache ``LimitRequestLine``). Tenants
#: with few samples would otherwise fill one batch with as many names as
#: the sample budget lets in.
BATCH_QUERY_BYTES = 6000

#: The tenant ids a batched query names in a regex matcher as they are:
#: no character of them is special to RE2 but `.`, escaped. Any other id is
#: asked on its own query, never through an escaping this file would have to
#: get right.
_PLAIN_TENANT = re.compile(r"[A-Za-z0-9_.:-]+")


def _batch_query(series: str, tenants: "list[str]", lookback: str) -> str:
    """The range query that reads *series* for every one of *tenants*."""
    # `.` → `\.` for RE2, its backslash doubled for the PromQL string.
    alternatives = "|".join(t.replace(".", "\\\\.") for t in tenants)
    return f'{series}{{tenant=~"{alternatives}"}}[{lookback}]'


def _query_bytes(promql: str) -> int:
    return len(urllib.parse.urlencode({"query": promql}))


def stops_the_run(exc: QueryError) -> bool:
    """Whether a failed query means Prometheus is not answering, so no
    later query of the run is asked (`RangeBatches`): no reply at all (the
    connection failed or timed out), or a 5xx — the server, or a proxy in
    front of it, could not serve. An answer that names the query's own
    fault (a 4xx, a body that is not what it asked for) stops nothing."""
    return exc.no_reply or (exc.http_status or 0) >= 500


class RangeBatches:
    """The run's reads of Prometheus (W4, #4764): batched, and stopped
    once Prometheus stops answering.

    *planned* is every ``(tenant, query)`` the run will make, each query
    `build_metric_query(series, tenant, lookback)` — as a dry run names
    them. For a series planned for more than one tenant, one preflight
    ``sum by (tenant) (count_over_time(series[lookback]))`` gives each
    tenant's samples, and the tenants, in name order, are packed into
    batches (``series{tenant=~"a|b"}[lookback]``) that hold at most
    `RANGE_SAMPLE_BUDGET` samples and `BATCH_QUERY_BYTES` of query. A batch
    is read when the first of its queries is taken; its rows are split by
    each row's `tenant` label, and each query's rows are held only until
    the run has taken them as often as it planned to — so at most one batch
    per series is held at once.

    ⛔ Fetching only: each key is still measured on its own tenant's rows,
    client-side, by the same engine — a server-side `quantile_over_time`
    would sort NaN in among the values, where the engine leaves non-finite
    samples out first (an idle hit-ratio is 0/0). A query is asked on its
    own, as before, when it was not planned, is alone in its batch, or its
    batch failed or held a row that names no tenant of the batch; a failed
    preflight leaves each tenant of its series alone.

    Once any query fails in a way `stops_the_run`, no further query is
    asked: each key still to be measured gets a `QueryError` naming that
    failure, without waiting out its own timeout."""

    def __init__(self, prometheus_url: Optional[str],
                 planned: "list[tuple[str, str]]", lookback: str) -> None:
        self._url, self._lookback = prometheus_url, lookback
        self._stopped: Optional[str] = None
        self._uses: "dict[str, int]" = {}
        by_series: "dict[str, dict[str, str]]" = {}
        for tenant, promql in planned:
            suffix = build_metric_query("", tenant, lookback)
            if promql.endswith(suffix) and _PLAIN_TENANT.fullmatch(tenant):
                by_series.setdefault(promql[:-len(suffix)], {})[tenant] = promql
                self._uses[promql] = self._uses.get(promql, 0) + 1
        #: query → (series, its batch's (tenant, query) pairs), until read.
        self._batch_of: "dict[str, tuple[str, tuple[tuple[str, str], ...]]]" = {}
        for series, queries in by_series.items():
            if len(queries) < 2:
                continue
            counts = self._counts(series)
            if counts is None:
                continue
            for batch in self._pack(series, sorted(queries), counts):
                if len(batch) > 1:
                    pairs = tuple((t, queries[t]) for t in batch)
                    self._batch_of.update((q, (series, pairs)) for _t, q in pairs)
        self._rows: "dict[str, list]" = {}

    def _ask(self, promql: str, ask):
        if self._stopped is not None:
            raise QueryError(f"not asked: Prometheus stopped answering earlier "
                             f"in this run ({self._stopped})")
        try:
            return ask(promql)
        except QueryError as exc:
            if stops_the_run(exc):
                self._stopped = str(exc)[:120]
            raise

    def _counts(self, series: str) -> "Optional[dict[str, float]]":
        """Each tenant's samples of *series* over the lookback (a tenant
        with none is absent), or None when the preflight failed."""
        promql = f"sum by (tenant) (count_over_time({series}[{self._lookback}]))"
        try:
            rows = self._ask(promql, lambda q: prometheus_instant(self._url, q))
        except QueryError:
            return None
        counts: "dict[str, float]" = {}
        for row in rows:
            tenant = (row.get("metric") or {}).get("tenant")
            value = vector_sample(row)
            if value is None or not math.isfinite(value):
                return None
            if tenant is not None:  # rows of no tenant are no batch's
                if not isinstance(tenant, str):  # not a label value: sizes nothing
                    return None
                counts[tenant] = value
        return counts

    def _pack(self, series: str, tenants: "list[str]",
              counts: "dict[str, float]") -> "Iterator[list[str]]":
        """*tenants*, in order, cut into batches within both budgets."""
        batch: "list[str]" = []
        held = 0.0
        for tenant in tenants:
            n = counts.get(tenant, 0.0)
            if batch and (held + n > RANGE_SAMPLE_BUDGET or _query_bytes(
                    _batch_query(series, batch + [tenant], self._lookback)) > BATCH_QUERY_BYTES):
                yield batch
                batch, held = [], 0.0
            batch.append(tenant)
            held += n
        if batch:
            yield batch

    def _read(self, series: str, batch: "tuple[tuple[str, str], ...]") -> None:
        for _t, q in batch:
            self._batch_of.pop(q, None)
        try:
            rows = self._ask(
                _batch_query(series, [t for t, _q in batch], self._lookback),
                lambda q: query_prometheus_range_rows(self._url, q))
        except QueryError:
            return
        split: "dict[str, list]" = {t: [] for t, _q in batch}
        for row in rows:
            tenant = row[0].get("tenant") if isinstance(row, tuple) and row else None
            if not isinstance(tenant, str) or tenant not in split:
                return
            split[tenant].append(row)
        self._rows.update((q, split[t]) for t, q in batch)

    def take(self, promql: str) -> "Optional[list]":
        """*promql*'s rows from its batch, or None: ask it (`rows`)."""
        if promql in self._batch_of:
            self._read(*self._batch_of[promql])
        rows = self._rows.get(promql)
        if rows is not None:
            self._uses[promql] -= 1
            if not self._uses[promql]:
                del self._rows[promql]
        return rows

    def rows(self, promql: str) -> list:
        """*promql*'s rows: from its batch, else asked on its own — or
        `QueryError`, also when the run has stopped asking."""
        rows = self.take(promql)
        if rows is None:
            rows = self._ask(promql, lambda q: query_prometheus_range_rows(self._url, q))
        return rows


# ---------------------------------------------------------------------------
# Orchestration
# ---------------------------------------------------------------------------
def analyze_tenant(
    tenant_name: str,
    tenant_config: dict[str, Any],
    *,
    prometheus_url: Optional[str] = None,
    lookback: str = "7d",
    min_samples: int = 100,
    dry_run: bool = False,
    observed_map: Optional[dict[str, Any]] = None,
    key_sources: Optional[dict[str, KeySource]] = None,
    spellings: Optional[KeySpellings] = None,
    source_file: str = "",
    not_served: Optional[dict[str, NotServedKey]] = None,
    served_day: Optional[dict[str, KeySchedule]] = None,
    ungathered: "tuple[UngatheredPart, ...]" = (),
    range_rows: "Optional[RangeBatches]" = None,
) -> TenantRecommendation:
    """Analyze one tenant and generate threshold recommendations.

    #719: each threshold key is mapped (via the observed-map) to the OBSERVED
    workload recording rule the alert compares it against. Keys that are
    unmapped / lower-bound / unsupported-scope / needs-review are SKIPPED with an
    explicit reason (fail-loud) rather than producing a bogus or echo-chamber
    recommendation.

    #2116: a key whose `key_sources` layer is not "tenant" is inherited and
    goes to `inherited`: listed with its current value and source file only —
    no Prometheus query, no recommended value (a change to it belongs in the
    file that owns it, not in this tenant's). A key written in a retired spelling
    is looked up in the observed-map by its canonical spelling (the
    exporter's rule, `da-guard key-spellings`, #3556) and keeps the written
    one in `key`.

    Args:
        tenant_name: Tenant identifier.
        tenant_config: The tenant's config, written plus inherited
            (`da-guard effective`'s `effective_config`).
        prometheus_url: Prometheus base URL (required unless dry_run).
        lookback: Lookback period for historical data.
        min_samples: Minimum sample count for confidence.
        dry_run: Only generate PromQL queries, don't execute.
        observed_map: conf.d-key -> observed-series map (loads default if None).
        key_sources: `{key: KeySource}` from `da-guard effective`; None reads
            every key as the tenant's own.
        spellings: `key_spellings` answers covering this tenant's keys; None
            asks da-guard for them.
        source_file: the tenant's own file, relative to the config dir.
        not_served: `da-guard effective`'s `not_served` for the tenant:
            named in the reason of a key served at no minute (#3990).
        served_day: the tenant's schedules (`load_served_schedules`): a
            tenant-own key is compared relative to what /metrics serves for
            it over the whole day (`_served_current`), never to its written
            text. None compares the written value (a caller without them).
        ungathered: the parts of the day /metrics cannot be gathered in
            (`ServedSchedules.ungathered`), named in that reason too.
        range_rows: the run's batched reads (`RangeBatches`); a query
            they do not answer is asked.

    Returns:
        TenantRecommendation with per-key results.
    """
    if observed_map is None:
        observed_map = observed_map_lib.load_observed_map()

    report = TenantRecommendation(tenant=tenant_name, source_file=source_file)
    if spellings is None:
        spellings = key_spellings(_spelling_queries(tenant_config))

    for key, current_value in sorted(tenant_config.items()):
        src = (key_sources or {}).get(key)
        layer = src.layer if src is not None else "tenant"
        # Reserved keys are not thresholds; an inherited `_` key may also be a
        # platform-level one merged from a root file (e.g. `_policies`).
        if is_reserved_key(key) or (layer != "tenant" and key.startswith("_")):
            continue
        canonical = spellings.canonical(key)
        if layer != "tenant":
            report.inherited.append(KeyRecommendation(
                key=key, current_value=current_value, reason=_INHERITED_REASON,
                confidence=CONFIDENCE_NOT_QUERIED,
                source_layer=layer, source_file=src.file if src is not None else "",
                canonical_key=canonical if canonical != key else ""))
            continue
        served = None
        if served_day is not None and not _is_disable_word(current_value):
            name = _served_name(key, spellings)
            served = _served_current(name, current_value, served_day.get(name),
                                     (not_served or {}).get(key), ungathered)
        rec = _recommend_key(
            tenant_name, key, current_value,
            observed_map.get(canonical),
            prometheus_url=prometheus_url, lookback=lookback,
            min_samples=min_samples,
            dry_run=dry_run, served=served, range_rows=range_rows,
        )
        rec.source_file = src.file if src is not None else source_file
        rec.canonical_key = canonical if canonical != key else ""
        # An actionable recommendation (upper or lower) counts as a change; a
        # within-margin / force_manual / skipped key does not (_exportable is the
        # single source of truth — a lower within-margin has recommended=None).
        # #2969: a LOW one past the margin is counted apart, never as a change.
        if _exportable(rec):
            report.recommended_changes += 1
        elif _low_confidence_change(rec):
            report.low_confidence_changes += 1
        report.keys.append(rec)

    report.total_keys = len(report.keys)
    return report


_INHERITED_REASON = ("inherited — listed only, not queried: change it in the file that "
                     "owns it")



def _spelling_queries(config: dict[str, Any]) -> "Iterator[str]":
    """The keys `key-spellings` is asked for: every threshold key as
    written and, for a dimensional one, its base — `_served_name` spells
    the base alone (#3990)."""
    for k in config:
        if not is_reserved_key(k):
            yield k
            if "{" in k:
                yield k.partition("{")[0]


def _served_name(key: str, spellings: KeySpellings) -> str:
    """The name served-values keys `key`'s schedule by: the base in the
    exporter's canonical spelling (#1231, asked of da-guard), the dimension
    part as written."""
    base, sep, rest = key.partition("{")
    return spellings.canonical(base) + sep + rest


def _served_current(
    name: str, written: Any, schedule: Optional[KeySchedule], unserved: Optional[NotServedKey],
    ungathered: "tuple[UngatheredPart, ...]",
) -> "tuple[Optional[float], str]":
    """The value a tenant-own key is compared at, as the exporter serves it
    over the whole UTC day (`da-guard served-values --schedules-only`,
    #3990), or why there is none to recommend relative to — (None, why).

    One value: every served part of the day serves the same value at the
    same severity, the key's own tier (`<key>_critical` critical, else
    warning; a `"70:critical"` written on a warning key is served at the
    other tier). A part serving nothing (a base switched off for a while, a
    part /metrics cannot be gathered in) does not count: the written value
    is the same there. Not recommended relative to: a value written as a
    schedule (the patch writes one flat value back, which would drop its
    windows), one with `expires:` (the served value turns at the expiry
    instant, and a flat value written back would never expire), more than
    one value or severity over the day, a key served at no minute."""
    if schedule is not None and schedule.expires is not None:
        return None, (f"time-boxed (expires: {schedule.expires}) — what is served depends on "
                      "whether it has expired, and a flat value written back would never expire")
    if isinstance(written, (dict, list)):
        return None, ("written as a schedule — a recommendation would be written back as one "
                      "flat value and drop its windows")
    served = [] if schedule is None else [seg for seg in schedule.segments if seg.value is not None]
    if not served:
        why = "served at no minute of the UTC day"
        if unserved is not None:
            why += f" ({unserved.reason}, {unserved.file})"
        if ungathered:
            why += ("; /metrics cannot be gathered "
                    + ", ".join(f"{p.start}-{p.end} UTC" for p in ungathered[:3])
                    + (f" (+{len(ungathered) - 3} more)" if len(ungathered) > 3 else ""))
        return None, why
    pairs = sorted({(seg.value, seg.severity) for seg in served}, key=str)
    if len(pairs) > 1:
        return None, ("served at more than one value or severity over the day: "
                      + ", ".join(f"{v:g} {sev}" for v, sev in pairs))
    value, severity = pairs[0]
    tier = "critical" if name.partition("{")[0].endswith("_critical") else "warning"
    if severity != tier:
        return None, (f"served at severity {severity}, not its tier ({tier}) — the {tier} alert "
                      "does not compare it")
    return value, ""


def _recommend_key(
    tenant_name: str,
    key: str,
    current_value: Any,
    entry: Optional[dict[str, Any]],
    *,
    prometheus_url: Optional[str],
    lookback: str,
    min_samples: int,
    dry_run: bool,
    served: "Optional[tuple[Optional[float], str]]" = None,
    range_rows: "Optional[RangeBatches]" = None,
) -> KeyRecommendation:
    """One key's recommendation (`entry` is its observed-map entry, None when
    unmapped). `served` is `_served_current`'s answer (#3990): the value the
    recommendation is computed relative to — `current_value` stays the
    written one, for the reader — or why there is none, which routes the
    key to manual review unqueried. None: `current_value` is compared as
    written (a switched-off key, which is skipped)."""
    # #719: resolve the observed-workload series this threshold is compared
    # against. fail-loud skip when there is no usable mapping.
    if entry is None:
        return KeyRecommendation(
            key=key,
            current_value=current_value,
            reason="no observed-load mapping for this key — not in observed-map (skipped)",
        )
    observed_series, skip_reason = observed_map_lib.resolve_observed(entry)
    if skip_reason:
        return KeyRecommendation(
            key=key,
            current_value=current_value,
            reason=f"skipped: {skip_reason}",
        )
    promql = build_metric_query(observed_series, tenant_name, lookback)

    compared = current_value
    served_differs = False
    if served is not None:
        value, why = served
        if value is None:
            return KeyRecommendation(key=key, current_value=current_value,
                                     reason=f"manual review: {why}",
                                     force_manual=True, guardrail_reason=why)
        # The exporter's number; a whole one as an int, so the
        # recommendation stays whole (`_decimals`). Named in the reason when
        # it is not spelled as written (`"abc"` served its fallback, `"1e3"`).
        compared = int(value) if float(value).is_integer() else value
        served_differs = str(compared) != str(current_value).strip()

    if dry_run:
        return KeyRecommendation(
            key=key,
            current_value=current_value,
            reason="dry-run: query not executed",
            promql=promql,
        )

    rec = _query_key(key, compared, entry, promql,
                     prometheus_url=prometheus_url, min_samples=min_samples,
                     range_rows=range_rows)
    rec.promql = promql
    rec.queried = True
    if served is not None:
        rec.current_value, rec.served_value = current_value, served[0]
        if served_differs:
            rec.reason += f" — compared at {compared}, the value /metrics serves"
    return rec


def _measure(
    key: str,
    current_value: Any,
    direction: Any,
    pairs: "list[tuple[float, float]]",
    min_samples: int,
) -> KeyRecommendation:
    """One series' recommendation — the samples of ONE cluster (#1200) —
    routed by the alert's comparison direction (#916 Item A)."""
    if direction == "<":
        # Lower-bound floor path: timestamped samples → daily-bucket P5
        # engine (never the upper-bound percentile logic).
        return recommend_threshold_lower(key, current_value, pairs, min_samples)
    # Upper-bound path. The timestamps give the hours covered the #2941
    # floor needs.
    values = [v for _, v in pairs]
    pcts = compute_percentiles(values)
    rec = recommend_threshold(
        key=key, current_value=current_value, pcts=pcts,
        sample_count=len(values), min_samples=min_samples,
        values=values,
    )
    hours = len({int(ts // 3600) for ts, _ in pairs})
    if (hours < MIN_UPPER_COVERAGE_HOURS and rec.confidence != CONFIDENCE_LOW
            and not rec.force_manual):
        # #2941: too little history for any recommendation to be
        # trusted; LOW keeps it out of threshold_govern's report.
        # #2997: a force_manual key has no recommendation to downgrade,
        # and its reason is the manual-review text govern shows.
        rec.confidence = CONFIDENCE_LOW
        rec.reason = (f"{rec.reason}; data in {hours} distinct hour(s) "
                      f"< {MIN_UPPER_COVERAGE_HOURS} → LOW")
    return rec


#: #1200: weakest first — a key's confidence is its least-measured cluster's.
_CONFIDENCE_ORDER = (CONFIDENCE_LOW, CONFIDENCE_MEDIUM, CONFIDENCE_HIGH)

#: What a not-measured outcome says wherever it is counted (#3133, #1200):
#: true of both causes.
NOT_MEASURED_CAUSES = ("the query failed or was not asked once Prometheus stopped answering, "
                       "or rows the da_cluster label does not tell apart")

#: A cluster's entry in `ClusteredKeyRecommendation.clusters` when its rows
#: could not be read as one series: nothing was measured there.
_NOT_MEASURED = "not measured"

#: #4618: the series answered, but every sample in the window is NaN / ±Inf.
#: Told apart from no series at all (`_NO_DATA`): that one is a mapping or a
#: recording rule to fix; this one an alert that compares a value that is
#: never a number (`NaN > t` is false in PromQL), which no threshold learned
#: from the window can answer — a key with no other sample goes to manual
#: review. A cluster's entry says only the first part: one such cluster does
#: not hold the key (#1200).
_NON_FINITE = "only non-finite samples (NaN / ±Inf) in the lookback window"
_NON_FINITE_MANUAL = (f"{_NON_FINITE} — the series exists but no threshold can be "
                      "learned from it; manual review")
_NO_DATA = "no data points found"


def _cluster_entry(cluster: str, rec: KeyRecommendation, measured: bool = True) -> dict[str, Any]:
    """One cluster's own measurement, as `ClusteredKeyRecommendation.clusters`
    lists it. `measured` is False for a cluster whose rows could not be read
    as one series (its `reason` says why)."""
    return {
        "da_cluster": cluster,
        "measured": measured,
        "sample_count": rec.sample_count,
        "p50": rec.p50, "p95": rec.p95, "p99": rec.p99,
        "recommended": rec.recommended,
        "delta_pct": rec.delta_pct,
        "confidence": rec.confidence,
        "force_manual": rec.force_manual,
        "reason": rec.reason,
    }


def _measure_cluster(
    key: str, current_value: Any, direction: Any,
    pairs: "list[tuple[float, float]]", min_samples: int, *, sampled: bool = True,
) -> KeyRecommendation:
    """`_measure` for one cluster among several: a cluster with no finite
    sample is listed as such — as `_NON_FINITE` when its rows have samples
    (*sampled*: every one NaN / ±Inf, #4618), else as no data — and a
    lower-bound cluster that reports a constant 0 says so (the engine's own
    words for it are about units, which an idle standby reporting 0 has
    nothing wrong with). Manual review for that one: there is no floor to
    learn from it."""
    if not pairs:
        return KeyRecommendation(key=key, current_value=current_value,
                                 confidence=CONFIDENCE_LOW, sample_count=0,
                                 reason=_NON_FINITE if sampled else _NO_DATA)
    rec = _measure(key, current_value, direction, pairs, min_samples)
    if direction == "<" and rec.force_manual and all(v == 0 for _, v in pairs):
        why = ("every sample is 0 (an idle cluster?) — no floor can be learned from it; "
               "manual review")
        rec.reason = f"lower-bound floor → manual review: {why}"
        rec.guardrail_reason = why
    return rec


def _new_firing(direction: Any, values: "list[float]", current: float, candidate: float) -> "list[float]":
    """The samples *candidate* fires on and *current* does not — where a
    series would start paging if the threshold moved to *candidate*."""
    if direction == "<":
        return [v for v in values if current <= v < candidate]
    return [v for v in values if candidate < v <= current]


def _fit_unrecommended(
    direction: Any, rec: KeyRecommendation, current_value: Any,
    samples: "dict[str, list[tuple[float, float]]]",
) -> "str | None":
    """Hold *rec* — the candidate, one cluster's own recommendation — to the
    samples of the clusters the engine recommended NO value for (*samples*:
    an idle standby with a drill in the window, a floor within margin). The
    engine had no say on those, so nothing vouches for the candidate there:
    it is adopted as it is only when it starts no firing on them. A cluster
    WITH a recommendation of its own is not held to this — the engine's own
    tolerance stands for it, as for a single cluster (a P5 floor has a
    twentieth of its own samples under it by construction), and taking the
    most conservative value covers it. Where the candidate would start
    firing:

    * an upper-bound value is raised to the highest sample at or below the
      current threshold among those clusters, rounded up in current's
      precision and capped at current — the engine's own no-new-firing floor
      (#2964), applied to the cluster the engine had no say on;
    * a lower-bound floor is not recommended at all (the engine never
      relaxes on its own, and there is no floor between the two that it
      vouches for).

    Changes *rec* in place — its own reason is kept (why it is LOW, say) and
    what was done is appended; returns the cluster that held it
    ("" is the one with no `da_cluster`), or None when none did."""
    current = written_threshold_number(current_value)
    held = {cluster: fired for cluster, pairs in samples.items()
            if (fired := _new_firing(direction, [v for _, v in pairs], current,
                                     rec.recommended))}
    if not held:
        return None
    if direction == "<":
        cluster = next(iter(held))
        rec.reason = (
            f"{rec.reason} — not recommended: a floor of "
            f"{_format_threshold_value(rec.recommended)} would "
            f"start firing in {safe_label(cluster_text(cluster))} ({len(held[cluster])} of its "
            f"samples are at or above current and below it)")
        rec.recommended, rec.delta_pct = None, None
        return cluster
    cluster = max(held, key=lambda c: max(held[c]))
    top = max(held[cluster])
    places = _decimals(current_value)
    cap = int(current) if places == 0 and current.is_integer() else current
    was, rec.recommended = rec.recommended, min(_ceil_to(top, places), cap)
    rec.delta_pct = round(((rec.recommended - current) / current) * 100, 1)
    why = (f"held at {_format_threshold_value(rec.recommended)} instead of "
           f"{_format_threshold_value(was)}: {safe_label(cluster_text(cluster))} has values "
           f"up to {_format_threshold_value(top)} at or below current — no new firing")
    if abs(rec.delta_pct) < 5.0:
        rec.reason = f"within 5% margin, no change needed — {rec.reason} — {why}"
    else:
        rec.reason = f"{rec.reason} — {why} (decrease {abs(rec.delta_pct):.1f}%)"
    return cluster


def _across_clusters(
    key: str, current_value: Any, direction: Any,
    groups: "dict[str, list[dict[str, Any]]]", min_samples: int,
) -> KeyRecommendation:
    """#1200 (ADR-401 §Contract item 3): the ONE recommendation of a key whose
    series answered more than one row (`groups`: `rows_by_cluster`). A
    threshold is one value per tenant while its alert fires per cluster, so
    the value has to be safe in every cluster — and safe, as both engines
    already treat it, is "starts no firing the current value does not": the
    upper-bound engine tightens no further than its no-new-firing floor and
    rounds a relax up; the lower-bound engine takes the lower of its two
    estimates, rounds down, and never relaxes on its own. In this order:

    0. a cluster that answered rows overlapping in time (`repeated_rows`)
       was not measured, and neither is the key: `query_error`, which ends
       the run partial at exit 2 (#3133) — never a recommendation from the
       rest. Rows of one cluster one after the other are one series, joined;
    1. a cluster routed to manual review (`force_manual`) routes the key;
    2. with no cluster recommending a value, the key has none (the first
       cluster's reason);
    3. else the candidate is the value that fires least among the clusters
       that recommend one — the HIGHEST for an upper-bound key, the LOWEST
       floor for a lower-bound one — which covers every cluster that
       recommends one. It is then held to the samples of the clusters with
       NO recommendation of their own (`_fit_unrecommended`): such a cluster
       (idle, no finite sample, within margin) does not block the key, only
       its samples can, by showing the candidate would start firing there.

    The result carries that cluster's own percentiles, sample count and
    delta (one series' numbers), names it in `conservative_cluster` and in
    the reason, and lists every cluster's own in `clusters`. Its confidence
    is the weakest among the clusters that have samples. Between equals the
    first cluster by name."""
    repeated = repeated_rows(groups, lambda row: row["span"])
    measured: "list[tuple[str, KeyRecommendation]]" = []
    samples: "dict[str, list[tuple[float, float]]]" = {}
    entries = []
    for cluster, rows in groups.items():
        if cluster in repeated:
            entries.append(_cluster_entry(cluster, KeyRecommendation(
                key=key, current_value=current_value, confidence=CONFIDENCE_NOT_QUERIED,
                reason=f"{_NOT_MEASURED}: {safe_label(repeated[cluster])}"), measured=False))
            continue
        samples[cluster] = [pair for row in in_time_order(rows, lambda row: row["span"])
                            for pair in row["pairs"]]
        rec = _measure_cluster(key, current_value, direction, samples[cluster], min_samples,
                               sampled=any(row["span"] for row in rows))
        measured.append((cluster, rec))
        entries.append(_cluster_entry(cluster, rec))

    def result(rec: KeyRecommendation, **more: Any) -> ClusteredKeyRecommendation:
        return ClusteredKeyRecommendation(
            **{f.name: getattr(rec, f.name) for f in fields(rec)},
            clusters=entries, direction="<" if direction == "<" else ">", **more)

    if repeated:
        why = "; ".join(f"{safe_label(cluster_text(c))}: {safe_label(w)}"
                        for c, w in repeated.items())
        return result(KeyRecommendation(key=key, current_value=current_value,
                                        reason=f"{_NOT_MEASURED}: {why}", query_error=why))

    manual = [m for m in measured if m[1].force_manual]
    numeric = [m for m in measured if m[1].recommended is not None]
    held = None
    if manual:
        (cluster, rec), why = manual[0], "needs manual review"
    elif not numeric:
        (cluster, rec), why = (next((m for m in measured if m[1].sample_count), measured[0]),
                               "no cluster has a value to recommend")
        if any(r.reason == _NON_FINITE for _, r in measured) and not any(
                r.sample_count for _, r in measured):
            # #4618: no cluster has a finite sample, and one has samples —
            # the single-series answer: manual review, never "no data".
            rec = replace(rec, reason=_NON_FINITE_MANUAL, force_manual=True,
                          guardrail_reason=_NON_FINITE_MANUAL)
            why = "no cluster has a finite sample"
    else:
        if direction == "<":
            (cluster, rec), why = min(numeric, key=lambda m: m[1].recommended), "lowest floor"
        else:
            (cluster, rec), why = max(numeric, key=lambda m: m[1].recommended), "highest value"
        rec = replace(rec)  # the cluster's own entry keeps its own numbers
        held = _fit_unrecommended(direction, rec, current_value, {
            c: samples[c] for c, r in measured if r.recommended is None})
    note = f"{safe_label(cluster_text(cluster))} of {len(groups)} clusters: {why}"
    sampled = [(c, r) for c, r in measured if r.sample_count]
    weakest = min((r.confidence for _, r in sampled), key=_CONFIDENCE_ORDER.index,
                  default=rec.confidence)
    if weakest != rec.confidence and not rec.force_manual:
        thin = next(c for c, r in sampled if r.confidence == weakest)
        note += f"; confidence {weakest} from {safe_label(cluster_text(thin))}"
        rec.confidence = weakest
    if rec.force_manual:
        rec = replace(rec, guardrail_reason=f"{rec.guardrail_reason or rec.reason} [{note}]")
    rec.reason = f"{rec.reason} [{note}]"
    return result(rec, conservative_cluster=cluster, held_by_cluster=held)


def _query_key(
    key: str,
    current_value: Any,
    entry: dict[str, Any],
    promql: str,
    *,
    prometheus_url: Optional[str],
    min_samples: int,
    range_rows: "Optional[RangeBatches]" = None,
) -> KeyRecommendation:
    """Query one key's observed series and grade it (#3617: every key that
    reaches here was queried; `_recommend_key` marks it so). *range_rows*:
    the run's batched reads — *promql*'s rows, when they hold them, are
    taken from there, not asked again."""
    # #916 Item A: route by comparison direction. A per-key try/except keeps
    # one tenant's bad value (e.g. a Decimal/parse blow-up) from sinking the
    # whole run — that key degrades to force_manual, the rest continue.
    direction = entry.get("direction")
    try:
        # Timestamped and finite-only (#2956: NaN / Inf are not data, and
        # counted they let 999 NaN + 1 point grade HIGH). One series per
        # cluster (#1200): each is measured on its own, never added up —
        # there is no path here that reads several rows as one series.
        series = []
        rows = (range_rows.rows(promql) if range_rows is not None
                else query_prometheus_range_rows(prometheus_url, promql))
        for row in rows:
            # (labels, samples[, span]); the span of a row given without one
            # is its samples'. Anything else — a flat list of samples among
            # them — is refused, never read as one series.
            if not (isinstance(row, tuple) and len(row) in (2, 3) and isinstance(row[0], dict)
                    and isinstance(row[1], list)):
                raise TypeError("a series must be (labels, samples): "
                                f"{type(row).__name__} given")
            stamps = [ts for ts, _ in row[1]]
            span = row[2] if len(row) == 3 else (min(stamps), max(stamps)) if stamps else None
            series.append({"metric": row[0], "pairs": row[1], "span": span})
        groups = rows_by_cluster(series)
        # Rows of ONE cluster that do not overlap in time are one series in
        # succession (a label changed inside the window): joined below, and
        # the answer is the one-series answer it always was.
        if len(groups) > 1 or repeated_rows(groups, lambda row: row["span"]):
            rec = _across_clusters(key, current_value, direction, groups, min_samples)
        else:
            pairs = [pair for row in in_time_order(series, lambda row: row["span"])
                     for pair in row["pairs"]]
            if not pairs:
                # #4618: a series whose samples are all NaN / ±Inf is not
                # "no data" — told apart, and routed to manual review.
                non_finite = any(row["span"] for row in series)
                why = _NON_FINITE_MANUAL if non_finite else _NO_DATA
                return KeyRecommendation(
                    key=key, current_value=current_value,
                    confidence=CONFIDENCE_LOW, sample_count=0,
                    reason=why, promql=promql, force_manual=non_finite,
                    guardrail_reason=why if non_finite else "",
                )
            rec = _measure(key, current_value, direction, pairs, min_samples)
    except QueryError as exc:
        # #3133: not measured — the key is reported as such and the run ends
        # partial at rc 2 (main), never as a reason in a run that exits 0.
        return KeyRecommendation(
            key=key, current_value=current_value,
            reason=f"query error: {str(exc)[:60]}", promql=promql,
            query_error=str(exc),
        )
    except Exception as exc:  # noqa: BLE001 — one bad value must not sink the run
        # Reason phrasing follows the key's own direction (an upper-bound key
        # blowing up must not be mislabelled "lower-bound floor").
        what = "lower-bound floor" if direction == "<" else "recommendation"
        return KeyRecommendation(
            key=key, current_value=current_value,
            reason=f"{what} → manual review: {str(exc)[:80]}",
            force_manual=True, guardrail_reason=str(exc)[:100], promql=promql,
        )
    return rec


def run_analysis(
    config_dir: str,
    *,
    prometheus_url: Optional[str] = None,
    tenant_filter: Optional[str] = None,
    lookback: str = "7d",
    min_samples: int = 100,
    dry_run: bool = False,
) -> list[TenantRecommendation]:
    """Run threshold analysis for all (or filtered) tenants.

    The tenants, each tenant's values (written plus inherited) and which file
    owns each key are `da-guard effective`'s (#2116): the config as tenant-api's
    /effective resolves it, so a key a tenant inherits is seen, and is told
    apart from a key its own file writes. A retired #1231 spelling is put
    in the canonical one by `da-guard key-spellings` (#3556). The same run's
    stderr and the files it takes no tenant from are printed to stderr
    (`print_load_warnings`). Each tenant-own key is compared relative to
    what /metrics serves for it over the whole UTC day (`da-guard
    served-values --schedules-only`, `_served_current`, #3990), never to its
    written text, and nothing is read at the run's instant: the time of day
    the tool runs at changes nothing (an `expires:` passing between two runs
    does — the config itself changes then). A tree whose /metrics cannot be
    gathered is not refused here — the main gate does
    (`metrics_not_gatherable`); its keys go to manual review, naming the
    parts of the day.

    Args:
        config_dir: Path to tenant config directory.
        prometheus_url: Prometheus base URL.
        tenant_filter: If set, only analyze this tenant.
        lookback: Lookback period.
        min_samples: Minimum sample threshold.
        dry_run: Only generate queries.

    Returns:
        List of TenantRecommendation.

    Raises:
        What `load_effective_tree` raises (da-guard missing, failing, or a
        file the exporter cannot load): fail-closed.
    """
    tree = load_effective_tree(config_dir)
    print_load_warnings(tree)
    effective = tree.tenants
    # What /metrics serves over the whole day (#3990): nothing read at the
    # run's instant but `expires:`, which `_served_current` routes to review.
    day = load_served_schedules(config_dir)

    # Load the observed-map once and share across tenants (#719) — before the
    # tenant filter, so an unusable map is an error even when no tenant
    # matches (#3017: "found nothing" must not hide it).
    observed_map = observed_map_lib.load_observed_map()

    if tenant_filter:
        if tenant_filter not in effective:
            return []
        effective = {tenant_filter: effective[tenant_filter]}

    # One `da-guard key-spellings` run for every tenant's keys (#3556).
    spellings = key_spellings(k for eff in effective.values()
                              for k in _spelling_queries(eff.effective_config))
    def analyze(tenant_name: str, *, dry: bool,
                range_rows: "Optional[RangeBatches]" = None) -> TenantRecommendation:
        eff = effective[tenant_name]
        return analyze_tenant(
            tenant_name,
            eff.effective_config,
            prometheus_url=prometheus_url,
            lookback=lookback,
            min_samples=min_samples,
            dry_run=dry,
            observed_map=observed_map,
            key_sources=eff.key_sources,
            not_served=eff.not_served,
            served_day=day.tenants.get(tenant_name, {}),
            ungathered=day.ungathered,
            spellings=spellings,
            source_file=eff.source_file,
            range_rows=range_rows,
        )

    names = sorted(effective)
    # W4: the queries the run makes, as a dry run names them, read in
    # batches of tenants per observed series (`RangeBatches`) instead of
    # one per tenant and key, and stopped once Prometheus stops answering
    # (#4764). One tenant is asked as before.
    range_rows = None
    if not dry_run:
        range_rows = RangeBatches(prometheus_url, [
            (t, r.promql) for t in names for r in analyze(t, dry=True).keys if r.promql],
            lookback)
    reports: list[TenantRecommendation] = []
    for tenant_name in names:
        report = analyze(tenant_name, dry=dry_run, range_rows=range_rows)
        if report.keys or report.inherited:
            reports.append(report)

    return reports


# ---------------------------------------------------------------------------
# Output formatting
# ---------------------------------------------------------------------------
def _source_note(r: KeyRecommendation) -> str:
    """Where an inherited key's value comes from, for the reports (#2116)."""
    return f"{r.source_layer}: {r.source_file}" if r.source_file else r.source_layer


def _cluster_lines(r: KeyRecommendation) -> list[str]:
    """#1200: one line per cluster of a key measured in several — its own
    statistic, recommended value, delta and confidence, labelled as what
    they are: P95 for an upper-bound key; for a lower-bound one the P5
    floor and a miss-rate delta (`+X% miss`, as the patch tags it)."""
    lower = getattr(r, "direction", ">") == "<"
    out = []
    for c in getattr(r, "clusters", ()):
        name = cluster_text(c["da_cluster"])
        if not c["measured"]:
            out.append(f"{name}: {c['reason']}")
            continue
        if lower:
            stat = f"P5 floor {c['p95']:.4f}" if c["p95"] is not None else "P5 floor —"
            delta = f"{c['delta_pct']:+.1f}% miss" if c["delta_pct"] is not None else "—"
        else:
            stat = f"P95 {c['p95']:.1f}" if c["p95"] is not None else "P95 —"
            delta = f"{c['delta_pct']:+.1f}%" if c["delta_pct"] is not None else "—"
        rec = f"{c['recommended']}" if c["recommended"] is not None else "—"
        line = (f"{name}: {stat}, recommend {rec}, delta {delta}, {c['confidence']}, "
                f"{c['sample_count']} samples")
        if c["recommended"] is None and c["reason"]:
            line += f" ({c['reason']})"
        out.append(line)
    return out


def format_text_report(reports: list[TenantRecommendation]) -> str:
    """Format reports as human-readable text table."""
    if not reports:
        msg = "未發現可分析的租戶 metric key。" if _LANG == 'zh' else "No analyzable tenant metric keys found."
        return msg

    def _rows(keys: list[KeyRecommendation], inherited: bool) -> list[str]:
        out: list[str] = []
        for r in keys:
            # #1583: the key's name and its value are the tenant's own text.
            current = safe_label(r.current_value) if r.current_value is not None else "—"
            p95 = f"{r.p95:.1f}" if r.p95 is not None else "—"
            rec = f"{r.recommended}" if r.recommended is not None else "—"
            delta = f"{r.delta_pct:+.1f}%" if r.delta_pct is not None else "—"
            out.append(
                f"  {safe_label(r.key):<22s} {current:>8s} {p95:>8s} {rec:>10s} {delta:>8s} {r.confidence:<10s}"
            )
            if inherited:
                out.append(f"    └─ from {safe_label(_source_note(r))}")
            if r.reason and ("no change" not in r.reason):
                out.append(f"    └─ {safe_label(r.reason)}")
            for line in _cluster_lines(r):  # #1200: each cluster's own
                out.append(f"    └─ {safe_label(line)}")
        return out

    lines: list[str] = []
    for report in reports:
        low = (f", {report.low_confidence_changes} low-confidence"
               if report.low_confidence_changes else "")
        lines.append(f"\nTenant: {safe_label(report.tenant)} "
                     f"({report.recommended_changes}/{report.total_keys} changes recommended"
                     f"{low})")
        lines.append(f"{'─' * 90}")
        header = f"  {'Key':<22s} {'Current':>8s} {'P95':>8s} {'Recommend':>10s} {'Delta':>8s} {'Confidence':<10s}"
        lines.append(header)
        lines.append(f"  {'─' * 22} {'─' * 8} {'─' * 8} {'─' * 10} {'─' * 8} {'─' * 10}")
        lines += _rows(report.keys, inherited=False)
        if report.inherited:
            # #2116: values this tenant inherits. Writing one into the
            # tenant's file would pin it; the owning file is where it changes.
            lines.append(
                f"  Inherited, reference only ({len(report.inherited)} key(s)): the value "
                "belongs to the file named; setting it in this tenant's file would pin it.")
            lines += _rows(report.inherited, inherited=True)

    total_changes = sum(r.recommended_changes for r in reports)
    total_keys = sum(r.total_keys for r in reports)
    total_inherited = sum(len(r.inherited) for r in reports)
    total_low = sum(r.low_confidence_changes for r in reports)
    lines.append(f"\n{'=' * 90}")
    lines.append(f"  Total: {total_changes}/{total_keys} keys with recommended changes"
                 + (f"; {total_low} low-confidence (listed, not counted)" if total_low else "")
                 + (f"; {total_inherited} inherited key(s) listed for reference"
                    if total_inherited else ""))
    lines.append(f"{'=' * 90}")

    return "\n".join(lines)


def query_error_count(reports: list[TenantRecommendation]) -> int:
    """How many keys were not measured (#3133)."""
    return sum(1 for r in reports for k in r.keys + r.inherited if k.query_error)


def json_document(reports: list[TenantRecommendation]) -> dict:
    """The --json document (run() encodes it, #3216)."""
    output: dict[str, Any] = {
        "tool": "threshold-recommend",
        # #1200: a key measured in several clusters is a
        # `ClusteredKeyRecommendation`, and carries its two fields here.
        "tenants": [asdict(r) for r in reports],
        "summary": {
            "total_tenants": len(reports),
            "total_keys": sum(r.total_keys for r in reports),
            "recommended_changes": sum(r.recommended_changes for r in reports),
            "low_confidence_changes": sum(r.low_confidence_changes for r in reports),
            "inherited_keys": sum(len(r.inherited) for r in reports),
            "query_errors": query_error_count(reports),
        },
    }
    if output["summary"]["query_errors"]:
        # #3133 (#3059 rule): what was measured is reported; the run is partial.
        output.update({"status": "partial", "reason": "prometheus_query_error"})
    return output


def format_markdown_report(reports: list[TenantRecommendation]) -> str:
    """Format reports as Markdown table."""
    if not reports:
        return "No recommendations generated.\n"

    lines: list[str] = ["# Threshold Recommendations\n"]
    for report in reports:
        lines.append(f"## Tenant: {markdown_text(report.tenant)}\n")
        lines.append(f"| Key | Current | P95 | Recommend | Delta | Confidence | Reason |")
        lines.append(f"|-----|---------|-----|-----------|-------|------------|--------|")
        for r in report.keys + report.inherited:
            # #1583: the key's name and its value are the tenant's own text.
            current = (markdown_text(str(r.current_value))
                       if r.current_value is not None else "—")
            p95 = f"{r.p95:.1f}" if r.p95 is not None else "—"
            rec = f"{r.recommended}" if r.recommended is not None else "—"
            delta = f"{r.delta_pct:+.1f}%" if r.delta_pct is not None else "—"
            reason = r.reason
            if r.source_layer != "tenant":
                # #2116: inherited — reference only, not this tenant's to change.
                reason = f"inherited from {_source_note(r)} (reference only); {reason}"
            per_cluster = _cluster_lines(r)  # #1200: each cluster's own
            if per_cluster:
                # A cluster's name is not ours: `markdown_text` is the one
                # escaping for every text that carries one — this reason too.
                reason = markdown_text(reason) + "<br>per cluster: " + "; ".join(
                    markdown_text(line) for line in per_cluster)
            else:
                reason = safe_label(reason)
            lines.append(f"| {markdown_text(r.key)} | {current} | {p95} | {rec} | {delta} | {r.confidence} | {reason} |")
        lines.append("")

    return "\n".join(lines)


def _format_threshold_value(value: float) -> str:
    """Render a recommended threshold as a conf.d string value.

    conf.d values are quoted strings (e.g. ``"70"``). Whole numbers render
    without a decimal point so the patch matches the prevailing integer style;
    fractional values are written in full, never in exponent form: the
    recommendation was rounded UP to current's own precision so that it starts
    no new firing (#2964), and a 6-significant-digit ``:g`` would round it
    back below that floor (0.098765433 → 0.0987654, 150000.37 → 150000).

    ⛔ The text is always one the exporter reads back as *value* (#3457): a
    threshold number has at most 20 mantissa digits, and the plain spelling
    of a large or a tiny number has more (1e20 is 21 digits, written out) —
    a patch carrying it would set a threshold the exporter refuses. Such a
    number is written in the exponent form (`1e+20`), which reads back as
    exactly the same number.
    """
    if value == int(value):
        text = str(int(value))
    else:
        text = format(Decimal(repr(float(value))).normalize(), "f")
    if not is_threshold_number_text(text):
        text = threshold_number_text(float(value))
    return text


def _delta_str(r: KeyRecommendation) -> str:
    """Render a recommendation's delta, tagging miss-rate space for lower-bound.

    A lower-bound key's delta is a MISS-RATE change (complement space), so a bare
    ``+7.0%`` reads backwards to an operator expecting value space; the `` miss``
    suffix makes the axis explicit. The lower engine stamps ``miss-rate`` into the
    reason, which is the stable signal formatters key off.
    """
    if r.delta_pct is None:
        return "?"
    s = f"{r.delta_pct:+.1f}%"
    if _MISS_RATE_MARKER in (r.reason or ""):
        s += " miss"
    return s


def _skip_comment_body(r: KeyRecommendation) -> tuple[str, str]:
    """(label, detail) for a non-exportable key's transparency comment.

    A ``force_manual`` key (a lower-bound guardrail tripped — relaxation / thin
    sample / out-of-domain; an upper-bound current of 0, #2997; or a
    recommender exception) is labelled ``manual`` and carries its
    ``guardrail_reason`` so a floor rotting toward relaxation is never invisible;
    every other non-exportable key stays ``skipped``. #2969: a key past the
    margin but graded LOW is labelled ``low confidence`` and carries the value
    it would have written, the current one and its delta, so it can still be
    read — only never applied.
    """
    low = _low_confidence_change(r)
    if r.force_manual:
        detail = r.guardrail_reason or r.reason or "manual review required"
    elif low:
        # current_value is the written text — any scalar, also one the
        # exporter does not read (compared at the served value, #3990) — so
        # it goes through _one_line, as the reason does: a control character
        # reads as `?` rather than vanishing into the space collapse.
        cur = r.current_value if r.current_value is not None else "?"
        detail = (f"recommended {_format_threshold_value(r.recommended)}, was "
                  f"{_one_line(cur)}{_from(r)}, {_delta_str(r)} — "
                  f"{_one_line(r.reason or 'no reason given')}")
    else:
        detail = r.reason or "no recommendation"
    # Collapse embedded newlines/whitespace before this goes into a `#`-prefixed
    # export-patch comment line: guardrail_reason can be str(exc)[:100] and some
    # exception messages span lines — a raw \n would break out of the comment and
    # corrupt the exported --export-patch YAML fragment when an operator applies it.
    detail = " ".join(detail.split())
    label = "manual" if r.force_manual else "low confidence" if low else "skipped"
    return label, detail


def _exportable(r: KeyRecommendation) -> bool:
    """True iff this key carries an actionable, applyable recommendation.

    #720 STAGE-1 fail-loud: only emit a patch line for keys with a real
    recommendation — i.e. a numeric ``recommended`` AND a delta past the 5%
    noise margin. Keys that were skipped (unmapped / lower-bound N/A / unsupported
    scope / no data — ``recommended is None``), within-margin (no change needed),
    or routed to manual review (``force_manual``: a lower-bound guardrail, #916;
    an upper-bound current of 0, #2997; a recommender exception)
    are intentionally NOT patched, mirroring the analyze_tenant skip.

    #2969: nor is one graded LOW (or never graded): the same confidence floor
    threshold_govern applies (`confidence_actionable`). It is listed as a
    ``(low confidence)`` comment instead (`_low_confidence_change`).
    """
    return _past_margin(r) and confidence_actionable(r.confidence)


def _past_margin(r: KeyRecommendation) -> bool:
    """A numeric recommendation past the 5% margin, whatever its confidence."""
    return (
        r.recommended is not None
        and not r.force_manual
        and r.delta_pct is not None
        and abs(r.delta_pct) >= 5.0
    )


def _low_confidence_change(r: KeyRecommendation) -> bool:
    """#2969: past the margin but graded LOW — listed as a comment and counted
    in `low_confidence_changes`, never exported or counted as a change."""
    return _past_margin(r) and r.confidence == CONFIDENCE_LOW


def _one_line(text: Any) -> str:
    """`text` as one line, safe inside a `#` comment: `safe_label` first turns
    each control character (`\n`, `\r`, `\x85` among them) into `?`, then
    `.split()` collapses every whitespace run — U+2028 / U+2029 included — to
    one space. Nothing in the result can end the comment line."""
    return " ".join(safe_label(str(text)).split())


_PLAIN_NAME = re.compile(r"[A-Za-z0-9][A-Za-z0-9._-]*", re.ASCII)
# The one plain spelling the exporter does not read back as that text: it
# decodes an unquoted `null` key as no key at all; `010`, `true`, `2024-01-01`
# it keeps as written (#2116; measured in
# tests/shared/tenant_id_yaml_spelling_matrix.json).
_NULL_WORDS = frozenset({"null", "Null", "NULL"})


def _plain_name(name: str) -> bool:
    """True iff `name` can go on a value line as is: a plain ASCII identifier
    the exporter reads back as that same text (it keys tenants by the source
    text, so `010` stays `010`; only `null` does not). PyYAML may read some of
    these as numbers or booleans; the exporter's reading is the one that
    counts. Any other tenant name or key is never written on a value line —
    not quoted either: a quoted key's escapes are not read alike by every
    reader (a JSON surrogate pair breaks the exporter's whole file). The patch
    then carries a comment asking for a hand edit (#2116)."""
    return _PLAIN_NAME.fullmatch(name) is not None and name not in _NULL_WORDS


def _from(r: KeyRecommendation) -> str:
    """` (from <file>)` for a value whose source file is known (#2116)."""
    return f" (from {_one_line(r.source_file)})" if r.source_file else ""


def _inherited_line(r: KeyRecommendation) -> str:
    """An inherited key as a comment, never a value line: its current value
    and the file that owns it, no recommended value (it is not queried).
    Merging it into the tenant's file would pin the tenant to its own copy of
    a value another file owns (#2116). Neither the key nor the value was
    checked by a parse here (the value is never float-parsed), so a mapping
    is shown as `(scheduled)` and the key and any other value are collapsed
    to one escaped line — a raw newline would break out of the comment."""
    cur = r.current_value
    shown = ("(scheduled)" if isinstance(cur, dict)
             else "?" if cur is None else _one_line(cur))
    return (f"{_one_line(r.key)}: inherited, is {shown}{_from(r)} — change it in that file; "
            "setting it in this tenant's file pins the tenant")


def _not_written_line(r: KeyRecommendation, what: str) -> str:
    """An exportable key whose tenant name or key (`what`) is not a plain
    name (`_plain_name`): its recommendation as a comment for a hand edit,
    never a value line (#2116)."""
    cur = r.current_value if r.current_value is not None else "?"
    return (f"(not written) {_one_line(r.key)}: recommended "
            f"{_format_threshold_value(r.recommended)}, was {_one_line(cur)}{_from(r)}, "
            f"{_delta_str(r)} — the {what} is not a plain YAML name, so this patch does not "
            "write it; set it in the tenant's file by hand")


def format_export_patch(reports: list[TenantRecommendation]) -> str:
    """Format reports as an applyable conf.d override fragment (#720 STAGE-1).

    Emits a ``tenants:``-rooted YAML block carrying ONLY the keys with an
    actionable recommendation (see ``_exportable``) that the tenant's own file
    writes. The operator reviews it, merges/applies it into the tenant's file
    (named on each line), and opens a PR — at which point the existing
    ``backtest.yaml`` CI posts the old-vs-new firing-count risk report (the
    STAGE-1 value basis). Skipped / within-margin keys are listed as comments
    so the output is self-explaining without re-running in another mode.
    #2969: a recommendation graded LOW is never a value line either: it is a
    ``(low confidence)`` comment carrying the value, the current one and the
    delta, and when it leaves no value line the first comment says so.

    #2116: every value line names the file its current value comes from, and
    every name, key, value and reason that goes into a `#` comment is made one
    line (`_one_line`), so no input can turn a comment into a value line. A
    tenant name or key that is not a plain name (`_plain_name`) is never put
    on a value line: its recommendation is a `(not written)` comment. A
    key the tenant inherits (defaults / platform / profile) is never a value
    line: it is listed as a comment with its current value and the owning
    file (no recommended value — it is not queried), because merging it into
    the tenant's file would pin the tenant to that number.

    T1 (advisory fragment, 0 new deps): the operator applies it; the tool does
    NOT edit conf.d in place (that heavier ruamel round-trip is deferred —
    #457 R0 §5 / #721).
    """
    exportable = [
        (rep, [r for r in rep.keys if _exportable(r)],
         sorted(rep.inherited, key=lambda x: x.key))
        for rep in reports
    ]
    total = sum(len(ks) for _, ks, _i in exportable)
    # A value line needs a plain tenant name and a plain key (`_plain_name`);
    # the other exportable keys become `(not written)` comments.
    plan = []
    for rep, ks, inh in exportable:
        written = [r for r in ks if _plain_name(rep.tenant) and _plain_name(r.key)]
        blocked = sorted((r for r in ks if r not in written), key=lambda x: x.key)
        skipped = sorted((r for r in rep.keys if not _exportable(r)), key=lambda x: x.key)
        plan.append((rep, written, blocked, skipped, inh))

    lines: list[str] = [
        "# threshold-recommend --export-patch (#720 STAGE-1)",
        "# Review, then merge each tenant block into the tenant's file (each line names it)",
        "# and open a PR — backtest.yaml CI will post the old-vs-new firing-count risk report.",
        "# Only keys with an actionable recommendation (|delta| >= 5%, HIGH/MEDIUM confidence,",
        "# mapped, upper-bound or an opted-in percentile-lower floor) appear; a LOW one is",
        "# listed as a (low confidence) comment only; lower-bound deltas are miss-rate.",
        "# A value the tenant inherits appears only as a comment naming the file that owns it.",
    ]

    def comments_only(rep, blocked, skipped, inh) -> None:
        # A tenant with no value line → no YAML block, but keep the per-key
        # context as top-level comments (don't drop it).
        tag = f"# [{_one_line(rep.tenant)}]"
        what = "key" if _plain_name(rep.tenant) else "tenant name"
        for r in blocked:
            lines.append(f"{tag} {_not_written_line(r, what)}")
        for r in skipped:
            label, detail = _skip_comment_body(r)
            lines.append(f"{tag} ({label}) {_one_line(r.key)}: {_one_line(detail)}")
        for r in inh:
            lines.append(f"{tag} (inherited) {_inherited_line(r)}")

    if not any(written for _rep, written, *_rest in plan):
        # #2969: when the only recommendations are LOW ones, say so — "no
        # actionable recommendations" would read as "nothing to look at".
        low = sum(1 for rep in reports for r in rep.keys if _low_confidence_change(r))
        low_note = (f"{low} low-confidence recommendation(s) listed below as comments "
                    "only; a value line needs HIGH/MEDIUM confidence")
        if total:
            lines.append("# (no value line: every actionable key is listed as (not written)"
                         + (f"; {low_note})" if low else ")"))
        elif low:
            lines.append(f"# (no value line: {low_note})")
        else:
            lines.append("# (no actionable recommendations)")
        # Still surface why every key was skipped — the transparency this mode
        # documents must not vanish just because nothing is actionable. These
        # are top-level comments (no `tenants:` block, so the output stays an
        # empty/None YAML doc that applies to nothing).
        for rep, _written, blocked, skipped, inh in plan:
            comments_only(rep, blocked, skipped, inh)
        return "\n".join(lines) + "\n"

    lines.append("tenants:")
    for rep, written, blocked, skipped, inh in plan:
        if not written:
            comments_only(rep, blocked, skipped, inh)
            continue
        lines.append(f"  {rep.tenant}:")
        for r in sorted(written, key=lambda x: x.key):
            val = _format_threshold_value(r.recommended)
            # `cur` goes only into the trailing `#` comment, through _one_line:
            # it is the written text, which may be a scalar the exporter does
            # not read (compared at the served value, #3990), newline and all.
            # (Do NOT copy current_value into the skipped-key comments below —
            # those use only the tool-generated reason string.)
            cur = r.current_value if r.current_value is not None else "?"
            delta = _delta_str(r)
            lines.append(
                f'    {r.key}: "{val}"   # was {_one_line(cur)}{_from(r)}, {delta}, '
                f'{r.confidence} — {_one_line(r.reason)}'
            )
        for r in blocked:
            lines.append(f"    # {_not_written_line(r, 'key')}")
        # surface this tenant's skipped keys as in-block comments
        for r in skipped:
            label, detail = _skip_comment_body(r)
            lines.append(f"    # ({label}) {_one_line(r.key)}: {_one_line(detail)}")
        for r in inh:
            lines.append(f"    # (inherited) {_inherited_line(r)}")
    return "\n".join(lines) + "\n"


# ---------------------------------------------------------------------------
# CLI entry point
# ---------------------------------------------------------------------------
@exit_on_yaml_file_error  # #1654: unreadable tenant file → rc 2, named
@exit_on_served_values_error  # #2116: da-guard missing or failing → rc 2, named
@observed_map_lib.exit_on_observed_map_error  # #3017: no usable observed-map → rc 2, named
@_lib_parse_cache.exit_on_parse_tree_error  # #3751: no usable parse-tree → rc 2
def main() -> "Report | None":
    """CLI entry point: threshold recommendation engine."""
    parser = ToolArgumentParser(
        description=lookup(_HELP, 'description', _LANG),
    )
    # #3751: an empty conf.d is refused naming the flag (it was da-guard's
    # "no .yaml files found in <path>", rc 2, the flag unnamed).
    _lib_input.add_input(
        parser, "--config-dir", select=_lib_input.DA_GUARD_LISTS,
        empty=_lib_input.EMPTY_REFUSED, required=False,
        help=lookup(_HELP, 'config_dir', _LANG),
    )
    parser.add_argument(
        "--generate-observed-map",
        action="store_true",
        help=(
            "重新從 rule-packs/*.yaml 產生 observed-map 草稿（#719）；"
            "merge 既有 map 保留人工 resolve 的 observed_series（#916）；"
            "needs_review 項目須人工 resolve" if _LANG == 'zh' else
            "Regenerate the observed-map draft from rule-packs/*.yaml (#719); "
            "merges over the existing map to preserve human-resolved observed_series "
            "(#916); needs_review entries require manual resolution"
        ),
    )
    # W1: canonical env fallback — `os.environ.get(k, default)` returned ""
    # for a present-but-empty $PROMETHEUS_URL; _lib_io.prometheus_url treats
    # "" as unset (#3528: the one env fallback; the dispatcher adds none).
    add_prometheus_arg(parser, help_text=lookup(_HELP, 'prometheus', _LANG))
    parser.add_argument(
        "--tenant",
        default=None,
        help=lookup(_HELP, 'tenant', _LANG),
    )
    parser.add_argument(
        "--lookback",
        default="7d",
        help=lookup(_HELP, 'lookback', _LANG),
    )
    parser.add_argument(
        "--min-samples",
        type=min_samples_arg,
        default=100,
        help=lookup(_HELP, 'min_samples', _LANG),
    )
    parser.add_argument(
        "--dry-run",
        action="store_true",
        help=lookup(_HELP, 'dry_run', _LANG),
    )
    add_json_arg(parser, lookup(_HELP, 'json_flag', _LANG), dest="json_output")
    parser.add_argument(
        "--markdown",
        action="store_true",
        help=lookup(_HELP, 'markdown', _LANG),
    )
    parser.add_argument(
        "--export-patch",
        action="store_true",
        dest="export_patch",
        help=(
            "輸出可套用的 conf.d override 片段（#720 STAGE-1）；"
            "只含有實際建議的 key，operator 套用後自開 PR" if _LANG == 'zh' else
            "Output an applyable conf.d override fragment (#720 STAGE-1); "
            "only keys with an actionable recommendation, operator applies + opens a PR"
        ),
    )
    args = parser.parse_args()
    # One reader of --config-dir for the run: the one `declared_trees` judged.
    with _lib_parse_cache.session():
        return _main(args)


def _main(args: argparse.Namespace) -> "Report | None":
    # #719: regenerate the observed-map and exit (does not need --config-dir).
    if args.generate_observed_map:
        try:
            summary = observed_map_lib.write_observed_map()
        except OutputWriteError as exc:
            # #1641: the map path is internal (repo data file), but an
            # unwritable workspace is still rc=2 + one line, not a traceback.
            print(f"ERROR: {exc}", file=sys.stderr)
            sys.exit(EXIT_CALLER_ERROR)
        except observed_map_lib.RulePacksNotFoundError as exc:
            # #1501: no packs means nothing to extract FROM — regenerating
            # anyway would merge an empty extract over the committed map and
            # drop every entry. Refuse, and say where it looked.
            print(f"ERROR: {exc}", file=sys.stderr)
            sys.exit(EXIT_CALLER_ERROR)
        # #1112: prose → stderr. `--generate-observed-map` is a maintenance
        # sub-command (regenerate a repo data file and exit), not a
        # recommendation run — so its `--json` document is the write summary
        # itself (path + key counts + merge disposition), tagged with a `status`
        # so a consumer can tell it apart from a recommendation report.
        if _LANG == 'zh':
            print(f"已產生 observed-map: {summary['path']}", file=sys.stderr)
            print(f"  共 {summary['total']} 個 key："
                  f"{summary['clean']} clean / {summary['needs_review']} needs_review",
                  file=sys.stderr)
            print(f"  merge：preserved {summary.get('preserved', 0)} / "
                  f"demoted {summary.get('demoted', 0)} / dropped {summary.get('dropped', 0)}"
                  "（人工 resolve 保留 / 失效降級 / 已移除；細節見 stderr WARN）",
                  file=sys.stderr)
            print("  needs_review 項目須人工 resolve（挑 observed_series / 確認方向）後才會被推薦使用。",
                  file=sys.stderr)
        else:
            print(f"Wrote observed-map: {summary['path']}", file=sys.stderr)
            print(f"  {summary['total']} keys: "
                  f"{summary['clean']} clean / {summary['needs_review']} needs_review",
                  file=sys.stderr)
            print(f"  merge: preserved {summary.get('preserved', 0)} / "
                  f"demoted {summary.get('demoted', 0)} / dropped {summary.get('dropped', 0)} "
                  "(see stderr WARN for details)", file=sys.stderr)
            print("  needs_review entries require manual resolution before use.",
                  file=sys.stderr)
        if args.json_output:
            # NB `json_document` takes a list[TenantRecommendation] — this
            # path has no recommendations, so the document is assembled
            # directly, keeping the tool's top-level shape (`tool` / `tenants`
            # / `summary`) so the same consumer parses both paths, with the
            # write result under `observed_map`. run() encodes it (#3216).
            return Report({
                "tool": "threshold-recommend",
                "status": "observed_map_written",
                "observed_map": summary,
                "tenants": [],
                "summary": {
                    "total_tenants": 0,
                    "total_keys": 0,
                    "recommended_changes": 0,
                    "low_confidence_changes": 0,
                },
            })
        return

    if not args.config_dir:
        msg = ("缺少 --config-dir（或用 --generate-observed-map）"
               if _LANG == 'zh' else
               "--config-dir is required (or use --generate-observed-map)")
        print(msg, file=sys.stderr)
        sys.exit(EXIT_CALLER_ERROR)

    # #3751: judged once — the path (#3276), a root da-guard cannot list, a
    # tree with no config file — each refusal naming --config-dir (a
    # CallerError: rc 2 through `run()`).
    [config_dir] = _lib_parse_cache.declared_trees(args, "config_dir", lang=_LANG)

    # Validate lookback
    lookback_secs = parse_duration_seconds(args.lookback)
    if lookback_secs is None:
        msg = f"無效的 lookback 值: {args.lookback}" if _LANG == 'zh' else f"Invalid lookback value: {args.lookback}"
        print(msg, file=sys.stderr)
        sys.exit(EXIT_CALLER_ERROR)

    reports = run_analysis(
        str(config_dir),
        # #3528: a dry run only generates queries — no URL, so no env judged
        prometheus_url=None if args.dry_run else prometheus_url(args.prometheus),
        tenant_filter=args.tenant,
        lookback=args.lookback,
        min_samples=args.min_samples,
        dry_run=args.dry_run,
    )

    json_report = args.json_output and not args.export_patch
    if args.export_patch:
        print(format_export_patch(reports))
    elif args.markdown and not json_report:
        print(format_markdown_report(reports))
    elif not json_report:
        print(format_text_report(reports))

    failed = query_error_count(reports)
    status = EXIT_OK
    if failed:
        # #3133: a key whose query was not answered has no recommendation —
        # the report is partial, and so is the exit (rc 2, not 0).
        print(f"ERROR: {failed} key(s) not measured ({NOT_MEASURED_CAUSES}); the "
              "report is partial", file=sys.stderr)
        status = EXIT_CALLER_ERROR
    if json_report:
        # #3617: a key not measured is named; the rest is the partial answer
        # — none measured is no answer (rc 2, stdout empty).
        queried = [(r.tenant, k) for r in reports for k in r.keys if k.queried]
        return partial_answer(json_document(reports), status,  # #3216: run() encodes it
                              unanswered=[f"{t}/{k.key}" for t, k in queried if k.query_error],
                              of=len(queried))
    if status:
        sys.exit(status)


if __name__ == "__main__":
    import _lib_exitcodes  # noqa: E402
    _lib_exitcodes.run(main)
