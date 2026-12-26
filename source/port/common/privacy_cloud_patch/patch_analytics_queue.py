"""Filter three retained Analytics event kinds at the direct OneTrack uploader.

The existing Analytics profile filters channel conversion and PubSub queues.
This extension covers the separate events -> UploaderEngine -> /track/v4
batch. It changes only the reviewed SELECT predicate, never database contents
or the uploader's completion/retry behavior. No device or APK operation occurs.
"""
from __future__ import annotations

import json
import re
from pathlib import Path

from patch_profiles import (
    Tree, Plan, PatchError, require, QUERY, STR, EXCLUDE_SQL,
    _manifest_package, _result,
)

VERSION = 1
PROFILE = "analytics-direct-queue"
PACKAGE = "com.miui.analytics"
STATE = ".privacy-analytics-direct-queue-state.json"
URL_OPEN = "Ljava/net/URL;->openConnection()Ljava/net/URLConnection;"
WRITE_BYTES = "Ljava/io/OutputStream;->write([BII)V"
GZIP_WRITE = "Ljava/util/zip/GZIPOutputStream;->write([B)V"


def _one_called(tree, rule, caller, **kwargs):
    candidates = [m for m in tree.find(**kwargs) if m.identity in caller.calls]
    require(len(candidates) == 1,
            f"{rule}: expected one called method, found {len(candidates)}")
    return candidates[0]


def _filter_direct_query(method):
    calls = list(re.finditer(
        r"^[ \t]*invoke-virtual/range \{v(\d+) \.\. v(\d+)\}, "
        + re.escape(QUERY) + r"[ \t]*$", method.text, re.M))
    require(len(calls) == 1, "direct queue: expected one reviewed SQLite query")
    call = calls[0]
    first, last = map(int, call.groups())
    require(last - first == 8 and last <= 255,
            "direct queue: query register range changed")
    prefix = method.text[:call.start()]
    # The reviewed query argument setup is a single basic block. Refuse a
    # branch-dependent predicate or a different register producer.
    labels = list(re.finditer(r"^[ \t]*:[\w]+[ \t]*$", prefix, re.M))
    require(labels, "direct queue: argument block label missing")
    block = prefix[labels[-1].end():]
    require(not re.search(r"^[ \t]*(?:if-|goto|[a-z-]*switch\b)", block, re.M),
            "direct queue: argument block is no longer straight line")
    defs = {}
    for match in re.finditer(
        r"^[ \t]*(const-string(?:/jumbo)?|const/(?:4|16)|move-object(?:/from16)?)"
        r"[ \t]+(v\d+),[ \t]*([^\n]+)$", block, re.M):
        defs[match[2]] = match

    def definition(offset, kinds, value):
        match = defs.get(f"v{first + offset}")
        require(match is not None and match[1] in kinds and match[3] == value,
                f"direct queue: unexpected query argument {offset}")
        return match

    definition(1, {"const-string", "const-string/jumbo"}, '"events"')
    predicate = definition(3, {"const/4", "const/16"}, "0x0")
    for offset in (4, 5, 6):
        definition(offset, {"const/4", "const/16"}, "0x0")
    definition(7, {"const-string", "const-string/jumbo"}, '"priority ASC, _id ASC"')
    # Confirm the selected data are the event rows used by this uploader.
    columns = ("_id", "event_name", "appid", "priority", "data", "timestamp")
    column_pattern = ""
    for index, column in enumerate(columns, first + 2):
        column_pattern += (r'[ \t]*const-string(?:/jumbo)? v' + str(index)
                           + r', "' + re.escape(column) + r'"\s+')
    column_pattern += (r'filled-new-array/range \{v' + str(first + 2)
                       + r' \.\. v' + str(first + 7) + r'\}, \[Ljava/lang/String;\s+'
                       + r'move-result-object v' + str(first + 2) + r'\s+')
    require(re.search(column_pattern, block), "direct queue: selected columns changed")
    require(re.search(r"invoke-static \{v\d+\}, Ljava/lang/String;->valueOf\(I\)Ljava/lang/String;\s+"
                      + rf"move-result-object v{last}\b", block),
            "direct queue: row limit producer changed")
    # Validate every executable instruction in this short argument block.
    # This rejects alternate writes to table/columns/order/limit as well as a
    # changed predicate. Register allocation may move as one query range.
    instructions = [line.strip() for line in block.splitlines()
                    if line.strip() and not line.lstrip().startswith((".", "#"))]
    expected = [rf'const-string(?:/jumbo)? v{first + 1}, "events"']
    expected += [rf'const-string(?:/jumbo)? v{index}, "{column}"'
                 for index, column in enumerate(columns, first + 2)]
    expected += [rf'filled-new-array/range \{{v{first + 2} \.\. v{first + 7}\}}, \[Ljava/lang/String;',
                 rf'move-result-object v{first + 2}']
    expected += [rf'const/(?:4|16) v{first + offset}, 0x0' for offset in (3, 4, 5, 6)]
    expected += [rf'const-string(?:/jumbo)? v{first + 7}, "priority ASC, _id ASC"',
                 r'const/16 (?P<limit>v\d+), 0x12c',
                 r'invoke-static \{(?P=limit)\}, Ljava/lang/String;->valueOf\(I\)Ljava/lang/String;',
                 rf'move-result-object v{last}',
                 rf'move-object(?:/from16)? v{first}, v\d+']
    require(re.fullmatch("\n".join(expected), "\n".join(instructions)),
            "direct queue: reviewed argument instruction sequence changed")
    # No register writes may replace the inserted predicate before query().
    tail = block[predicate.end():]
    require(not re.search(r"^[ \t]*(?!invoke-|if-|goto|return)[\w/-]+[ \t]+"
                          + re.escape(predicate[2]) + r"(?:,|[ \t]*$)", tail, re.M),
            "direct queue: predicate register overwritten")
    start = labels[-1].end() + predicate.start()
    end = labels[-1].end() + predicate.end()
    replacement = f'    const-string {predicate[2]}, "{EXCLUDE_SQL}"'
    return method.text[:start] + replacement + method.text[end:]


