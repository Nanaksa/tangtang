# 验证范围

在根目录运行以下命令。脚本使用用户临时目录下的一份独立副本，目录名包含中文与空格。测试账号为虚构数字。

```powershell
.\relay\.venv\Scripts\python.exe -I -B -X utf8 tests\test_offline.py
git diff --cached --check
.\relay\.venv\Scripts\python.exe -I -B -X utf8 tools\check_export.py --staged
```

| 检查内容 | 判断标准 |
| --- | --- |
| 独立初始化 | 不覆盖已有配置和凭据，文件路径指向本次安装，生成不同的本地凭据 |
| 私聊路由 | 文字绑定与电话绑定分开，旧联系人不能绕过白名单，机器人不能发给自己 |
| 适配器 | 仅允许一个私聊目标，认证连接仅指向本机，配置前保留备份 |
| 中继 | 临时回环端口的健康接口可读，未授权请求被拒绝，响应不包含服务密钥 |
| 文字处理 | 检查长文识别、合并、分句和 GPT 敏感输入筛查 |
| 分发边界 | 新产生的密钥、运行配置、私聊记忆、数据库、录音等不会被默认纳入 Git |
| 部署检查 | 离线状态检查通过，空白上游配置不应通过上线检查 |

`tests/test_chat.py` 由主测试拉起，在临时副本里禁止外部连接。需使用 Git 才能执行忽略规则测试。无需运行桌面启动器。

`relay/api_probe.py`、`relay/gemini_debug.py`、`relay/test_relay.py` 和 `tests/fake_onebot_test.py` 是手动联调工具。默认锁定，未纳入离线套件。设置 `TANG_MANUAL_DIAGNOSTICS=yes` 后，运行可能消耗模型额度或触发已运行的其他服务。仅在专门的测试环境使用。模拟网关使用独立端口 16199，不能拿它连接正式 QQ。

离线通过只证明对应的本地行为。真实模型速度、模型资格、网关登录、消息送达、语音音色和拨号仍需在有授权的环境中分别验证。
