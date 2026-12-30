# CTgoodjobs 只读前端与历史问题回放

## 公开页面实测

独立、未登录的无头 Chrome 访问 CTgoodjobs 公开搜索。AI Engineer 与 Python 两个页面均显示中文 Cloudflare 安全验证。原来的识别逻辑只匹配英文标题或特定表单，导致工作台报告未知页面。现在中文等待标题同时出现安全验证提示或 Cloudflare 标记时会报告 blocked。只出现等待标题仍按加载中处理。实际重跑 AI Engineer 已返回 blocked 并停止。没有进入申请表，也无法据此判断有无雇主问题或站内简历。

工作台从 `frontend.js` 发送关键词，`Explorer.command` 打开搜索链接，`capture.stable_page` 调用 `catalog.parse` 和 `ctgoodjobs.parse_page`。识别为 blocked 时跳过列表和详情解析，返回状态给工作台。站点验证页改版只需调整站点解析器。

## 本地界面复验

在本机独立 Chrome 运行 `checks.frontend_ui_smoke`。修正 Indeed 固定样例的翻页参数与面板默认词大小写不一致。新增 CTgoodjobs 列表与详情样例，验证点击面板中的读取详情、识别 Apply Now、展示缓存命中、返回列表、翻页去重与窄屏。模拟站点和选版回调没有提交能力，不能证明实际网站接受材料。界面检查通过，全部 338 项 Python 测试通过。

## 历史问题回放边界

从本地 screening 问题、附件和待确认记录按题干去重，选出 LinkedIn 14 题、JobsDB 44 题。岗位描述按职位编号从只读的 job_history.sqlite3 查找。只向答题器传入题目、字段限制和岗位上下文，不启动投递任务。JobsDB 年限用整数框试算，是非题模拟 Yes 和 No，原始选项无法完整恢复。个人逐题报告放在 Git 忽略的 `data_folder/answer-replay-1229/report.md`，本地计算与线上返回分开记录。
