package com.android.internal.tristate.probe;

import android.net.Credentials;
import android.net.LocalSocket;
import android.net.LocalSocketAddress;
import android.system.Os;
import java.io.ByteArrayOutputStream;
import java.nio.charset.StandardCharsets;

/** Standalone app_process diagnostic. Sends only the fixed, side-effect-free probe. */
public final class TristateProbe {
    private TristateProbe() {}

    public static void main(String[] args) {
        try {
            if (args.length != 0) throw new IllegalArgumentException("No arguments supported; this tool only probes readiness");
            int original = Os.getuid();
            if (original == 0) {
                Os.setgid(1000);
                Os.setuid(1000);
            }
            if (Os.getuid() != 1000 || Os.geteuid() != 1000)
                throw new SecurityException("Launch as root or system UID 1000");
            System.out.println("tristate-probe: caller_uid=" + Os.getuid() + " original_uid=" + original);
            try (LocalSocket socket = new LocalSocket()) {
                socket.connect(new LocalSocketAddress("op13_tristate_actions", LocalSocketAddress.Namespace.ABSTRACT));
                socket.setSoTimeout(3000);
                Credentials peer = socket.getPeerCredentials();
                if (peer.getUid() != 0) throw new SecurityException("Bridge peer is not root");
                socket.getOutputStream().write("_probe 0 0 0\n".getBytes(StandardCharsets.US_ASCII));
                socket.getOutputStream().flush();
                ByteArrayOutputStream response = new ByteArrayOutputStream();
                boolean complete = false;
                for (int i = 0; i < 256; i++) {
                    int value = socket.getInputStream().read();
                    if (value == '\n') { complete = true; break; }
                    if (value < 0) break;
                    response.write(value);
                }
                String status = new String(response.toByteArray(), StandardCharsets.US_ASCII);
                if (!complete || !"OK".equals(status)) throw new IllegalStateException("Probe response: " + status);
                System.out.println("tristate-probe: OK peer_uid=0 peer_pid=" + peer.getPid());
            }
        } catch (Exception error) {
            System.err.println("tristate-probe: " + error.getClass().getSimpleName() + ": " + error.getMessage());
            System.exit(1);
        }
    }
}
