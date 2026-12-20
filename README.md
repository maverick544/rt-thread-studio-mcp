# RT-Thread Studio MCP

让支持 MCP 的智能体在 Windows 上检查芯片环境、准备官方工具和支持包、创建 RT-Thread 标准版工程、修改 C 代码、调用 Studio 编译并核验固件。仓库提供 **43 个工具**、可独立安装的 **Agent Skill**、图文手册和可复现的 QEMU 示例。

Local stdio MCP server and agent skill for RT-Thread Studio. Prepare pinned SDK packages, generate and build selected STM32F1/F4 projects or run the F407 QEMU lab. Hardware actions require explicit selection and confirmation. This independent project is not affiliated with RT-Thread or ST.

**[下载 GitHub ZIP](https://github.com/maverick544/rt-thread-studio-mcp/archive/refs/heads/main.zip)**　·　[图文手册](docs/guide.zh-CN.md)　·　[PDF](docs/guide.zh-CN.pdf)　·　[离线 HTML](docs/guide.zh-CN.html)　·　[换机、排障与首板验收表](docs/field-guide.zh-CN.md)　·　[接口索引](docs/tools.zh-CN.md)　·　[实测与限制](docs/verification.zh-CN.md)

## 从下载到第一次对话

1. 在 Windows x64 上正式安装 RT-Thread Studio，保留 CDT、JRE、Make 等基础组件。当前以 2.3.1 实测。初次安装本服务需要联网，无需预装 Git、Python、uv 或 Node.js。
2. **完整解压**仓库，在根目录双击 [install.cmd](install.cmd)。关闭要配置的智能体，勾选自己的客户端。用本地英文短路径存放服务和工程，选择包含 `studio.exe` 的 IDE 目录。先预览，再点安装。
3. 重开客户端，在新对话发送下面的口令。只在确认本机路径正确后信任所选服务。

> 用 rtthread_studio 检查连接，调用 studio_status、studio_projects。告诉我 ARM 编译器、QEMU 哪些已就绪，列出已有工程。只读，不开窗口。

安装器支持 Codex、Claude Code、Cursor、VS Code Copilot、VS Code Local 和 DeepSeek Harness 桌面配置。其他本地 stdio 客户端可选通用导出。只改所选项。保留固定服务和工具目录，安装后可以移走下载 ZIP 和解压目录。再次双击服务目录的 `install.cmd` 可检查、添加客户端或撤销最近一次接入。

[安装、升级和撤销](docs/install.zh-CN.md) · [跨客户端实测](docs/clients.zh-CN.md) · [Skill 入口](skills/rt-thread-studio/SKILL.md)

## 常用任务

下表中的句子可直接发给已接入的智能体。把示例的芯片和工程名换成自己的。

| 想做什么 | 可以这样说 |
| --- | --- |
| 判断这台电脑能不能编译 | 为 STM32F407ZGT6 执行 studio_preflight 深度体检，列出编译、汇编和链接三步的结果。不创建工程。 |
| 在慢网络下载支持包 | 用 studio_sdk_job 预览 STM32F103ZET6 的缓存计划，说明来源、大小和存放位置。先不要下载。 |
| 改代码前留一份快照 | 用 studio_snapshot 预览 Board_Lab 的源码快照。告诉我哪些文件能恢复、哪些不包含在内。 |
| 查编译错误 | 用 studio_diagnostics 核对 Board_Lab 最近一次尝试和上次成功，给出首个错误位置和最小修复方案。 |
| 做赛前检查 | 给 Board_Lab 导出 studio_resources 仪表盘，核对标准版、内存、引脚和构建证据。把需要实测的项目单列。 |

![实板模板工程 Board_Lab 编译后导出的资源仪表盘](docs/images/13-resource-board.png)

图中为本地构建数据。没有连接实板。详见[图文手册第 22～28 节](docs/guide.zh-CN.md#22-深入检查编译环境)和[全部工具索引](docs/tools.zh-CN.md)。

## 让智能体配置芯片环境

下面的示例都可直接粘贴。按实际板名、晶振、原理图和所需权限替换参数。

| 你的目标 | 对智能体说 |
|---|---|
| 只查缺什么 | 用 studio_environment 预览 STM32F407ZGT6 和 STM32F407-ATK-EXPLORER 的支持包。列出会下载的版本、空间、目标目录和阻断原因，不执行。 |
| 还不确定板子叫什么 | 先用 studio_environment 只传芯片 STM32F103C8T6，把 board_options 里的候选板名、时钟、ADC 和 PWM 引脚列给我，等我核对接线。先不安装，也不建项。 |
| 准备离线包 | 同一目标用 action=cache 预览，确认后只下载官方 ZIP 到本机缓存。告诉我每个文件的存放位置和 SHA-256。 |
| 自动建项和编译 | 我的自制板是 STM32F103C8T6，板名 custom-f103c8。用内部时钟，不接外设。用 studio_bringup 预览后新建 FirstBoard，按需准备工具，编译并导出标准版依据。保留原项目，不连接硬件。 |
| 仿真和波形 | 用 STM32F407ZG 的 qemu 目标准备环境，新建 PulseDemo，调用 studio_verify 编译、检查消息队列与 PF9，给我波形报告，不开窗口。 |
| 观察面板操作 | 确认活动面板属于 PulseDemo，调用 studio_panel 的 capture，给我这次会话中的指令时间、灯态与波形。 |

### 支持范围

| 能力 | 已实现的范围 |
|---|---|
| 检索与装包 | [官方索引](https://github.com/RT-Thread-Studio/sdk-index)固定快照。13 个 STM32 / GD32 芯片包、1,166 条去重标识、5 个板级包和 GCC、QEMU、ST-LINK 工具，共 21 个经校验的归档。未列入自动清单的组合作为线索返回。 |
| 实板生成与编译 | STM32F407ZG、STM32F103C8、STM32F103ZE 及相应 T6 订货号。内置独立的 RT-Thread 5.2.1 标准版精简工程。可配置时钟、USART1、LED GPIO、ADC1 和 TIM3 PWM。默认不启用外部引脚。 |
| 虚拟板 | STM32F407 探索者教学工程，支持消息队列、PF9、FinSH、GDB、实时面板、独立采样及同会话记录。 |
| 硬件调试 | 已登记的 F407ZG 实板 Debug 工程具有受限的 ST-LINK 下载入口。指定 Windows COM 口可采集串口摘要及有限的 FinSH 查询。尚未用实体板完成下载和运行验收。 |
| 证据 | 对当前 ELF 核验参考源码、内核标志、链接符号和存储分区，按需导出 HTML 与 JSON。可附已有仿真结果或操作者指定的串口摘要。 |

**注意**　`studio_environment` 默认预览官方支持包，`studio_bringup` 默认用自带的板级实现，只在缺少编译器时补工具。需要官方 CSP / BSP 时显式选择 `with_sdk=true`。二者提交时均须复用该操作最外层的计划摘要。SDK 解压到所选 Studio 的版本目录，安装器的客户端撤销与 SDK 撤销分开。支持包能匹配的型号多于能一键创建的工程，实际接线须另核。

**实物操作**　默认预览不连接设备。探测和编程要分步授权，核实芯片、探针号、目标 UID、固件与受影响扇区。写入会覆盖已有程序和数据，随后复位。不要在需要保留启动引导程序的设备上使用直启模板。程序设计、编译或仿真均不会自动烧录。详见[实板操作与边界](skills/rt-thread-studio/references/hardware.md)。

![PF9 低电平点亮，三个脉冲长短长。图中标出一次完整的 K 和各边沿的采样区间。](docs/images/05-pf9-scope.svg)

## 不安装也能离线验证示例

在仓库根目录运行。只需 Python 3.9 或更新版本，无需 Studio、实体硬件或网络连接。

```sh
python -I -B examples/morse-beacon/demo.py --min-cycles 2
```

预期得到 `mode: offline`、239 个采样点、16 次翻转、2 个完整周期。数据来自一次独立的 QEMU 仿真。脚本用记录的固件摘要和原始 CSV 核验波形。若要实际编译，请继续下面的步骤。

## 手动安装并仿真

测试环境使用 RT-Thread Studio 2.3.1、Windows x64、CPython 3.13 和 uv。Studio 须单独安装，包括 CDT、JRE 和 Make。仿真需要 ARM GCC 5.4.1 和 RealThread QEMU 4.2.0.4，可通过 `studio_environment` 按需补齐。相对路径见 [tools.json](MCP/tools.json)。仓库不分发 IDE、编译器或 QEMU。建议用较短的本地英文工作路径，避免旧工具链的路径限制。

在 PowerShell 中执行下列命令。已有仓库副本时，从副本根目录直接执行第二段。

```powershell
git clone https://github.com/maverick544/rt-thread-studio-mcp.git
Set-Location .\rt-thread-studio-mcp
```

将 `$ide` 改为同时包含 `studio.exe` 和 `eclipsec.exe` 的实际安装目录。先执行只读检查。通过后再生成本地配置。

```powershell
uv venv --python 3.13 .\MCP\.venv
$py = '.\MCP\.venv\Scripts\python.exe'
uv pip install --python $py -r .\requirements.txt
uv pip check --python $py
$ide = 'D:\RT-ThreadStudio\IDE'
& $py -I -B .\MCP\configure.py --ide $ide --check-only
if ($LASTEXITCODE -ne 0) { throw 'Check the Studio installation' }
& $py -I -B .\MCP\configure.py --ide $ide
```

配置仅绑定这一份仓库。运行下面的检查应看到 `ok=True` 和 `count=43`。更换 PowerShell 窗口后需重新定义变量。

```powershell
$py = '.\MCP\.venv\Scripts\python.exe'
$env:RTTHREAD_MCP_HOME = (Resolve-Path .\MCP).Path
$cli = '.\skills\rt-thread-studio\scripts\studio_mcp.py'
$info = & $py -I -B $cli discover studio_create_project studio_verify | ConvertFrom-Json
$info | Select-Object ok,count,missing,errors
$info.results.studio_projects
```

先确认 `$info.results.studio_status.ready.qemu` 为真。缺少工具时见[按需装包](docs/install.zh-CN.md#按需准备芯片环境)。先预览，确认目标路径后再加入 `--apply`。脚本调用 MCP 创建独立工程、预览和写入 C 驱动、复读摘要、全量构建、验证队列与 LED、采样并生成报告。它不打开桌面窗口，不会覆盖同名工程。运行需要几分钟。

```powershell
& $py -I -B .\examples\morse-beacon\demo.py --create RTT_Beacon
& $py -I -B .\examples\morse-beacon\demo.py --create RTT_Beacon --apply
```

结果中的 `path` 是工程位置，`report` 是本机可交互的 HTML，`trace` 和 `csv` 是同一批采样。打开报告后可拖动滑块查看真实采样值。重建会使旧固件证据失效。若中断，请先查 `studio_projects` 和 `studio_results`，保留已创建的内容。

## 接入智能体

[跨客户端实测与复现](docs/clients.zh-CN.md)包含 DeepSeek Harness 官方连接器、JavaScript SDK、Codex、Claude Code 和 VS Code 的接入范围。DeepSeek 示例在本地独立运行，可从零创建第二个摩尔斯信标 N，不会改动桌面端的配置。

**原生 MCP 客户端**使用本地 stdio。以仓库位于 `D:\src\rt-thread-studio-mcp` 为例。替换下列三个绝对路径，按宿主格式注册服务名 `rtthread_studio`。

```json
{
  "command": "D:\\src\\rt-thread-studio-mcp\\MCP\\.venv\\Scripts\\python.exe",
  "args": ["-I", "-B", "D:\\src\\rt-thread-studio-mcp\\MCP\\server.py"],
  "cwd": "D:\\src\\rt-thread-studio-mcp\\MCP"
}
```

**支持 Agent Skills 的客户端**可以把整个 [rt-thread-studio](skills/rt-thread-studio/) 目录复制到自己的技能目录。没有原生 MCP 的智能体可按 [调用指南](skills/rt-thread-studio/references/bridge.md) 使用 Python 连接同一个服务。单独复制 Skill 不会安装 Studio 或服务器。调用器应指定本次安装的 `--home` 或 `RTTHREAD_MCP_HOME`，尤其是在同一台机器有多份副本时。

可交给智能体的第一条任务如下。

> 用 rt-thread-studio 技能列出当前工程。确认 RTT_Beacon 的路径，读取 PF9 驱动，说明摩尔斯 K 的时序，并检查现有构建与测试是否仍然有效。保持只读，不重编译，不打开窗口。

## 适用范围

- 此工程独立于 RT-Thread 官方。随附 RT-Thread 5.2.1 标准版内核、FinSH 和精简虚拟板适配。只有已登记的仿真工程支持完整的 QEMU 验收流程。跨电脑复制目录不会迁移登记状态。
- 编译会执行工程自带的构建指令。仅导入和构建可信工程，先保存编辑器内容。默认使用独立后台工作区，桌面工作区另行导入。
- PF9 的虚拟输出锁存位不能证明真实引脚电压、接线或实体时钟。请勿将仿真固件烧入实板。配置检查和模板标识也不能证明任何竞赛资格。
- 运行日志、本机路径、源码历史和工作区仅留在本机。分享报告前请自行检查内容。离线测试可运行 `python -I -B -m unittest discover -s tests -v`。

## 许可证

[Apache License 2.0](LICENSE)。上游来源、保留的许可与适配内容见 [NOTICE](NOTICE)。
