# 香港岗位筛选与材料准备 · 2026-12-23

> 2026-12-23 在 e59943a 之后增加 [三模式工作台](../2026-12-23-jobsdb-full.md)。工作台的完整申请可在双轮复核后自动生成或复用材料。独立 harness 命令仍不具备投递权限。

> 2026-12-23 追加工作台 JobsDB 文本模式。[回归与合并说明](../2026-12-23-jobsdb-text.md)记录了旧版故障和实测边界。

适用分支 `feat/hk-application-harness`。本文补充 [V1 设计](v1.md) 与 [工作台](panel.md)。单轮筛选和完整申请分开，默认仅筛选。[跨设备运行与 Matcher 接入](../2026-12-23-matcher-setup.md)。

## 从一条岗位到一套草稿

假设 JobsDB 发布了一条要做 Python 搜索服务和 SQL 管道的岗位，末尾有一句 “Cover letter required”。以下以这条输入说明模块边界。

1. `panel.browser.detail` 结合来源站点、职位编号、可见区域、展开状态和连续读取结果核对正文。正文还在变化、折叠或与卡片不符时，先等待或标记待核对。保存至 `JobHistory` 的 browser-detail 观察记录。命令行只读同一次详情，检查聚合后的名称、公司、正文和历史状态，以免职位改名后用旧要求打分。另一条路径由 `harness.lever` 读取公开单岗。两条路径都输出 `Job`。
2. `panel.pipeline.process → Screen.evaluate → harness.screen.evaluate` 把完整描述分段编号。先由 Flash 标注主要职责、资格限制和经历编号，Pro 对照相同原文复核。第二轮看得到草案，存在相关性。编号或结构有误时最多追加一次纠错。缺失正文、过长内容或已知指令干扰可在本机提前结束，面板按未送模型记录。网络、截断和非 JSON 响应会暂停。
3. `screen.decide` 把两项不同职责与两份直接证据、无缺口的岗位放进 strong。可迁移或只有部分匹配的岗位为 stretch。同一句话里的多个技能可以保留，计算等级时只算一次。资格要求待证实、无证据、两轮对是否淘汰有分歧时为 review。明确冲突或排除的主业为 reject。沿用旧工作台偏好，工程岗的粤语要求提示风险，不凭年资直接淘汰。该规则不能证明满足招聘方的硬性条件。新路径的个人偏好和排除项以本地 profile 为准，不自动继承老提示词或在读状态。
4. `workflow.prepare_job` 接收同一份 Job、Verdict、Profile 和 Router。独立的 `requirements.extract` 只读岗位，分出必需技能、优先技能及关键词，检查每个词能否回到原文。模型仍可能把备选项理解成必需项。另一轮 `writer.choose` 选择经历编号与岗位词。只有预先整理的本机事实能进入成稿。选择结果必须包含已匹配的经历，且每条选中的原始描述在主简历只能出现一次。
5. `writer.adapt` 在原单位或项目内部调整条目顺序，同步移动样式，把现有技能中匹配的词前置并组合简介。若有本机提供的 focus_heading，`workflow.compare_headings` 会让上游验证第二版，再用相同要求给两个版本打分。只选没有事实警告、综合分更高的版本。该分数受措辞影响，不能验证事实真实性，也不能预测面试。
6. `prepare.create_draft → Matcher.tailor → tailor_and_verify` 用显式 master ID 和本次职位 ID 创建一次副本，指定 `track_application=False`。写入前保留本机占位和阶段记录，超时也禁止自动重放。主简历、已保存副本须对得上，本机预期的结构化内容和上游读回结果必须全等。通过同岗 `verify_resume` 保存主简历评分用于对照。
7. `prepare.fit_cv` 用固定版本 Resume Matcher 的 Chromium latex 模板打印 Letter 纸。过长缩小间距，过短增加间距，最多三版。检查每条事实和上游解析结果。JobsDB 默认走 text，`checked_letter` 核对已选段落后写 UTF-8 文本，跳过信件 PDF 排版。正文提及 required 也不改变这一默认值。其他平台的 `letter_requirement` 只识别明确要求，无法确认则留空。PDF 模式下 required 会让 `fit_letter` 逐段调用上游 fact_violations，保存到副本后通过上游 A4 打印函数输出。第一轮不达标先调整水平边距，再增减完整经历，最多三版。表单内才出现的必填项仍需人工判断。
8. `layout.inspect_pdf` 使用 PDFium 从实际 PDF 读取文字及矩形坐标，生成逐页 PNG。CV 必须两页，每页正文首末行高差除以可用高度至少 93%，仅 PDF 求职信要求一页至少 90%。上下预留分别是 15 mm 和 25 mm。检查越界、缺字、占位符、段间大于 22 mm 的留白，过滤短页脚与右上角续页标记。此指标不能判断拥挤、遮挡或语义好坏。成功标志仅为完整的 `manifest.json`，其中 submitted 恒为 false。不存在清单时，目录内 PDF 可能只是中间产物。

