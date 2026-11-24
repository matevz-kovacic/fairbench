/*
 * Unit:     tools.native-conversion.BuildTranscriptDatabase
 * Layer:    tool (compiled and run against the pinned engine's Jannovar only)
 * Purpose:  Rebuild one release's transcript database from the dump of its own file, through the pinned
 *           engine's own library, so that the engine can open the era's transcripts at all.
 * Usage:    java -cp <classes>;<lib/*> BuildTranscriptDatabase <dump> <out .ser>
 * Contract: **Every value written comes from the dump of that release's own file.** No transcript, no
 *           contig and no sequence enters from another release or from any present-day source. The
 *           output is the era's gene models in the container the pinned library reads, and nothing
 *           more.
 *
 *           **Three fields the era did not record are written as the absence they are.** Jannovar 0.41
 *           added a sequence alignment and two discrepancy flags to its transcript model. The era's
 *           model has no such concept, so `hasSubstitutions` and `hasIndels` are false and the
 *           alignment is the ungapped one over the transcript's own length -- the value that means
 *           "no discrepancy between transcript and reference was recorded". Inventing anything else
 *           would be asserting a fact about 2017 data that nobody measured. These three are declared
 *           translations in the certificate, exactly as a frequency the target format cannot carry is.
 *
 *           **The rebuild is not trusted.** It is certified by dumping the file this writes with the
 *           same dumper and comparing it, field by field, with the dump it was built from.
 */

import com.google.common.collect.ImmutableList;
import de.charite.compbio.jannovar.data.JannovarData;
import de.charite.compbio.jannovar.data.JannovarDataSerializer;
import de.charite.compbio.jannovar.data.ReferenceDictionary;
import de.charite.compbio.jannovar.data.ReferenceDictionaryBuilder;
import de.charite.compbio.jannovar.reference.Alignment;
import de.charite.compbio.jannovar.reference.GenomeInterval;
import de.charite.compbio.jannovar.reference.PositionType;
import de.charite.compbio.jannovar.reference.Strand;
import de.charite.compbio.jannovar.reference.TranscriptModel;

import java.io.BufferedReader;
import java.io.InputStreamReader;
import java.nio.charset.StandardCharsets;
import java.nio.file.Files;
import java.nio.file.Paths;
import java.util.ArrayList;
import java.util.LinkedHashMap;
import java.util.List;
import java.util.Map;

public final class BuildTranscriptDatabase {

    public static void main(String[] args) throws Exception {
        if (args.length != 2) {
            System.err.println("usage: BuildTranscriptDatabase <dump> <out .ser>");
            System.exit(2);
        }

        long started = System.currentTimeMillis();
        ReferenceDictionaryBuilder building = new ReferenceDictionaryBuilder();
        List<String[]> transcripts = new ArrayList<String[]>();
        int contigs = 0, spellings = 0, declared = -1;

        try (BufferedReader reading = new BufferedReader(new InputStreamReader(
                Files.newInputStream(Paths.get(args[0])), StandardCharsets.UTF_8), 1 << 20)) {
            String line;

            while ((line = reading.readLine()) != null) {
                if (line.startsWith("# transcripts\t")) {
                    declared = Integer.parseInt(line.split("\t")[1]);

                    continue;
                }

                if (line.startsWith("#")) {

                    continue;
                }

                String[] parts = line.split("\t", -1);

                if (parts[0].equals("C")) {
                    building.putContigName(Integer.parseInt(parts[1]), parts[2]);
                    building.putContigLength(Integer.parseInt(parts[1]), Integer.parseInt(parts[3]));
                    contigs++;
                } else if (parts[0].equals("N")) {
                    building.putContigID(parts[1], Integer.parseInt(parts[2]));
                    spellings++;
                } else if (parts[0].equals("T")) {
                    transcripts.add(parts);
                }
            }
        }

        if (declared != transcripts.size()) {
            System.err.println("ABORT: the dump declares " + declared + " transcripts and carries "
                    + transcripts.size());
            System.exit(1);
        }

        ReferenceDictionary dictionary = building.build();
        ImmutableList.Builder<TranscriptModel> models = ImmutableList.builder();

        for (String[] parts : transcripts) {
            models.add(model(dictionary, parts));
        }

        ImmutableList<TranscriptModel> built = models.build();
        JannovarData data = new JannovarData(dictionary, built);
        new JannovarDataSerializer(args[1]).save(data);

        System.out.println("read      " + transcripts.size() + " transcripts, " + contigs
                + " contigs, " + spellings + " contig spellings");
        System.out.println("built     " + built.size() + " transcript models");
        System.out.println("wrote     " + args[1] + " in "
                + ((System.currentTimeMillis() - started) / 1000) + "s");
        System.out.println("declared  hasSubstitutions=false hasIndels=false "
                + "alignment=ungapped over the transcript's own length");
    }

    private static TranscriptModel model(ReferenceDictionary dictionary, String[] parts) {
        String accession = parts[1], symbol = parts[2], geneId = parts[3], sequence = parts[9];
        int level = Integer.parseInt(parts[4]);
        GenomeInterval tx = interval(dictionary, parts[5]);
        GenomeInterval cds = interval(dictionary, parts[6]);
        ImmutableList.Builder<GenomeInterval> exons = ImmutableList.builder();

        if (!parts[7].isEmpty()) {
            for (String one : parts[7].split(";")) {
                exons.add(interval(dictionary, one));
            }
        }

        Map<String, String> alternatives = new LinkedHashMap<String, String>();

        if (!parts[8].isEmpty()) {
            for (String pair : parts[8].split(";")) {
                int at = pair.indexOf('=');
                alternatives.put(pair.substring(0, at), pair.substring(at + 1));
            }
        }

        return new TranscriptModel(accession, symbol, tx, cds, exons.build(), sequence, geneId, level,
                                   false, false, alternatives,
                                   Alignment.createUngappedAlignment(sequence.length()));
    }

    private static GenomeInterval interval(ReferenceDictionary dictionary, String written) {
        String[] parts = written.split(":");

        return new GenomeInterval(dictionary, Strand.valueOf(parts[0]), Integer.parseInt(parts[1]),
                                  Integer.parseInt(parts[2]), Integer.parseInt(parts[3]),
                                  PositionType.ZERO_BASED);
    }
}
