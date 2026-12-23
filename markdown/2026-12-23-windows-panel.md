# 2026-12-23 Windows 工作台复现与跨设备合并

## 本分支改动边界

分支 `env/windows-panel-repro-20261223` 从 `origin/feat/linkedin-form-reliability` 的 `988cbf8f5430e2356a828628e17066d93eb55c20` 建立。该版本是本次 fetch 后能看到的最新远端提交。另一台电脑可能有更新的本地改动。原目录的 `resort/crawling` 和远端 `main` 均未合并到本分支。

| 文件 | 改动与合并取舍 |
| --- | --- |
| `requirements-panel-win-py310.lock` | 为 Windows x64 / CPython 3.10.20 的工作台、基础离线 CLI 和 Word 检查锁定 64 个包的版本及 wheel 文件 SHA-256。若新分支新增依赖，需要在目标环境重新核对锁文件。 |
| `requirements.txt` | 移除指向错误项目的浮动 Git 依赖。2026-12-23 通过 GitHub 元数据核对，[旧地址](https://github.com/feder-cr/lib_resume_builder_AIHawk) 已解析为 [oss-invisible/selenium](https://github.com/oss-invisible/selenium)。未安装该项目。旧 `src.live_cli.run_jobsdb` 仍要导入原 `Resume`，恢复前需独立核实来源。保留另一台已有可用环境。 |
| `checks/panel_smoke.py` | 原测试会读取私人简历，干净检出时在计算文件摘要处失败。现在在临时目录创建 B 版虚构 PDF、九段 DOCX 和测试邮箱，运行后恢复工作目录。若目标分支已改变模板合同，请同步调整测试材料，保留生产校验。 |
| `README.md`、本文 | 标明启动路径、依赖范围、验证证据和合并办法。没有改动 `src/`、模型提示、投递权限或现有模板。 |

## 在另一台电脑复现

先看 `git status -sb` 和 `git log -1 --oneline`。若已有环境或未提交文件，保留现状，在新工作树中复现。下列命令从项目根目录运行，前提是当前 `python` 指向 Windows 64 位 Python 3.10.20，且目录没有已有的 `.venv`。使用 UTF-8 避免中文 Windows 的 GBK 解码错误。

```powershell
python -c "import sys, struct; assert sys.version_info[:3] == (3,10,20) and struct.calcsize('P') == 8"
python -m venv .venv
$py = ".\.venv\Scripts\python.exe"
& $py -X utf8 -m pip install --only-binary=:all: --require-hashes -r requirements-panel-win-py310.lock
& $py -X utf8 -m pip check
& $py -X utf8 main.py --help
& $py -X utf8 main.py plan
```

本机另在 `.venv/wheels` 缓存了安装包。具备同一缓存时可以在安装命令的 `install` 后加 `--no-index --find-links .venv/wheels`。虚拟环境和缓存不随 Git 迁移。单数 `requirement.txt` 只覆盖基础功能，复数 `requirements.txt` 保留旧依赖列表，两者都不能代替上述锁文件。

- 本次使用系统 Chrome 159.0.8154.110 和 [官方 ChromeDriver](https://googlechromelabs.github.io/chrome-for-testing/) 159.0.8154.112。此版本的 win64 驱动压缩包 SHA-256 为 `5FDD353DE54A18EB904C0C5DF5D98184E7DB6725CC95BBFD1848CB2E6BF8C269`。浏览器与 Word 由系统维护，不受 Python 锁文件控制。
- 电脑间 Chrome 版本可能不同。根据浏览器前三段版本选择匹配的官方 win64 驱动，放在 `%USERPROFILE%\.wdm\drivers\chromedriver\win64\<版本>\chromedriver-win64\chromedriver.exe`。基线代码会按路径字符串逆序选第一个缓存，升级浏览器后应复查所选路径和版本。若已有其他项目依赖的驱动，请保留原文件。
- 本机 WSL 是 Ubuntu 20.04.3、Python 3.8.10，PATH 未发现 Chrome、ChromeDriver、LaTeX、LibreOffice 或 pdftotext。旧设计文档记录了另一套机器环境。此锁文件只供 Windows 使用。
- 在 Windows 运行 `Start-Panel.cmd`，访问 [本机工作台](http://127.0.0.1:8765/)。启动后保持空闲。基线工作台 JobsDB 用 Chrome 打印 PDF，只有另测的 Word 路径要求桌面版 Word 和 pywin32。

## 复验与结果

```powershell
& $py -X utf8 -c "import sys, unittest; sys.path.insert(0, 'checks'); unittest.main(module=None)" check_entry check_screening check_panel_materials check_panel_launcher check_provider check_preparation check_fit check_panel_followup
& $py -X utf8 -m checks.word_smoke
& $py -X utf8 -m checks.linkedin_upload_smoke
& $py -X utf8 -m checks.panel_smoke
```

原始安装和从锁文件离线安装的第二个空环境都通过 `pip check`、38 项定向检查及三条本机冒烟检查。Word 实际导出虚构 DOCX 并回读 PDF。Chrome 实际运行本地模拟表单，检查缺答案暂停、复用与新上传、跳过与确认、两站模拟回执。主环境另测了工作台首页 HTTP 200、状态 idle、代码版本一致。三个模型客户端用虚构密钥完成本地初始化。没有请求外部模型、登录站点、上传私人附件或投递。未跑全量测试。

调用链从 `checks.panel_smoke.verify` 构造的职位开始。`pipeline.cycle` 解析本地页面，模拟评分返回 Software。`apply.jobsdb` 读取临时 B 版模板，由 `documents.render_letter` 在 Chrome 生成 PDF 并核对一页、公司及岗位。`apply.linkedin` 将简历摘要交给 `linkedin.review` 核对，再模拟确认。两站回执都写入临时 SQLite，由测试检查 Applied。只有测试使用虚构材料，实际运行仍需另行准备私人资料。

`main.py plan` 是只读预检。新工作树缺历史库、账户配置、模型密钥、履历和模板。恢复前要核对历史库，避免将已投岗位视为首次申请。具体输入见 [V1 说明](README.md) 和 [表单资料约定](2026-12-22-linkedin-forms.md)。不要通过 Git 迁移私人文件。基线忽略 `env/`、`document_folder/`、`data_folder/`，根目录的 `.env` 和任意 TOML 文件没有统一保护。

## 合并顺序

当另一台电脑的目标提交和本分支都可见时，在目标分支检查下列差异。若本分支只在本机存在，先通过获授权的同步方式取得提交。下列命令不修改工作树。

```powershell
$base = "988cbf8f5430e2356a828628e17066d93eb55c20"
$envBranch = "env/windows-panel-repro-20261223"
git log --oneline "$base..$envBranch"
git diff --stat $base $envBranch
git diff $base HEAD -- requirement.txt requirements.txt checks/panel_smoke.py src/panel/documents.py src/jobsdb/letter.py src/live_cli.py
```

以另一台的最新业务代码为准。优先移植锁文件和离线测试隔离逻辑，核对旧依赖是否已有可信替代。若另一台已重写工作台或材料接口，仅选取兼容的变更。合并后重新执行上述定向检查，特别核对模板段落、缓存和确认逻辑。

## 下一阶段提案，尚未实施

1. 先分开统计前置过滤、本地规则和模型评分。基线对同一段含强制粤语要求的视觉岗位描述，把 Computer Vision Scientist 在本地拦下，Computer Vision Researcher 则进入模型评分。工程类门槛为 6，其他类为 8。先用本人标注的想投、不想投、待定岗位回放，保留一组未用于调规则的职位，分别看想投岗位漏掉多少和推荐里有多少不想投。站外岗位的适配度和投递渠道单列。
2. 保留现有工作台。先实现独立的本地材料命令，输入岗位、私有经历证据和平台附件要求。第一轮把职责关联到事实编号，第二轮只改相应 LaTeX 文本和 Word 段落，第三轮按检查报告修复。只有明确必需时才生成求职信，要求未知时进入核对。
3. 真实编译后逐页核对 CV 两页、求职信一页。以用户认可的模板确定正文可用区，排除页脚，检查底部留白、段间空洞、越界、断行、文字提取和证据一致性。未达标保留草稿，不自动发送。稳定后再让其他 Agent 调同一命令。
4. 参考 [Resume Matcher 的按句修订与事实核查](https://github.com/srbhr/Resume-Matcher/blob/7a9fd39288cd94b2935092f0f762ad01c5b38fd9/apps/backend/app/services/writing_loop.py)、[JobOps 的职位事实核对和偏好评分](https://github.com/DaKheera47/job-ops/blob/606062d54b736fbe4e7c4043143d7bf25201744b/orchestrator/src/server/services/scorer.ts)、[resumery 的 PDF 实测反馈](https://github.com/ledq/resumery)。未复制第三方代码。接入自动提交前核实 [LinkedIn 自动化限制](https://www.linkedin.com/help/linkedin/answer/a1341543) 与 [JobsDB 条款](https://hk.jobsdb.com/terms)，仅使用获准渠道。
