#define _GNU_SOURCE
#include <ctype.h>
#include <errno.h>
#include <fcntl.h>
#include <limits.h>
#include <poll.h>
#include <signal.h>
#include <stddef.h>
#include <stdint.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <sys/socket.h>
#include <sys/stat.h>
#include <sys/types.h>
#include <sys/un.h>
#include <sys/wait.h>
#include <time.h>
#include <unistd.h>

#define MAX_REQUEST 128
#define MAX_WORKERS 4
#ifndef TRI_STOP_GRACE_MS
#define TRI_STOP_GRACE_MS 1000
#endif
#ifndef TRI_STOP_REAP_MS
#define TRI_STOP_REAP_MS 1000
#endif
#ifndef TRI_SOCKET_NAME
#define TRI_SOCKET_NAME "op13_tristate_actions"
#endif
#ifndef TRI_ALLOWED_UID
#define TRI_ALLOWED_UID 1000
#endif
#ifndef TRI_SHELL
#define TRI_SHELL "/system/bin/sh"
#endif
#ifndef TRI_NATIVE_DIRECTORY
#define TRI_NATIVE_DIRECTORY "/system/etc/oplus-tristate"
#endif
#ifndef TRI_DATA_DIRECTORY
#define TRI_DATA_DIRECTORY "/data/system/oplus-tristate"
#endif
#if defined(__ANDROID__) && defined(TRI_HOST_TEST)
#error "Host test authentication cannot be used in an Android build"
#endif

static volatile sig_atomic_t running = 1;
static int signal_pipe[2] = {-1, -1};
static pid_t children[MAX_WORKERS];
static unsigned active;

