// STC replacement for the rejected SDK-snapshot adapter. Included in bridge
// namespace, serialized by g_state.mutex. Accepted/provided != panel committed.
class StcExpertAdapter {
public:
    bool active() const {return active_;}
    bool pending() const {return refresh_pending_;}
    int status() const {return status_;}
    int stage() const {return stage_;}
    const stcfix::Values& values() const {return desired_;}
    const stcfix::Status& remote_status() const {return remote_;}
    int leave() {
        if(!active_ && !refresh_pending_ && !uncertain_) {
            stcfix::Status observed_status;
            const int observed=client_.read_status(&observed_status);
            // No loaded plugin means this bridge has no STC state to release.
            if(observed==-ECONNREFUSED||observed==-ENOENT||observed==-ENODEV)return 0;
            if(observed)return status_=observed;
            remote_=observed_status;
            if(!remote_.active)return status_=0;
        }
        stage_=1;uncertain_=true;int rc=client_.request(false,desired_,&remote_);
        if(rc)return status_=rc;
        active_=false;uncertain_=false;refresh_pending_=true;return apply();
    }
    int set(int cookie,int value) {
        int rc=expert::validate(cookie,value);if(rc)return status_=rc;
        if(cookie==11)return leave();
        if(cookie==9){rc=leave();if(!rc)desired_={};return rc;}
        auto next=desired_;if(cookie<9)next.v[cookie]=value;
        rc=stcfix::validate(next);if(rc)return status_=rc;
        stage_=1;
        stcfix::Status observed;
        rc=client_.read_status(&observed);if(rc)return status_=rc;
        if(remote_.epoch && (remote_.epoch!=observed.epoch ||
           remote_.requested!=observed.requested || !observed.active))active_=false;
        remote_=observed;
        if(!remote_.initialized)return status_=-ENODEV;
        if(!active_ || desired_.v[0]!=next.v[0]) {
            // Disable previous expert values before requesting the next base
            // mode. The new plugin request carries the desired gamut, so the
            // effect is skipped until STC receives that actual mode.
            if(active_||uncertain_||remote_.active){rc=leave();if(rc)return rc;}
            rc=transact_color_mode_locked(next.v[0]==2?302:301,next.v[0]==2?9:7);
            if(rc)return status_=rc;
        }
        uncertain_=true;rc=client_.request(true,next,&remote_);if(rc)return status_=rc;
        desired_=next;active_=true;uncertain_=false;refresh_pending_=true;return apply();
    }
    int apply() {
        if(!refresh_pending_)return status_;
        stage_=2;
        int rc=ensure_bp_binder_transact_locked();if(rc)return status_=rc;
        if(!get_qservice_locked())return status_=-ENODEV;
        android::Parcel in,out;
        in.markForBinder(g_state.qservice);
        rc=in.writeInterfaceToken(android::String16(kQServiceDescriptor));
        if(!rc)rc=in.writeInt32(1);
        if(!rc)rc=g_state.bp_binder_transact(g_state.qservice.get(),20,in,&out,0);
        if(rc==kDeadObjectStatus)release_qservice_locked();
        if(!rc){refresh_pending_=false;stage_=0;}
        return status_=rc;
    }
    void poll() {
        if(refresh_pending_)apply();
        // Observe generation/result, never replay a write after ambiguous IPC.
        if(active_){stcfix::Status value;const int rc=client_.read_status(&value);
            if(!rc){
                if(remote_.epoch && (remote_.epoch!=value.epoch ||
                   remote_.requested!=value.requested || !value.active)){
                    active_=false;uncertain_=false;status_=-ESTALE;
                }
                remote_=value;
                if(active_&&!refresh_pending_)status_=value.last_error;
            }
            else {status_=rc;if(rc==-EPIPE)client_.disconnect();}}
    }
private:
    stcfix::ControlClient client_;
    stcfix::Values desired_{};
    stcfix::Status remote_{};
    bool active_=false,refresh_pending_=false,uncertain_=false;
    int status_=0,stage_=0;
};
StcExpertAdapter g_expert;
void poll_expert_locked(){g_expert.poll();}
int request_expert_locked(int cookie,int value){return g_expert.set(cookie,value);}
