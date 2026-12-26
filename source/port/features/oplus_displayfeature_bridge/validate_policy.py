#!/usr/bin/env python3
"""Read-only DisplayFeature contract check for stock or additively merged CIL."""
from __future__ import annotations

import argparse
import json
from pathlib import Path
import re
import sys

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "tools/selinux_merge"))
from selinux_merge import MergeError, split_cil_statements, tokenize_cil

CLIENT = "vendor_hal_display_color_client"
REQUIRED_RULES = (
    "(allow vendor_hal_display_color vendor_qdisplay_service (service_manager (find)))",
    "(allow vendor_hal_display_color_client vendor_hal_display_color_server (binder (call transfer)))",
    "(allow vendor_hal_display_color_client vendor_hal_display_color_aidl_service (service_manager (find)))",
    "(allow vendor_hal_display_color_server vendor_hal_display_color_aidl_service (service_manager (add find)))",
)


def validate(policy: str, api_version: str) -> dict:
    if not re.fullmatch(r"[0-9]+", api_version):
        raise ValueError("Invalid DisplayFeature policy API version: " + api_version)
    # The shared splitter checks balanced expressions. Strip CIL line comments
    # only outside strings before tokenizing; tokens need not be one line each.
    expression_tokens = []
    comment = re.compile(r'"(?:[^"\\]|\\.)*"|;[^\n]*')
    for statement in split_cil_statements(policy):
        code = comment.sub(lambda m: "" if m[0].startswith(";") else m[0], statement.raw)
        expression_tokens.append(tuple(tokenize_cil(code)))
    expressions = set(expression_tokens)
    transitions = [t for t in expression_tokens if len(t) == 7
                   and t[1] == "typetransition"
                   and re.fullmatch(r"init(?:_[A-Za-z0-9]+)?", t[2])
                   and t[3:6] == ("vendor_hal_display_color_default_exec", "process",
                                 "vendor_hal_display_color_default")]
    if not transitions:
        raise ValueError("Missing QTI Display Color executable domain transition")
    for rule in REQUIRED_RULES:
        if tuple(tokenize_cil(rule)) not in expressions:
            raise ValueError("Missing DisplayFeature permission: " + rule)
    for symbol in ("oplus_hal_displaypanelfeature", "oplus_hal_displaypanel_service"):
        if ("(", "type", symbol, ")") not in expressions:
            raise ValueError("Missing Oplus Panel Feature type: " + symbol)
    clients = [t for t in expression_tokens
               if len(t) >= 3 and t[1:3] == ("typeattributeset", CLIENT)]
    if not clients:
        raise ValueError("Missing Display Color client typeattributeset")
    for client in clients:
        if len(client) < 7 or client[3] != "(" or client[-2:] != (")", ")"):
            raise ValueError("Malformed Display Color client typeattributeset")
    # Multiple typeattributeset statements are additive CIL assignments, including
    # the bridge's system_server addition. They do not make the attribute ambiguous.
    tokens = {token for statement in expression_tokens for token in statement}
    required_versions = [name + "_" + api_version for name in
                         ("system_server", "servicemanager", "surfaceflinger", "surfaceflinger_service")]
    for symbol in required_versions:
        if symbol not in tokens:
            raise ValueError("Missing target-API DisplayFeature symbol: " + symbol)
    return {"status": "validated", "api_version": api_version,
            "client_attribute_statements": len(clients),
            "versioned_symbols": required_versions,
            "other_source_api_symbols_retained": True, "policy_modified": False}


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("policy", type=Path)
    parser.add_argument("api_version")
    args = parser.parse_args()
    try:
        if args.policy.is_symlink() or not args.policy.is_file():
            raise ValueError("Policy input must be a regular file: " + str(args.policy))
        result = validate(args.policy.read_text(), args.api_version)
    except (OSError, ValueError, MergeError) as error:
        print("! DisplayFeature policy: " + str(error), file=sys.stderr)
        return 1
    print(json.dumps(result))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
