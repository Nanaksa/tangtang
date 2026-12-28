# Windows 部署

本文以 Windows x64、CPython 3.12、AstrBot 4.30.5 和 OneBot v11 反向 WebSocket 为例。版本来自本次整理所用环境。模型名称和访问资格取决于各自账号。先在空目录安装，避免与已有实例共用端口、记忆或账号。

## 1. 安装与离线验证

在仓库根目录打开 PowerShell。安装位置应是固定本地磁盘，目录只允许个人账号访问。不要放进公开共享位置、同步盘或现有的运行目录。

```powershell
py -3.12 -m venv relay\.venv
$py = (Resolve-Path .\relay\.venv\Scripts\python.exe).Path
& $py -m pip install -r requirements.txt
& $py -I -B -X utf8 tests\test_offline.py
```

如果缺少 `py` 命令，第一行可改用 Python 3.12 解释器的实际路径。可先看 [离线验证](verify.md) 确认自检覆盖范围。

## 2. 创建一份独立配置

```powershell
& $py -I -B -X utf8 init_local.py
& $py -I -B -X utf8 tools\doctor.py
```

按提示填机器人 QQ、唯一文字聊天联系人和电话联系人。最后一项可留空，默认沿用聊天联系人。机器人和联系人不能相同。两个联系人分开时，电话联系人不会同时获得文字白名单。初始化只写当前目录，已有绑定或凭据时会停止。

| 本地文件 | 需要确认的内容 |
| --- | --- |
| `settings.local.json` | `qq_exe` 和 `astrbot_exe` 使用实际绝对路径。保持 `phone_enabled` 为 false。`proxy_exe` 留空时不启动代理 |
| `relay/.env` | 在本机编辑器填写 `GOOGLE_AI_API_KEY`、`AIHUBMIX_API_KEY`、`DEEPSEEK_API_KEY`。每行一个值，不加引号。保留新生成的 `RELAY_API_KEY` |
| `relay/config.json` | Google 原生主线、同型号备用及日记模型。默认直连，保留服务端默认安全设置。复杂场景由代码请求 HIGH，普通配置里的 low 是基础值 |
| `relay/trio.json` | 保持 `hydrogen_only` 为 true。电话日常模型单独配置 |
| `relay/prompts/persona.txt` | 从通用角色模板生成。私人定制只写这一份，不回填模板 |
| `proactive/config.json` | `owner_user_id` 和 `owner_umo` 供启动和电话核验。私聊插件在内存中切换到 `chat_user`，不要把此文件改成第二份聊天名单 |
| `secrets/` | 本次安装产生的独立随机凭据，切勿提交或截图 |

中继按现有环境变量优先、文件补齐的顺序读取密钥。不要在带有其他实例同名变量的终端里启动。仅做离线测试可以留空所有上游密钥。文字主线、备用和日记能否真正调用，仍需对应服务商开放该模型。

## 3. 准备 AstrBot 与 QQ 网关

先安装自己的 AstrBot。如果使用 uv，可从独立工具环境安装以下版本。

```powershell
uv tool install "astrbot==4.30.5"
Get-Command astrbot
Push-Location .\astrbot
astrbot run
```

首次启动仅用于生成 `astrbot/data/cmd_config.json`。在本机受控环境完成管理账号初始化后，以 Ctrl+C 停止这个临时实例并返回根目录。不要把现有的多平台 AstrBot 配置放进此目录。

```powershell
Pop-Location
& $py -I -B -X utf8 setup_astrbot_config.py
```

配置脚本会备份已有 JSON，改成本地单一 QQ 适配器、唯一好友白名单和本机中继。通用 LLM 自动应答关闭，私聊由仓库自带的插件处理。确认插件管理中 `astrbot_plugin_tangtang` 可加载，并将 `settings.local.json` 内的 AstrBot 路径设为 `Get-Command astrbot` 所示可执行文件。

桌面启动器按 SnowLuma 的目录和本地 API 工作。QQ、网关程序与相应授权须自行准备，按软件提供方的要求安装。把受信任的网关安装到 `snowluma/`，包含 `node.exe`、`index.mjs` 及其依赖。其他 OneBot 网关需要自行适配启动器的进程核验、登录检测、主动联系和语音接口。

| 模块 | 本机地址或端口 | 连接要求 |
| --- | --- | --- |
| 聊天中继 | `127.0.0.1:6198` | 密钥取自本机生成的 `secrets/relay_api_key.txt` |
| AstrBot 面板 | `127.0.0.1:6185` | 使用独立管理凭据 |
| AstrBot 反向 WS | `ws://127.0.0.1:6199/ws` | 网关建名为 `astrbot` 的反向连接，访问令牌与 `secrets/onebot_ws_token.txt` 一致 |
| OneBot HTTP | `http://127.0.0.1:3000` | 网关端访问令牌填 `secrets/snowluma_http_token.txt` 中的值 |
| 网关管理页 | `127.0.0.1:5099` | 主动联系监控需要读连接状态。启用时在 `secrets/snowluma_webui.txt` 中单独写入一行 `password=本机管理密码` |

保持这些端口仅本机可达。网关登录机器人账号，提前核对目标好友。启动器会核对本机 HTTP 端口的进程路径、机器人编号与反向 WS 连接。

## 4. 启动与日常检查

```powershell
& $py -I -B -X utf8 tools\doctor.py --ready
& $py -B -X utf8 .\start-tang.pyw
Invoke-RestMethod -Uri 'http://127.0.0.1:6198/health'
```

