import org.h2.mvstore.MVMap;
import org.h2.mvstore.MVStore;
import java.security.MessageDigest;
import java.util.ArrayList;
import java.util.Collections;
import java.util.List;
import java.util.HashSet;
import java.util.Arrays;

/**
 * Digest a random-walk matrix store at the bit level: keys in sorted order, each float as its raw
 * IEEE-754 bits. Run under either engine; identical digests prove the conversion preserved every value.
 */
public class MvDigest {
    public static void main(String[] args) throws Exception {
        MVStore store = new MVStore.Builder().fileName(args[0]).readOnly().open();
        MessageDigest sha = MessageDigest.getInstance("SHA-256");
        byte[] four = new byte[4];
        long floats = 0;

        if (!store.getMapNames().equals(new HashSet<String>(Arrays.asList("columns", "gene_id_row_index")))) {
            throw new IllegalStateException("Unexpected matrix map set: " + store.getMapNames());
        }

        MVMap<Integer, float[]> columns = store.openMap("columns");
        List<Integer> keys = new ArrayList<>(columns.keySet());
        Collections.sort(keys);
        for (Integer key : keys) {
            putInt(sha, four, key);
            float[] value = columns.get(key);
            if (value.length != keys.size()) throw new IllegalStateException("Nonsquare matrix");
            putInt(sha, four, value.length);
            for (float f : value) {
                if (!Float.isFinite(f)) throw new IllegalStateException("Nonfinite network value");
                putInt(sha, four, Float.floatToRawIntBits(f));
                floats++;
            }
        }

        MVMap<Integer, Integer> index = store.openMap("gene_id_row_index");
        List<Integer> indexKeys = new ArrayList<>(index.keySet());
        Collections.sort(indexKeys);
        if (!indexKeys.equals(keys) || new HashSet<Integer>(index.values()).size() != keys.size()) {
            throw new IllegalStateException("Gene index is not a bijection over matrix rows");
        }
        for (Integer key : indexKeys) {
            if (index.get(key) < 0 || index.get(key) >= keys.size()) throw new IllegalStateException("Gene index outside matrix");
            putInt(sha, four, key);
            putInt(sha, four, index.get(key));
        }
        store.close();

        StringBuilder hex = new StringBuilder();
        for (byte b : sha.digest()) hex.append(String.format("%02x", b));
        System.out.println("columns=" + keys.size() + " floats=" + floats + " index=" + indexKeys.size()
                + " bitDigest=" + hex);
    }

    private static void putInt(MessageDigest sha, byte[] buffer, int value) {
        buffer[0] = (byte) (value >>> 24); buffer[1] = (byte) (value >>> 16);
        buffer[2] = (byte) (value >>> 8);  buffer[3] = (byte) value;
        sha.update(buffer);
    }
}
