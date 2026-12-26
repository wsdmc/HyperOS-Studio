# About phone author and community links

`patch.py` configures the two existing Settings About phone cards in an already
decoded shared APK session. It is a common configurable UI feature: it has no
hardware dependency or device identity override. No equivalent existing module
was found. The composition calls `patch(session, report, config_path)` before
its usual DEX finalization; this is not a standalone second APK transaction.

Configuration requires `author_title`, `author_summary`, `author_url`,
`group_title`, and `group_url`. Titles are local strings inserted in the selected
methods only. Links must be HTTPS. The OnePlus 13 composition provides the user's
exact values in `devices/oneplus13/config/about_phone_links.json`.
The current author card title is `作者主页`, with summary
`酷安@下北沢最速傳說`; the community card title is `点击加入交流群`.

The current Settings implements warranty and benefits as two FrameLayout cards,
not preferences. Original source semantics identify them uniquely by the
`micare_expiry_time`/`micare_link` strings and warranty-title resource, or benefits
title plus the native-equity/shop intent. Class names, initialization names and
DEX numbers are discovered. Both cards and their layouts/control IDs must match
before either file changes. Duplicate or changed semantics stop the build.

The patch preserves all class/method signatures, constructors and setFragment
calls. It replaces only initialization, click handlers, and the benefits card's
expiry visibility refresh. Both cards remain visible without warranty data,
shop installation, or the benefits time limit. The same original item layout,
font and title/summary IDs remain; the author summary is single-line with END
ellipsis. Warranty data cannot overwrite it because the initialization no longer
reads MiCare data. The current parent fragment only supplies setFragment and
refreshes the benefits card; it has no independent warranty visibility call.

Clicks create ACTION_VIEW intents with the exact configured URL, without a
vendor-shop package restriction. They open only on a user tap. If no installed
activity handles a URL, the card logs the failure without crashing Settings.
No link is visited during build, and no new APK permission is needed.

Only dynamically located DEX entries change. `resources.arsc`, manifest, images,
other About phone content, device identity, file paths and metadata stay intact.
Use the repository Apktool → selected entries → zipalign → original Signing
Block flow; do not re-sign. Replaying from the official code restores the old
cards if this feature is removed. No extra APK/image backup is created.

Tests use the already-decoded official Settings card source and check renamed
classes/methods, moved DEX, exact config updates, idempotence, duplicate/missing
targets and invalid URLs without modifying a project:

```bash
ABOUT_PHONE_TEST_DECODED=/path/to/official-session/decoded \
  PYTHONDONTWRITEBYTECODE=1 python3 -B common/about_phone_links/test_patch.py
```

Evidence and candidate comparison are in
`devices/oneplus13/session_evidence/runtime-feedback-20261104/about-phone-links/`.
Offline build proves DEX assembly and unchanged resource/manifest contract;
visible labels, narrow-screen ellipsis and app routing are checked by the main
session's device test.