先解决所有“待配置”项。`doctor.py` 不检查远端余额、模型权限或实际登录。需要桌面控制台时运行 `& $py -B -X utf8 .\tang_console.pyw`。完整控制台涉及语音组件，只有文字环境时优先使用 `start-tang.pyw`。启动聊天服务就可能响应白名单消息，测试环境不要登录正式账号。

正常使用走 `start-tang.pyw` 或 `start-qqbot.cmd`。旧版 `-LegacyStack`、停止脚本和网络辅助仅供维护，运行前查看源码及端口归属。不要在多实例机器上直接运行按端口停止的脚本。默认入口不修改系统代理、TUN 或节点分组。

## 5. 分别启用可选组件

### 官方 GPT 意图辅助

只在本机受信任的 Windows 交互终端中配置。使用独立的、权限及额度受限的项目凭据，要求可用 Responses API 和代码指定的分类模型。密钥不在参数、环境模板或版本库里传递。

```powershell
& $py -I -B -X utf8 tools\manage_intent.py install
& $py -I -B -X utf8 tools\manage_intent.py enable
& $py -I -B -X utf8 tools\manage_intent.py status
```

再将 `relay/config.json` 的 `official_intent_enabled` 设为 true 并重启聊天中继。运行 `tools\manage_intent.py disable` 可关闭本机许可。DPAPI 文件仅限原 Windows 用户使用，移动安装目录或换机时请重新初始化，不复制旧凭据。分类输入范围见 [隐私说明](privacy.md)。

### 主动联系与语音条

先在测试账号核验在线状态和收件人。确认希望由程序主动发信后，将 `proactive/config.json` 的 `enabled` 设为 true。语音条还需准备以下语音资源并将 `voice_enabled` 设为 true。主动语音概率由 `voice_probability` 控制，初值为 0。保留仅文字选项和冷却限制。

### 本机语音与通话

语音模块使用独立 Python 环境。以下基于已有环境记录，其中 GPU 运行时使用匹配的 CUDA 版 torch 与 torchaudio。请按机器和驱动选择合适的安装包。

```powershell
py -3.12 -m venv ame_voice\.venv
py -3.12 -m venv ame_voice\omni\runtime
$voicePy = (Resolve-Path .\ame_voice\.venv\Scripts\python.exe).Path
$modelPy = (Resolve-Path .\ame_voice\omni\runtime\Scripts\python.exe).Path
& $voicePy -m pip install -r ame_voice\requirements.txt
& $modelPy -m pip install torch==2.8.0 torchaudio==2.8.0 --index-url https://download.pytorch.org/whl/cu128
& $modelPy -m pip install -r ame_voice\omni\requirements.txt
```

- 在 `ame_voice/omni/model/` 放置兼容的 OmniVoice 权重、配置、分词器和 `audio_tokenizer/`。在 `ame_voice/omni/lora/` 放置有使用权的 `adapter_config.json` 和 `adapter_model.safetensors`。
- 用自己获授权的素材准备 `ame_voice/omni/refs/` 下六份 WAV，文件名取自 `refs.example.json` 的键。`ame_voice/omni/transcripts.local.json` 是这六个键到准确录音文字的 JSON 映射，值直接写字符串。运行 `& $py -I -B -X utf8 tools\voice_assets.py` 生成本地索引。
- 准备 `ame_voice/voice/hello_ja_p.wav`、`weary.wav` 及 `quick/` 下的八个短音频。完整清单由 [omni_link.py](../ame_voice/omni_link.py) 的 `required_voice_files` 定义。校对 `voices.json` 内使用的文字和对应录音。
- 在 `ame_voice/asr/` 放置兼容 SenseVoice 的 `model.int8.onnx`、`tokens.txt` 和 `silero_vad.onnx`。在带 Windows SDK 的 x64 开发者命令行中进入 `ame_voice`，可使用 `cl /EHsc /std:c++17 /utf-8 loopback.cpp /link Mmdevapi.lib Ole32.lib` 构建本机音频捕获程序。
- 检查虚拟声卡 Cable A、QQ 专用输入和回环音频设备。给授权电话联系人设置唯一好友备注 `P`，在 `settings.local.json` 中配置 `bot_nickname` 为机器人当前昵称。运行 `& $py -I -B -X utf8 tools\doctor.py --voice`。只有在确认对方同意、音频隔离和账号核验均通过后，才把 `phone_enabled` 改为 true。电话组件具有接听与主动呼叫能力。

仓库不提供任何真人声线、音频、模型包或原始表情图。缺少匹配的已核验 PNG 时，表情功能会跳过相关图片。

## 常见故障

| 现象 | 先检查 |
| --- | --- |
| 安装路径不符 | 绑定文件限定本次目录，在新位置重新初始化后再迁移自有配置 |
| 聊天中继在线但 QQ 无回复 | 检查网关当前账号、HTTP 令牌、反向 WS、私聊白名单和插件加载情况 |
| 模型地区拒绝或超时 | 确认服务可用地区、账号模型资格、密钥和网络可达性。默认不需要本机自定义代理 |
| GPT 有请求但很少赶上首次发送 | 对照 `official_intent_stats.first_with_label` 和 `first_wire`，单独看 `later_check`，避免把晚到结果算作提前命中 |
| 语音自检失败 | 逐项查权重、参考音频、文字索引、虚拟声卡和昵称。保持电话关闭直到通过 |
