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
import java.lang.reflect.Method;
import java.nio.charset.StandardCharsets;
import java.nio.file.Files;
import java.nio.file.Path;
import java.util.Map;
import java.util.TreeMap;

/**
 * Decode a migrated store with the pinned engine, in the same line format DecodeLegacyAlleles prints,
 * so the two readings can be compared line for line.
 *
 * This is the half of the certification that speaks for the experiment: these are the values the runs
 * will actually use, read by the executable that will read them, through
 * `AlleleProtoAdaptor.toFrequencyData`, `toPathogenicityData` and the ClinVar data the same adaptor
 * builds -- not through the protobuf fields, because a field the adaptor ignores is a field no ranking
 * ever sees.
 *
 * Selection is by position in key order, the same rule the legacy side applies, so both sides select the
 * same records without communicating. The two engines' model APIs differ in name (`getKnownFrequencies`
 * against `frequencies()`, a review status that was a string and is now an enum), which is why there are
 * two programs rather than one: each uses its own engine's vocabulary, and nothing is translated by hand
 * on either side.
 *
 * Usage: java DecodePinnedAlleles &lt;migrated.mv.db&gt; &lt;every&gt; &lt;limit|-&gt; &lt;out.tsv&gt;
 */
public class DecodePinnedAlleles {
    // Native model accessor names changed between Exomiser 14 and 15.
    // Resolve the spelling once; both paths read the selected engine's own values.
    private static final Method SCORE_SOURCE = accessor(PathogenicityScore.class, "source", "getSource");
    private static final Method SCORE_VALUE = accessor(PathogenicityScore.class, "score", "getScore");
    private static final Method CLINICAL_SIGNIFICANCE = accessor(ClinVarData.class, "primaryInterpretation", "getPrimaryInterpretation");
    private static final Method REVIEW_STATUS = accessor(ClinVarData.class, "reviewStatus", "getReviewStatus");
    private static final Method VARIATION_ID = accessor(ClinVarData.class, "variationId", "getVariationId");

    public static void main(String[] args) throws Exception {
        if (args.length != 4) {
            System.err.println("usage: java DecodePinnedAlleles <migrated.mv.db> <every> <limit|-> <out.tsv>");
            System.exit(2);
        }

        long every = Long.parseLong(args[1]);
        long limit = "-".equals(args[2]) ? Long.MAX_VALUE : Long.parseLong(args[2]);

        if (every < 1) {
            throw new IllegalArgumentException("every must be at least 1");
        }

        // A streamed reading has its own binary channel. Redirect vendor console
        // logging before loading its classes so it cannot enter the gzip stream.
        boolean streaming = args[3].equals("-");
        java.io.OutputStream data = streaming ? new java.io.FileOutputStream(java.io.FileDescriptor.out)
                                             : Files.newOutputStream(Path.of(args[3]));
        if (streaming) System.setOut(System.err);

        MVStore store = new MVStore.Builder().fileName(args[0]).readOnly().open();
        MVMap<AlleleProto.AlleleKey, AlleleProto.AlleleProperties> alleles =
                MvStoreUtil.openAlleleMVMap(store);
        long declared = alleles.sizeAsLong();
        System.err.println("# engine   selected Exomiser libraries; exact identity is recorded in the runtime manifest");
        System.err.println("# store    " + args[0]);
        System.err.println("# entries  " + declared + ", printing every " + every
                + (limit == Long.MAX_VALUE ? "" : " up to " + limit + " lines"));

        long seen = 0, printed = 0;
        AllelePropertyDigest rawProperties = new AllelePropertyDigest();
        long started = System.currentTimeMillis();

        try (BufferedWriter out = new BufferedWriter(new java.io.OutputStreamWriter(new java.util.zip.GZIPOutputStream(data, 1 << 20), StandardCharsets.UTF_8), 1 << 20)) {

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

    private static String line(AlleleProto.AlleleKey key, AlleleProto.AlleleProperties properties) throws Exception {
        FrequencyData frequencies = AlleleProtoAdaptor.toFrequencyData(properties);
        PathogenicityData pathogenicities = AlleleProtoAdaptor.toPathogenicityData(properties);
        Map<String, String> frequencyValues = new TreeMap<>();
        Map<String, String> scoreValues = new TreeMap<>();

        for (Frequency frequency : frequencies.frequencies()) {
            frequencyValues.put(frequency.source().name(), Float.toString(frequency.frequency()));
        }

        for (PathogenicityScore score : pathogenicities.pathogenicityScores()) {
            scoreValues.put(((Enum<?>) SCORE_SOURCE.invoke(score)).name(),
                    Float.toString(((Number) SCORE_VALUE.invoke(score)).floatValue()));
        }

        return key.getChr() + ":" + key.getPosition() + ":" + key.getRef() + ":" + key.getAlt()
                + "\t" + blank(frequencies.getRsId())
                + "\tF:" + joined(frequencyValues)
                + "\tP:" + joined(scoreValues)
                + "\tC:" + clinVar(properties);
    }

    private static String clinVar(AlleleProto.AlleleProperties properties) throws Exception {
        if (!properties.hasClinVar()) {

            return "-";
        }

        ClinVarData clinVar = AlleleProtoAdaptor.toClinVarData(properties.getClinVar());

        // The fourth component is the proto's own alleleId, field 1, which this engine's domain model no
        // longer exposes and which the legacy schema also carries: that is what makes it comparable. The
        // fifth is variationId, field 6, which the legacy schema does not have at all.
        return ((Enum<?>) CLINICAL_SIGNIFICANCE.invoke(clinVar)).name() + "/" + ((Enum<?>) REVIEW_STATUS.invoke(clinVar)).name()
                + "/" + clinVar.starRating() + "/" + blank(properties.getClinVar().getAlleleId())
                + "/" + blank((String) VARIATION_ID.invoke(clinVar));
    }

    private static Method accessor(Class<?> type, String current, String previous) {
        try {
            return type.getMethod(current);
        } catch (NoSuchMethodException absent) {
            try {
                return type.getMethod(previous);
            } catch (NoSuchMethodException unsupported) {
                throw new IllegalStateException("Unsupported native model accessor: " + type.getName() + "." + current, unsupported);
            }
        }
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
