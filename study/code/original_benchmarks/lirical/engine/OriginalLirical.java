/*
 * Unit: original_benchmarks.lirical.engine.OriginalLirical
 * Layer: Adapter
 * Purpose: Invoke the pinned native parser and phenotype-only evaluator.
 * Contract: No scoring or native rank logic is reimplemented. Fail on parser
 *           errors; retain only target-rank evidence unless inspection is requested.
 */

import com.google.gson.Gson;
import com.google.gson.GsonBuilder;
import java.io.BufferedWriter;
import java.io.File;
import java.lang.reflect.Constructor;
import java.nio.file.Files;
import java.nio.file.Path;
import java.util.ArrayList;
import java.util.Arrays;
import java.util.HashSet;
import java.util.LinkedHashMap;
import java.util.List;
import java.util.Map;
import java.util.stream.Collectors;
import org.monarchinitiative.lirical.hpo.HpoCase;
import org.monarchinitiative.lirical.likelihoodratio.CaseEvaluator;
import org.monarchinitiative.lirical.likelihoodratio.PhenotypeLikelihoodRatio;
import org.monarchinitiative.lirical.likelihoodratio.TestResult;
import org.monarchinitiative.phenol.formats.hpo.HpoDisease;
import org.monarchinitiative.phenol.io.OntologyLoader;
import org.monarchinitiative.phenol.io.obo.hpo.HpoDiseaseAnnotationParser;
import org.monarchinitiative.phenol.ontology.data.Ontology;
import org.monarchinitiative.phenol.ontology.data.TermId;

public final class OriginalLirical {
    public static void main(String[] arguments) throws Exception {
        // Phase 1: Read the supplied state with the original executable's parser.
        Ontology ontology = OntologyLoader.loadOntology(new File(arguments[0]));
        Map<TermId, HpoDisease> diseases = readDiseases(arguments[1], ontology);
        boolean inspection = Boolean.parseBoolean(arguments[6]);
        Gson json = new GsonBuilder().serializeNulls().create();
        Map<String, Object> audit = new LinkedHashMap<>();
        audit.put("parser_errors", 0);
        audit.put("disease_count", diseases.size());
        audit.put("active_terms", ontology.getNonObsoleteTermIds().size());

        // Phase 2: Inspect parsed profiles only when explicitly requested.
        if (inspection) {
            inspect(ontology, diseases, audit);
        }

        Files.writeString(Path.of(arguments[4]), json.toJson(audit));

        // Phase 3: Evaluate unchanged inputs; the truth label is used only afterwards.
        PhenotypeLikelihoodRatio likelihood = new PhenotypeLikelihoodRatio(ontology, diseases);
        List<String> inputs = Files.readAllLines(Path.of(arguments[2]));

        try (BufferedWriter output = Files.newBufferedWriter(Path.of(arguments[3]))) {
            for (int index = 0; index < inputs.size(); index++) {
                String[] fields = inputs.get(index).split("\t", -1);
                Files.writeString(Path.of(arguments[5]), Integer.toString(index + 1));
                HpoCase result = new CaseEvaluator.Builder(terms(fields[1]))
                    .ontology(ontology).diseaseMap(diseases).phenotypeLr(likelihood)
                    .negated(terms(fields[2])).buildPhenotypeOnlyEvaluator().evaluate();
                output.write(json.toJson(outcome(fields[0], fields[3], result, inspection)));
                output.newLine();
                output.flush();
            }
        }
    }

    private static Map<TermId, HpoDisease> readDiseases(String path, Ontology ontology) throws Exception {
        Constructor<HpoDiseaseAnnotationParser> constructor = HpoDiseaseAnnotationParser.class
            .getDeclaredConstructor(String.class, Ontology.class, List.class);
        constructor.setAccessible(true);
        HpoDiseaseAnnotationParser parser = constructor.newInstance(path, ontology, List.of("OMIM", "DECIPHER"));
        Map<TermId, HpoDisease> diseases = parser.parse();

        if (!parser.validParse() || !parser.getErrors().isEmpty() || diseases.isEmpty()) {
            throw new IllegalArgumentException("Native annotation parser rejected input: " + parser.getErrors());
        }

        return diseases;
    }