def build(tree):
    plan = Plan(tree)
    batch = tree.one(
        "direct-event-batch", params="I", static=False,
        strings=("UploaderEngine", "getEventsDataSync,", "events", "event_name",
                 "sendDataToServer response: "), calls=(QUERY, GZIP_WRITE))
    require(batch.ret.startswith("L") and batch.ret.endswith(";"),
            "direct batch result is no longer an object")
    channel = _one_called(tree, "direct-upload-channel", batch,
                          params=STR + "[BZ", ret=STR, static=False,
                          strings=("HttpChannelControl", "/track/v4"))
    wire = _one_called(tree, "direct-upload-wire", channel,
                       params=STR + "[BZ", ret=STR, static=True,
                       calls=(URL_OPEN, WRITE_BYTES))
    url = _one_called(tree, "direct-upload-url", batch,
                      params="", ret=STR, static=False,
                      strings=("https://", "/track/v4"))
    timer = tree.one(
        "direct-upload-timer", name="run", params="", ret="V",
        strings=("UploadTimer", "forbidden_upload_until",
                 "handleCheckUpload failed, will check if need to send retry msg"),
        calls=(batch.identity,))
    retry = tree.one("direct-upload-retry", name="run", params="", ret="V",
                     strings=("UploadTimer", "doRetry", "retry success"),
                     calls=(batch.identity,))
    transform = tree.one(
        "separate-channel-conversion", params="", static=False,
        strings=("events", "event_name", "priority ASC, _id ASC"),
        calls=(QUERY,))
    conversion_sql = (
        "appid != '001' or event_name != 'onetrack_active'",
        "(appid != '001' or event_name != 'onetrack_active') AND " + EXCLUDE_SQL,
    )
    # Compare actual string values: baksmali may escape apostrophes although
    # their string value is unchanged. SQL operators/predicates remain exact.
    conversion_values = set()
    for literal in transform.strings:
        literal = re.sub(r"(?<!\\)\\'", "'", literal)
        try:
            conversion_values.add(json.loads('"' + literal + '"'))
        except ValueError as exc:
            raise PatchError('separate channel conversion: invalid smali string escape') from exc
    require(sum(sql in conversion_values for sql in conversion_sql) == 1,
            "separate channel conversion: selection semantics changed")
    require(transform.owner != batch.owner,
            "direct uploader and channel-conversion queue unexpectedly merged")
    require(any(c.startswith(transform.owner + "->") and c.endswith(")" + transform.owner)
                for c in batch.calls), "direct uploader no longer uses the reviewed event DB")
    convert = tree.one("event-to-pubsub-conversion", name="run", params="", ret="V",
                       strings=("TransformChannelManager", "OTToPS"),
                       calls=(transform.identity,))
    after = _filter_direct_query(batch)
    plan.add("direct-event-upload-queue", batch, after,
             "filter-three-event-names-in-direct-upload-query")
    plan.notes.append(
        "Only the direct OneTrack events SELECT excludes onetrack_installed_app, "
        "onetrack_usage and onetrack_app_stat. Existing rows, NULL and other event "
        "names are retained. Existing empty-batch, upload, callback and retry code "
        "is unchanged. Reviewed on local Analytics 6.31; no 6.33 runtime claim.")
    # Evidence is used by host tests to build a small source-derived fixture;
    # it is not a second patch list or a copy of the original APK.
    plan.evidence = (batch, channel, wire, url, timer, retry, transform, convert)
    return plan


