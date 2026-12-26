"""Required-branch, semantic discovery, and reflection-ABI unit tests for notification_settings_native."""
from pathlib import Path
import importlib.util
import os
import tempfile
import unittest

ROOT = Path(__file__).resolve().parents[2]
HERE = Path(__file__).resolve().parent
SPEC = importlib.util.spec_from_file_location("notification_patch", HERE / "patch.py")
PATCH = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(PATCH)
LEGACY_SOURCE = ROOT / "devices/oneplus13/session_evidence/feedback-delivery-pipeline-20261104/native/carriers/Settings/session/decoded"

FIXTURES = {
    "smali/com/android/settings/IconDisplayCustomizationSettings.smali": """.class public Lcom/android/settings/IconDisplayCustomizationSettings;
.super Ljava/lang/Object;

.field private mShowNotificationEntries:[Ljava/lang/String;
.field private mShowNotificationIconCount:Lmiuix/preference/DropDownPreference;

.method private setupShowNotificationIconCount()V
    .locals 1
    return-void
.end method

.method private updateShowNotificationIconCount()V
    .locals 1
    return-void
.end method
""",
    "smali/com/android/settings/notification/MiuiNotificationBackend.smali": """.class public Lcom/android/settings/notification/MiuiNotificationBackend;
.super Ljava/lang/Object;

.method public updateChannel(Ljava/lang/String;ILandroid/app/NotificationChannel;)V
    .locals 0
    return-void
.end method
""",
    "smali/com/android/settings/notification/BaseNotificationSettings.smali": """.class public Lcom/android/settings/notification/BaseNotificationSettings;
.super Ljava/lang/Object;

.field protected mBackend:Lcom/android/settings/notification/MiuiNotificationBackend;
.field protected mChannel:Landroid/app/NotificationChannel;
.field protected mPkg:Ljava/lang/String;
.field protected mUid:I
.field protected mBackupImportance:I
.field protected mBlock:Lcom/android/settingslib/RestrictedSwitchPreference;
.field protected mImportance:Lmiuix/preference/DropDownPreference;
.field protected mBadge:Landroidx/preference/CheckBoxPreference;
.field protected mAllowKeyguard:Landroidx/preference/CheckBoxPreference;

.method protected isChannelConfigurable(Landroid/app/NotificationChannel;)Z
    .locals 1
    const/4 v0, 0x1
    return v0
.end method

.method protected isChannelBlockable(Landroid/app/NotificationChannel;)Z
    .locals 1
    const/4 v0, 0x1
    return v0
.end method

.method protected isChannelBlocked(Landroid/app/NotificationChannel;)Z
    .locals 1
    const/4 v0, 0x0
    return v0
.end method

.method protected setPrefVisible(Landroidx/preference/Preference;Z)V
    .locals 1
    return-void
.end method
""",
    "smali_classes2/com/android/settings/notification/ChannelNotificationSettings.smali": """.class public Lcom/android/settings/notification/ChannelNotificationSettings;
.super Lcom/android/settings/notification/BaseNotificationSettings;

.method private setupChannelDefaultPrefs()V
    .locals 1
    return-void
.end method

.method protected updateDependents(Z)V
    .locals 0
    return-void
.end method
""",
}

APP_CHANNEL_FIXTURE = """.class public Lcom/android/settings/notification/app/ChannelNotificationSettings;
.super Lcom/android/settings/notification/BaseNotificationSettings;

.method private setupChannelDefaultPrefs()V
    .locals 1
    return-void
.end method
"""


