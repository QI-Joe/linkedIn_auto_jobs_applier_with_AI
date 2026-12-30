"""离线只复用明确资料，技术技能判断由两站共用的 semantic_answer 处理。"""
import re


def monthly_salary(question: str, preferences: dict) -> str | None:
    """香港月薪单项题只发送金额；拒绝年薪、其他币种和复合问题。"""
    if preferences.get("currency") != "HKD":
        return None
    prompt = " ".join(question.casefold().split()).strip("* ?.:")
    match = re.fullmatch(
        r"(?:(?:would|could|can) you (?:please )?(?:indicate|provide|state|share) |"
        r"please (?:indicate|provide|state|share) |what(?: is|'s) )?"
        r"(?:your )?(expected|desired|current|present) monthly (?:basic )?salary"
        r"(?: (?:in hkd|hkd|\((?:in )?hkd\)))?", prompt,
    )
    if not match:
        return None
    key = "expected" if match[1] in {"expected", "desired"} else "current"
    amount = preferences.get(key + "_monthly_salary")
    return str(amount) if type(amount) is int and amount >= 0 else None
