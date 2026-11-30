> 2026-11-16 更新：已接入本地 SS / AnyTLS 订阅与简化网页入口。先看 [快速使用说明](QUICKSTART.md)，下文保留云节点版本的接口与历史说明。

# Python 连接工具（试用）

Windows 与 macOS 使用同一份脚本，要求 Python 3.11+；云节点模式仅用标准库，订阅节点按需安装 Python 支持库，不使用独立代理 EXE。
支持 TLS HTTP CONNECT 云节点及本地 SS / AnyTLS 订阅。「全局使用」可启停系统 HTTP/HTTPS 代理，具体范围见 QUICKSTART.md。

## 在启动器中使用

1. 解压并保留整个 `python-connection` 文件夹，不能只复制一个 `.py` 文件。
2. 「管理模型 → 代理配置 → 新建代理」填写名称，展开高级选项并启用 Python。
3. Python 环境留空自动检测；脚本选择 `ai-connection.py`。
4. 新版「管理连接与分流」打开本地网页，可新建云节点、编辑方案名称和认证，管理所有连接共用的直连清单；已有方案直接显示。导入旧包请先运行 `ai-connection.py menu`，选 `2` 并填写旧包目录（包含 `config.json` 和 `credentials.json`）；旧包不会修改，目标方案已存在时不会覆盖。旧版脚本仍使用终端菜单。
5. 回到启动器点击「检测 / 刷新方案」，选择导入的方案并保存。
6. 项目编辑页的「代理」选择这个方案，然后照常启动 Codex 或 Claude Code。自定义 API 模式也支持。

普通代理模式可随时重新选择；建议新建独立预设，保留原代理用于回退。
回退旧版启动器前，先把使用 Python 方案的项目切回原普通代理；旧版不认识 Python 预设。
退出 CLI 后，本次会话监听自动关闭。可以同时启动多个项目，不需要额外运行固定端口代理。
Codex 会自动使用 `--no-daemon` 独立运行，防止已有共享后台绕过本次代理环境。
脚本先检测当前 CLI 是否支持该选项；不支持时明确报错，需更新 Codex 后使用。
此设置仅作用于通过 Python 方案启动的 Codex，不修改全局配置或关闭其他会话的后台服务。

## 放在哪里

- Windows：例如 `%USERPROFILE%\cc-connection\python-connection`，桌面也可以；不要移动后仍使用旧路径。
- Mac：建议 `~/cc-connection/python-connection`。桌面、文稿、下载等目录可能需要 macOS 文件夹访问授权；检测超时时先处理系统提示。无需开启完全磁盘访问权限，也不要关闭系统保护。
- Mac 第一次从启动器打开终端时，系统可能询问是否允许控制 Terminal；这是启动终端所需的自动化权限。
- 解压目录需要可写，因为方案保存在脚本旁的 `profiles/<方案 ID>/`。
- Windows 任务管理器会显示 `python.exe`；脚本不隐藏进程，不创建系统服务。

## 单独运行

双击 Mac 的 `manage.command` 或 Windows 的 `manage.cmd` 打开管理页。窗口中提示的管理端口只用于本机；认证凭据通过自动打开的页面传递，不打印在终端。开启全局代理时请保留管理终端。关闭网页后可以再次打开同一个助手；点击「退出连接助手」会停止本助手管理的连接并恢复全局代理设置。不要将脚本目录放在公开共享文件夹。

Windows PowerShell（从脚本目录运行）：

```powershell
py -3 .\ai-connection.py menu
py -3 .\ai-connection.py web
py -3 .\ai-connection.py --profile default doctor
py -3 .\ai-connection.py --profile default run -- codex
py -3 .\ai-connection.py --profile default run -- claude
```

macOS（用实际 Python 3.11+ 解释器替换 `python3`）：

```sh
python3 ./ai-connection.py menu
python3 ./ai-connection.py web
python3 ./ai-connection.py --profile default doctor
python3 ./ai-connection.py --profile default run -- codex
python3 ./ai-connection.py --profile default run -- claude
```

可从任意目录用脚本完整路径执行；CLI 的工作目录保持为当前项目。

## 使用方式

