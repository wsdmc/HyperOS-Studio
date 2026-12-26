# 0.3.0：设备模块与自动 patch

设备模块固定包含 GuardProvider、安全中心、联通 SystemHelper、MSA、安装器五包。自动 patch 默认处理这五包与 Analytics。Analytics 6.31 的构建仅作为插件证据，模块不包含它的 APK，也不替换手机 /data/app 中的 Analytics 更新。

当前最终 APK 静态验收已完成，ZIP 交付与设备验证仍待。MSA 已完成 22/22 方法、安装器已完成 13/13 方法的编译后 DEX 精确比对；安全中心最终 APK 的 255/255 目标与见证完整比对通过，completion 公共接入和 recipe 4 的 15 项主机集成回归也已完成。以下配置仍是打包示例，不表示产物已发布、刷入或通过 ART/真机验证。

completion 的 positive-03 已核 28 个改动/新增方法和 27 个见证，55/55 夹具 DEX 方法及 7 类结构通过；46 项主机检查含 39 个拒绝反例，完整来源定位和旧 8 组语义重放通过，独立 44 条主机行为轨迹及 8 项结构检查也通过。它已冻结并以 `security-local-completion` 接在安全中心 SIGN 之后；实际 `build-03/security/patch-result.json` 记录九组共 115 个改动/新增方法，第二轮语义、原 finalize 和最终 APK 静态契约均已通过。最终 DEX 的 255 个目标与见证全部完整精确匹配，无仅锚点计数；completion 的 28 改动方法及 7 类结构复核通过，错误为空。

此扩展在主 Handler 上先发布本轮真实本地配置，再继续原优化；停止或新轮后不发布旧结果。原队列 10 秒后备和 OSBot 25 秒等待保留，失败不生成 safe，不承诺 Handler 停止或拒绝入队时仍有界面终态。旧后台只读工作不保证立即终止，真实分数和已发布结果不回滚。

recipe 当前结果见 `recipe-test-xz3ao1ec/RESULT.json`：23 个完整来源文件、9 个新增扩展、六 profile 的调用顺序/参数及缓存失效等 15 项通过（6.657 秒）；样本是自生成 AXML/ZIP，构建与补丁使用替身。completion 的 44 条轨迹执行实际 smali 控制流，但平台和部分未改业务由替身模拟、Handler 用 FIFO 模型，不等于真实 Android 调度或界面验证。

本轮修复 Windows 输出 CRLF 导致 Linux `unzip` 将回车当成 DEX 文件名的问题：`patch_decoded.py` 的 JSON 与 `.entries` 显式写 LF，六 profile 增加输出字节检查，旧回归报告保留。接续构建通过路径适配器执行同一仓库 Apktool 3.0.3 JAR，补丁定位、原 finalize、zipalign 与签名材料流程未改。过程见 `release-03/BUILD-RESUME-NOTE.md`；最终证据见 `build-03/security/verification.json`、`dex-check/verification.json` 和 `completion-class-structure.json`。

本轮增加的隐私分支在各包 patch-result.json 中列出。继续保留普通截图、录屏、共享、电话、安装、权限控制、SIM 激活和紧急定位；已有行为数据库不删除。应按具体调用图及改动方法判断覆盖范围，不能据域名或应用名称推断。

`com.xiaomi.registration`（AutoRegistration 16.0.5 / 69）已完成独立静态审计，手机可见 APK 与 ROM 原包逐字节一致。发现设备注册 HTTPS、普通及卫星数据短信、条件 HTTP CTEI 路径；当前 `madrid` 的已读属性不满足 CTEI 条件，未发现应用清单或录屏路径。此包未 patch、未纳入 0.3.0，不能据此宣称零上传或卸载无副作用；正常注册、SIM/账号及卫星相关边界继续保留。证据见 `registration-audit/REGISTRATION-AUDIT.md`、`registration-audit/RESULT.json` 和 `registration-audit/device-source-equality.json`。

候选使用原移植脚本的 apk_patcher_open → patch twice → apk_patcher_record_entry → apk_patcher_finalize → verify 流程，保留原 META-INF 与 Signing Block，不重新签名。保留签名材料**不代表**修改内容仍有密码学有效的原厂签名。每个 APK 的 versionCode=2147483647，保留 versionName 与 versionCodeMajor。这有助于阻止普通版本号覆盖，不保证能阻止 ROM 分区更新；新 ROM 仍须重新定位、构建及验证。

安全中心基于手机实际拉取的 13.6.6-260928.0.1、MAX 版本码、71,955,073 字节 APK。Manifest 逐字节不变，并额外核对三个现有刷新率方法，不能替换成库存 ROM 安全中心或覆盖旧整份 DEX。

## 打包

仅在父会话确认全部构建、静态验证及模块升级脚本测试就绪后运行。package_release_03.py 不构建、签名、刷机、重启、清数据或计算摘要；导入脚本及 --check-only 不输出文件。

在 implementation 目录先检查：

    python -B package_release_03.py --config release-03/release-config.json --check-only

确认就绪后打包：

    python -B package_release_03.py --config release-03/release-config.json

默认生成全新的 dist/0.3.0-device-5apps.zip、dist/HyperOS-Privacy-Cloud-Autopatch-0.3.0.zip 和模块旁的 .packaging.json。任一目标已存在就停止，不覆盖历史 ZIP。可用 --module-output 和 --plugin-output 指定 implementation 内其他未存在路径。所有验证先通过，才开始写 ZIP；如果写盘中断，残缺新文件保留供检查，下次使用另一个新路径。

