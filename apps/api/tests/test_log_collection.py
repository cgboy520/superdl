"""The log collector's shipped configuration: what it redacts and which Pods it follows."""

import re
from pathlib import Path

import yaml

_VALUES = Path(__file__).parents[3] / "deploy/cluster/values/alloy.yaml"


def _config() -> str:
    return yaml.safe_load(_VALUES.read_text())["alloy"]["configMap"]["content"]


def test_the_collector_redacts_the_credential_itself() -> None:
    """stage.replace swaps each capture group for the replacement: a group around the prefix
    would rewrite "token=" and store the credential in clear."""
    (expression,) = re.findall(r'expression = "((?:[^"\\]|\\.)*)"', _config())
    (replacement,) = re.findall(r'replace\s+= "([^"]*)"', _config())
    pattern = re.compile(expression.replace("\\\\", "\\"))
    assert pattern.groups == 1 and "$" not in replacement

    def stored(line: str) -> str:
        return pattern.sub(lambda m: m.group(0).replace(m.group(1), replacement), line)

    assert stored("http://h:8888/lab?token=abcdef0123456789&x=1") == (
        "http://h:8888/lab?token=<redacted>&x=1"
    )
    assert stored("Authorization: Bearer eyJhbGciOi.pay-load_1.sig") == (
        "Authorization: Bearer <redacted>"
    )
    assert stored("workspace ready") == "workspace ready"


def test_each_collector_follows_the_pods_of_its_own_node() -> None:
    """Without the node selector every node's collector tails every Pod and each line is stored
    once per node."""
    assert 'field = "spec.nodeName=" + coalesce(sys.env("HOSTNAME"), constants.hostname)' in (
        _config()
    )
