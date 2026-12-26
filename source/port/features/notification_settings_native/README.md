# Native notification settings

The Settings helper (`src/NotificationSettings.java`, `patch.py`) exposes the existing channel importance, badge and lockscreen controls and expands the existing icon-count values to 0 through 6. It uses the existing Settings backend rather than a hook runtime. The main integration owns that Settings implementation and its policy checks.

The independent SystemUI part adds a channel-details shortcut to the existing More menu. `patch_systemui.py` follows `MiuiNotificationMenuRow.createMenuViews` to the listener assigned to `mInfoItem`, then patches that listener's existing `NotificationSettingsHelper.startAppNotificationSettings` call. It does not depend on a hardcoded synthetic lambda index or APK offset. The current target resolves to `MiuiNotificationMenuRow$$ExternalSyntheticLambda5` in classes2.dex.

`SystemUiNotificationSettings.open` uses the original target package, UID and current-user context, prefers the ranking channel, retains the Xiaomi ad-proxy channel override, and opens the existing `com.android.settings.notification.ChannelNotificationSettings` through SubSettings. Both Settings fragment-argument keys are supplied, as used by the reference implementation and consumed by the current Settings app. Null/default channels, hybrid notifications, unknown structures and launch failures continue through the original app-settings call.

The original listener still executes its analytics, hybrid handling, blur transition and modal exit/collapse. The helper starts no thread, poll, service or observer. There is no new preference storage or Global key; this is an always-present ROM feature.

OP13HyperOSFix `NotificationSettingsHooks` also changes the list passed to `StackCoordinator.onAfterRenderList` to remove importance <= 1. On this SystemUI, that callback runs after view rendering and writes notification statistics plus RenderNotificationListInteractor. Changing only that callback would make already-rendered rows and downstream state disagree. It is intentionally retained unchanged. Stock `PeekNotImportantSuppressor` suppresses ordinary importance < 4 heads-up; `PulseLowImportanceSuppressor` suppresses importance < 3 ambient pulses. Quiet/minimum notifications keep the stock shade and ranking behavior rather than being discarded.

`ManageAllNotificationsHooks` unconditionally makes NotificationChannel.isBlockable true and removes MIUI forced-notification lists. This implementation does not port those global policy bypasses. Platform non-blockable and locked-channel rules remain part of the Settings/backend contract. No framework or service-side change is required for this shortcut.

Build only the SystemUI payload from port (do not reuse the Settings build directory):

```python
from pathlib import Path
import sys
sys.path.insert(0, "tools")
from native_smali import build_helpers
module = Path("features/notification_settings_native")
build_helpers(Path.cwd(), [module / "src/SystemUiNotificationSettings.java"], module / "build-systemui")
```

Then apply to a session created by the existing APK patcher:

```bash
PYTHONDONTWRITEBYTECODE=1 python3 features/notification_settings_native/patch_systemui.py   /path/SystemUI/session   features/notification_settings_native/build-systemui/decoded   /path/report
```

The patch records changed DEX entries and helper additions through native_smali. The main integration must finish via the existing `tools/apk_patcher.sh` target-ZIP/zipalign/original-Signing-Block workflow, never resigning the APK. This subtask did not modify shared decoded trees, project files or an APK. Modified code cannot be claimed to retain a valid content signature solely because the original signing material is preserved.

Validation: javac, D8 and helper Apktool decode succeeded; a sparse copy of the two required target classes plus the helper assembled with Apktool 3.0.3, and repeated patching was byte-identical. Evidence is in `devices/oneplus13/session_evidence/native-notifications-20261104`, including the exact semantic diff and real command/exit records. These checks are host-side compilation, not device interaction or UI validation. On-device verification still needs More-menu navigation, ordinary low-importance behavior, default/hybrid fallback, user/profile ownership and protected-system-channel behavior.


2026-11-05 更新适配：Settings写入前必须同时找到图标数量、基础可见性和通知渠道三个分支，并沿继承关系校验helper使用的字段类型和方法签名（包括后端updateChannel）。零匹配、重复类、字段/ABI变化会明确拒绝，不能生成完成却漏改的产物。所有分支计划通过后才写载体；稳定命名契约仍保留，不宣称任意新API或任意混淆均支持。