class NotificationContracts(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name)
        self.decoded = self.root / "session/decoded"
        self.paths = {}
        env_src = Path(os.environ["OP13_TEST_SETTINGS_DECODED"]) if os.environ.get("OP13_TEST_SETTINGS_DECODED") else None
        source_root = env_src if (env_src and env_src.is_dir()) else (LEGACY_SOURCE if LEGACY_SOURCE.is_dir() else None)
        if source_root is not None:
            for name in ("IconDisplayCustomizationSettings", "BaseNotificationSettings",
                         "ChannelNotificationSettings", "MiuiNotificationBackend"):
                source = PATCH.one(
                    source_root.glob(
                        "smali*/com/android/settings/"
                        + ("" if name == "IconDisplayCustomizationSettings" else "notification/")
                        + name
                        + ".smali"
                    ),
                    name,
                )
                destination = self.decoded / source.relative_to(source_root)
                destination.parent.mkdir(parents=True, exist_ok=True)
                destination.write_text(source.read_text(encoding="utf-8"), encoding="utf-8")
                self.paths[name] = destination
            self._source_root = source_root
        else:
            self._source_root = None
            for rel, content in FIXTURES.items():
                dst = self.decoded / rel
                dst.parent.mkdir(parents=True, exist_ok=True)
                dst.write_text(content, encoding="utf-8")
                self.paths[dst.stem] = dst

    def test_current_required_contracts(self):
        self.assertEqual(len(PATCH.preflight(self.decoded)), 3)

    def test_both_current_notification_pages(self):
        if self._source_root is not None:
            matches = list(self._source_root.glob("smali*/com/android/settings/notification/app/ChannelNotificationSettings.smali"))
            if matches:
                source = matches[0]
                destination = self.decoded / source.relative_to(self._source_root)
                destination.parent.mkdir(parents=True, exist_ok=True)
                destination.write_text(source.read_text(encoding="utf-8"), encoding="utf-8")
            else:
                dst = self.decoded / "smali_classes2/com/android/settings/notification/app/ChannelNotificationSettings.smali"
                dst.parent.mkdir(parents=True, exist_ok=True)
                dst.write_text(APP_CHANNEL_FIXTURE, encoding="utf-8")
        else:
            dst = self.decoded / "smali_classes2/com/android/settings/notification/app/ChannelNotificationSettings.smali"
            dst.parent.mkdir(parents=True, exist_ok=True)
            dst.write_text(APP_CHANNEL_FIXTURE, encoding="utf-8")
        self.assertEqual(len(PATCH.preflight(self.decoded)[2]), 2)

    def test_semantic_renamed_channel_class_discovery(self):
        orig = self.paths["ChannelNotificationSettings"]
        renamed = orig.with_name("ObfuscatedChannelPage.smali")
        renamed.write_text(
            orig.read_text(encoding="utf-8").replace(
                "ChannelNotificationSettings;", "ObfuscatedChannelPage;"
            ),
            encoding="utf-8",
        )
        orig.unlink()
        _, _, channels = PATCH.preflight(self.decoded)
        self.assertEqual([renamed], channels)

    def test_missing_channel_fails_before_modification(self):
        self.paths["ChannelNotificationSettings"].unlink()
        before = {p: p.read_text(encoding="utf-8") for p in self.decoded.rglob("*.smali")}
        with self.assertRaises(RuntimeError):
            PATCH.patch(self.root / "session", self.root / "payload", self.root / "report")
        self.assertEqual(before, {p: p.read_text(encoding="utf-8") for p in self.decoded.rglob("*.smali")})
        self.assertFalse((self.root / "session/changed.entries").exists())

    def test_changed_reflection_field_and_method_fail(self):
        for name, old, new in (
            ("BaseNotificationSettings", "mUid:I", "renamedUid:I"),
            ("MiuiNotificationBackend", "updateChannel(Ljava/lang/String;ILandroid/app/NotificationChannel;)V",
             "newUpdateChannel(Ljava/lang/String;ILandroid/app/NotificationChannel;)V"),
        ):
            p = self.paths[name]
            original = p.read_text(encoding="utf-8")
            p.write_text(original.replace(old, new), encoding="utf-8")
            with self.assertRaises(RuntimeError):
                PATCH.preflight(self.decoded)
            p.write_text(original, encoding="utf-8")

    def test_duplicate_channel_and_missing_return_fail(self):
        p = self.paths["ChannelNotificationSettings"]
        duplicate = self.decoded / "smali_classes99" / p.relative_to(self.decoded).relative_to(p.relative_to(self.decoded).parts[0])
        duplicate.parent.mkdir(parents=True, exist_ok=True)
        duplicate.write_text(p.read_text(encoding="utf-8"), encoding="utf-8")
        with self.assertRaises(RuntimeError):
            PATCH.preflight(self.decoded)
        with self.assertRaises(RuntimeError):
            PATCH.at_last_return(".method x()V\n    .locals 0\n.end method", "channel")

    def test_patch_and_idempotency_with_built_helper(self):
        import zipfile
        payload = HERE / "build-guarded/decoded"
        if not payload.is_dir():
            return
        with zipfile.ZipFile(self.root / "session/original.archive", "w") as zf:
            zf.writestr("classes.dex", b"dex\n039\x00" + b"\x00" * 104)
            zf.writestr("classes2.dex", b"dex\n039\x00" + b"\x00" * 104)
        res1 = PATCH.patch(self.root / "session", payload, self.root / "report1")
        self.assertEqual(res1["changed"], 3)
        snap = {p: p.read_text(encoding="utf-8") for p in self.decoded.rglob("*.smali")}
        res2 = PATCH.patch(self.root / "session", payload, self.root / "report2")
        self.assertEqual(res2["changed"], 0)
        self.assertEqual(snap, {p: p.read_text(encoding="utf-8") for p in self.decoded.rglob("*.smali")})


if __name__ == "__main__":
    unittest.main()
