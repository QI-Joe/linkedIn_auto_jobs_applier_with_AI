# 香港职位来源及接入选择 · 2026-12-23

用途是决定下一个数据来源和如何验收。招聘页会下架，下列链接是本次核对入口。只有 Lever 公开单岗已新增代码，JobsDB 与 LinkedIn 仍用本项目的适配器。

## 先按岗位匹配，再选接入方式

| 来源 | 如何使用 | 已知边界 |
| --- | --- | --- |
| [JobsDB 香港](https://hk.jobsdb.com/hiring-jobs) 和 LinkedIn | 保留既有岗位身份、附件和回执流程，先在本机回放表单 | 两站页面都会变化。上线前检查 [JobsDB 条款](https://hk.jobsdb.com/terms) 和 [LinkedIn 软件政策](https://www.linkedin.com/help/linkedin/answer/a1341543)，本次没有操作账号 |
| [Lever](https://github.com/lever/postings-api) | 已在五个香港公开职位核对单条 API、网址、工作地、标题及网页 JobPosting。由企业域下的空缺补充公开平台 | 单家公司有自己的 site 名称。单独使用 descriptionPlain 可能漏掉职责或资格条件。仅支持标准公开单岗链接，不调用申请接口 |
| [Greenhouse Job Board](https://developers.greenhouse.io/job-board.html) 与 [Ashby Public Job Posting](https://developers.ashbyhq.com/docs/public-job-posting-api) | 建议下一批按目标公司接入公开职位，优先取原始描述、工作地和申请链接 | 需维护企业招聘页标识并检查香港覆盖率。公开取数能力与提交权限分开核对 |
| [CTgoodjobs 开发岗示例](https://jobs.ctgoodjobs.hk/job/10367277/associate-engineer-it-development)、[cpjobs](https://www.cpjobs.com/hk/en/job/cl-technical-services-ltd-4287251)、[Indeed 香港](https://hk.indeed.com/viewjob?jk=c285fe152a335c0c) | 用本地 IT、后端和初级工程岗位补齐公司清单 | 本次核对公开页面，先使用搜索或职位提醒，不假设允许自动抓取 |
| [eFinancialCareers Python 职位示例](https://www.efinancialcareers.hk/jobs-Hong_Kong-Hong_Kong-Front_Office_Python_Developer.id24014287) | 重点核对金融机构的软件、数据、低延时系统岗位 | 区分开发交易工具、执行交易、承担盈亏责任三种职责，避免依据公司名称淘汰 |
| [Wellfound 香港](https://wellfound.com/location/hong-kong)、[数码港人才](https://www.cyberport.hk/en/home/talent/)、[数码港招聘活动](https://ccf.cyberport.hk/) | 找初创公司、应用 AI、产品工程及实习，反查公司官网是否有职位 | 招聘会及人才项目有期限，不能按常年开放岗位统计 |
| [香港劳工处互动就业服务](https://www2.jobs.gov.hk/0/en/information/OurServices/FindJobs/) | 补充本地雇主及职位分类 | 只核对了服务介绍，未验证机器接口 |

验收新增来源时，先抽一批相同日期、工作地和关键词的职位，按雇主原始招聘编号或规范化链接去重。跨站同名但无统一编号的职位留给人工核对。比较新增有效岗位数、正文完整率和人工认定值得投的岗位召回率。没有现场样本就不承诺覆盖率。

## 借鉴的边界

[JobOps](https://github.com/DaKheera47/job-ops#how-it-works) 将搜索、评分、简历调整、PDF 导出和跟踪分开。README 明确说明不自动申请。其 [TypeScript 流水线](https://github.com/DaKheera47/job-ops/tree/606062d54b736fbe4e7c4043143d7bf25201744b/orchestrator/src/server/pipeline/steps) 用独立提取器汇集岗位，按评分和候选上限控制后续处理量。它列出的 SEEK 面向澳新，不能据此推断香港 JobsDB 的多步表单已经可用。

已有 Python 工作台具备两站表单、配额和历史库。旧链路的弱点是单次模型判断直接决定跳过、缺少对证据原文的复核、附件与前后步骤的状态有时脱节。Python 可以保留这些平台能力，在入口和材料之间增加证据检查。无需为调度重写成 TypeScript。评分失败时先停或留待核对，单个浏览器仍串行使用。将来的 Codex 等 Agent 只需调用同一命令行并读取结果，不需要将浏览器控制权交给模型。

[Resume Matcher](https://github.com/srbhr/Resume-Matcher) 的 [tailor_and_verify](https://github.com/srbhr/Resume-Matcher/blob/7a9fd39288cd94b2935092f0f762ad01c5b38fd9/apps/backend/app/mcp_server/tools/tailor_and_verify.py) 已包含主简历保护、解析、评分、打印和跟踪。这里复用本地安装，显式关闭申请跟踪，单独校验每页留白、署名和经历是否丢失。该工具的技能覆盖依赖 [required_skills 和 preferred_skills](https://github.com/srbhr/Resume-Matcher/blob/7a9fd39288cd94b2935092f0f762ad01c5b38fd9/apps/backend/app/services/ats.py)，只有 keywords 时覆盖率会给零分。工具分数适合同岗对照，不能预测录取概率。
