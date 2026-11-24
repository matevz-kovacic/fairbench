import org.h2.mvstore.DataUtils;
import org.h2.mvstore.MVMap;
import org.h2.mvstore.MVStore;
import org.h2.mvstore.WriteBuffer;
import org.h2.mvstore.type.DataType;

import java.io.BufferedOutputStream;
import java.io.DataOutputStream;
import java.nio.ByteBuffer;
import java.util.Map;

/**
 * Stream a format-1 Exomiser variants store to a neutral binary intermediate, under the legacy 1.4.200
 * engine, which is the only engine that reads MVStore format 1.
 *
 * Releases up to and including 2309 ship <tag>_hg38_variants.mv.db in MVStore format 1; the pinned
 * h2-2.2.224 refuses it ("The read format 1 is smaller than the supported format 3"), so the store has
 * to be rewritten rather than read. Exomiser serialises both the key and the value as a protobuf
 * message behind a varint length -- ProtobufDataType.write is putVarInt(length) then put(bytes) -- so
 * the payload can be carried out as opaque bytes without this program knowing the schema at all. The
 * bytes that come out are the bytes that went in; the importer on the other side of the pipe parses
 * them with Exomiser's own serialisers under the pinned engine.
 *
 * Nothing is decoded here and nothing is reordered: entries leave in the store's own order.
 *
 * <b>The stream says how it ended.</b> A record count alone cannot distinguish an export that finished
 * from one whose process was killed, because to the consumer both end in end-of-file. So a completed
 * export writes a terminator -- a negative key length -- followed by its
 * own record count, and an export that did not deliver what its mode asked for writes no terminator and
 * exits non-zero. The consumer refuses a stream without one.
 *
 * <b>Completeness is a mode, not an inference.</b> In full mode every declared entry must be exported;
 * in shard mode a bounded count is exported deliberately and the consumer is told the figure is an
 * estimate. The modes are named on the command line so that neither can be mistaken for the other by
 * whoever reads the log.
 *
 * Usage: java RawAlleleExport &lt;variants.mv.db&gt; full
 *        java RawAlleleExport &lt;variants.mv.db&gt; shard &lt;entry limit&gt;
 */
public class RawAlleleExport {

    /** Version the pipe format; allele sequences can exceed the old unsigned-short length limit. */
    static final int STREAM_MAGIC = 0x414C4C32; // ALL2
    static final int TERMINATOR = -1;

    /** Reads and writes exactly what ProtobufDataType does, without knowing which message it is. */
    static final class OpaqueProto implements DataType {

        @Override
        public int compare(Object a, Object b) {
            throw new UnsupportedOperationException("a sequential export never orders keys");
        }

        @Override
        public int getMemory(Object obj) {
            return ((byte[]) obj).length + 8;
        }

        @Override
        public void write(WriteBuffer buff, Object obj) {
            byte[] bytes = (byte[]) obj;
            buff.putVarInt(bytes.length).put(bytes);
        }

        @Override
        public void write(WriteBuffer buff, Object[] obj, int len, boolean key) {
            for (int i = 0; i < len; i++) {
                write(buff, obj[i]);
            }
        }

        @Override
        public Object read(ByteBuffer buff) {
            byte[] bytes = new byte[DataUtils.readVarInt(buff)];
            buff.get(bytes);

            return bytes;
        }

        @Override
        public void read(ByteBuffer buff, Object[] obj, int len, boolean key) {
            for (int i = 0; i < len; i++) {
                obj[i] = read(buff);
            }
        }
    }

    public static void main(String[] args) throws Exception {
        if (args.length < 2) {
            System.err.println("usage: java RawAlleleExport <variants.mv.db> full"
                    + " | java RawAlleleExport <variants.mv.db> shard <entry limit>");
            System.exit(2);
        }

        String file = args[0];
        boolean full = full(args[1], args.length);
        MVStore store = new MVStore.Builder().fileName(file).readOnly().open();
        OpaqueProto opaque = new OpaqueProto();
        MVMap<byte[], byte[]> alleles = store.openMap("alleles",
                new MVMap.Builder<byte[], byte[]>().keyType(opaque).valueType(opaque));

        long declared = alleles.sizeAsLong();
        long asked = full ? declared : Math.min(Long.parseLong(args[2]), declared);
        System.err.println("alleles " + declared + ", exporting " + asked
                + (full ? " (full)" : " (shard)"));
        long written = 0, bytes = 0;
        long started = System.currentTimeMillis();

        try (DataOutputStream out = new DataOutputStream(new BufferedOutputStream(System.out, 1 << 22))) {
            out.writeInt(STREAM_MAGIC);
            out.writeLong(declared);

            for (Map.Entry<byte[], byte[]> entry : alleles.entrySet()) {
                byte[] key = entry.getKey(), value = entry.getValue();
                out.writeInt(key.length);
                out.write(key);
                out.writeInt(value.length);
                out.write(value);
                written++;
                bytes += key.length + value.length;

                if (written % 50_000_000L == 0) {
                    System.err.println("   exported " + written + " of " + declared + " in "
                            + (System.currentTimeMillis() - started) / 1000 + "s");
                }

                if (written >= asked) {
                    break;
                }
            }

            // Phase: the terminator is the export's own statement that it finished what its mode asked.
            if (written == asked) {
                out.writeInt(TERMINATOR);
                out.writeLong(written);
            }
        }

        store.close();
        System.err.println("exported " + written + " of " + declared + " entries, " + bytes
                + " payload bytes, in " + (System.currentTimeMillis() - started) / 1000 + "s");

        if (written != asked) {
            System.err.println("INCOMPLETE EXPORT: " + written + " entries of the " + asked
                    + " this mode requires. No terminator was written, so the consumer refuses the "
                    + "stream rather than treating a short read as a clean end of file.");
            System.exit(1);
        }
    }

    private static boolean full(String mode, int count) {
        if ("full".equals(mode)) {
            if (count != 2) {
                throw new IllegalArgumentException("full mode takes no entry limit");
            }

            return true;
        }

        if ("shard".equals(mode)) {
            if (count != 3) {
                throw new IllegalArgumentException("shard mode requires an entry limit");
            }

            return false;
        }

        throw new IllegalArgumentException("the mode must be full or shard, not '" + mode + "'");
    }
}
