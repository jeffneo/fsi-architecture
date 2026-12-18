package cf.live;

import java.io.InputStream;
import java.nio.charset.StandardCharsets;
import java.nio.file.Files;
import java.nio.file.Path;
import java.util.Properties;
import java.util.regex.Matcher;
import java.util.regex.Pattern;

import org.eclipse.collections.api.RichIterable;
import org.eclipse.collections.api.factory.Lists;
import org.eclipse.collections.api.factory.Sets;
import org.eclipse.collections.impl.factory.Multimaps;
import org.eclipse.collections.api.list.MutableList;
import org.eclipse.collections.api.multimap.list.MutableListMultimap;
import org.eclipse.collections.api.set.MutableSet;

/** T60: group fill records by scoped order key in a list multimap (every partial fill kept), drop exact replays
 *  (same order key and ExecID) and cut the fills into parameter batches of at most N records. */
public final class Main {
    record Fill(String orderKey, String execId, long lastQty, long lastPx, String transactTime) {}

    static final Pattern FIELD = Pattern.compile("\"(\\w+)\":(\"((?:[^\"\\\\]|\\\\.)*)\"|-?\\d+)");

    public static void main(String[] args) throws Exception {
        int batch = Integer.parseInt(args[1]);
        MutableListMultimap<String, Fill> byOrder = Multimaps.mutable.list.empty();
        MutableSet<String> seen = Sets.mutable.empty();
        MutableList<String> duplicates = Lists.mutable.empty();
        for (String line : Files.readAllLines(Path.of(args[0]), StandardCharsets.UTF_8)) {
            if (line.isBlank()) continue;
            java.util.Map<String, String> f = new java.util.HashMap<>();
            Matcher m = FIELD.matcher(line);
            while (m.find()) f.put(m.group(1), m.group(3) != null ? m.group(3) : m.group(2));
            Fill fill = new Fill(f.get("orderKey"), f.get("execId"), Long.parseLong(f.get("lastQty")),
                    Long.parseLong(f.get("lastPx")), f.get("transactTime"));
            if (!seen.add(fill.orderKey() + "\u0000" + fill.execId())) {
                duplicates.add(rec(fill, true, 0));
                continue;
            }
            byOrder.put(fill.orderKey(), fill);
        }
        MutableList<Fill> ordered = byOrder.keysView().toSortedList().flatCollect(k ->
                byOrder.get(k).toSortedListBy(x -> x.transactTime() + "\u0000" + x.execId()));
        int n = 0;
        int maxBatch = 0;
        for (RichIterable<Fill> chunk : ordered.chunk(batch)) {
            n++;
            maxBatch = Math.max(maxBatch, chunk.size());
            for (Fill fill : chunk) System.out.println("REC " + rec(fill, false, n));
        }
        duplicates.each(d -> System.out.println("REC " + d));
        Properties p = new Properties();
        try (InputStream in = Lists.class.getResourceAsStream(
                "/META-INF/maven/org.eclipse.collections/eclipse-collections-api/pom.properties")) {
            if (in != null) p.load(in);
        }
        Runtime rt = Runtime.getRuntime();
        System.out.println("INFO {\"version\":\"" + p.getProperty("version", "unknown") + "\",\"maxHeapBytes\":"
                + rt.maxMemory() + ",\"usedHeapBytes\":" + (rt.totalMemory() - rt.freeMemory()) + ",\"batches\":" + n
                + ",\"maxBatchSize\":" + maxBatch + ",\"multimapKeys\":" + byOrder.sizeDistinct() + "}");
    }

    static String rec(Fill f, boolean duplicate, int batch) {
        return "{\"orderKey\":\"" + f.orderKey() + "\",\"execId\":\"" + f.execId() + "\",\"lastQty\":" + f.lastQty()
                + ",\"lastPx\":" + f.lastPx() + ",\"duplicate\":" + duplicate + ",\"batch\":"
                + (duplicate ? "null" : String.valueOf(batch)) + "}";
    }
}
