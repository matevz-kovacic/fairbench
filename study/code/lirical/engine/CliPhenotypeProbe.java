import java.nio.file.Path;
import java.util.Arrays;
import com.fasterxml.jackson.databind.ObjectMapper;
import com.fasterxml.jackson.datatype.jdk8.Jdk8Module;
import org.monarchinitiative.lirical.cli.cmd.PrioritizeCommand;
import org.monarchinitiative.lirical.core.sanitize.*;
import org.monarchinitiative.lirical.core.analysis.AnalysisData;
import org.monarchinitiative.lirical.core.model.GenesAndGenotypes;
import org.monarchinitiative.lirical.core.model.Sex;
import org.monarchinitiative.phenol.io.MinimalOntologyLoader;
import picocli.CommandLine;

/** Test-only native CLI input path. Does not score diseases or variants. */
public final class CliPhenotypeProbe extends PrioritizeCommand {
    public static void main(String[] args) throws Exception {
        var command = new CliPhenotypeProbe();
        new CommandLine(command).parseArgs(Arrays.copyOfRange(args, 3, args.length));
        var ontology = MinimalOntologyLoader.loadOntology(Path.of(args[0]).toFile());
        var type = args[1].equals("MINIMAL") ? SanitizerType.MINIMAL : SanitizerType.COMPREHENSIVE;
        var result = new InputSanitizerFactory(ontology).forType(type).sanitize(command.procureSanitationInputs());
        if (result.hasErrors()) throw new IllegalArgumentException(result.issues().toString());
        var clean = result.sanitizedInputs();
        var data = AnalysisData.of("PATIENT", null, Sex.UNKNOWN,
            clean.presentHpoTerms(), clean.excludedHpoTerms(), GenesAndGenotypes.empty());
        new ObjectMapper().registerModule(new Jdk8Module()).writeValue(Path.of(args[2]).toFile(), data);
    }
}
