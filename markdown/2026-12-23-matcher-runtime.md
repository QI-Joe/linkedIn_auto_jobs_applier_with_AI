# 2026-12-23 · Resume Matcher 本机运行与验收

> 2026-12-23 追加 [新电脑完整安装与集成手册](2026-12-23-matcher-setup.md)。下文的上游 PDF 求职信是早期探测用例。JobsDB 工作台当前只写纯文本。

同日整合补充。本文的默认求职信 HTTP 路由用于上游连通性检查。实际 [工作台材料流程](design/hk-application-harness.md) 发现该路由在模板内边距外再加 10 mm，会使部分草稿的署名单独换页。现由 `src/harness/matcher_bridge.py` 调用同版本上游打印函数，取消额外的上下边距、按回读结果调整水平边距。两种方式都使用原生模板。

## 适用范围

主项目分支 `feat/hk-application-harness` 沿用独立的 Python 3.10 工作台。材料服务另用 [Resume Matcher 1.4.0 固定版本](https://github.com/srbhr/Resume-Matcher/tree/7a9fd39288cd94b2935092f0f762ad01c5b38fd9) 的命令行、前端和 PDF 导出。该仓库位于主项目同级的 `Resume-Matcher-hk`，未修改上游受跟踪文件。上游的 `AGENTS.md` 和 `.claude/skills/resume-matcher/SKILL.md` 说明了命令行用法。

新增 [scripts/start_matcher.ps1](../scripts/start_matcher.ps1) 启动已安装的服务，单独运行时也能验证其状态。脚本只使用进程级环境变量，启动后恢复调用方环境。验证时已安装系统版 Google Chrome，后端 Playwright 使用它在本机渲染，两端均只监听 `127.0.0.1`。服务启动不会调用求职站点，也不需要把工作台的模型密钥写到外部项目。

## 在这台 Windows 电脑启动

先在主项目目录中运行下列命令。脚本会复用健康的本机服务。端口被其他不健康的服务占用时会停止，并保留已有进程。

```powershell
.\scripts\start_matcher.ps1
Invoke-RestMethod http://127.0.0.1:3000/api/v1/health
(Invoke-RestMethod http://127.0.0.1:8000/api/v1/status).agent_mode
```

健康响应应为 `healthy`，`agent_mode` 应为 `True`。浏览器可访问 [本机界面](http://127.0.0.1:3000/)。更换同级目录时使用 `-MatcherRoot` 传入外部仓库根目录。启动故障请检查外部仓库 `jobs/.work/service-*.err.log` 与 `service-*.out.log`。请勿将这些日志或该仓库的 `apps/backend/data/`、`jobs/.work/` 提交到 Git。重用旧机器上的数据库前先检查保存的 provider 和数据目录，以免把测试材料混入个人资料。

## 换机安装

在主项目目录执行，使用 64 位 CPython 3.14.6、Git、PowerShell、tar 和 Chrome。要求目标目录尚未存在，已有安装只需执行前一节。该方案使用上游哈希锁文件和模块入口，不要求安装全局 uv，也不更改系统 Node 版本。下载需要访问 GitHub、PyPI、nodejs.org 和 npm。每条外部命令应确认成功后再继续。

```powershell
$ErrorActionPreference = "Stop"
$project = (Get-Location).Path
python -c "import sys; assert sys.version_info[:3]==(3,14,6) and sys.maxsize > 2**32"
git clone --no-checkout --filter=blob:none https://github.com/srbhr/Resume-Matcher.git ..\Resume-Matcher-hk
Set-Location ..\Resume-Matcher-hk
git switch --detach 7a9fd39288cd94b2935092f0f762ad01c5b38fd9
python -m venv apps/backend/.venv
$py = ".\apps\backend\.venv\Scripts\python.exe"
& $py -X utf8 -m pip install --only-binary=:all: --require-hashes -r apps/backend/requirements-lock.txt
& $py -X utf8 -m pip check

New-Item -ItemType Directory -Path jobs/.work -Force | Out-Null
$file = "node-v26.13.1-win-x64.zip"
Invoke-WebRequest "https://nodejs.org/dist/v26.13.1/$file" -OutFile "jobs/.work/$file"
if ((Get-FileHash "jobs/.work/$file").Hash -ne "e2edda75bfb089654705cf65a13b58933bfd5f57148e8ebda916f58a2474f1f7") {
    throw "Node archive hash mismatch"
}
tar.exe -xf "jobs/.work/$file" -C jobs/.work
$node = (Resolve-Path jobs/.work/node-v26.13.1-win-x64).Path
$oldPath = $env:PATH
try {
    $env:PATH = "$node;$oldPath"
    Set-Location apps/frontend
    & "$node\npm.cmd" ci --ignore-scripts --no-audit --no-fund
} finally {
    $env:PATH = $oldPath
    Set-Location $project
}
.\scripts\start_matcher.ps1
```

## 接入主工作台

假设 JobsDB 抓取到一份数据工程师 JD。工作台先把岗位和可用的履历证据交给评分与写作流程，随后用上游 CLI 存入数据和渲染。第一步读取版本、主简历数和模板列表。

```powershell
Set-Location ..\Resume-Matcher-hk\apps\backend
$env:LLM_PROVIDER = 'agent'
$env:FRONTEND_BASE_URL = 'http://127.0.0.1:3000'
$py = '.\.venv\Scripts\python.exe'
& $py -X utf8 -m app.mcp_server.cli get_status
```

- 用相同 Python 入口执行 `<工具名> -`，向标准输入传 UTF-8 JSON 对象，读标准输出 JSON 并核对退出码。大文件可使用 `@绝对路径`，不要把个人资料作为命令行参数。
- 先用 `get_resume` 取得指定主简历的完整 `resume_data`，避免使用测试默认值。由 `add_job` 保存 JD 与关键词，按返回的 `job_id` 调 `tailor_and_verify`，传入 `source_resume_id`、改好后的 `resume_data`、`max_pages=2` 和 **`track_application=false`**。不设置最后一项时，上游可能错误地把草稿记为已投递。这里不能开启 `print_settings.cv_mode`，开启后会忽略页数上限。
- 有 `saved=true` 后保留返回的 `resume.resume_id`。渲染失败时改用 `verify_resume` 复查，后续修订用 `update_resume`，避免重复创建。用 `export_resume_pdf` 传 `resume_id`、新文件的绝对 `output_path` 和同一份 `print_settings`。
- 需要求职信时，对副本调用 `set_cover_letter` 写入 `content`，再访问 `GET http://127.0.0.1:8000/api/v1/resumes/{resume_id}/cover-letter/pdf?pageSize=A4`。检查 HTTP 200、PDF 文件头、页数、正文和底部留白。两份文件仍由主项目独立核对，不将简历工具的保存状态当作求职站点回执。若更换导出引擎，只需替换工具及 PDF 请求部分。

## 本机结果与限制

2026-12-23 使用全新隔离环境安装，`pip check` 通过。脚本启动后再次运行能复用服务。端口 3000、8000 均实测仅绑定 127.0.0.1。官方 CLI 的 `get_status`、创建虚构主简历、读取主简历、加入虚构岗位、保存并验证副本、设置求职信、导出 PDF 均运行成功。通过 `list_applications` 验证当次投递跟踪表有 0 条记录。该实验没有调用付费模型或招聘账号。

| 虚构样本 | 实际 PDF | 文字回读及目视核对 |
| --- | --- | --- |
| Runtime Probe 短简历 | 1 页 A4，26,984 字节 | 姓名、项目和 SQL 可读，最后一个非空字符下方留白 132.23 毫米 |
| Sample Weather Systems 求职信 | 1 页 A4，46,984 字节 | 公司、结尾和姓名可读，下方留白 77.44 毫米 |

这是为验证连接而准备的短样本。上游关键词综合分 95.3、写作分 96、`issues=[]`，简历仍只有一页，求职信也有明显空白。两个结果均不能证明写满指定页数。独立检查时需用真实模板上的目标正文区域，避免只靠页数和模型评分。上述证据快照仅在本机外部仓库 `jobs/.work/probe-{cv,letter}.{pdf,png}` 和 `jobs/.work/probe-verify.json`，不含真实履历。用于复现的测试主简历标题含 `Runtime Probe`，首次创建成为此独立数据库的默认主简历。正式使用须显式选择本人的主简历 ID。
