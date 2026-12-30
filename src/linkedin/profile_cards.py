"""仅在本机核对 LinkedIn 自动带出的履历，不改账号、不把卡片正文传给模型。"""
import re


def normalized(value: str) -> str:
    return " ".join(value.casefold().split())


def dates(value: str) -> tuple[str, str] | None:
    match = re.fullmatch(r"(\d{1,2})\s*/\s*(\d{4})\s*[-–]\s*"
                         r"(?:(\d{1,2})\s*/\s*(\d{4})|present|now|current)", value, re.I)
    if not match or not 1 <= int(match[1]) <= 12 or (match[3] and not 1 <= int(match[3]) <= 12):
        return None
    start = f"{int(match[1]):02}/{match[2]}"
    end = f"{int(match[3]):02}/{match[4]}" if match[3] else "present"
    return start, end


def check_cards(section: str, text: str, profile: dict) -> str:
    """每张卡片须匹配唯一一条 YAML 经历，缺少或冲突时只报告字段，不带出原值。"""
    work = section == "Work experience"
    if not work and section != "Education":
        return "未识别的履历页"
    first, second, period = (("Your title", "Company", "Dates of employment") if work else
                             ("School", "Degree", "Dates attended"))
    lines = [line.strip() for line in text.splitlines() if line.strip()]
    starts = [i for i, line in enumerate(lines) if line == first]
    if not starts or len(starts) != lines.count(period) or len(starts) != lines.count(second):
        return "站内履历为空或卡片结构无法核对"
    records = list(profile.get("experience_details" if work else "education_details", []))
    for number, start in enumerate(starts, 1):
        card = lines[start:starts[number] if number < len(starts) else len(lines)]
        if len(card) < 5 or card[2] != second or card.count(period) != 1:
            return f"第 {number} 条履历结构无法核对"
        # LinkedIn 会将月、斜线、年份分别放在不同行，日期之后可能紧接描述。
        date_lines = card[card.index(period) + 1:]
        stop = next((i for i, line in enumerate(date_lines)
                     if not re.fullmatch(r"[\d /–-]+(?:present)?|present", line, re.I)), len(date_lines))
        shown = dates(" ".join(date_lines[:stop]))
        if not shown or (not work and shown[1] == "present"):
            return f"第 {number} 条起止月份无法识别"
        if work:
            matches = [row for row in records if dates(row.get("employment_period") or "") == shown]
            keys = ("position", "company")
        else:
            end_month = int(shown[1][:2])
            matches = [row for row in records if row.get("start_date") == shown[0]
                       and str(row.get("year_of_completion")) == shown[1][-4:]
                       and row.get("month_of_completion", end_month) == end_month]
            keys = ("institution", "education_level")
        if len(matches) != 1:
            return f"第 {number} 条起止月份与 YAML 不一致或无法唯一匹配"
        row = matches[0]
        if any(normalized(row.get(key) or "") != normalized(card[index]) for key, index in zip(keys, (1, 3))):
            return f"第 {number} 条{('职称或公司' if work else '学校或学位')}与 YAML 不一致"
        records.remove(row)
    return ""