static void on_signal(int signo) {
    int saved_errno = errno;
    if (signo != SIGCHLD) running = 0;
    if (signal_pipe[1] >= 0) {
        char byte = 1;
        ssize_t ignored = write(signal_pipe[1], &byte, 1);
        (void)ignored;
    }
    errno = saved_errno;
}
static void reply(int fd, const char *message) {
    size_t remaining = strlen(message);
    while (remaining) {
        ssize_t count = send(fd, message, remaining, MSG_NOSIGNAL);
        if (count < 0 && errno == EINTR) continue;
        if (count <= 0) return;
        message += count;
        remaining -= (size_t)count;
    }
}
static long long monotonic_ms(void) {
    struct timespec now;
    if (clock_gettime(CLOCK_MONOTONIC, &now)) return 0;
    return (long long)now.tv_sec * 1000 + now.tv_nsec / 1000000;
}
static int request_line(int fd, char *buffer) {
    long long deadline = monotonic_ms() + 2000;
    unsigned i = 0;
    while (i < MAX_REQUEST) {
        long long remaining = deadline - monotonic_ms();
        if (!running || remaining <= 0) return -1;
        struct pollfd request = {.fd = fd, .events = POLLIN};
        int ready = poll(&request, 1, (int)remaining);
        if (ready < 0 && errno == EINTR) continue;
        if (ready <= 0 || !(request.revents & POLLIN)) return -1;
        char byte;
        ssize_t count = recv(fd, &byte, 1, MSG_DONTWAIT);
        if (count < 0 && (errno == EINTR || errno == EAGAIN)) continue;
        if (count != 1) return -1;
        if (byte == '\n') { buffer[i] = '\0'; return 0; }
        if ((unsigned char)byte < 32 || (unsigned char)byte > 126) return -1;
        buffer[i++] = byte;
    }
    return -1;
}
static int number(const char *text, unsigned limit) {
    if (!*text || strlen(text) > 6) return -1;
    unsigned value = 0;
    for (const char *p = text; *p; p++) {
        if (!isdigit((unsigned char)*p)) return -1;
        value = value * 10 + (unsigned)(*p - '0');
        if (value > limit) return -1;
    }
    return (int)value;
}
static int allowed(const char *action) {
    static const char *const actions[] = {
        "none", "silent", "vibrate", "ring", "toast", "wechat_pay", "wechat_scan", "alipay_pay", "alipay_scan",
        "torch_on", "torch_off", "turn_on_torch", "bluetooth_on", "bluetooth_off", "bluetooth_toggle",
        "record_start", "record_stop", "screen_record_start", "screen_record_stop", "screen_record_toggle", "launch_screen_recorder",
        "coloros_screenshot", "breeno_screen", "breeno_memory", "camera_secure", "video_start", "video_stop",
        "charging_enable", "charging_disable", "clash_v3_start", "clash_v3_stop", "clash_v3_toggle",
        "clash_v2_start", "clash_v2_stop", "clash_v2_toggle", "clash_meta_start", "clash_meta_stop", "clash_meta_toggle",
        "custom_script", "_probe", NULL
    };
    for (unsigned i = 0; actions[i]; i++) if (!strcmp(actions[i], action)) return 1;
    return 0;
}
static int parse(char *buffer, char **fields) {
    char *save = NULL;
    for (unsigned i = 0; i < 4; i++) {
        fields[i] = strtok_r(i == 0 ? buffer : NULL, " ", &save);
        if (!fields[i]) return -1;
    }
    if (strtok_r(NULL, " ", &save) || !allowed(fields[0])) return -1;
    if (strlen(fields[1]) != 1 || number(fields[1], 3) < 0 || number(fields[3], 999999) < 0) return -1;
    if (strcmp(fields[2], "0") && strcmp(fields[2], "10") && strcmp(fields[2], "20") && strcmp(fields[2], "30")
            && strcmp(fields[2], "11") && strcmp(fields[2], "21")) return -1;
    if (!strcmp(fields[0], "custom_script") && !strcmp(fields[1], "0") && !strcmp(fields[2], "0")) return -1;
    return 0;
}
static int peer_security(int fd, char *buffer, socklen_t *length) {
#ifdef TRI_HOST_TEST
    (void)fd;
    // Explicitly simulated contexts: host protocol tests do not test SELinux.
    const char *fixture = getenv("TRI_HOST_PEER_CONTEXT");
    if (!fixture) fixture = "u:r:system_server:s0";
    if (!strcmp(fixture, "!missing")) { errno = ENOPROTOOPT; return -1; }
    if (!strcmp(fixture, "!truncated")) { *length = 4096; errno = ERANGE; return -1; }
    if (!strcmp(fixture, "!empty")) { *length = 0; return 0; }
    if (!strcmp(fixture, "!embedded")) {
        const char invalid[] = "u:r:system_server:s0\0extra";
        if (sizeof(invalid) > *length) { errno = ERANGE; return -1; }
        memcpy(buffer, invalid, sizeof(invalid)); *length = sizeof(invalid); return 0;
    }
    size_t size = strlen(fixture) + 1;
    if (!strcmp(fixture, "!no-nul")) { fixture = "u:r:system_server:s0"; size = strlen(fixture); }
    if (size > *length) { *length = (socklen_t)size; errno = ERANGE; return -1; }
    memcpy(buffer, fixture, size); *length = (socklen_t)size;
    return 0;
#else
    return getsockopt(fd, SOL_SOCKET, SO_PEERSEC, buffer, length);
#endif
}
static const char *authorize_peer(int fd) {
    struct ucred credentials;
    socklen_t credential_size = sizeof(credentials);
    if (getsockopt(fd, SOL_SOCKET, SO_PEERCRED, &credentials, &credential_size)
            || credential_size != sizeof(credentials)
            || credentials.uid != (uid_t)TRI_ALLOWED_UID) return "ERR unauthorized peer\n";
    char context[256];
    socklen_t size = sizeof(context);
    if (peer_security(fd, context, &size))
        return errno == ERANGE ? "ERR peer context truncated\n" : "ERR peer context unavailable\n";
    if (!size || size > sizeof(context)) return "ERR peer context truncated\n";
    // Linux permits SO_PEERSEC results with or without a trailing NUL.
    if (context[size - 1] == '\0') size--;
    static const char expected[] = "u:r:system_server:s0";
    if (size != sizeof(expected) - 1 || memcmp(context, expected, sizeof(expected) - 1))
        return "ERR unauthorized peer context\n";
    return NULL;
}
static void reap(void) {
    int status;
    pid_t pid;
    while ((pid = waitpid(-1, &status, WNOHANG)) > 0) {
        for (unsigned i = 0; i < MAX_WORKERS; i++) {
            if (children[i] == pid) { children[i] = 0; if (active) active--; break; }
        }
        fprintf(stderr, "tristate-actions: worker=%ld exit=%d signal=%d\n", (long)pid,
                WIFEXITED(status) ? WEXITSTATUS(status) : -1, WIFSIGNALED(status) ? WTERMSIG(status) : 0);
    }
}
static int groups_alive(const pid_t *groups) {
    for (unsigned i = 0; i < MAX_WORKERS; i++) {
        if (groups[i] && (!kill(-groups[i], 0) || errno != ESRCH)) return 1;
    }
    return 0;
}
static void wait_for_workers(const pid_t *groups, int timeout_ms) {
    long long deadline = monotonic_ms() + timeout_ms;
    for (;;) {
        reap();
        if (!active && !groups_alive(groups)) return;
        long long remaining = deadline - monotonic_ms();
        if (remaining <= 0) return;
        struct pollfd event = {.fd = signal_pipe[0], .events = POLLIN};
        int ready = poll(&event, 1, (int)remaining);
        if (ready < 0 && errno == EINTR) continue;
        if (ready <= 0) return;
        char drained[32];
        while (read(signal_pipe[0], drained, sizeof(drained)) > 0) {}
    }
}
static void stop_workers(void) {
    // Preserve the groups after reaping a leader: its children may ignore TERM.
    // No runtime deadline is imposed on intentionally long custom scripts.
    pid_t groups[MAX_WORKERS];
    memcpy(groups, children, sizeof(groups));
    for (unsigned i = 0; i < MAX_WORKERS; i++) if (groups[i]) kill(-groups[i], SIGTERM);
    wait_for_workers(groups, TRI_STOP_GRACE_MS);
    for (unsigned i = 0; i < MAX_WORKERS; i++) if (groups[i]) kill(-groups[i], SIGKILL);
    wait_for_workers(groups, TRI_STOP_REAP_MS);
    reap();
    if (active) fprintf(stderr, "tristate-actions: %u workers still exiting after shutdown deadline\n", active);
}
static int trusted_owner(const struct stat *st) {
#ifdef TRI_HOST_TEST
    return st->st_uid == getuid() && st->st_gid == getgid();
#else
    return st->st_uid == 0 && st->st_gid == 0;
#endif
}
static int trusted_directory(const char *path, int private_data) {
    char resolved[PATH_MAX];
    if (!realpath(path, resolved) || strcmp(path, resolved)) return -1;
    int fd = open(path, O_RDONLY | O_DIRECTORY | O_CLOEXEC | O_NOFOLLOW);
    if (fd < 0) return -1;
    struct stat st;
    if (fstat(fd, &st) || !S_ISDIR(st.st_mode) || !trusted_owner(&st) || (st.st_mode & 0022)
            || (private_data && (st.st_mode & 0777) != 0700)) {
        close(fd); return -1;
    }
    return fd;
}
static int trusted_file(int directory, const char *name) {
    int fd = openat(directory, name, O_RDONLY | O_NONBLOCK | O_CLOEXEC | O_NOFOLLOW);
    if (fd < 0) return -1;
    struct stat st;
    if (fstat(fd, &st) || !S_ISREG(st.st_mode) || !trusted_owner(&st) || (st.st_mode & 0022)) {
        close(fd); errno = EPERM; return -1;
    }
    return fd;
}
static int initialize_template(int system_dir, int data_dir, const char *name) {
    int existing = trusted_file(data_dir, name);
    if (existing >= 0) { close(existing); return 0; }
    if (errno != ENOENT) return -1;
    int input = trusted_file(system_dir, name);
    if (input < 0) return -1;
    char temporary[96];
    int output = -1;
    for (unsigned attempt = 0; attempt < 32; attempt++) {
        if (snprintf(temporary, sizeof(temporary), ".%s.%ld.%u.tmp", name, (long)getpid(), attempt) >= (int)sizeof(temporary)) break;
        output = openat(data_dir, temporary, O_WRONLY | O_CREAT | O_EXCL | O_CLOEXEC | O_NOFOLLOW, 0600);
        if (output >= 0 || errno != EEXIST) break;
    }
    if (output < 0) { close(input); return -1; }
    char buffer[8192];
    int result = 0;
    for (;;) {
        ssize_t count = read(input, buffer, sizeof(buffer));
        if (count < 0 && errno == EINTR) continue;
        if (count < 0) { result = -1; break; }
        if (!count) break;
        ssize_t done = 0;
        while (done < count) {
            ssize_t written = write(output, buffer + done, (size_t)(count - done));
            if (written < 0 && errno == EINTR) continue;
            if (written <= 0) { result = -1; break; }
            done += written;
        }
        if (result) break;
    }
    if (!result && fsync(output)) result = -1;
    close(input);
    if (close(output)) result = -1;
    // Publish only a complete file and never overwrite an existing user template.
    if (!result && linkat(data_dir, temporary, data_dir, name, 0) && errno != EEXIST) result = -1;
    if (unlinkat(data_dir, temporary, 0)) result = -1;
    if (!result && fsync(data_dir)) result = -1;
    existing = trusted_file(data_dir, name);
    if (existing < 0) return -1;
    close(existing);
    return result;
}
static int initialize_native_templates(void) {
    if (mkdir(TRI_DATA_DIRECTORY, 0700) && errno != EEXIST) return -1;
    int system_dir = trusted_directory(TRI_NATIVE_DIRECTORY, 0);
    int data_dir = trusted_directory(TRI_DATA_DIRECTORY, 1);
    int result = -1;
    if (system_dir >= 0 && data_dir >= 0)
        result = initialize_template(system_dir, data_dir, "t-stage.sh")
                || initialize_template(system_dir, data_dir, "cust.sh");
    if (system_dir >= 0) close(system_dir);
    if (data_dir >= 0) close(data_dir);
    return result;
}
static int native_template_ready(const char *position) {
    int directory = trusted_directory(TRI_DATA_DIRECTORY, 1);
    if (directory < 0) return -1;
    int script = trusted_file(directory, !strcmp(position, "0") ? "cust.sh" : "t-stage.sh");
    close(directory);
    if (script < 0) return -1;
    close(script);
    return 0;
}
static int module_script(const char *module, char *script) {
#ifndef TRI_HOST_TEST
    if (strcmp(module, "/data/adb/modules/op13_tristate_native_test") && strcmp(module, TRI_NATIVE_DIRECTORY)) return -1;
#endif
    if (snprintf(script, PATH_MAX, "%s/actions.sh", module) >= PATH_MAX) return -1;
    int directory = trusted_directory(module, 0);
    if (directory < 0) return -1;
    int runner = trusted_file(directory, "actions.sh");
    close(directory);
    if (runner < 0) return -1;
    close(runner);
    return 0;
}
int main(int argc, char **argv) {
    if (argc != 2) { fprintf(stderr, "Usage: tristate-actions RUNNER_DIRECTORY\n"); return 2; }
#ifndef TRI_HOST_TEST
    if (geteuid() != 0) { fprintf(stderr, "tristate-actions: root required\n"); return 2; }
#endif
    char script[PATH_MAX];
    if (module_script(argv[1], script)) { fprintf(stderr, "tristate-actions: invalid module/scripts\n"); return 2; }
    umask(0077);
    int native_mode = !strcmp(argv[1], TRI_NATIVE_DIRECTORY);
    if (native_mode && initialize_native_templates()) {
        fprintf(stderr, "tristate-actions: invalid native template directory/files\n"); return 2;
    }
    if (pipe2(signal_pipe, O_NONBLOCK | O_CLOEXEC)) { perror("signal pipe"); return 1; }
    struct sigaction signal_action = {0};
    signal_action.sa_handler = on_signal;
    sigemptyset(&signal_action.sa_mask);
    sigaction(SIGTERM, &signal_action, NULL);
    sigaction(SIGINT, &signal_action, NULL);
    sigaction(SIGCHLD, &signal_action, NULL);
    signal(SIGPIPE, SIG_IGN);
    int listener = socket(AF_UNIX, SOCK_STREAM | SOCK_CLOEXEC | SOCK_NONBLOCK, 0);
    if (listener < 0) { perror("socket"); return 1; }
    struct sockaddr_un address = {0};
    address.sun_family = AF_UNIX;
    const char *socket_name = TRI_SOCKET_NAME;
    size_t length = strlen(socket_name);
    if (length >= sizeof(address.sun_path) - 1) { close(listener); return 2; }
    memcpy(address.sun_path + 1, socket_name, length);
    if (bind(listener, (struct sockaddr *)&address, (socklen_t)(offsetof(struct sockaddr_un, sun_path) + 1 + length))
            || listen(listener, 8)) { perror("bind/listen"); close(listener); return 1; }
    fprintf(stderr, "tristate-actions: ready socket=%s allowed_uid=%u\n", socket_name, (unsigned)TRI_ALLOWED_UID);
    struct pollfd events[] = {{.fd = listener, .events = POLLIN}, {.fd = signal_pipe[0], .events = POLLIN}};
    while (running) {
        reap();
        // The self-pipe closes the signal-before-wait race without a periodic timer.
        int ready = poll(events, 2, -1);
        if (ready < 0) { if (errno == EINTR) continue; perror("poll"); break; }
        if (events[1].revents & POLLIN) {
            char drained[32];
            while (read(signal_pipe[0], drained, sizeof(drained)) > 0) {}
            reap();
        }
        if (!running) break;
        if (events[0].revents & (POLLERR | POLLHUP | POLLNVAL)) {
            fprintf(stderr, "tristate-actions: listener became unavailable\n"); break;
        }
        if (!(events[0].revents & POLLIN)) continue;
        int client = accept4(listener, NULL, NULL, SOCK_CLOEXEC);
        if (client < 0) { if (errno == EINTR || errno == EAGAIN) continue; perror("accept"); break; }
        struct timeval timeout = {.tv_sec = 2, .tv_usec = 0};
        setsockopt(client, SOL_SOCKET, SO_SNDTIMEO, &timeout, sizeof(timeout));
        const char *authorization_error = authorize_peer(client);
        if (authorization_error) { reply(client, authorization_error); close(client); continue; }
        char buffer[MAX_REQUEST + 1], *fields[4];
        if (request_line(client, buffer) || parse(buffer, fields)) {
            reply(client, "ERR invalid request\n"); close(client); continue;
        }
        if (!strcmp(fields[0], "_probe")) { reply(client, "OK\n"); close(client); continue; }
        reap();
        if (active >= MAX_WORKERS) { reply(client, "ERR action workers busy\n"); close(client); continue; }
        // Recheck the fixed script at each request; user edits remain supported.
        if (module_script(argv[1], script)) { reply(client, "ERR invalid module/scripts\n"); close(client); continue; }
        if (native_mode && !strcmp(fields[0], "custom_script") && native_template_ready(fields[1])) {
            reply(client, "ERR invalid native template\n"); close(client); continue;
        }
        pid_t child = fork();
        if (child < 0) { reply(client, "ERR fork failed\n"); close(client); continue; }
        if (child == 0) {
            setpgid(0, 0);
            close(listener);
            close(client);
            signal(SIGTERM, SIG_DFL);
            signal(SIGINT, SIG_DFL);
            signal(SIGCHLD, SIG_DFL);
            close(signal_pipe[0]);
            close(signal_pipe[1]);
            char *const args[] = {(char *)TRI_SHELL, script, fields[0], fields[1], fields[2], fields[3], NULL};
            char *const environment[] = {
                native_mode ? "PATH=/system/bin:/system/xbin:/vendor/bin"
                            : "PATH=/system/bin:/system/xbin:/data/adb/ksu/bin:/data/adb/magisk:/vendor/bin",
                "LANG=C", NULL};
#ifdef TRI_HOST_TEST
            execv(TRI_SHELL, args);
#else
            execve(TRI_SHELL, args, environment);
#endif
            (void)environment;
            perror("exec actions.sh");
            _exit(127);
        }
        setpgid(child, child);
        for (unsigned i = 0; i < MAX_WORKERS; i++) if (!children[i]) { children[i] = child; active++; break; }
        fprintf(stderr, "tristate-actions: accepted worker=%ld action=%s position=%s gesture=%s user=%s\n",
                (long)child, fields[0], fields[1], fields[2], fields[3]);
        reply(client, "OK\n");
        close(client);
    }
    close(listener);
    stop_workers();
    signal(SIGTERM, SIG_DFL);
    signal(SIGINT, SIG_DFL);
    signal(SIGCHLD, SIG_DFL);
    close(signal_pipe[0]);
    close(signal_pipe[1]);
    fprintf(stderr, "tristate-actions: stopped\n");
    return 0;
}
