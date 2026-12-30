"""用独立 Chrome 离线运行 CT 内容脚本，不读取用户资料，不提交任何网站。"""
from pathlib import Path
import subprocess
from urllib.parse import quote
from selenium import webdriver
from src.live_cli import _resolve_chrome_service


def main() -> None:
    options = webdriver.ChromeOptions()
    options.add_argument("--headless=new")
    options.add_argument("--disable-background-networking")
    service = _resolve_chrome_service()
    service.creation_flags = getattr(subprocess, "CREATE_NO_WINDOW", 0)
    program = Path("src/frontend/ct_extension/content.js").read_text(encoding="utf8")
    page = """<h1>AI Engineer</h1><p>Example Company</p>
      <form action="https://www.ctgoodjobs.hk/ctjob/apply/jobApply.asp?m_jobid=12345">
        <label>Resume<input type=file id=resume></label>
        <button type=button onclick="document.querySelector('small').textContent='Application submitted successfully'">Apply Now</button>
      </form><small></small>"""
    test = """
    const done=arguments[arguments.length-1],events=[];
    const location=new URL('https://www.ctgoodjobs.hk/ctjob/apply/jobApply.asp?m_jobid=12345');
    const chrome={runtime:{async sendMessage(msg){
      events.push(msg.cmd);
      if(msg.cmd==='hello')return {stage:'form',card:{id:'12345',title:'AI Engineer',company:'Example Company'}};
      if(msg.cmd==='success'||msg.cmd==='block'){done(events);return {stop:'test'};}
      return {ok:true,filename:'fixture.pdf',base64:btoa('%PDF-fixture')};
    }}};
    """
    with webdriver.Chrome(service=service,options=options) as driver:
        driver.set_script_timeout(15)
        driver.get("data:text/html;charset=utf-8,"+quote(page))
        first = driver.execute_async_script(test+program)
        print(first)
        assert first == ['hello','inspect','resume','reserve','success']
        driver.get("data:text/html;charset=utf-8,"+quote(page.replace(
            '<label>', '<textarea required></textarea><label>')))
        second = driver.execute_async_script(test+program)
        print(second)
        assert second == ['hello','inspect','block']


if __name__ == "__main__":
    main()
