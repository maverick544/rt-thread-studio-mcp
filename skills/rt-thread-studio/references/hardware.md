# 芯片支持包、标准版实板工程与验收

每个步骤先核对用户要求达到的终点。仅编译到 ELF 时停在证据输出。下载 SDK 到电脑与写入单片机是两种操作。用户未指定板型时不从比赛、仿真机型或丝印前缀猜测接线。

## 1. 查清板型和环境

查询 `studio_status()` 与 `studio_projects()`。`studio_sdk(query="F407")` 只查本机和虚拟机型，`studio_environment(chip="STM32F407ZGT6",board="STM32F407-ATK-EXPLORER")` 对照锁定的官方索引和文件，默认只预览。按以下字段判断。

- `chip_id` 是支持包标识。`candidates` 与 `index_board_names` 只供复核。遇到 `blocked` 先解决具体原因。不要把用户型号悄悄改成另一个型号。
- 不确定板型时先只传 `chip`，查看 `board_options.boards`、`clock_settings`、`uart_tx_rx`、`adc_pins`、`pwm_pins`、容量与 `stlink_download`。`board_options=null` 表示此次没有可列的内置实板选项。只有核对板型后才传 `board`。
- `board_profile` 表示有内置实板工程生成路径。可安装某系列支持包不保证可以自动建项或下载。需移植时保留官方 BSP 版本和芯片资料，用 Studio 导入可信工程并核对实际内核版本。
- `can_apply` 才表示计划能执行。`ready` 表示安装计划已满足文件检查。`studio_status.ready.arm_build` 包括编译器响应、必需文件和路径检查，`ready.qemu` 另需 QEMU。实际体检、大包缓存和超时恢复见[环境与任务](preflight.md)。

## 2. 配环境或一次完成建项和编译

安装、缓存、撤销、建项和组合编译均用两次调用。先用 `apply=false` 检查路径、文件、引脚和 `warnings`。授权已覆盖当前操作且无阻断时，原参数不变，另传 `apply=true` 和 `expected_sha256` 等于**同一工具的顶层** `plan_sha256`。不使用内层计划、其他工程或过期摘要。无操作时无需提交。超时先查已完成的步骤。

- 只准备包用 `studio_environment`。`target="hardware"` 选 GCC，默认 `with_sdk=true` 添加已核对的 CSP 和精确板型 BSP。`target="qemu"` 选 GCC 和模拟器。`with_probe=true` 可为已支持的 F407ZG 选配 ST-LINK 工具。`action="cache"` 仅缓存，`action="install"` 部署到绑定的 Studio SDK 版本目录。已有不同内容不会覆盖。IDE 占用时保留用户编辑，等待退出后重新预览。相关操作不安装 IDE、Windows USB 驱动，也不保证 IDE 当前会话已刷新。
- 离线时从预览取 `packages[].source`、`cached_file` 与 `sha256`，将相同版本原始 ZIP 放进目标缓存，`offline=true` 重新预览。若需要撤销，用最近安装时的同一芯片、板名、目标和组件选项，改 `action="rollback"`，检查本次预览再按授权提交。变动过的目录保留。撤销不删除工程，仍需依赖的项目先核对。
- 仅生成工程用 `studio_create_board`。从零到验证用 `studio_bringup`，内置板级实现默认 `with_sdk=false`，可按用户需求开启。检查 `stage="complete"`、`build.summary`、`evidence.link_audit`、`evidence.reference_consistent` 和 `evidence.elf_sha256`。部分失败先查 `studio_projects`、`studio_diagnostics` 和环境计划。工程已存在时修复后用 `studio_build(project=P,configuration="Debug",rebuild=true)`，不要再发建项操作。

### 预览输入示例

已确认外部晶振、串口和 LED 接线时，向 `studio_bringup` 传入如下 JSON。未知接线可用 `settings={}` 仅构建内置时钟与 RAM 日志基线，告知用户没有启用外部串口。项目名须全新。

```json
{
  "name": "BoardCheck",
  "chip": "STM32F407ZGT6",
  "board": "custom-f407zg",
  "settings": {
    "clock_hz": 84000000, "hse_hz": 8000000,
    "uart_tx": "PA9", "uart_rx": "PA10", "baud": 115200,
    "led_pin": "PF9", "led_active_low": true, "blink_ms": 500
  }
}
```

| 芯片 | 可用板名 | 时钟选择 |
|---|---|---|
| STM32F407ZG、STM32F407ZGT6 | custom-f407zg、STM32F407-ATK-EXPLORER | 默认 HSI 16 MHz。84 MHz 用内部时钟或明确的 8 / 25 MHz 外部晶振 |
| STM32F103C8、STM32F103C8T6 | custom-f103c8、STM32F103-UNKNOWN-BLUEPILL | 默认 HSI 8 MHz。64 MHz 用内部时钟，72 MHz 需指定外部 8 MHz |
| STM32F103ZE、STM32F103ZET6 | custom-f103ze、STM32F103-ATK-WARSHIPV3 | 同上 |

