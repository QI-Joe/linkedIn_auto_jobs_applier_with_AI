# 投递工作台

[使用与验证记录](../2026-12-20-panel.md) · [返回设计索引](README.md)

## Windows 启动入口

双击 `Start-Panel.cmd` 会定位脚本目录并用 `.venv` 的 Python 运行 `src.panel.launcher`。启动器只向本机 8765 端口读取配置和状态。服务不存在时，它在项目根目录隐藏启动 `main.py panel`，待状态接口就绪后输出地址。默认不唤起外部浏览器。在 Codex 内打开 [工作台](http://127.0.0.1:8765/) 即可；需要系统浏览器时显式运行 `Start-Panel.cmd --open`。普通启动会复用同版本的服务。版本不符时仅自动重启空闲、已停止或已完成的服务，活动任务需先手动停止。更新后刷新工作台页面。显式重启仅对空闲、已停止或结束的面板使用带任务 ID 的关闭接口，不强制结束进程。启动器不访问任何招聘网站。若需更换启动方式，可继续使用 `main.py panel` 直接启动。

已验证在原目录重启、从其他目录再次启动仍复用同一服务进程，页面返回 HTTP 200。启动器与面板测试覆盖任务保护、复用、浏览器打开请求和无关端口识别。

## 从搜索到提交

例如用户在 JobsDB 输入两行关键词，选择近 14 天、30 份和 DeepSeek。浏览器把纯配置发给本机服务。网页只显示进度，关闭标签页不终止线程。配置校验、任务运行、网页采集和模型调用各自独立。

1. `main.py panel` 启动 `src/panel/server.py`。只监听 IPv4 回环地址，静态资源有固定白名单。写请求要求同源或本机客户端、JSON 和自定义请求头。限制 Host 与 Origin，防止其他网站跨站启动任务。它不是多用户认证系统，不要用端口转发对外开放。
2. `static/` 中的界面读取 `/api/config`，按平台保留本页的草稿。`config.Plan` 校验关键词、目标、时间和模型。模型密钥只由后端读取。启动、恢复、停止和关闭分别调用 `/api/start`、`/api/resume`、`/api/stop`、`/api/shutdown`，旧页面的任务 ID 不能停止新任务。
3. `runner.Engine` 串行使用同一份专用浏览器配置。每次启动只执行一次 `pipeline.cycle`，所有关键词共用一个目标。达到目标、查完所有关键词、或用完每日共享额度都会正常结束。结束后面板可再次启动任务，不再轮询新岗位。完成、暂停和停止均释放浏览器。停止是协作式的，已发出的请求须等到返回或超时，已发出的申请无法撤销。
4. `search.address` 只生成平台搜索地址，`browser` 负责专用 Chrome、检测访问限制、核对列表和详情。底层 DOM 解析分别使用 `src/jobsdb` 和 `src/linkedin`。平台改版主要改解析器。只有站内 Quick Apply 或 Easy Apply 才能进入评分。LinkedIn 卡片缺少日期时复核详情，仍无法确认则在后续关键词重试，最终保留待跟进记录，LinkedIn 一小时使用保守边界，显示 59 分钟前的卡片也可能跳过。
5. `models.Screen.evaluate(job)` 先检查本地规则，再通过 `SimplifedGPT` 评分。筛选器返回 `screening.Decision`，包含分类、可空分数与中文理由。可替换筛选器时保留这个接口。模型初始化、余额、调用或返回格式异常时暂停，不切换供应商。
6. 只筛选模式会报告拟选材料，不打开表单。真实模式将简历类型交给 `apply.send`。JobsDB 生成并上传一页求职信，LinkedIn 只处理简历。两站都优先核对缓存，首次使用新内容时可以上传。附件版本无法确认、题目不明时不提交。两个平台均在提交占位前再次检查停止状态与时效。
7. `JobHistory` 将已投、未确定回执和每日共享限额保存在 `data_folder/job_history.sqlite3`。点击前占位，明确看到成功回执才计入任务成功数。未知结果锁定该职位并暂停，须先在账号中核对。面板进度、最近 80 条事件和任务内去重集合只驻留内存，关闭服务或断电后不自动接着发。

## 七天范围与重试

LinkedIn 默认近七天。真实模式在新搜索前按评分处理近七天内明确的提交前技术故障。队列复用原评分，只选已核实的缓存简历。两站工作台关键操作间隔 1–2 秒，可在只读预览中查看。见[重试条件与验证](../2026-12-22-linkedin-retries.md)。

LinkedIn 工作台在启动真实投递时确认整批，核验通过后自动提交。旧页面没有传 automaticSubmit 时，服务拒绝启动真实投递并提示刷新。仅筛选模式不会打开申请。审阅页检查不通过时跳过该岗位，提交结果不明时锁定岗位并暂停。收到成功回执后先入库，再尝试关闭对应弹窗，随后按队列继续。详见[自动提交和回执处理](../2026-12-22-linkedin-auto-submit.md)。

## 分页、统计与退出

两站共用 `browser.listing` 读取页面。在文档加载完成且结果区不忙时连续确认职位 ID、日期和申请状态稳定后，才把卡片及末页信号交给 `pipeline.cycle`。空结果、下一页明确禁用、数字分页到末页或同一关键词下整页没有新 ID 都会结束当前关键词。整页均为外跳或已投岗位不会提前中断后续分页。切换关键词时重置分页去重集合，保留任务级别的去重记录。页面无法识别或遇到验证仍然暂停，以免漏页后错误报告完成。

`Task.observe` 统计已加载页面内去重后的职位总数，`Task.record` 按唯一 ID 记录已检查结果。跳过包含待核对，未处理不计跳过。已投、外跳、发布时间不符、未通过模型评分等都会计入跳过。真实模式以成功回执计目标，预览以匹配数计目标。达标可以在一页中途返回，此时找到数可能高于已检查数。状态接口返回 `finish_reason`，值为 `target`、`exhausted` 或 `quota`。前端显示对应徽标和完成摘要。遇到异常只暂停，用户停止保留独立状态。

两站通过 `src/utils/ui_ready.py` 检查原按钮的文字、可见、启用、忙碌状态。JobsDB 检查 Continue 与审阅页提交，LinkedIn 检查 Easy Apply、Next、Review 和提交。等待阶段只读 DOM，超时或按钮变更不重试点击。表单填写沿用回读校验，最终提交保留历史库占位和回执确认。

## 显示浏览器窗口

工作台默认选择 LinkedIn，仅筛选。JobsDB 和 LinkedIn 默认都用无头模式。JobsDB 如遇到访问拦截，需要停止任务后手动选择有头模式处理。面板通过 headless 布尔字段把选择交给 Plan，pipeline.cycle 每轮将同一个值传给 browser.open_browser，最终由 chromeBrowserOptions 生成专用配置。模式不影响配额、筛选、附件核验或提交权限。只在启动新任务时选择模式，手动恢复和轮询不会在两种模式间切换。遇到访问拒绝仍然暂停。

## 平台搜索参数与依据

| 平台 | 项目使用的条件 | 说明 |
| --- | --- | --- |
| JobsDB 香港站 | `/{keyword}-jobs?daterange=14&page=1` | 多词使用连字符，日期窗口可选 1、3、7、14、31 天。过去的 14 天任务曾读到职位。 |
| LinkedIn | `keywords`、`location=Hong Kong`、`f_AL=true`、`sortBy=DD`、`f_TPR=r86400`（1 小时与 24 小时）、`r604800`（一周）、`r2592000`（14 天与 30 天）、`start` | 站内申请、最新优先、秒数窗口、分页。选择侧栏详情时附加 `currentJobId`。 |
| 多个关键词 | 每行一个，依次检索 | 同一行的 LinkedIn 表达式整体编码，例如 `("AI Engineer" OR "ML Engineer") AND Python NOT Manager`。语法不能替代实际岗位筛选。 |

JobsDB 还有地区、分类、子分类、排序、工作类型、办公方式和薪资范围等条件。旧代码用过 `worktype` 与 `workarrangement`。第三方[筛选字段表](https://apify.com/lexis-solutions/jobsdb/input-schema)还列出全职、兼职、合同或临时、休闲或假期，以及 `minsalaryrange`、`maxsalaryrange`、`salarytype`（按月、年、小时）等输入。这些是第三方工具的参数，不能全部视为官网 URL 协议。本轮访问受限，无法给出官网当前完整枚举。新面板没有套用旧流程预设的工作类型、办公方式限制。

LinkedIn [官方筛选菜单](https://www.linkedin.com/help/linkedin/answer/a507441/filter-and-sort-job-search-results?lang=en)和[布尔语法](https://www.linkedin.com/help/linkedin/answer/a524335/using-boolean-search-on-linkedin)与[社区记录的秒数参数](https://www.linkedin.com/posts/wilcosky_become-a-web-surfing-wiz-seek-and-learn-activity-7417600687045275648-9QJa)需区分。自定义时间可能被忽略，实际发布时刻仍受站点显示精度限制。

## 工作台的筛选与复盘

JobsDB 和 LinkedIn 共用 `pipeline.process`。例如一个要求五年经验的 Senior Python Engineer，若站内入口、历史与时效检查通过，`Screen.evaluate` 会检查明确的金融、管理、销售、语言等限制。工作台忽略工龄和技术职级。技术岗的 Architect、Lead、指导工程师与架构职责交给模型按实际工作判断。粤语要求在技术岗改为提示，表单仍需真实答案。`scoring_text` 仅对送评副本去除常见中英文年龄、年限和毕业年份表达。模型读取不含候选人工龄的技能摘要及职位，提示词明确忽略剩余的年龄、年限和职级信息。原始职位、简历与已确认答案保持原样。

模型一次返回分类、整数分数和中文理由。`Decision` 将工程、算法和 AI 实作岗位的 6–10 分判为通过，其他岗位仍需 8 分。金融业务与其他明确不符的硬条件即使返回 10 分也不会通过。银行等机构的纯技术岗位按实际职责判断。门槛由 `src/panel/screening.py` 统一定义，工作台通过 `/api/config` 读取。旧命令行仍使用原单数字协议和年限检查。

`Task.explain` 在申请前把判定写入 `data_folder/screening/<任务ID>.jsonl`，并通过 `/api/status` 返回最近事件。每行包含时间、平台、关键词、职位、分类、所用模型、实际分数、门槛、通过标记与理由。前置检查和本地规则跳过时，分数和模型均为空。日志不写完整职位正文、简历、密钥或表单回答。按职位 ID 统计最近一次评分，恢复重试会保留多条记录。写入失败或返回格式异常时暂停。

筛选通过只表示进入下一个环节。预览模式到此结束，真实模式才进入 `apply.send`。工龄问题仍需已确认的真实答案。缺少答案会变成待核对，成功数只计算有回执的岗位。

## 申请入口、资格与需跟进

`jobsdb.preparation.parse_detail` 识别同一个职位 ID 下的申请按钮。即使地址以 `/apply` 结尾，按钮文字为普通 Apply 时仍须去雇主网站。仅 Quick Apply 进入站内流程，未知标签不推断为可投。判定参考 [JobsDB 官方申请说明](https://hk.jobsdb.com/zh/career-advice/article/jobsdb%E6%90%B5%E5%B7%A5%E6%90%9C%E5%B0%8B%E5%8A%9F%E8%83%BD%E5%85%A8%E9%9D%A2%E5%8D%87%E5%91%A2)。

`models.screening_prompt` 可以读取未纳入 Git 的 `env/screening_profile.json`。只接受布尔字段 `postgraduate_enrolled`，为 true 才加入当前研究生在读事实。毕业或转学时应更新本机配置。此项仅用于评分，不能代替学校、学位、全日制状态和毕业日期等具体问题的确认。

以技术架构师为例，模型评估实际搭建的系统、可迁移技能和是否以人员管理为主。站内申请通过筛选后，`documents.validate_letter` 使用 Unicode NFKC 归一化比较 PDF 提取的岗位和公司名称，保留单页与占位符校验。`apply.missing_questions` 对比题干与已确认答案，缺少时返回 `Review`，不会猜填。

`pipeline.process` 将站外岗位、模型明确判定资格不符的岗位和需要核对的申请交给 `Task.follow_up`。面板在“需跟进”按 ID 显示平台详情链接和原因，申请环节待核对仍单独计数。链接仅由固定平台域名和数字 ID 组成。记录落在 `data_folder/screening/<任务ID>.followup.jsonl`，与原评分日志分开，不保存已选答案。站外岗位不调用模型，不直接打开第三方网站。

## 按岗选择简历和核对附件

`Screen.evaluate` 在原评分请求中要求模型返回 `resume` 字段。`parse_decision` 将缺失或未知的选择设为 AI，`pipeline.process` 把选择传入平台申请器。模型只能选择类别，不能指定文件路径。`documents.resume_source` 读取 `DOCUMENT_STYLE` 映射。

|岗位|简历来源|JobsDB 求职信|
|---|---|---|
|AI、研究、机器人、混合或不确定|A|A|
|区块链、数据工程、金融科技技术岗位，选择 AI 简历时|A|C、D、E 相应方向的项目段落|
|软件开发更合适|B|B|
|明确要求中文简历|F|F|

工作台只使用本地模板选段、固定文字和岗位字段。没有自动选用目录中未加入映射且带固定公司称呼的 Python Developer 模板。`Resume.pdf` 与 `Cover Letter - 公司名.pdf` 分开存放在每次申请的独立目录中。非法字符会清理，文件版本信息不进入外发名称。

JobsDB 按本地文件摘要定位 `data_folder/resume_versions/jobsdb/` 中的版本记录。首次上传前先占位，上传后只绑定新的、已勾选的文件 UUID。以后从同名列表按该 UUID 选择并复核。LinkedIn 通过站内文件内容摘要复用。已有随机后缀版本不再自动选用，也不会被删除。保留 `data_folder/resume_versions`，换机时须连同材料一起迁移。若上传后未能核验，先在网站上核对缓存和记录，不自动重复上传。

例如软件开发岗选中 B 时，面板将简历复制成 `Resume.pdf`。JobsDB 将 B 版求职信导出为带公司名的 PDF，审阅页须回显两份附件，收到提交成功回执才计数。附件阶段的事件保存在 `data_folder/screening/<任务ID>.attachments.jsonl`，和评分、需跟进记录分开。

## LinkedIn 的简历页与 Next

工作台通过 `panel.apply.linkedin` 把选中的本地简历和内容摘要交给 `linkedin.review`。例如联系方式页点过 Next 后，下一页可能仍叫 Next。先用 `resume_cache.select_saved` 核对同名卡片的站内文件和选中状态。能复用就不上传。没有匹配才找常驻的简历输入框。没有文件框时，`linkedin.upload.resume_picker` 只在唯一可用的 Upload resume 按钮调用期间捕获临时文件框。它不操作桌面文件选择器，离开时清理临时节点。若站点再改上传按钮，先独立检查这个模块。

动态上传后保持临时输入框，重新定位当前职位弹窗。已有文件始终比对内容摘要。刚上传的卡片如果有链接，也要比对摘要。如果没有链接，`FreshUpload` 只在当前上传上下文内接受新出现的英文成功提示、卡片列表恰好多一份目标文件、同名旧链接集合完整且新增文件唯一选中这组证据。重新进站不能使用此规则。无法核实则保留上传占位，阻止重复上传。相邻步骤按页面结构区分，未确认换页不连点。`ReviewTrace` 把选定本地文件、复用或上传、换页和审阅结果交给 `Task.attachment`。需要人工处理时，`panel.pipeline` 把具体阶段和原因写入待跟进记录。只有平台回执确认后才统计成功。

## LinkedIn 动态答题

工作台按题目结构规划整页，优先使用已核实事实，单选和多选按当前题目的字母编号解析。无可靠答案时可以留空明确选填且原本空白的字段。工作台把题目与约束记录到本机任务对应的 questions.jsonl。具体流程和验证见[按题型回答和选填处理](../2026-12-22-linkedin-dynamic-fields.md)。

## 技能和工龄题

工作台优先使用已确认的答案。对未确认的标准题，`panel.answers.supported_answer` 读取本地履历和英文简历，按题意识别技能选项。普通使用经验可以计入项目、实习和研究，精通、全职、专门岗位与具体工具不能靠相关技能猜测。按月合并重叠经历，取能证明的最高档，不能用整段学位时间充当工作经历。未支持的题型或没有证据的题仍留待核实。两个站点共用识别规则，各自负责验证控件和回读结果。LinkedIn 的技术题可把职位名称、单题文本、选项和筛选后的职责摘要发给所选模型。联系方式、签证、薪资等个人事实由本地规则处理。详见[表单识别与审阅](../2026-12-22-linkedin-forms.md)。


## 在工作台内查看申请进度

展开“查看投递窗口”后，`panel.js` 按任务 ID 请求本机 `POST /api/preview`。`server.Handler` 校验 Host、Origin、JSON 和本机请求头。`runner.Engine` 只对运行中的同一任务启用短期预览。`pipeline` 在搜索和详情页、`panel.apply` 在申请步骤调用 `Preview.capture`。只有专用浏览器的工作线程可以截取当前招聘页视口。前端收到的是只读 JPEG 和步骤名称，不是可交互的浏览器会话。改用其他驱动时只需替换 `preview.py` 的采集逻辑。

画面可能包含申请人的个人信息。默认关闭，不写文件，不进入状态接口、审计日志或模型。收起或隐藏页面时撤销请求，停止或结束时清除。浏览器异常断开后 5 秒不再接受截图，每张图最多驻留 6 秒。预览缺失不会触发任何点击。仅允许同机可信用户使用，本机进程仍可能自行请求接口。
