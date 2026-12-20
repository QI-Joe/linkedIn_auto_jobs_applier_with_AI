# 2026-12-20 求职筛选模型对照

## 选择与启动

显式选 `--provider openrouter` 时，默认使用 2026 年 7 月的 `deepseek/deepseek-v4-flash-0731`。不指定供应商仍使用 xAI。以下命令在项目根目录的 Windows PowerShell 执行。

```powershell
$py = ".\.venv\Scripts\python.exe"
# 只检查本地配置
& $py -X utf8 main.py plan --provider openrouter
# 以下各发一次小额短答请求，不打开招聘网站
& $py -X utf8 main.py --platform jobsdb --provider openrouter --check-model
& $py -X utf8 main.py --platform jobsdb --provider openrouter --model qwen/qwen4-35b-a3b --check-model
& $py -X utf8 main.py --platform jobsdb --provider deepseek --check-model
```

OpenRouter 读取 `OPENROUTER_API_KEY` 或 `env/secrets.yaml` 的 `openrouter_api_key`。官方 DeepSeek 读取 `DEEPSEEK_API_KEY` 或 `deepseek_api_key`。不要把密钥写进命令、文档或提交。实际 JobsDB 模型任务会发送岗位描述、候选人技能摘要或答题所需的资料片段。选 OpenRouter 时还会由其上游服务商处理。离线 recommend 和 LinkedIn 不使用此路由。

## 真实 API 小样本

每款模型在同一组虚构资料下各测一轮。6 道岗位题以 8 分为入选门槛，两道应入选。4 道雇主题包括薪资、语言多选、经验年限和未知身份。测试沿用生产评分规则，替换候选人简介。答题先选资料类别，再选答案。判错包含类别无效、答案格式错误或选错。样本没有真实身份信息、简历、在招岗位或企业数据。

| 模型 | 岗位分数，按题序 | 岗位判断 | 答题 | 请求 | 输入 / 输出 token | 整组美元 |
|---|---|---:|---:|---:|---:|---:|
| OpenRouter Qwen4 35B A3B | 7, 1, 10, 1, 3, 1 | 5/6 | 3/4 | 13 | 3623 / 37 | 0.000087976 |
| OpenRouter Qwen3.7 Flash | 4, 1, 1, 1, 1, 1 | 4/6 | 3/4 | 14 | 3608 / 21 | 0.000110970 |
| OpenRouter DeepSeek V4 Flash 0731 | 8, 3, 8, 3, 7, 1 | 6/6 | 4/4 | 14 | 3342 / 35 | 0.000206820 |
| 官方 DeepSeek Flash | 8, 1, 8, 1, 3, 4 | 6/6 | 4/4 | 14 | 3348 / 22 | 低峰估算 0.0005154 |

OpenRouter 取响应 `usage.cost` 之和，不含充值手续费。官方按[美元价格](https://api-docs.deepseek.com/quick_start/pricing)和实测 token 数估算，缓存命中为零。短提示不能代表真实岗位的长度、缓存率或长期表现。Qwen4 少走了一次答题请求，不能直接用总费用估算相同请求数的单价。两款千问的经验题均未通过。官方旧模型名不保证调用旧版本。

复测示例为 `& $py -X utf8 -m checks.compare_cost 0731`。可替换为 `official`、`qwen4` 或 `qwen37`，每次只运行一种，最多 14 个请求。返回码 0 表示全通过，2 表示有测试项未通过，1 表示调用或配置失败。

## 限价

按[供应商路由文档](https://openrouter.ai/docs/guides/routing/provider-selection)，以下为配置接受的每百万 token 美元单价上限，不是每日预算或固定成交价。三种预设都优先按价格路由，关闭额外思考，默认最多输出 64 token，客户端不重试。

| 模型 | 输入上限 | 输出上限 |
|---|---:|---:|
| [0731](https://openrouter.ai/deepseek/deepseek-v4-flash-0731) | 0.06 | 0.18 |
| [Qwen4](https://openrouter.ai/qwen/qwen4-35b-a3b) | 0.03 | 0.18 |
| [Qwen3.7](https://openrouter.ai/qwen/qwen3.7-flash) | 0.03 | 0.13 |

没有符合上限的线路时请求失败，不自动更换模型或跨平台扣费。其他自定义模型没有这些限价，使用前应另查价格。本次收支对照只涵盖虚构样例，不包括独立的连通性检查。
