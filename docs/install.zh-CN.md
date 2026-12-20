# 一键安装 MCP 和 Skill

[下载完整 ZIP](https://github.com/maverick544/rt-thread-studio-mcp/archive/refs/heads/main.zip) · [仓库首页](https://github.com/maverick544/rt-thread-studio-mcp) · [检查启动脚本](../install.cmd)

![安装流程图。全部解压后双击 install.cmd，勾选客户端并核对目录，安装通过后重启客户端。](images/install-overview.svg)

## 开始前

- 使用 Windows x64。先在本机正式安装 RT-Thread Studio。实测 2.3.1，需 CDT、JRE 和内置 Make。所需 ARM GCC 5.4.1、RealThread QEMU 4.2.0.4 可以在接入后由 MCP 分别准备。位置见 [tools.json](../MCP/tools.json)。本项目不分发 IDE、编译器或 QEMU。
- 首次运行需要访问 PyPI 和 Python 运行时下载源。安装器自行准备 uv 和 Python。若从 PyPI 下载 uv 时网络出错，安装器会尝试同版本的官方 GitHub 发布包。两条路径分别核对压缩包，再核对同一份程序摘要。校验失败会停止。无需预先安装 Git、Python、Node.js，也不需要提供模型密钥。
- 选用能运行**本地 stdio 进程**的桌面或命令行客户端。纯网页聊天窗口和运行在另一台机器上的云端智能体无法直接访问本机服务。
- 从可信来源取得完整仓库。先保存项目并退出要配置的客户端，避免两个程序同时改写配置。不需要为此关闭其他未选中的智能体。

## 双击安装

1. 选择 ZIP 的“全部解压”。打开解压后的 `rt-thread-studio-mcp-main` 文件夹，双击 `install.cmd`。首次运行的命令窗口会先准备安装环境。不要单独下载脚本，也不要在压缩包预览里运行。
2. 在中文向导中勾选自己的客户端，可多选。标有“已检测”只代表发现了相关目录或命令。没有勾选前不会写入客户端配置。
3. 核对 **Studio 目录**。可选包含 `studio.exe` 和 `eclipsec.exe` 的目录，或包含此 `IDE` 子目录的安装根目录。
4. 核对 **服务目录**。使用本地、可写、独立的英文空目录，例如 `D:\RTThreadStudioMCP`。已安装过可选原服务目录。不要选 IDE、下载目录、现有工程目录、网盘或目录链接。
5. 可点 **预览** 查看配置与 Skill 的实际位置。点 **安装** 后会核验文件、建立单独的 Python 环境、连接 MCP、检查 Studio 与工程目录，并复核示例波形。自检通过后才合并所选配置。安装阶段不会编译用户工程、启动 Studio 窗口或烧录设备。
6. 确认发现 43 个工具后，点 **复制验证口令**，重启客户端并新开对话。收到本地服务信任提示时，核对它指向本次服务目录下的 Python 和 `MCP\server.py`。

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

预期 `ok` 为真、`count` 为 43、`missing` 和 `errors` 为空。`discover studio_verify` 只读取工具说明，不执行编译。此检查验证了 Skill 脚本与本地服务的连接，客户端是否自动加载 Skill 仍要在其技能列表和新会话中确认。

## 按需准备芯片环境

`install.cmd` 安装服务与 Skill。第一次运行另查 `studio_status`。`ok=true` 表示基础 Studio 可用。`ready.arm_build` 还检查 Make、GCC 响应、关键文件与路径。要实际试编译，请用 `studio_preflight(deep=true)`。`ready.qemu` 另查模拟器，实板开发用不到它。支持包按[官方索引](https://github.com/RT-Thread-Studio/sdk-index)固定版本准备，仓库仅附[清单](../MCP/sdk-catalog.json)。使用前核对相应厂商条款。

在智能体新对话中可直接使用以下口令。

> 我的芯片是 STM32F407ZGT6，开发板为 STM32F407-ATK-EXPLORER。先用 studio_environment 给我安装预览，注明需下载的包、版本、空间以及现有包是否保留。不要连接硬件。

> 我只想跑虚拟板。用 STM32F407ZG，target 选 qemu，准备缺少的编译器和模拟器。显示计划后按我已授权的范围执行，完成后复查 ready.qemu。

没有原生 MCP 的客户端也能通过标准库调用器预览。从**固定服务目录**打开 PowerShell，运行以下只读示例。若有多处安装，先确认 `$homeDir`。

```powershell
$homeDir = (Resolve-Path '.\MCP').Path
$python = Join-Path $homeDir '.venv\Scripts\python.exe'
$bridge = '.\skills\rt-thread-studio\scripts\studio_mcp.py'
$req = @{chip='STM32F407ZGT6'; board='STM32F407-ATK-EXPLORER'; action='install'; apply=$false}
$reply = $req | ConvertTo-Json -Compress | & $python -I -B $bridge --home $homeDir call studio_environment --json-file - | ConvertFrom-Json
if ($LASTEXITCODE -or -not $reply.ok) { throw $reply.error }
$reply.result | Select-Object can_apply,ready,blocked,changes,download_bytes,install_bytes
$reply.result.packages | Select-Object name,version,installed,destination,cached_file,sha256
```

先核对上述版本、目标和安装范围。只有确认要改这份 Studio 的 SDK、`can_apply` 为真且确有缺失时，才在同一 PowerShell 窗口运行下一段。需要安装时先保存代码、退出 Studio 再重新预览。不要在多人共用的 IDE 中替其他人改环境。

```powershell
if (-not $reply.result.can_apply -or -not $reply.result.changes) { throw 'No approved changes to apply' }
$req.apply = $true
$req.expected_sha256 = $reply.result.plan_sha256
$done = $req | ConvertTo-Json -Compress | & $python -I -B $bridge --home $homeDir --timeout 900 call studio_environment --json-file - | ConvertFrom-Json
if ($LASTEXITCODE -or -not $done.ok -or -not $done.result.ready) { throw 'Recheck the environment before retrying' }
$done.result | Select-Object applied,ready,installed,pending
```

- **装到哪里**　官方包解压到所选 Studio 的 `repo\Extract` 版本目录。预览中的 `matched` 检查现有关键文件。新装时核验官方 ZIP、Git 提交和完整文件树。关键文件不匹配时保留原目录。部分包的 YAML 版本与发布标签不同，预览列出两者。重开 Studio 后核对 SDK 管理器，服务按文件和实际构建结果检查。
- **离线安装**　首次接入 MCP 的 Python 依赖需预先准备好。联网电脑用相同的芯片、板型和选项，以 `action="cache"` 预览并提交。只复制清单对应的原始 ZIP 到另一台电脑预览所列的 `cached_file` 位置，默认 `MCP\state\sdk-cache`。改用 `action="install",offline=true` 重新预览和提交。缓存摘要不符时先把冲突文件另存，核对软件版本和来源。安装时保留足够的下载、解压空间。
- **撤销支持包**　用上次安装的芯片、板名、目标、`with_sdk` 和 `with_probe`，改成 `action="rollback"` 获取新计划。仅最近一次由本服务新增且内容未变的包可移出，提交后 `backup` 给出保留位置。先检查其他工程是否依赖这些包。恢复方式为再次预览安装，独立保留备份和工程。安装器中“撤销接入”只撤销选中的客户端批次。
- **直接编译**　用 `studio_bringup` 时默认 `with_sdk=false`，自带的板级实现用已有或新装的 GCC 构建。指定 `with_sdk=true` 才额外准备芯片包与适配的板级包。两条路线共用工具链，生成的 5.2.1 工程不会混入其他版本 BSP。`with_probe=true` 为支持的 F407ZG 额外备好 ST-LINK 工具，不会安装系统 USB 驱动。
- **失败后复查**　SDK 预览、`studio_projects`、`studio_diagnostics` 分别说明包、工程、构建到了哪一步。保留已创建的工程，排错后从 `studio_build` 继续。下载分批时可以先缓存再安装。超时后不要重复发送烧录或写入命令。

## 新建仿真工程

安装完成后，在智能体的新会话中给出明确的工程名。例如可以直接发送下面的任务。

> 使用 rt-thread-studio Skill 和 rtthread_studio MCP。先核对工具和工程目录，确认 First_Beacon 不存在后创建该 F407 仿真工程，编写 PF9 低电平点亮的闪灯代码，编译并在 QEMU 上验证。报告实际的编译错误、警告、测试结果和波形采样位置。遇到同名工程就停止，不覆盖、不打开桌面窗口、不烧录。

也可以在**服务目录**打开 PowerShell。首先只运行第一条命令，确认 `qemu_ready=true`、工作区空闲且没有重名。若缺少模拟器，先用 `studio_environment` 预览 `chip=STM32F407ZG`、`target=qemu`、`with_sdk=false`，板名留空。第二条带 `--apply` 的命令会新建、修改、编译和仿真。

```powershell
.\MCP\.venv\Scripts\python.exe -I -B .\examples\morse-beacon\demo.py --create Install_Beacon
.\MCP\.venv\Scripts\python.exe -I -B .\examples\morse-beacon\demo.py --create Install_Beacon --apply
```

这条路线使用 RT-Thread 5.2.1 标准版和 STM32F407 虚拟板。仿真仅验证虚拟板，不能证明实板接线、供电或时钟正确。

转移到新电脑、查找引脚冲突或准备现场演示时，按[换机、排障与首板验收附录](field-guide.zh-CN.md)核对资料、离线依赖与验收记录。`studio_status.components` 会逐项检查启动文件、CDT、JRE 和诊断数据库。看到缺失项先修复对应 Studio，`studio_environment` 的 `cache` 操作仍可独立备包。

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
| 找不到 Studio 或支持包 | 检查 Windows 安装登记、IDE 目录和 [工具链相对路径](../MCP/tools.json)，基础 IDE 需在本机完成安装。缺少 GCC 或 QEMU 可从 `studio_environment` 开始。 |
| 预览发现同名服务或 Skill | 先核对原来的路径。希望保持原配置时改选通用导出。 |
| 安装后智能体看不到工具 | 完全退出并重启客户端，确认使用正确的本地用户和模式，再检查 MCP 信任、启用状态及组织策略。 |
| 目录不能修改或文件被占用 | 检查路径是否可写，关闭正在写配置的客户端。避免符号链接、目录联接和硬链接。 |
| 安装文件校验失败 | 使用全新、完整解压的仓库。修改源码后需由维护者重新生成安装清单。 |

## 可复查的范围

安装脚本固定 uv 0.12.17 和 CPython 3.13.15，核对下载的 uv 包与程序摘要。Python 依赖来自 [版本与哈希清单](../installer/tested.lock)，DeepSeek 配置检查另用 [PyYAML 清单](../installer/yaml.lock)。[安装文件清单](../installer/payload.json) 控制复制范围，不会把源码目录里的其他项目、环境或日志一起复制。清单用于检查文件完整性，仍需从可信仓库取得启动脚本。

配置合并仅插入条目，保留原始字节。服务目录中的 `.rtthread-undo.json` 记录路径、摘要和插入位置，无需存放完整客户端配置。升级受管理的 Skill 时可记录上一版技能文件。请将这些本地记录留在自己的电脑上。

在 Windows 隔离用户目录中，首次勾选全部 7 个入口共写入 73 个文件。移走解压目录后，离线检查与重复安装成功，重复写入 0 项。已有同名服务或安装后手动改过的配置会阻止冲突操作。用原项目 `8b1f12d` 下载包升级，工具从 39 项变为 43 项，6 份 Skill 共更新 48 个文件。旧的客户端配置保留，连续撤销两次后原配置逐字节恢复，用户工程保留。应用撤销只处理接入配置与技能，固定服务仍在。

新版已用同版 DeepSeek Harness 官方连接器和 JavaScript MCP SDK 交叉验证，见[跨客户端记录](clients.zh-CN.md)。之前还验证过 Codex CLI 注册、Claude Code 连接和 GitHub Copilot CLI 识别服务、技能。Cursor 与 VS Code Local 核验了配置，未在桌面对话中运行模型。各客户端是否会自动选择工具仍需在自己的新会话中确认。
