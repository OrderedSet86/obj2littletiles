package com.orderedset.obj2lt;

import java.io.BufferedReader;
import java.io.File;
import java.io.FileReader;
import java.io.IOException;
import java.util.ArrayList;
import java.util.List;

/**
 * A CSV list of model placements, for building a whole scene in one command.
 *
 * <pre>
 * # model,x,y,z[,rx,ry,rz]
 * statue_base,120,64,-340
 * statue_body,120,68,-340,0,90,0
 * </pre>
 *
 * Blank lines and lines starting with {@code #} are ignored. Coordinates are the block
 * the model's minimum corner lands on, matching {@code /ltimport place}.
 *
 * Rotations may be any angle and are snapped to the nearest quarter turn, so a manifest
 * generated from a real engine's transforms can be used as-is; how far anything had to
 * move is reported. The automatic player-facing yaw is deliberately not applied here,
 * since a scene's orientation comes from the manifest rather than from where the player
 * happens to stand.
 */
public class Manifest {

    public static final String EXTENSION = ".csv";

    public static class Entry {

        public final String model;
        public final int x, y, z;
        public final Rotation rotation;
        public final int line;

        Entry(String model, int x, int y, int z, Rotation rotation, int line) {
            this.model = model;
            this.x = x;
            this.y = y;
            this.z = z;
            this.rotation = rotation;
            this.line = line;
        }
    }

    /** Snapping below this is not worth mentioning; it is just float noise. */
    private static final double SNAP_WARN_DEGREES = 1.0;

    public final List<Entry> entries = new ArrayList<Entry>();
    public final List<String> problems = new ArrayList<String>();

    /** How many entries had a rotation snapped to a quarter turn, and by how much. */
    public int snapped;
    public double worstSnap;

    public static Manifest read(String name) throws IOException {
        if (name.contains("/") || name.contains("\\") || name.contains("..")) {
            throw new IOException("invalid manifest name: " + name);
        }

        File file = new File(Obj2LT.modelDir, name.endsWith(EXTENSION) ? name : name + EXTENSION);
        if (!file.isFile()) throw new IOException("no such manifest: " + file.getName());

        Manifest manifest = new Manifest();
        BufferedReader reader = new BufferedReader(new FileReader(file));
        try {
            String line;
            int number = 0;
            while ((line = reader.readLine()) != null) {
                number++;
                String trimmed = line.trim();
                if (trimmed.isEmpty() || trimmed.startsWith("#")) continue;

                String[] fields = trimmed.split("\\s*,\\s*");
                if (fields.length < 4) {
                    manifest.problems
                        .add("line " + number + ": expected model,x,y,z but got " + fields.length + " field(s)");
                    continue;
                }

                try {
                    Rotation rotation = Rotation.NONE;
                    if (fields.length >= 7) {
                        double rx = Double.parseDouble(fields[4]);
                        double ry = Double.parseDouble(fields[5]);
                        double rz = Double.parseDouble(fields[6]);

                        // Snap rather than reject: manifests generated from a real engine's
                        // transforms carry whatever angles the scene had, and an off-axis
                        // rotation cannot be represented on the 1/16 grid anyway.
                        rotation = Rotation.snapped(rx, ry, rz);

                        double error = Rotation.snapError(rx, ry, rz);
                        if (error > SNAP_WARN_DEGREES) {
                            manifest.snapped++;
                            manifest.worstSnap = Math.max(manifest.worstSnap, error);
                        }
                    }

                    manifest.entries.add(
                        new Entry(
                            fields[0],
                            Integer.parseInt(fields[1]),
                            Integer.parseInt(fields[2]),
                            Integer.parseInt(fields[3]),
                            rotation,
                            number));
                } catch (IllegalArgumentException e) {
                    manifest.problems.add("line " + number + ": " + e.getMessage());
                }
            }
        } finally {
            reader.close();
        }
        return manifest;
    }
}