- **仅终端使用**。在「使用」页选 Codex 或 Claude Code、项目目录和权限，复制启动命令。命令自动为本次 CLI 启动专用代理，CLI 退出时关闭自己的端口。浏览器、其他终端和当前窗口后续运行的命令沿用各自的设置。已有项目也可以从 CC 启动器启动。
- **全局使用**。在「使用」页打开开关，跟随系统 HTTP/HTTPS 代理的浏览器、终端工具和其他应用会按开启时的方案分流。关闭开关恢复设置，已经单独启动的终端可继续运行。更换全局节点时先关闭再开启。
- **高级共享终端入口**。可用 `--profile 方案ID serve` 启动共享端口，其他终端通过 `--profile 方案ID attach -- codex` 接入。停止共享入口会断开所有使用它的连接。
- Codex 桌面客户端的历史记录与完整请求覆盖仍待验收，管理页目前只提供既有受管会话的退出入口。
- **配置**用于添加、编辑、检测和选用连接。**使用**提供全局开关和终端命令。**访问规则**是一份所有云节点和订阅共用的直连清单。

## 云入口的证书

只有 IP 的 TLS HTTP CONNECT 入口可留空证书域名。默认校验受信证书中的 IP Address；自签证书可使用从服务端确认的 SHA-256 指纹。已有域名方案继续使用域名校验。操作见[快速使用说明](QUICKSTART.md)。

## 分流和凭据

首次运行合并已有方案的显式直连条目和预置项到 `profiles/.direct-list.json`。换节点时沿用这份清单。添加或删除后新启动的终端和全局代理读取修改。订阅、认证和节点选择分别保存。
已有明确的屏蔽条目继续生效。其余请求依次检查显式直连和可选的国内清单，未命中时走代理。原先个别方案的全代理模式、强制代理或兜底动作由上述统一规则替代。公司域名按预置的专用 DNS 解析，服务器不可用时返回失败。

旧方案从 `config.json` / `credentials.json` 读取；网页保存后使用原子写入的 `connection.json` 同时保存配置和认证，旧文件保留作回退副本。新旧文件均含敏感信息，只由 Python 使用。不要把 `profiles` 提交到代码仓库或分享给别人。回退到不识别 `connection.json` 的旧脚本会读取旧配置，修改不会自动同步回旧文件。
启动器只保存解释器、脚本路径、方案 ID；高级模式复制的命令不包含代理密码。
项目原有模型 API Key 和登录方式保持原来的处理方式，Python 不接管模型认证。

## 诊断边界

`UPSTREAM_TCP_TLS` 表示入口 TCP/TLS 连接失败，`TLS_CERTIFICATE` 表示证书验证失败，
`UPSTREAM_AUTH` 表示代理认证失败，`UPSTREAM_CONNECT` 表示上游连接被拒绝。
`CLI_ISOLATION` 表示 Codex 不能保证本次会话隔离；检查 CLI 版本或移除 `--remote` 参数。
按需 `run` 会先验证加密入口及上游 CONNECT；失败不启动 CLI，也不自动直连。常驻启动只在本地监听，点击「测试已保存方案」才执行独立网络诊断；实际请求失败也不会改走直连。停止诊断不会停止正在使用的常驻连接。
HTTP 401 仅说明目标给出了未认证响应；403 也可能是目标封禁，均不等于模型调用成功。
模型认证失败需要处理 Codex / Claude Code 本身的账号；Python 不会自动登录或替换 Key。

## 开发验证

`python3 -m unittest discover -s python-connection/tests -v`（测试 TLS fixture 还需要 `openssl` 命令）。
包含本机免密连接、云端认证、TLS 证书错误、IPv6 TLS、流式传输、规则优先级、公司 DNS 失败、旧包导入、路径引用、并发端口、环境隔离和 POSIX 中断清理；还覆盖网页来源校验、认证脱敏、原子保存、过期编辑拒绝、常驻停止清理及 CLI 关闭不误停常驻。
Windows Job Object、Windows 真实终端和模型调用必须在 Windows 实机另行验收；Mac 的结果不能代替。

接口版本 1：`profiles --json` 保持原 `protocol` 和方案 ID 列表，新增可选 `capabilities`。支持新能力的启动器用 `web` 打开管理页，不支持的旧启动器继续 `menu`；`doctor` / `run -- CLI ...` 不变。
传输和规则由 Python 独立实现，订阅导入和 SS / AnyTLS 不依赖启动器实现协议逻辑。
