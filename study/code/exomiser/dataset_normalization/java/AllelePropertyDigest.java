/* Independently fingerprint each raw legacy property, including ignored sources.
 * Ordered allele keys, length-prefixed bytes and raw float bits preserve identity,
 * negative zero and missingness. The same inspector compiles with either reader.
 */
import java.nio.ByteBuffer;
import java.security.MessageDigest;
import java.security.NoSuchAlgorithmException;
import java.util.HexFormat;
import java.util.Map;
import java.util.TreeMap;
import org.monarchinitiative.exomiser.core.proto.AlleleProto;

final class AllelePropertyDigest {
    private final Map<String, Values> properties = new TreeMap<>();

    void add(AlleleProto.AlleleKey key, AlleleProto.AlleleProperties value) {
        if (value.getPropertiesCount() == 0) return;
        byte[] allele = key.toByteArray();
        for (Map.Entry<String, Float> property : value.getPropertiesMap().entrySet()) {
            Values values = properties.computeIfAbsent(property.getKey(), unused -> new Values());
            values.digest.update(ByteBuffer.allocate(4).putInt(allele.length).array());
            values.digest.update(allele);
            values.digest.update(ByteBuffer.allocate(4).putInt(Float.floatToRawIntBits(property.getValue())).array());
            values.count++;
        }
    }

    void finish(long records) {
        properties.forEach((key, values) -> System.err.println("PROPERTY\t" + key + "\t" + values.count
                + "\t" + HexFormat.of().formatHex(values.digest.digest())));
        System.err.println("PROPERTIES_COMPLETE\t" + records + "\t" + properties.size());
    }

    private static final class Values {
        final MessageDigest digest;
        long count;

        Values() {
            try {
                digest = MessageDigest.getInstance("SHA-256");
            } catch (NoSuchAlgorithmException impossible) {
                throw new IllegalStateException(impossible);
            }
        }
    }
}
