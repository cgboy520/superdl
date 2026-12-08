#!/usr/bin/env bash
# Copy gate: marketing words in every zh-CN catalogue and the backend messages; internal nouns in what the user console shows
# (its catalogue, the help articles, and the shared and error catalogues minus operator-only keys); mechanism names and
# retired vocabulary in the admin console (its catalogue and the operator copy, minus diagnostics keys).
set -euo pipefail
cd "$(dirname "$0")/.."
python3 - <<'PY'
import json, pathlib, re, sys

BANNED = ["智能", "强大", "轻松", "一键", "全方位", "高效", "极速", "助力", "赋能", "颠覆", "极致"]  # cjk-ok
ALLOW = re.compile(r"一键(加入|添加)")  # cjk-ok

# Kept out of the user console: platform-internal nouns and the honorific. Latin terms match as whole words, any case.
CONSOLE_ZH = ["Ceph", "cephx", "HAMi", "MIG", "netgw0", "LD_PRELOAD", "K8s", "Kubernetes", "Pod", "digest"]
CONSOLE_ZH += ["节点", "调度", "集群", "池", "流水", "您"]  # cjk-ok
CONSOLE_EN = ["Ceph", "cephx", "HAMi", "MIG", "netgw0", "LD_PRELOAD", "K8s", "Kubernetes", "Pod", "Pods", "digest"]
CONSOLE_EN += ["node", "nodes", "scheduler", "cluster", "clusters", "pool", "pools", "ledger"]
# Key prefixes where the user configures their own storage cluster and its terms are the user's.
CONSOLE_ALLOW_PREFIXES = ("org.storage.",)
# The shared and error catalogues also serve the admin console: operator-only key prefixes are skipped,
# and so are the tenant's own storage credentials.
SHARED_ALLOW_PREFIXES = ("status.node",)
ERRORS_ALLOW_PREFIXES = ("nodes.", "catalog.", "metering.badNodeName", "orgs.mount")

# Kept out of the admin console's pages: the mechanism behind a type, cluster object kinds and the vocabulary the console
# no longer uses. Keys with a `diag` segment (the folded diagnostics) and the admin help articles may use them.
ADMIN_ZH = ["kata", "hami", "MIG", "RuntimeClass", "DaemonSet", "operand", "kubelet", "outbox", "kubectl", "Pod"]
ADMIN_ZH += ["namespace", "SKU", "K8s", "Kubernetes"]
ADMIN_ZH += ["命名空间", "巡检", "下发", "水位", "原语", "入审计", "节点池", "封锁", "解封", "退役"]  # cjk-ok
ADMIN_ZH += ["审计日志", "租户", "死信"]  # cjk-ok
ADMIN_EN = ["kata", "hami", "MIG", "RuntimeClass", "DaemonSet", "operand", "kubelet", "outbox", "kubectl", "Pod", "Pods"]
ADMIN_EN += ["namespace", "namespaces", "SKU", "SKUs", "K8s", "Kubernetes", "pool", "pools", "cordon", "cordoned"]
ADMIN_EN += ["decommission", "dead-letter", "tenant", "tenants"]
ADMIN = "apps/admin/src/locales"

PLACEHOLDER = re.compile(r"\{\{\w+\}\}")


def hits(text: str) -> list[str]:
    stripped = ALLOW.sub("", text)
    return [w for w in BANNED if w in stripped]


def console_hits(text: str, words: list[str]) -> list[str]:
    visible = PLACEHOLDER.sub("", text)
    found = []
    for w in words:
        if w.isascii():
            if re.search(rf"(?<![A-Za-z0-9_]){re.escape(w)}(?![A-Za-z0-9_])", visible, re.IGNORECASE):
                found.append(w)
        elif w in visible:
            found.append(w)
    return found


def flatten(node: dict, path: str = ""):
    for k, v in node.items():
        key = f"{path}.{k}" if path else k
        if isinstance(v, dict):
            yield from flatten(v, key)
        elif isinstance(v, str):
            yield key, v


WEB = "apps/web/src/locales"
targets = [
    f"{WEB}/zh-CN/web.json",
    f"{ADMIN}/zh-CN/admin.json",
    f"{ADMIN}/zh-CN/ops.json",
    "packages/ui/locales/zh-CN/shared.json",
    "packages/ui/locales/zh-CN/errors.json",
]
fail = []
for f in targets:
    for key, value in flatten(json.loads(pathlib.Path(f).read_text())):
        for w in hits(value):
            fail.append(("banned word", f, key, w))

msgs = pathlib.Path("apps/api/app/core/messages.py").read_text()
for m in re.finditer(r'"[^"\n]*"', msgs):
    for w in hits(m.group(0)):
        fail.append(("banned word", "apps/api/app/core/messages.py", m.group(0)[:40], w))

for lang, words in (("zh-CN", CONSOLE_ZH), ("en-US", CONSOLE_EN)):
    for catalogue, allow in (
        (f"{WEB}/{lang}/web.json", CONSOLE_ALLOW_PREFIXES),
        (f"packages/ui/locales/{lang}/shared.json", SHARED_ALLOW_PREFIXES),
        (f"packages/ui/locales/{lang}/errors.json", ERRORS_ALLOW_PREFIXES),
    ):
        for key, value in flatten(json.loads(pathlib.Path(catalogue).read_text())):
            if key.startswith(allow):
                continue
            for w in console_hits(value, words):
                fail.append(("internal term", catalogue, key, w))
    for article in sorted(pathlib.Path(f"{WEB}/{lang}/help").glob("*.md")):
        for n, line in enumerate(article.read_text().splitlines(), 1):
            for w in hits(line) if lang == "zh-CN" else []:
                fail.append(("banned word", article.as_posix(), f"line {n}", w))
            for w in console_hits(line, words):
                fail.append(("internal term", article.as_posix(), f"line {n}", w))

for lang, words in (("zh-CN", ADMIN_ZH), ("en-US", ADMIN_EN)):
    for name in ("admin.json", "ops.json"):
        catalogue = f"{ADMIN}/{lang}/{name}"
        for key, value in flatten(json.loads(pathlib.Path(catalogue).read_text())):
            if "diag" in key.split("."):
                continue
            for w in console_hits(value, words):
                fail.append(("internal term", catalogue, key, w))
for article in sorted(pathlib.Path(f"{ADMIN}/zh-CN/help").glob("*.md")):
    for n, line in enumerate(article.read_text().splitlines(), 1):
        for w in hits(line):
            fail.append(("banned word", article.as_posix(), f"line {n}", w))

if fail:
    for kind, file, where, w in fail:
        print(f"{kind} '{w}': {file} :: {where}")
    sys.exit(1)
print("banned-words check: clean")
PY
