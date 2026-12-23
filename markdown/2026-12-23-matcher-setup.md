# 在另一台 Windows 电脑复现工作台与 Resume Matcher

2026-12-23 · 配套 [三模式工作台交接](2026-12-23-jobsdb-full.md) 与 [Python harness 入门](2026-12-23-harness-guide.md)。本机已核验解释器版本、外部仓库提交、依赖、三个端口、主简历对齐、真实材料打印和文本回读。另一台电脑尚未执行全新安装。以下路径面向 Windows x64，当前代码没有验证 Ubuntu 的安装与启动。

## 一、两个仓库如何连起来

主项目负责决定“给谁准备哪些材料”，Resume Matcher 管理一份结构化主简历、草稿副本、评分和浏览器打印。本机保留上游为独立 Git 仓库，固定在 [Resume Matcher 7a9fd392](https://github.com/srbhr/Resume-Matcher/tree/7a9fd39288cd94b2935092f0f762ad01c5b38fd9)。没有把它的提交历史合并进主项目，没有使用 Git 子模块。我们的启动脚本、Python 适配器、事实核验桥接和测试均随主仓库推送。只拉取主仓库并不会自动安装外部工具。

```text
D:\CodeArea\Python\
├── linkedIn_auto_jobs_applier_with_AI-reliability\    主仓库，目录名可变
│   ├── .venv\Scripts\python.exe                      CPython 3.10.20 x64
│   ├── scripts\start_matcher.ps1
│   ├── src\panel\                                    工作台与任务
│   ├── src\harness\                                  模型、材料与 Matcher 适配器
│   ├── env\                                          私有配置
│   └── data_folder\                                  历史、预算、草稿、日志
└── Resume-Matcher-hk\                                必须与主仓库同级
    ├── apps\backend\.venv\Scripts\python.exe         CPython 3.14.6 x64
    ├── apps\backend\data\                            本机上游数据
    ├── apps\frontend\node_modules\
    └── jobs\.work\node-v26.13.1-win-x64\node.exe
```

两个 Python 进程使用各自锁文件。主项目通过子进程和回环 HTTP 调用上游，不需要把上游源码复制到主项目的 `src`。启动脚本支持单独传 `-MatcherRoot`，但 [Matcher 构造函数](../src/harness/matcher.py) 默认仍从主仓库的父目录找 `Resume-Matcher-hk`。只改启动路径会出现“网页能打开，生成却找不到解释器”的情况。复现请直接使用上图目录。

| 进程 | 谁启动 | 如何检查 | 负责什么 |
|---|---|---|---|
| Python 工作台 | `Start-Panel.cmd` → `src.panel.launcher` → `main.py panel` | `127.0.0.1:8765/api/status` | 网页、任务、浏览器、预算、历史 |
| Matcher 后端 | `scripts/start_matcher.ps1` → 上游 Python 执行 `-m app.main` | `127.0.0.1:8000/api/v1/health` | 简历存储和 HTTP PDF 导出 |
| Matcher 前端 | 同一脚本 → 私有 Node 启动 Next.js 开发服务 | `127.0.0.1:3000/api/v1/health` | 本机编辑界面、后端代理、打印页面 |
| 上游工具调用 | `Matcher.call` 按需启动短时 Python 子进程 | 退出码为 0 且标准输出能解析为 JSON | 读取主简历、保存岗位、副本、核验 |

## 二、在新电脑第一次安装

需要 Git、PowerShell、tar、系统 Chrome、与本机 Chrome 匹配的 ChromeDriver，以及两套 64 位 CPython。下面用 `py -3.10` 和 `py -3.14` 表示已安装的解释器。用 `py -0p` 核对路径。若使用 Conda，可以改成 `& "完整路径\python.exe"`。这里使用两个版本的目的在于复现这台电脑的依赖组合。

以下命令适用于**全新空目录**。任一外部命令退出码非零应停止检查。已有同名项目时先运行 `git status -sb` 和 `git log -1 --oneline`。不要覆盖另一台电脑的修改。已有主仓库也可以照 [跨机合并说明](2026-12-23-hk-harness.md) 建立新的工作树。

### 1. 取得主仓库和工作台环境

```powershell
$ErrorActionPreference = "Stop"
$base = "D:\CodeArea\Python"
New-Item -ItemType Directory -Path $base -Force | Out-Null
Set-Location -LiteralPath $base
if (Test-Path .\hk-panel) { throw "hk-panel 已存在，请先检查已有工程" }
git clone --branch feat/hk-application-harness https://github.com/QI-Joe/linkedIn_auto_jobs_applier_with_AI.git hk-panel
if ($LASTEXITCODE) { throw "主仓库下载失败" }
Set-Location .\hk-panel
$project = (Get-Location).Path
git status -sb
git log -1 --oneline
py -3.10 -c "import sys; assert sys.version_info[:3]==(3,10,20) and sys.maxsize>2**32"
if ($LASTEXITCODE) { throw "核对 Python 3.10.20 x64" }
py -3.10 -m venv .venv
$panelPy = Join-Path $project ".venv\Scripts\python.exe"
& $panelPy -X utf8 -m pip install --only-binary=:all: --require-hashes -r requirements-panel-win-py310.lock
if ($LASTEXITCODE) { throw "工作台依赖未安装完成" }
& $panelPy -X utf8 -m pip check
```

若要精确复现某次推送，在干净副本中记录并固定该次完整提交号。分支可能随以后开发移动。Chrome 和驱动安装位置参见 [Windows 工作台运行环境](2026-12-23-windows-panel.md)。

### 2. 下载独立的 Resume Matcher

接着在同一个 PowerShell 窗口执行。`--no-checkout` 先取得 Git 记录，`git switch --detach` 再检出已验证提交，避免上游默认分支变化。执行后看到 HEAD detached 是预期状态。

```powershell
Set-Location -LiteralPath $project
if (Test-Path ..\Resume-Matcher-hk) { throw "已有 Matcher，请先检查版本和私人数据" }
git clone --no-checkout --filter=blob:none https://github.com/srbhr/Resume-Matcher.git ..\Resume-Matcher-hk
if ($LASTEXITCODE) { throw "Matcher 下载失败" }
Set-Location ..\Resume-Matcher-hk
$matcherRoot = (Get-Location).Path
$pin = "7a9fd39288cd94b2935092f0f762ad01c5b38fd9"
git switch --detach $pin
if ((git rev-parse HEAD) -ne $pin) { throw "Matcher 版本不符" }
py -3.14 -c "import sys; assert sys.version_info[:3]==(3,14,6) and sys.maxsize>2**32"
if ($LASTEXITCODE) { throw "核对 Python 3.14.6 x64" }
py -3.14 -m venv apps/backend/.venv
$matcherPy = Join-Path $matcherRoot "apps\backend\.venv\Scripts\python.exe"
& $matcherPy -X utf8 -m pip install --only-binary=:all: --require-hashes -r apps/backend/requirements-lock.txt
if ($LASTEXITCODE) { throw "Matcher 依赖未安装完成" }
& $matcherPy -X utf8 -m pip check
```

### 3. 安装项目内的 Node 和前端

```powershell
Set-Location -LiteralPath $matcherRoot
New-Item -ItemType Directory -Path jobs/.work -Force | Out-Null
$file = "node-v26.13.1-win-x64.zip"
Invoke-WebRequest "https://nodejs.org/dist/v26.13.1/$file" -OutFile "jobs/.work/$file"
$expected = "e2edda75bfb089654705cf65a13b58933bfd5f57148e8ebda916f58a2474f1f7"
if ((Get-FileHash "jobs/.work/$file" -Algorithm SHA256).Hash -ne $expected) { throw "Node 包摘要不符" }
tar.exe -xf "jobs/.work/$file" -C jobs/.work
if ($LASTEXITCODE) { throw "解压 Node 失败" }
$node = (Resolve-Path jobs/.work/node-v26.13.1-win-x64).Path
$oldPath = $env:PATH
try {
    $env:PATH = "$node;$oldPath"
    Set-Location apps/frontend
    & "$node\npm.cmd" ci --ignore-scripts --no-audit --no-fund
    if ($LASTEXITCODE) { throw "前端依赖安装失败" }
} finally {
    $env:PATH = $oldPath
    Set-Location -LiteralPath $project
}
```

## 三、以后每次怎么启动

从主仓库根目录执行。启动命令只管理本机进程，不自动发起求职任务。

```powershell
.\scripts\start_matcher.ps1
.\Start-Panel.cmd --no-open
(Invoke-RestMethod http://127.0.0.1:8765/api/status).state
(Invoke-RestMethod http://127.0.0.1:8000/api/v1/status).agent_mode
(Invoke-RestMethod http://127.0.0.1:3000/api/v1/health).status
```

正常空闲时依次看到 `idle`、`True`、`healthy`。浏览器打开 [投递工作台](http://127.0.0.1:8765/) 或 [Resume Matcher](http://127.0.0.1:3000/)。只需要本机筛选时，材料服务可以不启动。首次渲染可能需要等待前端编译。

[scripts/start_matcher.ps1](../scripts/start_matcher.ps1) 先检查端口，对已健康的服务直接复用。遇到端口被其他服务占用会停止。它设置子进程的 `LLM_PROVIDER=agent`、回环地址、`FRONTEND_BASE_URL` 和 `BACKEND_ORIGIN`，启动完恢复父进程环境。它不把 OpenRouter 密钥写进上游仓库。上游运行日志在 `jobs/.work/service-*.log`。升级主项目后仅在工作台空闲时运行 `.\Start-Panel.cmd --restart --no-open`，再刷新旧页面。

## 四、主简历、经历和密钥如何迁移

Git 没有私人资料。复现同一套材料需要通过本人掌控的安全渠道转移必要的文件。不要在新电脑打开真实申请前把空的本地历史当作从未申请。

| 本机资料 | 新电脑处理方法 |
|---|---|
| `env/secrets.yaml` | 私下配置 `openrouter_api_key` 或使用 `OPENROUTER_API_KEY`。不要改公开示例。不要同时放 secret.yaml 和 secrets.yaml |
| `env/harness_profile.json` | 比照 [虚构样本](../checks/fixtures/harness/profile.json) 维护 prefer、avoid、facts。技术摘要和偏好会进入模型。先移除姓名、电话、学校、雇主、项目专名。每条 fact 的 detail 要和主简历某一条描述完全相同且唯一，另准备已核实的第一人称 letter 段落 |
| `env/matcher_master.json` | 本机最初导入的结构化资料。实际运行以 Matcher 数据库内主简历为准，若后来在界面编辑过，应通过 get_resume 重新导出最新的 resume_data。原始 PDF、Word、Overleaf 和结构化主简历分别备份 |
| `env/matcher_id.txt` | 指向当前上游数据库中的个人主简历。全新导入会得到新 ID，不能直接复制旧 ID 并假定可用 |
| `data_folder/job_history.sqlite3`、`data_folder/resume_versions/` | 同一账号要核对投递历史、未知回执和上传版本。停用两边服务后备份，已有数据库不能直接相互覆盖。运行中的 SQLite 可以用 Python 的 Connection.backup 做一致性备份 |
| `data_folder/harness/openrouter.sqlite3` | 累计预算在本机记录。迁移时不要让多台电脑各自重复使用全部额度 |
| `data_folder/harness/jobs/` | 本机草稿和来源。跨机主简历 ID 或内容变化会触发待核对，保留原稿，不手改指纹。浏览器登录、Cookie 和私有截图不要提交或塞进工程压缩包 |

### 只在新空库中导入一次

如已有同一主简历，直接通过本机 Matcher 的 `list_resumes` 和 `get_resume` 确认身份并在主项目填写正确 ID。下面示例专供新库，要求 `env/matcher_master.json` 是完整的 resume_data 对象，顶层包含 personalInfo、summary 等。把示例保存到主项目根目录的临时脚本，用主项目 Python 运行。在旧库上无需重复创建。若写入时中断，先用 list_resumes 检查是否已经创建成功。

```python
import json
from pathlib import Path
from src.harness.matcher import Matcher

def import_once() -> None:
    target = Path("env/matcher_id.txt")
    if target.exists():
        raise FileExistsError("已有主简历 ID，停止导入")
    data = json.loads(Path("env/matcher_master.json").read_text(encoding="utf-8-sig"))
    if not data["personalInfo"]["name"].strip():
        raise ValueError("缺少已核实的姓名")
    matcher = Matcher()
    created = matcher.call("create_master_resume", resume_data=data, title="Personal master")
    key = created["resume_id"]
    stored = matcher.call("get_resume", resume_id=key)
    if stored.get("is_master") is not True or stored["resume_id"] != key:
        raise ValueError("主简历未确认，请查看本机 Matcher")
    with target.open("x", encoding="utf-8") as handle:
        handle.write(key)

import_once()
```

本轮核对了上游 create_master_resume 的参数和返回结构，未在已有个人数据库重复导入。需要字段规范时可通过 `Matcher().call("get_resume_schema")` 查询本机固定版本。另一种迁移方式是离线备份和恢复完整上游数据库，这需要核对同版本、数据目录和已有内容，不能把两个不同库直接拼在一起。

### 只读自检

以下 Python 在本机实测通过。可以在主项目目录用 `.\.venv\Scripts\python.exe -X utf8 -` 读取标准输入，或保存为临时脚本运行。它不请求 OpenRouter，不向招聘网站发请求，不打印履历原文。

```python
import json
from pathlib import Path
from urllib.request import ProxyHandler, build_opener

from src.harness.matcher import Matcher
from src.harness.screen import Profile
from src.panel.launcher import status

def check_local_setup() -> None:
    panel = status()
    if not panel or panel["outdated"]:
        raise RuntimeError("工作台未启动或没有加载最新代码")
    print("panel", panel["state"])
    http = build_opener(ProxyHandler({}))
    for port in (8000, 3000):
        with http.open(f"http://127.0.0.1:{port}/api/v1/health", timeout=15) as response:
            if json.load(response).get("status") != "healthy":
                raise RuntimeError(f"服务未就绪 {port}")
    with http.open("http://127.0.0.1:8000/api/v1/status", timeout=15) as response:
        if json.load(response).get("agent_mode") is not True:
            raise RuntimeError("材料服务未启用 agent 模式")
    profile = Profile.load(Path("env/harness_profile.json"))
    key = Path("env/matcher_id.txt").read_text(encoding="utf-8-sig").strip()
    master = Matcher().call("get_resume", resume_id=key)
    if master.get("is_master") is not True or master.get("resume_id") != key:
        raise RuntimeError("请选择已核对过的主简历")
    data = master["resume_data"]
    lines = []
    for section in ("workExperience", "personalProjects"):
        for entry in data.get(section, []):
            lines.extend(entry["description"])
    for fact_id, fact in profile.facts.items():
        if lines.count(fact.detail) != 1 or not fact.letter.strip():
            raise ValueError(f"请核对 {fact_id} 的经历原文或求职信段落")
    print("matcher ready, aligned facts", len(profile.facts))

check_local_setup()
```

## 五、一次工作台调用实际经过哪些接口

假设某个职位希望应聘者维护 Python 工具和 SQL 数据导入。下面沿一条完整调用链看每个文件的作用。

1. `src/panel/static/panel.js → Plan.parse → Task.run → pipeline.cycle/process`。浏览器把模式转为几个参数。工作台从完整的 Job 开始，历史库先排除已投和回执未知的岗位。
2. `Screen.evaluate → harness.screen.evaluate → Router.ask`。主仓库调用 OpenRouter，拿到经历编号和复核结果，执行 Python 校验。只传岗位、偏好、脱敏技术摘要和必要的结构化结果。姓名、签名、完整履历与 PDF 留在本机。
3. `pipeline.prepare_materials → workflow.ensure_jobsdb_draft`。没有写入痕迹时调用 `prepare_job`。有完整记录时核对来源指纹和真实主简历。若需生成，`requirements.extract` 和 `writer.choose` 分别提取 JD 要求和选择经历。`writer.adapt` 在主简历副本内排序，原单位和项目归属保持不变。
4. [matcher.py](../src/harness/matcher.py) 的 `Matcher.call` 用 `subprocess.run` 启动外部仓库自己的解释器。工作目录为 `Resume-Matcher-hk/apps/backend`。概念上相当于运行 `python -X utf8 -m app.mcp_server.cli get_resume -`。末尾的短横线表示从标准输入读取 JSON。父进程使用 input 传字节，读取标准输出并解析 JSON。工具命令行内部走上游 MCP 客户端和服务，不需要另外启动常驻 MCP 服务。
5. 第一次 `get_resume` 读取明确的主简历 ID。`add_job` 接收 JD 和技能分组，返回上游的 job_id。它与招聘平台的数字职位编号用途不同。`tailor_and_verify` 接收 source_resume_id、这个上游 job_id、整理后的 resume_data 和排版参数，显式传 `track_application=False`。保存结果给出副本 resume_id。回读副本，确认 parent_id、正文和事实核对结果。
6. CV 由短时工具和常驻服务合作完成。`Matcher.pdf` 对本机 `http://127.0.0.1:8000/api/v1/resumes/{resume_id}/pdf` 发 GET，请求参数包含版式。后端使用浏览器渲染前端打印页。主仓库保存候选 PDF 并测量文字区域，最多三次。模板名称叫 latex，实际为 Chromium 打印的 Letter 纸页面，不依赖 Overleaf 源文件。
7. JobsDB 求职信由 `writer.letter_text` 在主项目中用已核实段落组装，`prepare.checked_letter` 让 [matcher_bridge.py](../src/harness/matcher_bridge.py) 在上游虚拟环境内调用 `fact_violations` 检查术语和数字。传给检查器的是逐段原始事实和候选表达。JobsDB 只写 UTF-8 文本，不调用 set_cover_letter，不上传信件文件。其他显式 PDF 信件流程另有 `print_letter` 桥接。
8. 清单核验成功后，材料模式可以结束。完整模式再检查当前页面与同岗 JD，`apply.jobsdb` 读取 CV 和文本，核对简历编号、重绘后的文本及审阅页。只有工作台自己的历史库处理提交占位和回执。上游的 saved=true 只代表副本已保存。

将来替换 Resume Matcher 时，保留 `Matcher.call`、`tailor`、`pdf` 需要的数据和核验结果，或在新适配器中翻译字段。先跑 [模拟材料测试](../checks/check_jobsdb_prepare.py)，再用一份核实过的本机岗位生成并检查两页 PDF。不要让排版工具负责决定投不投。

## 六、出现问题先检查哪里

| 现象 | 首先定位 |
|---|---|
| 8765 正常但生成失败 | 工作台和材料服务是两个项目，检查 8000 的 agent_mode 和 3000 的代理健康检查 |
| 界面正常却读不到主简历 | 核实实际启动的仓库目录、上游数据库和 matcher_id.txt 是否属于同一环境 |
| 已保存草稿但没有 CV.pdf | 查看 matcher.json、report.json、cv-*.json、verify.json。中断可能发生在保存副本之后，避免重复写入 |
| PDF 服务超时 | 核对 3000 打印页、系统 Chrome、8000 错误日志。不能靠换成通用简历继续 |
| 主简历原文未对齐 | 检查 facts 的 detail 是否逐字出现一次，尤其是空格、标点及项目归属 |
| 页面还是两个复选框 | 确认当前工作树和提交，工作台空闲时重启并刷新页面。不要恢复旧的真实投递任务 |

更多本机安装背景见 [Matcher 首次验收记录](2026-12-23-matcher-runtime.md)。本次三模式中的文本求职信按本文执行。
