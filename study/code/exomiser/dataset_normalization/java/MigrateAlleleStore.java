import com.google.protobuf.ByteString;
import com.google.protobuf.Parser;
import com.google.protobuf.UnknownFieldSet;
import org.h2.mvstore.MVMap;
import org.h2.mvstore.MVStore;
import org.monarchinitiative.exomiser.core.genome.dao.serialisers.AlleleKeyDataType;
import org.monarchinitiative.exomiser.core.genome.dao.serialisers.AllelePropertiesDataType;
import org.monarchinitiative.exomiser.core.model.pathogenicity.ClinVarData;
import org.monarchinitiative.exomiser.core.proto.AlleleProto;

import java.io.BufferedInputStream;
import java.io.DataInputStream;
import java.io.EOFException;
import java.lang.reflect.Field;
import java.nio.file.Files;
import java.nio.file.Path;
import java.nio.file.StandardCopyOption;
import java.util.List;
import java.util.Map;
import java.util.TreeMap;

/**
 * Migrate a pre-2402 allele payload into the typed fields the pinned engine reads, writing a format-3
 * store with the engine's own serialisers. Two modes: a bounded <b>shard</b>, for measurement, and a
 * <b>full</b> store, which is the only thing a conversion certificate may rest on.
 *
 * This is the writing half of a two-process pipe. The reading half is RawAlleleExport under h2-1.4.200,
 * the only engine that opens MVStore format 1; both H2 versions ship the class name
 * org.h2.mvstore.MVStore, so one JVM cannot hold both and the migration streams between two. No
 * intermediate file exists.
 *
 * <b>Why the modes are named rather than inferred.</b> An earlier version checked only that the records
 * written equalled the records that arrived, which demonstrates that this process dropped nothing and
 * says nothing at all about whether the whole store was offered to it. A bounded shard passes that check
 * exactly as a complete conversion does. So completeness is now a mode, and in full mode three counts
 * must agree: the source store's own declared entry count, the count the exporter reports having
 * exported, and the entry count of the store written here. A stream that ends without the exporter's
 * terminator is refused in both modes, because a reader killed halfway through looks like a clean
 * end-of-file to its consumer and must not be mistaken for one.
 *
 * <b>The destination name appears only on a complete store.</b> Writing goes to <out>.partial and is
 * renamed on success, so no path that a certificate can name ever holds an unfinished migration. A
 * refused run leaves the partial file where it is and names it, rather than deleting tens of gigabytes
 * of evidence about its own failure.
 *
 * <b>The mapping is the vendor's, read out of the vendor's own class.</b> AlleleProtoAdaptor holds
 * FREQUENCY_SOURCE_MAP and PATHOGENICITY_SOURCE_MAP, written in its static initialiser and never read by
 * anything -- dead code, and the only statement upstream has published about what each legacy key means.
 * They are read here by reflection rather than retyped, because a table retyped by hand is this project
 * asserting a semantics of its own. The maps give a domain enum; the typed protobuf field wants a proto
 * enum, and the bridge between them is by name: first the proto value named exactly like the legacy key,
 * which resolves KG -> KG, then the proto value named like the domain enum, which resolves
 * MUT_TASTER -> MUTATION_TASTER. A key neither leg places is reported, never guessed at.
 *
 * <b>A legacy key with no typed destination is preserved, not dropped.</b> Ten such keys exist in 2309:
 * MCAP, MPC and PRIMATE_AI, which the vendor's tables do not mention at all, and the seven EXAC_* keys,
 * which the tables do mention but whose domain values have no counterpart in the pinned engine's
 * protobuf FrequencySource -- so in this wire format there is nowhere to put them. They stay in the
 * legacy map, where the engine reads nothing from them, so the migration neither invents a destination
 * nor destroys the values. They are retained and unused: none of them is a source this project's
 * analysis configuration selects (configs/native/pilot-exome-analysis.yml), so what they cost the
 * configured experiment is nothing, and relabelling any of them as a source the engine does read would
 * be a fabrication rather than a repair.
 *
 * A mapped key is moved, not copied: it leaves the legacy map as it enters the typed field, so no value
 * exists in two places where a later reader could disagree with itself about which is authoritative.
 *
 * Usage: java RawAlleleExport &lt;store&gt; full | java MigrateAlleleStore &lt;out.mv.db&gt; full
 *        java RawAlleleExport &lt;store&gt; shard &lt;n&gt; | java MigrateAlleleStore &lt;out.mv.db&gt; shard
 */
