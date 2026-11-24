/* Exercise the actual consumer queries; a swallowed SQL exception is a failure.
 * A synthetic deletion forces both structural-variant paths even when the patient
 * integration fixture has no structural variant surviving its filters.
 */
import ch.qos.logback.classic.Level;
import ch.qos.logback.classic.Logger;
import ch.qos.logback.classic.spi.ILoggingEvent;
import ch.qos.logback.core.AppenderBase;
import org.h2.jdbcx.JdbcDataSource;
import org.slf4j.LoggerFactory;
import org.monarchinitiative.exomiser.core.genome.GenomeAssembly;
import org.monarchinitiative.exomiser.core.genome.dao.SvFrequencyDao;
import org.monarchinitiative.exomiser.core.genome.dao.SvPathogenicityDao;
import org.monarchinitiative.exomiser.core.model.Variant;
import org.monarchinitiative.exomiser.core.model.VariantEvaluation;
import org.monarchinitiative.svart.Coordinates;
import org.monarchinitiative.svart.Strand;

public class NativeGenomeQueries {
    public static void main(String[] args) {
        JdbcDataSource database = new JdbcDataSource();
        database.setURL(args[0]);
        database.setUser("sa");
        database.setPassword("");
        GenomeAssembly assembly = switch (args[1]) {
            case "hg19" -> GenomeAssembly.HG19;
            case "hg38" -> GenomeAssembly.HG38;
            default -> throw new IllegalArgumentException("Unsupported assembly: " + args[1]);
        };
        Variant probe = VariantEvaluation.builder().genomeAssembly(assembly)
                .variant(assembly.getContigById(1), Strand.POSITIVE, Coordinates.oneBased(1000000, 1001000),
                         "", "<DEL>", -1000).build();
        Logger logger = (Logger) LoggerFactory.getLogger("org.monarchinitiative.exomiser.core.genome.dao");
        Errors errors = new Errors();
        errors.start();
        logger.addAppender(errors);
        try {
            new SvFrequencyDao(database).getFrequencyData(probe);
            new SvPathogenicityDao(database).getPathogenicityData(probe);
            if (errors.failed) throw new IllegalStateException("Native structural-variant query logged an error");
            System.out.println("QUERIES_COMPLETE\t2");
        } finally {
            logger.detachAppender(errors);
            errors.stop();
        }
    }

    private static final class Errors extends AppenderBase<ILoggingEvent> {
        boolean failed;
        @Override protected void append(ILoggingEvent event) {
            if (event.getLevel().isGreaterOrEqual(Level.ERROR)) failed = true;
        }
    }
}
