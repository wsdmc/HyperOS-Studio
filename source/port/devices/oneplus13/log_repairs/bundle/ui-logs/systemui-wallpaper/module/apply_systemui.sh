#!/usr/bin/env bash
# Explicit independent SystemUI entry, sourced by the existing module runner.
(
set -euo pipefail
ui_systemui_module=$(cd -- "$(dirname -- "${BASH_SOURCE[0]}")" && pwd -P)
export UI_LOG_TARGETS=systemui
# shellcheck disable=SC1091 # Validated fixed sibling module.
source "$ui_systemui_module/apply.sh" "${1:-}"
)