public class MigrateAlleleStore {

    /** Match RawAlleleExport's versioned, signed 32-bit record lengths. */
    private static final int STREAM_MAGIC = 0x414C4C32; // ALL2
    private static final int TERMINATOR = -1;

    /**
     * ClinVar's review status: field 4 of the ClinVar message, a <b>string</b> before 2402 and an
     * <b>enum</b> in the pinned engine's schema, at the same field number.
     *
     * This is the second silent failure in these bytes, and it is sharper than the first. Protobuf
     * treats a field whose wire type does not match the schema as unknown: the pinned parser finds a
     * length-delimited value where it expects a varint, keeps it in the unknown-field set, and returns
     * the default for the field it was looking for -- NO_ASSERTION_PROVIDED, star rating 0, for every
     * record in the store. Nothing errors. An inventory taken with the pinned schema therefore reports
     * the review status as uniformly absent, which is what this project first reported, and it is wrong:
     * the status is there, in field 4, as a string.
     *
     * The translation is the vendor's own. `ClinVarData.ReviewStatus.parseReviewStatus` is a published
     * method of the pinned engine that maps exactly these ClinVar strings onto its enum, and the proto
     * enum is reached from the domain enum by name, as elsewhere here. An unrecognised string is counted
     * and left in the legacy field untranslated, because a status this project cannot read is not a
     * status it may invent.
     */
    private static final int LEGACY_REVIEW_STATUS = 4;

    /**
     * The project's storage reserve, enforced by the process that does the writing.
     *
     * The size of this store is an estimate measured on a bounded shard, so the run that depends on it
     * is the run that has to survive the estimate being low. Free space is therefore rechecked at every
     * commit, and a migration that would eat into the reserve stops with its partial file named rather
     * than filling the disk underneath everything else in the repository.
     */
    private static final long RESERVE = 5L * 1024 * 1024 * 1024;

