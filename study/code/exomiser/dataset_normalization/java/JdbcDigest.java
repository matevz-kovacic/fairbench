/* Unit: JdbcDigest. Adapter: read every SQL cell without truncation or delimiter ambiguity.
 * Compare a commutative multiset fingerprint of length-prefixed canonical rows, preserving
 * duplicate counts. CHAR trailing spaces are normalized as an explicit H2-era translation.
 * No exported table copies, sorting files, or bounded prefixes are used. */
import java.sql.*;
import java.security.MessageDigest;
import java.math.BigInteger;
import java.nio.ByteBuffer;
import java.nio.charset.StandardCharsets;
import java.util.*;

public class JdbcDigest {
    private static final BigInteger MOD = BigInteger.ONE.shiftLeft(256);
    public static void main(String[] args) throws Exception {
        Map<String, Set<String>> emptyColumns = new HashMap<>();
        for (int i = 1; i < args.length; i++) {
            String[] pair = args[i].split("\\.", -1);
            if (pair.length != 2 || pair[0].isEmpty() || pair[1].isEmpty()
                    || !emptyColumns.computeIfAbsent(pair[0], unused -> new HashSet<>()).add(pair[1])) {
                throw new IllegalArgumentException("Invalid empty-column inspection: " + args[i]);
            }
        }
        try (Connection connection = DriverManager.getConnection(args[0], "sa", "")) {
            // JDBC fetchSize alone does not stream embedded H2 results. This session
            // setting prevents materializing tens of millions of mapping rows.
            try (Statement settings = connection.createStatement()) {
                settings.execute("SET LAZY_QUERY_EXECUTION TRUE");
            }
            List<String> tables = new ArrayList<>();
            try (ResultSet rows = connection.getMetaData().getTables(null, "EXOMISER", "%", new String[]{"TABLE", "BASE TABLE"})) {
                while (rows.next()) tables.add(rows.getString("TABLE_NAME"));
            }
            Collections.sort(tables);
            if (tables.isEmpty()) throw new IllegalStateException("No EXOMISER tables");
            for (String table : tables) {
                inspect(connection, table, emptyColumns.getOrDefault(table, Set.of()));
                emptyColumns.remove(table);
            }
            if (!emptyColumns.isEmpty()) throw new IllegalStateException("Missing tables for empty-column inspection: " + emptyColumns);
            System.out.println("COMPLETE\t" + tables.size());
        }
    }
    private static void inspect(Connection connection, String table, Set<String> emptyColumns) throws Exception {
        String quoted = "EXOMISER.\"" + table.replace("\"", "\"\"") + "\"";
        long declared;
        try (Statement statement = connection.createStatement(); ResultSet rows = statement.executeQuery("SELECT COUNT(*) FROM " + quoted)) {
            rows.next(); declared = rows.getLong(1);
        }
        System.err.println("Scanning " + table + " (" + declared + " rows)");
        long count = 0;
        BigInteger sum = BigInteger.ZERO, squares = BigInteger.ZERO;
        List<String> columns = new ArrayList<>(), types = new ArrayList<>();
        MessageDigest digest = MessageDigest.getInstance("SHA-256");
        try (Statement statement = connection.createStatement(ResultSet.TYPE_FORWARD_ONLY, ResultSet.CONCUR_READ_ONLY)) {
            statement.setFetchSize(8192);
            try (ResultSet rows = statement.executeQuery("SELECT * FROM " + quoted)) {
                ResultSetMetaData metadata = rows.getMetaData();
                int size = metadata.getColumnCount();
                Set<String> foundEmpty = new HashSet<>();
                for (int i = 1; i <= size; i++) {
                    String name = metadata.getColumnName(i);
                    if (emptyColumns.contains(name)) { foundEmpty.add(name); continue; }
                    columns.add(name); types.add(metadata.getColumnTypeName(i));
                }
                if (!foundEmpty.equals(emptyColumns)) throw new IllegalStateException("Missing declared empty column in " + table);
                while (rows.next()) {
                    digest.reset();
                    for (int i = 1; i <= size; i++) {
                        if (emptyColumns.contains(metadata.getColumnName(i))) {
                            if (!"".equals(rows.getString(i))) throw new IllegalStateException("Invented identifier in " + table + "." + metadata.getColumnName(i));
                            continue;
                        }
                        int type = metadata.getColumnType(i);
                        byte[] value;
                        if (type == Types.BINARY || type == Types.VARBINARY || type == Types.LONGVARBINARY || type == Types.BLOB) {
                            value = rows.getBytes(i);
                        } else {
                            String text = rows.getString(i);
                            if (text != null && (type == Types.CHAR || type == Types.NCHAR)) text = text.replaceFirst(" +$", "");
                            value = text == null ? null : text.getBytes(StandardCharsets.UTF_8);
                        }
                        digest.update(ByteBuffer.allocate(4).putInt(value == null ? -1 : value.length).array());
                        if (value != null) digest.update(value);
                    }
                    BigInteger row = new BigInteger(1, digest.digest());
                    sum = sum.add(row).mod(MOD);
                    squares = squares.add(row.multiply(row)).mod(MOD);
                    count++;
                    if (count % 5000000 == 0) System.err.println(table + ": " + count + " / " + declared);
                }
            }
        }
        if (count != declared) throw new IllegalStateException("Incomplete traversal of " + table);
        System.out.println("TABLE\t" + table + "\t" + count + "\t" + sum.toString(16) + ":" + squares.toString(16)
                + "\t" + String.join(",", columns) + "\t" + String.join(",", types));
        for (String column : emptyColumns) System.out.println("EMPTY_COLUMN\t" + table + "\t" + column + "\t" + count);
    }
}
