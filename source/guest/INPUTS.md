# 宿主到 guest 的输入与 HTTP 协议

服务仅用于本机 QEMU user network。guest 只接受 HTTP 的 `10.0.2.2`、`127.0.0.1` 或 `localhost`，显式端口与十六进制 token，禁用继承的代理。

| 请求 | 内容 |
| --- | --- |
| `GET /<token>/job` | UTF-8 JSON 作业描述 |
| `GET /<token>/inputs.tar` | 未压缩 tar/PAX streaming 输入 |
| `GET /<token>/control` | `{"cancel":false}` 或 `{"cancel":true}` |
| `POST /<token>/event` | UTF-8 JSON，宿主返回 200 |
| `PUT /<token>/output/<relative>` | 必须 Content-Length，relative 按 UTF-8 percent encode，宿主保存成功才返回 200 |

job 示例：

```json
{
  "action": "build",
  "job_id": "op13-20261115-01",
  "resume": false,
  "retain_work": false,
  "kernel_release": "该底包真实且已核验的原厂内核release",
  "transfers": {}
}
```

`action` 为 `build` 或 `diagnose`。内核 release 可省略，但 build 必须能从导入的当前 stock KO 取到原厂证据；不能用任意字符串或跳过原生模块。resume 时 action、job_id、当前 phase order 必须与保存状态一致。

`transfers` 是宿主已经保存的 IMG 字节数映射，支持 `{"out/images/system.img":12345}` 或同值 `{"bytes":12345}`。guest 保存的 ACK 和宿主账本必须匹配才能跳过输出；无宿主账本不算确认。宿主 200 应意味着输出完整写入并已提交到最终路径。

## 归档选择

tar 顶层只允许 `base` 和 `donor`。只传用户已解包的输入，不接受 ZIP。以下分区须完整保留原目录结构：

| 输入 | 必选分区 | 可选分区 |
| --- | --- | --- |
| `base`（ColorOS） | `system,system_ext,product,vendor,odm,my_product` | `my_stock,vendor_dlkm,system_dlkm` |
| `donor`（Xiaomi） | `system,system_ext,product,vendor,odm,mi_ext,mi_product` | 无 |

host 应优先选存在的 `DNA_config`，否则选 `config`。guest 保持同样优先级：

| profile | contexts | fsconfig | fs options |
| --- | --- | --- | --- |
| `DNA_config` | `<part>_contexts.txt` | `<part>_fsconfig.txt` | `<part>_fs_options` |
| `config` | `<part>_file_contexts` | `<part>_fs_config` | `<part>_fs_options` |

每个必选分区须有 contexts、fsconfig。最终 `base/vendor,base/odm,donor/system,donor/system_ext,donor/product` 还须保留 fs options 的原 UUID。guest 会复制并按原 assemble 语义重映射 `mi_vendor/mi_odm` metadata；最终工程 profile 统一为 `config`。

regular files、directories 和 symlinks 支持 PAX Unicode 长路径。hardlink、device、FIFO、绝对成员路径、`..`、反斜杠、NUL 和规范化后的重复路径一律拒绝。原生 symlink 先编码为 Cygwin marker，导入全体路径完成后再还原；已有 UTF-16LE Cygwin `!<symlink>` marker 同样还原。符号链接的目标按原系统语义保留。

Windows 大小写冲突的文件名须以原 tar 名发到 Linux，不在 NTFS 先合并。普通 host 输出目录允许中文/空格；guest 内固定 `/work`，原 fsconfig 的路径字段仍遵守其空白分隔格式。

## 事件与结果

事件包含 `kind,time,job_id`。phase `label` 用 `runtime,import-inputs,assemble,bootstrap,patch:<phase>,pack:<part>,cleanup`；状态为 `running,completed,failed,cancelled`。恢复的成功阶段带 `resumed=true`。log 事件的 `text` 为 UTF-8 单行，command 记录实际命令/退出码/耗时，space 记录实际用量/容量/峰值，artifact/transfer 记录输出字节数。

`finished` 的 `status=completed|failed|cancelled`；失败和取消带 `resumable=true`。`device_boot_verified=false` 始终明确保留，完成 IMG 不等于真机验证。guest 退出码为 `0=completed,1=failed,130=cancelled`，PID1 在串口输出 `OP13_GUEST_EXIT=<code>` 后只关闭本作业 VM。