    public static void main(String[] args) throws Exception {
        if (args.length != 2) {
            System.out.println("usage: java MigrateAlleleStore <out.mv.db> <shard|full>");
            System.exit(2);
        }

        Path destination = Path.of(args[0]);
        boolean full = full(args[1]);
        Path partial = Path.of(args[0] + ".partial");
        Files.deleteIfExists(partial);
        long free = partial.toAbsolutePath().getParent().toFile().getUsableSpace();
        System.out.println("# free      " + free / (1 << 30) + " GiB before writing");

        if (free < RESERVE) {
            System.out.println("RESERVE: " + free / (1 << 30) + " GiB free is already inside the 5 GiB "
                    + "reserve; nothing is written.");
            System.exit(1);
        }

        Map<String, AlleleProto.FrequencySource> frequencies = frequencySources();
        Map<String, AlleleProto.PathogenicitySource> pathogenicities = pathogenicitySources();
        System.out.println("# mode      " + (full ? "full" : "shard"));
        System.out.println("# mapping   " + frequencies.size() + " frequency keys, "
                + pathogenicities.size() + " pathogenicity keys, from AlleleProtoAdaptor's own tables");

        MVStore store = new MVStore.Builder().fileName(partial.toString()).compressHigh().autoCommitDisabled().open();
        MVMap<AlleleProto.AlleleKey, AlleleProto.AlleleProperties> written = store.openMap("alleles",
                new MVMap.Builder<AlleleProto.AlleleKey, AlleleProto.AlleleProperties>()
                        .keyType(AlleleKeyDataType.INSTANCE)
                        .valueType(AllelePropertiesDataType.INSTANCE));

        Parser<AlleleProto.AlleleKey> keyParser = AlleleKeyDataType.INSTANCE.messageParser();
        Parser<AlleleProto.AlleleProperties> valueParser = AllelePropertiesDataType.INSTANCE.messageParser();
        Map<String, Long> unmapped = new TreeMap<>();
        Map<String, Long> unrecognised = new TreeMap<>();
        // [0] already typed or nothing to translate, [1] review status translated from the legacy string
        long[] clinVar = new long[2];
        long read = 0, typedFrequencies = 0, typedPathogenicities = 0, bytesIn = 0;
        long withClinVarKept = 0, declared = 0, exported = -1;
        long started = System.currentTimeMillis();

        try (DataInputStream in = new DataInputStream(new BufferedInputStream(System.in, 1 << 22))) {
            try {
                if (in.readInt() != STREAM_MAGIC) {
                    throw new IllegalStateException("Unsupported allele stream version; reader and writer must use ALL2");
                }
                declared = in.readLong();
                if (declared < 0) {
                    throw new IllegalStateException("Negative source record count");
                }
            } catch (EOFException nothing) {
                store.close();
                refuse(partial, "NO STREAM: the export delivered no header at all, so the reading half "
                        + "failed before it began. Its own exit status and stderr say why; this process "
                        + "cannot and does not guess.");
            }

            System.out.println("# declared " + declared + " entries in the source store");

            while (true) {
                int keyLength;

                try {
                    keyLength = in.readInt();
                } catch (EOFException truncated) {

                    break;
                }

                if (keyLength == TERMINATOR) {
                    exported = in.readLong();
                    if (in.read() != -1) {
                        throw new IllegalStateException("Unexpected data after the allele stream terminator");
                    }

                    break;
                }

                if (keyLength < 0) {
                    throw new IllegalStateException("record " + read + " declares a negative key length: " + keyLength);
                }

                byte[] keyBytes = exactly(in, keyLength, "key", read);
                int valueLength = in.readInt();

                if (valueLength < 0) {
                    throw new IllegalStateException("record " + read + " declares a negative value "
                            + "length (" + valueLength + "); the stream is not an export");
                }

                byte[] valueBytes = exactly(in, valueLength, "value", read);
                bytesIn += keyBytes.length + valueBytes.length;
                AlleleProto.AlleleKey key;
                AlleleProto.AlleleProperties source;

                try {
                    key = keyParser.parseFrom(keyBytes);
                    source = valueParser.parseFrom(valueBytes);
                } catch (Exception unparseable) {
                    throw new IllegalStateException("record " + read + " is not a parseable Exomiser "
                            + "message (key bytes " + keyLength + ", value bytes " + valueLength
                            + ") and is rejected rather than written: " + unparseable.getMessage(), unparseable);
                }

                AlleleProto.AlleleProperties.Builder target = source.toBuilder().clearProperties();

                if (source.hasClinVar()) {
                    target.setClinVar(typedClinVar(source.getClinVar(), clinVar, unrecognised));
                    withClinVarKept++;
                }

                for (Map.Entry<String, Float> held : source.getPropertiesMap().entrySet()) {
                    AlleleProto.FrequencySource asFrequency = frequencies.get(held.getKey());

                    if (asFrequency != null) {
                        target.addFrequencies(AlleleProto.Frequency.newBuilder()
                                .setFrequencySource(asFrequency).setFrequency(held.getValue()));
                        typedFrequencies++;

                        continue;
                    }

                    AlleleProto.PathogenicitySource asPathogenicity = pathogenicities.get(held.getKey());

                    if (asPathogenicity != null) {
                        target.addPathogenicityScores(AlleleProto.PathogenicityScore.newBuilder()
                                .setPathogenicitySource(asPathogenicity).setScore(held.getValue()));
                        typedPathogenicities++;

                        continue;
                    }

                    // No typed destination in this wire format. Kept where it was found.
                    target.putProperties(held.getKey(), held.getValue());
                    unmapped.merge(held.getKey(), 1L, Long::sum);
                }

                written.put(key, target.build());
                read++;

                if (read % 2_000_000L == 0) {
                    store.commit();
                    long remaining = partial.toFile().getUsableSpace();
                    System.err.println("   migrated " + read + " of " + declared + " in "
                            + (System.currentTimeMillis() - started) / 1000 + "s, "
                            + remaining / (1 << 30) + " GiB free");

                    if (remaining < RESERVE) {
                        store.close();
                        refuse(partial, "RESERVE: " + remaining / (1 << 30) + " GiB free is inside the 5 GiB "
                                + "reserve after " + read + " of " + declared + " records. The size of "
                                + "this store was an estimate and the estimate was low.");
                    }
                }
            }
        }

        store.commit();
        long stored = written.sizeAsLong();
        store.close();
        long bytesOut = Files.size(partial);
        System.out.println("# migrated " + read + " entries in "
                + (System.currentTimeMillis() - started) / 1000 + "s");
        System.out.println();
        System.out.println("declared by the source    " + declared);
        System.out.println("exported by the reader    " + (exported < 0 ? "not reported" : exported));
        System.out.println("records read here         " + read);
        System.out.println("records in the new store  " + stored);
        System.out.println("payload bytes read        " + bytesIn);
        System.out.println("store bytes written       " + bytesOut);
        System.out.println("typed frequencies written " + typedFrequencies);
        System.out.println("typed path. scores written " + typedPathogenicities);
        System.out.println("ClinVar records carried   " + withClinVarKept);
        System.out.println("   review status typed   " + clinVar[1]
                + " from the legacy string field by the vendor's own parser");
        System.out.println("   already typed         " + clinVar[0]);
        System.out.println("   review status unread  " + unrecognised);
        System.out.println("unmapped keys preserved   " + unmapped);
        System.out.printf("bytes out per record      %.3f%n", read == 0 ? 0.0 : (double) bytesOut / read);
        System.out.printf("store bytes / payload in  %.4f%n",
                bytesIn == 0 ? 0.0 : (double) bytesOut / bytesIn);

        // Phase: every count that can disagree, checked before the destination name is given to anything.
        if (exported < 0) {
            refuse(partial, "TRUNCATED: the export stream ended without its terminator, so the reading "
                    + "half did not finish. A killed reader looks like a clean end of file and this is "
                    + "the only thing that tells them apart.");
        }

        if (exported != read) {
            refuse(partial, "MISMATCH: the reader exported " + exported + " records and " + read
                    + " arrived here; the pipe lost records.");
        }

        if (stored != read) {
            refuse(partial, "INCOMPLETE: the new store holds " + stored + " of " + read
                    + " records read; the migration is not faithful.");
        }

        if (full && read != declared) {
            refuse(partial, "INCOMPLETE: full mode requires every declared record. The source declares "
                    + declared + " entries and " + read + " were migrated.");
        }

        Files.move(partial, destination, StandardCopyOption.REPLACE_EXISTING);

        if (full) {
            System.out.println("COMPLETE: declared " + declared + " = exported " + exported
                    + " = stored " + stored + ". Every record the source declares was migrated and "
                    + "written.");

            return;
        }

        System.out.println("SHARD COMPLETE: every record read was written, but this is " + read + " of "
                + declared + " records in key order. The ratio above is an estimate for the whole store "
                + "and is not a figure for it; only a full run may be certified.");
    }

