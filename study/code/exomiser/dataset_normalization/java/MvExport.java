import org.h2.mvstore.MVMap;
import org.h2.mvstore.MVStore;
import java.io.*;
import java.util.Map;

/**
 * Stream a format-1 random-walk matrix store to a neutral binary intermediate, run under the legacy
 * 1.4.200 engine. Floats go out as raw IEEE-754 bits via writeFloat, never through a text form, so the
 * payload is preserved exactly. args: <sourceMv> <intermediate>
 */
public class MvExport {
    public static void main(String[] args) throws Exception {
        MVStore store = new MVStore.Builder().fileName(args[0]).readOnly().open();
        try (DataOutputStream out = new DataOutputStream(new BufferedOutputStream(new FileOutputStream(args[1]), 1 << 22))) {
            MVMap<Integer, float[]> columns = store.openMap("columns");
            MVMap<Integer, Integer> index = store.openMap("gene_id_row_index");

            out.writeInt((int) columns.sizeAsLong());
            long floats = 0;
            for (Map.Entry<Integer, float[]> entry : columns.entrySet()) {
                float[] value = entry.getValue();
                out.writeInt(entry.getKey());
                out.writeInt(value.length);
                for (float f : value) out.writeFloat(f);
                floats += value.length;
            }

            out.writeInt((int) index.sizeAsLong());
            for (Map.Entry<Integer, Integer> entry : index.entrySet()) {
                out.writeInt(entry.getKey());
                out.writeInt(entry.getValue());
            }
            System.out.println("exported columns=" + columns.sizeAsLong() + " floats=" + floats
                    + " index=" + index.sizeAsLong());
        } finally {
            store.close();
        }
    }
}
