package lab.penrose.remoteagent;

import java.io.IOException;
import java.net.InetSocketAddress;
import java.net.Socket;
import java.nio.charset.StandardCharsets;
import java.security.MessageDigest;
import java.security.NoSuchAlgorithmException;
import java.security.SecureRandom;
import java.security.cert.CertificateException;
import java.security.cert.X509Certificate;
import java.util.Locale;

import javax.net.ssl.SSLContext;
import javax.net.ssl.SSLException;
import javax.net.ssl.SSLSocket;
import javax.net.ssl.SSLSocketFactory;
import javax.net.ssl.TrustManager;
import javax.net.ssl.X509TrustManager;

/**
 * TLS client for the Penrose LAN stream with a pinned certificate.
 *
 * <p>The workstation creates a short-lived self-signed certificate for each QR
 * enrollment and puts its SHA-256 fingerprint in the QR code. The agent checks
 * that the LAN listener presents exactly that certificate before the hello or
 * any screen data is exchanged. Hostname verification is replaced by this pin,
 * because the certificate is ephemeral and not issued by a public CA.</p>
 */
final class TlsPin {
    static final int FINGERPRINT_LENGTH = 64;

    private TlsPin() {}

    static String normaliseFingerprint(String value) {
        return value == null ? "" : value.trim().toLowerCase(Locale.US);
    }

    static boolean isValidFingerprint(String value) {
        String text = normaliseFingerprint(value);
        if (text.length() != FINGERPRINT_LENGTH) {
            return false;
        }
        for (int index = 0; index < text.length(); index++) {
            char ch = text.charAt(index);
            boolean hex = (ch >= '0' && ch <= '9') || (ch >= 'a' && ch <= 'f');
            if (!hex) {
                return false;
            }
        }
        return true;
    }

    static SSLSocket connect(String host, int port, String fingerprint,
                             int timeoutMillis) throws IOException {
        String expected = normaliseFingerprint(fingerprint);
        if (!isValidFingerprint(expected)) {
            throw new SSLException("missing or invalid pinned TLS fingerprint");
        }
        SSLContext context;
        try {
            context = SSLContext.getInstance("TLSv1.2");
            context.init(null, new TrustManager[]{new PinnedTrustManager(expected)},
                    new SecureRandom());
        } catch (Exception exc) {
            throw new SSLException("TLS is unavailable on this device");
        }
        Socket raw = new Socket();
        SSLSocket socket = null;
        try {
            raw.connect(new InetSocketAddress(host, port), timeoutMillis);
            SSLSocketFactory factory = context.getSocketFactory();
            socket = (SSLSocket) factory.createSocket(raw, host, port, true);
            socket.setUseClientMode(true);
            try {
                socket.setEnabledProtocols(new String[]{"TLSv1.2", "TLSv1.3"});
            } catch (IllegalArgumentException exc) {
                socket.setEnabledProtocols(new String[]{"TLSv1.2"});
            }
            socket.setSoTimeout(timeoutMillis);
            socket.startHandshake();
            socket.setSoTimeout(0);
            return socket;
        } catch (IOException exc) {
            try {
                if (socket != null) {
                    socket.close();
                } else {
                    raw.close();
                }
            } catch (IOException ignored) {
                // Already closed.
            }
            throw exc;
        }
    }

    private static final class PinnedTrustManager implements X509TrustManager {
        private final byte[] expected;

        PinnedTrustManager(String fingerprint) {
            this.expected = fingerprint.getBytes(StandardCharsets.US_ASCII);
        }

        @Override
        public void checkServerTrusted(X509Certificate[] chain, String authType)
                throws CertificateException {
            if (chain == null || chain.length == 0) {
                throw new CertificateException("workstation sent no TLS certificate");
            }
            String actual;
            try {
                MessageDigest digest = MessageDigest.getInstance("SHA-256");
                actual = hex(digest.digest(chain[0].getEncoded()));
            } catch (NoSuchAlgorithmException exc) {
                throw new CertificateException("SHA-256 is unavailable");
            }
            if (!MessageDigest.isEqual(expected,
                    actual.getBytes(StandardCharsets.US_ASCII))) {
                throw new CertificateException(
                        "workstation TLS certificate does not match the QR code");
            }
            chain[0].checkValidity();
        }

        @Override
        public void checkClientTrusted(X509Certificate[] chain, String authType)
                throws CertificateException {
            throw new CertificateException("client certificates are not used");
        }

        @Override
        public X509Certificate[] getAcceptedIssuers() {
            return new X509Certificate[0];
        }

        private static String hex(byte[] bytes) {
            StringBuilder builder = new StringBuilder(bytes.length * 2);
            for (byte value : bytes) {
                builder.append(String.format(Locale.US, "%02x", value & 0xff));
            }
            return builder.toString();
        }
    }
}
