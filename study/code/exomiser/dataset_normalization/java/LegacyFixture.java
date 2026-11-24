/* Unit: LegacyFixture. Test adapter: deterministic small legacy stores with known data. */
import org.h2.mvstore.*;
import org.monarchinitiative.exomiser.core.genome.dao.serialisers.MvStoreUtil;
import org.monarchinitiative.exomiser.core.proto.AlleleProto;

public class LegacyFixture {
    public static void main(String[] args) throws Exception {
        try (MVStore store = new MVStore.Builder().fileName(args[0]).open()) {
            if (args[1].equals("matrix")) {
                MVMap<Integer, float[]> columns = store.openMap("columns");
                columns.put(42, new float[]{0.0f, 0.1234567f});
                columns.put(43, new float[]{-0.0f, 1.0f});
                MVMap<Integer, Integer> index = store.openMap("gene_id_row_index");
                index.put(42, 0); index.put(43, 1);
            } else {
                MVMap<AlleleProto.AlleleKey, AlleleProto.AlleleProperties> alleles = MvStoreUtil.openAlleleMVMap(store);
                for (int i = 1; i <= 3; i++) {
                    AlleleProto.AlleleKey key = AlleleProto.AlleleKey.newBuilder().setChr(1).setPosition(1000+i).setRef("A").setAlt("G").build();
                    if (args[1].equals("variants_long_keys")) {
                        int length = args.length == 3 ? Integer.parseInt(args[2]) : new int[]{65534, 65535, 131073}[i - 1];
                        key = key.toBuilder().setRef("A".repeat(length)).build();
                        key = key.toBuilder().setRef("A".repeat(length - (key.getSerializedSize() - length))).build();
                        if (key.getSerializedSize() != length) throw new IllegalStateException("Unexpected fixture key length");
                    }
                    AlleleProto.AlleleProperties.Builder value = AlleleProto.AlleleProperties.newBuilder().setRsId("rs"+i);
                    if (i == 1) {
                        value.putProperties("GNOMAD_G_AFR", 0.123f).putProperties("REVEL", 0.7f).putProperties("MCAP", 0.2f);
                        value.setClinVar(AlleleProto.ClinVar.newBuilder().setAlleleId("123")
                            .setPrimaryInterpretation(AlleleProto.ClinVar.ClinSig.PATHOGENIC).setReviewStatus("no assertion provided"));
                    }
                    if (i == 2) value.putProperties("EXAC_AFR", 0.05f).putProperties("SIFT", 0.01f);
                    if (args[1].equals("variants_no_clinvar")) value.clearClinVar();
                    alleles.put(key, value.build());
                }
            }
            store.commit();
        }
    }
}
