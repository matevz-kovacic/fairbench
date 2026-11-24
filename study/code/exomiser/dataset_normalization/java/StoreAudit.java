/* Unit: StoreAudit. Adapter: exhaustively decode the selected engine's variants or ClinVar map.
 * Check declared/traversed counts and digest every key and value with length prefixes.
 * Optional second argument for ClinVar projection compares each stored ClinVar to its allele source.
 */
import java.nio.ByteBuffer;
import java.security.MessageDigest;
import java.util.*;
import org.h2.mvstore.*;
import org.monarchinitiative.exomiser.core.genome.dao.serialisers.MvStoreUtil;
import org.monarchinitiative.exomiser.core.model.AlleleProtoAdaptor;
import org.monarchinitiative.exomiser.core.proto.AlleleProto;

public class StoreAudit {
    public static void main(String[] args) throws Exception {
        String kind = args[1];
        try (MVStore store = new MVStore.Builder().fileName(args[0]).readOnly().open()) {
            MessageDigest digest = MessageDigest.getInstance("SHA-256");
            long counted = 0, declared;
            if (kind.equals("variants")) {
                if (!store.getMapNames().contains("alleles")) throw new IllegalStateException("No alleles map");
                MVMap<AlleleProto.AlleleKey, AlleleProto.AlleleProperties> map = MvStoreUtil.openAlleleMVMap(store);
                declared = map.sizeAsLong();
                for (Map.Entry<AlleleProto.AlleleKey, AlleleProto.AlleleProperties> entry : map.entrySet()) {
                    AlleleProtoAdaptor.toFrequencyData(entry.getValue());
                    AlleleProtoAdaptor.toPathogenicityData(entry.getValue());
                    if (entry.getValue().hasClinVar()) AlleleProtoAdaptor.toClinVarData(entry.getValue().getClinVar());
                    update(digest, entry.getKey().toByteArray()); update(digest, entry.getValue().toByteArray());
                    counted++;
                    if (counted % 50000000 == 0) System.err.println("decoded " + counted + " / " + declared);
                }
            } else {
                if (!store.getMapNames().contains("clinvar")) throw new IllegalStateException("No clinvar map: " + store.getMapNames());
                MVMap<AlleleProto.AlleleKey, AlleleProto.ClinVar> map = MvStoreUtil.openClinVarMVMap(store);
                declared = map.sizeAsLong();
                for (Map.Entry<AlleleProto.AlleleKey, AlleleProto.ClinVar> entry : map.entrySet()) {
                    AlleleProtoAdaptor.toClinVarData(entry.getValue());
                    update(digest, entry.getKey().toByteArray()); update(digest, entry.getValue().toByteArray()); counted++;
                }
                if (args.length == 3) {
                    long expected = 0;
                    try (MVStore source = new MVStore.Builder().fileName(args[2]).readOnly().open()) {
                        MVMap<AlleleProto.AlleleKey, AlleleProto.AlleleProperties> alleles = MvStoreUtil.openAlleleMVMap(source);
                        for (Map.Entry<AlleleProto.AlleleKey, AlleleProto.AlleleProperties> entry : alleles.entrySet()) {
                            if (!entry.getValue().hasClinVar()) continue;
                            expected++;
                            if (!entry.getValue().getClinVar().equals(map.get(entry.getKey()))) throw new IllegalStateException("ClinVar projection differs");
                        }
                    }
                    if (expected != counted) throw new IllegalStateException("ClinVar projection count differs");
                }
            }
            if (declared != counted) throw new IllegalStateException("Incomplete store traversal");
            System.out.println("COMPLETE\t" + kind + "\t" + counted + "\t" + HexFormat.of().formatHex(digest.digest()));
        }
    }
    private static void update(MessageDigest digest, byte[] bytes) {
        digest.update(ByteBuffer.allocate(4).putInt(bytes.length).array()); digest.update(bytes);
    }
}