频率参数用整数 Hz。`blink_ms` 是半周期。LED 极性传真正的布尔值。F407 可选 `adc_pin="PA0"` 和成组的 `pwm_pin="PA6",pwm_hz=1000,pwm_duty=25`。核对芯片型号支持的复用和实际原理图，审阅预览返回的 pins、clock、memory。PWM 会在上电后输出，先确认执行器和负载处于安全状态。板名不会自动决定接线。重新配板时保留旧工程，新建后迁移应用。

### F103 实操与引脚冲突

下例要求用户已确认外部晶振、PC13 低有效限流 LED、串口、模拟输入和定时器输出均符合接线。约定 LED 半周期 350 ms，PWM 1 kHz、占空比 25%。只传给 `studio_bringup` 预览。若有不同接线，应按原理图修改。

```json
{
  "name": "F103Bench350", "board": "custom-f103c8", "chip": "STM32F103C8T6",
  "settings": {
    "clock_hz": 72000000, "hse_hz": 8000000,
    "uart_tx": "PA9", "uart_rx": "PA10", "baud": 115200,
    "led_pin": "PC13", "led_active_low": true, "blink_ms": 350,
    "adc_pin": "PA1", "pwm_pin": "PA6", "pwm_hz": 1000, "pwm_duty": 25
  }
}
```

| 配置项 | F103C8 | F103ZE、F407ZG |
|---|---|---|
| USART1 TX/RX | PA9/PA10 或 PB6/PB7 | 同左 |
| ADC1 输入 | PA0～PA7、PB0、PB1 | 同左，另可选 PC0～PC5 |
| TIM3_CH1 | PA6 | PA6 或 PC6 |

仅表示模板选项。PC13 仅在 F103 上可作低有效限流 LED。若把 ADC 也分给 PA6，调用器会返回 `ok=false`、`result=null`，看外层 `error` 的引脚及用途。用户明确允许且接线可换才可改用 PA1。修改后重新预览，用 `studio_mcp.py` 时取 `.result.plan_sha256`，原生 MCP 取工具结果的顶层摘要。换板、换引脚、换项目名都不能套用旧摘要。若已生成项目，先核对工程是否存在。

## 3. 固件核验、下载、串口

`studio_evidence(project=P)` 复读当前 ELF、参考源码、链接符号、存储和可用的仿真结果。`export=true` 写本地 JSON 和 HTML，位置在 `export.json` 与 `export.html`。核对 `build_versions`、`build_summary` 和 `warnings`。`reused_elf=true` 时计数只对应最近一次增量构建。较早工程若缺少记录应标明未知。`standard_candidate` 是静态线索。`reference_consistent` 只针对内置 5.2.1 子集与当前映像。没有实际运行或赛事资格认定含义。

1. 只有生成并登记的 F407ZG 实板 Debug 工程支持 `studio_flash`。传精确的 `project,chip,board,probe_serial`，其中探针序列号需为真实的 24 位十六进制。默认 `action="preview"` 全程离线，核对固件摘要、覆盖扇区、板型、探针和工具就绪状态。保留已有引导程序或数据的目标不可直接使用此直启固件。F103 和 QEMU 不进入此流程。
2. 用户明确允许连接指定目标后才用 `action="probe",confirm=true,expected_sha256=预览.plan_sha256`。这是 SWD 连接。确认设备组、容量和现场板卡。串口、探针名、芯片组 ID 都不能替代实际封装核实。
3. 写入前需要针对该设备和固件的明确授权。确认已有数据已按需要备份、目标和接线未变化。在 5 分钟内只用一次 `action="program"`，保留目标参数并传入 `confirm=true`、同一计划摘要和 `expected_uid=探测.target_uid`。写入会覆盖相关扇区并复位。区分 `program_attempted`、`programmed`、`verified` 与实测。中断、超时或结果不明时停止写入并核查，不能自动重试。
4. 串口先 `studio_serial(port="COM7",baud=115200,duration_ms=3000)` 预览，换成用户的明确端口。确认占用和接线，用户允许后才传 `confirm=true`。默认只收。只有确认目标运行预期 FinSH 并允许发送时才给 `commands`，最多四条，如 `["version","list thread","free","stats"]`。`include_text=true` 仅在必要时使用。不要外发原始串口文本、探针号或 UID。
5. 外设实测另验频率、占空比、电压和逻辑。`studio_evidence(project=P,capture_id=采集.capture_id,export=true)` 可附脱敏摘要。检查异常、截断、节拍、线程栈、丢包与版本。串口记录不能自动证明是哪份固件发出的。端口通信结果和板端异常分开判断，见[证据与健康](evidence.md)。
