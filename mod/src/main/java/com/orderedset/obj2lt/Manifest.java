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
 * the model's minimum corner lands on, matching {@code /ltimport place}. Rotations are
 * whole quarter turns and default to none — the automatic player-facing yaw is
 * deliberately not applied here, since a scene's orientation comes from the manifest
 * rather than from where the player happens to stand.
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

    public final List<Entry> entries = new ArrayList<Entry>();
    public final List<String> problems = new ArrayList<String>();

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
                    manifest.problems.add("line " + number + ": expected model,x,y,z but got " + fields.length
                        + " field(s)");
                    continue;
                }

                try {
                    Rotation rotation = fields.length >= 7
                        ? Rotation.ofDegrees(
                            Integer.parseInt(fields[4]),
                            Integer.parseInt(fields[5]),
                            Integer.parseInt(fields[6]))
                        : Rotation.NONE;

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
