# JobsDB 工作台缺件中断与文本框回归 · 2026-12-23

> 后续变更见 [JobsDB 三种任务模式](2026-12-23-jobsdb-full.md)。以下为 e59943a 的故障记录。新版完整申请在同一轮自动复核和准备材料。

分支 `feat/hk-application-harness`，本次修改从 `79f8c78` 开始。保留上一版 JobsDB 首页省略 page 参数的兼容逻辑。没有合并 main、另一台电脑的工作区或其他开发分支。建议整笔合并本次提交，优先核对另一台电脑是否改过 `src/panel/apply.py`、`pipeline.py` 和站点表单选择器。

**本次真实提交 0 份。** 现场任务读取了 30 张职位卡片，只记录了 1 份完整描述，未进入申请表。复核后首岗有未确认的要求，其余 29 个没有完整原文。没有用摘要代替原文。已有访问受限记录，[JobsDB 香港使用条款第 9 条](https://hk.jobsdb.com/terms)限制自动访问和检索。未确认适用的授权接口，故未重试在线访问、上传、提交或开启批量运行。下文的浏览器回归只验证本地页面。

## 原因和修复

旧工作台在单轮评分通过后调用 `panel.apply.jobsdb → documents.render_letter → paragraphs → CoverLetterPDF._resolve_cover_letter_template_path`。当前机器没有被选中的 Word 模板，因而抛出 FileNotFoundError。此时尚未调用 open_draft。补一个模板仍会依赖静态简历，也无法满足纯文本输入的要求。

本次将生成和申请分为两步。以一个要求 Python 和 SQL 的岗位为例，完整正文交给双轮复核。只有推荐且有依据时，Resume Matcher 才会把已核实的相关条目和技能前置，保留每条经历原来的归属。求职信开头使用职位和公司，技术词要同时出现在该岗位和所选证据中。正文用本机预先整理的第一人称段落。绝不借用其他岗位的 PDF。

1. `main.py harness → cli.stored_job` 从本机历史库读取同一 ID 的完整详情。工作台草稿模式从 `pipeline.process` 进入同一套 `workflow.prepare_job → writer.choose/adapt → prepare.render`。JobsDB 默认 text。生成的两页 CV 经实际排版及上游复检，信件经事实检查后写入 UTF-8。两种入口均不自动提交。
2. 申请入口 `panel.apply.send → jobsdb → text_application.job_documents` 只接受当前平台、编号、公司、职位、完整正文摘要都一致的草稿。核对筛选记录、资格、实际 PDF 页数、文件摘要及新评估，缺件或不符进入“需跟进”。单轮高分不能替代双轮材料。缺少可选履历 YAML 时，未证实的问题仍留给本人。
3. `stage_text_resume → select_or_upload` 用本机摘要追踪简历，临时对外命名为 Resume.pdf。同名文件按已登记的唯一文件编号选择。新版本只尝试一次，编号不明保留占位。`write_letter → checked_continue` 只用专用文本框，已有不同内容、长度过限、重绘后文字或简历编号变化都停止。禁止上传求职信。
4. 雇主答案重读后才继续。资料页不改个人档案。审阅时核对信件以外的职位与公司、简历名、完整信件及未确认控件。`submit_review → JobHistory.reserve → success_page → resolve` 保留提交前占位。仅对应岗位的成功地址计入程序成功，回执不明锁定并核查，不能重按。真实页面的控件和回执格式尚待验证。
5. 替换表单实现时，保留 `job_documents(Job) → (Path, str)` 和完整回读要求。替换排版服务时，保留 [Matcher 的事实检查、主副本及排版约定](design/hk-application-harness.md)。独立旧命令 `--platform jobsdb` 仍属另一条文件上传路径，不能用来验收本版。

## 安装与本机核查

先按 [Windows 环境](2026-12-23-windows-panel.md) 和 [Resume Matcher 本机服务](2026-12-23-matcher-runtime.md) 配好 Python 3.10、项目虚拟环境和本地服务。核对 [本机资料格式](2026-12-23-hk-harness.md)，包括 `env/harness_profile.json` 的脱敏事实、每条 letter、`env/matcher_id.txt` 及 `env/secrets.yaml` 的 openrouter_api_key。不要把 env 或浏览器资料复制进示例目录。以下命令在仓库根目录运行。

```powershell
$py = ".\.venv\Scripts\python.exe"
& $py -X utf8 main.py harness --budget
& $py -X utf8 -m unittest checks.check_jobsdb_text checks.check_harness_materials checks.check_harness -q
& $py -X utf8 -m checks.panel_smoke
& $py -X utf8 -m checks.check_fetch_smoke --headed
```

浏览器回归需要匹配的本机 Chrome 和 ChromeDriver。仅用本机合成页面和临时历史库。若要复核已获准使用、已在本机保存且未投递的职位，先设置数字 ID。以下命令会调用 OpenRouter 处理岗位和脱敏技术资料，不连接 JobsDB。生成前确认模型预算和材料授权。

```powershell
$jobId = Read-Host "本机已有完整详情的职位编号"
& $py -X utf8 main.py harness --platform jobsdb --job-id $jobId --draft --letter text
```

- 生成目录为 `data_folder/harness/jobs/jobsdb/<ID>/`。先看 assessment.json 或 screen.json。review、reject 不生成正式材料。只有 matcher.json 时先核查上游是否已经写入，勿清理占位重试。
- manifest.json 应列出 `CV.pdf` 和 `Cover-Letter.txt`，letter 为 text。旧版清单或缺少筛选摘要时留待核对，禁止手改状态让旧稿通过。submitted=false 表示本地生成阶段未投递。真实历史以平台和本地历史库为准。
- 任务记录位于 `data_folder/screening/`，按任务 ID 和职位 ID 关联评分、.followup.jsonl 及 .attachments.jsonl。附件记录包括本机时区时间、公司、职位、文件摘要和阶段消息。只有模拟程序自动截图到 `data_folder/harness/fetch/<时间>/`。在线工作台的临时预览不自动归档。
- 服务空闲时可执行 `.\Start-Panel.cmd --restart --no-open` 并刷新本机页面。重启不自动发起任务。上线前需要平台允许的访问方式和一份人工核实的真实单岗回执。

## 验证范围

| 环节 | 结果 |
|---|---|
| 原故障 | 原始卡片、完整描述与固定原评分离线复现。修复后缺可用清单进入待核对，打开申请表和提交占位均为 0 |
| 本地材料服务 | 用 1 个已存岗位和已有证据做隔离预览。两页版面通过，同岗评分持平。人工选定关键词，未将待核对岗位改为通过 |
| 有界面 Chrome | 两轮完整模拟，一轮复用同名简历中的正确编号，一轮新选 1 份 PDF。每个页面只继续一次。折叠正文不进评分，文本重绘及审阅后保留全文 |
| 异常 | 无效答案、有效答案回滚、审阅页缺少末尾 14 字符均未点击模拟提交。工作台联测通过 |
| 回归 | `python -m unittest discover -s checks -p "check_*.py" -q` 共 169 项，167 通过，缺少私有快照和旧日志的 2 项跳过 |
| 真实站点 | 线上文本框、真实文件编号、提交回执和批量投递均未验证。无成功清单 |

岗位清单、诊断快照、个人材料、浏览器截图及进度报告只存本机 `data_folder/jobsdb-audit/20261223/`。不得把这些目录或真实日志提交到远端。
