"""Stand-in for the log service: holds lines by scope and stream labels and answers the range
queries the platform builds (label equality and regex, line filters), newest first."""

import re
from dataclasses import dataclass, field

import httpx

_MATCHER = re.compile(r'(\w+)(=~|=)"((?:[^"\\]|\\.)*)"')
_LINE_FILTER = re.compile(r'\|= "((?:[^"\\]|\\.)*)"')
BASE_URL = "http://loki.test:3100"


def _unquote(value: str) -> str:
    return re.sub(r"\\(.)", r"\1", value)


@dataclass
class LogStore:
    entries: list[tuple[str, dict[str, str], int, str]] = field(default_factory=list)
    requests: list[httpx.Request] = field(default_factory=list)
    fail: bool = False

    def add(self, org: str, labels: dict[str, str], ts_ns: int, line: str) -> None:
        self.entries.append((org, labels, ts_ns, line))

    def add_output(self, namespace: str, pod: str, lines: list[str], *, start_ns: int) -> None:
        """Workspace output of a tenant Pod, one line per microsecond from start_ns."""
        labels = {"namespace": namespace, "pod": pod, "container": "workspace"}
        for index, line in enumerate(lines):
            self.add("tenant", labels, start_ns + index * 1000, line)

    def _matches(self, selector: str, labels: dict[str, str]) -> bool:
        for name, op, raw in _MATCHER.findall(selector):
            value, have = _unquote(raw), labels.get(name, "")
            if not (re.fullmatch(value, have) if op == "=~" else value == have):
                return False
        return True

    def handle(self, request: httpx.Request) -> httpx.Response:
        self.requests.append(request)
        if self.fail:
            raise httpx.ConnectError("refused", request=request)
        params = request.url.params
        query = params["query"]
        selector = query[: query.index("}") + 1]
        needles = [_unquote(raw) for raw in _LINE_FILTER.findall(query)]
        org = request.headers["x-scope-orgid"]
        start, end = int(params["start"]), int(params["end"])
        found = sorted(
            (
                (ts, labels, line)
                for entry_org, labels, ts, line in self.entries
                if entry_org == org
                and start <= ts < end
                and self._matches(selector, labels)
                and all(needle in line for needle in needles)
            ),
            key=lambda entry: -entry[0],
        )[: int(params["limit"])]
        streams = [{"stream": labels, "values": [[str(ts), line]]} for ts, labels, line in found]
        return httpx.Response(200, json={"data": {"result": streams}})

    def client(self) -> httpx.AsyncClient:
        return httpx.AsyncClient(transport=httpx.MockTransport(self.handle), base_url=BASE_URL)
