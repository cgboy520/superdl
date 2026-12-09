"""Export the operator copy as i18next JSON to apps/admin/src/locales/en-US/ops.json: audit
actions, alert titles and actions, health cause sentences, the labels of checks, tasks, jobs,
processes, components and journeys, and the causes of a failed node install and of a failed
image pull."""

import json
import re
import sys
from pathlib import Path
from typing import Any

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from app.core import opscopy
from app.modules.health.causes import CAUSES
from app.modules.notify.alert_catalog import CATALOG

OUT = (
    Path(__file__).resolve().parents[3]
    / "apps"
    / "admin"
    / "src"
    / "locales"
    / "en-US"
    / "ops.json"
)


def to_i18next(template: str) -> str:
    return re.sub(r"\{(\w+)\}", r"{{\1}}", template)


def leaf(code: str) -> str:
    """Codes carry dots (the i18next key separator): they are stored under a flattened key."""
    return code.replace(".", "_")


def build() -> dict[str, Any]:
    return {
        "audit": dict(opscopy.AUDIT_ACTIONS),
        "category": dict(opscopy.AUDIT_CATEGORIES),
        "alert": {
            leaf(rule): {"title": entry.title} | ({"action": entry.action} if entry.action else {})
            for rule, entry in CATALOG.items()
        },
        "cause": {leaf(code): to_i18next(sentence) for code, sentence in CAUSES.items()},
        "check": {leaf(key): label for key, label in opscopy.CHECKS.items()},
        "journey": dict(opscopy.JOURNEYS),
        "process": {leaf(key): label for key, label in opscopy.PROCESSES.items()},
        "component": dict(opscopy.COMPONENTS),
        "task": {leaf(key): label for key, label in opscopy.TASKS.items()},
        "job": dict(opscopy.JOBS),
        "enroll": dict(opscopy.ENROLL_FAILURES),
        "pull": dict(opscopy.PULL_FAILURES),
    }


def main() -> None:
    OUT.write_text(
        json.dumps(build(), ensure_ascii=False, indent=2, sort_keys=True) + "\n", encoding="utf-8"
    )
    sys.stdout.write(f"wrote {OUT}\n")


if __name__ == "__main__":
    main()
