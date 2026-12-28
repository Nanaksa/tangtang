# 糖糖 · TangTang

一套在 Windows 上运行的 QQ 私聊助手。收件、记忆和语音由本机管理，聊天正文由 Hydrogen 生成。这个仓库收录自行编写的聊天中继、AstrBot 插件、主动联系、语音与通话模块、控制台和部署工具。

[下载源码 ZIP](https://github.com/Nanaksa/tangtang/archive/refs/heads/main.zip) · [Windows 部署说明](docs/deploy.md) · [隐私与凭据](docs/privacy.md)

下载后解压，在包含 `init_local.py` 的目录打开 PowerShell。也可以用 `git clone https://github.com/Nanaksa/tangtang.git` 获取源码，再进入 `tangtang` 目录。

**先运行离线自检。** 无需 QQ、模型密钥或语音设备。测试使用临时目录、虚构联系人和随机端口。

```powershell
py -3.12 -m venv relay\.venv
.\relay\.venv\Scripts\python.exe -m pip install -r requirements.txt
.\relay\.venv\Scripts\python.exe -I -B -X utf8 tests\test_offline.py
```

通过后按 [Windows 部署说明](docs/deploy.md) 初始化。先接入文字聊天，再按需启用其他组件。[隐私与凭据](docs/privacy.md) 说明了哪些内容会发给服务商，以及如何避免把个人数据提交到仓库。

## 消息经过哪些步骤

1. AstrBot 插件核对账号与私聊白名单，合并相邻消息。新补充到达时，过时的草稿会被取消。
2. 本地中继结合上下文和记忆。长文及复杂倾诉使用 HIGH 思考，明确改口时优先照顾最后的要求。
3. 可选 GPT 仅对通过筛查的本轮文字做意图分类。赶上首发的结果可以辅助理解，迟到的结果用于本轮检查，正文不为它延时。
4. 回复按语义拆成消息，保护引语、链接和省略号。得到发送确认的内容才记入对话。
5. 主动消息、语音条和 QQ 电话可分别启用。电话联系人可以独立于文字联系人。

## 目录

| 入口 | 用途 |
| --- | --- |
| [init_local.py](init_local.py) | 生成本机账号绑定、服务凭据、配置和人设工作副本 |
| [relay](relay) | HTTP 中继、模型调度、上下文、记忆、图片和消息队列 |
| [AstrBot 插件](astrbot/data/plugins/astrbot_plugin_tangtang) | 私聊收件、去重、取消与发送确认 |
| [proactive](proactive) | 主动联系、在线状态及冷却时间 |
| [ame_voice](ame_voice) | 语音识别、OmniVoice、音频处理、QQ 通话和桌面面板 |
| [tang_console.pyw](tang_console.pyw) | Windows 控制台 |
| [tools](tools) 和 [tests](tests) | 部署检查、可选服务配置及隔离测试 |

## 交付范围

这是脱敏源码版。QQ 账号、真实消息、日记、记忆、声线样本、模型权重、表情图片、访问凭据和第三方程序均由部署者在本机准备。默认只配置文字路径，主动联系、电话、语音条和 GPT 分类均关闭。真实模型调用可能产生费用。

[部署与故障排查](docs/deploy.md) · [离线验证](docs/verify.md) · [数据流与隐私](docs/privacy.md)
