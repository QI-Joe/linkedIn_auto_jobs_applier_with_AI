"""只读控件清单。action 是用途提示，不能作为点击或提交的授权。"""
import re
from urllib.parse import urlsplit

from lxml.html import HtmlElement


ROLES = set(("button link checkbox radio radiogroup combobox listbox option switch slider spinbutton "
             "menu menubar menuitem menuitemradio menuitemcheckbox dialog alertdialog tab tablist "
             "treeitem searchbox textbox scrollbar").split())
TAGS = {"button", "textarea", "select", "option", "summary", "dialog", "iframe"}
INPUTS = set(("button checkbox color date datetime-local email file hidden image month number password "
              "radio range reset search submit tel text time url week").split())
CONTAINERS = {"dialog", "alertdialog", "radiogroup", "listbox", "menu", "menubar", "tablist"}
HIDDEN = re.compile(r"(?:^|;)\s*(?:display\s*:\s*none|visibility\s*:\s*(?:hidden|collapse))\b", re.I)
PRIVATE = re.compile(
    r"@|(?:\d[ \-()]*){7}|(?:https?://|www\.|[?&]\w+=)|\.(?:docx?|pdf|rtf|odt)\b|"
    r"(?:token|password|session|csrf|authorization)\s*[:=]|[a-z0-9_-]{30,}", re.I)
ACCOUNT = re.compile(r"\b(?:profile|user|avatar|myaccount|account|candidate menu)\b|個人資料|帳戶|账户", re.I)

# 只有明确的线索才分类。未知操作仍保留位置，尤其是纯图标和自定义控件。
ACTIONS = (
    ("external_apply", r"apply (?:on|at|via) (?:the )?(?:company|employer)|external apply|公司網站申請"),
    ("submit", r"\bsubmit\b|send application|confirm (?:and )?apply|遞交申請|提交|送出|確認申請"),
    ("upload", r"\bupload\b|上載|上传|上傳"),
    ("apply", r"\b(?:apply|easyapply|quickapply|indeedapply)\b|申請職位|(?:立即|快速|一鍵)申[請请]|應徵|申請此職位|^申請$"),
    ("resume", r"\b(?:résumé|resume|cv|curriculum vitae)\b|履歷|简历|簡歷"),
    ("cover_letter", r"cover(?:ing)? letter|求職信|求职信"),
    ("next", r"\b(?:next|continue)\b|下一[步頁页]|繼續|继续|更多職位"),
    ("previous", r"\b(?:previous|prev|back)\b|上一[步頁页]|返回"),
    ("review", r"\breview\b|檢閱|核對|預覽"),
    ("close", r"\b(?:close|dismiss)\b|關閉|关闭|^×$"),
    ("cancel", r"\bcancel\b|取消"),
    ("reset", r"\b(?:reset|clear)\b|清除|重設|重置"),
    ("sort", r"\b(?:sort|relevance)\b|排序"),
    ("page", r"go to (?:last )?page\b|前往第"),
    ("report", r"^report(?: job)?$|舉報"),
    ("print", r"^print$|列印"),
    ("company", r"company overview|company profile|公司簡介"),
    ("description", r"jobs? description|職位描述"),
    ("filter", r"\b(?:filters?|salary|date posted|job type|job function|industry|experience level)\b|"
               r"篩選|筛选|薪金|薪酬|發佈日期|工作類型|行業|職能"),
    ("location", r"\b(?:where|locations?|district|city)\b|地點|地區|地区|地点"),
    ("alert", r"\b(?:alert|subscribe)\b|職位提示|訂閱"),
    ("search", r"\b(?:search|find jobs|keywords?|what|job title)\b|搜尋|搜索|關鍵字|关键词|搵工"),
    ("login", r"\b(?:log ?in|sign ?in)\b|登入|登录"),
    ("logout", r"\b(?:log ?out|sign ?out)\b|登出"),
    ("save", r"\b(?:save|bookmark|shortlist)\b|收藏|儲存"),
    ("share", r"\bshare\b|分享"),
    ("edit", r"\b(?:edit|change)\b|修改|編輯"),
    ("remove", r"\b(?:remove|delete)\b|移除|刪除"),
    ("expand", r"\b(?:show more|read more|expand)\b|展開|顯示更多"),
    ("menu", r"\bmenu\b|選單"),
)


