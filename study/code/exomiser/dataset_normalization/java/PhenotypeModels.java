/* Unit: PhenotypeModels. Inspection adapter: compare the models the pinned consumer loads.
 * Read through ModelServiceImpl, including its list expansion and inheritance decoding.
 * Hash complete, length-delimited model records; sort their hashes to ignore SQL row order.
 * An SQL error logged and swallowed by the vendor is still an inspection failure.
 */
import java.io.*;
import java.nio.charset.StandardCharsets;
import java.security.MessageDigest;
import java.util.*;
import org.h2.jdbcx.JdbcDataSource;
import org.slf4j.LoggerFactory;
import ch.qos.logback.classic.Level;
import ch.qos.logback.classic.Logger;
import ch.qos.logback.classic.spi.ILoggingEvent;
import ch.qos.logback.core.AppenderBase;
import org.monarchinitiative.exomiser.core.prioritisers.model.*;
import org.monarchinitiative.exomiser.core.prioritisers.service.ModelService;
import org.monarchinitiative.exomiser.core.prioritisers.service.ModelServiceImpl;

public class PhenotypeModels {
    public static void main(String[] args) throws Exception {
        JdbcDataSource database = new JdbcDataSource();
        database.setURL(args[0]);
        database.setUser("sa");
        database.setPassword("");
        Errors errors = new Errors();
        errors.start();
        Logger logger = (Logger) LoggerFactory.getLogger(ModelService.class);
        logger.addAppender(errors);
        try {
            ModelService service = new ModelServiceImpl(database);
            audit("HUMAN", service.getHumanGeneDiseaseModels(), errors);
            audit("MOUSE", service.getMouseGeneOrthologModels(), errors);
            audit("FISH", service.getFishGeneOrthologModels(), errors);
            System.out.println("MODELS_COMPLETE\t3");
        } finally {
            logger.detachAppender(errors);
            errors.stop();
        }
    }

    private static void audit(String channel, List<GeneModel> models, Errors errors) throws Exception {
        if (errors.failure != null) throw new IllegalStateException(errors.failure);
        MessageDigest digest = MessageDigest.getInstance("SHA-256");
        List<String> records = new ArrayList<>();
        long terms = 0;
        for (GeneModel model : models) {
            ByteArrayOutputStream buffer = new ByteArrayOutputStream();
            try (DataOutputStream record = new DataOutputStream(buffer)) {
                field(record, model.id());
                field(record, model.organism().name());
                record.writeInt(model.entrezGeneId());
                field(record, model.humanGeneSymbol());
                switch (model) {
                    case GeneDiseaseModel disease -> {
                        field(record, "disease");
                        field(record, disease.disease().diseaseId());
                        field(record, disease.disease().diseaseName());
                        field(record, disease.disease().diseaseType().name());
                        field(record, disease.disease().inheritanceMode().name());
                    }
                    case GeneOrthologModel ortholog -> {
                        field(record, "ortholog");
                        field(record, ortholog.modelGeneId());
                        field(record, ortholog.modelGeneSymbol());
                    }
                    default -> throw new IllegalArgumentException("Unrecognized model: " + model.getClass());
                }
                record.writeInt(model.phenotypeIds().size());
                for (String term : model.phenotypeIds()) field(record, term);
                terms += model.phenotypeIds().size();
            }
            records.add(HexFormat.of().formatHex(digest.digest(buffer.toByteArray())));
        }
        Collections.sort(records);
        for (String record : records) digest.update(HexFormat.of().parseHex(record));
        System.out.println("MODELS\t" + channel + "\t" + models.size() + "\t" + terms + "\t"
                           + HexFormat.of().formatHex(digest.digest()));
    }

    private static void field(DataOutputStream record, String value) throws IOException {
        if (value == null) {
            record.writeInt(-1);
            return;
        }
        byte[] encoded = value.getBytes(StandardCharsets.UTF_8);
        record.writeInt(encoded.length);
        record.write(encoded);
    }

    private static class Errors extends AppenderBase<ILoggingEvent> {
        String failure;
        @Override protected void append(ILoggingEvent event) {
            if (event.getLevel().isGreaterOrEqual(Level.ERROR)) failure = event.getFormattedMessage();
        }
    }
}
