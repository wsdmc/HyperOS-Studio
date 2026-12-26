"""Transfer physical display radii into an existing Android resource overlay."""
from pathlib import Path
import argparse
import difflib
import json
import re
import xml.etree.ElementTree as ET
from decimal import Decimal

ANDROID = "{http://schemas.android.com/apk/res/android}"
RADII = ("rounded_corner_radius", "rounded_corner_radius_top",
         "rounded_corner_radius_bottom")
ADJUSTMENTS = ("rounded_corner_radius_adjustment",
               "rounded_corner_radius_top_adjustment",
               "rounded_corner_radius_bottom_adjustment")
INDIVIDUAL = tuple("rounded_corner_radius_" + side
                   for side in ("top_left", "top_right", "bottom_left", "bottom_right"))
GUARDED_ARRAYS = ("config_roundedCornerRadiusArray", "config_roundedCornerTopRadiusArray",
                  "config_roundedCornerBottomRadiusArray", "config_displayUniqueIdArray")


def resource_index(root):
    index = {}
    for path in sorted((root / "res").glob("values*/*.xml")):
        if path.is_symlink():
            raise ValueError("Symbolic resource file: " + str(path))
        tree = ET.parse(path).getroot()
        for node in tree:
            if node.tag in ("public", "overlayable", "eat-comment", "skip"):
                continue
            name = node.get("name")
            if not name:
                continue
            typ = node.get("type") if node.tag == "item" else node.tag
            index.setdefault((typ, name), []).append((path, node))
    return index


def one_dimension(index, name, required=False):
    items = index.get(("dimen", name), [])
    if not items and not required:
        return None
    if len(items) != 1:
        raise ValueError("Expected one unqualified dimension " + name +
                         "; got " + str(len(items)))
    path, node = items[0]
    if path.parent.name != "values":
        raise ValueError("Qualified physical radius requires explicit adaptation: " + str(path))
    value = (node.text or "").strip()
    match = re.fullmatch(r"(\d+(?:\.\d+)?)(px|dp)", value)
    if not match:
        raise ValueError("Physical radius must be a literal dimension: " + name)
    number, unit = Decimal(match[1]), match[2]
    # Zero dp is density independent; every nonzero value must remain physical px.
    if (unit != "px" and number != 0) or number > 4096:
        raise ValueError("Physical radius must be px (or literal zero): " + name)
    return path, value, number


def overlay_identity(root):
    tree = ET.parse(root / "AndroidManifest.xml").getroot()
    overlays = tree.findall("overlay")
    if len(overlays) != 1:
        raise ValueError("Expected exactly one overlay declaration")
    overlay = overlays[0]
    if overlay.get(ANDROID + "targetPackage") != "android":
        raise ValueError("Display radius carrier must target android")
    if overlay.get(ANDROID + "isStatic") != "true":
        raise ValueError("Display radius carrier must be a static overlay")
    package = tree.get("package")
    if not package or package == "android":
        raise ValueError("Invalid overlay package")
    return package


def source_values(source, framework):
    package = overlay_identity(source)
    base = ET.parse(framework / "AndroidManifest.xml").getroot()
    if base.get("package") != "android":
        raise ValueError("Fallback source must be original android framework-res")
    overlay_index, base_index = resource_index(source), resource_index(framework)
    # Per-display arrays can select another panel's dimensions. Refuse such a
    # source instead of assuming all panel IDs share the default radius.
    for idx in (overlay_index, base_index):
        for (_, name), entries in idx.items():
            if name == "config_displayUniqueIdArray":
                if any(list(node) for _, node in entries):
                    raise ValueError("Source has per-display selection; supply explicit adaptation")
            elif name in GUARDED_ARRAYS and idx is overlay_index:
                raise ValueError("Source overlay has per-display radii; supply explicit adaptation")

    def effective(name, required=False):
        value = one_dimension(overlay_index, name)
        return value if value is not None else one_dimension(base_index, name, required)

    for name in ADJUSTMENTS + INDIVIDUAL:
        value = effective(name)
        if value is not None and value[2] != 0:
            raise ValueError("Nonzero source per-corner/adjustment requires adaptation: " + name)
    general = effective(RADII[0], True)
    if general[2] <= 0:
        raise ValueError("Source physical radius must be positive")
    result, evidence = {}, {}
    for name in RADII:
        raw = effective(name, True)
        fallback = name != RADII[0] and raw[2] == 0
        chosen = general if fallback else raw
        result[name] = format(chosen[2], "f") + "px"
        evidence[name] = {"raw": raw[1], "raw_file": str(raw[0]),
                          "effective": result[name], "fallback_to_general": fallback}
    return result, {"overlay_package": package, "dimensions": evidence}


