# MCP 工具与接口

[图文手册](guide.zh-CN.md) · [一键安装](install.zh-CN.md) · [跨客户端接入](clients.zh-CN.md) · [接口源码](../MCP/server.py)

本版有 **43 个工具**。重点看你正在运行的服务返回的参数说明和实际结果。有些客户端会给工具名加服务前缀。

## 从哪里开始

| 目标 | 推荐顺序 | 做到哪一步就停 |
| --- | --- | --- |
| 检查电脑能否开发目标芯片 | `studio_status` → `studio_preflight` → `studio_environment` 预览 | 列出要补的包和不确定项。仅查环境不需要安装。 |
| 新建可编译的实板工程 | `studio_bringup` 预览 → 确认后应用 → `studio_evidence` | 得到经过核对的构建产物。未访问物理设备。 |
| 只生成源码 | `studio_create_board` 预览 → 确认后创建 | 新工程目录生成后即停止。需要编译时再用 `studio_build`。 |
| 写入已核实的 F407ZG | `studio_flash` 的 `preview` → 获准后 `probe` → 单独获准后 `program` | 每一步单独核对目标。固件运行仍要实际观察。 |
| 看实板日志 | `studio_serial` 预览 → 获准后采集 → `studio_evidence` | 只保留所需摘要。记录与当前固件的关系需另核对。 |
| 从空白仿真示例开始 | `studio_create_project` → 修改源文件 → `studio_verify` → `studio_trace` → `studio_report` | 核对同一固件和预期波形。已有结果用 `studio_results` 复读。 |
| 看点击后的波形 | `studio_panel` 的 `status` → `open` → 面板操作 → `capture` | 检查会话标识和记录覆盖范围。需要更细的周期检查时改用独立采样。 |

### 在 PowerShell 查本机参数

向导安装后，请在**服务目录**执行。手动接入者在已配置的仓库根目录执行。`--home` 应指向含 `server.py` 和 `.venv` 的 MCP 文件夹。下面用当前窗口的环境变量指定它。

```powershell
$py = '.\MCP\.venv\Scripts\python.exe'
$cli = '.\skills\rt-thread-studio\scripts\studio_mcp.py'
$env:RTTHREAD_MCP_HOME = (Resolve-Path .\MCP).Path
$OutputEncoding = [Text.UTF8Encoding]::new($false)
& $py -I -B $cli list
& $py -I -B $cli describe studio_bringup
& $py -I -B $cli discover studio_environment studio_create_board studio_evidence
```

`discover` 只查询环境和工程清单，其他工具仅读取参数定义。原生客户端读返回对象，Python 调用器先检查 `ok` 再读 `result`，`studio.cmd` 在 `results` 中以工具名分组。`ok=true` 仅说明当前请求成功。例如获取安装计划成功后，仍要看该计划的 `can_apply`。

- 需要 `project` 时显式传工程名。新建用 `name`，不要把项目名写成绝对路径。只想打开普通工作区时，`studio_open` 允许显式传 `{"project":""}`。
- 结构化参数可以保存为 UTF-8 JSON 文件，再传 `--json-file` 加文件路径。`--json-file -` 从标准输入读取。布尔值使用 `true` 或 `false`。PowerShell 的嵌套设置建议用 `ConvertTo-Json -Depth 8`。
- 长时间调用可将 `--timeout 900` 放在子命令前，单位为秒。超时后先查实际状态。已经保存的文件、启动的构建或已写入的设备不会随客户端超时自动恢复。

## 芯片环境和实板

