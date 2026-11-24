/* Native model export using the same consumer and model-digest convention as
 * the completed historical conversion checks. Reads original stores only.
 * No scores, associations, resources or ranking configurations are changed.
 */
import java.io.*;
import java.nio.file.*;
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
import org.monarchinitiative.exomiser.core.prioritisers.service.*;

public class NativeHumanProfiles {
    public static void main(String[] args) throws Exception {
        String base=args[0].replaceFirst("\\.(mv|h2)\\.db$","");
        String url="jdbc:h2:file:"+base+";SCHEMA=exomiser;MODE=PostgreSQL;IFEXISTS=TRUE;ACCESS_MODE_DATA=r;TRACE_LEVEL_FILE=0"
            +(args[0].endsWith(".h2.db")?";MV_STORE=FALSE":"");
        var database=new JdbcDataSource();database.setURL(url);database.setUser("sa");database.setPassword("");
        var errors=new Errors();errors.start();var logger=(Logger)LoggerFactory.getLogger(ModelService.class);logger.addAppender(errors);
        try {
            var models=new ModelServiceImpl(database).getHumanGeneDiseaseModels();
            if(errors.failure!=null)throw new IllegalStateException(errors.failure);
            MessageDigest digest=MessageDigest.getInstance("SHA-256");var hashes=new ArrayList<String>();long terms=0;
            try(var output=Files.newBufferedWriter(Path.of(args[1]))) {
                output.write("DISEASE_ID\tGENE_ID\tDISEASENAME\tTYPE\tINHERITANCE\tHP_ID\n");
                for(var model:models) {
                    if(!(model instanceof GeneDiseaseModel d))throw new IllegalArgumentException("Non-disease human model");
                    var buffer=new ByteArrayOutputStream();
                    try(var record=new DataOutputStream(buffer)) {
                        field(record,model.id());field(record,model.organism().name());record.writeInt(model.entrezGeneId());field(record,model.humanGeneSymbol());
                        field(record,"disease");field(record,d.disease().diseaseId());field(record,d.disease().diseaseName());
                        field(record,d.disease().diseaseType().name());field(record,d.disease().inheritanceMode().name());
                        record.writeInt(model.phenotypeIds().size());
                        for(String term:model.phenotypeIds())field(record,term);
                        terms+=model.phenotypeIds().size();
                    }
                    hashes.add(HexFormat.of().formatHex(digest.digest(buffer.toByteArray())));
                    output.write(String.join("\t",d.disease().diseaseId(),Integer.toString(model.entrezGeneId()),
                        safe(d.disease().diseaseName()),d.disease().diseaseType().name(),d.disease().inheritanceMode().name(),
                        String.join(",",model.phenotypeIds()))+"\n");
                }
            }
            Collections.sort(hashes);for(String h:hashes)digest.update(HexFormat.of().parseHex(h));
            System.out.println("MODELS\tHUMAN\t"+models.size()+"\t"+terms+"\t"+HexFormat.of().formatHex(digest.digest()));
        } finally {logger.detachAppender(errors);errors.stop();}
    }
    static String safe(String s){return s==null?"\\N":s.replace("\\","\\\\").replace("\t","\\t").replace("\r","\\r").replace("\n","\\n");}
    static void field(DataOutputStream out,String value)throws IOException {
        if(value==null){out.writeInt(-1);return;}byte[] b=value.getBytes(StandardCharsets.UTF_8);out.writeInt(b.length);out.write(b);
    }
    static class Errors extends AppenderBase<ILoggingEvent>{String failure;protected void append(ILoggingEvent e){if(e.getLevel().isGreaterOrEqual(Level.ERROR))failure=e.getFormattedMessage();}}
}
