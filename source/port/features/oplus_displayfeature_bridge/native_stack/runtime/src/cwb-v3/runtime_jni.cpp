#include "runtime.h"
#include "cwb_source_binding.inc"
#include "diagnostics.h"
#include <jni.h>
#include <cerrno>
#include "core/cwb_log.h"
extern "C" JNIEXPORT jint JNICALL Java_research_cwb_CwbSystemObserver_nativeInit(JNIEnv*,jclass){
 // Generated only after profile coefficients and stock raw clock/identity
 // instructions pass cwb_runtime_source_binding.py; see its build evidence.
 // This is a compiled source contract, not proof of live hardware identity.
 Op13CwbSourceBindingV2 b{sizeof(b),2,1,kCwbExactProfile,kCwbRawSourceBoottime};
 int rc=op13_cwb_runtime_bind_v2(&b);if(rc)return rc;
 // The background observer reads actual board/panel identity before changing
 // exact_profile from unknown. Java/FMQ never perform this Binder getter.
 if(kCwbRawSourceBoottime!=CWB_TRUE)return -ENODEV;
 rc=op13_cwb_runtime_observer_start_v2();
 CWB_LOG_RATE("Native attach rc=%d; identity pending on observer thread",rc);
 return rc;
}
extern "C" JNIEXPORT jint JNICALL Java_research_cwb_CwbSystemObserver_nativeObserve(JNIEnv*,jclass,jlong owner,jlong revision,jlong display,jlong time,jint on,jint fod,jint flash,jint exclusive){
 Op13CwbHostObservationV2 h{sizeof(h),2,uint64_t(owner),uint64_t(revision),uint64_t(display),time,on,fod,flash,exclusive,0,0};
 return op13_cwb_runtime_host_v2(&h);
}
extern "C" JNIEXPORT void JNICALL Java_research_cwb_CwbSystemObserver_nativeLost(JNIEnv*,jclass,jlong owner){op13_cwb_runtime_host_lost_v2(uint64_t(owner));}
extern "C" JNIEXPORT jint JNICALL Java_research_cwb_CwbSystemObserver_nativePump(JNIEnv*,jclass){return op13_cwb_runtime_pump_v2();}

extern "C" JNIEXPORT jstring JNICALL Java_research_cwb_CwbSystemObserver_nativeStatus(JNIEnv* env,jclass){
 char text[2048]{};const int rc=op13_cwb_runtime_diagnostic_v3(text,sizeof(text));
 return env->NewStringUTF(rc?"v=3 diagnostic=unavailable":text);
}
