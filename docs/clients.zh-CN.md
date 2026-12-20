# 在其他智能体中使用 RT-Thread Studio MCP

Windows 用户可按[一键安装说明](install.zh-CN.md)勾选自己的客户端，自动接入本地服务和 Skill。手动维护配置或测试连接器时，再按本文选择对应的方法。只有验证 JavaScript 或 DeepSeek 连接器时需要 Node.js。所有实际构建都在已安装 Studio 的 Windows 主机上进行。

## 哪些环节做过实测

当前服务共 43 项。表内的 33 项记录来自较早的版本。升级后重启客户端，用新会话检查是否发现 `studio_preflight`、`studio_sdk_job`、`studio_snapshot` 和 `studio_resources`。仍只显示旧工具时先核对启动路径。

| 使用入口 | 实测范围 | 仍需在自己的环境确认 |
| --- | --- | --- |
| 独立智能体与[随附 Skill](../skills/rt-thread-studio/SKILL.md) | 按说明创建 `AmberPair`、修改 C、构建、仿真和时序反例。另一位智能体依据新版 Skill 处理 F103C8 引脚冲突并编译、导出和复读证据 | 客户端如何加载 Skill，能否启动本地进程 |
| DeepSeek Harness 官方连接器 `0.3.0-rc.2` | 识别 43 个工具。F407 和 F103 体检、仿真建项、5 文件快照、修改 LED、重连复读两份报告。旧版另做过 F103C8 建项、编译和 N 信标采样 | 未更改桌面配置、未调用云端模型。桌面会话中模型如何选工具尚未测试 |
| JavaScript MCP SDK `1.32.3` | 43 份输入定义与 DeepSeek 一致。联调中读取差异、拒绝错误摘要、恢复、重建，再核对 QEMU 的 29 项结果 | 下方随附的 `read-only.mjs` 示例只读，不触发构建 |
| OpenAI Agents SDK `0.28.0` 与 Python MCP 客户端 `2.4.0` | `MCPServerStdio` 列出 33 个工具，读取工程、分页和 29 项结果 | 本地客户端测试，未运行模型回合 |
| Codex | 用户级 Skill 和 MCP 在新会话可识别，能读取源码和验收记录 | 换机后要重新配置实际路径 |
| Claude Code `2.1.240` | 临时配置中通过 stdio 连接检查，状态为 `Connected` | 未执行模型回合 |
| GitHub Copilot CLI `1.0.129` | 一键安装后 `mcp get` 识别用户级服务，`skill list` 识别个人技能 | 未执行模型回合或 VS Code 新版对话 |
| Cursor | 在临时用户目录检查 JSONC 合并、Skill 路径、重复安装和撤销 | 未在桌面窗口运行模型 |
| VS Code `1.149.0` | 隔离的用户数据目录接受服务定义，核对了可执行文件路径和参数 | 未在 Copilot 对话中运行工具 |

下面用到的 `RTT_Beacon` 是[手册第 12 节](guide.zh-CN.md)创建的示例。如果尚未创建它，可以直接使用第 2 节的 `--create` 路线建立不同的 N 信标。

## 1. 把服务定义交给客户端

从已配置的服务根目录打开 PowerShell。先设置 `$py`，再选一条对应宿主的命令。脚本只检查服务脚本与虚拟环境位置并打印配置片段，不读取或写入宿主设置。路径是本机绝对路径，分享前请检查。

```powershell
$py = '.\MCP\.venv\Scripts\python.exe'
& $py -I -B .\MCP\client_config.py codex
& $py -I -B .\MCP\client_config.py claude
& $py -I -B .\MCP\client_config.py cursor
& $py -I -B .\MCP\client_config.py copilot
& $py -I -B .\MCP\client_config.py vscode
& $py -I -B .\MCP\client_config.py deepseek
```

