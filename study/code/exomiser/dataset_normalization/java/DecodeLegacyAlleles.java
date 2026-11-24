import org.h2.mvstore.MVMap;
import org.h2.mvstore.MVStore;
import org.monarchinitiative.exomiser.core.genome.dao.serialisers.MvStoreUtil;
import org.monarchinitiative.exomiser.core.model.AlleleProtoAdaptor;
import org.monarchinitiative.exomiser.core.model.frequency.Frequency;
import org.monarchinitiative.exomiser.core.model.frequency.FrequencyData;
import org.monarchinitiative.exomiser.core.model.pathogenicity.ClinVarData;
import org.monarchinitiative.exomiser.core.model.pathogenicity.PathogenicityData;
import org.monarchinitiative.exomiser.core.model.pathogenicity.PathogenicityScore;
import org.monarchinitiative.exomiser.core.proto.AlleleProto;

import java.io.BufferedWriter;
import java.nio.charset.StandardCharsets;
import java.nio.file.Files;
import java.nio.file.Path;
import java.util.Map;
import java.util.TreeMap;

/**
 * Decode a pre-2402 variants store with the engine that was current when it was published, and print
 * what that engine reads from each record.
 *
 * <b>This is the independent reading the migration has to agree with.</b> Exomiser 13.3.0 (published
 * 2023-10-26, three weeks after the 2309 data release) is the last engine whose `AlleleProtoAdaptor`
 * consults the legacy string-keyed `properties` map: `toFrequencyData` and `toPathogenicityData` both
 * call `getPropertiesMap`, which the pinned 15.1.0 never does. It also ships h2-1.4.200, so it opens the
 * format-1 store directly, in place, exactly as it did in 2023. Nothing here parses a byte: the store is
 * opened through the vendor's own `MvStoreUtil.openAlleleMVMap` and every value is decoded by the
 * vendor's own adaptor.
 *
 * <b>It is a validation instrument and nothing else.</b> No case is ranked by this engine; every
 * experimental ranking uses the pinned 15.1.0. Its only job is to say what the era's own software read
 * from these bytes, so that our converter's output can be checked against something other than our
 * converter.
 *
 * <b>Selection is by position in key order, so both sides pick the same records.</b> With `every = n`,
 * every nth entry is printed, which spreads the comparison across the whole key space instead of
 * sampling a prefix of chromosome 1. The migrated store holds the same entries in the same order -- a
 * full migration proves that by three agreeing counts -- so the pinned-side decoder applying the same
 * rule selects the same variants without either side having to communicate.
 *
 * Output is one line per selected record, tab separated, every field sorted, floats as
 * `Float.toString` so they round-trip exactly:
 *   chr:pos:ref:alt  rsId  F:SOURCE=value,...  P:SOURCE=value,...  C:primary/review/stars/id
 *
 * Usage: java DecodeLegacyAlleles &lt;variants.mv.db&gt; &lt;every&gt; &lt;limit|-&gt; &lt;out.tsv&gt;
 */
public class DecodeLegacyAlleles {