| 工具 | 用法与判断结果 |
| --- | --- |
| `studio_preflight` | 必传 `chip`，可选 `board`、`target` 和 `with_probe`。默认静态查看工具链、路径、芯片能力与本地依赖。`deep=true` 在临时目录编译、汇编、链接。看 `verified`、`ready`、`steps`、`blocked`。 |
| `studio_sdk_job` | `action="start"` 加芯片和组件参数预览后台下载。保持发起连接，部分客户端关闭时会终止下载。`status` 查最新 SDK 任务，按 `job_id` 指定一项，或单独用 `name` 查实板建项阶段。`cancel` 加任务 ID 预览取消。启动与取消均须本次计划摘要和明确应用。 |
| `studio_resources` | 传 `project`、可选 `configuration` 与 `capture_id`。查看 Flash、静态 RAM、引脚与外设、串口健康、比赛清单。`build.current=false` 时仅看静态信息。`export=true` 导出离线 HTML、JSON。 |
| `studio_environment` | 传 `chip` 和可选的 `board`，按 `target` 检查实板或仿真依赖。`action` 可为 `install`、`cache`、`rollback`。预览仅查本机。先省略 `board` 读取 `board_options` 中的内置板名、时钟组合、引脚、存储上限与下载能力，结合原理图选用。核对 `changes`、`blocked`、`can_apply`、`packages` 与安装后的 `ready`。 |
| `studio_create_board` | 传 `name`、`chip`、`board` 和可选的 `settings`。预览时核对 `path`、`clock`、`pins`、`memory`、`warnings`。只创建独立实板工程，不会编译或连接实物。 |
| `studio_bringup` | 与上述建板参数相同，额外支持 `with_sdk`、`with_probe` 和 `offline`。准备环境，创建工程，编译 Debug 并核对证据。检查 `stage="complete"`、`build.summary` 与 `evidence`。已建项目改用 `studio_build` 续跑。 |
| `studio_evidence` | 传 `project`、实际构建配置和可选的 `capture_id`。核对 `target`、`elf_sha256`、`build_summary`、`build_versions`、`reference_kernel`、`reference_consistent`、`link_audit`、`memory`、`warnings`。`export=true` 生成本机 HTML 和 JSON，路径见 `export.html`、`export.json`。不认证赛事资格。 |
| `studio_flash` | 仅受支持的 F407ZG 实板 Debug 工程。先离线 `preview`。探测、写入分别需明确授权及 `confirm=true`，再校验计划、探针与板上标识。写入覆盖整扇区并复位。完整条件见下文。 |
| `studio_serial` | 必传 `port` 和整数 `baud`。默认仅预览。获准后 `confirm=true` 打开指定 Windows 串口，默认不发命令。检查 `opened`、`summary`、`capture_id` 和 `summary.commands_sent`。 |

### 超时、失败和导出

- 大包使用 `studio_sdk_job` 先缓存。下载完成看 `successful` 和 `verified`。`request` 对照芯片与板型。后台传输短暂中断时，`retrying` 表示等待重试，`attempt` 和 `max_attempts` 显示当前包的尝试次数和上限。服务器支持有效范围时续传，返回整包则从头校验。任务结束后仍缺包时，用同一目标重新预览 `start`，取新摘要。缓存与安装分开确认。失败或意外中断时先查 `last_stage`，对照实际目录复查。若 `rollback_completed=false` 请保留暂存目录并核对安装记录。
- 建项调用意外结束后，用 `studio_sdk_job(name="Board_Lab")` 核对 `stage`、`active`、`pending_review` 和 `project_exists`。已经创建则先检查工程。工作区忙时先等它空闲，查看最新尝试与当前可用固件。
- `studio_serial` 的 `summary.health` 包括窗口丢包峰值和末值、疑似复位、重复、计时回绕及线程栈观察。`studio_resources` 与 `studio_evidence` 的 `competition.checks` 是逐项证据，手册第 27～28 节解释范围。

### 计划与变更

环境准备、建板和一体化建项都以 `apply=false` 开始。应用时保留同一工具和原输入，增加 `apply=true` 及 `expected_sha256`。这个值取该工具此次预览的 `plan_sha256`。`studio_bringup` 要用**最外层**摘要。修改参数、换工具、改接线或环境变化时重新预览。源码编辑另用磁盘文件摘要。

`studio_environment` 使用随版[固定目录](../MCP/sdk-catalog.json)。`target="hardware"` 默认 `with_sdk=true`，按芯片选择芯片包，只有精确匹配的板名才加对应板级包。`studio_bringup` 默认 `with_sdk=false`，内置工程的板级代码和内核独立提供。`with_probe=true` 只为支持的 F407ZG 组合准备下载工具。`target="qemu"` 使用模板虚拟板，需 GCC 和 QEMU。Studio 自带 Make 缺失时需先修复 IDE。

**为什么装了 BSP 还要查内核版本？** 以探索者板为例，`studio_environment` 的 `notes` 会提示官方 BSP 0.1.3 说明中列出内核 4.1.0。内置实板工程独立使用 RT-Thread 5.2.1。核对正在构建的工程请用 `studio_inspect_project` 与 `studio_evidence`，别把支持包说明中的版本写成实际固件版本。

