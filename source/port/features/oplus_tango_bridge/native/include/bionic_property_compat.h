#pragma once
#include <sys/system_properties.h>
// r25c's public NDK header omits these stable Bionic entry points while its
// static libc exports them. Match the AOSP bionic/system_property_api.cpp ABI.
extern "C" uint32_t __system_property_serial(const prop_info* pi);
extern "C" uint32_t __system_property_area_serial(void);
extern "C" int __system_property_update(prop_info* pi,const char* value,unsigned int value_length);
// Used solely by the separately built fixture driver, never production code.
extern "C" int __system_property_add(const char* name,unsigned int name_length,const char* value,unsigned int value_length);