父会话维护配置。下面各包的 expected_groups 已按真实 patch-result.json 的组名及顺序填写，安全中心九组也已记录；打包时仍须重核最终 APK，不能用通配符放宽检查。方法数量从真实记录动态推导，不固定旧版数量。recipe_sources 由父会话在源码最终冻结后设置为 build_project.recipe_sources() 返回的完整文本字典，打包时逐项比较；空字典不能通过。

    {
      "schema": 1,
      "release": "0.3.0",
      "approved_for_packaging": true,
      "recipe": 4,
      "recipe_sources": {},
      "module_version_code": 5,
      "analytics_in_module": false,
      "previous_module": "dist/0.2.2-device-4apps.zip",
      "module_template": "module-update-extension/candidate",
      "module_evidence": [
        {
          "path": "module-update-extension/test-results.json",
          "name": "test-results.json",
          "expect": {"status": "passed"}
        }
      ],
      "evidence": [],
      "profiles": {
        "guard": {
          "work": "build-03/guard",
          "source": "device-source-20261107/MIUIGuardProvider.apk",
          "expected_groups": ["guard", "onetrack", "guard-scanning", "guard-cache"]
        },
        "security": {
          "work": "build-03/security",
          "source": "device-source-20261107/MIUISecurityCenter.apk",
          "expected_groups": ["security", "onetrack", "xsof", "security-scan-scheduling", "security-app-category", "security-risk-app", "security-risky-engine", "security-payment-sign", "security-local-completion"]
        },
        "systemhelper": {
          "work": "build-final/systemhelper",
          "source": "device-source-20261107/SystemHelper.apk",
          "record_release": null,
          "revalidation_record": "release-03/systemhelper-revalidation.json",
          "expected_groups": ["systemhelper"]
        },
        "msa": {
          "work": "build-03/msa",
          "source": "device-source-20261107/MSA.apk",
          "expected_groups": ["onetrack", "msa_privacy"]
        },
        "installer": {
          "work": "build-03/installer",
          "source": "device-source-20261107/MIUIPackageInstaller.apk",
          "expected_groups": ["installer"]
        },
        "analytics": {
          "work": "build-03/analytics",
          "source": "build-final/analytics/session/original.archive",
          "expected_groups": ["analytics", "analytics-direct-queue"]
        }
      }
    }

额外 JSON 证据采用 {"path":"...","name":"唯一文件名.json","expect":{"status":"passed"}}，可以使用点分字段，例如 "tests.failures":0。它指定应核对的最终报告，不能代替实际候选校验。模块升级测试必须是 module-update-extension/test-results.json 且 status=passed，tested_shells 完整文本字典必须与实际打包的八个 shell 逐字节一致。

每次检查会逐字节比对构建原包与指定源，重新执行 verify_candidate.verify，检查 finalize 记录和实际 DEX/Manifest 产物，再检查所有改动方法的完整 DEX 比对以及重复运行的语义记录。逐方法证据还包括 state 中声明的见证；有完整方法记录的见证必须完整比对，旧 Guard 中仅有锚点/抽象方法记录的见证单列为 anchor_only_witnesses，不能计为完整比对。安全中心的三个刷新率见证必须完整匹配。

SystemHelper 原候选和历史证据原样复用；额外的 current-recipe-revalidation.json 必须证明当前 0.3.0 插件在已 patch 树上完整重放后，语义改动与旧记录一致，且所有组均验证为已修改。

## KSU 与 Mountify 升级

打包器接收经过审核的 module-update-extension/candidate，包括原七个 shell 和 update-lib.sh。从旧 0.2.2 四包 ZIP 原样提取 module.prop、targets.tsv 放入 payload/update-from/；不复制旧 APK。

只允许升级已启动生效、没有待处理更新的 0.2.2。升级脚本须核对旧模块身份、清单、真实路径、可见 APK 与 active payload 的字节一致性。第五个安装器按原始源版本、大小和路径检查。新 manifest 保留真实原包版本及字节数，不能把当前 MAX overlay 当成下次启动的原分区基准。

模块 ZIP 不包含 system/etc/hosts。附带的 hosts 文本仅包含 detection-aigc.engine.miui.com，不会自动应用。

不生成默认 payload/rom.properties。模板明确提供时，仅允许真实且不重复的 ROM 身份 key=value；空文件、注释占位、NUL 和 CR 拒绝。原启动基准仍由旧 active 模块的小型记录原样继承，不从当前 overlay 重建。

`release-03/runtime_verify.py` 已完成 10/10 离线回归，尚未据此声明手机通过。用户自行重启后，以实际成功安装报告运行 `python -B release-03/runtime_verify.py --install-report release-03/device-install-实际时间.json`。它只读核验新 boot ID、五包实际载荷与包管理路径/MAX、现存进程挂载视图及本次启动的有限错误记录；不自动重启、启动页面或清数据。`loaded-no-target-error-observed-in-snapshot` 只表示当前加载核对通过、有限记录未见目标错误，不能外推所有页面、服务、上传或耗电表现。详见 `release-03/RUNTIME-VERIFY-NOTES.md`。

## 自动 patch 接入

自动 patch ZIP 的根前缀是 common/privacy_cloud_patch/。由用户将其合入原移植脚本，在 mi_ext 合并和其他目标 APK 修改完成后、分区打包前执行。沿用原 port_main.sh 加载插件流程和独立 PRIVACY_PATCH_RECORD；共享 ROM 和移植脚本不由本打包器修改。

默认六包，缺失 APK 按插件规则报告；多匹配、语义锚点或调用图不符合预期时停止该构建。版本迁移必须使用新原包重新定位，不能向新 APK 覆盖旧整份 DEX。recipe 4 记录与历史 recipe 3 分开保留。

静态通过不能证明 ART 验证、安装接受、运行不崩溃、联网行为或耗电改善。真机结果须由后续独立设备测试记录，打包报告不宣称已验证这些事项。
