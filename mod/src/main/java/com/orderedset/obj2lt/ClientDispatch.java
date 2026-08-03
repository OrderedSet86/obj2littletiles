package com.orderedset.obj2lt;

import net.minecraft.client.Minecraft;

/**
 * Runs a task on the client thread.
 *
 * Isolated in its own class so nothing that merely *mentions* dispatching drags
 * {@link Minecraft} onto a dedicated server's classpath; only a client ever loads this.
 */
public final class ClientDispatch {

    private ClientDispatch() {}

    public static void later(Runnable task) {
        Minecraft.getMinecraft()
            .func_152344_a(task);
    }
}
