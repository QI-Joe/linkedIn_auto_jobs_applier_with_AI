"""单题问答使用同一条年限路径，避免根据模型返回的主题二次猜测。"""
from collections.abc import Callable

from src.linkedin.field_spec import FieldSpec, duration_field
from src.panel.experience_review import decide
from src.panel.answer_trace import Trace
from src.panel.semantic_answers import SYSTEM, semantic_answer


def supplement(profile: dict, question: str, options: list[str], kind: str,
               ask: Callable[[str, dict], str | None], *, role: str = "", description: str = "",
               max_length: int | None = None, max_choices: int | None = None,
               required: bool | None = True, rejected_answer: str | None = None,
               trace: Trace | None = None) -> str | list[str] | None:
    if duration_field(question):
        if rejected_answer is not None:
            return None
        spec = FieldSpec(question, kind, options, required, max_length, max_choices)
        return decide(profile, spec, ask, role, description, audit=trace)[0]
    return semantic_answer(profile, question, options, kind, lambda data: ask(SYSTEM, data),
                           role=role, description=description, max_length=max_length,
                           max_choices=max_choices, required=required, rejected_answer=rejected_answer, trace=trace)