    // -- unit --------------------------------------------------------------------------------------------

    private static boolean full(String mode) {
        if ("full".equals(mode)) {

            return true;
        }

        if ("shard".equals(mode)) {

            return false;
        }

        throw new IllegalArgumentException("the mode must be full or shard, not '" + mode + "'");
    }

    /**
     * Give a legacy ClinVar record the typed review status the pinned engine reads, or leave it alone.
     *
     * The legacy string sits in the unknown-field set, because its wire type does not match the enum the
     * pinned schema declares at that number. It is read from there, translated by the pinned engine's
     * own `parseReviewStatus`, and **moved**: the legacy field is dropped from the record once its value
     * has a typed home, so no record carries the same fact twice in two forms a later reader could
     * disagree about. Every other unknown field is kept exactly as it arrived.
     *
     * `variationId` is left empty on purpose. The legacy schema's field 1 is `alleleId`, which the
     * pinned schema still declares and still does not read, and ClinVar's AlleleID and VariationID are
     * different identifiers. Writing one into the other's field would be a fabrication with a plausible
     * shape, so the identifier stays where the era put it and the pinned engine's `variationId` stays
     * empty, as the specification declares.
     */
    private static AlleleProto.ClinVar typedClinVar(AlleleProto.ClinVar held, long[] counts,
                                                    Map<String, Long> unrecognised) {
        UnknownFieldSet unknown = held.getUnknownFields();
        UnknownFieldSet.Field legacy = unknown.asMap().get(LEGACY_REVIEW_STATUS);

        if (legacy == null) {
            counts[0]++;

            return held;
        }

        List<ByteString> values = legacy.getLengthDelimitedList();

        if (values.size() != 1) {
            throw new IllegalStateException("a ClinVar record carries " + values.size() + " legacy "
                    + "review-status values in field " + LEGACY_REVIEW_STATUS + "; the schema allows "
                    + "one, so this is not a store this program understands");
        }

        String text = values.get(0).toStringUtf8();
        ClinVarData.ReviewStatus domain = ClinVarData.ReviewStatus.parseReviewStatus(text);

        // The vendor's parser answers NO_ASSERTION_PROVIDED both for that status and for anything it
        // does not recognise, so the two are told apart by the text rather than by the answer.
        if (domain == ClinVarData.ReviewStatus.NO_ASSERTION_PROVIDED
                && !enumShaped(text).equals(domain.name())) {
            unrecognised.merge(text, 1L, Long::sum);

            return held;
        }

        AlleleProto.ClinVar.ReviewStatus wire;

        try {
            wire = AlleleProto.ClinVar.ReviewStatus.valueOf(domain.name());
        } catch (IllegalArgumentException absent) {
            throw new IllegalStateException("the pinned engine reads '" + text + "' as "
                    + domain.name() + " and its own wire format has no such review status; the name "
                    + "bridge between the two is broken and this program will not guess");
        }

        UnknownFieldSet.Builder remaining = UnknownFieldSet.newBuilder();

        for (Map.Entry<Integer, UnknownFieldSet.Field> entry : unknown.asMap().entrySet()) {
            if (entry.getKey() != LEGACY_REVIEW_STATUS) {
                remaining.addField(entry.getKey(), entry.getValue());
            }
        }

        counts[1]++;

        return held.toBuilder().setReviewStatus(wire).setUnknownFields(remaining.build()).build();
    }

