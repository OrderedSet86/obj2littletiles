package com.orderedset.obj2lt;

import java.io.BufferedReader;
import java.io.IOException;
import java.nio.charset.StandardCharsets;
import java.nio.file.Files;
import java.util.ArrayList;
import java.util.List;

import com.github.bsideup.jabel.Desugar;

/**
 * A manifest has one model placement per line, so a player can build a whole scene with one command.
 *
 * <pre>
 * # model,x,y,z[,rx,ry,rz]
 * statue_base,120,64,-340
 * statue_body,120,68,-340,0,90,0
 * </pre>
 *
 * x, y, and z are the block of the minimum corner of the model.
 */
public class Manifest {

    public static final String EXTENSION = ".csv";

    private static final double SNAP_NOISE_DEGREES = 1.0;

    public final List<Entry> entries = new ArrayList<Entry>();
    public final List<String> problems = new ArrayList<String>();

    public int noticeableSnapCount;
    public double worstSnapDegrees;

    public static Manifest read(String name) throws IOException {
        Manifest manifest = new Manifest();
        try (BufferedReader reader = Files
            .newBufferedReader(Obj2LT.findModelDirFile(name, EXTENSION, "manifest"), StandardCharsets.UTF_8)) {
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

                        // a manifest exported from the transforms of a game engine has angles between quarter turns
                        rotation = Rotation.snappedToQuarterTurns(rx, ry, rz);

                        double snapDegrees = Rotation.largestSnapErrorDegrees(rx, ry, rz);
                        if (snapDegrees > SNAP_NOISE_DEGREES) {
                            manifest.noticeableSnapCount++;
                            manifest.worstSnapDegrees = Math.max(manifest.worstSnapDegrees, snapDegrees);
                        }
                    }

                    manifest.entries.add(
                        new Entry(
                            fields[0],
                            new BlockPos(
                                Integer.parseInt(fields[1]),
                                Integer.parseInt(fields[2]),
                                Integer.parseInt(fields[3])),
                            rotation));
                } catch (IllegalArgumentException e) {
                    manifest.problems.add("line " + number + ": " + e.getMessage());
                }
            }
        }
        return manifest;
    }

    @Desugar
    public record Entry(String model, BlockPos position, Rotation rotation) {}
}
