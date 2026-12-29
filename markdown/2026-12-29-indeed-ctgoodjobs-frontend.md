# 香港 Indeed 与 CTgoodjobs 只读职位浏览

2026-12-29，原项目分支 `feat/hk-application-harness`。自动投递继续暂停，Key S Tech 仍由用户处理。这次只增加前端浏览和本地材料识别。没有上传、答题、提交、打开旧申请或调用模型。

## 使用

在项目根目录执行 `./Start-Panel.cmd --open`，点页头的「Indeed · CTgoodjobs 职位浏览」。已有新版本工作台时可直接打开 [只读页](http://127.0.0.1:8765/frontend)。该页只提供搜索和读取。共用项目专用 Chrome 和登录配置，因此工作台对浏览和投递任务互斥。看完点「关闭专用 Chrome」，该按钮会关闭这个浏览器会话的全部标签。

1. 选择站点和方向。点击词条加入或移除，也可以每行输入一个词，点「更新搜索链接」。同一行按一个完整查询处理。每次点击队列里的词条只打开一个搜索页。下方网址是普通浏览器链接，不连接专用 Chrome。
2. 推荐先分别查 AI Engineer、AI Application Engineer 和 Python Developer。用 LLM Engineer、Generative AI、Machine Learning Engineer、Backend Developer 细分，用 Analyst Programmer、Programmer、人工智能、機器學習工程師 补充香港常用叫法。不要把所有技术拼成一个长查询。页面显示当前页职位数、这次新见数和当前会话累计数。同平台多个关键词共享去重集合，两平台分开计算。重新读取同一页时新增会变成 0。
3. 右栏已核对的 JD 可以直接展开。点击「读取详情」使用已解析的职位链接，另开或复用详情标签。「返回列表」切回列表标签。「下一页」只用本页验证过的链接，不推测是否有更多职位。Indeed 的独立 search_url 手动页码用传统偏移估算，工作台翻页不采用这个估算。
4. 在专用 Chrome 手动切卡、展开筛选项或弹窗后，点「读取当前页」。若站点另开标签，重新读取更新标签数量，再从下拉框选择对应编号读取。默认读取的是 Selenium 当前上下文，可能与眼前激活的标签不同。遇到登录、挑战或站外跳转时不自动跟进。不要为了抓表单去试点有可能直接提交的按钮。
5. 查看控件清单，按用途或文字筛选，展开查看问题、选项、状态、文档范围和 XPath。unknown 仍保留位置。用途由文字、标签和属性判断，不能据此断言点击后一定执行哪项操作。页面重绘后重新抓取。

## 数据流与替换

例如搜索 AI Engineer，`src/frontend/static/frontend.js` 向本机 `POST /api/frontend` 发出 plan 和单次 search。原有 `src/panel/server.py` 核对来源和任务状态，`frontend/session.py` 管理窗口，`catalog.search_plan` 构造 [Indeed HK](https://hk.indeed.com/jobs?q=AI+Engineer&l=Hong+Kong) 或 [CTgoodjobs](https://jobs.ctgoodjobs.hk/jobs/ai-engineer-jobs) 的链接。只允许 search、read、list、detail、next、plan、close。没有通用 URL 导航、按钮点击或投递接口。

`capture.js` 在克隆页面上标记动态可见性、点击线索和已选状态，`capture.py` 连续核对页面、读取站内可见 iframe 和第一层开放的 Shadow DOM。`indeed.py` 和 `ctgoodjobs.py` 提供 accepts、search_url 和 parse_page。各站分别返回 stage、jobs、next_url。换版优先更新相应站点解析和样例。站点通用操作由 `controls.inventory` 输出，定位只在当前快照内有效。尚未展开的动态控件、闭合 Shadow DOM、跨站 iframe 内容和纯事件委托元素可能不可见。

有完整描述时，`materials.recommendation` 调用旧工作台的 `select_resume`。缓存放在 `data_folder/frontend/resumes/`，核对站点、职位 ID、标题、公司、描述、档案和本机 PDF 摘要。不会读取 JobsDB 上传编号作为新站点的凭据。申请表中的 CV 单选项或下拉选项由 `saved_resumes` 单独识别，同名只提示，未证明平台文件字节一致。未保存整页 HTML、原始表单值和申请链接到本模块缓存。勿在共享记录里贴原始登录页或未脱敏的回放结果。

## 取证和验证范围

- [CTgoodjobs Python 真实访客搜索](https://jobs.ctgoodjobs.hk/jobs/python-jobs)核对到 30 张卡、左右分栏、搜索范围、关键词、地点、职能、日期、雇佣方式、薪资、经验、行业、学历、更多、重置、排序和翻页。卡片在 #job-list-pv 下，.jc-position、.jc-company、.jc-info、.jc-other 分别提供职位、公司、条件和时间。右栏 #jd-content 由 New Tab、标题、公司和可见 Apply Now 的 m_jobid 核对归属。#jd__desc 中只取正文，排除分享和其他职位。两个申请链接指向同一 jobApply.asp。核实了下一页链接 ?page=2，未完成逐页线上联调。
- [Indeed 公开搜索](https://hk.indeed.com/jobs?l=Hong+Kong&q=AI+engineer)通过公开检索核实搜索参数、岗位列表、详情及申请入口文字。直接 HTTP 返回 Blocked，浏览器访问审批超时。具体 DOM 属性、站内外分流、登录后问题与审阅页只做离线样例验证。
- 两站均未实测登录后申请，CTgoodjobs 访客申请网址的浏览器审批也超时。不能据此认定一定免问答、一键提交或站内 CV 已保存。后续用获准的真实页面分别核对选择 CV、附件、问题、审阅和外跳，仅抓取已展示控件，保持禁止提交。
- 共 316 项 Python 测试通过，含 27 项新增测试。真实本机 PDF 与示例岗位在临时缓存中先选中 Agent，第二次命中。JS 两个脚本通过语法检查，模拟 DOM 的选词、结果、控件筛选与换站通过。沙箱内无头 Chrome 启动失败，沙箱外测试自动审批两次超时，内置浏览器访问回环测试页也未获放行，未证实真实浏览器端到端运行。

## 本机复验

以下命令在项目根目录运行。回放读取本机 UTF-8 HTML，参数中的 URL 仅用于归属判断，不打开网站。不要在命令行写登录凭据或临时令牌。

```powershell
.\.venv\Scripts\python.exe -X utf8 -m src.frontend indeed --group "AI 应用" --keyword "Python Developer"
.\.venv\Scripts\python.exe -X utf8 -m src.frontend ctgoodjobs --keyword "AI Engineer"
.\.venv\Scripts\python.exe -X utf8 -m src.frontend ctgoodjobs --html .\page.html --url "https://jobs.ctgoodjobs.hk/jobs/python-jobs"
.\.venv\Scripts\python.exe -X utf8 -m unittest discover -s checks -p "check_*.py"
.\.venv\Scripts\python.exe -X utf8 -m checks.frontend_ui_smoke
```

最后一项只使用独立的无头 Chrome、本机回环和合成页面。它不访问招聘网站或使用真实账号。
