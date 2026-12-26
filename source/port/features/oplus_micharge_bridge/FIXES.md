# 2026-11-04 原生适配记录

充电：新增只读 HAL；删除来源中的固定功率补值；按源接口校验 decimal；原版 framework 新增事件驱动刷新和同档功率广播；SystemUI 开放原有 W MAX 显示。具体作用域、构建与撤销见 README.md。

验证来源：E:/MIO/OnePlus13-HyperOS4-work/research/native-charge-haptics-20261104/ 中 build-final、host-tests、static-install-tests、smali-fixtures-final-v2 记录。均为主机验证与临时工程验证，未执行设备运行验证，也未在真实 project 应用本模块。
