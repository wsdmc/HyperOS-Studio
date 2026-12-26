# Source provenance and licenses

The local property_info_parser.cpp and
include/property_info_parser/property_info_parser.h are unchanged copies of
AOSP android16-release libpropertyinfoparser and retain Apache-2.0 notices:

```text
https://raw.githubusercontent.com/aosp-mirror/platform_system_core/android16-release/property_service/libpropertyinfoparser/property_info_parser.cpp
https://raw.githubusercontent.com/aosp-mirror/platform_system_core/android16-release/property_service/libpropertyinfoparser/include/property_info_parser/property_info_parser.h
```

Read-only layout guards and compatibility declarations were checked against
AOSP Bionic android16-release; these files are evidence under the original
research `tango-postfs-native/aosp` directory and are not linked into the helper:

```text
https://raw.githubusercontent.com/aosp-mirror/platform_bionic/android16-release/libc/system_properties/include/system_properties/prop_area.h
https://raw.githubusercontent.com/aosp-mirror/platform_bionic/android16-release/libc/system_properties/include/system_properties/prop_info.h
https://raw.githubusercontent.com/aosp-mirror/platform_bionic/android16-release/libc/system_properties/system_properties.cpp
https://raw.githubusercontent.com/aosp-mirror/platform_bionic/android16-release/libc/bionic/system_property_api.cpp
https://raw.githubusercontent.com/aosp-mirror/platform_system_core/android16-release/init/property_service.cpp
```

All mutation functions are supplied by the selected Android NDK static
libc.a, not reimplemented in this project. NDK r25c exposes those symbols
but omits some declarations in its public header, so bionic_property_compat.h
declares their established C ABI. Bionic's applicable source notices remain
in the downloaded evidence files and NDK distributions.

The original five keys, directory modes, binfmt bytes/interpreter/flags, and
fallback service name are from the user-selected local reference archive:
`C:\Users\a1510\Downloads\一加13-hyperos-tango转译.zip`.
That archive has only module.prop, post-fs-data.sh and service.sh and does
not supply a translator binary or SELinux policy. The OPPO8E archive is not
used for this implementation.

tango_postfs.cpp and build.py are original fixed-purpose implementation
under their stated Apache-2.0 license. No third-party resetprop source,
library, command or runtime dependency is incorporated.
