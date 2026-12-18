package cf.live;

import java.io.InputStream;
import java.nio.charset.StandardCharsets;
import java.nio.file.Files;
import java.nio.file.Path;
import java.util.ArrayList;
import java.util.HashMap;
import java.util.HashSet;
import java.util.List;
import java.util.Map;
import java.util.Properties;
import java.util.Set;

import quickfix.DataDictionary;
import quickfix.Message;
import quickfix.ValidationSettings;

/** T57: parse each drop-copy line with QuickFIX/J (FIX44 dictionary, validation on), build the order event DTOs
 *  (keys scoped by session and trade date, cancel/replace chains through tag 41) and print them as JSON lines. */
public final class Main {
    record Event(String session, String tradeDate, String clOrdId, String origClOrdId, String execId,
                 String execType, Integer lastQty) {}

    private static final Map<String, String> EXEC_TYPES = Map.of("0", "new", "4", "canceled", "5", "replaced",
            "8", "rejected", "F", "trade", "I", "status");

    public static void main(String[] args) throws Exception {
        DataDictionary dd = new DataDictionary("FIX44.xml");
        ValidationSettings vs = new ValidationSettings();
        List<Event> events = new ArrayList<>();
        Set<String> seen = new HashSet<>();
        for (String line : Files.readAllLines(Path.of(args[0]), StandardCharsets.ISO_8859_1)) {
            if (line.isBlank()) continue;
            Message m = new Message();
            m.fromString(line.replace('|', '\u0001'), dd, vs, true);  // checks BodyLength and CheckSum
            dd.validate(m, vs);                                         // required fields, types, enums
            System.out.println("MSG " + m.toString().replace('\u0001', '|'));
            String session = m.getHeader().getString(49) + "->" + m.getHeader().getString(56);
            String d = m.getString(75);
            String tradeDate = d.substring(0, 4) + "-" + d.substring(4, 6) + "-" + d.substring(6, 8);
            String execId = m.getString(17);
            if (!seen.add(session + "|" + tradeDate + "|" + execId)) continue;  // a replay (T56 rule)
            events.add(new Event(session, tradeDate, m.getString(11), m.isSetField(41) ? m.getString(41) : null,
                    execId, EXEC_TYPES.getOrDefault(m.getString(150), m.getString(150)),
                    m.isSetField(32) ? (int) Double.parseDouble(m.getString(32)) : null));
        }
        Map<String, String> pred = new HashMap<>();
        for (Event e : events) {
            String k = key(e.session, e.tradeDate, e.clOrdId);
            if (e.origClOrdId != null) pred.put(k, key(e.session, e.tradeDate, e.origClOrdId));
            else pred.putIfAbsent(k, null);
        }
        for (Event e : events) {
            String k = key(e.session, e.tradeDate, e.clOrdId);
            String root = k;
            for (int hops = 0; pred.get(root) != null && pred.containsKey(pred.get(root)) && hops < 50; hops++) {
                root = pred.get(root);
            }
            System.out.println("DTO {" + str("session", e.session) + "," + str("tradeDate", e.tradeDate) + ","
                    + str("orderKey", k) + "," + str("origOrderKey", pred.get(k)) + "," + str("chainRoot", root) + ","
                    + str("execId", e.execId) + "," + str("execType", e.execType) + ",\"lastQty\":"
                    + (e.lastQty == null ? "null" : e.lastQty) + "}");
        }
        Properties p = new Properties();
        try (InputStream in = Message.class.getResourceAsStream(
                "/META-INF/maven/org.quickfixj/quickfixj-core/pom.properties")) {
            if (in != null) p.load(in);
        }
        System.out.println("VERSION " + p.getProperty("version", "unknown"));
    }

    private static String key(String session, String date, String id) {
        return session + "|" + date + "|" + id;
    }

    private static String str(String k, String v) {
        return "\"" + k + "\":" + (v == null ? "null" : "\"" + v.replace("\\", "\\\\").replace("\"", "\\\"") + "\"");
    }
}
