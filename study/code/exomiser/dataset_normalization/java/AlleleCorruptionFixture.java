/* Test fixture: alter an ignored raw property while leaving all native scores intact. */
import org.h2.mvstore.MVMap;
import org.h2.mvstore.MVStore;
import org.monarchinitiative.exomiser.core.genome.dao.serialisers.MvStoreUtil;
import org.monarchinitiative.exomiser.core.proto.AlleleProto;

public class AlleleCorruptionFixture {
    public static void main(String[] args) {
        try (MVStore store = new MVStore.Builder().fileName(args[0]).open()) {
            MVMap<AlleleProto.AlleleKey, AlleleProto.AlleleProperties> alleles = MvStoreUtil.openAlleleMVMap(store);
            AlleleProto.AlleleKey key = alleles.firstKey();
            AlleleProto.AlleleProperties value = alleles.get(key);
            if (!value.containsProperties("MCAP")) throw new IllegalStateException("Fixture has no retained MCAP value");
            alleles.put(key, value.toBuilder().putProperties("MCAP", 0.9f).build());
            store.commit();
        }
    }
}
