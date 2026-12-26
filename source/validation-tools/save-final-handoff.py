"""Save the final local handoff after the gated delivery actually completes."""
from __future__ import annotations

import importlib.util
import json
from pathlib import Path
import time

TASK = Path(__file__).resolve().parent.parent
spec = importlib.util.spec_from_file_location('op13_finalizer', TASK / 'reports/finalize-delivery.py')
module = importlib.util.module_from_spec(spec)
spec.loader.exec_module(module)
DELIVERY = module.DELIVERY


def main():
    result = module.json_file(TASK / 'reports/final-delivery-result.json')
    delivery = module.json_file(DELIVERY / 'DELIVERY.json', DELIVERY)
    expected = 'op13-rust-runtime-20261116-zstd-guest-08'
    module.require(result.get('success') is True and result.get('full_rom_complete') is True and
                   delivery.get('status') == 'completed' and
                   result.get('runtime_build_id') == delivery.get('runtime_build_id') == expected and
                   result.get('job_id') == delivery['rom']['job_id'] and
                   delivery['rom'].get('success') is True,
                   'Complete matching guest08 delivery is required for handoff')
    rom = delivery['rom']
    images = result['images']
    module.require(len(images) == 5, 'Five images required')
    image_lines = '\n'.join(f'- `{row["path"]}` — {row["logical_bytes"]:,} B' for row in images)
    now = time.strftime('%Y-%m-%dT%H:%M:%S%z')
    text = f'''# HyperOS Studio 最终交接

保存时间：{now}。本轮要求已完成；不要继续扩展开发、刷机或做额外 IMG 校验。root 在保存交接并通知主会话后，执行用户最新授权的 60 秒延时关机。实际是否已安排及命令结果见交付目录 `SHUTDOWN.json`；本文件本身不执行或宣称关机已发生。

交付目录：`{DELIVERY}`。
程序：`{result['executable']}`，{result['package_bytes']:,} B，宿主 final05，运行时 `{expected}`。双击启动；运行不需联网、WSL 或外装 Python/Java。首次解包 {delivery['first_extract_seconds']:.3f} 秒，缓存复用 {delivery['cache_reuse_seconds']:.3f} 秒。

## 完成结果

- Rust release tests {result['release_tests_passed']}/{result['release_tests_passed']}，release build exit 0。
- 最终单包空 PATH、中文/空格/emoji 路径、WHPX/TCG、缓存复用、归属清理保护全部通过。
- 明亮液态玻璃、高斯模糊、平滑全景、中性 GGX/Fresnel 鼠标高光、浅/深/系统主题、分别设置图片/视频背景、裁切/缩放/平移及用户 27 帧 logo 已交付。最终 guest08 packed GUI 在 RTX4050 Vulkan 实际渲染并退出 0，root 已查看截图；详细媒体和缩放证据保留。
- 原作业 `{result['job_id']}` 完整二十阶段、两项策略、normal/debug 编译、五 EROFS IMG、双端完整传输 ACK 及成功清理已通过最终门禁。输入仅导入一次，{rom['imported_bytes']:,} B / {rom['imported_entries']:,} entries。
- 杜比 1.0.7 的真实成功执行来源是 guest07 attempt 2，最终 state/marker/applied report 保留该来源；guest08 新执行来源单独记录。USB ramdump 分支修复已通过真实 attempt 2，56.9 秒、exit 0。
- 宿主输出含 IMG 的实际分配峰值 {rom['host_job_plus_images_peak_bytes']:,} B；详细空间范围和全部历史尝试见 `evidence/reports/rom-full-space.json`。guest 内盘用量与 host 工作盘不能相加。

## 五个镜像

{image_lines}

镜像原位保留，不再复制。作业工作盘已经成功删除，输入、IMG、日志与版本缓存保留。没有读回、解码、挂载或计算交付 IMG 摘要。

## 记录与限制

最终入口为交付 `README.md`、`RESULTS.md`、`DELIVERY.json`；源码/重建为 `source/REBUILD.md`，许可为 `THIRD_PARTY.md`，独立审查为 `evidence/reports/final-closeout-audit-20261116.md`。精选源码包含 privacy F 正零和 USB parser 两处精确私有 port 修复；共享生产 port 与原输入保持不变。

MPKG 仅支持普通图片/视频，不支持 scene/web/application/scripts。视频解码依 Windows；玻璃高光为解析物理近似，非完整光线追踪。系统显示缩放 125% 下验证了应用 100/125/150% 和紧凑/Glow，未实际切换多个系统 DPI。离线构建成功不代表真机启动、硬件功能或手机 SELinux 运行状态已验证；本任务没有操作手机。QEMU 历史固件/MSYS2 对应源码和构建资料的剩余缺口已如实保留。

本轮历史 EXE/cache 已可逆迁到 `F:/MIO-task-storage/rust-desktop-ui/validation`，原日志保留；映射在根 `reports/historical-payload-relocation-20261116.json` 和 `reports/guest07-historical-payload-relocation-20261116.json`。没有绕过此前删除策略拒绝。

交接主会话：`01a1a1ea-c472-7213-b911-583a07625f9a`。全部子任务完成后停止。关机仅由 root 最后安排，不自动进行其他工作。
'''
    for path in (TASK / 'reports/FINAL-HANDOFF.md', DELIVERY / 'FINAL-HANDOFF.md'):
        module.write_text(path, text)
    state = module.checked_path(TASK / 'STATE.md', TASK, existing=True)
    readme = module.checked_path(TASK / 'README.md', TASK, existing=True)
    for path in (state, readme):
        module.require(path.is_file() and path.stat().st_nlink == 1, 'Task document must be singly owned')
    prefix = f'''# 最终完成：{now}

HyperOS Studio final05 / guest08 已通过完整验收并交付到 `{DELIVERY}`。二十阶段、两项策略、五 IMG、双 ACK、成功清理全部完成。程序 {result['package_bytes']:,} B，{result['release_tests_passed']}/{result['release_tests_passed']} release tests，最终 portable 和 packed GUI 均通过，root 与子代理审查已完成。详见 `reports/FINAL-HANDOFF.md`、`reports/final-delivery-result.json` 和交付 `DELIVERY.json`。

用户最新要求：完成后关机。root 保存交接、通知主会话后安排 60 秒关机；实际安排结果见 `reports/shutdown-schedule-result.json`。本任务不再扩展，不操作手机。以下内容均为保留的历史过程，发生冲突以本节及最终 JSON 为准。

'''
    state.write_text(prefix + state.read_text(encoding='utf-8-sig'), encoding='utf-8')
    value = readme.read_text(encoding='utf-8-sig')
    old = '完整真实 ROM 仍在原独立作业中运行，尚待最终策略、五 IMG 和全流程空间峰值。交付目录旧 provisional EXE 将在完整 ROM 成功后替换，当前结果以 `STATE.md` 顶部为准。'
    module.require(old in value, 'README final status transition not found')
    value = value.replace(old, f'完整真实 ROM 二十阶段、最终策略、五 IMG、双端 ACK 和成功清理均已通过，最终程序已替换本任务 provisional EXE，保存在 `{DELIVERY}`。镜像实际路径与空间峰值见交付 `RESULTS.md` 和 `DELIVERY.json`。')
    value = value.replace('当前输入建议空闲 74 GiB 是有余量的估算，完整实测结果待验收，尚不声称达到 40 GB。', f'当前输入建议空闲 74 GiB 是有余量的估算。完整作业输出实际分配峰值 {rom["host_job_plus_images_peak_bytes"]:,} B；详见交付空间记录，不把 guest 和 host 同一工作盘重复相加。')
    readme.write_text(value, encoding='utf-8')
    module.write_json(TASK / 'reports/final-handoff-save-result.json',
                      {'success': True, 'saved_at': now, 'job_id': result['job_id'],
                       'paths': [str(TASK / 'reports/FINAL-HANDOFF.md'), str(DELIVERY / 'FINAL-HANDOFF.md')],
                       'shutdown_scheduled_by_this_script': False})
    print(json.dumps({'success': True, 'handoff': str(DELIVERY / 'FINAL-HANDOFF.md')}, ensure_ascii=True))


if __name__ == '__main__':
    main()
