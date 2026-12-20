# 环境体检与断线恢复

## 只检查、深入体检或准备组件

- 只问缺什么时，用 `studio_preflight(chip="STM32F407ZGT6",board="custom-f407zg")`。`ready` 是所选环境的就绪标记，静态预览的 `verified=false` 表示没实际编译。`toolchain.missing`、`mismatched`、`path_diagnostics` 分别核对缺失文件、文件变动和旧 GCC 展开路径。路径较长时优先考虑受支持的短英文 IDE 路径，不直接搬动已安装的 Studio。
- 需要验证编译能力时，在原参数中加上 `deep=true`，查看 `steps` 和 `stage`。`verified=true` 只证明内置最小 C 样例成功经过编译、汇编、链接。`ready` 仍可能因 Make、IDE、QEMU 或其他依赖不完整而为假。未知 ABI 不套用相似型号。
- `target="qemu"` 只面向已适配的 F407ZG 虚拟板。`with_probe=true` 只检查受支持 F407ZG 板型的本地程序文件，不连接设备。`programmer.ready` 看实际版本、库和加载器。即使安装目录名是 1.6.0，依赖完整的 2.11.0 也能复用。
- 安装前用 `studio_environment` 核对 `capabilities`、`board_options`、`can_apply`、`changes`、`download_bytes` 与 `blocked`。有芯片包、有模板、能模拟和能烧录是不同能力。`F407ZGT6` 只能给出建议，按丝印确认完整标识再继续。详见[芯片流程](hardware.md)。

## 大包先缓存

保持发起任务的客户端连接。部分 Windows 宿主关闭会话时会一并结束子进程。换会话后先查原来的 `job_id`。`interrupted` 表示任务已停止，核对现有缓存后再重新预览。若宿主每次调用都会关闭服务，可在普通 PowerShell 中用[标准库调用器](bridge.md)执行，或在连接期间用同步缓存并设置足够的超时。

1. 使用下面的 `studio_sdk_job` 参数预览。缓存目标也可能包含已经安装但尚无 ZIP 的工具。核对下载大小、`packages[].source`、`cached_file` 和摘要。`changes` 为空且无阻断时无需再启动。

```json
{"action":"start","chip":"STM32F103ZET6","board":"STM32F103-ATK-WARSHIPV3","with_sdk":true}
```

2. 仅在下载已获准时，在原参数中加上 `apply=true`、`expected_sha256=此处预览.plan_sha256`。记录 `job_id`。`studio_environment(action="cache")` 是同步缓存，预览摘要不能交叉使用。
3. 换会话后用 `studio_sdk_job(job_id=J)`。省略 ID 查最近的 SDK 任务，先核对 `request`。`active=true` 时避免同时发起第二份。`verified` 是已核验的包，`current_bytes/current_total` 是当前包进度。看 `successful` 和 `stage` 判断成功。失败或中断时看 `last_stage`，若显示 `rollback_completed=false`，保留暂存目录，重新核对安装状态。等待间隔要留给网络和磁盘。
4. 需要取消时以 `action="cancel",job_id=J` 取取消预览，再用相同参数和取消摘要确认。只允许取消后台缓存，等待返回 `cancelled` 或最终状态。`retrying` 时仍有后台缓存任务。当前包最多尝试 3 次，查看 `attempt` 和 `max_attempts`。连接中断且没有活动任务时，重新预览 `start` 并确认。服务器接受正确的分段请求时续传，返回整包时从头接收。只有完全通过大小与 SHA-256 核验的归档可安装。
5. `stage="complete"` 仅代表所查询的阶段已完成。缓存成功后，对照目标重新预览 `studio_environment(action="install",offline=true)` 或 `studio_bringup`。安装与建项分别按本次授权处理，不复用下载摘要。

## 建项超时

`studio_sdk_job(name=P)` 查询 `studio_bringup` 的工程阶段，不同时传 `job_id`。结合 `studio_projects`、`studio_status` 核对 `project_exists` 和 `pending_review`。工程已经创建时，确认工作区空闲、来源可信后查 `studio_diagnostics`，必要时重建并复核证据。若安装或撤销阶段中断，先对照实际版本目录和最新预览再决定后续操作。
