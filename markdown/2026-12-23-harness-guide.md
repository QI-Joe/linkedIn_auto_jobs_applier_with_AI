# 从一次 API 调用到可检查的求职流程

2026-12-23 · 适用于 `feat/hk-application-harness` 的 JobsDB 三模式工作台。读完可以用普通 Python 改一个检查条件、运行一次故障测试、从磁盘判断一个职位停在哪里。[本次运行与合并说明](2026-12-23-jobsdb-full.md) 讲如何启动和核对版本。

## 1. 先想一个具体问题

假设你给模型一个招聘广告和两条已核实的经历，希望它写一份两页 CV 和一封纯文本求职信。以下资料都是虚构的。

| 岗位原文 | 履历库已有事实 |
|---|---|
| Build Python data tools. | python → Built Python tools. |
| Test SQL imports. | sql → Tested SQL imports. |
| Kubernetes experience is a plus. | 没有对应事实 |

最直接的写法可能是这样。下文凡是 `ask` 都表示一次模型 API 调用。

```python
response = ask("请为这份招聘广告改简历并写求职信", job, resume)
save(response)
```

收到 HTTP 200，你只知道请求有响应。程序仍需回答几个问题。

- 模型有没有把广告里的 Kubernetes 写成我会的技能？
- 它说“刚好两页”，实际打印到第二页时有没有只剩署名？
- 等材料生成完，浏览器里还是刚才那个职位吗？
- 如果点完提交网络就断了，下一次启动该做什么？

**Harness 是负责组织这些步骤和检查的外围程序。** 在这里，Python 决定哪一步能调用模型，哪些输入可用，输出必须满足什么条件，什么情况下可再试，以及什么时候必须停。模型可以选择有用的经历，浏览器和 PDF 工具各自给出可测量的结果。把这几件事连在一起的 Python 就是本项目的 harness。

可以先记住一种写法。每个耗时或不确定的动作，都要有一个可独立检查的结果。例如“写信”要检查段落来自哪里，“打印”要看实际文件，“填完”要重新读取网页，“提交成功”要有回执。

## 2. 先在电脑上运行一个最小版本

这段代码只用 Python 标准库。保存为临时的 `demo.py`，运行 `python demo.py`。不需要密钥、浏览器和个人资料。先用两条固定响应代替 API，你就可以稳定地复现错误。

```python
import json

job = {"@1": "Build Python data tools.", "@2": "Test SQL imports."}
facts = {"python": "Built Python tools.", "sql": "Tested SQL imports."}
answers = [
    '{"quote":"@1","fact":"kubernetes"}',
    '{"quote":"@1","fact":"python"}',
]


def ask(attempt: int, feedback: str) -> str:
    # 实际调用 API 时，把上一次错误和允许的编号一起给模型。
    print("第", attempt + 1, "次请求，纠错信息", feedback)
    return answers[attempt]


def check(raw: str) -> str:
    row = json.loads(raw)
    if not isinstance(row, dict) or set(row) != {"quote", "fact"}:
        raise ValueError("只接受 quote 和 fact 两个字段")
    if not isinstance(row["quote"], str) or row["quote"] not in job:
        raise ValueError("职责编号没有出现在本次广告里")
    if not isinstance(row["fact"], str) or row["fact"] not in facts:
        raise ValueError("事实编号不存在，只能选择 python 或 sql")
    # 交付给下游的句子由本机查表得到。
    return facts[row["fact"]]


def run() -> str:
    feedback = ""
    for attempt in range(2):
        raw = ask(attempt, feedback)
        try:
            return check(raw)
        except ValueError as error:
            feedback = str(error)
    raise ValueError("两次都没通过，请人工核对")


print(run())
```

第一次响应的 JSON 语法完全正确。它引用的 `kubernetes` 在资料库里不存在，所以程序拒绝它，并把错误交给下一次调用。第二次引用 `python`，程序查表得到 `Built Python tools.`。

动手改两处试试。把第二次的 `python` 换成 `unknown`，应当停下。换成 `sql`，却会通过。第二种结果暴露了这个检查的边界。它只能证明编号存在，无法证明 SQL 经历与第一条 Python 职责直接相关。我们还需要语义复核和能暴露误判的对照样例。

