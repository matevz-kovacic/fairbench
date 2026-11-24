import java.lang.reflect.Field;
import java.util.Map;
import java.util.TreeMap;

/**
 * Print one engine's own translation table from legacy property key to the source it means, as that
 * engine's `AlleleProtoAdaptor` holds it.
 *
 * Compiled unchanged against any engine, so the same source run under two of them yields two tables
 * that can be joined on the key. That join is what names the renames: a legacy key the 2023 engine
 * calls `ESP_AFRICAN_AMERICAN` and the pinned engine calls `ESP_AA` is one source under two names, and
 * the only honest way to know that is to ask both engines what they call the same key. A rename guessed
 * from the resemblance of two names would be this project asserting an identity the vendor never stated,
 * and it would be indistinguishable, in the certificate, from a value genuinely lost and another
 * genuinely invented.
 *
 * It also gives the certification the legacy names of the keys with no typed destination: the converter
 * reports those it retained by key, and the era's engine reads them under its own source names, so
 * expecting them on one side only requires this table to translate between the two.
 *
 * Output is one `key<TAB>source<TAB>kind` line per entry, sorted, where kind is frequency or
 * pathogenicity.
 *
 * Usage: java DescribeLegacyKeyTable
 */
public class DescribeLegacyKeyTable {

    public static void main(String[] args) throws Exception {
        Map<String, String> frequencies = table("FREQUENCY_SOURCE_MAP");
        Map<String, String> pathogenicities = table("PATHOGENICITY_SOURCE_MAP");

        for (Map.Entry<String, String> held : frequencies.entrySet()) {
            System.out.println(held.getKey() + "\t" + held.getValue() + "\tfrequency");
        }

        for (Map.Entry<String, String> held : pathogenicities.entrySet()) {
            System.out.println(held.getKey() + "\t" + held.getValue() + "\tpathogenicity");
        }

        System.err.println("# " + frequencies.size() + " frequency keys, " + pathogenicities.size()
                + " pathogenicity keys");
    }

    // -- unit --------------------------------------------------------------------------------------------

    @SuppressWarnings("unchecked")
    private static Map<String, String> table(String name) throws Exception {
        Class<?> adaptor = Class.forName("org.monarchinitiative.exomiser.core.model.AlleleProtoAdaptor");
        Field field = adaptor.getDeclaredField(name);
        field.setAccessible(true);
        Map<String, Enum<?>> held = (Map<String, Enum<?>>) field.get(null);
        Map<String, String> found = new TreeMap<>();

        for (Map.Entry<String, Enum<?>> entry : held.entrySet()) {
            found.put(entry.getKey(), entry.getValue().name());
        }

        return found;
    }
}
