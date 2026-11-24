/* Unit: TranscriptProtoFixture. Test adapter using the pinned vendor's Protobuf writer. */
import de.charite.compbio.jannovar.data.JannovarDataSerializer;
import org.monarchinitiative.exomiser.core.genome.jannovar.JannovarDataProtoSerialiser;
import java.nio.file.Paths;

public class TranscriptProtoFixture {
    public static void main(String[] args) throws Exception {
        JannovarDataProtoSerialiser.save(Paths.get(args[1]), new JannovarDataSerializer(args[0]).load());
    }
}
