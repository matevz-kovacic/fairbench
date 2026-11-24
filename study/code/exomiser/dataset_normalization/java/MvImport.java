import org.h2.mvstore.MVMap;
import org.h2.mvstore.MVStore;
import java.io.*;

/**
 * Rebuild the random-walk matrix store from the neutral intermediate under the pinned 2.2.224 engine,
 * which writes MVStore format 3. Map names and value types match what OffHeapDataMatrix opens:
 * "columns" as Integer -> float[] and "gene_id_row_index" as Integer -> Integer.
 * args: <intermediate> <targetMv>
 */
public class MvImport {
    public static void main(String[] args) throws Exception {
        MVStore store = new MVStore.Builder().fileName(args[1]).open();
        try (DataInputStream in = new DataInputStream(new BufferedInputStream(new FileInputStream(args[0]), 1 << 22))) {
            MVMap<Integer, float[]> columns = store.openMap("columns");
            int columnCount = in.readInt();
            long floats = 0;
            for (int i = 0; i < columnCount; i++) {
                int key = in.readInt();
                float[] value = new float[in.readInt()];
                for (int j = 0; j < value.length; j++) value[j] = in.readFloat();
                columns.put(key, value);
                floats += value.length;
                if ((i & 1023) == 1023) store.commit();
            }

            MVMap<Integer, Integer> index = store.openMap("gene_id_row_index");
            int indexCount = in.readInt();
            for (int i = 0; i < indexCount; i++) index.put(in.readInt(), in.readInt());

            store.commit();
            System.out.println("imported columns=" + columnCount + " floats=" + floats + " index=" + indexCount);
        } finally {
            store.close();
        }
    }
}
