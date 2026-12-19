# 一键安装 MCP 和 Skill

[下载完整 ZIP](https://github.com/maverick544/rt-thread-studio-mcp/archive/refs/heads/main.zip) · [仓库首页](https://github.com/maverick544/rt-thread-studio-mcp) · [检查启动脚本](../install.cmd)

![安装流程图。全部解压后双击 install.cmd，勾选客户端并核对目录，安装通过后重启客户端。](images/install-overview.svg)

## 开始前

- 使用 Windows x64。先在本机正式安装 RT-Thread Studio。实测 2.3.1，需 CDT、JRE、Make、ARM GCC 5.4.1 和 RealThread QEMU 4.2.0.4 等组件。位置见 [tools.json](../MCP/tools.json)。本项目不分发 IDE、编译器或 QEMU。
- 首次运行需要访问 PyPI 和 Python 运行时下载源。安装器自行准备 uv 和 Python，无需预先安装 Git、Python、Node.js，也不需要提供模型密钥。
- 选用能运行**本地 stdio 进程**的桌面或命令行客户端。纯网页聊天窗口和运行在另一台机器上的云端智能体无法直接访问本机服务。
- 从可信来源取得完整仓库。先保存项目并退出要配置的客户端，避免两个程序同时改写配置。不需要为此关闭其他未选中的智能体。

## 双击安装

1. 选择 ZIP 的“全部解压”。打开解压后的 `rt-thread-studio-mcp-main` 文件夹，双击 `install.cmd`。首次运行的命令窗口会先准备安装环境。不要单独下载脚本，也不要在压缩包预览里运行。
2. 在中文向导中勾选自己的客户端，可多选。标有“已检测”只代表发现了相关目录或命令。没有勾选前不会写入客户端配置。
3. 核对 **Studio 目录**。可选包含 `studio.exe` 和 `eclipsec.exe` 的目录，或包含此 `IDE` 子目录的安装根目录。
4. 核对 **服务目录**。使用本地、可写、独立的英文空目录，例如 `D:\RTThreadStudioMCP`。已安装过可选原服务目录。不要选 IDE、下载目录、现有工程目录、网盘或目录链接。
5. 可点 **预览** 查看配置与 Skill 的实际位置。点 **安装** 后会核验文件、建立单独的 Python 环境、连接 MCP、检查 Studio 与工程目录，并复核示例波形。自检通过后才合并所选配置。安装阶段不会编译用户工程、启动 Studio 窗口或烧录设备。
6. 看到发现 33 个工具后，点 **复制验证口令**，重启客户端并新开对话。收到本地服务信任提示时，核对它指向本次服务目录下的 Python 和 `MCP\server.py`。

> 请用 rtthread_studio 检查环境并列出工程。只调用 studio_status 和 studio_projects，不创建工程，不启动 IDE。

应能看到 Studio 版本和服务目录下的 `Projects` 路径。首次使用时工程列表可以为空。工具发现成功只证明本地服务可用。还要在客户端确认技能已加载，并完成该客户端要求的授权。

## 选择哪一项

表中 `~` 表示当前 Windows 用户目录。所有技能目录下安装的文件夹名均为 `rt-thread-studio`，其中包含 `SKILL.md`、参考资料和脚本。

| 向导选项与命令名 | 默认 MCP 文件 | Skill 父目录 |
| --- | --- | --- |
| [Codex](https://developers.openai.com/codex/mcp/) · `codex` | `~\.codex\config.toml` | [~\.agents\skills](https://developers.openai.com/codex/skills/) |
| [Claude Code](https://code.claude.com/docs/en/mcp) · `claude` | `~\.claude.json` | [~\.claude\skills](https://code.claude.com/docs/en/skills) |
| [Cursor](https://cursor.com/docs/context/mcp) · `cursor` | `~\.cursor\mcp.json` | [~\.cursor\skills](https://cursor.com/docs/context/skills) |
| [VS Code · Copilot](https://code.visualstudio.com/docs/agents/reference/mcp-configuration) · `copilot` | `~\.copilot\mcp-config.json` | [~\.copilot\skills](https://code.visualstudio.com/docs/agents/reference/agent-skills-reference) |
| [VS Code · Local](https://code.visualstudio.com/docs/agent-customization/mcp-servers) · `vscode` | `%APPDATA%\Code\User\mcp.json` | `~\.copilot\skills` |
| [DeepSeek Harness](https://deepseek-harness.github.io/deepseek-harness/guide/mcp-memory) · `deepseek` | `~\.dsh\profiles\desktop\cordis.patch.yml` | `~\.dsh\skills` |
| 通用导出 · `portable` | `服务目录\Agent\mcp.json` | `服务目录\Agent\skills` |

- **Codex** 使用 `CODEX_HOME` 定位配置。默认技能目录可用 `AGENTS_HOME` 指定。如果 `CODEX_HOME\skills` 已有同名技能，先检查该副本，避免生成两份。
- **Claude Code** 与 Claude 桌面版使用不同的配置入口。设置了 `CLAUDE_CONFIG_DIR` 时，使用其下的 `.claude.json` 和 `skills`。
- **VS Code** 使用新 Copilot 模式时选 `copilot`，仍使用编辑器管理的默认 Local 配置时选 `vscode`。新旧入口分别使用 `mcpServers` 和 `servers`。两者共享一个 Skill。已设置 `COPILOT_HOME` 时用它代替 `~\.copilot`。远程容器、Insiders 和自定义编辑器配置请用通用导出并核对运行主机。
- **DeepSeek Harness** 对应带官方 MCP 客户端插件的 Harness，按 `0.3.0-rc.2` 验证。只给 `desktop` 配置追加一条 `insert` 补丁，使用 `@deepseek-ai/dsh-mcp-client`。已设置 `DSH_HOME` 时以它为准。技能目录属于此 DSH 用户。其他同名聊天应用未验证。
- **其他智能体** 选通用导出。把 `Agent\mcp.json` 里的 `mcpServers.rtthread_studio` 条目合入宿主，复制完整的 `Agent\skills\rt-thread-studio` 文件夹。只接受独立命令和参数的客户端，分别填入 `command` 和 `args`。不要用导出文件覆盖已有配置。所有路径都指向本机，换电脑要重新安装。

## 安装之后

默认服务目录为 `%LOCALAPPDATA%\RTThreadStudioMCP`。当这个路径含非 ASCII 字符时，向导会建议同盘根目录下按用户区分的英文目录。没有写权限时可以另选本地可写目录。中文用户名、解压文件夹和客户端配置目录可以保留。Studio 的旧编译链在中文工程路径上可能找不到 `rtthread.h`。

| 保留的位置 | 用途 |
| --- | --- |
| 服务目录中的 `install.cmd` | 重开向导，检查、增添客户端或撤销上次接入 |
| `MCP`、`installer`、`skills`、`examples` 等安装内容 | 可独立运行的服务、安装器、示例和校验材料 |
| `Projects`、`Workspace`、`MCP\state`、`MCP\logs`、`MCP\exports` | 用户工程、工作区、仿真登记、运行记录和导出 |
| `%LOCALAPPDATA%\RTThreadStudioMCP-Tools` | 私有 uv、Python、依赖缓存和安装互斥锁 |

安装后可以移走下载的 ZIP 和原解压目录。不要移动服务目录、移除工具目录或把本地安装目录当作干净源码上传。安装器不会修改系统 PATH 或将私有 Python 注册为系统默认版本。

## 单独验证 Skill

在**服务目录**打开 PowerShell。把第一行改成上表中本次已安装的命令名。示例从检查结果取得该客户端实际的 Skill 路径，再让它通过 stdio 读取环境和工程。没有系统 Python 也可以运行。

```powershell
$client = 'codex'
$check = .\install.cmd --agents $client --check | ConvertFrom-Json
if (-not $check.ok) { throw 'Check the selected installation' }
$bridge = Join-Path $check.agents.$client.skill 'scripts\studio_mcp.py'
$info = & .\MCP\.venv\Scripts\python.exe -I -B $bridge discover studio_verify | ConvertFrom-Json
$info | Select-Object ok,count,missing,errors
$info.results.studio_projects
```

预期 `ok` 为真、`count` 为 33、`missing` 和 `errors` 为空。`discover studio_verify` 只读取工具说明，不执行编译。此检查验证了 Skill 脚本与本地服务的连接，客户端是否自动加载 Skill 仍要在其技能列表和新会话中确认。

## 新建仿真工程

安装完成后，在智能体的新会话中给出明确的工程名。例如可以直接发送下面的任务。

> 使用 rt-thread-studio Skill 和 rtthread_studio MCP。先核对工具和工程目录，确认 First_Beacon 不存在后创建该 F407 仿真工程，编写 PF9 低电平点亮的闪灯代码，编译并在 QEMU 上验证。报告实际的编译错误、警告、测试结果和波形采样位置。遇到同名工程就停止，不覆盖、不打开桌面窗口、不烧录。

也可以在**服务目录**打开 PowerShell，通过附带的示例预览和创建另一个工程。第二条命令带 `--apply`，会实际新建、修改、编译和仿真。遇到同名工程请先检查，避免重复执行。

```powershell
.\MCP\.venv\Scripts\python.exe -I -B .\examples\morse-beacon\demo.py --create Install_Beacon
.\MCP\.venv\Scripts\python.exe -I -B .\examples\morse-beacon\demo.py --create Install_Beacon --apply
```

这条路线使用 RT-Thread 5.2.1 标准版和 STM32F407 虚拟板。仿真仅验证虚拟板，不能证明实板接线、供电或时钟正确。

## 检查、升级和撤销

- **检查** 会比对所选客户端、安装文件和依赖版本，重新调用 MCP。不会自动修复或启动聊天。先前已成功的安装可用安装目录里的脚本离线检查。
- **升级** 时从新版 ZIP 中运行 `install.cmd`，选择原服务目录和要更新的客户端。已存在同名但内容不同的服务、被手改的技能文件、无法解析的配置或不兼容的文件迁移都会中止。需要升级依赖时先准备新环境，切换后旧环境可在 `MCP\.previous-venv-*` 找到。正在使用中的环境可能拒绝切换，先退出客户端再重试。
- **撤销上次接入** 会显示最近一次实际修改的客户端。确认后仅还原这一批配置和 Skill，保留服务、依赖、项目和工作区。重复执行同一安装不会额外产生一条空撤销记录。撤销不会把服务降级。通用导出只管理本机的 `Agent` 文件夹。已经手动复制到其他客户端的条目和技能需在相应客户端自行移除。
- **配置有后续改动** 时，整批自动撤销会停止，防止覆盖新增数据。先在客户端移除名为 `rtthread_studio` 的条目。DeepSeek 用户只移除对应插件的 `insert` 补丁。确认没有其他客户端共用或自行修改后，再移除自己的 `rt-thread-studio` 技能文件夹。不要删除整个配置文件。若还要移走服务目录，请先备份项目、登记信息和运行结果。

## 命令行与排查

在完整解压目录或服务目录中运行。下面四条命令分别演示预览、安装、检查和撤销。撤销会实际还原最近一个批次，按需单独使用。

```powershell
.\install.cmd --agents "codex,claude" --dry-run
.\install.cmd --agents "codex,claude"
.\install.cmd --agents "codex,claude" --check
```

```powershell
.\install.cmd --undo
```

可选参数 `--ide "D:\RT-ThreadStudio\IDE"` 和 `--root "D:\RTThreadStudioMCP"` 指定两个目录。`--profile-root` 可指向**专用测试目录**，绕开正常客户端路径，复查时须使用同一参数。它不改变服务目录和工具缓存位置。命令行成功返回 0，失败返回非零。正常运行的结果以 JSON 输出，进度写入标准错误。

| 看到的情况 | 处理办法 |
| --- | --- |
| 首次准备环境失败 | 确认机器为 Windows x64，允许 Windows PowerShell 运行，能访问 `files.pythonhosted.org`、`pypi.org` 和 Python 下载源。网络恢复后重试。不要关闭证书或文件校验。 |
| 找不到 Studio 或支持包 | 检查 Windows 安装登记、IDE 目录和 [工具链相对路径](../MCP/tools.json)，通过 Studio 补齐包后再试。 |
| 预览发现同名服务或 Skill | 先核对原来的路径。希望保持原配置时改选通用导出。 |
| 安装后智能体看不到工具 | 完全退出并重启客户端，确认使用正确的本地用户和模式，再检查 MCP 信任、启用状态及组织策略。 |
| 目录不能修改或文件被占用 | 检查路径是否可写，关闭正在写配置的客户端。避免符号链接、目录联接和硬链接。 |
| 安装文件校验失败 | 使用全新、完整解压的仓库。修改源码后需由维护者重新生成安装清单。 |

## 可复查的范围

安装脚本固定 uv 0.12.17 和 CPython 3.13.15，核对下载的 uv 包与程序摘要。Python 依赖来自 [版本与哈希清单](../installer/tested.lock)，DeepSeek 配置检查另用 [PyYAML 清单](../installer/yaml.lock)。[安装文件清单](../installer/payload.json) 控制复制范围，不会把源码目录里的其他项目、环境或日志一起复制。清单用于检查文件完整性，仍需从可信仓库取得启动脚本。

配置合并仅插入条目，保留原始字节。服务目录中的 `.rtthread-undo.json` 记录路径、摘要和插入位置，无需存放完整客户端配置。升级受管理的 Skill 时可记录上一版技能文件。请将这些本地记录留在自己的电脑上。

在 Windows 隔离用户目录中测试了多客户端同时安装、重复安装、离线检查、冲突拒绝、撤销和故障回滚。Codex CLI 读取了注册项，Claude Code 完成连接。GitHub Copilot CLI 1.0.129 同时识别用户级服务和个人 Skill。Cursor 只做了配置文件与冲突测试，VS Code Local 核对过编辑器配置格式，均未在对话界面运行模型。DeepSeek Harness 同版官方连接器读取测试补丁中的配置后，实际创建了工程、编辑 C、编译并运行 QEMU，两次英文路径试验均通过 29 项检查。DeepSeek 测试使用隔离目录，没有改动日常桌面配置或调用云端模型。各客户端是否自动选择工具仍需在自己的新会话中确认。