    public static void main(String[] args) throws Exception {
        if (args.length != 4) {
            System.err.println("usage: java DecodeLegacyAlleles <variants.mv.db> <every> <limit|-> <out.tsv>");
            System.exit(2);
        }

        long every = Long.parseLong(args[1]);
        long limit = "-".equals(args[2]) ? Long.MAX_VALUE : Long.parseLong(args[2]);

        if (every < 1) {
            throw new IllegalArgumentException("every must be at least 1");
        }

        MVStore store = new MVStore.Builder().fileName(args[0]).readOnly().open();
        MVMap<AlleleProto.AlleleKey, AlleleProto.AlleleProperties> alleles =
                MvStoreUtil.openAlleleMVMap(store);
        long declared = alleles.sizeAsLong();
        System.err.println("# engine   Exomiser 13.3.0, the decoder contemporary with this store");
        System.err.println("# store    " + args[0]);
        System.err.println("# entries  " + declared + ", printing every " + every
                + (limit == Long.MAX_VALUE ? "" : " up to " + limit + " lines"));

        long seen = 0, printed = 0;
        AllelePropertyDigest rawProperties = new AllelePropertyDigest();
        long started = System.currentTimeMillis();

        // Output goes to a named file, not to stdout: both engines' loggers write lines of their own
        // there, and a data stream a logger can interleave with is not a data stream.
        try (BufferedWriter out = new BufferedWriter(new java.io.OutputStreamWriter(new java.util.zip.GZIPOutputStream(Files.newOutputStream(Path.of(args[3])), 1 << 20), StandardCharsets.UTF_8), 1 << 20)) {

            for (Map.Entry<AlleleProto.AlleleKey, AlleleProto.AlleleProperties> entry
                    : alleles.entrySet()) {
                seen++;

                if (seen % every != 0) {
                    continue;
                }

                out.write(line(entry.getKey(), entry.getValue()));
                rawProperties.add(entry.getKey(), entry.getValue());
                out.write('\n');
                printed++;

                if (printed >= limit) {
                    break;
                }

                if (printed % 1_000_000L == 0) {
                    System.err.println("   decoded " + printed + " of " + seen + " seen in "
                            + (System.currentTimeMillis() - started) / 1000 + "s");
                }
            }
        }

        if (seen != declared || (every == 1 && printed != declared)) throw new IllegalStateException("Incomplete allele decoding");
        rawProperties.finish(printed);
        store.close();
        System.err.println("# decoded  " + printed + " lines from " + seen + " entries in "
                + (System.currentTimeMillis() - started) / 1000 + "s");
    }

    // -- unit --------------------------------------------------------------------------------------------

    private static String line(AlleleProto.AlleleKey key, AlleleProto.AlleleProperties properties) {
        FrequencyData frequencies = AlleleProtoAdaptor.toFrequencyData(properties);
        PathogenicityData pathogenicities = AlleleProtoAdaptor.toPathogenicityData(properties);
        Map<String, String> frequencyValues = new TreeMap<>();
        Map<String, String> scoreValues = new TreeMap<>();

        for (Frequency frequency : frequencies.getKnownFrequencies()) {
            frequencyValues.put(frequency.getSource().name(), Float.toString(frequency.getFrequency()));
        }

        for (PathogenicityScore score : pathogenicities.getPredictedPathogenicityScores()) {
            scoreValues.put(score.getSource().name(), Float.toString(score.getScore()));
        }

        return key.getChr() + ":" + key.getPosition() + ":" + key.getRef() + ":" + key.getAlt()
                + "\t" + blank(frequencies.getRsId())
                + "\tF:" + joined(frequencyValues)
                + "\tP:" + joined(scoreValues)
                + "\tC:" + clinVar(pathogenicities);
    }

    private static String clinVar(PathogenicityData pathogenicities) {
        if (!pathogenicities.hasClinVarData()) {

            return "-";
        }

        ClinVarData clinVar = pathogenicities.getClinVarData();

        // Five components, the last of them always absent here: this schema has no variationId field,
        // and its identifier is the alleleId before it. The two are different ClinVar identifiers and
        // the certification compares each against its own counterpart rather than against the other.
        return clinVar.getPrimaryInterpretation().name() + "/" + blank(clinVar.getReviewStatus())
                + "/" + clinVar.starRating() + "/" + blank(clinVar.getAlleleId()) + "/-";
    }

    private static String joined(Map<String, String> values) {
        if (values.isEmpty()) {

            return "-";
        }

        StringBuilder held = new StringBuilder();

        for (Map.Entry<String, String> value : values.entrySet()) {
            if (held.length() > 0) {
                held.append(',');
            }

            held.append(value.getKey()).append('=').append(value.getValue());
        }

        return held.toString();
    }

    private static String blank(String value) {

        return value == null || value.isEmpty() ? "-" : value;
    }
}
