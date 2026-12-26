# 特权权限白名单模式

用户在 2026-11-11 明确要求 `ro.control_privapp_permissions=disable`：修改各分区已有声明，并在 `system/system/build.prop` 增加一份。

本模块读取当前五分区树内的 `.prop` 文件，不按旧 ROM 的行号或机型路径修改。已有 `enforce`、`log`、`disable` 声明统一为 `disable`；同文件重复、未知值、目标类型错误在任何写入前拒绝。缺少 system build.prop 时警告并跳过该新增项，继续处理已有声明。

使用现有 `ensure_prop` 保持文件权限、所有者与重复执行稳定；不新增文件，不修改 metadata、APK、系统签名检查或 SELinux 模式。属性在启动前生效，不依赖 resetprop。此设置对系统的特权权限白名单校验全局生效，PUI 自己的权限 XML 仍保留。

其生命周期独立于安装器替换，因此作为单独属性模块，接在 privacy 组 PUI 模块之后；Windows/WSL 两入口一致。当前工程现有来源为 vendor/build.prop、system_ext/etc/build.prop，并向 system/system/build.prop 补充。

单独运行：`bash port_main.sh --project-dir <project> common/disable_privapp_allowlist`。
