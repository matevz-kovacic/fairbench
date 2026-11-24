/* Read-only H2 access to the authenticated phenotype resource. */
import java.nio.file.*;
import java.nio.charset.StandardCharsets;
import java.sql.*;

public class ReadOnlySql {
    public static void main(String[] args) throws Exception {
        String base = args[0].replaceFirst("\\.(mv|h2)\\.db$", "");
        String url = "jdbc:h2:file:" + base + ";IFEXISTS=TRUE;ACCESS_MODE_DATA=r;TRACE_LEVEL_FILE=0"
            + (args[0].endsWith(".h2.db") ? ";MV_STORE=FALSE" : "");
        String query = args.length > 2 ? Files.readString(Path.of(args[2])) :
            "SELECT TABLE_NAME, COLUMN_NAME, DATA_TYPE FROM INFORMATION_SCHEMA.COLUMNS WHERE TABLE_SCHEMA='PUBLIC' ORDER BY TABLE_NAME, ORDINAL_POSITION";
        if (!query.stripLeading().toUpperCase().startsWith("SELECT ")) throw new IllegalArgumentException("SELECT only");
        try (Connection c = DriverManager.getConnection(url, "sa", "");
             Statement s = c.createStatement();
             ResultSet r = s.executeQuery(query);
             var writer = Files.newBufferedWriter(Path.of(args[1]), StandardCharsets.UTF_8)) {
            var m = r.getMetaData();
            for (int i=1;i<=m.getColumnCount();i++) { if(i>1)writer.write('\t'); writer.write(m.getColumnLabel(i)); }
            writer.write('\n'); long count=0;
            while(r.next()) {
                for(int i=1;i<=m.getColumnCount();i++) {
                    if(i>1)writer.write('\t'); String v=r.getString(i);
                    // Escape text delimiters without conflating a SQL NULL with empty text.
                    writer.write(v==null?"\\N":v.replace("\\","\\\\").replace("\t","\\t").replace("\r","\\r").replace("\n","\\n"));
                }
                writer.write('\n');count++;
            }
            System.out.println("READ_ONLY_ROWS\t"+count);
        }
    }
}