若更换模型，保留 Router.ask 的 JSON 与预算合同。若更换材料工具，需实现 Matcher 的事实核对、显式主简历读写隔离、同岗评分、草稿渲染四项能力。若包装成其他 Agent 的工具，优先直接调用 `main.py harness` 并读取本地结果，无需提供浏览器控制权。

## 表单与回执

2026-12-23 起，JobsDB 工作台把 `prepare_materials` 放在推荐通过之后、决定是否进入申请表之前。首次调用 `workflow.ensure_jobsdb_draft` 自动生成两页 CV 和纯文本求职信。复用时检查完整 JD、职责与事实对应、原始资料和上游主简历的内容摘要。已有部分输出时拒绝重放。以刚才的岗位为例，CV 突出已验证的 Python 和 SQL 经历，信件只引用岗位和经历均有的技术词。申请入口再次调用 `text_application.job_documents`，重读当前职位和提交历史，浏览器只选择简历，在专用输入框和审阅页核对完整文本。任一处出现差异都不提交。

浏览器路径仍由已有 Python 适配器控制。LinkedIn 以当前弹窗、题目、控件和按钮状态共同判断能否前进，前进前重新读取答案。JobsDB 的资料页须出现可见资料标记，同样检查 Continue 和重绘后的问答。两个不同页面都叫 Next 不等于重试。同一页面不确定时停止，最终提交不靠重复点击补救。未知回执保留 UnknownSubmission，审批截图以任务、岗位和审批令牌隔离。上述修改在工作台路径验证，旧版独立命令不能据此推断已可用。

## 隐私与预算

- OpenRouter 输入为公开岗位、已脱敏技术摘要、偏好及结构化复核数据。岗位标题和正文也可能包含第三方信息。个人姓名、单位和学校没有可靠的自动识别手段，必须先人工整理。程序只拦截部分常见邮箱、网址、号码和密钥样式。原始简历、求职信段落、完整 Resume Matcher 数据和 PDF 仅在本机处理。
- 使用 [上游路由限制](https://openrouter.ai/docs/guides/routing/provider-selection) 和 [费用返回](https://openrouter.ai/docs/cookbook/administration/usage-accounting)。`harness.router` 和原 `utils.llm_providers.create_llm` 的 OpenRouter 文本请求共用 `data_folder/harness/openrouter.sqlite3`。提交前获取 SQLite 写锁，按输入字节数、最大输出、价格上限和余量预占。结束按 usage.cost 结算。超时或缺少费用数据保留预占。旧客户端不允许未知价格模型、流式输出或工具请求。旧版答题与旧版模型选择仍可能发送更多资料，和本次测试的脱敏范围不同。
- 5 美元上限作用于这份持久账本，不是整个账号或多电脑的统一额度。不要删除账本或同时在两台机器使用相同额度。此限制不覆盖其他供应商、外部 Agent 和其他客户端。真实个人材料和账本不得加入 Git。
