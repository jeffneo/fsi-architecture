// T72 live check: run a setup script over Oracle JDBC (ojdbc11), commit, take the SCN and read the table back AS OF
// that SCN, printing one JDBC snapshot as JSON: column metadata from ResultSetMetaData and the rows as strings.
// Usage: java -cp ojdbc11.jar Snapshot.java <jdbc url> <user> <password> <setup.sql> <table> <order by column>
import java.math.BigDecimal;
import java.nio.file.Files;
import java.nio.file.Path;
import java.sql.*;
import java.util.*;

public class Snapshot {
    static String q(String s) {
        if (s == null) return "null";
        StringBuilder b = new StringBuilder("\"");
        for (char c : s.toCharArray()) {
            if (c == '"' || c == '\\') b.append('\\').append(c);
            else if (c < 0x20) b.append(String.format("\\u%04x", (int) c));
            else b.append(c);
        }
        return b.append('"').toString();
    }

    public static void main(String[] a) throws Exception {
        try (Connection c = DriverManager.getConnection(a[0], a[1], a[2])) {
            c.setAutoCommit(false);
            try (Statement st = c.createStatement()) {
                for (String sql : Files.readString(Path.of(a[3])).split(";\\s*\\n")) {
                    if (!sql.isBlank()) st.execute(sql.strip());
                }
            }
            c.commit();
            // A flashback read AS OF an SCN close to CREATE TABLE fails with ORA-01466 until the SCN-to-time mapping
            // passes the DDL. Retry that error only: wait, take a fresh SCN, read again (at most ~20 s).
            long scn = 0;
            String query = null;
            for (int attempt = 0; ; attempt++) {
                try (Statement st = c.createStatement();
                     ResultSet rs = st.executeQuery("SELECT DBMS_FLASHBACK.GET_SYSTEM_CHANGE_NUMBER FROM DUAL")) {
                    rs.next();
                    scn = rs.getLong(1);
                }
                query = "SELECT * FROM " + a[4] + " AS OF SCN " + scn + " ORDER BY " + a[5];
                try (Statement st = c.createStatement(); ResultSet rs = st.executeQuery(query)) { break; }
                catch (SQLException e) {
                    if (e.getErrorCode() != 1466 || attempt >= 10) throw e;
                    Thread.sleep(2000);
                }
            }
            StringBuilder out = new StringBuilder();
            String version = c.getMetaData().getDatabaseProductVersion();
            try (Statement st = c.createStatement(); ResultSet rs = st.executeQuery(query)) {
                ResultSetMetaData m = rs.getMetaData();
                out.append("{\"table\": ").append(q(a[4])).append(", \"scn\": ").append(scn)
                   .append(", \"query\": ").append(q(query)).append(", \"columns\": [");
                for (int i = 1; i <= m.getColumnCount(); i++) {
                    if (i > 1) out.append(", ");
                    out.append("{\"name\": ").append(q(m.getColumnName(i))).append(", \"typeName\": ")
                       .append(q(m.getColumnTypeName(i))).append(", \"precision\": ").append(m.getPrecision(i))
                       .append(", \"scale\": ").append(m.getScale(i)).append("}");
                }
                out.append("], \"rows\": [");
                boolean first = true;
                while (rs.next()) {
                    out.append(first ? "[" : ", [");
                    first = false;
                    for (int i = 1; i <= m.getColumnCount(); i++) {
                        if (i > 1) out.append(", ");
                        String t = m.getColumnTypeName(i);
                        String v;
                        if (t.equals("NUMBER")) { BigDecimal d = rs.getBigDecimal(i); v = d == null ? null : d.toPlainString(); }
                        else if (t.equals("DATE")) { Timestamp ts = rs.getTimestamp(i); v = ts == null ? null : ts.toLocalDateTime().toLocalDate().toString(); }
                        else v = rs.getString(i);
                        out.append(q(v));
                    }
                    out.append("]");
                }
                out.append("]}");
            }
            System.out.println(out);
            System.err.println("version " + version);
        }
    }
}