- [Codex](https://developers.openai.com/codex/mcp/) 使用 TOML 的 `mcp_servers.rtthread_studio`。同名项已有时先检查原路径。启动和长任务超时单位为秒。
- [Claude Code](https://code.claude.com/docs/en/mcp)、[Cursor](https://cursor.com/docs/context/mcp) 和 [Copilot](https://code.visualstudio.com/docs/agents/reference/mcp-configuration) 的 JSON 外层是 `mcpServers`。[VS Code Local](https://code.visualstudio.com/docs/agent-customization/mcp-servers) 使用 `servers`。按各自宿主的说明合并单个条目，保留已有服务。
- [DeepSeek Harness](https://deepseek-harness.github.io/deepseek-harness/guide/mcp-memory) 的输出是 `McpClientHost` 接受的单个 stdio 配置对象。下方示例直接在内存中使用它。它不包含桌面端 profile、登录信息或插件安装步骤。启动超时为 45,000 ms，单次调用超时为 300,000 ms。
- 若服务另装在其他位置，生成时加 `--home` 和受信任的 MCP 目录绝对路径。只指定含 `server.py` 与 `.venv\Scripts\python.exe` 的本地目录。
- 宿主只有命令执行能力时，使用 [Python 调用器](../skills/rt-thread-studio/references/bridge.md)。将整个技能目录复制到宿主支持的技能位置。服务注册和 Skill 加载需要分别完成。

首次连接可先让智能体执行一项只读任务。

> 使用 rtthread_studio 列出工程。找到 RTT_Beacon 后，读取 applications/led_pf9.c 的前 37 行和下一页，比对两页的 sha256，再查当前构建、队列和 LED 测试是否有效。找不到工程时停止，不得换用默认工程。不要写文件、编译、开窗口或控制实板。

## 2. 用同版本 DeepSeek Harness 连接器实测

[示例代码](../examples/clients/deepseek.mjs)通过官方组件 `McpClientHost` 和 `dsh-tool-registry-native` 注册并调用 `mcp__rtthread_studio__studio_projects` 等工具。调用次序由本地脚本确定。执行过程中不需要打开 DeepSeek 桌面应用、登录或提交令牌。

在 Windows PowerShell 从仓库根目录运行。实测 Node.js 24.19.0、npm 11.17.0。首次安装依赖需要网络，`npm ci` 会重建示例文件夹下的 `node_modules`，建议使用干净的副本。依赖版本和完整性值见[锁文件](../examples/clients/package-lock.json)。

```powershell
$homeMcp = (Resolve-Path .\MCP).Path
npm ci --prefix .\examples\clients --ignore-scripts --no-audit --no-fund
if ($LASTEXITCODE -ne 0) { throw 'Check npm installation and dependency access' }
$ds = '.\examples\clients\deepseek.mjs'
```

若从 GitHub ZIP 解压目录运行上述命令，而服务由安装器放在其他地方，请将 `$homeMcp` 改为该服务中的 `MCP` 绝对路径，确认其中有 `.venv\Scripts\python.exe`。也可直接在已安装的服务目录中运行，示例在 `examples\clients`。请在运行 `npm ci` 前确认当前目录。

### 试一次实板工程编译

此示例使用 `STM32F103C8T6`、`custom-f103c8`、内部时钟 64 MHz、RAM 日志，关闭可选外部引脚。先检查 `ready`、`missing`、`blocked` 和 `warnings`。它要求本地已有匹配的 GCC，不会下载安装包、接触实板或修改桌面客户端。换用未占用的工程名。

```powershell
node $ds $homeMcp --board DSH_BoardC8
```

确认计划，且 `ready=true` 后再执行。提交命令会在同一连接重新预览，使用本次顶层摘要创建新工程并编译。最后一条命令开新连接，只复读当前项目的构建依据。两次 `elf_sha256` 应一致，`files=47`，`build.errors=0`，`physical_run_verified=false`。如需确认引脚、串口、下载能力，转到[图文手册](guide.zh-CN.md)的硬件章节。

```powershell
node $ds $homeMcp --board DSH_BoardC8 --apply
if ($LASTEXITCODE -ne 0) { throw 'Inspect the project before retrying' }
node $ds $homeMcp --evidence DSH_BoardC8
```

### 再试一次仿真与波形

**只读检查**适合已经通过验收的仿真工程。命令会分批读取 PF9 源码，并要求当前 ELF 的队列和 LED 记录有效。输出含驱动和固件摘要。

```powershell
node $ds $homeMcp --project RTT_Beacon
```

**建项和写入**请用未占用的名字。第一条只返回计划路径，确认目标后再运行第二条。工程目录已存在时会拒绝。

```powershell
node $ds $homeMcp --create DSH_BeaconN
```

```powershell
node $ds $homeMcp --create DSH_BeaconN --apply
```

连接器调用项目创建、源码预览与写入、复读、全量构建和两组仿真，再让新 QEMU 实例采样 PF9。示例复用 K 的驱动接口，把节奏换成字母 N。最后由本机 [verify_trace.py](../skills/rt-thread-studio/scripts/verify_trace.py) 复核至少 2 个完整周期。成功时返回 `mode=built`、`checks=29`、`target_period_ticks=2400`，并给出本轮驱动、ELF 与 CSV 的摘要。

| PF9 | 低，亮 | 高，灭 | 低，亮 | 高，灭 |
| --- | ---: | ---: | ---: | ---: |
| N，划点 | 600 | 200 | 200 | 1400 |
| A，点划，作为反例 | 200 | 200 | 600 | 1400 |

首轮仿真编译 0 错误、0 警告，29 项通过。239 点横跨 9353 个客机 tick，14 次翻转，最大采样间距 48 tick，观察到 3 个完整 N。按相同周期的 A 对齐失败。轮次间的边沿数随起始相位和机器负载变化。

**中断或失败**时先查看输出的 `step`。若 `inspectBeforeRetry=true`，先用 `studio_projects` 查新目录，再用 `studio_results` 和 `studio_diagnostics` 判断已有产物。不要重复覆盖或把旧固件当作本次结果。只想看本轮记录时，按[工具说明](tools.zh-CN.md)调用 `studio_report(project=工程名,capture=false)`，可以复用当前采样。

## 3. 换另一种客户端交叉检查

沿用第 2 节安装的依赖。[JavaScript 示例](../examples/clients/read-only.mjs)独立使用官方 MCP SDK。它从 48 行一页开始，比较结构化数据与 JSON 文本，特意请求 301 行，再在同一连接复读首页。预期结果包括 `rejected301=true`、`rereadMatched=true`、`checks=29`。

```powershell
# 沿用第 2 节已核对的 $homeMcp
node .\examples\clients\read-only.mjs $homeMcp DSH_BeaconN
```

- 先检查工具的错误标记，再解析内容。部分客户端把工具错误转成异常。Python SDK 新版本的结果字段可能是 `is_error` 与 `structured_content`。本次 [OpenAI Agents SDK](https://openai.github.io/openai-agents-python/mcp/) 联调在协议探测时出现过 `server/discover` 的兼容日志，随后正常列出并调用工具。若连接未建立，需要实际检查服务版本和启动日志。
- 一页最多 300 行。跟随 `next_start`，各页 `sha256` 必须一致。文本统一成 LF，摘要来自磁盘原始字节。
- 如宿主调用超时，先读已保存的工程状态，再决定是否重试。避免并行编译同一工作区。该示例仅覆盖 STM32F407 QEMU，不能证明特定开发板、接线或竞赛验收通过。
