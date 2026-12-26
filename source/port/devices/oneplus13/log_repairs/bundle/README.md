# OnePlus 13 日志补丁来源 bundle

当前自动入口是上层 `apply.sh`，完整行为见 `../README.md`。2026 年 11 月 9 日选择性撤回 audio-hal、audio-apex、charger-max-w-power、touchfeature-powerkeeper，以及 touchfeature-framework 实验，改用 defaults 中的日志属性与开机 RC；其源码及历史证据保留，移入 `repair_modules.json` 的 `withdrawn_modules` 或 `withdrawn_experiments`，不再由公共入口选择。

当前 8 项为 defaults、mimd-capability、sla-capability、sidebar-lifecycle、native-rendering-logs、systemui-clock-logs、mishare-interconnect、mxbluetooth-lifecycle。仅 framework-ui-logs 实验保留，由上层显式实验入口及设备配置拥有。未把其他 UI/调度标签的残余打印当成这些目标补丁失效。

研究入口仍可在独立候选树中运行：

```sh
python3 -B run_repairs.py list
python3 -B run_repairs.py apply \
  --port /path/to/current/port \
  --project /path/to/isolated/current-candidate \
  --record-dir /path/to/new/run-record \
  --module all-ready
```

`all-ready` 当前只选这 8 项，显式指定已撤回的四项会拒绝。defaults 总是首项；工程和记录必须与 port 分开，记录目录须尚不存在。当前输入与 metadata 来自本次工程，设备 `/system/...` 对应工程 `system/system/...`。侧栏还只读当前 framework.jar 证明 WindowManager API；不使用旧 DEX、旧 ELF 或历史 candidate 替代当前输入。

保留 MIShare 的 logger/getter/wrapper 合同、UI smali 合同及 MiLink 的 Java/Smali helper。已撤回 APEX/Charger 的源码属于历史证据，不参与当前依赖前检。`external_dependencies.json` 只列当前执行依赖；不包含大工具或私钥。签名沿用现有 apk_patcher 原签名材料流程。

policy 资源仍通过现有 registry/Maga/小米 secilc 接入。scheduler 若已拥有 `logd → bluetooth_prop` 授权则不重复产生该条；不在本 CLI 直接加载内核策略。默认精简不扩大到 qseecomd、qseecom-service 或通信库。

历史离线构建和以前启动的热加载结果只属于对应记录。当前 registry 的 source withdrawal 不等于已恢复真实生产载体或手机，最终恢复、功能和日志验收由负责会话记录。保留源码和 framework UI 实验不表示其完整运行时验收已经完成。

Mimd/SLA 继续使用现有 `coordinator/miui_services_cache.sh/.py` 做当前 JAR 缓存处理；changed.entries 非空且 finalize 成功后才通过既有安全接口精确清理。已补丁状态不反复清缓存；未知布局、链接、共享文件或歧义目标仍拒绝。原 UI 事故候选、旧 SLA EMPTY/负缓存和旧 Mimd 组合维持禁用。
