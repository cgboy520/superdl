"""Operator copy: every code the admin console may be handed has a label, the English export is
current, and the hand-written zh-CN file matches it key for key."""

# pyright: reportPrivateUsage=false

import importlib.util
import json
import re
from pathlib import Path
from typing import Any, get_args

from app.core import opscopy
from app.core.components import SPLIT_COMPONENTS
from app.core.outbox import registered_task_types
from app.core.timeutil import now_utc
from app.modules.catalog.schemas import PrewarmErrorCode
from app.modules.health import checks
from app.modules.nodes import service as nodes_service
from app.modules.notify import alert_catalog
from app.workers.jobs import JOBS

REPO = Path(__file__).resolve().parents[3]
LOCALES = REPO / "apps" / "admin" / "src" / "locales"


def _flatten(tree: dict[str, Any], prefix: str = "") -> dict[str, str]:
    out: dict[str, str] = {}
    for key, value in tree.items():
        if isinstance(value, dict):
            out.update(_flatten(value, f"{prefix}{key}."))
        else:
            out[f"{prefix}{key}"] = value
    return out


def test_export_script_matches_the_checked_in_file(tmp_path: Path) -> None:
    script = REPO / "apps" / "api" / "scripts" / "export_ops_copy.py"
    spec = importlib.util.spec_from_file_location("export_ops_copy", script)
    assert spec is not None and spec.loader is not None
    mod: Any = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    mod.OUT = tmp_path / "ops.json"
    mod.main()
    checked_in = (LOCALES / "en-US" / "ops.json").read_text(encoding="utf-8")
    assert mod.OUT.read_text(encoding="utf-8") == checked_in, (
        "the operator copy and en-US/ops.json drifted: run scripts/export_ops_copy.py and commit"
    )


def test_zh_cn_matches_the_export_key_for_key() -> None:
    """A code without a zh-CN line shows English in a Chinese console."""
    en = _flatten(json.loads((LOCALES / "en-US" / "ops.json").read_text(encoding="utf-8")))
    zh = _flatten(json.loads((LOCALES / "zh-CN" / "ops.json").read_text(encoding="utf-8")))
    assert set(zh) == set(en)
    for key, text in en.items():
        assert zh[key].strip(), key
        placeholders = sorted(re.findall(r"\{\{(\w+)\}\}", text))
        assert sorted(re.findall(r"\{\{(\w+)\}\}", zh[key])) == placeholders, key


def test_every_task_job_process_and_journey_has_a_label() -> None:
    """A new task type or scheduled job without a label shows its raw id on the status page."""
    assert set(opscopy.TASKS) == registered_task_types()
    assert set(opscopy.JOBS) == {job.id for job in JOBS}
    assert set(opscopy.PROCESSES) == {"api"} | {c.value for c in SPLIT_COMPONENTS}
    assert set(opscopy.JOURNEYS) == set(alert_catalog.JOURNEYS)
    assert set(opscopy.COMPONENTS) == set(nodes_service._COMPONENT_KEYS) | {"logging"}


def test_every_pull_failure_has_a_label() -> None:
    """A cause without a label shows its raw code beside the failed prewarm."""
    assert set(opscopy.PULL_FAILURES) == set(get_args(PrewarmErrorCode))


def test_every_health_check_has_a_label() -> None:
    sale = checks.TierSale(pools=("hami",), on_sale=True, nodes_total=1, nodes_ready=1)
    facts = checks.Facts(
        now=now_utc(),
        tiers=dict.fromkeys(("dedicated", "shared", "cpu"), sale),
        signals={},
        loki_url="http://loki.test",
    )
    families = ("worker.", "queue.", "component.")
    keys = {r.key for r in checks.evaluate(facts) if not r.key.startswith(families)}
    assert keys and keys <= set(opscopy.CHECKS)
    assert set(opscopy.CHECKS) - keys == set(), "labels of checks that no longer exist"
