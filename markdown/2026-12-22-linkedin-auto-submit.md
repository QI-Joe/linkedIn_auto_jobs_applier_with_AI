# LinkedIn 自动提交和回执处理

[工作台设计](design/panel.md) · [提交前重试规则](2026-12-22-linkedin-retries.md)

## 一次启动，一轮授权

面板默认仅筛选。勾选真实投递并在启动时确认后，LinkedIn 工作台自动处理本轮符合条件的申请。中途可停止，已发出的申请无法撤回。关闭面板网页不会停止任务。旧页面需要刷新。取消旧的单岗位令牌、五分钟等待和 /api/decide 接口。JobsDB 的授权方式不变。

## 从评分到下一份

以一轮目标两份为例，前端 panel.js 将真实模式和 automaticSubmit 交给 panel.server。服务拒绝仍使用旧交互方式的真实投递请求。runner.Engine 创建任务，pipeline.cycle 先拉取仍有效的技术故障记录，再依次搜索各关键词。pipeline.process 将筛选通过的职位交给 deliver，panel.apply.send 选择站点。LinkedIn 的 review 核实岗位、附件和每一页表单，取消附带关注。未解决的题转待核对。审阅页等待后再检查文案、按钮和勾选，随后检查停止信号与时效，历史库占位成功才点一次提交。

审阅页若默认勾选关注公司，核对公司和完整控件名称后用原生复选框的空格键取消，避免标签被固定页脚遮挡。不能回读取消状态时转待核对。

提交前后检查同一岗位，成功证据包括申请弹窗中的发送结果、成功标题或职位顶部独立的 Application submitted 状态行。确认后历史库写入 SUCCESS。panel.apply.send 调用 linkedin.scraper.dismiss_receipt，在匹配的成功弹窗内优先选择唯一的 Dismiss 或 Close，其次 Done 或 Not now，绝不点击 Update profile。关闭后再次检查弹窗，至多等 3 秒，关闭失败只记录一次。页面结构变化优先修改 scraper。历史库与计数逻辑不依赖关窗成功。

pipeline.deliver 计一次已提交。未达目标时继续下一条独立导航。未获得成功回执的提交保留 UNKNOWN 并暂停，核实前不能自动再投。附件事件保存在本地 data_folder/screening/ 的对应任务附件日志中。

## 问答缓存

简历缓存用于核对文件内容。确认答案缓存用于核对表单，两者各自校验。linkedin.questions.complete_step 先查岗位专属答案。用户来源、题型、选项、时间和依赖文件版本有效时可应用。否则交给 panel.linkedin_answers.LinkedInAnswers，先读本机 env/linkedin/preferences.json 的 skill_years 和 language_levels，再检查本地履历等来源。确认过的通用技能年数只用于完全匹配的技能，语言档位必须在选项内。本科或硕士完成题按本地同级学位和已过去的完成年份核实，不能凭在读或相邻学位猜测。填写前核对整页，站点原选项与核实值相同时保留，缺失答案转待核对。个人配置不入库。

预填文本不一致时，旧流程先 clear 再输入，受控页面可能在清空事件恢复旧值。新流程在专用浏览器中选中原内容后整体替换，保留逐题回读，回读不一致就不进入 Review。空字段直接输入，匹配的已有答案不触碰。

## 本地验证

- unittest discover 对 checks 下 check_*.py 执行 125 项测试，覆盖通用技能年数、语言与学位、仅筛选、停止、拦截旧请求、去重、配额和结果未知等情况。
- python -m checks.panel_smoke 使用本地模拟页面和临时历史库，确认启动提示、连续两份自动投递、每次先关闭成功弹窗、两条独立成功记录、技术故障重试和 JobsDB 原流程。
- python -m checks.linkedin_upload_smoke 验证重复关闭按钮、隐藏提示、无响应按钮只点一次、Done 关闭、上传与缓存简历、多步表单、缺失答案不提交。
- 真实投递按本地日志和历史库核对。模型通过、进入 Review、点 Submit 都不能单独证明已提交。

## 实站验证（脱敏）

第一份通过多道题和审阅后，原识别器未识别回执，历史库锁为 UNKNOWN。只读重开同一职位，在顶部看到独立段落 Application submitted，核实后将历史记录更新为 SUCCESS，续跑扣除该份。新版识别器复查同页返回成功。

另一份先出现旧答案写入后回读不一致。替换逻辑更新后，实站确认复用缓存简历，保留正确单选、替换年数并核实，进入 Review，自动提交。附件事件记录了平台成功回执和已关闭成功弹窗，历史库为 SUCCESS，随后任务进入另一职位。此验证覆盖一次真实关窗切换，不保证所有弹窗变体或所有雇主问题均可处理。
