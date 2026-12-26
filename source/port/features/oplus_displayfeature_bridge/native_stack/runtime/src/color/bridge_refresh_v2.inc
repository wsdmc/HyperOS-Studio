// Called on the relay worker after STC accepted a versioned state. No color
// mode or seed writes here; CDS/SF owns the effective base profile.
int refresh_color_protocol_v2() {
    pthread_mutex_lock(&g_state.mutex);
    int rc=ensure_bp_binder_transact_locked();
    if(!rc&&!get_qservice_locked())rc=-ENODEV;
    if(!rc) {
        android::Parcel in,out;in.markForBinder(g_state.qservice);
        rc=in.writeInterfaceToken(android::String16(kQServiceDescriptor));
        if(!rc)rc=in.writeInt32(1);
        if(!rc)rc=g_state.bp_binder_transact(g_state.qservice.get(),20,in,&out,0);
        if(rc==kDeadObjectStatus)release_qservice_locked();
    }
    pthread_mutex_unlock(&g_state.mutex);return rc;
}
