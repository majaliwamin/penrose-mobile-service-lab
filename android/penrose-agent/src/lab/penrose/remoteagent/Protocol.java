package lab.penrose.remoteagent;

import java.io.DataInputStream;
import java.io.EOFException;
import java.io.IOException;
import java.io.OutputStream;
import java.nio.charset.StandardCharsets;
import java.security.MessageDigest;
import java.security.NoSuchAlgorithmException;

/**
 * Penrose mirror protocol framing shared with the host workstation.
 *
 * <pre>
 *   magic  "PNR1"
 *   type   u8
 *   flags  u8
 *   pts    u64 (big endian)
 *   length u32 (big endian)
 * </pre>
 */
final class Protocol {
    static final byte[] MAGIC = {'P', 'N', 'R', '1'};
    static final int TYPE_HELLO = 1;
    static final int TYPE_CONFIG = 2;
    static final int TYPE_VIDEO = 3;
    static final int TYPE_STATS = 4;
    static final int TYPE_BYE = 5;
    static final int TYPE_CONTROL = 0x10;

    static final int FRAME_KEY = 1;
    static final int FRAME_CODEC_CONFIG = 2;

    static final int HEADER_SIZE = 18;
    static final int MAX_PAYLOAD = 16 * 1024 * 1024;
    static final String PROTOCOL = "penrose-mirror/1";

    private Protocol() {
    }

    static final class Header {
        final int type;
        final int flags;
        final long ptsUs;
        final int length;

        Header(int type, int flags, long ptsUs, int length) {
            this.type = type;
            this.flags = flags;
            this.ptsUs = ptsUs;
            this.length = length;
        }
    }

    static Header readHeader(DataInputStream in) throws IOException {
        byte[] head = new byte[HEADER_SIZE];
        in.readFully(head);
        if (head[0] != MAGIC[0] || head[1] != MAGIC[1]
                || head[2] != MAGIC[2] || head[3] != MAGIC[3]) {
            throw new IOException("protocol magic mismatch");
        }
        int type = head[4] & 0xFF;
        int flags = head[5] & 0xFF;
        long pts = 0;
        for (int i = 6; i < 14; i++) {
            pts = (pts << 8) | (head[i] & 0xFFL);
        }
        long length = 0;
        for (int i = 14; i < 18; i++) {
            length = (length << 8) | (head[i] & 0xFFL);
        }
        if (length < 0 || length > MAX_PAYLOAD) {
            throw new IOException("payload length outside protocol limit");
        }
        return new Header(type, flags, pts, (int) length);
    }

    static byte[] frame(int type, int flags, long ptsUs, byte[] payload) {
        int length = payload == null ? 0 : payload.length;
        byte[] out = new byte[HEADER_SIZE + length];
        out[0] = MAGIC[0];
        out[1] = MAGIC[1];
        out[2] = MAGIC[2];
        out[3] = MAGIC[3];
        out[4] = (byte) type;
        out[5] = (byte) flags;
        for (int i = 0; i < 8; i++) {
            out[6 + i] = (byte) (ptsUs >>> (56 - 8 * i));
        }
        for (int i = 0; i < 4; i++) {
            out[14 + i] = (byte) (length >>> (24 - 8 * i));
        }
        if (length > 0) {
            System.arraycopy(payload, 0, out, HEADER_SIZE, length);
        }
        return out;
    }

    static byte[] json(String text) {
        return text.getBytes(StandardCharsets.UTF_8);
    }

    static void write(OutputStream out, byte[] frame) throws IOException {
        out.write(frame);
        out.flush();
    }

    static String sha256Hex(String value) {
        try {
            MessageDigest digest = MessageDigest.getInstance("SHA-256");
            byte[] bytes = digest.digest(
                    value.getBytes(StandardCharsets.UTF_8));
            StringBuilder builder = new StringBuilder(bytes.length * 2);
            for (byte item : bytes) {
                builder.append(String.format("%02x", item));
            }
            return builder.toString();
        } catch (NoSuchAlgorithmException exc) {
            return "";
        }
    }

    static String randomVersion() {
        return "penrose-agent/1.0";
    }

    static boolean isEof(IOException exc) {
        return exc instanceof EOFException;
    }
}
