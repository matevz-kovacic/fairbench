import org.monarchinitiative.exomiser.core.model.pathogenicity.ClinVarData;

import java.nio.file.Files;
import java.nio.file.Path;
import java.util.Map;
import java.util.TreeMap;
import java.util.stream.Stream;

/**
 * Ask the pinned engine's own parser what each review-status string a pre-2402 store carries means.
 *
 * ClinVar's review status is a free-text string in the pre-2402 allele schema and an enum in this one,
 * at the same field number, so a migration has to translate it. The translation used is the vendor's
 * own published one, `ClinVarData.ReviewStatus.parseReviewStatus(String)`, and this program records
 * what that function answers for every string the era's own engine actually read -- so that a
 * certification can tell a *vendor-imposed translation* from a value this project got wrong.
 *
 * It matters because the vendor's parser is not a renaming. Its enum declares both
 * `NO_ASSERTION_PROVIDED` and `NO_ASSERTION_CRITERIA_PROVIDED`, and it maps the string
 * "no assertion provided" onto the **second** of them. Two distinct ClinVar review statuses therefore
 * arrive at one enum value. Both carry star rating 0, so nothing Exomiser weights by changes; but it is
 * a conflation and it has to be visible in the certificate rather than normalised away, which is why
 * the star rating is printed beside each answer and compared strictly by the adjudication.
 *
 * The strings come from the era's own reading rather than from a list typed here: this prints the
 * allowance for the records that were actually compared, and a string the era did not carry cannot be
 * excused by it.
 *
 * Usage: java DescribeReviewStatusParse <DecodeLegacyAlleles output>
 * Output: one row per distinct string, `text<TAB>enum<TAB>stars<TAB>records`
 */
public class DescribeReviewStatusParse {

    private static final int CLINVAR_FIELD = 4;
    private static final int REVIEW_PART = 1;

    public static void main(String[] args) throws Exception {
        Path reading = Path.of(args[0]);
        Map<String, Long> seen = new TreeMap<>();

        try (Stream<String> lines = new java.io.BufferedReader(new java.io.InputStreamReader(new java.util.zip.GZIPInputStream(Files.newInputStream(reading)), java.nio.charset.StandardCharsets.UTF_8)).lines()) {
            lines.forEach(line -> count(line, seen));
        }

        for (Map.Entry<String, Long> entry : seen.entrySet()) {
            ClinVarData.ReviewStatus parsed =
                    ClinVarData.ReviewStatus.parseReviewStatus(entry.getKey());
            System.out.println(entry.getKey() + "\t" + parsed.name() + "\t" + parsed.starRating()
                    + "\t" + entry.getValue());
        }

        System.err.println("# " + seen.size() + " distinct review-status strings in "
                + reading.getFileName());
    }

    private static void count(String line, Map<String, Long> seen) {
        String[] fields = line.split("\t");

        if (fields.length <= CLINVAR_FIELD) {

            return;
        }

        String clinVar = fields[CLINVAR_FIELD];
        int colon = clinVar.indexOf(':');
        String body = colon < 0 ? clinVar : clinVar.substring(colon + 1);

        if (body.equals("-")) {

            return;
        }

        String[] parts = body.split("/");

        if (parts.length > REVIEW_PART && !parts[REVIEW_PART].isEmpty()) {
            seen.merge(parts[REVIEW_PART], 1L, Long::sum);
        }
    }
}