def _kind(node: HtmlElement) -> str:
    if node.tag == "input":
        kind = node.get("type", "text").lower()
        return kind if kind in INPUTS else "text"
    role = node.get("role", "").lower()
    if role in ROLES:
        return role
    if node.tag in TAGS:
        return node.tag
    if node.tag in {"a", "area"}:
        return "link"
    if node.get("contenteditable", "false").lower() != "false":
        return "textbox"
    if any(key in node.attrib for key in ("onclick", "tabindex", "aria-haspopup", "aria-expanded",
                                          "data-probe-click", "data-toggle", "data-bs-toggle")):
        return "custom"
    return ""


def _caption(node: HtmlElement) -> str:
    # 避免把标签中嵌入的 textarea、下拉已选值或可编辑文本当作问题。
    if node.tag in {"input", "select", "textarea", "script", "style", "template"}:
        return ""
    if node.get("contenteditable", "false") != "false" or node.get("role") in {"textbox", "combobox"}:
        return ""
    parts = [node.text or ""]
    for child in node:
        if isinstance(child.tag, str):
            parts.append(_caption(child))
        parts.append(child.tail or "")
    return " ".join(" ".join(parts).split())


def _label(node: HtmlElement, kind: str, ids: dict, labels: dict) -> str:
    refs = node.get("aria-labelledby", "").split()
    referenced = " ".join(_caption(ids[ref]) for ref in refs if ref in ids)
    label = referenced.strip() or node.get("aria-label") or labels.get(node.get("id"))
    if label:
        return label
    if kind in CONTAINERS:
        heading = node.find(".//h2")
        return node.get("title") or (_caption(heading) if heading is not None else "")
    if node.tag == "option" and node.get("label"):
        return node.get("label")
    if node.tag in {"input", "select", "textarea"}:
        wrapper = next(node.iterancestors("label"), None)
        if wrapper is not None and _caption(wrapper):
            return _caption(wrapper)
    text = _caption(node)
    if text:
        return text
    images = node.xpath(".//img/@alt | .//svg/@aria-label")
    return node.get("title") or node.get("placeholder") or node.get("alt") or next(iter(images), "")


def _group(node: HtmlElement, ids: dict, labels: dict) -> str:
    for parent in node.iterancestors():
        if parent.tag == "fieldset":
            legend = parent.find("legend")
            if legend is not None:
                return _caption(legend)
        if parent.get("role") in {"group", "radiogroup", "listbox"}:
            return _label(parent, "radiogroup", ids, labels)
    return ""


def _flags(node: HtmlElement, kind: str) -> tuple[bool, bool]:
    disabled = "disabled" in node.attrib
    hidden = kind == "hidden"
    for ancestor in [node, *node.iterancestors()]:
        if "inert" in ancestor.attrib or ancestor.get("aria-disabled") == "true":
            disabled = True
        if ancestor.tag in {"optgroup", "select"} and "disabled" in ancestor.attrib:
            disabled = True
        if ancestor.tag == "fieldset" and "disabled" in ancestor.attrib:
            # disabled fieldset 中首个 legend 内的按钮仍可用。
            if ancestor.find("legend") not in node.iterancestors("legend"):
                disabled = True
        if ancestor.tag == "dialog" and "open" not in ancestor.attrib:
            hidden = True
        if ancestor.tag == "details" and "open" not in ancestor.attrib:
            if ancestor.find("summary") not in node.iterancestors("summary") and node.tag != "summary":
                hidden = True
        if "hidden" in ancestor.attrib or ancestor.get("data-probe-hidden") == "true":
            hidden = True
        if ancestor.get("aria-hidden") == "true" or HIDDEN.search(ancestor.get("style", "")):
            hidden = True
    return disabled, hidden


