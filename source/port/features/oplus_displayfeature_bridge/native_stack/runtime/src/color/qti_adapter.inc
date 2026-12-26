// Included inside the bridge anonymous namespace; caller holds g_state.mutex.
int expert_capture(void*, expert::Snapshot* b,expert::Caps* c,expert::PaRange* r) {
    int s=ensure_qti_initialized_locked();if(s)return s;
    expert::prepare_snapshot(b,c,r);
    s=normalize_qti_status(disp_api_get_global_pcc_config(g_state.qti_handle,0,&b->pcc_enabled,&b->pcc));if(s)return s;
    s=normalize_qti_status(disp_api_get_global_pa_config(g_state.qti_handle,0,&b->pa_enabled,&b->pa));if(s)return s;
    s=normalize_qti_status(disp_api_get_global_gclut_config(g_state.qti_handle,0,&b->gc_enabled,&b->gc));if(s)return s;
    s=normalize_qti_status(disp_api_get_igc_gc_lut_cap(g_state.qti_handle,0,c));if(s)return s;
    s=normalize_qti_status(disp_api_get_global_pa_range(g_state.qti_handle,0,r));if(s)return s;
    return expert::validate_snapshot(*b,*c,*r);
}
int expert_mode(void*,int cm,int intent) {
    const int s=clear_legacy_user_color_balance_locked();
    return s?s:transact_color_mode_locked(intent,cm);
}
int expert_pcc(void*,int enabled,const expert::Pcc* p) {
    QtiPccCoeffData copy{};memcpy(&copy,p,sizeof(copy));
    return normalize_qti_status(disp_api_set_global_pcc_config(g_state.qti_handle,0,enabled,enabled?&copy:nullptr));
}
int expert_pa(void*,int enabled,const expert::Pa* p) {
    return normalize_qti_status(disp_api_set_global_pa_config(g_state.qti_handle,0,enabled,enabled?p:nullptr));
}
int expert_gc(void*,int enabled,const expert::Lut* p) {
    return normalize_qti_status(disp_api_set_global_gclut_config(g_state.qti_handle,0,enabled,enabled?p:nullptr));
}
expert::Controller g_expert({nullptr,expert_capture,expert_mode,expert_pcc,expert_pa,expert_gc});
void expert_death_locked() {
    g_expert.backend_lost();
    deinit_qti_locked();release_qservice_locked();
    g_state.legacy_global_pcc_cleared=false;
    g_state.legacy_user_color_balance_cleared=false;
}
int apply_expert_locked() {
    const int s=g_expert.apply();
    if(s==-EPIPE)expert_death_locked();
    return s;
}
void poll_expert_locked() {
    static unsigned polls=0;
    if((g_expert.active() || g_expert.pending()) && ++polls%10==0 && g_state.qservice) {
        // Android PING_TRANSACTION. A transient color API failure alone does
        // not authorize throwing away the baseline needed for restoration.
        android::Parcel in,out;
        const int s=g_state.bp_binder_transact(g_state.qservice.get(),0x5f504e47,in,&out,0);
        if(s==-EPIPE)expert_death_locked();
    }
    if(g_expert.pending())apply_expert_locked();
}
int request_expert_locked(int cookie,int value) {
    int s=expert::validate(cookie,value);if(s)return s;
    s=g_expert.set(cookie,value);
    if(s==-EPIPE)expert_death_locked();
    __android_log_print(s?ANDROID_LOG_WARN:ANDROID_LOG_INFO,kLogTag,
                       "expert candidate cookie=%d value=%d status=%d stage=%d pending=%d",
                       cookie,value,s,g_expert.stage(),g_expert.pending());
    return s;
}
