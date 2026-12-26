#pragma once
#include <cstdarg>
#ifdef __ANDROID__
#include <android/log.h>
#else
#include <cstdio>
#endif

#ifndef RUNTIME_LOG_TAG
#define RUNTIME_LOG_TAG "SchedulerMode"
#endif

inline void runtimeLog(const char* format,...) {
    va_list args;va_start(args,format);
#ifdef __ANDROID__
    __android_log_vprint(ANDROID_LOG_INFO,RUNTIME_LOG_TAG,format,args);
#else
    vfprintf(stderr,format,args);fputc('\n',stderr);
#endif
    va_end(args);
}
