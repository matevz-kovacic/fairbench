import java.nio.file.Files;
import java.nio.file.Path;
import java.security.MessageDigest;
import java.util.HexFormat;
import java.util.TreeSet;

import de.charite.compbio.jannovar.data.JannovarDataSerializer;
import org.h2.mvstore.MVStore;
import org.monarchinitiative.lirical.configuration.LiricalBuilder;
import org.monarchinitiative.lirical.exomiser_db_adapter.MvStoreUtil;

/** Complete reads through the exact libraries supplied with the pinned LIRICAL. */
public final class Inspect {
    public static void main(String[] args) throws Exception {
        Path data = Path.of(args[0]);
        var lirical = LiricalBuilder.builder(data).build();
        long annotations = 0;
        long absent = 0;
        var associations = new TreeSet<String>();

        try (var runner = lirical.analysisRunner()) {
            for (var disease : lirical.phenotypeService().diseases()) {
                for (var annotation : disease.annotations()) {
                    float frequency = annotation.frequency();

                    if (!Float.isFinite(frequency) || frequency < 0 || frequency > 1) {
                        throw new IllegalStateException("Invalid native phenotype frequency");
                    }

                    annotations++;

                    if (annotation.isAbsent()) {
                        absent++;
                    }
                }
            }

            for (var disease : lirical.phenotypeService().associationData().associations()) {
                for (var gene : disease.associations()) {
                    associations.add(disease.diseaseId().getValue() + "\t"
                            + gene.geneIdentifier().id().getValue() + "\t" + gene.associationType());
                }
            }

            int diseases = lirical.phenotypeService().diseases().size();

            if (diseases == 0 || annotations == 0 || associations.isEmpty()) {
                throw new IllegalStateException("Empty native phenotype or association models");
            }

            Files.write(Path.of(args[3]), associations);
            System.out.println("MODELS\t" + diseases + "\t" + annotations + "\t" + absent);
        }

        for (String name : new String[]{"hg19_refseq.ser", "hg19_refseq_curated.ser", "hg19_ensembl.ser",
                "hg38_refseq.ser", "hg38_refseq_curated.ser", "hg38_ensembl.ser"}) {
            var transcripts = new JannovarDataSerializer(data.resolve(name).toString()).load();
            int count = transcripts.getTmByAccession().size();

            if (count == 0) {
                throw new IllegalStateException("Empty transcript database: " + name);
            }

            System.out.println("TRANSCRIPTS\t" + name + "\t" + count);
        }

        inspectStore(args[1], false);
        inspectStore(args[2], true);
        System.out.println("INSPECTION_COMPLETE");
    }

    private static void inspectStore(String path, boolean clinvar) throws Exception {
        String name = clinvar ? "clinvar" : "alleles";

        try (var store = new MVStore.Builder().fileName(path).readOnly().open()) {
            if (!store.hasMap(name)) {
                throw new IllegalStateException("Missing native map: " + name);
            }

            var digest = MessageDigest.getInstance("SHA-256");
            long count = 0;

            if (clinvar) {
                var map = MvStoreUtil.openClinVarMVMap(store);

                for (var entry : map.entrySet()) {
                    update(digest, entry.getKey().toByteArray());
                    update(digest, entry.getValue().toByteArray());
                    count++;
                }

                if (count != map.sizeAsLong()) {
                    throw new IllegalStateException("Incomplete ClinVar traversal");
                }
            } else {
                var map = MvStoreUtil.openAlleleMVMap(store);

                for (var entry : map.entrySet()) {
                    update(digest, entry.getKey().toByteArray());
                    update(digest, entry.getValue().toByteArray());
                    count++;
                }

                if (count != map.sizeAsLong()) {
                    throw new IllegalStateException("Incomplete allele traversal");
                }
            }

            if (count == 0) {
                throw new IllegalStateException("Empty native variant map: " + name);
            }

            System.out.println("STORE\t" + name + "\t" + count + "\t" + HexFormat.of().formatHex(digest.digest()));
        }
    }

    private static void update(MessageDigest digest, byte[] bytes) {
        digest.update(java.nio.ByteBuffer.allocate(4).putInt(bytes.length).array());
        digest.update(bytes);
    }
}