## 3. 在项目里跟踪一条职位

先打开 [pipeline.py](../src/panel/pipeline.py) 的 `process`。它是阅读整条流程的入口。`Job` 是一个把标题、公司、职位编号、正文等放在一起的 Python 对象。`Task` 保存一轮运行的选择、停止信号、已处理的 ID 和计数。`Decision` 是给工作台显示和分流的结果，里面的 `verdict` 保留双轮复核的详细证据。

下面是删去日志和异常处理的读图用伪代码。建议一边读一边对照实际函数。

```python
job = browser.detail(driver, task, page, card)
decision = screen.evaluate(job)
if not decision.passed:
    return

if plan.draft:
    prepare_materials(task, screen, job, decision)

if not plan.submit:
    return

result = send(driver, db, job, guard, task, decision.resume)
```

这里两个 `if` 是相互独立的。上一版把生成材料放在 `if not plan.submit` 里面，结果只要选真实投递，就直接到 `send` 查找尚未生成的文件。现在完整模式会先运行生成步骤，成功返回后再决定能否进表单。

| 用户选择 | draft | submit | 结果 |
|---|---|---|---|
| 仅筛选 | False | False | 记录评分，允许单轮或双轮 |
| 筛选并生成 | True | False | 双轮复核，生成或核验草稿后结束 |
| 完整申请 | True | True | 双轮复核，准备材料，检查网页，满足条件才可能提交 |
| 旧版单轮直接投递 | False | True | JobsDB 后端拒绝，请刷新旧标签页 |

浏览器发送的是几个普通布尔值。[config.py](../src/panel/config.py) 的 `Plan.parse` 在服务器上再检查一次。仅把按钮灰掉挡不住旧网页发出旧请求，所以前端和后端都要改。LinkedIn 保留独立的审批流程。

## 4. 双轮复核到底检查了什么

[models.py](../src/panel/models.py) 将模型选项转换成实际调用。[screen.py](../src/harness/screen.py) 的 `excerpts` 把岗位拆成带编号的片段。长行按词拆开，保留原文。比如第一段对应 `@1`，第二段对应 `@2`。模型只需返回短编号，程序可回到原文验证。

第一轮 `extract` 读取岗位、求职偏好和脱敏经历，返回一份结构化判断。这里展示一个符合格式的简化示例。

```json
{
  "role": "engineering",
  "preference": "wanted",
  "eligibility": "clear",
  "barrier": null,
  "duties": [
    {"quote": "@1", "fact": "python", "fit": "direct"},
    {"quote": "@2", "fact": "sql", "fit": "direct"}
  ],
  "resume": "Software",
  "reason": "两项主要职责分别有对应经历"
}
```

`Assessment.model_validate` 使用 Pydantic 检查 JSON 字段和允许值。可以把它理解成一组集中写好的类型判断。接下来 `validate` 用普通 Python 查表，确认引用的是本职位片段、经历编号存在、证据缺口没有被配上虚构事实、资格限制可以追溯到原文。

第二轮 `audit` 重新读广告、经历和第一轮答案，纠正错配。它能看到第一轮答案，两个模型可能犯同样的错误。若第二轮格式或证据仍有问题，最多追加一次 `repair`。再失败则转待核对。API 断网、额度不足和模型回答中断有独立的停止逻辑。

`decide` 把结果转换成操作。可以把下表当作简化的决策顺序。

| 输出 | 典型条件 | 下一步 |
|---|---|---|
| reject | 明确资格冲突、主业属于排除类别 | 跳过 |
| review | 资格待核实、意向不明、没有依据、两轮对淘汰有分歧 | 保留原因给人看 |
| strong | 至少两项不同职责、两条不同直接证据且没有职责缺口 | 可继续材料检查 |
| stretch | 有依据，但主要是可迁移经历或部分匹配 | 可继续材料检查，仍需注意缺口 |

实际策略保留了技术岗粤语风险提示。进入材料阶段还要检查是否有未核实的语言条件。现有筛选会忽略年龄、职级和工龄，`stretch` 也可能进入完整申请。**这不是满足雇主全部最低要求的证明。** 对年限、签证或现场工作要求拿不准时，先用仅生成模式查看证据。不要把相关课程或项目自动换算成全职工龄。

