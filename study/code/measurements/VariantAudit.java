/* Read-only exact-key queries in the stores actually supplied to the ranker.
 * The engine's own serializers decode the records. Presence is NOT evidence
 * that a record comes from this patient or changes the diagnostic ranking.
 */
import java.nio.file.*;
import java.nio.charset.StandardCharsets;
import java.security.MessageDigest;
import java.util.*;
import org.h2.mvstore.MVStore;
import org.monarchinitiative.exomiser.core.genome.dao.serialisers.MvStoreUtil;
import org.monarchinitiative.exomiser.core.proto.AlleleProto;

public class VariantAudit {
  public static void main(String[] args) throws Exception {
    try (var alleles = new MVStore.Builder().fileName(args[0]).readOnly().open();
         var clinvar = new MVStore.Builder().fileName(args[1]).readOnly().open();
         var out = Files.newBufferedWriter(Path.of(args[3]), StandardCharsets.UTF_8)) {
      if (!alleles.hasMap("alleles") || !clinvar.hasMap("clinvar"))
        throw new IllegalStateException("Required native variant maps absent");
      var a = MvStoreUtil.openAlleleMVMap(alleles);
      var c = MvStoreUtil.openClinVarMVMap(clinvar);
      out.write("patient_id\tchr\tpos\tref\talt\tstore\tfound\tpayload_sha256\tpayload_base64\ttext_base64\n");
      for (String line : Files.readAllLines(Path.of(args[2]))) {
        String[] f = line.split("\t", -1);
        if (f.length != 5) throw new IllegalArgumentException("Five query fields required");
        var key = AlleleProto.AlleleKey.newBuilder().setChr(Integer.parseInt(f[1]))
            .setPosition(Integer.parseInt(f[2])).setRef(f[3]).setAlt(f[4]).build();
        var av = a.get(key); var cv = c.get(key);
        write(out, line, "alleles", av == null ? null : av.toByteArray(), av == null ? null : av.toString());
        write(out, line, "clinvar", cv == null ? null : cv.toByteArray(), cv == null ? null : cv.toString());
      }
    }
  }
  static void write(java.io.Writer out, String key, String kind, byte[] bytes, String text) throws Exception {
    out.write(key + "\t" + kind + "\t" + (bytes != null));
    if (bytes != null) out.write("\t" + HexFormat.of().formatHex(MessageDigest.getInstance("SHA-256").digest(bytes))
        + "\t" + Base64.getEncoder().encodeToString(bytes)
        + "\t" + Base64.getEncoder().encodeToString(text.getBytes(StandardCharsets.UTF_8)));
    else out.write("\t\t\t");
    out.write("\n");
  }
}
