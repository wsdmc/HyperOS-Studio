package org.op13.repairs;

import android.content.Context;
import android.content.Intent;
import android.content.ServiceConnection;
import java.util.IdentityHashMap;

/** Tracks Android dispatcher ownership, independently of service readiness. */
public final class MxBindingOwnership {
    private static final IdentityHashMap<ServiceConnection, State> owners =
            new IdentityHashMap<ServiceConnection, State>();
    private static final IdentityHashMap<ServiceConnection, Context> releasing =
            new IdentityHashMap<ServiceConnection, Context>();
    private static final IdentityHashMap<ServiceConnection, Context> unbinding =
            new IdentityHashMap<ServiceConnection, Context>();

    private MxBindingOwnership() { }

    private static final class State {
        final Context context;
        int inFlight;
        Runnable cleanupRequested;
        Thread cleanupExecutor;
        State(Context context) { this.context = context; }
    }

    public static boolean bind(Context context, Intent intent,
            ServiceConnection connection, int flags) {
        // Preserve the platform's own argument validation and exception.
        if (context == null || connection == null) {
            return context.bindService(intent, connection, flags);
        }
        State state;
        synchronized (MxBindingOwnership.class) {
            state = owners.get(connection);
            if (releasing.containsKey(connection) || unbinding.containsKey(connection)
                    || (state != null && state.cleanupRequested != null)) {
                throw new IllegalStateException("Mx connection cleanup is in progress");
            }
            if (state != null && state.context != context) {
                throw new IllegalStateException("Mx connection already owned by another Context");
            }
            if (state == null) {
                state = new State(context);
                owners.put(connection, state);
            }
            state.inFlight++;
        }
        // Context requires unbind even if the result is false. A throwing call
        // may also have created its dispatcher before IPC/argument validation;
        // retain one cleanup attempt, without swallowing either real error.
        Throwable originalFailure = null;
        try {
            return context.bindService(intent, connection, flags);
        } catch (RuntimeException failure) {
            originalFailure = failure;
            throw failure;
        } catch (Error failure) {
            originalFailure = failure;
            throw failure;
        } finally {
            Runnable deferredCleanup;
            synchronized (MxBindingOwnership.class) {
                state.inFlight--;
                deferredCleanup = state.inFlight == 0 ? state.cleanupRequested : null;
                if (deferredCleanup != null) state.cleanupExecutor = Thread.currentThread();
            }
            if (deferredCleanup != null) {
                try {
                    // Run the original owner cleanup, including its Binder
                    // callback unregister and readiness reset, after bind exits.
                    deferredCleanup.run();
                } catch (RuntimeException cleanupFailure) {
                    if (originalFailure == null) throw cleanupFailure;
                    originalFailure.addSuppressed(cleanupFailure);
                } catch (Error cleanupFailure) {
                    if (originalFailure == null) throw cleanupFailure;
                    originalFailure.addSuppressed(cleanupFailure);
                }
            }
        }
    }

    public static synchronized Context claim(ServiceConnection connection, Runnable completion) {
        State state = owners.get(connection);
        if (state == null) return null;
        // Bind completion reserves this generation for its own continuation.
        // Another clear cannot consume it and expose a new binding generation.
        if (state.cleanupExecutor != null && state.cleanupExecutor != Thread.currentThread()) return null;
        if (state.inFlight != 0) {
            // Never wait for an external bind; its callback may await clear.
            if (state.cleanupRequested == null) state.cleanupRequested = completion;
            return null;
        }
        owners.remove(connection);
        Context context = state.context;
        if (context != null) {
            // Claim before any external callback, which can reenter clear.
            releasing.put(connection, context);
        }
        return context;
    }

    public static void release(Context context, ServiceConnection connection) {
        synchronized (MxBindingOwnership.class) {
            if (context == null || releasing.get(connection) != context) {
                throw new IllegalStateException("Mx cleanup token does not own this connection");
            }
            releasing.remove(connection);
            unbinding.put(connection, context);
        }
        // Consume the token before unbind: nested release cannot repeat it.
        try {
            context.unbindService(connection);
        } finally {
            // No new bind may take ownership during an external unbind callback.
            synchronized (MxBindingOwnership.class) {
                unbinding.remove(connection);
            }
        }
    }

    public static void releaseAfterFailure(Context context, ServiceConnection connection, Throwable original) {
        try {
            release(context, connection);
        } catch (RuntimeException cleanupFailure) {
            original.addSuppressed(cleanupFailure);
        } catch (Error cleanupFailure) {
            original.addSuppressed(cleanupFailure);
        }
    }
}
