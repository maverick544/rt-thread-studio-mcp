# 使用手册附录 · 换机、排障与首板验收

[返回图文手册](guide.zh-CN.md) · [安装与撤销](install.zh-CN.md) · [工具参数](tools.zh-CN.md) · [实板操作说明](../skills/rt-thread-studio/references/hardware.md)

换电脑时先看[迁移步骤](#把项目交给另一台电脑)，比赛前先做[断网演练](#比赛或交付前做一次断网演练)。拿到新板子，先填下面的资料单。最后的[验收表](#首板验收表)可以复制进项目记录，一块实物、一份固件填一张。

## 发给智能体的硬件资料单

直接复制到对话，替换方括号。没有把握的项目写“未知”，不要用示例数值补齐。探针序列号和芯片 UID 留在本地核对。

```text
本次只做 [查环境 / 准备离线包 / 建实板工程并编译 / 仿真 / 整理验收材料]。
新工程名或已有工程名 [填写]，对应源码版本或提交 [填写]。
芯片完整丝印 [填写]，板卡全名与硬件版本 [填写]，原理图版本和页码 [填写]。
供电方式、输入范围、逻辑电平 [填写]，复位和启动方式 [填写]。
系统时钟来源、晶振频率、是否旁路 [填写]，目标主频 [填写]。
串口号与 MCU 的 TX/RX 引脚 [填写]，转接器型号、波特率 [填写]。
LED 引脚、亮灯电平、期望亮灭时间 [填写]。
ADC 引脚、信号来源、输入范围、参考电压 [填写]。
PWM 引脚、频率、占空比、负载与隔离状态 [填写]。
SWD、其他已占用引脚和跳线位置 [填写]。
旧固件、引导程序、参数区与恢复办法 [填写]。
先列已确认项、缺失项、冲突和预览结果。未确认的外设保持关闭。
未经另行确认，不改文件、不装包、不接探针、不开串口、不写入设备。
```

先比较 `studio_environment` 的 `chip_id`、`board_candidates` 和 `board_profile`。找到同系列支持包时，仍须确认这一组合是否有内置实板模板。板卡版本不明时，只查环境。已经核实板型但尚未核实外设时，可用 `settings={}` 预览基础工程。此时串口关闭，日志写入 RAM。

只知道完整芯片型号时，可先这样问。没有核对原理图的部分保留为空。

> 用 studio_environment 只传 chip=STM32F103C8T6。把 board_options 里的可选板名、时钟、USART、ADC、PWM、Flash 和静态 RAM 上限按表格列出，同时告诉我能否直接下载。不选板，不安装，不写设备。

`board_options` 只列模板能力。`board_options=null` 时继续核对实际 BSP 或移植方案。`board_profile=true` 表示本次输入的芯片和板名有配套的建项模板。`default_settings` 仅给出内置时钟的参数，可以用来先编译无外接引脚版本。

## 把项目交给另一台电脑

| 带走什么 | 到新电脑上做什么 |
| --- | --- |
| 干净的源码、工程配置、依赖版本、许可证、原理图版本与板级参数 | 先解压同版本发布包，按[安装向导](install.zh-CN.md)连接本机的 Studio 和客户端。确认新的 `projects_root`。 |
| 由 MCP 生成的实板或仿真工程的建项参数、自己的代码改动 | 在新目录确认名称未被占用后重建相应模板，再按差异迁入改动。保留旧副本作比对。复制了工程文件，不代表已在新服务登记。 |
| 可移植的普通 Studio 工程 | 先核对 `.project`、`.cproject`、外部路径及构建脚本。把可信副本放在新 `Projects` 的直属子目录，按手册第 10 节检查绑定。遇到同名项目先停，核对真实目录。 |
| 旧 ELF、链接映射、构建记录、波形、串口摘要 | 单独归档并标注原机器、日期及固件摘要。新机重新构建和采样。若摘要变化，分开报告两次结果。 |

不要用旧机的 `MCP\studio.local.json`、`MCP\.venv`、`Workspace`、`MCP\state` 或客户端配置覆盖新机。它们包含机器路径、工程登记或操作记录。旧机的 `Agent\mcp.json` 也含绝对路径。需要通用客户端时，在新机重新导出。用于归档的状态文件请单独保管。

> 用 studio_status 和 studio_projects 核对本次服务连接的 IDE、工程根目录和现有工程。列出和上次不同的路径。只查状态，先不要导入或构建。

如果列出的仍是旧目录，检查当前客户端命令、`RTTHREAD_MCP_HOME` 和启动脚本。多份安装并存时，可在 `studio_mcp.py` 子命令前用 `--home` 指明本机 MCP 目录。请保持服务、Skill 与手册取自同一版发布包。

## 分清离线时缺的是哪一层

| 现象 | 恢复办法 |
| --- | --- |
| 服务无法启动，找不到私有 Python 或依赖 | 首次安装须提前联网完成。已有安装先在服务目录用 `install.cmd` 的检查功能核对，再用可信的完整包恢复依赖。不要从旧机拼接虚拟环境。 |
| `ready.studio=false` 或缺少 Make | 核对本机 Studio 安装和绑定。先修复 IDE。芯片包缓存不包含 IDE、JRE、CDT、Make 或 Windows USB 驱动。 |
| `ready.arm_build=false` 或 `ready.qemu=false` | 分别预览实板与 QEMU 的工具计划。仿真需要 GCC 和 QEMU。实板官方芯片包、板级包及 ST-LINK 工具各自按需选择。 |
| 程序库缺头文件或路径仍指向旧盘符 | 核对工程依赖和外部文件。用 `studio_packages` 查本机软件包索引，再按原工程的版本和许可补齐依赖。此查询不下载库。 |

### 从联网机准备，到离线机核对

1. 两机用同一版本的服务，记录 `catalog_sha256`、`chip`、`board`、`target`、`with_sdk`、`with_probe`。联网机先用 `action="cache"` 预览。核对来源和大小后，按[安装说明](install.zh-CN.md#按需准备芯片环境)提交同一预览。缓存完成看 `ok`、`pending` 和 `after[].cache`。`ready` 只针对安装计划。
2. 离线机用 `action="install"` 和 `offline=true` 预览，查看 `packages[].cached_file`。只转移需要的原始 ZIP，保持文件名与内容。旧机的 `plan_sha256` 不能在新机提交。若目标已安装匹配版本，通常无需再次准备该 ZIP。
3. 在目标机的**服务目录**打开 PowerShell。下例只检查 F407 探索者板的工具、芯片包和板级包，不安装。请先把选项换成自己的目标。

```powershell
$homeDir = (Resolve-Path '.\MCP').Path
$py = Join-Path $homeDir '.venv\Scripts\python.exe'
$cli = '.\skills\rt-thread-studio\scripts\studio_mcp.py'
$req = @{
    chip='STM32F407ZGT6'
    board='STM32F407-ATK-EXPLORER'
    target='hardware'
    with_sdk=$true
    with_probe=$false
    action='install'
    offline=$true
    apply=$false
}
$r = $req | ConvertTo-Json -Compress |
    & $py -I -B $cli --home $homeDir call studio_environment --json-file - |
    ConvertFrom-Json
if ($LASTEXITCODE -ne 0 -or -not $r.ok) { throw 'Check MCP and target' }
$r.result | Select-Object catalog_sha256,can_apply,ready,blocked,changes
$r.result.packages | Format-List name,version,installed,cache,cached_file,sha256
```

复制后，待安装包应显示 `cache=verified`。`invalid` 时另存冲突文件并重新取包。`installed=different` 或 `incomplete` 时保留现有目录，通过 Studio SDK 管理器查明原因。`blocked` 为空且 `can_apply=true` 时才考虑变更。保存工作并退出占用该 SDK 的 Studio 和后台构建后，重新预览、核对并按本机新计划操作。最后复查 `ready` 和一次实际构建。

## 一个引脚冲突怎样解决

以 `STM32F103C8T6` 自制板为例。如果 ADC 采样和 TIM3 通道 1 都要占用 PA6，当前模板会拒绝这一组合。在这块芯片上，模板支持的 PWM 引脚只有 PA6。先查[芯片手册的引脚表](https://www.st.com/resource/en/datasheet/stm32f103c8.pdf#page=29)，再看板卡上信号实际接到了哪里。

- **传感器已接到空闲的 PA0**，或已按原理图核实并完成接线变更。可向 `studio_create_board` 提交下列预览。检查 `pins` 是否把 PA0 分给 ADC1、PA6 分给 TIM3，并核对 `clock` 和 `warnings`。
- **传感器固定接在 PA6**，没有已核实的替代引脚。先禁用其中一项，再评估硬件改版或单独移植驱动。修改 JSON 无法改变印制板走线。不要换一个相近的芯片型号绕过检查。

```json
{
  "name": "Tiny_PinCheck",
  "chip": "STM32F103C8T6",
  "board": "custom-f103c8",
  "settings": {
    "adc_pin": "PA0",
    "pwm_pin": "PA6",
    "pwm_hz": 1000,
    "pwm_duty": 25
  },
  "apply": false
}
```

这条预览不会启动外设。若将这样的配置编译并装到板上，PWM 会在初始化后输出。先断开功率负载，用仪器核对波形。F103 在本版可建项和编译，不能用 `studio_flash` 写入。

## 上电、写入和串口采集的停止条件

本节供现场人员核对。当前项目尚未完成实体板下载与运行验收。请按具体板卡的原理图、操作手册及厂商资料执行。F407 可查 [ST 硬件设计说明](https://www.st.com/resource/en/application_note/dm00115714.pdf)和[下载工具说明](https://www.st.com/resource/en/user_manual/dm00403500-stm32cubeprogrammer-software-description-stmicroelectronics.pdf)。

### 首次通电前

- [ ] 已核对板卡版本、供电入口、极性、电源跳线与允许范围。已确认探针、串口适配器、USB 和外部电源各自是否供电，避免多路误接。
- [ ] 断电核对共地、信号方向、逻辑电平、复位、启动方式与 SWD 引脚。未核实的负载均已断开或隔离。已按板卡说明准备限流和断电措施。
- [ ] 已明确正常电压、电流及允许偏差。通电后如有异常发热、气味、过流或反复复位，立即按现场规程断电检查，暂停调试。

### 写入前

- [ ] 仅针对本服务生成、登记完整的 F407ZG 实板 Debug 工程。核对 `project`、`chip`、`board`、`elf_sha256` 及本次使用的 ST-LINK。云端客户端可能收到工具返回的序列号和 UID。需要保密时改用可信的本地调用方式，完整标识只在受控记录中保存。
- [ ] 已审阅 `erase_sectors` 和 `erase_through`。写入从 `0x08000000` 开始，有关扇区原有内容会丢失。若必须保留引导程序、校准值或用户区，且无法确保不受影响，停止。事先备好可用的原程序和恢复方法。
- [ ] 按主手册第 8 节分开进行预览、授权探测、授权写入。核对实物丝印和返回的 `target_uid`。换板、换探针、重编或超时后重新审核。预览不会连接硬件，探测会接触设备。
- [ ] 写入后分别记录 `programmed`、`verified` 和 `reset_reported`。即使三项都成功，还要观察复位后的行为。`execution_verified=false` 表示没有自动确认程序运行。

### 读串口前

- [ ] 已确认此固件启用串口。核对 MCU 的 TX 对适配器 RX、RX 对 TX、共地、电平、端口、波特率与 8N1。确认 DTR/RTS 变化不会造成危险复位。关闭其他占用端口的程序。
- [ ] 先预览，获准后再只收不发。不要把 ST-LINK 序列号当作 COM 号。仅在确认是空闲的 FinSH、允许发送且需要查询时才提供 `commands`。
- [ ] 对内置实板心跳，查看 `summary.heartbeat_count`、`tick_changed`、`last_heartbeat`、`fault_detected` 和 `truncated`。要判断节拍在变化，需看到至少两个不同的 tick。其他固件可能没有这种格式，需按自己的输出协议判断。

### 失败后先保留现场

| 看到什么 | 先做什么 | 暂停什么 |
| --- | --- | --- |
| 预期芯片、探针或 UID 与返回结果不符 | 现场核对板号、线序、丝印和探针。确认无误后重新预览。 | 停止本次写入，不沿用旧目标凭据。 |
| `program_attempted=true` 且结果未确认，或写入请求超时 | 保留时间、板号、摘要、错误和供电状态。按板卡恢复流程确认当前内容。 | 不自动重发、擦除或反复复位。 |
| 无数据、乱码、缺少 `msh >` | 查固件是否启用串口、端口归属、时钟与波特率。看 `reason` 和 `summary.commands_sent`。 | 不盲发命令或替用户复位。 |
| 心跳异常、丢包计数增长、故障标记或采集被截断 | 记录当前负载和采样窗口，保留原始故障信息。排除风险后再做针对性复测。 | 不把这段采集记为验收通过。 |

## 比赛或交付前做一次断网演练

1. **固定版本。** 保存源码提交、工程参数、构建工具版本和证据。将仓库样本、当场仿真、实物记录分目录。检查赛方当前规则和需要展示的材料，提前准备本地手册、原理图和可打开的报告。
2. **切断网络复查。** 在实际演示电脑按本地工作方式演练。云端智能体可能无法对话，预先练习主手册中的 PowerShell 调用。仅核对随包样本时，可在已安装服务目录执行下列命令。

```powershell
& .\MCP\.venv\Scripts\python.exe -I -B .\examples\morse-beacon\demo.py --min-cycles 2
```

3. **明确展示来源。** 上述样本预期 `mode="offline"`、239 点、2 个完整周期。要展示本次仿真，使用主手册第 12～17 节重新构建和采样，核对固件摘要与会话。需要实物演示时按下表另做验收。设备临时故障时可展示标注日期和来源的既有记录。
4. **量产或批量交付前先审首板。** 更换板卡版本、固件、编译选项或测试工装后，重新核对受影响项目。批量作业还要另行制定逐台追溯、校准数据保护、抽检标准与失败隔离流程。本服务没有批量烧录与放行功能。

## 首板验收表

记录人 ______　复核人 ______　日期与时区 ______　内部板号 ______　测试条件 ______

先写预期，再填实际值。结论选“通过、失败、未测、不适用”。没有测量或没有证据的项目保留“未测”。涉及设备的原始记录留在本地。

| 核对项 | 预期或判据 | 实测值与证据位置 | 结论 |
| --- | --- | --- | --- |
| 工程及硬件 | 源码提交、配置、芯片、板卡版本、原理图版本 | ______ | ______ |
| 构建 | Studio、GCC、Make 版本，错误和警告数，是否沿用旧 ELF | ______ | ______ |
| 标准版依据 | 内核来源、配置、参考文件对比、已链接符号、审查意见 | ______ | ______ |
| 固件与内存 | `elf_sha256`、Flash、静态 RAM、所需余量 | ______ | ______ |
| 供电与启动 | 允许范围、启动方式、复位后行为 | ______ | ______ |
| 写入 | 目标核对记录、受影响扇区、校验和复位结果 | ______ | ______ |
| 串口 | 采集时间、`capture_id`、节拍、故障或截断标记 | ______ | ______ |
| LED | 有效电平、实测亮灭时间与允许误差 | ______ | ______ |
| ADC | 已知输入、参考电压、原始读数与允许误差 | ______ | ______ |
| PWM | 仪器、频率、占空比、测点和负载状态 | ______ | ______ |
| 异常与复测 | 故障、处理、复测时间、受影响项目及遗留限制 | ______ | ______ |

### 分享前做一份脱敏副本

- 在 `studio_evidence` 中核对 `build_summary`、`build_versions`、`warnings` 和 `elf_sha256`。`build_summary.reused_elf=true` 时，本次错误和警告计数只覆盖增量构建。旧记录缺少字段时注明“未知”，不要写成零。
- 实物证据要人工对应板号、固件摘要、下载记录、采集时间和测量结果。串口的 `capture_id` 用于定位记录，`serial.firmware_verified=false` 和 `physical_run_verified=false` 提醒你仍需现场判断。静态参考文件匹配也不能独立证明符合比赛要求。
- 保留未改动的原件供内部复核。公开前检查文件名、HTML、JSON、CSV、截图和压缩包，移除本机绝对路径、用户名、设备 UID、探针序列号、客户信息与私有串口原文。未经授权的源码、固件和第三方资料不随包发布。脱敏后另算分享文件摘要，原始固件摘要和分享文件摘要分别标注。
