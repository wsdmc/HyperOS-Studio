"""Filter thirteen non-IME sources at Analytics ingress and retained cache replay."""
import re
import sys
from patch_profiles import Plan, require, QUERY, EXCLUDE_SQL
from privacy_ingress_support import check_contract, prepend, apply_module, witness

VERSION = 3
PROFILE = "analytics-source-ingress"
PACKAGE = "com.miui.analytics"
STATE = ".privacy-analytics-source-ingress-state.json"
TARGET_COUNT = 6
STR = "Ljava/lang/String;"
INTENT = "Landroid/content/Intent;"
SOURCES = (
    "com.miui.contentcatcher", "com.mobiletools.systemhelper", "com.miui.packageinstaller",
    "com.miui.guardprovider", "com.miui.securitycenter", "com.miui.systemAdSolution",
    "com.xiaomi.trustservice", "com.miui.wmsvc", "com.xiaomi.hypercomm", "com.qti.slaservice",
    "com.xiaomi.aicr", "com.xiaomi.market", "com.miui.misightservice",
)
EXCLUDED_IMES = ("com.baidu.input_mi", "com.sohu.inputmethod.sogou.xiaomi",
                 "com.iflytek.inputmethod.miui", "com.xiaomi.type")
LABEL = "privacy_ingress_original"


def locate(tree):
    specs = (
        ("single", "trackEvent", STR * 3 + "I", ("TrackService", "trackEvent failed, e: ")),
        ("batch", "trackEvents", STR * 2 + "Ljava/util/List;I", ("TrackService", "trackEvents failed, e: ")),
        ("intent", "onHandleIntent", INTENT, ("onetrack.action.TRACK_EVENT", "PACKAGE", "APP_ID")),
        ("legacy", "trackEvent", STR * 4, ("OneTrackService", "trackEvent error: ")),
        ("pubsub", "trackPSEvent", STR * 8, ("OneTrackService", "trackPSEvent error: ")),
    )
    methods = [tree.one("analytics_ingress_" + key, name=name, params=params, ret="V",
                        static=False, strings=strings) for key, name, params, strings in specs]
    require(methods[0].owner == methods[1].owner and methods[3].owner == methods[4].owner,
            "Analytics ingress Binder ownership changed")
    require(methods[0].super == "Lcom/miui/analytics/ITrackBinder$Stub;"
            and methods[3].super == "Lcom/miui/analytics/ITrack$Stub;"
            and methods[2].super == "Landroid/app/IntentService;", "Analytics Binder/IntentService contract changed")
    return specs, methods


def _comparisons(source="v1"):
    return "\n".join(
        f'    const-string v0, "{package}"\n'
        f'    invoke-virtual {{v0, {source}}}, Ljava/lang/String;->equals(Ljava/lang/Object;)Z\n'
        '    move-result v0\n    if-nez v0, :privacy_ingress_blocked'
        for package in SOURCES)


def prefix(key):
    if key != "intent":
        register = "p5" if key == "pubsub" else "p2"
        return (f"    move-object/from16 v1, {register}\n" + _comparisons()
                + f"\n    goto/16 :{LABEL}\n    :privacy_ingress_blocked\n    return-void\n")
    return ("    move-object/from16 v2, p1\n"
            f"    if-eqz v2, :{LABEL}\n"
            "    :privacy_ingress_try\n"
            "    invoke-virtual {v2}, Landroid/content/Intent;->getAction()Ljava/lang/String;\n"
            "    move-result-object v1\n"
            '    const-string v0, "onetrack.action.TRACK_EVENT"\n'
            "    invoke-virtual {v0, v1}, Ljava/lang/String;->equals(Ljava/lang/Object;)Z\n"
            "    move-result v0\n"
            f"    if-eqz v0, :{LABEL}\n"
            '    const-string v0, "PACKAGE"\n'
            "    invoke-virtual {v2, v0}, Landroid/content/Intent;->getStringExtra(Ljava/lang/String;)Ljava/lang/String;\n"
            "    move-result-object v1\n" + _comparisons()
            + '\n    const-string v0, "com.android.server.wifi"\n'
            "    invoke-virtual {v0, v1}, Ljava/lang/String;->equals(Ljava/lang/Object;)Z\n"
            "    move-result v0\n"
            f"    if-eqz v0, :{LABEL}\n"
            '    const-string v0, "EVENT_NAME"\n'
            "    invoke-virtual {v2, v0}, Landroid/content/Intent;->getStringExtra(Ljava/lang/String;)Ljava/lang/String;\n"
            "    move-result-object v1\n"
            '    const-string v0, "app_quality_report"\n'
            "    invoke-virtual {v0, v1}, Ljava/lang/String;->equals(Ljava/lang/Object;)Z\n"
            "    move-result v0\n"
            "    :privacy_ingress_try_end\n"
            "    .catch Ljava/lang/RuntimeException; {:privacy_ingress_try .. :privacy_ingress_try_end} :privacy_ingress_bad_extra\n"
            "    if-nez v0, :privacy_ingress_blocked\n"
            f"    goto/16 :{LABEL}\n"
            "    :privacy_ingress_bad_extra\n    move-exception v0\n"
            f"    goto/16 :{LABEL}\n"
            "    :privacy_ingress_blocked\n    return-void\n")


