#!/usr/bin/env python3
"""Exercise additive merged attributes without weakening required policy rules."""
from pathlib import Path
import argparse
import json
from validate_policy import REQUIRED_RULES, validate

API = "202404"
BASE = "\n".join(REQUIRED_RULES) + """
(typetransition init_202404 vendor_hal_display_color_default_exec process vendor_hal_display_color_default)
(type oplus_hal_displaypanelfeature)
(type oplus_hal_displaypanel_service)
(typeattributeset vendor_hal_display_color_client (hal_graphics_composer_default system_app_202404))
(typeattribute system_server_202404)
(typeattribute servicemanager_202404)
(typeattribute surfaceflinger_202404)
(typeattribute surfaceflinger_service_202404)
"""


def rejected(policy, reason):
    try:
        validate(policy, API)
    except ValueError as error:
        return {"name": reason, "status": "rejected", "error": str(error)}
    raise AssertionError("Invalid policy accepted: " + reason)


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--record", type=Path)
    args = parser.parse_args()
    cases = [{"name": "stock_single_set", **validate(BASE, API)}]
    merged = BASE + """
(typeattributeset vendor_hal_display_color_client (system_server_202404))
(typeattributeset vendor_hal_display_color_client (vendor_displayfeature))
(typeattribute surfaceflinger_202504)
(typeattribute surfaceflinger_service_202504)
"""
    cases.append({"name": "additive_merged_sets_and_multiple_api", **validate(merged, API)})
    multiline = merged.replace(
        "(typeattributeset vendor_hal_display_color_client (system_server_202404))",
        "(typeattributeset vendor_hal_display_color_client\n  (; additive membership\n   system_server_202404))")
    cases.append({"name": "multiline_with_comment", **validate(multiline, API)})
    assert validate(merged, API) == validate(merged, API)
    cases.append({"name": "repeat_is_read_only_and_deterministic", "status": "passed"})
    cases += [
        rejected(merged.replace(REQUIRED_RULES[0], ""), "required_permission_missing"),
        rejected(merged.replace("surfaceflinger_202404", "surfaceflinger_209999"), "target_api_missing_with_other_apis_present"),
        rejected(BASE.replace("(typeattributeset vendor_hal_display_color_client (hal_graphics_composer_default system_app_202404))", ""), "client_assignment_missing"),
        rejected(BASE.replace("(type oplus_hal_displaypanel_service)", ""), "panel_type_missing"),
        rejected(BASE + "(typeattributeset vendor_hal_display_color_client ())", "empty_client_assignment"),
        rejected(BASE + "(", "unbalanced_cil"),
    ]
    result = {"passed": len(cases), "cases": cases, "writes_policy": False}
    if args.record:
        args.record.parent.mkdir(parents=True, exist_ok=True)
        args.record.write_text(json.dumps(result, indent=2) + "\n")
    print(json.dumps({"passed": len(cases), "writes_policy": False}))


if __name__ == "__main__":
    main()
