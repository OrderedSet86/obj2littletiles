package com.orderedset.obj2lt;

import static org.junit.Assert.assertArrayEquals;
import static org.junit.Assert.assertEquals;
import static org.junit.Assert.assertFalse;
import static org.junit.Assert.assertThrows;
import static org.junit.Assert.assertTrue;

import java.io.File;
import java.io.IOException;
import java.nio.file.FileAlreadyExistsException;
import java.nio.file.Files;
import java.nio.file.Path;

import net.minecraft.nbt.CompressedStreamTools;
import net.minecraft.nbt.NBTTagCompound;

import org.junit.Rule;
import org.junit.Test;
import org.junit.rules.TemporaryFolder;

public class SchematicFileTest {

    @Rule
    public TemporaryFolder folder = new TemporaryFolder();

    @Test
    public void indexRunsXThenZThenY() {
        SchematicFile schematic = new SchematicFile(2, 3, 4);
        schematic.setBlock(1, 0, 0, "a", 1);
        schematic.setBlock(0, 0, 1, "a", 2);
        schematic.setBlock(0, 1, 0, "a", 3);
        schematic.setBlock(1, 2, 3, "a", 4);

        NBTTagCompound tag = schematic.toNBT();
        assertEquals(2, tag.getShort("Width"));
        assertEquals(3, tag.getShort("Height"));
        assertEquals(4, tag.getShort("Length"));
        byte[] metadata = tag.getByteArray("Data");
        assertEquals(24, metadata.length);
        assertEquals(1, metadata[1]);
        assertEquals(2, metadata[2]);
        assertEquals(3, metadata[8]);
        assertEquals(4, metadata[23]);
    }

    @Test
    public void lowValuesDontNeedTheOptionalArrays() {
        SchematicFile schematic = new SchematicFile(3, 1, 1);
        schematic.setBlock(0, 0, 0, "a", 0);
        schematic.setBlock(1, 0, 0, "b", 255);

        NBTTagCompound tag = schematic.toNBT();
        assertArrayEquals(new byte[] { 1, 2, 0 }, tag.getByteArray("Blocks"));
        assertArrayEquals(new byte[] { 0, (byte) 255, 0 }, tag.getByteArray("Data"));
        assertFalse(tag.hasKey("AddBlocks"));
        assertFalse(tag.hasKey("SchematicaDataHigh"));
    }

    @Test
    public void idsOver255GoToTheNibbles() {
        // the odd count checks the last, half-used byte of AddBlocks
        int count = SchematicFile.MAX_BLOCK_ID;
        SchematicFile schematic = new SchematicFile(count, 1, 1);
        for (int x = 0; x < count; x++) schematic.setBlock(x, 0, 0, "block" + x, 0);

        NBTTagCompound tag = schematic.toNBT();
        byte[] low = tag.getByteArray("Blocks");
        byte[] high = tag.getByteArray("AddBlocks");
        assertEquals((count + 1) / 2, high.length);
        for (int x = 0; x < count; x++) {
            int nibble = (x & 1) == 0 ? high[x / 2] >> 4 & 0xF : high[x / 2] & 0xF;
            int id = low[x] & 0xFF | nibble << 8;
            assertEquals(
                id,
                tag.getCompoundTag("SchematicaMapping")
                    .getShort("block" + x));
            assertEquals(x + 1, id);
            assertFalse(schematic.isAir(x, 0, 0));
        }

        assertThrows(IllegalArgumentException.class, () -> schematic.setBlock(0, 0, 0, "one too many", 0));
    }

    @Test
    public void aSecondWriteReplacesBothHalvesOfAnId() {
        SchematicFile schematic = new SchematicFile(300, 1, 1);
        for (int x = 0; x < 300; x++) schematic.setBlock(x, 0, 0, "block" + x, 0);
        schematic.setBlock(298, 0, 0, "block0", 0);

        byte[] high = schematic.toNBT()
            .getByteArray("AddBlocks");
        assertEquals(0x01, high[149]);
    }

    @Test
    public void metadataOver255GoesToTheHighArray() {
        SchematicFile schematic = new SchematicFile(2, 1, 1);
        schematic.setBlock(0, 0, 0, "a", 7);
        schematic.setBlock(1, 0, 0, "a", 0xABCD);

        NBTTagCompound tag = schematic.toNBT();
        assertArrayEquals(new byte[] { 7, (byte) 0xCD }, tag.getByteArray("Data"));
        assertArrayEquals(new byte[] { 0, (byte) 0xAB }, tag.getByteArray("SchematicaDataHigh"));
    }

    @Test
    public void rejectsASizeOutsideTheFormat() {
        assertThrows(IllegalArgumentException.class, () -> new SchematicFile(0, 1, 1));
        assertThrows(IllegalArgumentException.class, () -> new SchematicFile(1, 257, 1));
        assertThrows(IllegalArgumentException.class, () -> new SchematicFile(32768, 1, 1));
        assertThrows(IllegalArgumentException.class, () -> new SchematicFile(1, 1, 32768));
        // 32767 * 256 * 32767 overflows an int
        assertThrows(IllegalArgumentException.class, () -> new SchematicFile(32767, 256, 32767));
    }

    @Test
    public void rejectsABlockOutsideTheSize() {
        SchematicFile schematic = new SchematicFile(2, 2, 2);
        // without the check, x = 2 would wrap into the next row
        assertThrows(IllegalArgumentException.class, () -> schematic.setBlock(2, 0, 0, "a", 0));
        assertThrows(IllegalArgumentException.class, () -> schematic.setBlock(0, -1, 0, "a", 0));
        assertTrue(schematic.isAir(0, 0, 1));
    }

    @Test
    public void writesACompressedFileAndKeepsAnExistingFile() throws IOException {
        SchematicFile schematic = new SchematicFile(1, 1, 1);
        schematic.setBlock(0, 0, 0, "a", 0);
        File file = new File(folder.getRoot(), "a.schematic");
        Path path = file.toPath();

        schematic.write(path);
        byte[] written = Files.readAllBytes(path);
        assertEquals(
            "Alpha",
            CompressedStreamTools.readCompressed(Files.newInputStream(path))
                .getString("Materials"));

        assertThrows(FileAlreadyExistsException.class, () -> schematic.write(path));
        assertArrayEquals(written, Files.readAllBytes(path));
    }
}
