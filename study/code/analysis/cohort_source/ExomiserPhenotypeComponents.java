/* Replay the native human-model component, without changing annotations or
 * running variant filtering, other-species models, PPI scoring or gene ranking.
 * HiPhivePriority.scoreModels uses forMultiCrossSpecies with the HUMAN query
 * match even for HUMAN models. Retain that exact call; do not substitute a
 * superficially similar same-species scoring API.
 */
import java.io.*;
import java.nio.file.*;
import java.util.*;
import com.zaxxer.hikari.HikariDataSource;
import org.monarchinitiative.exomiser.core.phenotype.*;
import org.monarchinitiative.exomiser.core.phenotype.dao.*;
import org.monarchinitiative.exomiser.core.phenotype.service.*;
import org.monarchinitiative.exomiser.core.prioritisers.model.*;
import org.monarchinitiative.exomiser.core.prioritisers.service.*;

public class ExomiserPhenotypeComponents {
    public static void main(String[] args) throws Exception {
        String base=args[0].replaceFirst("\\.(mv|h2)\\.db$","");
        var ds=new HikariDataSource();ds.setJdbcUrl("jdbc:h2:file:"+base+";SCHEMA=exomiser;MODE=PostgreSQL;IFEXISTS=TRUE;ACCESS_MODE_DATA=r;TRACE_LEVEL_FILE=0");
        ds.setUsername("sa");ds.setPassword("");ds.setMaximumPoolSize(2);
        var ontology=new OntologyServiceImpl(new HumanPhenotypeOntologyDao(ds),new MousePhenotypeOntologyDao(ds),new ZebraFishPhenotypeOntologyDao(ds));
        var service=new PhenotypeMatchService(ontology);
        Map<Integer,List<GeneModel>> models=new HashMap<>();
        for(var model:new ModelServiceImpl(ds).getHumanGeneDiseaseModels())models.computeIfAbsent(model.entrezGeneId(),k->new ArrayList<>()).add(model);
        try(var out=Files.newBufferedWriter(Path.of(args[2]))) {
            out.write("patient_id\tgene_id\tmodel_id\tdisease_id\tmodel_score\tquery\tmatch\tlcs\tic\tsimj\tterm_score\tstatus\n");
            int patients=0,modelCount=0,terms=0;
            for(String line:Files.readAllLines(Path.of(args[1]))) {
                var f=line.split("\t",-1);if(f.length!=3)throw new IllegalArgumentException("Expected three query fields");
                int gene=Integer.parseInt(f[1]);patients++;
                if(!models.containsKey(gene)){out.write(f[0]+"\t"+gene+"\t\t\t\t\t\t\t\t\t\tno_native_human_model\n");continue;}
                var query=service.makePhenotypeTermsFromHpoIds(Arrays.asList(f[2].split(",")));
                var matcher=service.getHumanPhenotypeMatcherForTerms(query);
                if(matcher.getQueryPhenotypeMatch().getBestPhenotypeMatches().isEmpty()){
                    out.write(f[0]+"\t"+gene+"\t\t\t\t\t\t\t\t\t\tno_native_query_matches\n");continue;
                }
                ModelScorer<GeneModel> scorer=PhenodigmModelScorer.forMultiCrossSpecies(matcher.getQueryPhenotypeMatch(),matcher);
                for(var model:models.get(gene)) {
                    var scored=scorer.scoreModel(model);modelCount++;
                    var disease=((GeneDiseaseModel)model).disease().diseaseId();
                    if(scored.bestPhenotypeMatches().isEmpty()){
                        out.write(f[0]+"\t"+gene+"\t"+model.id()+"\t"+disease+"\t"+scored.score()+"\t\t\t\t\t\t\tno_native_model_matches\n");continue;
                    }
                    for(var match:scored.bestPhenotypeMatches()) {
                        out.write(String.join("\t",f[0],f[1],model.id(),disease,Double.toString(scored.score()),
                            match.queryPhenotypeId(),match.matchPhenotypeId(),match.lcs().id(),Double.toString(match.ic()),
                            Double.toString(match.simJ()),Double.toString(match.score()),"native_component")+"\n");terms++;
                    }
                }
                if(patients%100==0)System.out.println("PROGRESS\t"+patients+"\t"+terms);
            }
            System.out.println("COMPLETE\tpatients="+patients+"\tmodels="+modelCount+"\tterms="+terms);
        } finally {ds.close();}
    }
}
