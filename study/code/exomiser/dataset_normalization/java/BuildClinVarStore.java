import org.h2.mvstore.MVMap;
import org.h2.mvstore.MVStore;
import org.monarchinitiative.exomiser.core.genome.dao.serialisers.MvStoreUtil;
import org.monarchinitiative.exomiser.core.proto.AlleleProto;

import java.nio.file.Files;
import java.nio.file.Path;
import java.security.MessageDigest;
import java.util.HexFormat;
import java.util.Map;

/**
 * Build the ClinVar MVStore a pre-2402 release never shipped, from that release's own variants store.
 *
 * Exomiser 15.1.0 opens <clin-var-data-version>_<assembly>_clinvar.mv.db read-only and unconditionally,
 * and reads its 'clinvar' map for the whitelist and for the ACMG neighbour lookups. Releases before 2402
 * ship no such file, but they do carry ClinVar per allele inside the variants store, where
 * AlleleProtoAdaptor.toPathogenicityData still reads it. This copies those records -- the release's own
 * bytes, no other source and nothing from a later release -- into the map the newer loader expects.
 *
 * It is a format migration, in the same sense as the PageStore to MVStore conversion of the genome
 * database, and it is certified the same way: the entries written are counted and digested in map order,
 * and the digest is recomputed from the written store so that the record is of what the engine will read
 * rather than of what this program intended to write.
 *
 * <b>The source is a migrated variants store, never an original one.</b> Two reasons, one practical and
 * one semantic: the pinned H2 cannot open a format-1 store at all, and a pre-2402 ClinVar record's
 * review status is a string where this engine's schema has an enum, so copying it untranslated would
 * fill this map with NO_ASSERTION_PROVIDED and star rating 0 while erroring nowhere. The ordering is
 * enforced below rather than left to whoever runs this.
 *
 * Usage: java BuildClinVarStore <migrated variants.mv.db> <target clinvar.mv.db>
 */
public class BuildClinVarStore {

    /** ClinVar's review status: a string before 2402, an enum here, at the same field number. */
    private static final int LEGACY_REVIEW_STATUS = 4;

    public static void main(String[] args) throws Exception {
        Path source = Path.of(args[0]);
        Path target = Path.of(args[1]);
        Files.deleteIfExists(target);

        MVStore reading = new MVStore.Builder().fileName(source.toString()).readOnly().open();
        MVMap<AlleleProto.AlleleKey, AlleleProto.AlleleProperties> alleles = MvStoreUtil.openAlleleMVMap(reading);
        MVStore writing = new MVStore.Builder().fileName(target.toString()).compress().open();
        MVMap<AlleleProto.AlleleKey, AlleleProto.ClinVar> clinVar = MvStoreUtil.openClinVarMVMap(writing);

        long scanned = 0, written = 0;
        long started = System.currentTimeMillis();

        for (Map.Entry<AlleleProto.AlleleKey, AlleleProto.AlleleProperties> entry : alleles.entrySet()) {
            scanned++;

            if (entry.getValue().hasClinVar()) {
                AlleleProto.ClinVar held = entry.getValue().getClinVar();

                // The review status must already be typed. Field 4 is a string in the pre-2402 schema
                // and an enum here, so a record still carrying it as an unknown field would be written
                // into the ClinVar map with NO_ASSERTION_PROVIDED and star rating 0, for every record,
                // with nothing erroring -- and the whitelist and ACMG lookups that read this map weight
                // ClinVar evidence by exactly that. The source of this store is a store MigrateAlleleStore
                // has already converted, and this is where that ordering is enforced rather than assumed.
                if (held.getUnknownFields().asMap().containsKey(LEGACY_REVIEW_STATUS)) {
                    System.out.println("REFUSED at " + entry.getKey().getChr() + ":"
                            + entry.getKey().getPosition() + ": this record's ClinVar review status is "
                            + "still the legacy string in field " + LEGACY_REVIEW_STATUS + ". Build this "
                            + "store from the migrated variants store, not from one whose ClinVar has "
                            + "not been translated.");
                    reading.close();
                    writing.close();
                    Files.deleteIfExists(target);
                    System.exit(1);
                }

                clinVar.put(entry.getKey(), held);
                written++;
            }

            if (scanned % 50_000_000L == 0) {
                System.out.println("   scanned " + scanned + ", written " + written
                        + ", " + (System.currentTimeMillis() - started) / 1000 + "s");
                writing.commit();
            }
        }

        writing.commit();
        System.out.println("alleles scanned " + scanned + ", clinvar entries written " + written
                + " in " + (System.currentTimeMillis() - started) / 1000 + "s");
        reading.close();
        writing.close();

        // Re-open what was written and digest it in map order, so the evidence is of the stored bytes.
        MVStore check = new MVStore.Builder().fileName(target.toString()).readOnly().open();
        MVMap<AlleleProto.AlleleKey, AlleleProto.ClinVar> stored = MvStoreUtil.openClinVarMVMap(check);
        MessageDigest digest = MessageDigest.getInstance("SHA-256");
        long counted = 0;

        for (Map.Entry<AlleleProto.AlleleKey, AlleleProto.ClinVar> entry : stored.entrySet()) {
            digest.update(entry.getKey().toByteArray());
            digest.update(entry.getValue().toByteArray());
            counted++;
        }

        check.close();
        System.out.println("stored entries " + counted);
        System.out.println("content sha256 " + HexFormat.of().formatHex(digest.digest()));
        System.out.println("file bytes " + Files.size(target));

        if (counted != written) {
            throw new IllegalStateException("wrote " + written + " entries but read back " + counted);
        }
    }
}
