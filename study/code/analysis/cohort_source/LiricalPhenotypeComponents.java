/* Replay the native phenotype component, without variants or rank changes.
 * The loader options mirror LiricalBuilder 2.4.1 with Orphanet disabled.
 * These are component calculations, not reconstructed whole-patient outputs.
 */
import java.nio.file.*;
import java.util.*;
import org.monarchinitiative.phenol.io.MinimalOntologyLoader;
import org.monarchinitiative.phenol.ontology.data.TermId;
import org.monarchinitiative.phenol.annotations.io.hpo.*;
import org.monarchinitiative.lirical.core.likelihoodratio.*;

public class LiricalPhenotypeComponents {
    public static void main(String[] args) throws Exception {
        var ontology=MinimalOntologyLoader.loadOntology(Path.of(args[0]).toFile());
        var options=HpoDiseaseLoaderOptions.of(Set.of(DiseaseDatabase.OMIM,DiseaseDatabase.DECIPHER),
            true,HpoDiseaseLoaderOptions.DEFAULT_COHORT_SIZE);
        var diseases=HpoDiseaseLoaders.defaultLoader(ontology,options).load(Path.of(args[1]));
        var calculator=new PhenotypeLikelihoodRatio(ontology,diseases);
        var graphs=new HashMap<String,InducedDiseaseGraph>();
        var seen=new HashSet<String>();
        int count=0;
        try(var out=Files.newBufferedWriter(Path.of(args[3]))) {
            out.write("patient_id\tdisease_id\tquery_sign\tquery_hpo_id\tmatching_hpo_id\tmatch_type\tlikelihood_ratio\n");
            for(var line:Files.readAllLines(Path.of(args[2]))) {
                var f=line.split("\t",-1);
                if(f.length!=4 || !seen.add(line))throw new IllegalArgumentException("Malformed/duplicate query");
                var disease=diseases.diseaseById(TermId.of(f[1]));
                if(disease.isEmpty()) {
                    out.write(String.join("\t",f[0],f[1],f[2],f[3],"","DISEASE_NOT_LOADED","")+"\n");
                    continue;
                }
                var graph=graphs.computeIfAbsent(f[1],key->InducedDiseaseGraph.create(disease.get(),ontology));
                var query=TermId.of(f[3]);
                var match=switch(f[2]) {
                    case "observed" -> calculator.lrForObservedTerm(query,graph);
                    case "excluded" -> calculator.lrForExcludedTerm(query,graph);
                    default -> throw new IllegalArgumentException("Unknown sign");
                };
                if(!Double.isFinite(match.lr()) || match.lr()<0)throw new IllegalArgumentException("Invalid LR");
                out.write(String.join("\t",f[0],f[1],f[2],f[3],
                    match.matchingTerm()==null?"":match.matchingTerm().getValue(),
                    match.matchType().name(),Double.toString(match.lr()))+"\n");
                count++;
            }
        }
        System.out.println("COMPONENT_CALCULATIONS\t"+count);
    }
}
