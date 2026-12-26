# Related wallet projects, 2026-11-05

## RMX5010 HyperOS

Source: [KevinXu07/RMX5010_HyperOSFix](https://github.com/KevinXu07/RMX5010_HyperOSFix), commit `7082f1ccca2e6ee5174bb4fe9b757c5242b5c730`.

- [WalletHooks.java](https://github.com/KevinXu07/RMX5010_HyperOSFix/blob/7082f1ccca2e6ee5174bb4fe9b757c5242b5c730/lsposed-src/java/local/mio/gt7profodfix/WalletHooks.java) handles a path absent from COS-WALLET-FIX v0.11.0: SystemUI `QuickAccessWalletController.startGestureUiIntent` redirects to FinShell `com.nearme.wallet.nfc.ui.NfcConsumeActivity`, action `finshell.wallet.intent.action.OPEN`, with the lockscreen-session extra. It does not intercept raw power-key timing.
- [install_cos_wallet.sh lines 89–95](https://github.com/KevinXu07/RMX5010_HyperOSFix/blob/7082f1ccca2e6ee5174bb4fe9b757c5242b5c730/scripts/install_cos_wallet.sh#L89) explicitly grants FinShell AppOp `10020` for show-when-locked. The related system-server hook targets `launchDefaultWallet` for the locked path. Parent system/framework adaptation must verify current-ROM AppOp identity and target signatures, not assume every ROM has identical numeric semantics.
- [Wallet migration notes](https://github.com/KevinXu07/RMX5010_HyperOSFix/blob/7082f1ccca2e6ee5174bb4fe9b757c5242b5c730/docs/ColorOS%E9%92%B1%E5%8C%85_RMX5010%E7%A7%BB%E6%A4%8D.md) explicitly reports UI/default-role/eSE-route observations and locked/unlocked swipe page behavior, but leaves login/real-name/card issue/transactions unverified. It uses older FinShell 5.44.9/TAS 5.43.9 from the same Maga release. Those APKs are not new reusable inputs for this task.
- Their NFC and wallet installer/docs do not provision the dynamic access-card/transit RF `.conf` files. It is not evidence that missing profiles can be fabricated or that our offline candidate has working RF.
- [NFC README](https://github.com/KevinXu07/RMX5010_HyperOSFix/blob/7082f1ccca2e6ee5174bb4fe9b757c5242b5c730/patches/nfc-nxp-fix/README.md) contains an explicit later correction: earlier “properties absent” conclusions came from shell SELinux read visibility. Root could see the properties already loaded. The obsolete property repair claims must not be copied as established defects.

## OnePlus Ace3 / uwuAOSP lead

Read-only GitHub API and the parent-owned public source checkout were searched; no device code or vendor constants were copied.

- [OnePlusAce3-Developments/device_oneplus_sm8550-common](https://github.com/OnePlusAce3-Developments/device_oneplus_sm8550-common/tree/fa304487d68d64afadadb66ed40a7eb485f27e2a), commit `fa304487d68d64afadadb66ed40a7eb485f27e2a`: common.mk includes standard NFC/OMAPI features, NXP service, eSE service; proprietary-files uses SN220 `_23801` config; init creates `/data/vendor/nfc`. No FinShell/TAS/HTMS/wallet/RF-profile integration was found in the inspected files.
- [device_oneplus_aston](https://github.com/OnePlusAce3-Developments/device_oneplus_aston), HEAD prefix `8050812131`; current commits identify public maintainer [uwu-gl](https://github.com/uwu-gl) and include RisingOS bringup. This identifies a maintainer lead; it does not itself demonstrate wallet support.
- [vendor_oneplus_sm8550-common](https://github.com/OnePlusAce3-Developments/vendor_oneplus_sm8550-common/tree/0bbeca98890bdf9671cfb8e9672b03cd22841a8b), complete recursive API tree, commit `0bbeca98890bdf9671cfb8e9672b03cd22841a8b`: no wallet/FinShell/HTMS/accesscard/transit file paths.
- [hardware_oplus](https://github.com/OnePlusAce3-Developments/hardware_oplus/tree/36ede2fd8e45f9eb7b6ce26c4386a490b3b5814a), complete recursive API tree, commit `36ede2fd8e45f9eb7b6ce26c4386a490b3b5814a`: NFC-related match is `sepolicy/qti/vendor/hal_nfc_default.te`; no public wallet source surfaced.
- GitHub repository searches `uwuAOSP wallet`, `OnePlusAce3 wallet`, `uwuAOSP aston`, `uwuAOSP FinShell`, `coloros wallet aosp` returned no matching wallet repo. `uwu-gl` public repositories returned CMaterial, kernel_oneplus_sdm845, platform_packages_apps_CatShare, platform_packages_apps_Kotj and Shit, none identified as wallet implementation.

Public search coverage does not establish that the user's reported Ace3 build lacks wallet support: it could be in another maintainer tree, unpublished changes or a binary distribution. No public reproducible native FinShell patch/profile provisioning source was located in this investigation.