def apply(decoded, tree=None):
    decoded = Path(decoded).resolve()
    require(_manifest_package(decoded) == PACKAGE, "Wrong package for Analytics direct queue")
    own_tree = tree is None
    if own_tree:
        tree = Tree(decoded)
    state_path = decoded / STATE
    if state_path.exists():
        try:
            state = json.loads(state_path.read_text(encoding="utf-8"))
        except (OSError, ValueError) as error:
            raise PatchError(f"Invalid direct queue state: {error}") from error
        require(isinstance(state, dict), "Invalid direct queue state record")
        require(state.get("version") == VERSION and state.get("profile") == PROFILE
                and state.get("package") == PACKAGE, "Direct queue state identity mismatch")
        saved = state.get("changes")
        require(isinstance(saved, list) and len(saved) == 1, "Expected one direct queue state change")
        item = saved[0]
        require(isinstance(item, dict), "Invalid direct queue change record")
        require(isinstance(item.get("identity"), str), "Invalid direct queue state identity")
        method = tree.by_id.get(item.get("identity"))
        require(method is not None and method.path.relative_to(decoded).as_posix() == item.get("file"),
                "Direct queue state method missing or moved")
        require(method.text == item.get("after"), "Patched direct queue body differs")
        require(isinstance(item.get("before"), str), "Direct queue original evidence missing")
        after_text = method.text
        try:
            tree.set_method_text(method, item["before"])
            require(method.identity == item["identity"], "Direct queue state prototype changed")
            plan = build(tree)
            require(plan.changes == saved and plan.notes == state.get("notes"),
                    "Direct queue state no longer satisfies the semantic plan")
            return _result(PROFILE, saved, plan.notes, "already-patched-verified")
        finally:
            if not own_tree:
                tree.set_method_text(method, after_text)
    plan = build(tree)
    change = plan.changes[0]
    method = tree.by_id[change["identity"]]
    text = tree.files[method.path]
    output = text[:method.start] + change["after"] + text[method.end:]
    method.path.write_text(output, encoding="utf-8", newline="\n")
    if not own_tree:
        tree.update_file(method.path, output)
    state = {"version": VERSION, "profile": PROFILE, "package": PACKAGE,
             "changes": plan.changes, "notes": plan.notes}
    state_path.write_text(json.dumps(state, ensure_ascii=False, indent=2) + "\n",
                          encoding="utf-8", newline="\n")
    return _result(PROFILE, plan.changes, plan.notes, "patched")


if __name__ == "__main__":
    import argparse
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("decoded", type=Path)
    args = parser.parse_args()
    try:
        print(json.dumps(apply(args.decoded), ensure_ascii=False, indent=2))
    except PatchError as error:
        parser.exit(2, f"REVIEW REQUIRED: {error}\n")