## 5. 生成不是把所有内容交给模型改写

接上例，假设模型给出 SQL、Python、Kubernetes 三个关键词。顺着 [workflow.py](../src/harness/workflow.py) 读 `ensure_jobsdb_draft` 和 `prepare_job`。首次准备会经历两次目的不同的模型调用。

1. [requirements.extract](../src/harness/requirements.py) 只读职位。它把明确必需、优先项和一般关键词分开，检查各词确实出现在岗位中。不给它看个人资料，减少为了迎合候选人而降低岗位要求的情况。结构或词语不合规时最多三次。
2. [writer.choose](../src/harness/writer.py) 读岗位、候选人可用的事实和这一次的匹配证据。输出 `focus` 和 `keywords`。它们是两个列表。前者决定优先展示的事实 ID，后者必须能在广告找到。要求至少命中一条已有匹配、编号互异且来自本机资料，最多三次。
3. `writer.adapt` 复制主简历，在同一单位或项目内调整项目符号顺序，已有技能前置，简介从事实标题组合。对照例子，SQL 可移到 Python 前面。如果原来没有 Kubernetes 就不能加。若提供 `focus_heading`，代码可以比较两个标题方案，只有上游事实核验通过、同岗评分更高才选新写法。
4. `writer.letter_text` 用职位与公司开头，从本机选择前两至四条已核实的第一人称段落。开头的技术词必须同时见于 JD 和选中经历。`prepare.checked_letter` 让外部工具比较原文与段落中的术语和数值。写出 `Cover-Letter.txt`。JobsDB 文本模式不走 Word，也没有 PDF 信件的一页要求。

因此一次顺利的新建通常调用模型四次，依次为 extract、audit、requirements、select。发生纠错时次数增加。复用合格草稿仍要筛选当前职位，但不重复做选材和打印。单独测 `ensure_jobsdb_draft` 时已经给了它复核结果，所以该函数的复用分支无需再次调用模型。

### 排版循环怎样知道该停

[prepare.fit_cv](../src/harness/prepare.py) 让 Resume Matcher 用 Chromium 实际打印。[layout.inspect_pdf](../src/harness/layout.py) 用 PDFium 提取文字和坐标。可用高度为纸高减上下边距，填充率为正文首行顶部至末行底部的距离除以可用高度。例如 Letter 纸高约 279.4 mm，扣除各 15 mm 的边距，可用 249.4 mm。如果正文跨度为 238.4 mm，填充率约 95.6%。

- 要求正好两页，每页至少 93%。过滤短页脚和第二页右上角页码，检查越界、替换字符、占位符、过大空隙及事实缺失。达到占比不代表布局一定美观，仍要查看生成的 PNG。
- 过长或越界就压缩间距，过短则增加间距，最多打印三版。发现经历正文缺失时直接停止，继续改间距不能解决事实丢失。
- 本机检查通过后还要调用上游 `verify_resume`，然后才复制为 `CV.pdf`。上游的关键词评分和两页版式检查是两个不同指标。排序变化有时不会影响分数。

## 6. 为什么需要 manifest、source 和历史库

`manifest.json` 是交付清单。`source.json` 记录材料是用哪个版本的主简历和资料生成的。SHA-256 是文件内容摘要，在这里用于发现文件变动。即使两个 PDF 都叫 Resume.pdf，也可能内容不同。摘要能发现变化，不能证明履历陈述真实。

| 磁盘状态 | 程序下一步 |
|---|---|
| 没有岗位目录或只有 assessment.json | 以这次复核为准，符合条件时自动生成 |
| 写入前刚创建 matcher.json | 占位已存在，第二个进程不能再创建副本 |
| matcher.json 显示 pending，缺乏完成清单 | 可能已在上游创建，先核对，避免重放 |
| 清单、文件、复核证据、资料指纹、主简历均一致 | 返回 reused，只读主简历确认未被原地编辑 |
| 原文变化、来源缺失、复核矛盾、文件被改过 | 保留旧稿，进入需跟进，不删除、不覆盖 |

一段岗位文字可以换个说法却含义相同。现版优先避免错投，直接比较原始 JD 摘要、复核动作、职责、事实编号和顺序。仅理由措辞变化可以复用。如果模型重排了职责，也可能转人工。外部另存的更新评估与旧记录内容不一致时也会停止。

