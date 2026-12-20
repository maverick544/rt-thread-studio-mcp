# RT-Thread Studio MCP 中文使用手册

## 1. 下载并接入你的智能体

想让智能体在本机检查环境、创建工程或编译代码，需要两样东西。`rtthread_studio` 是实际执行操作的 MCP 服务，`rt-thread-studio` 是教智能体如何使用这些工具的 Skill。安装向导会一起准备它们。

![下载完整仓库，全部解压，双击 install.cmd，选择客户端，安装并重启后验证。](images/install-overview.svg)

### 第一次安装

1. 准备 Windows x64 和正式安装的 RT-Thread Studio。本文以 2.3.1 为例。首次安装需要联网准备 Python 环境，通常无需另装 Git 或 Python。使用能在本机启动标准输入输出进程（stdio）的客户端。只有网页对话窗口时，网页无法直接调用电脑上的服务。
2. 从[仓库首页](https://github.com/maverick544/rt-thread-studio-mcp)选择 **Code → Download ZIP**，或[直接下载完整 ZIP](https://github.com/maverick544/rt-thread-studio-mcp/archive/refs/heads/main.zip)。选择“全部解压”。保存工作，退出本次要配置的客户端，双击解压目录中的 `install.cmd`。
3. 勾选使用的客户端。选择含 `studio.exe` 和 `eclipsec.exe` 的 IDE 目录。另选本机可写的独立英文**服务目录**，例如 `D:\RTThreadStudioMCP`。首次安装请选择空目录，避开网盘、IDE 目录和解压目录。
4. 点“预览”核对配置和技能位置，再点“安装”。自检成功后重启客户端，进入新会话。如果弹出信任提示，先核对服务目录中的 Python 和 `MCP\server.py`。后续保留服务目录，检查或撤销请用其中的 `install.cmd`。

### 从哪一节开始

先用第 2 节确认连接。手里有板子，看第 3～9 节。已有工程看第 10 节。先试仿真，看第 11～17 节。需要体检、恢复和赛前检查，看第 22～28 节。

## 2. 用第一句话确认连接

> 用 rtthread_studio 读取 studio_status 和 studio_projects。列出 Studio 版本、工具状态、工程总目录和现有工程名称。只查状态，不改文件，不启动 IDE，也不连接板子。

检查智能体是否真的调用了这两个工具。返回中的 `studio_version` 是 Studio 版本，`tools` 显示构建工具的状态，`projects_root` 是服务读写工程的目录。新安装时 `projects` 可为空。`ready.studio` 表示基础环境就绪，`ready.arm_build` 核对编译工具文件与路径，`ready.qemu` 还会核对仿真器。实际体检见第 22 节。

### 选对客户端入口

| 你正在使用的客户端 | 向导中的选择 |
| --- | --- |
| Codex 或 Claude Code | 选择同名选项。Claude Code 与 Claude 桌面应用使用不同的入口。 |
| Cursor 或 VS Code | Cursor 选同名选项。VS Code 根据实际配置选 Copilot 或 Local。 |
| DeepSeek Harness | 适用于带官方 MCP 客户端插件的 Harness 桌面配置。先核对版本和所选配置。 |
| 其他本地客户端 | 选择“通用导出”。从服务目录 `Agent` 复制服务条目和整个技能目录，保留原有配置。 |

[安装说明](install.zh-CN.md)列出各客户端的配置位置。[客户端示例](clients.zh-CN.md)介绍手动接入。若工具列表为空，先查客户端的服务开关、启动命令和本机授权，再看第 19 节。

### 用 PowerShell 检查同一份服务

不需要记住每个工具名。想自己检查返回值时，在**服务目录**打开 PowerShell，执行下面的准备步骤。下文命令沿用这个窗口。换窗口后重新执行本段。

```powershell
$py = '.\MCP\.venv\Scripts\python.exe'
$cli = '.\skills\rt-thread-studio\scripts\studio_mcp.py'
$env:RTTHREAD_MCP_HOME = (Resolve-Path .\MCP).Path
$OutputEncoding = [Text.UTF8Encoding]::new($false)
$tools = 'studio_environment','studio_bringup','studio_verify'
$info = & $py -I -B $cli discover @tools | ConvertFrom-Json
$info | Select-Object ok,count,missing,errors
$info.results.studio_projects
```

`discover` 只运行环境和工程查询，其他工具仅读参数说明。预期 `ok=true`，`missing`、`errors` 为空。想查看一个工具的具体字段，用 `& $py -I -B $cli describe studio_bringup`。普通 `call` 命令先查外层 `ok`，再读 `result`。

## 3. 从芯片丝印找到支持包

> 只知道芯片是 STM32F407ZGT6。调用 studio_environment，只传 chip=STM32F407ZGT6。按 board_options 列出板型、时钟、引脚、存储容量和下载支持。再用 studio_sdk 查本机支持包。不猜接线，不安装，不连接设备。

![完整芯片型号对应芯片包候选，板名和版本对应板级包，QEMU 机型仅能说明仿真能力。](images/06-chip-selection.svg)

### 先查本机

```powershell
foreach ($q in 'STM32F407ZGT6','F407') {
    $row = @{query=$q} | ConvertTo-Json -Compress |
        & $py -I -B $cli call studio_sdk --json-file - | ConvertFrom-Json
    if (-not $row.ok) { throw $row.error }
    $row.result.chip_index
    $row.result.installed
    $row.result.qemu
}
```

- **完整型号。** `chip_index.names` 按关键字搜索。`prefix_candidates` 仅供核对。若 STM32F103C8T6 只搜到 STM32F103C8，仍要查封装和引脚。
- **本机与官方。** `installed` 列出本机目录。查询为空时再查 [Studio 官方 SDK 索引](https://github.com/RT-Thread-Studio/sdk-index)。`studio_packages` 用于查看工程软件包依赖，例如网络库，不能代替板级包检查。
- **兼容范围。** `qemu.machines` 只说明仿真机型。实板要核对原理图、板卡版本及内核来源。

`board_options` 列出模板允许的 `boards`、`clock_settings`、`uart_tx_rx`、`adc_pins` 和 `pwm_pins`。容量看 `flash_bytes` 和 `sram_bytes`。`stlink_download` 仅说明下载支持。`default_settings` 默认不启用外接引脚。核实板名后再传 `board` 检查 `board_profile`。

## 4. 让 MCP 补齐开发环境

> 以 STM32F407ZG 为目标，先用 studio_environment 预览硬件构建环境。分别列出已装、缺少、需下载的文件和目标目录。不要连探针，不要安装。找不到精确支持包时告诉我还需确认什么。

### 先决定需要的组件

| 用途 | 怎样选 |
| --- | --- |
| 编译内置实板工程 | `target="hardware"`、`with_sdk=false`。需要 Make 与 Arm GCC。内置模板自带所需的内核、启动代码与板级适配。 |
| 准备开发板支持包 | `with_sdk=true` 时按芯片及已确认的板型查询。需要下载工具时另选 `with_probe=true`。 |
| 运行虚拟板 | `target="qemu"`、`with_sdk=false`。检查构建工具和 QEMU。无需接入实物。 |

### 预览并复核计划

以下示例只预览。把 `chip`、`board` 换成你的目标。板名用工具识别的完整标识。

```powershell
$envReq = @{chip='STM32F407ZG'; board='STM32F407-ATK-EXPLORER'
    target='hardware'; with_sdk=$true; with_probe=$false
    action='install'; offline=$false; apply=$false}
$plan = $envReq | ConvertTo-Json -Depth 8 |
    & $py -I -B $cli call studio_environment --json-file - |
    ConvertFrom-Json
$plan.result | ConvertTo-Json -Depth 10
```

`ok=true` 表示查询成功，另看 `can_apply`、`blocked` 和 `changes`。核对 `packages` 中的来源、版本、摘要和安装目录。若提示占用，保存工程并退出 Studio，再预览。确认安装才执行下一段。

```powershell
if (-not $plan.ok -or -not $plan.result.can_apply) { throw 'Check plan' }
$envReq.expected_sha256 = $plan.result.plan_sha256
$envReq.apply = $true
$envReq | ConvertTo-Json -Depth 8 |
    & $py -I -B $cli --timeout 900 call studio_environment --json-file -
```

安装后检查 `ready=true` 并复查 `studio_status`、`studio_sdk`。更换目标后重新预览。缓存和回退见第 19 节。

## 5. 按原理图分配时钟和引脚

本例使用 `STM32F407ZG` 或 `STM32F407ZGT6`。自制板选 `custom-f407zg`，对应的探索者板选 `STM32F407-ATK-EXPLORER`。F103C8、F103ZE 的板名和参数见第 21 节。板名不决定接线，请先核对板卡版本、晶振、调试口和外设。

![F407ZG 的演示引脚分配。PA9 和 PA10 为串口，PF9 为 LED，PA0 为 ADC，PA6 为 PWM。请按实际原理图核对。](images/07-board-pins.svg)

### 先用最小配置

F407 初次编译可用空对象 `settings={}`，保留内部 16 MHz 时钟，关闭可选外设。下例展示怎样组合参数。实际配置仅启用接线已确认的部分。频率使用 Hz，布尔量和整数不加引号。

```json
{
  "clock_hz": 84000000, "hse_hz": 8000000,
  "uart_tx": "PA9", "uart_rx": "PA10", "baud": 115200,
  "led_pin": "PF9", "led_active_low": true, "blink_ms": 500,
  "adc_pin": "PA0", "pwm_pin": "PA6", "pwm_hz": 1000, "pwm_duty": 25
}
```

- `hse_hz` 对应板上的外部时钟。晶振未确认时先保留默认时钟。串口的 TX、RX 需成对核对，波特率须与接收端一致。
- LED 要核对有效电平。ADC 要核对模拟信号及参考电压。PWM 要先确认外接负载和上电行为，未核实前保持关闭。
- 预览时检查每个引脚只分配给了预期信号。引脚冲突、未支持的复用组合或时钟不符时，查[芯片数据手册](https://www.st.com/resource/en/datasheet/stm32f407zg.pdf)和板卡原理图重新选择。

## 6. 一次完成实板建项和编译

> 用 studio_bringup 预览新工程 Board_Lab，芯片 STM32F407ZGT6，自制板 custom-f407zg。先按默认时钟编译一个不启用可选外设的标准版工程。先给我看缺少的工具、要写入的目录和引脚表，等我确认再创建。全程不连接、不烧录。

### 在第 2 节的 PowerShell 窗口中预览

```powershell
$boardReq = @{name='Board_Lab'; chip='STM32F407ZGT6'
    board='custom-f407zg'; settings=@{}; with_sdk=$false
    with_probe=$false; offline=$false; apply=$false}
$preview = $boardReq | ConvertTo-Json -Depth 8 |
    & $py -I -B $cli call studio_bringup --json-file - |
    ConvertFrom-Json
$preview.result | ConvertTo-Json -Depth 10
```

检查顶层 `can_apply`、`blocked` 和 `workspace_busy`，再看工程路径与 `board_plan.pins`。若板级计划为空，先核对板型。默认日志只写入 RAM。要启用串口，核对接线后用第 5 节的串口参数重新预览。

### 确认后应用一次

下一段使用最外层 `plan_sha256`，准备环境、新建工程并构建，不连接设备。等待 `stage="complete"` 和 `ok=true`，查看 `build.summary` 与 `evidence`。

```powershell
if (-not $preview.ok -or -not $preview.result.can_apply) {
    throw 'Check preview'
}
$boardReq.expected_sha256 = $preview.result.plan_sha256
$boardReq.apply = $true
$boardRun = $boardReq | ConvertTo-Json -Depth 8 |
    & $py -I -B $cli --timeout 900 call studio_bringup --json-file - |
    ConvertFrom-Json
$boardRun | ConvertTo-Json -Depth 12
```

也可拆开执行。`studio_create_board` 使用 `name`、`chip`、`board` 和 `settings` 仅建项目。先预览，确认后用**该工具本次返回的** `plan_sha256` 填入 `expected_sha256`，再加 `apply=true`。随后调用 `studio_build`，传 `project="Board_Lab"`、`configuration="Debug"`、`rebuild=false`。

超时或失败时用 `studio_sdk_job(name="Board_Lab")` 查建项阶段，并核对工程列表和构建日志。新工程已经存在时保留原件，按第 18 节排错，不再提交创建请求。

## 7. 核对固件、内存和标准版依据

> 请检查 Board_Lab 的 Debug 构建。给我内核版本、标准版依据、实际参与链接的文件、Flash 与静态 RAM 用量和对应的 ELF 摘要。没有真实运行记录的地方请标成未验证。先预览证据，不生成文件。

![工程设置、构建产物和运行记录回答不同问题。同一份固件需要把来源、版本和摘要对应起来。](images/09-firmware-evidence.svg)

### 查看构建后的三组结果

```powershell
$boardProject = 'Board_Lab'
foreach ($t in 'studio_inspect_project','studio_firmware','studio_evidence') {
    $e = & $py -I -B $cli call $t --project $boardProject | ConvertFrom-Json
    if (-not $e.ok) { $e | Format-List; break }
    $e.result | ConvertTo-Json -Depth 10
}
```

1. **内核和配置。** 查看源码与配置的版本、宏和组件。`standard_candidate` 是静态线索。对要求使用 RT-Thread 标准版的项目，还要保留内核来源、配置与运行证据。不能单凭 IDE 名称、版本号或此字段判定参赛资格。
2. **内存和链接。** `flash_bytes` 为 text + data，`ram_bytes` 为 data + bss。查 `regions` 和映射说明，给线程栈、动态堆和保留区留出余量。用 `studio_audit` 看应用和板级源文件是否进入链接。
3. **输出证据。** 核对 `reference_consistent`、`link_audit.clean`、固件摘要和记录来源。设置 `export=true` 在 `MCP\exports\evidence` 保存 HTML 与 JSON。实板串口采集可带第 9 节的 `capture_id`。导出前确认项目名及设备信息是否适合分享。

## 8. 向实板写入前分三步核对

`studio_flash` 只支持本服务生成的 F407ZG 实板 Debug 工程、ST-LINK／SWD 和核验过的 STM32CubeProgrammer CLI 2.11.0。F103、QEMU 与外部 ELF 不可使用。

![下载分为预览、探测和写入三个步骤。探测前确认实物，写入前再次核对目标 UID、计划与固件。](images/08-program-steps.svg)

### ① 离线核对

> 对 Board_Lab 只做 studio_flash 的 preview。请从我提供的信息核对芯片、板型和探针序列号。列出 ELF 摘要和目标范围。不要连接设备或写入。

传入 `project`、`chip`、`board`、`probe_serial` 和 `action="preview"`。探针序列号是 24 位十六进制值，不能用 COM 号替代。核对 `ready`、`plan_sha256` 和 `elf_sha256`。先备份旧固件和数据，断开负载。

### ② 仅在获准后探测

确认可以连接设备，再保持原参数，改为 `action="probe"`、`confirm=true`，把预览的计划摘要放入 `expected_sha256`。核对 ST-LINK 序列号、芯片系列、容量和返回的 `target_uid`。系列 ID 无法识别完整订货号，仍须核对芯片丝印。

### ③ 明确同意覆盖后再写入

**写入从 0x08000000 开始，涉及整扇区，会覆盖原有引导和数据。** 先核对 `erase_sectors` 与 `erase_through`。同一计划和目标在探测后 5 分钟内仅允许一次写入尝试。改用 `action="program"`，保留 `confirm=true` 和计划摘要，`expected_uid` 填刚刚读取的目标 UID。检查 `programmed`、`verified` 和 `reset_reported`。失败或超时不自动重试。

本流程未经实板验证。使用前请核对 [ST 下载工具手册](https://www.st.com/resource/en/user_manual/dm00403500-stm32cubeprogrammer-software-description-stmicroelectronics.pdf)。

## 9. 从串口确认板上运行情况

实板用 `studio_serial`。虚拟板的 FinSH 命令请用第 18 节的 `studio_console`。即使使用同一块开发板，下载接口与串口也要分别确认。

![SWD 通过 ST-LINK 接入目标板。UART 通过对应的串口适配器读取日志。二者可能集成在同一块板上。](images/10-serial-link.svg)

### 先预览，再采集

1. 用 `studio_sdk` 查看 `serial_ports`，在设备管理器核实实际端口。确认固件已启用串口，关闭占用该端口的串口助手。下面只演示预览，请把 `COM5` 和波特率换成现场值。

```json
{"port":"COM5","baud":115200,"duration_ms":10000,"confirm":false}
```

2. 获准打开端口后，保留参数并设 `confirm=true`。默认只收不发，使用 8N1。打开串口可能改变 DTR/RTS 状态，请先确认不会意外影响板子。看 `summary` 和 `capture_id`。没有输出时先查端口、波特率、串口引脚及固件是否定期发数据。
3. 需要查询线程时，确认现场没有人正在输入命令，再显式授权 `commands=["version","list thread"]`。本次采集看到 `msh >` 提示符后才会发送。未发送时先查 FinSH 是否启用以及 `summary.commands_sent`。

### 读懂返回值

参考工程打开串口后会定期输出 `board tick` 及收发计数。多次观察计数是否推进，并检查 `gaps`、`errors`、`fault_detected` 和线程栈占用。收到输出不能证明任务都按时完成。

单次采集 250～30000 毫秒，至多 64 KiB。默认仅保存摘要。`include_text=true` 会把部分原文交给调用客户端，可能含私有数据。把 `capture_id` 附在第 7 节的证据里时，同时核对本次下载记录和设备标识。仅凭日志中的版本号无法断定它对应哪份固件。

## 10. 接手已有工程

> 请只读检查 SensorHub。列出实际目录、构建配置、两个工作区的绑定、RT-Thread 版本、已有的串口与引脚分配。先报告缺失文件和冲突，不执行工程脚本。

![服务的桌面工作区和后台工作区共用同一个 Projects 工程目录。图中目录以仿真示例为例。](images/02-workspaces.svg)

### 先找到服务实际看到的文件

`studio_projects` 读取 `projects_root` 下的直接子目录。对于已有 Studio 工程，先保留原件，再把可信、完整的工程副本放到该目录中。工程目录名与 `.project` 中的名称要一致，`.cproject` 中应包含有效配置。请勿用目录链接代替项目副本。

| `workspace_binding` 状态 | 怎样处理 |
| --- | --- |
| `matched` | 该工作区已指向当前项目目录。 |
| `absent` | 尚未登记。后台构建会尝试导入。要在桌面显示时按第 16 节操作。 |
| `different_directory` 或 `unverified` | 先在 Studio 属性页核对实际位置，避免编辑另一个同名工程。 |

### 查看内容，决定是否导入

用 `studio_inspect_project` 核对配置名、头文件和链接脚本。用 `studio_pinout` 查看已保存的宏、串口与已有的 `.ioc` 分配。条件编译、引脚重映射和实际接线仍需单独核实。

纯 Keil MDK 目录可能不会列在 Studio 工程中。可直接将 `Projects` 下的目录名传给 `studio_mdk_check`，检查 `.uvprojx` 的目标、外部引用与构建命令。导入或同步前先备份，在 Studio 的 MDK 向导核对方向。只编译可信工程。

## 11. 离线读一段摩尔斯信号

手边没有开发板时，先试仓库里的波形样本。示例使用 STM32F407 虚拟板上的 PF9 指示灯，反复发出长、短、长三个信号，对应摩尔斯字母 K（`-.-`）。

![直接运行 demo.py 只复核仓库记录。加 --create 预览，加 --apply 才实际创建并运行。](images/01-demo-routes.svg)

### 只读复核

在解压后的仓库或服务目录打开 PowerShell。纯离线复核只需 Python 3.9 或更高版本的标准库。已通过向导安装的读者可直接使用服务目录的 Python。此步骤无需 Studio、MCP 服务或硬件。

```powershell
$sample = '.\examples\morse-beacon'
$demo = Join-Path $sample 'demo.py'
$py = '.\MCP\.venv\Scripts\python.exe'
if (-not (Test-Path -LiteralPath $py)) { $py = 'python' }
& $py -I -B $demo --min-cycles 2
```

### 怎样看结果

[示例脚本](../examples/morse-beacon/demo.py)先核对驱动摘要，再按[参考数据](../examples/morse-beacon/expected.json)检查节奏。预期 `ok=true`、`mode="offline"`、`project="RTT_MorseBeacon"`。下表数值来自仓库内同一份样本。

| `timing` 字段 | 样本值 | 含义 |
| --- | --- | --- |
| `samples`、`span_ticks` | 239、9204 | 采样点数、首尾内核节拍之差 |
| `edge_count`、`max_sample_gap` | 16、50 | 变化次数、相邻采样最大间距 |
| `complete_cycles`、`target_period_ticks` | 2、3200 | 完整 K 的个数、目标周期 |

想看原始波形直接到第 15 节。要在自己的电脑上重新编译和运行，请先完成第 1～2 节，再按下一节操作。

## 12. 编译并运行自己的仿真示例

> 用 rtthread_studio 创建名为 First_Beacon 的新 F407 仿真工程。让 PF9 指示灯重复发摩尔斯 K，每个时间单位 200 tick。保留消息队列、手动灯控和自动恢复。编译、仿真、采样并核对实际节奏，给我报告路径。同名就停，不连板，不开窗口。

也可用服务目录里的 `demo.py` 完整复现。下面用另一个名字 `RTT_Beacon`。工程名使用 2～40 个字符，以英文字母开头，后续可用英文字母、数字、下划线和连字符。避开 Windows 保留名和 `RTT_QueueDemo`。

### 第一步，预览目的地

```powershell
$py = '.\MCP\.venv\Scripts\python.exe'
$demo = '.\examples\morse-beacon\demo.py'
$P = 'RTT_Beacon'
& $py -I -B $demo --create $P
```

确认 `applied=false`、`qemu_ready=true`、工作区空闲且目标为 `Projects\RTT_Beacon`。重名请换名。缺少模拟器时，按第 4 节预览 `chip=STM32F407ZG`、`target=qemu`、`with_sdk=false`，板名留空。

### 第二步，确认后运行一次

这段命令会新建仿真工程、写入示例驱动、后台编译、运行 QEMU、采样和导出。请等到最后的 JSON 返回。程序会在控制台输出过程提示。

```powershell
$run = & $py -I -B $demo --create $P --apply | ConvertFrom-Json
if (-not $run.ok) { $run | Format-List; throw 'Check project before retry' }
$run | Select-Object mode,project,path,passed,total,elf_sha256
$run.build
$run.timing
$run | Select-Object report,trace,csv | Format-List
```

| 结果 | 怎样核验 |
| --- | --- |
| `mode="built"`、`path` | 新工程已保存。队列入口在 `applications/main.c`，灯驱动在 `applications/led_pf9.c`。 |
| `build`、`passed`、`total` | 检查错误、警告和通过数。`passed` 应等于 `total`。 |
| `timing.complete_cycles` | 默认至少 1 个完整 K。若目标是 2 个，在首次应用时加 `--min-cycles 2`。 |
| `report`、`trace`、`csv` | 保存本次 HTML、采样元数据和数据表。下次采样会刷新工程中的 `scope.json`。 |

若中途失败，已创建的工程会保留。先查 `studio_projects` 和 `studio_results`，再按第 14、18 节定位失败步骤。

## 13. 先看差异，再让智能体改代码

这一节演示第 12 节脚本里的人工操作。另建 `RTT_Manual` 练习，沿用第 2 节准备的变量。确认旧工程不受影响后，先预览新仿真工程。

```powershell
$P = 'RTT_Manual'
$req = @{name=$P; apply=$false}
$req | ConvertTo-Json |
    & $py -I -B $cli call studio_create_project --json-file -
```

确认 `simulation_only=true` 和 `path` 后，设置 `$req.apply = $true`，只重跑上面的管道。看到 `result.applied=true` 后再读模板文件。读之前先保存编辑器里的更改。

```powershell
$file = 'applications/led_pf9.c'
$old = & $py -I -B $cli read --project $P --path $file | ConvertFrom-Json
if (-not $old.ok) { throw $old.error }
```

![预览和保存都使用同一份磁盘旧摘要，保存后复读并核对新的摘要。](images/03-edit-review.svg)

下面把模板驱动替换为[摩尔斯驱动](../examples/morse-beacon/led_pf9.c)。`read` 会自动分页。服务给出的摘要按原始磁盘字节计算，包含实际换行和可能存在的 BOM。直接使用它。

```powershell
$new = Get-Content '.\examples\morse-beacon\led_pf9.c' -Raw -Encoding UTF8
$edit = @{project=$P; path=$file; expected_sha256=$old.result.sha256
    old_text=$old.result.text; new_text=$new; apply=$false}
$edit | ConvertTo-Json |
    & $py -I -B $cli call studio_edit_source --json-file -
```

检查 `diff` 和 `diff_truncated=false`。确认后执行 `$edit.apply = $true`，只重跑最后的管道。再用 `read` 复读，确认摘要与预览返回的 `sha256` 一致。文件已变化时必须重新读取和检查差异。恢复旧版本见第 19 节。

## 14. 验证同一份固件和同一批采样

第 12 节已自动完成此流程。只想复核时先查 `studio_results`，再读取已有文件。第 13 节手动修改了代码的读者，可按下图完成新的构建和验证。

![模板构建产物分别接受队列、LED 检查和引脚采样，报告需引用同一批采样。图中的数值来自仓库示例。](images/04-verify-evidence.svg)

1. **编译与测试。** 给 `studio_verify` 传 `project`、`rebuild=true`、`report=false`。检查 `ok=true`、`stage="complete"`、`build_audit.clean=true`、`same_binary=true` 和通过数。记下 `elf_sha256`。
2. **复核结果。** `studio_results` 应有 `current_build=true`、`all_passed=true` 和相同的固件摘要。队列和 LED 通用检查不能确认自定义节奏。
3. **采集波形。** `studio_trace` 传 `duration_ms=11980` 和 `interval_ms=50`。检查 `observations_passed=true`、`missed_flip_estimate=0`。保留完整结果和 `csv_sha256`。
4. **使用原采样导出。** `studio_report` 传 `capture=false`。确认 `fresh_trace=false`、`sha256` 中的 `scope.csv` 与采样摘要一致。省略 `capture` 会重新采一批。

也可用下列命令逐步操作。先核对 `$P` 是所选仿真工程，每步通过再继续。`studio.cmd` 的结果位于 `results` 下的对应工具名里。

```powershell
$cmd = '.\MCP\studio.cmd'
& $cmd check --project $P --rebuild
& $cmd results --project $P
& $cmd trace --project $P --duration-ms 11980 --interval-ms 50
& $cmd report --project $P --reuse-trace
```

## 15. 读波形，核对灯的长短顺序

[示例驱动](../examples/morse-beacon/led_pf9.c)每 200 tick 前进一个时间单位。PF9 低电平亮，高电平灭。K 按划、间隔、点、间隔、划、词间隔依次占 3、1、1、1、3、7 个单位。总计 3200 tick。模板每秒 1000 tick，目标周期为虚拟板上的 3.2 秒。计算时看 `tick`，`host_ms` 是主机时间。

![示例 CSV 的 239 个采样点覆盖两个完整 K。琥珀色带是相邻采样点限定的翻转区间。](images/05-pf9-scope.svg)

[原始 CSV](../examples/morse-beacon/scope.csv)里，第一个完整 K 从 3373～3417 tick 之间开始，下一个从 6598～6637 开始。周期可落在 3181～3264 tick，包含目标值 3200。实际边沿只能定位在相邻采样之间。

```powershell
$sample = '.\examples\morse-beacon'
$ref = Get-Content "$sample\expected.json" -Raw | ConvertFrom-Json
$check = '.\skills\rt-thread-studio\scripts\verify_trace.py'
$ev = @('--trace', "$sample\trace.json", '--csv', "$sample\scope.csv",
        '--project', $ref.project, '--elf-sha256', $ref.elf_sha256)
$opts = @('--slack-ticks', '0', '--min-cycles', '2')
& $py -I -B $check @ev @opts --pattern '600,200,200,200,600,1400'
& $py -I -B $check @ev @opts --pattern '200,200,600,200,200,1400'
```

沿用第 11 节的 `$py`。第一条验证应返回 `ok=true`、`complete_cycles=2`。第二条故意改错节奏，应因 `No alignment fits` 失败，退出码为 1。路径错误或摘要不符不能算反例成立。

验证自己的工程时，换用第 12 节的 `$run.trace`、`$run.csv`、`$run.project` 和 `$run.elf_sha256`。按实际要求设置最少完整周期数。不同批次的采样不可首尾拼接。

## 16. 打开工程、实时面板和波形

> 打开 RTT_Beacon 的实时面板。我点亮再恢复自动后，记录同一会话的波形和操作事件。核对工程名、固件摘要和会话标识。保留其他工程的窗口。

### 在 Studio 中查看代码

先执行 `$P = 'RTT_Beacon'`，或换成自己的项目名。桌面绑定为 `absent` 时，保存更改并关闭对应工作区，再执行第一行导入。已导入时只执行第二行。

```powershell
& .\MCP\studio.cmd import --project $P --desktop
& .\MCP\studio.cmd open --project $P
```

`active_project_verified=false` 表示仍需在工程树核对当前选择。打开 `applications/led_pf9.c` 看驱动。后台和桌面共用编译目录，请串行构建。

### 查看当前灯态

```powershell
& .\MCP\studio.cmd panel --project $P --action status
```

面板空闲时将 `status` 换成 `open`。隔几秒查两次状态，核对 `session_id`、固件摘要和 `tick` 增长。预期 `running=true`、`latest_image=true`、`stale_sample=false`。

| 操作 | 作用及复核方式 |
| --- | --- |
| `on`、`off`、`auto` | 对应点亮、熄灭和恢复自动模式。读顶层 `led` 和 `odr` 判断当前灯态。`command` 是上一条命令的回执。 |
| `capture` | 保留当前会话最近 240 点以内的波形及按钮事件。核对 `session_id`、`elf_sha256`，查看 `html`，保存 `csv` 与 `trace_json`。 |
| `close` | 停止该虚拟板。改码重编后需关闭旧面板再打开以加载新固件。 |
| 查看历史波形 | 在第 12 节成功后执行 `Start-Process -FilePath $run.report`，用滑块逐点查看同批数据。 |

第 17 节提供一份包含手动灯控和自动恢复的真实示例。

### 独立采样窗口

沿用第 15 节的 `$ev` 检查独立采样数据。装有 Tk 的读者可去掉 `--check-only` 打开窗口，用鼠标或左右方向键读数。面板操作不会改变历史曲线。

```powershell
& $py -I -B .\skills\rt-thread-studio\scripts\show_scope.py @ev --check-only
```

## 17. 看同一次运行中的操作和波形

> 记录 RTT_Beacon 当前面板会话。先查 session_id，再依次执行点亮、熄灭和自动，分别核对回执。最后对同一个面板调用 capture，把会话标识、事件表、波形和文件路径给我。不要另起采样实例。

### 从打开的面板导出

先按第 16 节打开面板，记下固件摘要和会话。每步等回执再继续。可以在窗口点击按钮，也可以用 `studio_panel` 的 `on`、`off`、`auto`。操作完成后尽快保存，较早的样本会被新样本替换。

```powershell
& .\MCP\studio.cmd panel --project $P --action capture
```

检查 `session_id` 和 `elf_sha256`，用本次返回的 `html` 查看曲线。点击记录中的命令可定位相关采样。需离线复查时同时保留 `csv`、`csv_sha256` 与 `trace_json`。

![同一 QEMU 面板会话的真实记录，共 62 个点。琥珀色区域为可能漏采的区间。](images/11-panel-session.svg)

本图取自一次独立的 QEMU 测试，共 62 个采样点。第 1、3 条来自 MCP，第 2 条由测试程序送入图形界面命令队列。横轴为主机毫秒，事件下方为虚拟板内核节拍。点亮和熄灭都切换为手动控制。恢复自动后，灯要等定时器下一次更新才可能变化。

**何时需要重新采样。** 按钮标记落在命令应答后的首次观测点，阴影内可能漏掉边沿。要核对某次操作，保留这份记录。要判断闪灯周期，另用第 14～15 节的独立采样和正反例检查。不同会话的时间轴不可拼接。

## 18. 从编译错误查到异常地址

> 只检查 RTT_Manual 上一次 Debug 构建。从 studio_diagnostics 找到第一条有效错误，再查出错文件是否真的进入工程。先给出文件、行号和最小修改，不要直接重试编译。

### 先确认失败在哪一层

| 现象 | 用哪个工具，检查什么 |
| --- | --- |
| 编辑器显示红线 | `studio_diagnostics` 区分桌面和后台日志。`ok=true` 只表示查询成功，另看 `build_ok`、`current_artifact` 和错误行。 |
| 加了源文件却没效果 | `studio_audit` 查对象文件、依赖和链接映射。`studio_startup` 查初始化与 FinSH 命令登记，链接记录不能证明实际执行。 |
| 接口或宏不匹配 | `studio_reference` 查目标工程的 API 声明，`studio_find_source` 搜实际使用点。核对当前版本和编译宏。 |
| 运行中出现延迟 | 登记的仿真示例用 `studio_console` 看线程、定时器、可用堆和队列计数。实板看第 9 节。 |

### 用虚拟板断点复核地址

这段例子需要已通过构建检查的 QEMU 工程。沿用第 2 节的 `$py`、`$cli`，并指定正确的 `$P`。它会启动新的 GDB 和 QEMU，停在 `blink_tick`，然后映射当时的 PC。不会暂停运行中的面板。

```powershell
$snap = & $py -I -B $cli call studio_debug_snapshot --project $P |
    ConvertFrom-Json
if (-not $snap.ok) { throw $snap.error }
$pc = $snap.result.hit.registers.pc
@{addresses=@($pc); elf_sha256=$snap.result.elf_sha256} |
    ConvertTo-Json | & $py -I -B $cli call studio_addr2line --project $P --json-file -
```

看到 `rows[].status="source"` 时再读 `location.path` 和 `line`。只有符号或无调试信息时保留原始地址。实板发生异常时，先保存现场 PC、LR、固件和对应摘要，再用同一 ELF 查询。LR 可能是异常返回标志，不可据此直接认定故障原因。

`studio_console` 的 `stack_warnings` 使用最大栈占用率 80% 作为提示线。请在代表性负载下持续观察，单次线程快照无法覆盖全部峰值。

## 19. 离线使用、升级与撤销

### 准备离线环境

先在联网时完成一次服务安装。安装向导的首次依赖下载、芯片包缓存和 GitHub 离线样本是三件不同的事。只缓存一个芯片包不能让全新电脑离线安装所有依赖。

`studio_environment` 的 `action="cache"` 可按第 4 节同样的预览和应用方式准备指定支持包。按 `cached_file` 和 `sha256` 核对 `MCP\state\sdk-cache` 中的原始 ZIP。离线时设置 `offline=true`、`action="install"`，重新预览并复核。缺包或校验不通过时，恢复可靠来源的文件再重试。

### 先分清要撤销什么

| 目的 | 操作和边界 |
| --- | --- |
| 恢复一份源码 | `studio_history` 传 `project` 和 `path`，从 `versions` 中选择 `verified=true` 且 `current=false` 的版本。`studio_restore_source` 的 `revision` 使用该版本摘要，`expected_sha256` 使用当前文件摘要。先预览，再确认 `apply=true`，复读和重建。 |
| 撤回安装的支持包 | 退出 Studio。按原请求保留 `chip`、`board`、`target`、`with_sdk` 与 `with_probe`，改用 `action="rollback"` 重新预览。只移出上次新增且内容未变的包，核对其他工程是否共用再应用。 |
| 撤销客户端接入 | 在服务目录运行 `install.cmd`，选“撤销上次接入”。只还原最近一次实际变动的客户端配置和技能，保留服务、工程和工作区。配置已另行更改时先手动核对。 |
| 恢复硬件原程序 | 上述操作都不能恢复板上的旧固件。使用事先保存、与板型匹配的备份和专门的恢复流程。 |

### 升级前后各核对一次

先备份 `Projects`、需要保留的 `MCP\state` 与结果文件。保存工作，退出相关客户端。从新版完整 ZIP 解压目录启动 `install.cmd`，选原服务目录及所需客户端。不要覆盖自行修改的技能或配置。升级后重新启动客户端，在新对话复做第 2 节。

若安装仍只列出旧版工具，请检查客户端启动命令是否指向新服务目录。遇到超时先确认实际状态。查工程是否创建、构建日志是否更新、包目录是否存在。下载固件超时时另行检查设备状态，不重复提交写入。确认具体失败步骤后再恢复。

## 20. 手动配置服务和通用客户端

双击安装成功后可跳过这一节。手动路线适用于维护源码副本，下面的命令在**完整仓库根目录**运行。使用已安装的 Studio、`uv` 和独立的 Python 环境。把 `$ide` 改成本机的绝对路径。

```powershell
uv venv --python 3.13 .\MCP\.venv
uv pip install --python .\MCP\.venv\Scripts\python.exe -r .\requirements.txt
$py = '.\MCP\.venv\Scripts\python.exe'
$ide = 'D:\RT-ThreadStudio\IDE'
& $py -I -B .\MCP\configure.py --ide $ide --check-only
```

预检成功后再继续。首次预检出现 `configured=false` 很正常。下一步会把 IDE 位置写入 `MCP/studio.local.json`，并创建此副本的工程和状态目录。

```powershell
& $py -I -B .\MCP\configure.py --ide $ide
$env:RTTHREAD_MCP_HOME = (Resolve-Path .\MCP).Path
$cli = '.\skills\rt-thread-studio\scripts\studio_mcp.py'
& $py -I -B $cli list
& $py -I -B $cli describe studio_environment
```

### 注册本机 stdio 服务

下例仅展示 `rtthread_studio` 的服务条目，外层结构以你的客户端为准。把三个路径一起改成实际位置，保留其他服务条目。选过“通用导出”的读者也可以直接使用服务目录 `Agent\mcp.json` 中的条目。

```json
{
  "command": "D:\\src\\rt-thread-studio-mcp\\MCP\\.venv\\Scripts\\python.exe",
  "args": ["-I", "-B", "D:\\src\\rt-thread-studio-mcp\\MCP\\server.py"],
  "cwd": "D:\\src\\rt-thread-studio-mcp\\MCP"
}
```

复制完整的 [Skill 目录](../skills/rt-thread-studio/SKILL.md)，保留 `references` 与 `scripts`。没有原生 MCP 时，可在服务所在 Windows 主机上用 `studio_mcp.py` 调用。让执行脚本的进程读到 `RTTHREAD_MCP_HOME`，或把 `--home` 和 MCP 绝对路径放在子命令前。

原生 MCP 直接读取工具返回对象。`studio_mcp.py call` 的业务结果在 `result`，`studio.cmd` 的业务结果在 `results` 下的工具名里。命令超时不意味着撤销。遇到异常先查实际状态。

## 21. F103 与 F407 参数速查

### 先选成对的芯片和板型

`studio_bringup` 与 `studio_create_board` 使用下表中的 `chip` 和 `board`。板名只标识目标，不会自动启用引脚。确认板卡版本与电路后，再选择 `settings`。

| `chip` 可用标识 | `board` 自制板或成品板 |
| --- | --- |
| `STM32F407ZG`、`STM32F407ZGT6` | `custom-f407zg` 或 `STM32F407-ATK-EXPLORER` |
| `STM32F103C8`、`STM32F103C8T6` | `custom-f103c8` 或 `STM32F103-UNKNOWN-BLUEPILL` |
| `STM32F103ZE`、`STM32F103ZET6` | `custom-f103ze` 或 `STM32F103-ATK-WARSHIPV3` |

### 哪些参数可以复用

| 模块 | F407ZG | F103C8、F103ZE |
| --- | --- | --- |
| `clock_hz` 和 `hse_hz` | 默认 16 MHz 内部时钟。84 MHz 可选内部时钟或 8、25 MHz 外部晶振。 | 默认 8 MHz 内部时钟。64 MHz 用内部时钟，72 MHz 用 8 MHz 外部晶振。 |
| `adc_pin` | ADC1 可选 PA0～PA7、PB0～PB1、PC0～PC5。 | C8 选 PA0～PA7 或 PB0～PB1。ZE 还能选 PC0～PC5。 |
| `pwm_pin` | TIM3 通道 1 选 PA6 或 PC6。 | C8 选 PA6，ZE 可选 PA6 或 PC6。 |

- **时钟。** 按 Hz 写整数。内置时钟用 `hse_hz=0`，外部 8 MHz 晶振用 `hse_hz=8000000`。旁路输入需另行适配。
- **串口。** `uart_tx`、`uart_rx` 选 PA9/PA10 或 PB6/PB7。`baud` 支持 9600、19200、38400、57600、115200。默认 115200，8N1。
- **LED。** 指定 `led_pin` 必须传 `led_active_low`。`blink_ms` 是半周期，默认 500，范围 20～60000。F103 的 PC13 只支持低有效，先确认限流、负载和备份域用途。
- **PWM。** `pwm_hz` 选 1～20000 Hz 中计数器可精确实现的频率。`pwm_duty` 为 0～100 的整数百分比，高电平有效。

> 为 STM32F103C8T6 自制板预览 Tiny_Lab，选 custom-f103c8。计划让 ADC 和 1 kHz、25% 占空比的 PWM 共用 PA6。请指出冲突，等我核对原理图后再改。

F103 目前支持建项和构建，不使用第 8 节的下载流程。串口观察仍需已在板上运行且启用串口的固件。更多参数见[逐工具索引](tools.zh-CN.md)。

换电脑、安排离线演示或准备首次上板时，请看[换机、排障与首板验收附录](field-guide.zh-CN.md)。其中有可复制的硬件资料单、引脚冲突示例和现场验收表。

## 22. 深入检查编译环境

第一次接触新电脑，或者遇到“版本能查到却编译失败”，可以先让智能体用一个临时 C 程序试跑工具链。用真实的芯片订货号替换示例。

> 用 studio_preflight 检查 STM32F407ZGT6，板名 custom-f407zg。做深度体检，把编译、汇编、链接三步分开报告。不要新建我的工程，不要安装支持包，也不接设备。

![F407 自检三阶段均通过，临时样例生成 68,276 字节 ELF。](images/09-toolchain-check.svg)

### 直接调用 MCP

```json
{
  "chip": "STM32F407ZGT6", "board": "custom-f407zg",
  "target": "hardware", "deep": true
}
```

不带 `deep` 时只读文件和路径。`verified=true` 表示最小程序三步通过，`ready` 还取决于所选环境是否齐全。图中 ELF 文件大小包含调试等内容，项目的 Flash 占用另查第 26 节。

| 看到的提示 | 下一步 |
| --- | --- |
| `candidates` | 例如输入 F103C8T6，先确认建议的完整型号，再以 STM32F103C8T6 重试。 |
| `toolchain.missing` 或 `mismatched` | 查缺少的程序、头文件或目标库。通过已绑定的 SDK 管理器修复，再做体检。 |
| `path_diagnostics` | 旧 GCC 查找子程序时会展开相对路径。先检查实际工具路径，优先选择简短的英文安装目录。 |
| `stage` 指向某一步 | 展开 `steps`，记录首个失败阶段和建议。通过后再构建自己的工程。 |

已支持的 F407ZG 实板可加 `with_probe=true` 核验本地程序及依赖。程序与库全部匹配时，旧目录内的已验证 2.11.0 也可以复用。此操作没有连接 ST-LINK。

## 23. 后台下载与断线恢复

大包可在后台下载。**请保持发起任务的客户端连接。** 部分 Windows 客户端关闭会话时会一并结束下载。新对话可查原任务。下例使用 F103ZE 的 WARSHIPV3 板级包。

> 用 studio_sdk_job 预览 STM32F103ZET6 和 STM32F103-ATK-WARSHIPV3 的后台缓存任务。先列出下载源、文件大小和缓存目录，只做预览。

```json
{
  "action": "start", "chip": "STM32F103ZET6",
  "board": "STM32F103-ATK-WARSHIPV3", "with_sdk": true
}
```

![实测时 GCC 和芯片包均已缓存，只需下载 12,624,289 字节的板级包。](images/10-cache-state.svg)

图中已有 GCC 和芯片包。无阻断且 `changes` 为空时，直接预览离线安装。需要下载时，确认后在原参数中加 `apply=true`，用本次 `plan_sha256` 填入 `expected_sha256`。任务启动后保存 `job_id`。

| 需要做什么 | 对智能体说 |
| --- | --- |
| 查进度 | 用 status 查询 job_id，列出芯片、当前包、已收字节和已核验包。retrying 表示短暂中断后自动重试，每包最多尝试 3 次。 |
| 取消 | 先用 cancel 和 job_id 预览，确认后用取消预览的新摘要提交。等任务结束，保留完整缓存。 |
| 断网后继续 | 核对 active。任务已停止就重新预览 start，按新摘要确认。支持分段时续传，返回整包时从头下载。 |
| 查建项进度 | 只传 name，例如 Board_Lab。若 project_exists 为真，复核已有工程，避免重复创建。 |

`successful=true` 表示本次任务完成。缓存完成后，使用相同目标重新预览 `studio_environment`，带上 `offline=true` 和 `action="install"`。安装需另行确认。后台缓存不安装 SDK、不建项、不烧录。

## 24. 改动多个文件前留快照

先在 Studio 保存工程。以下示例修改了一个仿真工程的两个应用文件。`Recovery_Lab` 是示例名，请换成自己的工程。

> 给 Recovery_Lab 预览多文件快照，列出范围和排除项。保存后告诉我 snapshot_id。这个步骤只保存快照，先别改代码。

![恢复前的真实对比。led_pf9.c 和 main.c 都有修改，确认后另存当前版本并恢复所选文件。](images/11-project-snapshot.svg)

### 从创建到恢复

1. `studio_snapshot` 传 `project` 和 `action="create"`。先看 `scope` 和文件清单。确认后原参数加 `apply=true` 和本次计划摘要 `expected_sha256`。
2. 用 `list` 找到快照，传 `diff` 和完整的 `snapshot_id`。`before` 是当前磁盘，`after` 是恢复目标。带 `-` 的日志行会被移除。`more=true` 时按 `offset` 翻页。
3. 用 `action="restore"` 和同一快照 ID 重新预览。分页只影响显示，恢复覆盖全部差异。确认后按恢复计划摘要提交。文件又被编辑时重新预览。
4. 有实际改动时保存 `before_snapshot_id`。想撤销就用它重新对比、预览和确认。刚补回的文件不会自动删除。登记不符时暂停实板操作。

恢复后复查差异，刷新编辑器并重建。核对构建输入 `input_sha256`、静态用量和本次 ELF 记录。编译时间可能写入固件，两次构建的 ELF 摘要允许不同。

### 哪些内容能找回来

范围以 `scope` 为准，主要是允许编辑的应用、板级源文件及非自动生成的配置。单文件上限 192 KiB，合计最多 512 个文件、8 MiB。新加的文件会保留，缺失文件要求父目录仍在。IDE 元数据、固件和登记记录不随快照恢复。整目录迁移另做完整备份。

## 25. 看懂失败记录和修复建议

先看 `last_attempt.status` 判断编译是否启动。下例在测试副本中故意引用缺失的头文件，验证定位和恢复流程。

> 对 Recovery_Lab 调用 studio_diagnostics。给出最近一次尝试、上次成功、当前产物是否有效、首个错误的文件和行号。先说怎么修，暂时不动源码。

![测试副本中 main.c 第 5 行缺少头文件，MCP 返回 missing_header 与排查建议。](images/12-build-diagnostics.svg)

| 关键结果 | 如何处理 |
| --- | --- |
| `blocked` | 若为 `workspace_busy`，等待后台工作区空闲。启动前受阻会保留上次成功记录，使用前仍看 `current_artifact`。 |
| `failed` | 已启动的构建失败时，旧 ELF 即使仍在也不可用于本轮验收。先看 `advice` 给出的首个原因。 |
| `last_success` | 查成功时间、工具版本和日志。信息缺失时不要把未知的警告数写成零。 |
| `recommended_action` | 这是排查建议。确认根因后按授权修改，重新执行构建并查看当前结果。 |

### 本次恢复实验

工具识别出 `applications/main.c` 第 5 行引用了不存在的测试头文件。快照恢复了两个文件，字节逐一核对一致。此时仍需重建。用 `studio_verify` 重新编译后，队列 13 项和 LED 16 项通过。这一结果只覆盖已登记的虚拟板测试。

## 26. 读取芯片资源仪表盘

> 为 Board_Lab 调用 studio_resources，导出离线仪表盘。在结果里指出 Flash、静态 RAM、LED、ADC、PWM、UART 分别用了什么资源，哪些还要核对实物。

![Board_Lab 的 F407ZG 资源仪表盘。Flash 使用 32,056 字节，静态 RAM 使用 7,120 字节。](images/13-resource-board.png)

传 `project="Board_Lab"`、`export=true`，打开 `export.html` 或读取 `export.json`。图中另用了第 5 节的外设配置。第 6 节的空设置不会分配这些引脚。复现时核对接线并换新工程名。

**先查 `build.current`。** 若为假，只能参考静态信息。当前固件通过核对后才汇总存储占用。图中主链接分区的 Flash 占用为 3.06%，静态 RAM 为 5.43%。运行时堆和线程栈仍要另测。

**再查引脚。** PA0 接 ADC1 通道 0，PA6 分配给 TIM3 通道 1。用 `studio_pinout` 对照 `conflicts`、`oscillators`、`reserved` 和现有 .ioc。F103 的独立晶振端子不按通用 GPIO 计数。静态配置不能证明接线和输出波形正确。

## 27. 读串口趋势和异常计数

> 先预览目标串口。获准采集后，用 capture_id 导出 studio_resources 健康趋势，对比丢包峰值与末值，检查计时回绕、重复帧和线程栈。没有观察到的字段保留未知。

![合成串口示例，未接实板。消息计数在第 10 帧回退，丢包计数从 3 归零。](images/14-serial-observation.png)

**上图使用合成数据。** 16 帧中，第 10 帧计时和收发计数同时回退，出现一次疑似复位。丢包峰值 3、末值 0，仍应追查。线程栈峰值 93% 需要在实际负载下复测，不能据此断定已经溢出。

按第 9 节确认串口和授权。`studio_serial` 单次采集 250～30000 ms。`ok` 只说明此次通信是否完成。健康摘要见 `summary.health`，趋势最多保留 32 个数值点。普通计时回绕、重复帧与疑似复位分开记录。

只有确认是预期终端并获准发送时，才用 `list thread` 等命令补充指标。旧摘要可能没有趋势。捕获记录没有自动绑定设备或固件。

## 28. 赛前逐项核对标准版证据

> 对 Board_Lab 读取 studio_evidence，按 competition.checks 列出有依据、需复核、待补充和不适用的项目。保留每项的理由，导出报告，单列实物验收计划。

![F407ZG 模板工程的 10 项比赛检查，工具链、链接和标准版有依据，实板项待补充。](images/15-project-evidence.png)

本例条款要求单片机搭载 **RT-Thread 标准版**，推荐使用 Studio。图中工程有标准版配置、参考文件、链接和构建记录。内置来源核对仅覆盖随版 5.2.1 子集。其他版本请另附对应来源。

本次没有接入实板。应再记录实际芯片与接线、烧录的固件摘要、测量方法、实测结果和异常处置。可用[首板验收表](field-guide.zh-CN.md#首板验收表)记录。最终资格由主办方按具体赛事规则认定。
