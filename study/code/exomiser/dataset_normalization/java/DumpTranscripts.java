/*
 * Unit:     tools.native-conversion.DumpTranscripts
 * Layer:    tool (compiled twice, against two Jannovar versions, and run under each)
 * Purpose:  Write out every field of every transcript in one Jannovar transcript database, in a fixed
 *           order, so that the era's own library and the pinned engine's library can be made to state
 *           the same thing about the same data and be compared.
 * Usage:    java -cp <classes>;<jannovar jar>;<lib/*> DumpTranscripts <in .ser> <out dump>
 * Contract: **This source compiles against 0.23, 0.24 and 0.41 unchanged**, because it touches only the
 *           getters those versions share. That is the whole point: the dump of the release's own file
 *           read by the era's library, and the dump of the rebuilt file read by the pinned library, are
 *           produced by the same code, so a difference between them is a difference in the data and
 *           never a difference in how it was read.
 *
 *           **Every interval carries its own strand and contig.** A transcript's CDS and exons are
 *           stored in the strand's own coordinate space, so dumping a position without the strand it
 *           was measured on would compare two numbers that mean different things. The three extra
 *           fields 0.41 added -- the sequence alignment and the two discrepancy flags -- are not
 *           dumped: they do not exist in the era's model, so including them would compare a field
 *           against nothing. They are declared in the certificate instead.
 *
 *           Nothing is written but the dump, and the input is opened read-only by the library.
 */

import com.google.common.collect.ImmutableList;
import com.google.common.collect.ImmutableMap;
import com.google.common.collect.ImmutableSortedMap;
import de.charite.compbio.jannovar.data.JannovarData;
import de.charite.compbio.jannovar.data.JannovarDataSerializer;
import de.charite.compbio.jannovar.data.ReferenceDictionary;
import de.charite.compbio.jannovar.reference.GenomeInterval;
import de.charite.compbio.jannovar.reference.TranscriptModel;

import java.io.BufferedWriter;
import java.io.OutputStreamWriter;
import java.io.Writer;
import java.nio.charset.StandardCharsets;
import java.nio.file.Files;
import java.nio.file.Paths;
import java.nio.file.Path;
import java.io.InputStream;
import java.util.Arrays;
import java.util.ArrayList;
import java.util.Collections;
import java.util.List;
import java.util.Map;

public final class DumpTranscripts {

    public static void main(String[] args) throws Exception {
        if (args.length != 2) {
            System.err.println("usage: DumpTranscripts <in .ser> <out dump>");
            System.exit(2);
        }

        long started = System.currentTimeMillis();
        JannovarData data = load(Paths.get(args[0]));
        ReferenceDictionary dictionary = data.getRefDict();
        Map<String, TranscriptModel> byAccession = data.getTmByAccession();
        List<String> accessions = new ArrayList<String>(byAccession.keySet());
        Collections.sort(accessions);

        try (Writer out = new BufferedWriter(new OutputStreamWriter(
                Files.newOutputStream(Paths.get(args[1])), StandardCharsets.UTF_8), 1 << 20)) {
            ImmutableMap<Integer, String> names = dictionary.getContigIDToName();
            ImmutableMap<Integer, Integer> lengths = dictionary.getContigIDToLength();
            List<Integer> ids = new ArrayList<Integer>(names.keySet());
            Collections.sort(ids);

            out.write("# contigs\t" + ids.size() + "\n");

            for (Integer id : ids) {
                out.write("C\t" + id + "\t" + names.get(id) + "\t" + lengths.get(id) + "\n");
            }

            // The name-to-id map is not the inverse of the id-to-name map: several names (1, chr1,
            // CM000663.2) point at one id, and the engine resolves a VCF's contig names through it.
            ImmutableMap<String, Integer> toId = dictionary.getContigNameToID();
            List<String> spellings = new ArrayList<String>(toId.keySet());
            Collections.sort(spellings);

            out.write("# spellings\t" + spellings.size() + "\n");

            for (String spelling : spellings) {
                out.write("N\t" + spelling + "\t" + toId.get(spelling) + "\n");
            }

            out.write("# transcripts\t" + accessions.size() + "\n");

            for (String accession : accessions) {
                out.write(line(byAccession.get(accession)));
            }

            out.write("# end\t" + accessions.size() + "\t" + ids.size() + "\n");
        }

        System.out.println("dumped    " + accessions.size() + " transcripts and "
                + dictionary.getContigIDToName().size() + " contigs in "
                + ((System.currentTimeMillis() - started) / 1000) + "s");
        System.out.println("from      " + args[0]);
        System.out.println("to        " + args[1]);
    }

    private static JannovarData load(Path path) throws Exception {
        byte[] header;
        try (InputStream input = Files.newInputStream(path)) {
            header = input.readNBytes(4);
        }
        if (Arrays.equals(header, new byte[]{'J', 'T', 'P', 'B'})) {
            // Reflection keeps the same dumper compilable against historical Jannovar,
            // which has no Exomiser Protobuf loader. No fallback after a corrupt read.
            Class<?> loader = Class.forName("org.monarchinitiative.exomiser.core.genome.jannovar.JannovarDataProtoSerialiser");
            return (JannovarData) loader.getMethod("load", Path.class).invoke(null, path);
        }
        if (!Arrays.equals(header, new byte[]{'J', 'V', 'D', 'B'})) {
            throw new IllegalArgumentException("Unknown transcript container");
        }
        return new JannovarDataSerializer(path.toString()).load();
    }

    private static String line(TranscriptModel model) {
        StringBuilder held = new StringBuilder(256);
        held.append("T\t").append(model.getAccession())
            .append('\t').append(model.getGeneSymbol())
            .append('\t').append(model.getGeneID())
            .append('\t').append(model.getTranscriptSupportLevel())
            .append('\t').append(interval(model.getTXRegion()))
            .append('\t').append(interval(model.getCDSRegion()))
            .append('\t');

        ImmutableList<GenomeInterval> exons = model.getExonRegions();

        for (int at = 0; at < exons.size(); at++) {
            held.append(at == 0 ? "" : ";").append(interval(exons.get(at)));
        }

        held.append('\t');
        ImmutableSortedMap<String, String> alternatives = model.getAltGeneIDs();
        boolean first = true;

        for (Map.Entry<String, String> entry : alternatives.entrySet()) {
            held.append(first ? "" : ";").append(entry.getKey()).append('=').append(entry.getValue());
            first = false;
        }

        held.append('\t').append(model.getSequence()).append('\n');

        return held.toString();
    }

    private static String interval(GenomeInterval region) {
        if (region == null) {

            return "-";
        }

        return region.getStrand().name() + ":" + region.getChr() + ":"
                + region.getBeginPos() + ":" + region.getEndPos();
    }
}
