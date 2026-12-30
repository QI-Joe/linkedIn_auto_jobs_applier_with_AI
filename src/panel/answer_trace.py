"""每题按轮写入本机日志。只记录回答字段，不记录整份履历、模型提示或网页预填值。"""
from collections.abc import Callable
from datetime import datetime
import json
from pathlib import Path
from uuid import uuid4

from src.linkedin.field_spec import FieldSpec


Trace = Callable[[dict], None]
ROOT = Path(__file__).resolve().parents[2] / "log" / "answer-traces"


def file_trace(batch: str, platform: str, job_id: str, model: str, *,
               directory: Path = ROOT) -> Trace:
    """按批次追加 JSONL。批次 ID 来自工作台，不从网页中取路径。"""
    if not batch or Path(batch).name != batch or "/" in batch or "\\" in batch:
        raise ValueError("答题日志批次 ID 无效")
    path = directory / (batch + ".jsonl")

    def write(event: dict) -> None:
        directory.mkdir(parents=True, exist_ok=True)
        row = dict(time=datetime.now().astimezone().isoformat(), batch=batch, platform=platform,
                   job_id=job_id, model=model, **event)
        with path.open("a", encoding="utf8") as stream:
            stream.write(json.dumps(row, ensure_ascii=False, allow_nan=False) + "\n")

    return write


class AnswerTrace:
    def __init__(self, spec: FieldSpec, sink: Trace | None, sensitive: Callable[[str], bool]) -> None:
        self.sink = sink
        self.sensitive = sensitive
        self.context = dict(trace_id=uuid4().hex, question=spec.title, kind=spec.kind, options=spec.codes())
        self.round = 0

    def clean(self, value: object) -> object:
        if isinstance(value, str):
            return "[redacted]" if self.sensitive(value) else value[:1000]
        if isinstance(value, list):
            return [self.clean(item) for item in value[:52] if not isinstance(item, (dict, list))]
        if type(value) in (float, int) and abs(value) >= 1_000_000:
            return "[redacted]"
        if value is None or type(value) in (bool, int):
            return value
        if isinstance(value, float) and abs(value) < float("inf"):
            return value
        return "[invalid]"

    def record(self, phase: str, reply: object, value: object, error: str = "") -> None:
        self.round += 1
        if self.sink is None:
            return
        fields = ("answer", "evidence", "basis", "scope", "months")
        response = {k: self.clean(reply[k]) for k in fields if isinstance(reply, dict) and k in reply}
        self.sink(dict(self.context, event="round", round=self.round, phase=phase, response=response,
                       validation="rejected" if error else "accepted", error=error, value=self.clean(value)))

    def finish(self, value: object, reason: str, selected: int | None = None) -> None:
        if self.sink is not None:
            self.sink(dict(self.context, event="final", selected_round=selected, value=self.clean(value),
                           status="resolved" if value is not None else "needs_confirmation", reason=reason))
