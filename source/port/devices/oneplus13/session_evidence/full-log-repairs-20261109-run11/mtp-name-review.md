# MTP 显示名称审查

已沿用现有 DEX 指令和 native 字符串检查结果，未再次操作手机或反编译 APK。

当前 MtpService.getDeviceName 读取 ro.product.marketname；非空时直接返回，否则使用 Build.MODEL。startServer 将该名称与 Build.MANUFACTURER 传给 MTP 服务。当前 MtpService、32/64 位 libmtp 及 libmedia_jni 的既有检查未发现 OnePlus 15 名称常量。

原作者 OP15_port.sh 导出的 DEVICE_DISPLAY_NAME='OnePlus 15' 会被通用身份补丁消费并覆盖 ODM marketname。一加13组合入口及模块驱动现在清除继承的 DEVICE_DISPLAY_NAME 和 DEVICE_IDENTITY_PROP，由当前小米来源提供身份。硬件参数仍按一加13适配。

最后整轮检查会核对五大分区的 model/marketname 与当前小米原包一致，并检查 OnePlus 15 的显示名称残留。这是离线构建证据；没有检查 Windows 的 USB 缓存，不能据此断言此前资源管理器显示名称的唯一成因。

具体原始证据及检查范围见 mtp-name-review.json。该 JSON 中 stage 属性快照是早期拼接状态，不代表本轮最终结果；最终值以成功运行后生成的 full-run-review.json 为准。
