# 投递工作台

[使用与验证记录](../2026-12-20-panel.md) · [返回设计索引](README.md)

## 从搜索到提交

例如用户在 JobsDB 输入两行关键词，选择近 14 天、30 份和 DeepSeek。浏览器把纯配置发给本机服务。网页只显示进度，关闭标签页不终止线程。配置校验、任务运行、网页采集和模型调用各自独立。

1. `main.py panel` 启动 `src/panel/server.py`。只监听 IPv4 回环地址，静态资源有固定白名单。写请求要求同源或本机客户端、JSON 和自定义请求头。限制 Host 与 Origin，防止其他网站跨站启动任务。它不是多用户认证系统，不要用端口转发对外开放。
2. `static/` 中的界面读取 `/api/config`，按平台保留本页的草稿。`config.Plan` 校验关键词、目标、时间和模型。模型密钥只由后端读取。启动、恢复、停止和关闭分别调用 `/api/start`、`/api/resume`、`/api/stop`、`/api/shutdown`，旧页面的任务 ID 不能停止新任务。
3. `runner.Engine` 串行使用同一份专用浏览器配置。每轮调用 `pipeline.cycle`，每个关键词最多读取 5 页，结果为空或页码重复会提前换词。一个目标由所有关键词共享。未达标时关闭本轮专用浏览器，等待 30 分钟再查，已处理的职位 ID 在同一任务中去重。完成、暂停和停止均释放浏览器。停止是协作式的，已发出的请求须等到返回或超时，已发出的申请无法撤销。
4. `search.address` 只生成平台搜索地址，`browser` 负责专用 Chrome、检测访问限制、核对列表和详情。底层 DOM 解析分别使用 `src/jobsdb` 和 `src/linkedin`。平台改版主要改解析器。只有站内 Quick Apply 或 Easy Apply 才能进入评分。发布时间无法确认时跳过，LinkedIn 一小时使用保守边界，显示 59 分钟前的卡片也可能跳过。
5. `models.Screen` 调用已有的 `SimplifedGPT`，沿用硬性条件和 8 分阈值，模型只评估岗位。模型初始化、余额、调用或返回格式异常时暂停，不切换供应商。可替换为实现 `accepts(job)` 的其他筛选器。
6. 只筛选模式在匹配后返回，不打开申请表。真实模式调用 `apply.send`。JobsDB 从 B 版模板复用固定正文，以本地简历资料中的姓名和邮件生成简洁页眉，使用空白标签生成一页 PDF，校验文本。复用已核验的站内简历，只上传求职信。若题目缺少确认答案会保留草稿并计入待核对。LinkedIn 在当前职位上用 B 版 PDF 的摘要核对缓存文件，不自动上传。两个平台的申请流程均在最终提交占位前再检查停止状态和时间。
7. `JobHistory` 将已投、未确定回执和每日共享限额保存在 `data_folder/job_history.sqlite3`。点击前占位，明确看到成功回执才计入任务成功数。未知结果锁定该职位并暂停，须先在账号中核对。面板进度、最近 80 条事件和任务内去重集合只驻留内存，关闭服务或断电后不自动接着发。

## 显示浏览器窗口

JobsDB 默认有头，LinkedIn 默认无头。面板通过 headless 布尔字段把选择交给 Plan，pipeline.cycle 每轮将同一个值传给 browser.open_browser，最终由 chromeBrowserOptions 生成专用配置。模式不影响配额、筛选、附件核验或提交权限。只在启动新任务时选择模式，手动恢复和轮询不会在两种模式间切换。遇到访问拒绝仍然暂停。

## 平台搜索参数与依据

| 平台 | 项目使用的条件 | 说明 |
| --- | --- | --- |
| JobsDB 香港站 | `/{keyword}-jobs?daterange=14&page=1` | 多词使用连字符，日期窗口可选 1、3、7、14、31 天。过去的 14 天任务曾读到职位。 |
| LinkedIn | `keywords`、`location=Hong Kong`、`f_AL=true`、`sortBy=DD`、`f_TPR=r3600`、`start` | 站内申请、最新优先、秒数窗口、分页。选择侧栏详情时附加 `currentJobId`。 |
| 多个关键词 | 每行一个，依次检索 | 同一行的 LinkedIn 表达式整体编码，例如 `("AI Engineer" OR "ML Engineer") AND Python NOT Manager`。语法不能替代实际岗位筛选。 |

JobsDB 还有地区、分类、子分类、排序、工作类型、办公方式和薪资范围等条件。旧代码用过 `worktype` 与 `workarrangement`。第三方[筛选字段表](https://apify.com/lexis-solutions/jobsdb/input-schema)还列出全职、兼职、合同或临时、休闲或假期，以及 `minsalaryrange`、`maxsalaryrange`、`salarytype`（按月、年、小时）等输入。这些是第三方工具的参数，不能全部视为官网 URL 协议。本轮访问受限，无法给出官网当前完整枚举。新面板没有套用旧流程预设的工作类型、办公方式限制。

LinkedIn [官方筛选菜单](https://www.linkedin.com/help/linkedin/answer/a507441/filter-and-sort-job-search-results?lang=en)和[布尔语法](https://www.linkedin.com/help/linkedin/answer/a524335/using-boolean-search-on-linkedin)与[社区记录的秒数参数](https://www.linkedin.com/posts/wilcosky_become-a-web-surfing-wiz-seek-and-learn-activity-7417600687045275648-9QJa)需区分。自定义时间可能被忽略，实际发布时刻仍受站点显示精度限制。
