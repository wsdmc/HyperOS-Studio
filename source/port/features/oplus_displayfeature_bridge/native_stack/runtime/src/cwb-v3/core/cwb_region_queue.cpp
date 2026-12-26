#include "cwb_region_queue.h"
#include "cwb_lux_filter.h"
#include "cwb_screenoff.h"
#include "../diagnostics.h"
#include <cerrno>
#include <cmath>
#include <climits>
namespace cwb {
namespace {
int ratio(const Sample& s,const RawLightMetadata& e,float* out){
    // C17 matchRatio float numerator/denominator, profile has no 7-entry arrays.
    const float ns=e.period_ms*1000000.0f;
    if(!std::isfinite(ns)||ns<1||double(ns)>INT32_MAX)return -ERANGE;
    int64_t period=static_cast<int32_t>(ns),delay=-5146450;
    if(period>10000000&&period<12000000)delay=5550000;
    else if(period>15000000&&period<17000000){
        const auto duration=s.end_ns-s.start_ns;
        if(duration>15000000&&duration<17000000){period=8333333;delay=-830000;}
        else period=8333300;
    }
    const __int128 begin=__int128(s.start_ns)+delay,end=__int128(s.end_ns)+delay;
    const __int128 stop=__int128(e.timestamp_ns)+period;
    if(begin<0||end>INT64_MAX||stop>INT64_MAX)return -ERANGE;
    const auto lo=begin>e.timestamp_ns?begin:e.timestamp_ns;
    const auto hi=end<stop?end:stop;
    *out=hi>lo?float(hi-lo)/float(period):0.0f;return 0;
}
}
void RegionQueue::invalidate(){
    epoch_=0;raw_count_=shot_count_=0;last_raw_ns_=last_shot_ns_=0;
    last_written_=0;has_output_=false;calibration_={};output_={};
    cct_enabled_=false;screen_off_=false;cct_history_.reset();
}
int RegionQueue::reset(uint64_t epoch,const Calibration& c,bool cct_enabled){
    invalidate();if(!epoch||!c.valid)return -EINVAL;
    for(const auto& row:c.white)for(auto x:row)if(!std::isfinite(x)||x<=0)return -ERANGE;
    epoch_=epoch;calibration_=c;cct_enabled_=cct_enabled;return 0;
}
int RegionQueue::record_written(uint64_t epoch,uint16_t sequence,const Sample& s){
    if(!epoch_||epoch!=epoch_)return -ESTALE;
    if(screen_off_)return -EHOSTDOWN;
    if(!sequence||sequence==65535)return -EINVAL;
    if(s.start_ns<=0||s.end_ns<=s.start_ns||s.loading<0)return -EPROTO;
    if(s.flags&~kKnownSampleFlags)return -EOPNOTSUPP;
    for(auto x:s.rgb)if(x<0||x>255)return -ERANGE;
    if(s.end_ns<=last_shot_ns_)return -EALREADY;
    if(sequence<=last_written_)return -ESTALE; // restart epoch before rollover
    if(shot_count_==shots_.size()){
        for(size_t i=1;i<shot_count_;++i)shots_[i-1]=shots_[i];
        --shot_count_;
    }
    shots_[shot_count_++]={sequence,s};last_written_=sequence;last_shot_ns_=s.end_ns;return 0;
}
int RegionQueue::process_group(const Shot& s,RegionOutput* next){
    std::array<RawLightMetadata,20> pending{};
    std::array<PendingLuxEvent,20> scores{};
    size_t count=0,last_index=0;bool threshold=false;
    for(size_t i=0;i<raw_count_;++i)if(raw_[i].sequence==s.sequence){
        pending[count]=raw_[i];scores[count].raw_clear=raw_[i].channel[3];
        int rc=ratio(s.value,raw_[i],&scores[count].match_ratio);if(rc)return rc;
        threshold=threshold||int64_t(double(scores[count].match_ratio)*10000)>=6000;
        last_index=i;++count;
    }
    if(!count)return -ENOENT;
    cwb_diag_add(CWB_D_SEQUENCE_MATCH);
    // Original deque.erase(begin,last_matching_iterator) retains the final raw.
    // Sequence-contiguous input is required; this also drops older unmatched raw.
    for(size_t i=last_index;i<raw_count_;++i)raw_[i-last_index]=raw_[i];
    raw_count_-=last_index;
    if(!threshold)return -ENODATA;
    size_t selected=0;int rc=select_pending_lux(scores.data(),count,&selected);if(rc)return rc;
    // Threshold is an ANY-event gate. Preserve all same-sequence candidates for
    // the first-local-peak selection; do not discard scores below 0.6 here.
    long double channels[4];for(unsigned i=0;i<4;++i)channels[i]=pending[selected].channel[i];
    Result result;rc=compensate(pending[selected].brightness,s.value,calibration_,channels,&result);if(rc)return rc;
    cwb_diag_add(CWB_D_COMPENSATED);
    // C17 luxEventFilterLocked calls compensation (including CCT history)
    // BEFORE deciding whether to keep the new lux. Do not roll this back.
    CctOutput cct;rc=update_cct_v21(cct_enabled_,pending[selected].brightness,
                                  s.value,calibration_,result,&cct_history_,&cct);if(rc)return rc;
    LuxFilterDecision decision;
    rc=filter_pending_lux(scores.data(),count,selected,float(result.lux),has_output_,
                          float(output_.corrected.lux),&decision);
    if(rc)return rc;
    if(!decision.accepted)return -EAGAIN;
    *next={pending[selected],result,scores[selected].match_ratio,s.sequence,false,s.value,cct};return 0;
}
int RegionQueue::process(uint64_t epoch,const RawLightMetadata& e,RegionOutput* out){
    if(!out)return -EINVAL;
    *out={};
    if(!epoch_||epoch!=epoch_)return -ESTALE;
    if(e.timestamp_ns<=last_raw_ns_)return -EALREADY;
    // Decoder + owner provenance is required. Recheck fields used in arithmetic.
    if(e.timestamp_ns<=0||!std::isfinite(e.period_ms)||e.period_ms<=0||e.mode>3||
       e.brightness>4094||!std::isfinite(e.hall))return -ERANGE;
    for(auto x:e.channel)if(!std::isfinite(x)||x<0)return -ERANGE;
    if(e.dc||(e.mode&2)||e.factory||e.hall!=0){
        // No inferred SF/DC/factory equations. Owner must reset for re-entry.
        invalidate();return -EOPNOTSUPP;
    }
    if(e.brightness<2){
        // process() folds brightness1 to0 before the region handler. A latest
        // or force flag satisfies this non-factory subset of packed>=65536.
        // Conservative local suspension begins on the first off observation;
        // an external owner still has to cancel actual screenshot work.
        screen_off_=true;raw_count_=shot_count_=0;last_shot_ns_=0;
        last_raw_ns_=e.timestamp_ns;
        if(!e.latest&&!e.force_report)return -EAGAIN;
        long double channels[4];for(unsigned i=0;i<4;++i)channels[i]=e.channel[i];
        Result result;int rc=compensate_screenoff_v21(calibration_,channels,&result);
        if(rc)return rc;
        Sample black;CctOutput cct;
        rc=update_cct_v21(cct_enabled_,0,black,calibration_,result,&cct_history_,&cct);
        if(rc)return rc;
        // No overlap/lux rejection for this branch; it replaces channel-last.
        output_={e,result,1.0f,0,false,black,cct};has_output_=true;
        *out=output_;return 0;
    }
    if(screen_off_){
        // Fresh calibration/worker ownership is required before screen-on
        // re-entry. Do not reuse an off output or an in-flight old capture.
        invalidate();return -EOPNOTSUPP;
    }
    last_raw_ns_=e.timestamp_ns;
    if(e.force_report){
        if(has_output_){*out=output_;out->reused=true;cwb_diag_add(CWB_D_REUSED);return 0;}
        // C17 0x7d0ac -> 0x7d254 -> 0x7d13c: no channel-last yet,
        // use the latest recorded screenshot without sequence/overlap filtering.
        // This does not consume the screenshot or append this raw to pending.
        if(!shot_count_)return -ENODATA;
        const auto& latest=shots_[shot_count_-1];
        long double channels[4];for(unsigned i=0;i<4;++i)channels[i]=e.channel[i];
        Result result;int rc=compensate(e.brightness,latest.value,calibration_,channels,&result);
        if(rc)return rc;
        cwb_diag_add(CWB_D_FORCE_COMPENSATED);
        CctOutput cct;rc=update_cct_v21(cct_enabled_,e.brightness,latest.value,
                                      calibration_,result,&cct_history_,&cct);
        if(rc)return rc;
        output_={e,result,0.0f,latest.sequence,false,latest.value,cct,true};
        has_output_=true;*out=output_;return 0;
    }
    if(!e.sequence||e.sequence==65535)return -ENODATA;
    if(raw_count_&&e.sequence<raw_[raw_count_-1].sequence){invalidate();return -ESTALE;}
    if(raw_count_==raw_.size()){
        for(size_t i=1;i<raw_count_;++i)raw_[i-1]=raw_[i];
        --raw_count_;
    }
    raw_[raw_count_++]=e;
    if(!e.latest)return -EAGAIN;
    if(shot_count_>1){
        size_t n=0;
        for(size_t i=0;i<shot_count_;++i)if(shots_[i].sequence>=raw_[0].sequence)shots_[n++]=shots_[i];
        shot_count_=n;
    }
    int error=-ENODATA;
    for(size_t i=0;i<shot_count_;){
        RegionOutput next;const int rc=process_group(shots_[i],&next);
        if(rc==-ENOENT){++i;continue;}
        // Matching screenshot consumed even if overlap/lux filtering rejects it.
        for(size_t j=i+1;j<shot_count_;++j)shots_[j-1]=shots_[j];
        --shot_count_;
        if(!rc){output_=next;has_output_=true;error=0;}
        else if(error)error=rc;
    }
    if(has_output_){*out=output_;out->reused=error!=0;if(out->reused)cwb_diag_add(CWB_D_REUSED);return 0;}
    return error;
}
}
