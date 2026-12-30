"""保留旧调用入口，JobsDB 不再单独计算经历或重选选项。"""
from src.panel.experience_review import decide as duration_decision

__all__ = ["duration_decision"]
