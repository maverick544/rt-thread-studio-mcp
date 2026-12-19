---
name: rt-thread-studio
description: "通过本机 rtthread_studio MCP 使用 RT-Thread Studio，适用于创建 F407 仿真工程、编辑 C 驱动、CDT 构建排错、QEMU/FinSH 调试、PF9 面板和波形核验。Use for RT-Thread Studio projects, builds, GDB and QEMU verification."
---

# RT-Thread Studio

根据用户指定的板型和工程工作。优先使用已连接的 `rtthread_studio` 服务。没有原生连接时，在装有服务的 Windows 主机上使用 [标准库调用器](scripts/studio_mcp.py)。两个入口都通过 MCP 操作 Studio。单独安装技能时还需另备 Studio、工具链及本地 MCP 服务。若使用配套仓库，请先配置仓库中的 `MCP` 目录，并将 `RTTHREAD_MCP_HOME` 指向它。

## 定位目标

- 原生连接查询工具清单。脚本入口先用 `python -I -B scripts/studio_mcp.py discover studio_create_project studio_read_source studio_edit_source studio_verify`，一次连接读取清单、环境、工程及所选参数说明。检查 `studio_status` 和 `studio_projects`，核对工程名、目录、配置、工作区绑定和工具链。
- 每个接受 `project` 的调用显式传入确切名称。多项原生工具省略参数会操作默认示例。新建用 `studio_create_project(name=目标, apply=false)` 预览。用户已要求创建且无冲突时，用同名和布尔值 `apply=true` 保存。保留原工程。
- 新建模板及下述自动仿真是带虚拟板适配的 F407 教学工程。涉及实际板卡时查 `studio_sdk`、`studio_inspect_project`、`studio_pinout` 并核对 BSP、时钟和接线。此服务不会烧录设备。仅在用户授权范围内编译可信项目。
- 初次接入、其他主机、无原生 MCP 或需要命令示例时，读 [跨智能体调用](references/bridge.md)。

## 按任务选择操作

只读复核已有结果时按 [只读复核](references/waveform.md) 操作，不要重新构建、采样或切换灯态。纯离线可直接使用 Python 校验既有记录。

1. **修改源码**　先确认磁盘版本，避免覆盖 IDE 尚未保存的工作。用 `studio_read_source` 获取整文件摘要。每页 1～300 行。需要整文件时用调用器的 `read` 自动分页。返回的 `text` 已统一换行，写入时使用服务返回的原始字节摘要。以准确且唯一的原文调用 `studio_edit_source`。先检查预览差异，再按已获授权提交同一变更。用返回的摘要复读核实。修改配置、恢复历史和已有工程的路线见 [工程操作](references/workflows.md)。
2. **编译与仿真**　登记的仿真工程可调用 `studio_verify(project=P, rebuild=true, report=true)`。检查 `ok`、`stage`、链接审计、两组测试、`same_binary` 和 `elf_sha256`。其他可信工程选它实际支持的配置调用 `studio_build`。失败先查 `studio_diagnostics`，分别判断桌面、后台日志和当前产物。旧结果复用前检查 `studio_results.all_passed`。
3. **验证新增行为**　通用 LED 检查不能证明自定义闪烁节奏。按实际要求核对完整周期数并测试一个错误反例。按新功能选择 `studio_console`、`studio_debug_snapshot`、`studio_startup` 或 `studio_trace` 验证。需要时间证据时读 [采样与显示](references/waveform.md)。仿真只支持模板既有命令、计数符号和固件接口，保留它们或明确适配范围。
4. **给用户看**　要实时窗口时用 `studio_panel`。先看已有状态，保留其他项目的窗口。需要打开波形时实际显示 [采样波形窗口](scripts/show_scope.py) 或已验证的 HTML。界面启动后从独立连接复查面板的运行、ELF 和节拍变化。用户请求看窗口时保持运行。波形与面板各自启动，区分记录和实时值。
5. **如实交付**　简要报告目标路径、变更、编译告警、实测结果与限制。以当前固件摘要串联测试和证据。仅凭工作区锁、编译完成、模板标识或仿真结果不能确认桌面焦点、代码已运行、实体接线或参赛资格。