def plan(source, framework, target):
    desired, provenance = source_values(source, framework)
    package = overlay_identity(target)
    index = resource_index(target)
    for name in ADJUSTMENTS + INDIVIDUAL:
        value = one_dimension(index, name)
        if value is not None and value[2] != 0:
            raise ValueError("Target per-corner/adjustment would override transfer: " + name)
    for _, name in index:
        if name in GUARDED_ARRAYS:
            raise ValueError("Target has custom radius/display arrays: " + name)
    edits, changes = {}, []
    for name in RADII:
        path, old, old_number = one_dimension(index, name, True)
        new = desired[name]
        changes.append({"name": name, "before": old, "after": new,
                        "changed": old_number != Decimal(new[:-2]),
                        "path": path.relative_to(target).as_posix()})
        if old_number == Decimal(new[:-2]):
            continue
        before, after = edits.get(path, (path.read_text(), path.read_text()))
        pattern = r'(<dimen\b[^>]*\bname=["\x27]' + re.escape(name) + r'["\x27][^>]*>)[^<]*(</dimen>)'
        after, count = re.subn(pattern, lambda m: m[1] + new + m[2], after)
        if count != 1:
            raise ValueError("Dimension serialization not unique: " + name)
        ET.fromstring(after)
        edits[path] = before, after
    # All three names are preflighted before any write.
    for path, (before, after) in edits.items():
        left, right = ET.fromstring(before), ET.fromstring(after)
        for tree in (left, right):
            for node in tree:
                if node.tag == "dimen" and node.get("name") in RADII:
                    node.text = "ALLOWED_RADIUS"
        if ET.tostring(left) != ET.tostring(right):
            raise ValueError("Unrelated resource changed: " + str(path))
    return edits, {"source": provenance, "target_package": package,
                   "changes": changes, "changed": bool(edits),
                   "selected_zip_entries": ["resources.arsc"] if edits else [],
                   "new_signature": False, "visual_hardware_verified": False}


def patch(source, framework, target, report):
    source, framework, target, report = map(Path, (source, framework, target, report))
    edits, result = plan(source, framework, target)
    report.mkdir(parents=True, exist_ok=True)
    diffs = []
    for path, (before, after) in edits.items():
        diffs.append("".join(difflib.unified_diff(
            before.splitlines(True), after.splitlines(True),
            fromfile=str(path.relative_to(target)), tofile=str(path.relative_to(target)))))
        path.write_text(after)
    (report / "resources.patch").write_text("".join(diffs))
    (report / "result.json").write_text(json.dumps(result, ensure_ascii=False, indent=2) + "\n")
    (report / "changed").write_text("1\n" if edits else "0\n")
    return result


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    for name in ("source", "framework", "target", "report"):
        parser.add_argument(name, type=Path)
    args = parser.parse_args()
    try:
        patch(args.source, args.framework, args.target, args.report)
    except (ValueError, OSError, ET.ParseError) as error:
        parser.exit(1, "圆角资源补丁失败：" + str(error) + "\n")


if __name__ == "__main__":
    main()
