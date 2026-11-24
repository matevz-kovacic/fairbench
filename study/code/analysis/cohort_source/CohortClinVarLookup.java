/* Read exact causal alleles through the frozen Exomiser 15.1.0 store codec.
 * A matching record establishes resource exposure, not per-case score use.
 */
import java.nio.file.*;
import java.nio.charset.StandardCharsets;
import java.security.MessageDigest;
import java.util.HexFormat;
import org.h2.mvstore.MVStore;
import org.monarchinitiative.exomiser.core.genome.dao.serialisers.MvStoreUtil;
import org.monarchinitiative.exomiser.core.proto.AlleleProto;
import com.google.protobuf.util.JsonFormat;

public class CohortClinVarLookup {
    public static void main(String[] args) throws Exception {
        try (var store = new MVStore.Builder().fileName(args[0]).readOnly().open();
             var output = Files.newBufferedWriter(Path.of(args[2]), StandardCharsets.UTF_8)) {
            if (!store.hasMap("clinvar")) throw new IllegalStateException("Missing native ClinVar map");
            var map = MvStoreUtil.openClinVarMVMap(store);
            var printer = JsonFormat.printer().preservingProtoFieldNames().omittingInsignificantWhitespace();
            output.write("patient_id\tchr\tpos\tref\talt\tfound\tpayload_sha256\tclinvar_json\n");
            int count = 0, found = 0;
            for (String line : Files.readAllLines(Path.of(args[1]))) {
                String[] f = line.split("\t", -1);
                if (f.length != 5) throw new IllegalArgumentException("Expected five query columns");
                var key = AlleleProto.AlleleKey.newBuilder().setChr(Integer.parseInt(f[1]))
                    .setPosition(Integer.parseInt(f[2])).setRef(f[3]).setAlt(f[4]).build();
                var value = map.get(key);
                output.write(line + "\t" + (value != null));
                if (value == null) output.write("\t\t");
                else {
                    found++;
                    output.write("\t" + HexFormat.of().formatHex(MessageDigest.getInstance("SHA-256").digest(value.toByteArray()))
                        + "\t" + printer.print(value));
                }
                output.write("\n"); count++;
            }
            System.out.println("COMPLETE\tqueries=" + count + "\tfound=" + found + "\tstore_records=" + map.sizeAsLong());
        }
    }
}