生成前先预约一次成本。[router.py](../src/harness/router.py) 以 SQLite 事务检查累计预算，再发 HTTP 请求，收到可核验用量才结算。网络中断可能已经扣费，所以保留预占。`main.py harness --budget` 只读账本。跨机运行时两个独立账本不能自动共享 5 美元上限。

## 7. 浏览器是另一个必须验证的环节

假设排版花了 90 秒。用户可能已经按停止，岗位可能下架，站点也可能重绘。此时直接沿用 90 秒前的元素很危险。

1. [pipeline.process](../src/panel/pipeline.py) 重查停止信号和今日配额。[apply.jobsdb](../src/panel/apply.py) 重新读取材料，检查时效、登录或限制提示、当前页面的岗位和申请状态、历史记录。中途发现 JD 变化不会打开表单。
2. 上传 CV 前按内容摘要查已登记文件编号。首次只绑定新出现且被选中的唯一编号。多个同名文件不能按第一行猜测。
3. [text_application.write_letter](../src/jobsdb/text_application.py) 只认求职信专用输入框。已有其他内容、只读或超长都停止。输入后先回读，Continue 就绪时重新定位输入框、核对全文和简历编号。雇主题目没有已确认答案时留给本人。
4. 审阅页再次逐字比对求职信，检查简历名和信件正文以外的公司、职位。否则仅凭信件开头就可能误认岗位。
5. 提交前由 [JobHistory.reserve](../src/preparation/history.py) 写入 UNKNOWN，防止另一个任务重复投递。同岗成功地址才会触发 `resolve`。点击后断网，保留未知锁，先查平台实际回执。刷新网页或模型回答“提交成功”不能替代核对。

这个流程有三种完全不同的重复操作。模型答错可以附上错误有限重问，PDF 可以改变参数重新打印，提交按钮不能因为几秒没返回就再按。不要把整条流水线放在同一个重试循环里。

## 8. 从失败用例学习修改代码

在项目根目录运行下面的命令。前两条只使用虚构材料。最后一条需要 Chrome 和本地驱动，页面是隔离的合成网页。

```powershell
$py = ".\.venv\Scripts\python.exe"
& $py -X utf8 -m unittest checks.check_jobsdb_prepare.JobsDBPrepareTests.test_first_run_and_read_only_reuse -v
& $py -X utf8 -m unittest checks.check_jobsdb_pipeline checks.check_jobsdb_text -v
& $py -X utf8 -m checks.check_fetch_smoke --headed
```

先读 [check_jobsdb_prepare.py](../checks/check_jobsdb_prepare.py)。`Mock` 是可以记录调用次数的替身，`side_effect` 可以按次序返回设定的值或抛出异常。`patch` 只在测试作用域内替换一个依赖。第一次生成时模拟模型返回四份 JSON，再次复用时断言上游只读了一次主简历。普通的比较、读写和 PDF 测量依然运行。

再读 [check_jobsdb_pipeline.py](../checks/check_jobsdb_pipeline.py)。例如停止测试在材料生成期间执行 `task.stop()`，随后断言 `send.assert_not_called()`。这条断言比“没有报错”更能证明没有误操作。

最后看 `data_folder/harness/fetch/<时间>/jobsdb-truncated/result.json`。观察输入长度、审阅页长度、steps 和 sent。用例在最后一页故意删掉 14 个字符，即使前面的输入完全通过，最终仍应没有提交点击。

### 怎样改进岗位判断

用本人已经给出偏好的历史样本建小表，每行保留岗位编号、期望动作、关键理由和决定性原文。样本应同时有“特别希望申请”和“明确不申请”的岗位。冻结一组样本只做最终验证。每次只改一个规则，分别统计错过的好岗位、误推荐的差岗位、待人工核对比例、平均调用次数和费用。不要把待核对直接算成拒绝，也不要因为分数提高就推断面试率提高。

下一篇 [跨电脑部署与 Resume Matcher 接线](2026-12-23-matcher-setup.md) 解释每个进程由谁启动、数据经过哪个接口，以及哪些资料不能进 Git。
