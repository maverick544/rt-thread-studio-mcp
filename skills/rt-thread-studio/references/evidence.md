# 资源、串口健康与标准版证据

## 如何读资源仪表盘

1. `studio_resources(project=P,configuration="Debug")` 先看 `build.current`。缺少有效构建时按静态信息处理，不把上次的存储占用、波形或测试代入当前版本。用户需要文件时加 `export=true`，检查实际返回的 HTML 和 JSON 路径。
2. Flash 和 RAM 表示已知映像的静态占用，不包含运行时最坏堆栈。只有已核实的容量才能计算占比。GPIO 的静态声明不代表实物焊接或运行电平。引脚明细用 `studio_pinout(project=P)`，交叉检查 `profile`、`peripherals[].channels`、`conflicts`、`oscillators`、`reserved` 与 `scan`。多个 .ioc、扫描不完整和板级登记失效都要说明。
3. 对照原理图、复用表和实际负载区分 ADC 输入、PWM 通道、UART 收发、LED 极性、外部时钟与调试引脚。冲突时先指出候选的文件和位置，未确认可换线前不替用户选择 GPIO。

## 串口健康

先按[串口接入条件](hardware.md)做预览。用户确认实际端口和监听范围后才允许打开。按 250～30000 ms 的有限窗口观察。发送查询命令需要额外核实终端和授权。检测线程栈需要对应的线程表，检查丢包计数需要设备输出对应状态。未观察到的指标不填零。

- `ok` 说明通信是否完成。`summary.health` 表示观察窗口内的状态。优先核对 `fault_detected`、`uart_drops_peak` 与 `uart_drops_last`，末值清零不能抹去此前异常。
- 对照 `possible_resets`、`tick_wraps`、`duplicate_frames`、`high_stack_threads` 和 `timeline`。计数回退可能来自复位、乱序或数据源切换。计时自然回绕不能直接当作复位。占用接近上限的线程需要结合负载再测。
- 只有用户指定且能对应现场的采集才用 `studio_resources(project=P,capture_id=C,export=true)` 或 `studio_evidence` 的同名参数复核。捕获 ID 指向本机摘要，不会认证签名、芯片或 ELF。旧摘要可能没有趋势信息。保留未验证说明，不公开串口原文、探针号或 UID。

## 比赛资料

核对当前构建用 `studio_evidence(project=P,export=true)`。`competition.checks` 逐项给出 `supported`、`review`、`pending`、`not_applicable`。保留每个 `detail`，不要按通过数量给资格结论。

- 对照用户提供的条款，单片机平台与 RT-Thread 标准版属于要求，Studio 属于推荐环境。检查来源、宏、参与链接的源文件与符号、工具版本、编译日志以及当前固件摘要。内置检查所依据的是 5.2.1 参考子集。其他版本需另验来源和配置。
- QEMU 通过仅证明相应测试在该虚拟板运行。电路、时钟、外设、功能验收与现场记录单列。没有实测资料时把实板项列为待补充。分享前检查报告、工程名称和路径是否适合对外公开。
