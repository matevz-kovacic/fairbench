/* Unit: TranscriptFixture. Test adapter compiled with both historical Jannovar versions. */
import com.google.common.collect.ImmutableList;
import de.charite.compbio.jannovar.data.*;
import de.charite.compbio.jannovar.reference.*;
import java.util.HashMap;

public class TranscriptFixture {
    public static void main(String[] args) throws Exception {
        ReferenceDictionaryBuilder builder = new ReferenceDictionaryBuilder();
        builder.putContigName(1, "1"); builder.putContigLength(1, 10000);
        builder.putContigID("1", 1); builder.putContigID("chr1", 1);
        ReferenceDictionary dictionary = builder.build();
        GenomeInterval tx = new GenomeInterval(dictionary, Strand.FWD, 1, 100, 109, PositionType.ZERO_BASED);
        TranscriptModel model = new TranscriptModel("ENSTTEST", "TEST", tx, tx, ImmutableList.of(tx),
            "ATGAAATAA", "ENSGTEST", 1, new HashMap<String,String>());
        new JannovarDataSerializer(args[0]).save(new JannovarData(dictionary, ImmutableList.of(model)));
    }
}
