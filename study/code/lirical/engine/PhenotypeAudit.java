import java.nio.file.Files;
import java.nio.file.Path;
import java.util.*;
import com.fasterxml.jackson.databind.ObjectMapper;
import com.fasterxml.jackson.datatype.jdk8.Jdk8Module;
import org.monarchinitiative.phenol.io.MinimalOntologyLoader;
import org.monarchinitiative.lirical.core.sanitize.*;
import org.monarchinitiative.lirical.core.analysis.AnalysisData;
import org.monarchinitiative.lirical.core.model.GenesAndGenotypes;
import org.monarchinitiative.lirical.core.model.Sex;

/** Independently sanitize the intended signed queries with the pinned native API.
 * This records input transformations only; it does not implement ranking. */
public final class PhenotypeAudit {
    record Query(String sampleId, List<String> presentHpoTerms,
                 List<String> excludedHpoTerms, String age, String sex,
                 Path vcf) implements SanitationInputs {}

    public static void main(String[] args) throws Exception {
        var hpo = MinimalOntologyLoader.loadOntology(Path.of(args[0]).toFile());
        var type = switch (args[1]) {
            case "MINIMAL" -> SanitizerType.MINIMAL;
            case "STRICT", "LENIENT" -> SanitizerType.COMPREHENSIVE;
            default -> throw new IllegalArgumentException("Unknown validation policy");
        };
        var sanitizer = new InputSanitizerFactory(hpo).forType(type);
        var mapper = new ObjectMapper().registerModule(new Jdk8Module());
        var seen = new HashSet<String>();
        try (var writer = Files.newBufferedWriter(Path.of(args[3]))) {
            for (var line : Files.readAllLines(Path.of(args[2]))) {
                var fields = line.split("\t", -1);
                if (fields.length != 4 || !seen.add(fields[0]))
                    throw new IllegalArgumentException("Malformed or duplicate query");
                var positive = terms(fields[1]);
                var negative = terms(fields[2]);
                var result = sanitizer.sanitize(new Query("PATIENT", positive, negative, null, fields[3], null));
                var clean = result.sanitizedInputs();
                var row = new LinkedHashMap<String, Object>();
                row.put("patient_id", fields[0]);
                row.put("validation_policy", args[1]);
                row.put("source_observed", positive);
                row.put("source_excluded", negative);
                row.put("has_errors", result.hasErrors());
                row.put("has_warnings", result.hasErrorOrWarnings());
                row.put("issues", result.issues());
                row.put("native_analysis_data", AnalysisData.of("PATIENT", null, Sex.UNKNOWN,
                    clean.presentHpoTerms(), clean.excludedHpoTerms(), GenesAndGenotypes.empty()));
                writer.write(mapper.writeValueAsString(row));
                writer.newLine();
            }
        }
        System.out.println("PHENOTYPE_AUDIT_COMPLETE\t" + seen.size());
    }

    private static List<String> terms(String value) {
        return value.isEmpty() ? List.of() : List.of(value.split(","));
    }
}
