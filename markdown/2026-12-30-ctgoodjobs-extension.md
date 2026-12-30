# CTgoodjobs 专用扩展与本机程序

## 当天诊断

专用浏览器先读到 [已登录的七日列表](../log/ctgoodjobs/session-search.png)，第一条 KLN 岗位已标记 Applied。程序重新启动后在搜索页遇到 [真人验证](../log/ctgoodjobs/verification.png)。当时没有申请表提交或成功回执。截图说明站点要求验证，不能据此判断账号密码错误。Cloudflare [浏览器支持说明](https://developers.cloudflare.com/cloudflare-challenges/reference/supported-browsers/)列明自动化浏览器不受生产验证流程支持。程序不处理验证控件。若浏览器无法通过验证则停止，本项目不复制日常浏览器的登录数据。

## 启动与停止

本机服务已在运行时无需重复启动。首次使用新版本或重启服务后，需要在 Chrome 的 `chrome://extensions` 里加载或重新加载 [生成的扩展目录](../log/ct-extension)。Chrome 提供了[加载未打包扩展的操作步骤](https://developer.chrome.com/docs/extensions/get-started/tutorial/hello-world)。选择整个文件夹。点击扩展图标一次会开始本轮真实申请，自动打开专用标签，再点一次或关闭该标签可以停止后续申请。已经提交的岗位不会撤回。遇到未确认的回执不得重发。

项目目录中使用下面的命令启动本机服务。相同批次名用于从数据库恢复成功数量。每次启动产生新的本机连接密钥，禁止分享生成目录或将密钥纳入 Git。

```powershell
.\.venv\Scripts\python.exe -B -X utf8 -u -m src.frontend.ct_bridge --batch hk20261230 --target 10 --submit
```

## 处理过程

1. [扩展后台](../src/frontend/ct_extension/worker.js) 只给自己创建的标签派发任务。以 AI Engineer、Machine Learning Engineer、Python Developer、Software Engineer 等关键词访问香港最近七天的站内搜索。遇到登录、验证和意外地址会中止，不会替用户完成安全验证。
2. [页面脚本](../src/frontend/ct_extension/content.js) 收集公开列表和详情的必要片段，排除输入值，交给 [本机服务](../src/frontend/ct_bridge.py)。服务仅监听 127.0.0.1:8766，检查请求来源和临时密钥。扩展没有浏览器历史或 Cookie 读取权限。
3. [职位核对](../src/frontend/ct_selection.py) 检查时间、编号、公司、站内链接和本地历史，排除已有的同公司同岗成功或待确认记录，再复用 DeepSeek 筛选与现有简历选版。公开岗位信息与技术经历用于项目原有模型筛选，本地程序只给已核实的申请页返回所选 PDF。
4. 当前实现只处理可核对的单一简历上传表单。遇到额外声明、无法核实的必答项或复杂选项会暂停，并将控件描述写入 [本机批次日志](../log/ctgoodjobs/hk20261230.jsonl)。扩展不截图其他标签。遇到未知控件时先用日志核对，不能推断表单已提交。
5. 单击之前 [历史库](../src/preparation/history.py) 原子登记 UNKNOWN。核对站内申请地址、同岗信息及成功消息后才改为 SUCCESS。失败或结果不明时保持锁定，避免重复提交。为保证所选岗位准确，只在页面匹配时执行。真实网页改版时先更新页面脚本或解析器，重新加载扩展。

## 离线验证

含扩展服务的 [375 项全量检查](../log/ct-bridge-suite.log) 全部通过。

[Python 测试](../checks/check_ct_bridge.py) 使用临时数据库，覆盖上限、并发、重启、错岗、未知回执和请求身份。[后台测试](../checks/ct_worker_smoke.cjs) 模拟 Chrome 标签与批次流转。[表单测试](../checks/ct_content_smoke.py) 使用独立无头 Chrome 验证空白样例表单与未知必答项拦截。三者都不能替代真实网站回执。