def _action(node: HtmlElement, kind: str, label: str, hints: str, path: str) -> str:
    if kind == "hidden":
        return "unknown"
    if kind == "file":
        return "upload"
    if node.get("id") == "applyButtonLinkContainer":
        return "external_apply"
    if node.get("rel") in {"next", "prev"}:
        return "next" if node.get("rel") == "next" else "previous"
    if kind == "link":
        if "jc-company" in node.get("class", "") or "jd__comp" in node.get("class", ""):
            return "company"
        if label.strip() in {"›", ">"}:
            return "next"
        if label.strip() in {"‹", "<"}:
            return "previous"
        if node.get("data-jk") or re.search(r"/(?:viewjob|job/\d+|rc/clk|pagead/clk)\b", path):
            # 同一地址也可能被申请按钮复用，动作文字优先。
            for action, pattern in ACTIONS:
                if action in {"apply", "external_apply", "save", "submit"} and re.search(pattern, label, re.I):
                    return action
            return "detail"
    if node.get("id", "").startswith("filter-"):
        return "reset" if node.get("id") == "filter-reset" else "filter"
    if "act-apply" in node.get("class", "").split():
        return "apply"
    if kind in {"search", "searchbox"} or node.get("name") == "q":
        return "search"
    if node.get("name") == "l":
        return "location"
    # 只在按钮类型上用 value 判断用途。清单中不保留 value。
    if node.tag == "input" and kind in {"button", "submit", "reset"}:
        label = label or node.get("value", "")
    for text in (label, hints):
        for action, pattern in ACTIONS:
            if re.search(pattern, text, re.I):
                return action
    return "submit" if node.get("type") == "submit" else "unknown"


def _public(text: str) -> str:
    if PRIVATE.search(text) or ACCOUNT.search(text):
        return "[redacted]"
    return " ".join(text.split())[:600]


def _private_section(node: HtmlElement) -> bool:
    # 头像下拉菜单内可能直接用姓名作为按钮文字。
    for parent in node.iterancestors():
        if parent.tag in {"main", "body", "html"}:
            break
        if parent.get("contenteditable", "false") != "false":
            return True
        hints = " ".join(parent.get(k, "") for k in ("aria-label", "class", "id", "data-testid"))
        if re.search(r"account|avatar|profile[-_ ]?menu|user[-_ ]?(?:name|menu)|帳戶|账户", hints, re.I):
            return True
    return False


def inventory(root: HtmlElement) -> list[dict]:
    """包括隐藏、禁用与未知控件，定位仅在当前文档快照有效。"""
    tree = root.getroottree()
    ids = {node.get("id"): node for node in root.iter() if node.get("id")}
    labels = {node.get("for"): _caption(node) for node in root.iter("label") if node.get("for")}
    result = []
    for node in root.iter():
        if not isinstance(node.tag, str):
            continue
        kind = _kind(node)
        if not kind:
            continue
        label = _label(node, kind, ids, labels)
        question = _group(node, ids, labels)
        hints = " ".join(node.get(key, "") for key in ("data-testid", "data-qa", "id", "name", "class"))
        hints = re.sub(r"([a-z])([A-Z])", r"\1 \2", hints).replace("_", " ")
        try:
            path = urlsplit(node.get("href", "")).path
        except ValueError:
            # 畸形链接仍列为控件，不使用链接路径推断用途。
            path = ""
        action = _action(node, kind, label, hints + " " + question, path)
        private = ACCOUNT.search(hints + " " + path) or _private_section(node)
        disabled, hidden = _flags(node, kind)
        options = []
        if not private and kind in {"select", "listbox", "combobox"}:
            for option in node.xpath(".//option | .//*[@role='option']"):
                options.append(_public(_label(option, "option", ids, labels)))
        result.append(dict(
            locator=tree.getpath(node), kind=kind, action=action,
            label="[redacted]" if private else _public(label), question="" if private else _public(question),
            disabled=disabled, hidden=hidden, options=options,
            required="required" in node.attrib or node.get("aria-required") == "true"))
    return result
