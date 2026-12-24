"""只在明确的 LinkedIn 简历按钮上取得临时文件控件，不使用系统文件选择器。"""
from contextlib import contextmanager
from collections.abc import Iterator

from selenium.common.exceptions import StaleElementReferenceException
from selenium.webdriver.common.by import By
from selenium.webdriver.remote.webdriver import WebDriver
from selenium.webdriver.remote.webelement import WebElement
from src.utils.interaction import before_action


# 部分版本会在按钮回调里创建未挂到 DOM 的 file input 并立即 click。
# 只在该次同步调用期间捕获文件控件。返回前还原浏览器方法，不影响后续表单。
_CAPTURE = """
const button = arguments[0], cover = arguments[1], proto = HTMLInputElement.prototype;
const seen = new Set(), undo = [];
function observe(field) {
    if (field instanceof HTMLInputElement && field.type === 'file') seen.add(field);
}
function capture(event) {
    if (event.target instanceof HTMLInputElement && event.target.type === 'file') {
        event.preventDefault();
        observe(event.target);
    }
}
try {
    for (const name of ['click', 'showPicker']) {
        const original = proto[name], desc = Object.getOwnPropertyDescriptor(proto, name);
        if (typeof original !== 'function') continue;
        Object.defineProperty(proto, name, {configurable:true, value:function(...args) {
            if (this.type === 'file') return observe(this);
            return original.apply(this, args);
        }});
        undo.push(() => desc ? Object.defineProperty(proto, name, desc) : delete proto[name]);
    }
    document.addEventListener('click', capture, true);
    button.click();
} finally {
    document.removeEventListener('click', capture, true);
    for (const restore of undo.reverse()) restore();
}
if (seen.size !== 1) return null;
const [field] = seen;
if (field.disabled || field.multiple || field.files.length ||
    (cover ? /resume|photo|image/i : /cover|photo|image/i).test([field.name,field.id,field.getAttribute('aria-label')].join(' ')))
    return null;
const temporary = !field.isConnected;
if (temporary) {
    field.hidden = true;
    document.body.appendChild(field);
}
return [field, temporary];
"""


@contextmanager
def resume_picker(driver: WebDriver, dialog: WebElement, suffix: str, *,
                  cover: bool = False) -> Iterator[WebElement | None]:
    title = "Upload cover letter" if cover else "Upload resume"
    buttons = [b for b in dialog.find_elements(By.XPATH, f'.//button[normalize-space(.)="{title}"]')
               if b.is_displayed() and b.is_enabled() and b.get_attribute("aria-disabled") != "true"]
    if len(buttons) != 1 or dialog.find_elements(By.CSS_SELECTOR, 'input[type="file"]'):
        yield None
        return
    # Chrome 在未识别的页面实现下也不能弹出系统文件对话框。
    before_action()
    driver.execute_cdp_cmd("Page.setInterceptFileChooserDialog", {"enabled": True})
    try:
        result = driver.execute_script(_CAPTURE, buttons[0], cover)
    finally:
        driver.execute_cdp_cmd("Page.setInterceptFileChooserDialog", {"enabled": False})
    if not result:
        yield None
        return
    field, temporary = result
    try:
        accepted = {v.strip().casefold() for v in (field.get_attribute("accept") or "").split(",") if v.strip()}
        mime = {".pdf": "application/pdf",
                ".docx": "application/vnd.openxmlformats-officedocument.wordprocessingml.document"}
        yield field if not accepted or accepted.intersection({suffix, mime[suffix]}) else None
    finally:
        if temporary:
            try:
                driver.execute_script("arguments[0].remove()", field)
            except StaleElementReferenceException:
                pass  # 上传后页面已经移除了控件。
