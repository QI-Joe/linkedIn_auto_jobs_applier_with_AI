# JobsDB 三种任务模式与自动准备材料 · 2026-12-23

分支 `feat/hk-application-harness`，本次基线 `e59943a`。本版取代上一版分两轮运行的流程。没有改 main 或把另一台电脑未发布的改动合入。

- 初次接触模型编排请读 [Python Harness 教程](2026-12-23-harness-guide.md)，内含可执行示例和故障注入。
- 在另一台电脑部署请读 [两个仓库的架构、安装及主简历迁移](2026-12-23-matcher-setup.md)。
- 设计边界见 [岗位到草稿](design/hk-application-harness.md) 和 [工作台](design/panel.md)。

## 运行与选择

从已安装好的主仓库根目录执行。以下命令只管理服务和读取预算，不启动申请。

```powershell
git status -sb
git log -1 --oneline
.\scripts\start_matcher.ps1
.\Start-Panel.cmd --no-open
.\.venv\Scripts\python.exe -X utf8 main.py harness --budget
```

打开 [工作台](http://127.0.0.1:8765/)，刷新页面并选择 JobsDB。使用在线功能前先核对 [平台条款第 9 条](https://hk.jobsdb.com/terms)。本轮未确认适用的授权接口，未自动访问真实申请表。

| 选项 | 使用的模型 | 何时结束 |
|---|---|---|
| 筛选 | 可选单轮或双轮 | 得到匹配结果，不生成材料 |
| 筛选并生成 | 自动双轮 | 为通过复核的岗位生成或核验旧稿，材料就绪即结束，不上传 |
| 完整申请 | 自动双轮 | 同一任务内准备和核实材料，允许时进入表单，仅收到对应回执才计入已提交 |

完整模式有一次启动确认，之后不会逐份询问。复核允许部分可迁移岗位，工龄忽略规则不变。推荐不能证明满足每项招聘要求。初次查看效果建议用第二种模式。遇到资格待核对、材料异常、网页变化、未确认答案或回执不明，停止当前申请，避免重投。

已在本机保存完整正文时，可用以下命令复核单个岗位，不访问招聘网站。会产生 OpenRouter 费用。命令行仍拒绝重复创建已有草稿，自动复用属于工作台入口。

```powershell
$jobId = Read-Host "本机历史中已保存完整详情的职位编号"
.\.venv\Scripts\python.exe -X utf8 main.py harness --platform jobsdb --job-id $jobId --draft
```

## 为什么之前的四个职位都进了需跟进

旧请求为 `router + submit=true + draft=false`。原代码只在关闭投递时调用 prepare_job，单轮评分通过后就直接去找不存在的 manifest.json。旧请求现在要求刷新工作台。完整申请固定使用 `harness + draft=true + submit=true`，无需先运行一次生成任务。

1. `panel.js → Plan.parse → Task.run → pipeline.process → Screen.evaluate` 根据完整职位取得本轮 Verdict。review 记录原因，不伪造可投递的清单。
2. `prepare_materials → workflow.ensure_jobsdb_draft` 使用同一份岗位和同一轮复核。只有 assessment.json 时可按本次推荐继续新建。`prepare_job → Matcher → render` 在本机写入 CV、纯文本信件、筛选记录、manifest.json 和 source.json。
3. 复用时核对原文、文件摘要、职责和证据、经历库和主简历。解释措辞变化可接受，职责顺序变化可能转人工。未完成的写入不能盲目重试。草稿目标只计实际就绪的岗位。
4. 完整模式重查停止信号、配额和时效。`apply.jobsdb` 开表前重读当前职位及历史，确认期间没有改动或提交。浏览器核对简历编号、重绘后的全文、雇主问题、审阅页与回执。工作台只在同岗回执确认后记录成功。

每岗目录为 `data_folder/harness/jobs/jobsdb/<ID>/`，评分、附件和跟进记录在 `data_folder/screening/` 按任务编号关联。保留有冲突的原稿，不要手改摘要和占位。

## 验证范围

```powershell
$py = ".\.venv\Scripts\python.exe"
& $py -X utf8 -m unittest discover -s checks -p "check_*.py" -q
& $py -X utf8 -m checks.panel_smoke
& $py -X utf8 -m checks.panel_ui_smoke
& $py -X utf8 -m checks.check_fetch_smoke --headed
```

| 环节 | 结果 |
|---|---|
| 回归 | 180 项，178 通过，缺少旧日志和私有快照的 2 项跳过 |
| 本地 Chrome | 三种模式、取消确认、切站清除授权、运行锁、完成复位和原 LinkedIn 模拟审批通过 |
| 模拟完整申请 | 真实 Chrome、文件核验与隔离数据库，模型和 Matcher 使用替身。首轮新建并选入一份简历，次轮复用材料及缓存。两轮模拟回执通过，答案无效、回滚、末尾截断均未提交 |
| 真实模型和排版服务 | 用 4 条已存完整 JD 实测 OpenRouter。2 条转待核对，2 条可尝试。将同一批复核结果送入隔离工作台回放，实际打印两份内容不同的两页 CV 和纯文本信件。使用相同复核记录再次核验，两份均复用成功，关键词综合分均持平 |
| 真实材料、模拟表单 | 重绘和审阅后两封信全文一致。未外发 |
| 真实站点 | 本轮提交 0 份。线上控件、文件版本和真实回执未验证。模拟成功不计入真实申请 |

私人复核目录在 `data_folder/jobsdb-audit/20261223/full-mode/`，合成截图在 `data_folder/harness/fetch/` 及 `data_folder/harness/panel-ui/`。个人材料、截图、真实职位和日志不随仓库发布。

## 合并到另一台电脑

先运行 `git status -sb`、`git branch --show-current` 和 `git fetch origin feat/hk-application-harness`，用 `git log --oneline --left-right HEAD...origin/feat/hk-application-harness` 比较分叉。保留原目录修改，使用独立工作树或集成分支。已有基线 e59943a 时可挑选本次整笔提交。缺少基线时须先核对先前的材料、浏览器和回执改动。

重点核对三模式与 Plan 的字段、pipeline 中生成先于申请的顺序、workflow 的来源校验、apply 的页面重读和历史保护。不要只取前端。外部仓库独立安装，主简历和历史库另行私下迁移。
