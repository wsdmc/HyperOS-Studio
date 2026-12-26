set -e
du -h -d3 /root/oneplus13-hyperos4-work/port/devices/oneplus13 | sort -h | tail -40
du -h -d4 /root/oneplus13-hyperos4-work/tools/android-ndk-r25c | sort -h | tail -25
cat /root/oneplus13-hyperos4-work/port/local.properties
rg -n 'import (numpy|Crypto|lz4|lief|capstone)|from (numpy|Crypto|lz4|lief|capstone)|/root/oneplus|host_tools|session_evidence' /root/oneplus13-hyperos4-work/port/devices/oneplus13/entry.py /root/oneplus13-hyperos4-work/port/devices/oneplus13/run_port_modules.py
ls /usr/lib/python3/dist-packages | head -50
