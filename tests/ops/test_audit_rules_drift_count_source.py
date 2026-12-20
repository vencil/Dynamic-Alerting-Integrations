"""audit_rules_drift 的 hook 計數對帳讀的是 dev-rules.md，不是 AGENTS.md（#5041）。

#5041 把「N auto-run + M manual-stage」那句從 AGENTS.md 搬到 dev-rules.md
（產品工具不得以 AI 檔為資料來源）。稽核器沒跟著改，於是每季報表都印
「找不到宣告字串」——讀起來像是句子不見了，其實是讀錯檔。

這裡對真 repo 跑，只斷言找得到句子（不是 ⚠️）。數字漂移由 ``make version-check``
擋，本地增減 hook 還沒 ``make sync-counts`` 時這條不該跟著紅。
"""
from __future__ import annotations

import sys
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parents[2]
_OPS = REPO_ROOT / "scripts" / "ops"
if str(_OPS) not in sys.path:
    sys.path.insert(0, str(_OPS))

import audit_rules_drift as ard  # noqa: E402


def test_count_reconciliation_finds_the_sentence_in_dev_rules():
    findings = ard.check_count_reconciliation(ard.load_hooks())
    assert len(findings) == 1, findings
    assert not findings[0].startswith("⚠️"), findings[0]
    assert "dev-rules.md" in findings[0]

