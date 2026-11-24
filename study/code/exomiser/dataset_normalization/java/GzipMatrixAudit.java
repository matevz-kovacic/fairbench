/* Unit: GzipMatrixAudit. Adapter: fully validate the historical gzip matrix/index pair.
 * Mirror the native reader's float parsing and exponential transform; reject missing rows,
 * extra columns, duplicate identifiers and indices that its loader might silently accept.
 */
import java.io.*;
import java.nio.charset.StandardCharsets;
import java.nio.file.*;
import java.security.MessageDigest;
import java.util.*;
import java.util.zip.GZIPInputStream;

public class GzipMatrixAudit {
    public static void main(String[] args) throws Exception {
        TreeMap<Integer, Integer> index = new TreeMap<>();
        try (BufferedReader input = open(args[1])) {
            String line;
            while ((line = input.readLine()) != null) {
                String[] cells = line.split("\t", -1);
                if (cells.length != 2) throw new IllegalStateException("Invalid index row");
                if (index.put(Integer.parseInt(cells[0]), Integer.parseInt(cells[1])) != null) {
                    throw new IllegalStateException("Duplicate gene index key");
                }
            }
        }
        int size = index.size();
        if (size == 0 || new HashSet<Integer>(index.values()).size() != size) {
            throw new IllegalStateException("Empty or duplicated row index");
        }
        for (int row : index.values()) {
            if (row < 0 || row >= size) throw new IllegalStateException("Index outside matrix");
        }
        MessageDigest digest = MessageDigest.getInstance("SHA-256");
        int rows = 0;
        long values = 0;
        try (BufferedReader input = open(args[0])) {
            String line;
            while ((line = input.readLine()) != null) {
                String[] cells = line.split("\t", -1);
                if (cells.length != size || rows >= size) throw new IllegalStateException("Matrix shape differs from index");
                for (String cell : cells) {
                    float value = Float.parseFloat(cell);
                    if (!Float.isFinite((float) Math.exp(value))) throw new IllegalStateException("Invalid log matrix value");
                    update(digest, Float.floatToRawIntBits(value));
                    values++;
                }
                rows++;
            }
        }
        if (rows != size) throw new IllegalStateException("Missing matrix rows");
        for (Map.Entry<Integer, Integer> entry : index.entrySet()) {
            update(digest, entry.getKey()); update(digest, entry.getValue());
        }
        System.out.println("columns=" + size + " floats=" + values + " index=" + size
            + " bitDigest=" + HexFormat.of().formatHex(digest.digest()));
    }
    private static BufferedReader open(String path) throws IOException {
        return new BufferedReader(new InputStreamReader(new GZIPInputStream(Files.newInputStream(Paths.get(path))), StandardCharsets.UTF_8), 1 << 20);
    }
    private static void update(MessageDigest digest, int value) {
        digest.update((byte)(value >>> 24)); digest.update((byte)(value >>> 16));
        digest.update((byte)(value >>> 8)); digest.update((byte)value);
    }
}