    private static String enumShaped(String text) {

        return text.toUpperCase().replaceAll("[^A-Z0-9]+", "_").replaceAll("^_|_$", "");
    }

    /** Read exactly as many bytes as the record declares, or stop: a short read is a truncated record. */
    private static byte[] exactly(DataInputStream in, int length, String what, long record)
            throws Exception {
        byte[] bytes = in.readNBytes(length);

        if (bytes.length != length) {
            throw new IllegalStateException("record " + record + " declares a " + length + "-byte "
                    + what + " and the stream carries only " + bytes.length + "; the record is "
                    + "incomplete and is rejected rather than written");
        }

        return bytes;
    }

    private static void refuse(Path partial, String why) {
        System.out.println(why);
        System.out.println("The unfinished store is left at " + partial + " and was never given the "
                + "destination name, so nothing can certify it. Reclaim it with "
                + "scripts/reclaim_space.py when the cause is understood.");
        System.exit(1);
    }

    /**
     * The legacy key to typed frequency source mapping, resolved against the vendor's own enums only.
     *
     * Two name identities are tried and nothing else. A key neither leg places has no typed destination
     * in the pinned engine's wire format -- the seven EXAC_* keys are the case in point, named in the
     * vendor's table but absent from its protobuf FrequencySource -- and is reported and preserved.
     */
    private static Map<String, AlleleProto.FrequencySource> frequencySources() throws Exception {
        Map<String, AlleleProto.FrequencySource> found = new TreeMap<>();

        for (Map.Entry<String, Enum<?>> held : table("FREQUENCY_SOURCE_MAP").entrySet()) {
            AlleleProto.FrequencySource resolved = frequencySource(held.getKey());

            if (resolved == null) {
                resolved = frequencySource(held.getValue().name());
            }

            if (resolved == null) {
                System.out.println("# no typed frequency field for legacy key " + held.getKey()
                        + " (the vendor's table calls it " + held.getValue().name()
                        + ", and the proto enum has no such value)");

                continue;
            }

            found.put(held.getKey(), resolved);
        }

        return found;
    }

    private static Map<String, AlleleProto.PathogenicitySource> pathogenicitySources() throws Exception {
        Map<String, AlleleProto.PathogenicitySource> found = new TreeMap<>();

        for (Map.Entry<String, Enum<?>> held : table("PATHOGENICITY_SOURCE_MAP").entrySet()) {
            AlleleProto.PathogenicitySource resolved = pathogenicitySource(held.getKey());

            if (resolved == null) {
                resolved = pathogenicitySource(held.getValue().name());
            }

            if (resolved == null) {
                System.out.println("# no typed pathogenicity field for legacy key " + held.getKey()
                        + " (the vendor's table calls it " + held.getValue().name()
                        + ", and the proto enum has no such value)");

                continue;
            }

            found.put(held.getKey(), resolved);
        }

        return found;
    }

    private static AlleleProto.FrequencySource frequencySource(String name) {
        try {

            return AlleleProto.FrequencySource.valueOf(name);
        } catch (IllegalArgumentException absent) {

            return null;
        }
    }

    private static AlleleProto.PathogenicitySource pathogenicitySource(String name) {
        try {

            return AlleleProto.PathogenicitySource.valueOf(name);
        } catch (IllegalArgumentException absent) {

            return null;
        }
    }

    @SuppressWarnings("unchecked")
    private static Map<String, Enum<?>> table(String name) throws Exception {
        Class<?> adaptor = Class.forName("org.monarchinitiative.exomiser.core.model.AlleleProtoAdaptor");
        Field field = adaptor.getDeclaredField(name);
        field.setAccessible(true);

        return (Map<String, Enum<?>>) field.get(null);
    }
}
