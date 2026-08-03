
plugins {
    id("com.gtnewhorizons.gtnhconvention")
}

// Opt-in heap overrides for the dev runtimes. Unset by default, so `runClient` and `runServer`
// come up on RetroFuturaGradle's own 6 GB and 4 GB -- fine for the ordinary case of importing a
// model and looking at it.
//
// They exist because a *large* import is a different problem: a placed LittleTiles tile costs
// roughly 2.8 KB resident once it is a real tile entity in a loaded chunk, so a build of a few
// million tiles dies on `GC overhead limit exceeded`. Set them in gradle.properties when you
// need them:
//
//   obj2lt.serverHeap = 24G
//   obj2lt.clientHeap = 32G
//
// `doFirst`, not a plain assignment: RFG configures its own run tasks after this file is
// evaluated, so setting maxHeapSize directly here is silently overwritten and the JVM still
// comes up on the default. doFirst runs after all configuration and before JavaExec builds its
// command line, which is the one window where this sticks. Verify with
// `ps -o args= -p <pid> | grep -o '\-Xmx[0-9]*[GM]'` -- not by trusting the build script.
(findProperty("obj2lt.serverHeap") as String?)?.let { heap ->
    tasks.named<JavaExec>("runServer") { doFirst { maxHeapSize = heap } }
}
(findProperty("obj2lt.clientHeap") as String?)?.let { heap ->
    tasks.named<JavaExec>("runClient") { doFirst { maxHeapSize = heap } }
}
