/* Make historical absence readable by the pinned consumer. No annotation rows
 * or identifiers are invented. Existing columns, including ALLELE_ID, remain.
 * This worker only receives an unpublished database owned by normalization.
 */
import java.sql.*;
import java.util.*;

public class CompleteHistoricalSchema {
    private static final String LOCATION = "CHROMOSOME INT, START INT, \"end\" INT, CHANGE_LENGTH INT, "
            + "VARIANT_TYPE VARCHAR, DBVAR_ID VARCHAR, SOURCE VARCHAR";

    public static void main(String[] args) throws Exception {
        try (Connection connection = DriverManager.getConnection(args[0], "sa", "")) {
            List<String> additions = new ArrayList<>();
            switch (args[1]) {
                case "phenotype" -> emptyTable(connection, "HP_ALT_IDS", "ALT_ID VARCHAR, PRIMARY_ID VARCHAR", additions);
                case "hg19", "hg38" -> {
                    emptyTable(connection, "SV_FREQ", LOCATION + ", SOURCE_ID VARCHAR, ALLELE_COUNT INT, ALLELE_NUMBER INT", additions);
                    if (columns(connection, "SV_PATH").isEmpty()) {
                        emptyTable(connection, "SV_PATH", LOCATION + ", RCV_ID VARCHAR, VARIATION_ID VARCHAR, CLIN_SIG VARCHAR, CLIN_REV_STAT VARCHAR", additions);
                    } else {
                        Set<String> columns = columns(connection, "SV_PATH");
                        if (!columns.contains("VARIATION_ID")) {
                            if (!columns.contains("ALLELE_ID")) throw new IllegalStateException("Unrecognized historical SV_PATH identifier schema");
                            try (Statement statement = connection.createStatement()) {
                                statement.execute("ALTER TABLE EXOMISER.SV_PATH ADD VARIATION_ID VARCHAR DEFAULT '' NOT NULL");
                            }
                            additions.add("empty_identifier\tSV_PATH\tVARIATION_ID");
                        }
                    }
                }
                default -> throw new IllegalArgumentException("Unsupported component: " + args[1]);
            }
            for (String addition : additions) System.out.println("DEFAULT\t" + addition);
            System.out.println("SCHEMA_COMPLETE\t" + additions.size());
        }
    }

    private static void emptyTable(Connection connection, String name, String definition, List<String> additions) throws SQLException {
        if (!columns(connection, name).isEmpty()) return;
        try (Statement statement = connection.createStatement()) {
            statement.execute("CREATE TABLE EXOMISER." + name + " (" + definition + ")");
        }
        additions.add("empty_table\t" + name);
    }

    private static Set<String> columns(Connection connection, String table) throws SQLException {
        Set<String> columns = new HashSet<>();
        try (ResultSet rows = connection.getMetaData().getColumns(null, "EXOMISER", table, "%")) {
            while (rows.next()) columns.add(rows.getString("COLUMN_NAME"));
        }
        return columns;
    }
}
