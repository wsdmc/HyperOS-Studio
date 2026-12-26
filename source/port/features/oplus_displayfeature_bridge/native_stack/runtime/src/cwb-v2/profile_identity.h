#pragma once
// Uses only checkService and the original read-only PanelFeature getters.
// May block in Binder; call only from the retained native observer thread.
int cwb_verify_live_profile();
