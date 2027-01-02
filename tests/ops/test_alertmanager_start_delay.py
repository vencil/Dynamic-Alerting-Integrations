"""The reference Alertmanager waits for its alerts before it notifies (#5464).

A restart loses every alert. Prometheus sends an alert again once its resend
delay has passed, at the next evaluation: until the alert a tenant's silence
rests on is back, what it silences would be notified.
"""
from __future__ import annotations

import re
from pathlib import Path

import yaml

MONITORING = Path(__file__).resolve().parents[2] / "k8s/03-monitoring"
_UNIT = {"s": 1, "m": 60}
_RESEND_DELAY = "1m"  # Prometheus' default for --rules.alert.resend-delay


def _seconds(duration: str) -> int:
    number, unit = re.fullmatch(r"(\d+)([sm])", duration).groups()
    return int(number) * _UNIT[unit]


def _args(manifest: str, container: str) -> dict[str, str]:
    docs = yaml.safe_load_all((MONITORING / manifest).read_text(encoding="utf-8"))
    args = next(c for d in docs if d and d["kind"] == "Deployment"
                for c in d["spec"]["template"]["spec"]["containers"]
                if c["name"] == container)["args"]
    return dict(a.lstrip("-").partition("=")[::2] for a in args)


def test_the_start_delay_outlasts_a_resend():
    config = yaml.safe_load((MONITORING / "configmap-prometheus.yaml").read_text(encoding="utf-8"))
    evaluation = yaml.safe_load(config["data"]["prometheus.yml"])["global"]["evaluation_interval"]
    resend = _args("deployment-prometheus.yaml", "prometheus").get("rules.alert.resend-delay", _RESEND_DELAY)
    delay = _args("deployment-alertmanager.yaml", "alertmanager").get("dispatch.start-delay", "0s")
    assert _seconds(delay) > _seconds(resend) + _seconds(evaluation)
