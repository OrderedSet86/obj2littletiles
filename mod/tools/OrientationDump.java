import java.lang.reflect.Method;

import org.joml.Matrix3f;

/**
 * Dumps LittleTiles' 24 cube orientations so the table can be checked in rather than
 * discovered at runtime.
 *
 * `LittleTileCutoutInfo.orientation` is an index into `OrientationMapper.ORIENTATIONS`, a list
 * built at class-init by a `rotateX/rotateY/rotateZ` triple loop and assigned ids in first-seen
 * order. Those ids are an artefact of that loop, they are undocumented, and the class lives in a
 * `client.` package — so neither the converter nor the dedicated server should be calling it.
 * Instead this dumps the mapping once, offline, and the result is checked in twice: as
 * `Orientation.TABLE` on the Java side and as `obj2lt.orientations` on the Python side.
 *
 * OrientationMapper's only dependencies are the JDK and JOML, so this needs no Minecraft:
 *
 *   JOML=$(find ~/.gradle/caches -name 'joml-1.10.8.jar' | head -1)
 *   LT=$(find ~/.gradle/caches -name 'LittleTiles-1.6.31-dev.jar' | head -1)
 *   javac -cp "$JOML" -d /tmp/odump tools/OrientationDump.java
 *   java  -cp "/tmp/odump:$JOML:$LT" OrientationDump
 *
 * Reflection rather than a direct call so this compiles against JOML alone, and so the same
 * class can be pointed at any LittleTiles jar to confirm the ids have not moved between
 * versions.
 *
 * Output is one line per id: `id m00 m01 m02 m10 m11 m12 m20 m21 m22`, row-major.
 */
public final class OrientationDump {

    private static final String MAPPER = "com.creativemd.littletiles.client.util3d.OrientationMapper";

    public static void main(String[] args) throws Exception {
        Class<?> mapper = Class.forName(MAPPER);
        Method fromId = mapper.getMethod("fromId", int.class);
        Method toId = mapper.getMethod("toId", Matrix3f.class);

        for (int id = 0; id < 24; id++) {
            Matrix3f m = (Matrix3f) fromId.invoke(null, id);

            // Round-trip through toId as a self-check: if these ever disagree, the list is not a
            // bijection and the whole scheme of carrying a static table is unsound.
            int back = (Integer) toId.invoke(null, m);
            if (back != id) {
                throw new IllegalStateException("toId(fromId(" + id + ")) == " + back);
            }

            // JOML's mNM is column N, row M, so the row-major read transposes the field order.
            // Round to int rather than printing the floats: 1.6.31 leaves negative zeros in the
            // matrices where 1.6.37's snapToCubeOrientation cleans them up, and "-0" versus "0"
            // is the *only* difference between the two versions' tables.
            System.out.printf(
                "%d %d %d %d %d %d %d %d %d %d%n",
                id,
                Math.round(m.m00),
                Math.round(m.m10),
                Math.round(m.m20),
                Math.round(m.m01),
                Math.round(m.m11),
                Math.round(m.m21),
                Math.round(m.m02),
                Math.round(m.m12),
                Math.round(m.m22));
        }
    }
}
