# 香港岗位工作台 · 分支使用和跨设备合并

> 2026-12-23 第三次更新。下文双轮不能提交的限制只适用于旧版本及 LinkedIn。JobsDB 新版可选 [完整申请](2026-12-23-jobsdb-full.md)，配置见 [跨电脑安装](2026-12-23-matcher-setup.md)。

> 2026-12-23 在 `79f8c78` 后追加 [JobsDB 缺件修复和回归说明](2026-12-23-jobsdb-text.md)。后续合并请同时保留材料生成、工作台消费、页面回读和测试。

本分支 `feat/hk-application-harness` 的起点为 `origin/feat/linkedin-form-reliability` 的 `988cbf8`，先经过 Windows 环境提交 `4635ce7`，再增加本次功能。没有合入另一台电脑的未发布代码、原目录的 `resort/crawling` 或 `main`。设计与替换边界见 [岗位到草稿的调用链](design/hk-application-harness.md)。其他香港来源及对 JobOps 的取舍见[渠道调研](2026-12-23-hk-channels.md)。

## 在另一台电脑从 GitHub 接手

如果项目目录里已有本地修改，保留该目录和分支。进入原项目根目录，执行下列只读检查。若没有该仓库，可直接用 `git clone --branch feat/hk-application-harness https://github.com/QI-Joe/linkedIn_auto_jobs_applier_with_AI.git` 并跳至下一节。

```powershell
git status -sb
git fetch origin
git log --oneline --left-right HEAD...origin/feat/hk-application-harness
git diff --stat HEAD...origin/feat/hk-application-harness
```

若要并排试跑，确保同名工作树和本地分支尚不存在，然后执行下列命令。工作树共享 Git 历史，但文件、虚拟环境和本地配置互相独立。

```powershell
git worktree add -b review/hk-harness ..\hk-harness-review origin/feat/hk-application-harness
Set-Location ..\hk-harness-review
git log -3 --oneline
```

先核对两笔改动。环境提交是 `4635ce7`，双站表单、筛选、材料与验收代码是 `ebabdb4`。其后的说明提交补充了远端接手方法。不要在有修改的旧目录覆盖文件。要保留另一台电脑自己的更新时，从它的最新已提交版本另建集成分支，按文末逐模块合并。只想试用时无需合并。

## 启动和输入

本机已验证 Windows x64、CPython 3.10.20、Chrome 和 65 个锁定依赖，含 PDFium。上一个提交锁定 64 个，本次增加 PDFium。旧文档中的 Ubuntu 路线没有在本分支验证。请保留旧版 Word 和 LaTeX 材料。新模板名 latex，实际由 Chromium 打印。

新机器先按 [Windows 环境说明](2026-12-23-windows-panel.md) 在新工作树安装当前锁文件。准备材料还需要按 [独立 Resume Matcher 环境](2026-12-23-matcher-runtime.md) 安装上游 `7a9fd392`，不修改上游源码。以下命令从主项目根目录运行。

```powershell
$py = ".\.venv\Scripts\python.exe"
& $py -X utf8 -m pip check
& $py -X utf8 main.py harness --budget
.\scripts\start_matcher.ps1
.\Start-Panel.cmd --no-open
```

