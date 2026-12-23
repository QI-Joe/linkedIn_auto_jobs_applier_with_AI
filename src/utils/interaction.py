"""工作台可中断的交互间隔。只在改变页面前等待，不影响读取、校验及回执轮询。"""
from collections.abc import Callable, Iterator
from contextlib import contextmanager
from contextvars import ContextVar
from random import uniform
from threading import Event

_active: ContextVar[tuple[Event, Callable[[], None]] | None] = ContextVar("panel_pacing", default=None)


@contextmanager
def pacing(cancel: Event, check: Callable[[], None]) -> Iterator[None]:
    token = _active.set((cancel, check))
    try:
        yield
    finally:
        _active.reset(token)


def before_action() -> None:
    current = _active.get()
    if current is not None:
        cancel, check = current
        check()
        cancel.wait(uniform(1.0, 2.0))
        check()