def locate_cache(tree):
    query = tree.one("analytics_retained_cache", params="", static=False,
                     strings=("CacheRunnableManager", "events", "method_type", "package", "event_name",
                              "timestamp ASC"), calls=(QUERY,))
    require(query.ret.startswith("L"), "Cache query no longer returns records")
    replay = tree.one("analytics_cache_replay", params="", ret="V", static=False,
                      strings=("TrackThreadManager", "cacheRunnableRecords is null, return",
                               "No more records for cacheRunnable"), calls=(query.identity,))
    schema = tree.one("analytics_cache_schema", name="onCreate", params="Landroid/database/sqlite/SQLiteDatabase;",
                      ret="V", strings=("method_type TEXT", "package TEXT", "event_name TEXT",
                                        "CREATE TABLE events"))
    require(schema.owner.startswith(query.owner[:-1] + "$"), "Cache database owner changed")
    return query, replay, schema


def filter_cache(method):
    matches = list(re.finditer(r"^[ \t]*invoke-virtual/range \{v(\d+) \.\. v(\d+)\}, "
                              + re.escape(QUERY) + r"[ \t]*$", method.text, re.M))
    require(len(matches) == 1, "Cache requires one SQLite query")
    call = matches[0]
    first, last = map(int, call.groups())
    require(last - first == 8 and last <= 255, "Cache query register range changed")
    prefix = method.text[:call.start()]
    labels = list(re.finditer(r"^[ \t]*:[^\n]*$", prefix, re.M))
    require(labels, "Cache argument block missing")
    block = prefix[labels[-1].end():]
    lines = [line.strip() for line in block.splitlines()
             if line.strip() and not line.lstrip().startswith((".", "#"))]
    expected = [rf'const-string(?:/jumbo)? v{first + 1}, "events"']
    expected += [rf'const/4 v{first + offset}, 0x0' for offset in (2, 3, 4, 5, 6)]
    expected += [rf'const-string(?:/jumbo)? v{first + 7}, "timestamp ASC"',
                 r'const/16 (?P<limit>v\d+), 0x12c',
                 r'invoke-static \{(?P=limit)\}, Ljava/lang/String;->valueOf\(I\)Ljava/lang/String;',
                 rf'move-result-object v{last}', rf'move-object v{first}, v\d+']
    require(re.fullmatch("\n".join(expected), "\n".join(lines)),
            "Cache query argument instructions changed")
    selection = re.search(rf"^[ \t]*const/4 v{first + 3}, 0x0[ \t]*$", block, re.M)
    require(selection is not None, "Cache selection missing")
    start, end = labels[-1].end() + selection.start(), labels[-1].end() + selection.end()
    return method.text[:start] + f'    const-string v{first + 3}, "{EXCLUDE_SQL}"' + method.text[end:]


def build(tree):
    require(len(SOURCES) == 13 and not set(SOURCES) & set(EXCLUDED_IMES), "IME exclusion policy differs")
    specs, methods = locate(tree)
    check_contract("analytics_ingress", methods)
    query, replay, schema = locate_cache(tree)
    check_contract("analytics_cache", [query, replay, schema])
    plan = Plan(tree)
    for (key, *_), method in zip(specs, methods):
        plan.add("analytics_ingress_" + key, method, prepend(method, prefix(key), label=LABEL),
                 "filter-thirteen-nonime-sources-before-ingress")
    plan.add("analytics_retained_cache", query, filter_cache(query), "filter-retained-cache-before-replay")
    plan.witnesses = [witness(m) for m in (replay, schema)]
    plan.notes = [
        "Five broker entry points stop thirteen exact non-IME source packages before "
        "their original enqueue, metadata construction or database paths; other sources "
        "and the four explicitly excluded input methods follow their unchanged original bodies.",
        "Only the TRACK_EVENT Intent path additionally filters com.android.server.wifi / "
        "app_quality_report. Other Wi-Fi events and other actions remain unchanged; malformed "
        "Intent extras fall through to the original handler.",
        "The retained temporary runnable-cache SELECT uses the common predicate: the "
        "three previously blocked event names, thirteen non-IME sources, and the exact "
        "Wi-Fi app_quality_report pair. Allowed records keep the original replay, "
        "completion and ordering code. Existing database rows are not erased.",
        "The existing Analytics and direct-queue stages use this same predicate for "
        "their reviewed upload/channel queues. These patches do not claim to intercept "
        "clients' direct HTTP or to clear already running workers; use a fresh process.",
    ]
    return plan


def apply(decoded, tree=None):
    return apply_module(sys.modules[__name__], decoded, tree=tree)