访问 [工作台](http://127.0.0.1:8765/) 和 [本机材料服务](http://127.0.0.1:3000/)。启动服务不会自动搜索。默认选择 OpenRouter 双轮复核。两站均可勾选「匹配后生成草稿」，只处理 strong、stretch。JobsDB 默认生成纯文本求职信，LinkedIn 在正文明确要求时附信。双轮复核不能提交。工作台的 JobsDB 申请入口单独读取核对过的本机逐岗草稿，不再加载 Word 模板。旧版独立 JobsDB CLI 的简历库来源问题仍见前文。

| 私有输入 | 谁读取、怎么准备 |
| --- | --- |
| `env/secrets.yaml` | 只在这里写入 `openrouter_api_key`，也可用 `OPENROUTER_API_KEY`。双轮路径也接受单数文件名，两份不可共存。原示例中的疑似凭据已换成空值。不要在受跟踪示例中放真实值 |
| `env/harness_profile.json` | 参考 [合成样例](../checks/fixtures/harness/profile.json)。prefer、avoid、facts 的编号和 detail 会发送给模型。heading 为名词短语，focus_heading 可选，用于比较更具体的写法。short 为短描述。生成求职信还须提供 letter 第一人称段落。样例只供评分，写信前需补齐。发出前删除姓名、联系信息、学校、雇主、项目名 |
| 主简历及 `env/matcher_id.txt` | 使用已核对的结构化主简历。上游 CLI 的 get_resume_schema、create_master_resume、list_resumes 与 get_resume 可用于本机导入及确认。仅把对应主简历 ID 写进此文件，不能假定默认项属于本人。每条 detail 须逐字出现在 workExperience 或 personalProjects 的 description 内且仅出现一次。不要公开主简历、个人文件夹、服务数据库或日志 |
| `data_folder/job_history.sqlite3` | 两站命令行读取工作台的 browser-detail 记录。另一台设备的历史库和提交回执应独立备份核对。空库不能证明从未投递 |

同一工作台的 OpenRouter 新旧入口共享 `data_folder/harness/openrouter.sqlite3`。上限为累计 5 美元，不随重启重置，不跨电脑同步。只看预算不发模型请求。模型名称和价格见 [router.py](../src/harness/router.py)，旧版请求另由 [legacy_budget.py](../src/harness/legacy_budget.py) 在发送前检查。真实调用会产生费用。

## 直接使用命令行

```powershell
# 只读查看帮助或本机用量
& $py -X utf8 main.py harness --help
& $py -X utf8 main.py harness --budget

# 下面三条会用模型。数字替换为本机已有的真实岗位编号
& $py -X utf8 main.py harness --platform jobsdb --job-id 123 --draft
& $py -X utf8 main.py harness --platform linkedin --job-id 456 --draft --letter required
& $py -X utf8 main.py harness --lever https://jobs.lever.co/intropic/4a3e66e5-da8c-4247-a596-f6b36167907c
```

只复核时省略 `--draft`。生成材料时 `--letter none` 跳过求职信，`--letter required` 用于已核实必填的情况。JobsDB 默认 text。其他来源默认 unknown，只识别明确措辞。对同一 ID 重复执行会拦截创建，不能靠再次运行追加附件。

输出位于 `data_folder/harness/jobs/<platform>/<id>/`。先读 screen.json、selection.json、requirements.json，查看入选理由、经历顺序及技能取舍。before.json 与 verify.json 是同一职位条件下的主简历、最终草稿检查。若比较了两组写法，另见 headings.json。以 manifest.json 确认成功，读取 CV.pdf 和可选的 Cover-Letter.pdf，逐页 PNG 可回看。写入中断时先核对 matcher.json 和上游已有记录。缺少清单的目录不准直接作为投递材料。此版不自动覆盖或续写已有草稿。

## 分模块合并

| 合并范围 | 保留的行为及容易冲突的地方 |
| --- | --- |
| `src/harness/`、`main.py`、`scripts/start_matcher.ps1`、锁文件 | 独立模型与材料流程。入口必须在旧 --platform 路由前分流。新模型请求只带白名单字段。上游写入须保留显式主简历编号与 track_application=False |
| `src/preparation/history.py`、`src/panel/browser.py`、两站 scraper | 确认一个快照的职位身份及完整正文。保留另一台机器更新的 DOM 选择器，重放换页、折叠正文及旧职位残留场景 |
| `src/linkedin/questions.py`、`review.py`、`src/jobsdb/draft.py`、`jobsdb_easy_applier.py`、`src/panel/apply.py` | 验证按钮重建、原位回滚、可见资料页、文件名、回执。合并时保留最新表单逻辑，把提交与等待分开。两份旧 JobsDB 单岗检查也要传递答案复读回调 |
| `src/panel/` 的模型、任务配置、统计、预览及静态页面 | 保证前后端一起升级。新模式的提交禁用由后端再次校验。预览按任务、岗位和审批令牌绑定，旧图不能用于审批 |
| `src/utils/llm_providers.py`、`checks/check_provider.py`、`data_folder_example/secrets.yaml` | 旧 OpenRouter SDK 也要走预占和结算。合并时只保留空示例。不要把历史示例或本地配置带进冲突解决结果 |

在目标仓库先检查 `git status -sb`、`git log -1` 和 `git merge-base`。若通过随附增量包传递，目标仓库必须已包含 `988cbf8`。以下操作只导入新引用，不覆盖当前分支。

```powershell
git bundle verify ..\hk-harness.bundle
git fetch ..\hk-harness.bundle feat/hk-application-harness:refs/remotes/local-bundle/hk-harness
git log --oneline 988cbf8..local-bundle/hk-harness
git diff --stat HEAD...local-bundle/hk-harness
```

在另一台电脑的最新代码上另建集成分支。若没有环境提交，先挑选 `4635ce7`，再挑选功能提交。若已有等效环境，只合并功能提交并单独核对新增的 PDFium 锁。独立 Resume Matcher、密钥、经历、Chrome 资料、历史库、证据页面均不在 Git 包内。

## 2026-12-23 追加修复 · JobsDB 首页等待超时

本修复基于 `d50096b`。跨机挑选提交时，在 `ebabdb4` 后一并合入本次 JobsDB 首页修复。前一版将原先用于 LinkedIn 的搜索地址校验接到了 JobsDB，测试页面一直保留请求里的 `page=1`，因此漏掉了首页自动移除这个参数的行为。

复现时，JobsDB 搜索从 `/ai-engineering-jobs?daterange=14&page=1` 变为 `/ai-engineering-jobs?daterange=14`。日期和关键词相同。原来的 `panel.search.same_search` 每次都返回 False，导致 `panel.browser.listing` 在解析卡片前就退出本轮轮询。16 秒后只显示笼统的列表错误。

现在仅对香港 JobsDB 将缺失的 page 解释为第一页。第二页及以后必须显式匹配页码。空页码、重复页码、换关键词、日期变化或缺失仍然拦截。两次连续的卡片校验和独立的站点验证拦截均保留。JobsDB 超时会指出页码和最后等待的条件，包括地址、页面加载、缺卡片或卡片变化。LinkedIn 登录与审批逻辑未修改。

复测命令在项目根目录运行。第二条使用本机 Chrome 和虚构表单，不访问招聘账号。

```powershell
& $py -X utf8 -m unittest -q checks.check_fetch checks.check_panel checks.check_linkedin_forms checks.check_runtime checks.check_harness
& $py -X utf8 -m checks.check_fetch_smoke
```

原版新增的三项回归检查均失败。修复后 72 项相关测试通过。本地 Chrome 用省略首页页码的地址进行了两轮，均从列表进入详情、全文评分、问答、资料、审阅和模拟回执。仅验证网址时，实际浏览器记录中的两个地址均通过新校验。独立的线上无头检查遇到 Cloudflare，已停止。仍未确认在线卡片和真实账号的完整流程。请勿将真实岗位页面、浏览器历史或含账号信息的截图加入 Git。

## 首次排查

| 现象 | 首先检查 |
| --- | --- |
| 工作台没有双轮复核或草稿开关 | 核对当前工作树和提交，旧任务空闲后从本目录启动 `.\Start-Panel.cmd --restart --no-open`，刷新浏览器 |
| 模型未发送或暂停 | 看运行记录和 `main.py harness --budget`。正文过短、疑似提示指令、价格上限、未结算的网络失败都会阻止后续判断，切勿直接清空账本 |
| 材料服务启动后看不到主简历 | Git 不携带私人数据。检查本机 3000 和 8000 两端服务是否来自同一上游目录，核实上游主简历编号和本机 profile |
| 只有 CV，没有求职信 | 检查 manifest.json 的 letter。JobsDB 工作台只接受 text 及对应的 Cover-Letter.txt，其他平台在未确认必须提供时可能只生成 CV |
| 同一岗位提示已有写入 | 先看 matcher.json 的 pending 和上游草稿，检查是否已生成或被人工编辑。删除标记后强行重试可能重复创建 |
| 按钮没有继续 | 先核对岗位身份、表单是否切换、答案是否被恢复、文件名和报错。未知提交结果先查平台回执，不要反复点击 |

## 验收

```powershell
& $py -X utf8 -m unittest discover -s checks -p "check_*.py" -q
& $py -X utf8 -m checks.panel_smoke
& $py -X utf8 -m checks.panel_ui_smoke
& $py -X utf8 -m checks.check_fetch_smoke
& $py -X utf8 -m checks.linkedin_transitions_smoke
```

- 离线整合测试共 156 项，通过 154 项。两项缺少私有网页快照和旧日志而跳过。PDF 回归用真实生成的合成 PDF。模型和表单在单元测试中使用模拟数据。
- 本地 Chrome 反复回放两站成功路径。LinkedIn 五个不同页面各点一次 Next，Review 和模拟提交各一次。资料回滚、按钮替换、无效输入、停滞、拒绝审批均须停下。提交后回执丢失记为 UnknownSubmission 并阻止重投。JobsDB 资料页网址早于页面 900 ms 时，三个不同步骤各点一次 Continue。两站折叠正文均未提前交给评分。线上账户及真实回执未验证。
- 真 OpenRouter 合成样本可用 `& $py -X utf8 -m checks.harness_eval data_folder/harness/new-dev.jsonl --live` 和另一个新文件加 `--split holdout` 复跑。省略 --live 则仅读已有结果。旧路径沿用本地规则和单轮提示，替换为虚构履历。新路径使用同一候选人的详细摘录、多轮模型和待核对类别。最后一轮为 10/10 与 6/6，基线为 6/10 与 4/6。8 个预设值得投的样本中，基线漏 2 个，新流程漏 0 个。样本小、按设计人工设定且多次用于调试，不代表真实用户偏好或独立泛化能力。
- 五个公开香港职位使用脱敏技术摘要进行真实复核。两个进入可尝试，三个因工作权利等尚待核对。两套英文材料经上游实际打印。第一次自由生成曾添加无证据的技能和年资，已废弃该路径。现在不允许模型直接写候选人事实。实测经历从 PDF 人工整理，未完整恢复论文列表、导师、部分课程及链接。求职信段落仍待本人复核。原始 Overleaf 工程未提供，Word 源模板保持不变。