    private static List<TermId> terms(String input) {
        if (input.isEmpty()) {
            return List.of();
        }

        return Arrays.stream(input.split(",")).map(TermId::of).collect(Collectors.toList());
    }

    private static Map<String, Object> outcome(String patient, String target, HpoCase result, boolean inspection) {
        Map<String, Object> row = new LinkedHashMap<>();
        Map<String, Double> scores = new LinkedHashMap<>();
        Map<String, Integer> ranks = new LinkedHashMap<>();
        HashSet<String> candidates = new HashSet<>();
        TestResult truth = null;

        for (TestResult test : result.getResults()) {
            double score = test.getPosttestProbability();

            if (!Double.isFinite(score) || score < 0 || score > 1 || test.hasGenotype()) {
                throw new IllegalArgumentException("Invalid native phenotype-only outcome");
            }

            String identifier = test.getDiseaseCurie().getValue();

            if (!candidates.add(identifier)) {
                throw new IllegalArgumentException("Repeated native candidate: " + identifier);
            }

            if (identifier.equals(target)) {
                truth = test;
            }

            if (inspection) {
                scores.put(identifier, score);
                ranks.put(identifier, test.getRank());
            }
        }

        row.put("patient_id", patient);
        row.put("disease", evidence(result, truth, candidates.size()));
        row.put("observed", identifiers(result.getObservedAbnormalities()));
        row.put("excluded", identifiers(result.getExcludedAbnormalities()));

        if (inspection) {
            row.put("scores", scores);
            row.put("native_ranks", ranks);
        }

        return row;
    }

    private static Map<String, Object> evidence(HpoCase result, TestResult truth, int count) {
        Map<String, Object> evidence = new LinkedHashMap<>();
        evidence.put("present", truth != null);
        evidence.put("candidate_count", count);
        evidence.put("tie_count", 0);

        for (String field : List.of("score", "rank", "best", "worst", "native_rank")) {
            evidence.put(field, null);
        }

        if (truth == null) {
            return evidence;
        }

        double score = truth.getPosttestProbability();
        int higher = 0, tied = 0, preceding = 0;

        for (TestResult test : result.getResults()) {
            if (test.getPosttestProbability() > score) {
                higher++;
            } else if (test.getPosttestProbability() == score) {
                tied++;

                if (test.getDiseaseCurie().getValue().compareTo(truth.getDiseaseCurie().getValue()) < 0) {
                    preceding++;
                }
            }
        }

        evidence.put("score", score);
        evidence.put("rank", higher + preceding + 1);
        evidence.put("best", higher + 1);
        evidence.put("worst", higher + tied);
        evidence.put("tie_count", tied);
        evidence.put("native_rank", truth.getRank());

        return evidence;
    }

    private static List<String> identifiers(List<TermId> terms) {
        return terms.stream().map(TermId::getValue).collect(Collectors.toList());
    }

    private static void inspect(Ontology ontology, Map<TermId, HpoDisease> diseases, Map<String, Object> audit) {
        Map<String, List<String>> parents = new LinkedHashMap<>();
        Map<String, Object> profiles = new LinkedHashMap<>();

        for (TermId term : ontology.getNonObsoleteTermIds()) {
            parents.put(term.getValue(), identifiers(new ArrayList<>(ontology.getParentTermIds(term))));
        }

        for (HpoDisease disease : diseases.values()) {
            List<Object> positive = new ArrayList<>();
            disease.getPhenotypicAbnormalities().forEach(annotation -> positive.add(
                List.of(annotation.getTermId().getValue(), annotation.getFrequency())));
            profiles.put(disease.getDiseaseDatabaseId().getValue(), Map.of(
                "positive", positive, "negative", identifiers(disease.getNegativeAnnotations()),
                "inheritance", identifiers(disease.getModesOfInheritance()),
                "modifiers", identifiers(disease.getClinicalModifiers()), "course", identifiers(disease.getClinicalCourseList())));
        }

        audit.put("parents", parents);
        audit.put("profiles", profiles);
    }
}
