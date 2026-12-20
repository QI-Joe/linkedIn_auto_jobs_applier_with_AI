# 每日启动、模型选择与配额

在 Windows PowerShell 进入项目根目录。下面两条主命令只读取本地资料并生成候选，不打开招聘网站，不消耗模型额度。需要已安装项目依赖的虚拟环境。

```powershell
Set-Location 'D:\CodingArea\Python\linkedIn_auto_jobs_applier_with_AI'
$py = '.\.venv\Scripts\python.exe'
& $py -X utf8 main.py plan --jobsdb 30 --linkedin 20 --provider deepseek
& $py -X utf8 main.py recommend --cv env/plain_text_resume.yaml --profile profiles/engineering.yaml --target 50 --top 5
```

- `plan` 默认看今天。预览明天可加 `--day 2026-12-21` 或填写目标日期。只检查文件和额度，未验证 Word、浏览器、登录、站内简历内容或模型余额。计划不会自动生效。
- `recommend` 输出公司、职位、链接和本地 JSON 路径。工程岗预设只查看最近 14 天本机观察过的岗位。每个职位要求至少两项履历技能交集。每家公司最多展示一个职位，允许不足五个。离线结果仍需核对是否在招、雇主身份、薪酬及资历要求。
- 个人偏好可复制到 `data_folder/preferences.yaml`，改命令中的 `--profile` 路径。可将已核实的公司全名加入 `priority_companies`，使其在同分时优先。暂时没有自动联网调查、规模核实、定时报告或发邮件。
- 不要将上一轮的人工审核等同于无人值守能力。上次定向投递用的是临时修订过的 B 版求职信。常规 JobsDB 入口仍从原模板生成附件，需先核对行业和经验年限。

## 选择模型

JobsDB 默认 `--provider xai`。使用 `--provider openrouter` 可选择[限价版 DeepSeek 0731 或千问](2026-12-20-openrouter.md)。切换用 `--provider deepseek`，模型默认 `deepseek-flash`。需要其他型号可显式指定 `--model`。LinkedIn 当前只读已核对的材料包和答案，不会调用模型。

在本机 Git 忽略的 `env/secrets.yaml` 顶层添加 `deepseek_api_key`，保留原有设置。也可以只在当前 PowerShell 会话设置环境变量，优先级更高。下面的输入不会明文写进命令历史。探测会产生一次小额模型调用，不会打开招聘网站。

```powershell
$env:DEEPSEEK_API_KEY = [System.Net.NetworkCredential]::new('', (Read-Host 'DeepSeek API Key' -AsSecureString)).Password
& $py -X utf8 main.py --platform jobsdb --provider deepseek --check-model
```

可选执行 `& $py -X utf8 -m checks.compare_screen --provider deepseek`，用固定的虚构职位检查评分，会消耗模型额度。实际使用 JobsDB 时，评分发送职位内容，雇主问答可能发送相关个人资料。模型不会自动切回 xAI。官方[模型说明](https://api-docs.deepseek.com/zh-cn/quick_start/pricing/)与[思考模式](https://api-docs.deepseek.com/zh-cn/guides/thinking_mode/)。

## 在线入口和上限

[JobsDB 香港条款](https://hk.jobsdb.com/terms)限制自动访问及采集，[LinkedIn 规则](https://www.linkedin.com/help/linkedin/answer/a1341543)限制第三方自动操作。优先本机筛选、人工确认并用平台允许的方式投递。现有浏览器入口仅用于获准的场景。即使不提交也可能上传附件或保存草稿。

| 参数 | 作用 |
|---|---|
| `--platform jobsdb --platform-limit 30` | 当前运行的 JobsDB 当天尝试总上限 30，扫描量另由 `--max-jobs` 控制，默认 35 |
| `--platform linkedin --platform-limit 20 --package <版本目录>` | 当天 LinkedIn 上限 20，每次只处理一个材料包。不能用 `--max-jobs 20` 批量运行 |
| `--daily-limit 50` | 上述两个平台合计每天最多尝试 50 次，成功与结果不明都计数 |
| `--cache-only` | 无可核对的历史简历就停下，不阻止上传求职信 |
| `--submit` | 显式允许最终提交。省略时只进入审阅流程 |

每次启动都要传相应的平台上限并共享同一个历史库。漏传时只剩共享限制。手工投递不会自动计入。没有配置定时任务，也不会自动补足未完成的目标。

## 验证记录

2026-12-20 在 Windows 本机使用实际历史库预览当天和次日，并运行一次离线推荐流程。Flash 请求用模拟 HTTP 服务核对模型名、端点、思考开关及响应处理。未使用真实 DeepSeek 密钥，未发起真实申请。测试入口为 `& $py -X utf8 -m unittest discover -s checks -p 'check_*.py'`。