| 查看哪个字段 | 如何处理 |
| --- | --- |
| `chip_id`、`exact_id`、`candidates` | 区分已识别标识、已核对的订货号映射和前缀候选。把不确定的完整型号交给板卡资料核对。 |
| `board_candidates`、`index_board_names`、`board_profile` | 分清本版可安装板级包、官方索引的其他名称和有内置实板模板的组合。三者范围不同。 |
| `changes`、`packages` | 查看要写入的组件、版本、`source`、`destination`、`sha256`、`cached_file`。`download_bytes` 和 `install_bytes` 帮助估算所需空间。 |
| `can_apply`、`blocked`、`notes` | 若被阻止先解决列出的原因。部分组件存在但文件不符时，不覆盖现有目录。确认安装需退出 Studio 和后台构建。 |
| `offline`、`action` | `action="cache"` 只准备 ZIP。离线安装时保留原包名和摘要，改 `offline=true` 后重新预览。`action="rollback"` 要匹配最近一次安装的芯片、板名、目标和组件，只移出未改动的新装项。 |

本版清单可匹配 STM32F0、F1、F2、F4、F7、G0、G4、H7、L0、L1、L4 以及 GD32F527、GD32H7xx 系列中的已收录芯片标识。自动准备板级包涵盖 F103 的 Blue Pill、Warship V3 和 F407 的 Explorer、RT-Spark、Discovery。其他标识查 [Studio 官方 SDK 索引](https://github.com/RT-Thread-Studio/sdk-index)，再用 Studio SDK 管理器核对。安装支持包不能替代接线或内核版本核查。

### 实板设置示例

下面是 `studio_bringup` 的只读请求。可复制给支持原生工具的智能体，或使用 `--json-file`。F407ZG 的 84 MHz 例子假设板上有 8 MHz 外部晶振，串口引脚符合原理图。条件不明确时先用 `settings={}`。

```json
{
  "name": "Board_Preview",
  "chip": "STM32F407ZGT6",
  "board": "custom-f407zg",
  "settings": {
    "clock_hz": 84000000,
    "hse_hz": 8000000,
    "uart_tx": "PA9",
    "uart_rx": "PA10",
    "baud": 115200
  },
  "with_sdk": false,
  "with_probe": false,
  "apply": false
}
```

板名和 `settings` 的取值详见[手册第 5、6、21 节](guide.zh-CN.md)。`studio_create_board` 只接收建项字段，去掉上例的 `with_sdk` 和 `with_probe` 后才可使用。板级时钟或引脚配置改变时请另建工程对照，保留原件。

### 怎样读最近一次构建的证据

| `studio_evidence` 字段 | 解释 |
| --- | --- |
| `build_summary.errors`、`build_summary.warnings` | 已核实固件对应的最近一次成功构建的错误和警告计数。若本次构建失败，改查 `studio_diagnostics` 的日志。旧记录未保存的值按未知处理。 |
| `build_summary.reused_elf` | 为真时，增量构建沿用了已有 ELF。即使计数为零，也无法推断此前全量构建没有警告。需要重新统计时，先确认工程支持全量重建。 |
| `build_versions`、`build_log_sha256` | `studio`、`gcc`、`make` 是构建时记录的版本。日志摘要用于和留存日志核对。`toolchain_sha256`、`input_sha256` 和 `elf_sha256` 分别标识工具、输入与产物。 |
| `profile`、`warnings` | 核对实板配置、时钟和引脚。顶层 `warnings` 汇总核查提示，包括板级的串口、ADC、PWM 注意事项。它与编译器警告计数含义不同。 |

如需把构建证据与实物记录对照，可复制[首板验收表](field-guide.zh-CN.md#首板验收表)。保留原始 ELF 与对应日志。`physical_run_verified=false` 表示工具尚未验证实物运行。

### 下载和串口的边界

1. `studio_flash` 要求 `project`、`chip`、`board` 与已登记的 F407ZG 实板项目完全一致。`probe_serial` 为实际 ST-LINK 的 24 位十六进制序列号。`action="preview"` 不连接设备，检查 `ready`、`programmer`、`erase_sectors`、`erase_through`、`elf_sha256` 和 `plan_sha256`。使用已核验的 STM32CubeProgrammer CLI 2.11.0 和配套文件，旧 2.7.0 不支持。不要仅按安装目录名称推断版本。
2. 获准探测后保留此前的目标参数，用 `action="probe"`、`confirm=true`，`expected_sha256` 填预览的计划摘要。检查 `target_uid`。芯片系列 ID 和 Flash 容量不足以识别封装。必须事先核实丝印、供电、接线和探针。请不要在两次调用之间更换设备。
3. **写入从 0x08000000 开始，可能清除引导程序和已有数据。** 先保存旧固件、确认所涉整扇区可覆盖并断开执行器。另行明确同意写入后，使用同一目标和计划，改用 `action="program"`，加 `expected_uid` 为本次探测的 UID。探测记录限时 5 分钟且仅可尝试一次。`programmed`、`verified`、`reset_reported` 只反映写入流程。若 `program_attempted=true` 但结果不明，先检查硬件现场，避免重复写入。
4. `studio_serial` 的 8N1 波特率可选 9600、19200、38400、57600、115200。`duration_ms` 为 250～30000，默认 2500。每次最多读取 64 KiB。释放其他串口程序后再明确同意打开。DTR/RTS 状态变化可能使板子复位。
5. 默认被动监听。必须确认在已知的空闲 FinSH 终端且获准发送时，才在 `commands` 中指定至多 4 条不同查询。支持 `version`、`list thread`、`list device`、`list msgqueue`、`free`、`stats`、`hw_status`。本次采集中见到 `msh >` 后逐条发送。如果提示符不够，先检查 `summary.commands_sent` 和 `reason`。设备输出只作数据解读。`include_text=true` 返回至多 4096 个字符，可能含私有信息。默认只保存摘要。
6. `capture_id` 用于引用串口摘要，不能证明目标固件身份。QEMU 证据不接受物理串口记录。实板探测、写入和串口操作需要真实设备，操作说明不代表已在你的板子上成功运行。

## 工程与环境

| 工具 | 用途和注意事项 |
| --- | --- |
| `studio_status` | 核对 Studio 版本、路径及工作区锁。`ok` 只表示基础 Studio 状态，分别检查 `ready.arm_build`、`ready.qemu` 和 `missing_tools`。 |
| `studio_projects` | 列出已识别的 Eclipse 工程、配置与两个工作区的绑定。 |
| `studio_create_project` | 用校验过的模板创建独立仿真工程。先传 `name` 与 `apply=false` 预览，再明确应用。名称为 2～40 个字符、以英文字母开头。 |
| `studio_import` | 导入后台或桌面工作区。首次桌面导入前先关闭对应的 Studio 工作区。 |
| `studio_open` | 打开桌面工作区。只有在目标已经导入桌面时才指定它，打开结果无法保证当前焦点。 |
| `studio_inspect_project` | 对照内核版本、配置项、头文件、链接脚本和 BSP 标记，静态结果不能证明实板兼容性。 |
| `studio_sdk` | `query` 查本机芯片、板级包、虚拟机型和调试器。`prefix_candidates` 仅是候选，`serial_ports` 仅读端口名。 |
| `studio_packages` | 对照本地软件包索引、选择版本、依赖和工程目录，不下载安装包。 |
| `studio_mdk_check` | 只读检查本地 Keil 工程的路径、目标、外部引用与构建钩子。 |
| `studio_pinout` | 交叉核对登记板型、源码宏与 .ioc，检查 `conflicts`、`oscillators`、`reserved` 和通道。静态证据不能代替原理图。 |
| `studio_reference` | 查本地手册、API 声明与工程实现。优先使用目标工程的实际声明。 |

## 源码与配置

| 工具 | 用途和注意事项 |
| --- | --- |
| `studio_sources` | 按应用、板级、内核、驱动、软件包目录列文件。 |
| `studio_find_source` | 查找字面文本或整词，返回文件、行列和上下文。 |
| `studio_read_source` | `start` 从 1 开始，`lines` 每页 1～300 行，至多 24,000 字符。用 `next_start` 继续。 |
| `studio_edit_source` | 用唯一的原文和文件原始摘要预览替换。先保存 IDE 缓冲区，检查差异后再应用。新建文件需在已有的可写源码目录内，`expected_sha256="new"` 且 `old_text=""`。 |
| `studio_configure` | 仅登记仿真工程。`LED_HALF_MS` 为 50～1000。`RT_MAIN_THREAD_STACK_SIZE` 为 1024～16384，`FINSH_THREAD_STACK_SIZE` 为 4096～16384，栈按 8 字节对齐。`RT_MAIN_THREAD_PRIORITY`、`FINSH_THREAD_PRIORITY` 为 1～29。`expected_sha256` 绑定预览的 `before`，改后重建。 |
| `studio_snapshot` | 传 `project`。默认 `list`。`create` 预览快照，`diff` 和 `restore` 需 `snapshot_id`。创建和恢复按当前预览确认，先检查 `scope`。分页 `offset` 从 0 开始，`limit` 为 1～100。恢复前备份可用 `before_snapshot_id` 查阅。 |
| `studio_history` | 查指定相对路径已有的本地历史副本，核对 `verified` 和 `current`。 |
| `studio_restore_source` | 绑定当前摘要和所选历史摘要，预览后恢复。文件恢复后重新构建。 |

`read` 是调用器提供的分页操作，使用同一条 stdio 连接反复调用 `studio_read_source`。它按每页的全文件摘要检查版本。`text` 返回 LF 换行，`sha256` 来自磁盘字节，可能含 BOM 和 CRLF。请勿把重编码后的文本摘要用于提交。

## 构建与诊断

| 工具 | 用途和注意事项 |
| --- | --- |
| `studio_build` | 后台导入并调用 CDT。仅构建信任的工程，配置名见工程清单。默认 `rebuild=false`。`rebuild=true` 会清理再构建，仅限已登记的 Debug 仿真工程或已登记且板级配置核验通过的 Debug 实板工程。 |
| `studio_diagnostics` | 查看 `last_attempt`、`last_success`、`advice`、`recommended_action`。检查 `current_artifact`，区分 MCP 和桌面日志。 |
| `studio_audit` | 检查应用与板级源文件是否编译、链接并保留有效段。 |
| `studio_firmware` | 分析 ELF、段和内存。默认只分析，`action="export"` 导出已核验的 BIN、HEX 及清单。`scope` 区分仿真专用与未上板核验。导出不执行下载。 |
| `studio_startup` | 检查初始化函数表和 FinSH 命令表，登记状态需配合运行记录判断。 |
| `studio_debug_snapshot` | 在独立 QEMU 中用 GDB 命中支持的断点，按需单步。 |
| `studio_addr2line` | 将 1～16 个十六进制地址映射到同一份 ELF。若 `status=source`，查看 `rows[].location.path` 与 `line`。 |

## 仿真与证据

| 工具 | 用途和注意事项 |
| --- | --- |
| `studio_test_queue` | 检查队列收发、顺序、版本与异常迹象。 |
| `studio_test_led` | 测试 PF9、手动控制保持和自动恢复，并读取虚拟寄存器。 |
| `studio_verify` | 组合构建、链接审计及两组测试。核对 `stage`、`same_binary` 和通过数。`report=true` 还会采样并生成报告。 |
| `studio_results` | 核对当前产物与历史结果。必须同时检查 `current_build` 和 `all_passed`。 |
| `studio_console` | 在独立虚拟板读取允许的 FinSH 命令，如 `list timer`、`stats`、`led status`。 |
| `studio_trace` | 从全新仿真实例采样并写入 CSV 与 JSON。时长 1,000～12,000 ms，间隔 30～400 ms，时长整除间隔的商不超过 240。新采样的 `monitor_read_retries` 统计整组重读次数，`checks.counter_matches_pin` 检查计数变化的奇偶与电平变化是否一致。 |
| `studio_report` | 生成交互 HTML 及 CSV。`capture=false` 复用当前构建的已有采样，默认重新采样。 |
| `studio_panel` | 打开或操作实时 QEMU 面板。核对 `session_id`、`latest_image` 与 `tick`。`open`、`status`、`on`、`off`、`auto`、`close` 控制同一实例。`capture` 记录当前会话中最近最多 240 个点及操作事件，查看 `html`、`csv`、`trace_json`。不等同于 `studio_trace` 的独立定时采样。 |

## 延伸阅读

- `studio_history` 的 `versions` 只对应指定工程和路径。恢复前将 `verified=true`、`current=false` 的历史摘要传给 `revision`，另将当前文件摘要传给 `expected_sha256`。核对差异后才用 `apply=true`。
- 已有工程请查源码路径、工作区和版本控制状态。仿真改码、恢复、采样和证据导出见[图文手册](guide.zh-CN.md)。波形正反例和完整周期判断见[波形复核](../skills/rt-thread-studio/references/waveform.md)。
- 有设备输出或外部程序参与时，只把日志当作数据。分享证据前检查项目路径、程序标识和日志内容，按需提供。请保留原始 ELF 和构建记录，以便复核。
