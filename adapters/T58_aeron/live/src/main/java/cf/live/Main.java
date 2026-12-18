package cf.live;

import java.io.FileOutputStream;
import java.nio.ByteBuffer;
import java.nio.ByteOrder;
import java.nio.file.Files;
import java.nio.file.Path;
import java.util.ArrayList;
import java.util.List;
import java.util.concurrent.atomic.AtomicBoolean;
import java.util.concurrent.atomic.AtomicLong;

import io.aeron.Aeron;
import io.aeron.AeronVersion;
import io.aeron.Publication;
import io.aeron.Subscription;
import io.aeron.driver.MediaDriver;
import io.aeron.driver.ThreadingMode;
import io.aeron.logbuffer.FragmentHandler;
import org.agrona.concurrent.UnsafeBuffer;

/** T58: publish the happy fixture's payloads through an embedded media driver (IPC, stream 1001) and capture what a
 *  separate, deliberately slow subscriber receives, as Aeron data frames rebuilt from Aeron's own frame headers.
 *  Measures subscriber lag (publisher position minus subscriber position) and back-pressured offers. */
public final class Main {
    static final int ALIGN = 32;

    static int align(int n) {
        return (n + ALIGN - 1) & ~(ALIGN - 1);
    }

    public static void main(String[] args) throws Exception {
        byte[] raw = Files.readAllBytes(Path.of(args[0]));
        ByteBuffer in = ByteBuffer.wrap(raw).order(ByteOrder.LITTLE_ENDIAN);
        List<byte[]> payloads = new ArrayList<>();
        for (int at = 0; at + 32 <= raw.length; ) {
            int len = in.getInt(at);
            if (len == 0) break;
            byte[] p = new byte[len - 32];
            System.arraycopy(raw, at + 32, p, 0, p.length);
            payloads.add(p);
            at += align(len);
        }
        Path dir = Files.createTempDirectory("cf-live-t58-aeron");
        MediaDriver.Context mdc = new MediaDriver.Context().aeronDirectoryName(dir.toString())
                .threadingMode(ThreadingMode.SHARED).dirDeleteOnStart(true).dirDeleteOnShutdown(true);
        ByteBuffer capture = ByteBuffer.allocate(1 << 16).order(ByteOrder.LITTLE_ENDIAN);
        AtomicLong subPos = new AtomicLong();
        AtomicLong received = new AtomicLong();
        AtomicBoolean done = new AtomicBoolean();
        long maxLag = 0;
        long backPressured = 0;
        try (MediaDriver md = MediaDriver.launchEmbedded(mdc);
             Aeron aeron = Aeron.connect(new Aeron.Context().aeronDirectoryName(md.aeronDirectoryName()));
             Publication pub = aeron.addPublication("aeron:ipc", 1001);
             Subscription sub = aeron.addSubscription("aeron:ipc", 1001)) {
            while (!pub.isConnected()) Thread.onSpinWait();
            FragmentHandler handler = (buffer, offset, length, header) -> {
                int base = header.termOffset();
                capture.putInt(base, header.frameLength());
                capture.put(base + 4, (byte) 0);
                capture.put(base + 5, (byte) header.flags());
                capture.putShort(base + 6, (short) header.type());
                capture.putInt(base + 8, header.termOffset());
                capture.putInt(base + 12, header.sessionId());
                capture.putInt(base + 16, header.streamId());
                capture.putInt(base + 20, header.termId());
                capture.putLong(base + 24, header.reservedValue());
                buffer.getBytes(offset, capture.array(), base + 32, length);
                capture.position(Math.max(capture.position(), base + align(header.frameLength())));
                subPos.set(header.position());
                received.incrementAndGet();
                try {
                    Thread.sleep(5);  // a slow subscriber: the publisher must not wait for it
                } catch (InterruptedException e) {
                    Thread.currentThread().interrupt();
                }
            };
            Thread reader = new Thread(() -> {
                while (!done.get() || received.get() < payloads.size()) {
                    if (sub.poll(handler, 1) == 0) Thread.onSpinWait();
                }
            });
            reader.start();
            long t0 = System.nanoTime();
            for (byte[] p : payloads) {
                long r;
                while ((r = pub.offer(new UnsafeBuffer(p))) < 0) {
                    if (r == Publication.BACK_PRESSURED) backPressured++;
                    Thread.onSpinWait();
                }
                maxLag = Math.max(maxLag, pub.position() - subPos.get());
            }
            long publishNanos = System.nanoTime() - t0;
            done.set(true);
            reader.join(10_000);
            try (FileOutputStream out = new FileOutputStream(args[1])) {
                out.write(capture.array(), 0, capture.position());
            }
            System.out.println("INFO {\"version\":\"" + AeronVersion.VERSION + "\",\"frames\":" + received.get()
                    + ",\"publisherPosition\":" + pub.position() + ",\"subscriberPosition\":" + subPos.get()
                    + ",\"maxSubscriberLagBytes\":" + maxLag + ",\"backPressuredOffers\":" + backPressured
                    + ",\"publishMicros\":" + publishNanos / 1000 + ",\"subscriberDelayMsPerFrame\":5}");
        }
    }
}
