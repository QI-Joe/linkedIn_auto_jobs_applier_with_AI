"""CTgoodjobs 专用会话的只读检查与异常截图。"""
from pathlib import Path
import json
import time
from urllib.parse import urlsplit, parse_qs
from selenium.webdriver.remote.webdriver import WebDriver
from src.frontend.ct_browser import open_ct, weekly
from src.frontend.capture import stable_page
from src.frontend.ctgoodjobs import accepts, APPLY_HOST, HOST

ROOT = Path("log/ctgoodjobs")


def wait_page(d: WebDriver) -> None:
    # 留在原页等待用户自行验证，禁止自动点验证控件。
    time.sleep(2)
    for i in range(450):
        p = urlsplit(d.current_url)
        if p.scheme != "https" or p.netloc not in {HOST, APPLY_HOST}:
            raise ValueError("已离开 CTgoodjobs")
        if not d.execute_script("""return /请稍候|請稍候|just a moment/i.test(document.title)
             || !!document.querySelector('#challenge-form,#cf-challenge-running')"""):
            return
        if i == 2:
            print("awaiting_verification", p.hostname, flush=True)
            d.save_screenshot(str(ROOT / "verification.png"))
        time.sleep(2)
    raise TimeoutError("专用窗口仍需验证")


def snapshot(d: WebDriver, name: str) -> None:
    p = urlsplit(d.current_url)
    if p.netloc not in {HOST, APPLY_HOST} or p.scheme != 'https' or d.execute_script(
            "return [...document.querySelectorAll('input[type=password]')].some(x=>x.getClientRects().length)"):
        return
    d.save_screenshot(str(ROOT / (name+".png")))
    controls = d.execute_script("""return Array.from(document.querySelectorAll('input:not([type=hidden]),textarea,select,button,a.btn,[role=button],iframe'))
        .filter(a=>a.getClientRects().length || a.type=='file').map(a=>[a.tagName,a.type,a.name,a.id,a.className.slice(0,80),
        a.tagName==='BUTTON'||a.tagName==='A'?a.innerText.slice(0,60):'',a.checked,a.required])""")
    (ROOT / (name+".json")).write_text(json.dumps(controls,ensure_ascii=False,indent=1),encoding="utf8")


def listing(d: WebDriver, keyword: str) -> list[dict]:
    d.get(weekly(keyword))
    wait_page(d)
    page,_ = stable_page(d,'ctgoodjobs')
    print(page["stage"],len(page["jobs"]),flush=True)
    if page["stage"] != "search" or parse_qs(urlsplit(d.current_url).query).get("post_date") != ["3"]:
        raise ValueError("CTgoodjobs 搜索条件不一致")
    (ROOT/'results.json').write_text(json.dumps(page,ensure_ascii=False),encoding='utf8')
    return page["jobs"]


def detail(d: WebDriver, card: dict) -> tuple[dict, str]:
    d.get(card["url"])
    wait_page(d)
    info,_ = stable_page(d,'ctgoodjobs')
    rows = info['jobs']
    if info['stage'] != 'detail' or len(rows)!=1 or rows[0]["id"]!=card["id"]:
        return {}, ""
    links = d.execute_script("""return [...document.querySelectorAll('a.act-apply,a.btn--apply')]
        .filter(a=>a.getClientRects().length && /^(apply now|立即申請)$/i.test(a.innerText.trim())).map(a=>a.href)""")
    applied = d.execute_script("""return [...document.querySelectorAll('a,button,.act-apply,.btn--apply')]
        .some(a=>a.getClientRects().length && /^(applied|already applied|已申請|已申请)$/i.test(a.innerText.trim()))""")
    if not links or applied:
        return rows[0], ""
    for link in links:
        p = urlsplit(link)
        if not accepts(link) or p.hostname != APPLY_HOST or parse_qs(p.query, keep_blank_values=True).get("m_jobid") != [card["id"]]:
            return rows[0], ""
    return rows[0], links[0]


def diagnose() -> None:
    ROOT.mkdir(exist_ok=True,parents=True)
    with open_ct() as d:
        cards = listing(d,'AI Engineer')
        for card in cards[:15]:
            if card["id"] in {"10378717", "10379500", "10380836", "10245963"}:
                continue  # 诊断跳过已有投递的样本
            info,link = detail(d,card)
            print(card['id'],card['title'][:60],card['posted'], info.get('apply_method'),bool(link),flush=True)
            if link:
                d.get(link)
                wait_page(d)
                time.sleep(2)
                print(urlsplit(d.current_url).path,d.title[:60],flush=True)
                snapshot(d,"form")
                return
            if not (ROOT/"detail.png").exists():
                snapshot(d,"detail")


if __name__ == "__main__":
    diagnose()
