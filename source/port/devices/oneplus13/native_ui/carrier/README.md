# 时钟 DEX 载体
```sh
python3 -B carrier/driver.py build --target aod --target systemui --layout rom --port /path/to/port --project /path/to/current --reference-project /path/to/clean/donor --work /var/tmp/fresh-clock-build
```
plan 只读取归档；build 输出独立待签 APK，同一命令带 verify 与 --signed-dir 验证正式签回。修改限于时钟相关类及必要的 manifest 版本码；APKTool 只编译受影响的既有 DEX，从最终归档独立反汇编并比对未修改的类和归档成员。有效签回要求原版签名有效、单一受信小米证书、严格匹配最终完整 ZIP 内容，之后才允许分区提交。保留原版分割代码与已有原厂资源；本阶段不会新增分区文件或模型，也不会写入未签 APK。
