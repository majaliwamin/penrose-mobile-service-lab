package lab.penrose.remoteagent;

import android.os.Handler;
import android.os.Looper;

import org.json.JSONObject;

import java.io.ByteArrayOutputStream;
import java.io.InputStream;
import java.io.OutputStream;
import java.net.URL;
import javax.net.ssl.HttpsURLConnection;
import java.nio.charset.StandardCharsets;

/** Redeems a short-lived workstation enrollment link without logging its token. */
final class EnrollmentClient {
    interface Callback {
        void complete(boolean success, String message, JSONObject details);
    }

    private EnrollmentClient() {}

    static void redeem(String endpoint, String attemptId, String sessionId,
                       String token, Callback callback) {
        Handler main = new Handler(Looper.getMainLooper());
        Thread worker = new Thread(() -> {
            HttpsURLConnection connection = null;
            boolean success = false;
            String message = "Enrollment could not be completed.";
            JSONObject details = null;
            try {
                URL url = new URL(endpoint.replaceAll("/+$", "")
                        + "/api/remote/enrollment/redeem");
                if (!"https".equalsIgnoreCase(url.getProtocol())
                        || url.getHost().isEmpty() || url.getUserInfo() != null) {
                    throw new SecurityException("Penrose enrollment requires a valid HTTPS URL.");
                }
                connection = (HttpsURLConnection) url.openConnection();
                connection.setInstanceFollowRedirects(false);
                connection.setRequestMethod("POST");
                connection.setConnectTimeout(8000);
                connection.setReadTimeout(8000);
                connection.setDoOutput(true);
                connection.setRequestProperty("Content-Type", "application/json");
                JSONObject body = new JSONObject();
                body.put("attempt_id", attemptId);
                body.put("session_id", sessionId);
                body.put("token", token);
                byte[] bytes = body.toString().getBytes(StandardCharsets.UTF_8);
                connection.setFixedLengthStreamingMode(bytes.length);
                try (OutputStream output = connection.getOutputStream()) {
                    output.write(bytes);
                }
                int status = connection.getResponseCode();
                if (status >= 300 && status < 400) {
                    throw new SecurityException("Penrose enrollment redirects are not followed.");
                }
                success = status >= 200 && status < 300;
                if (success) {
                    try (InputStream input = connection.getInputStream();
                         ByteArrayOutputStream output = new ByteArrayOutputStream()) {
                        byte[] buffer = new byte[4096];
                        int count;
                        while ((count = input.read(buffer)) != -1) {
                            output.write(buffer, 0, count);
                            if (output.size() > 65536) throw new IllegalStateException("response too large");
                        }
                        details = new JSONObject(new String(output.toByteArray(), StandardCharsets.UTF_8));
                    }
                    message = "Enrollment accepted. Approve Android screen capture to connect.";
                } else {
                    message = "Enrollment rejected by workstation (HTTP " + status + ").";
                }
            } catch (Exception exception) {
                message = "Could not reach workstation. Check that both devices are on the same network.";
            } finally {
                if (connection != null) connection.disconnect();
            }
            final boolean result = success;
            final String detail = message;
            final JSONObject response = details;
            main.post(() -> callback.complete(result, detail, response));
        }, "penrose-enrollment");
        worker.setDaemon(true);
        worker.start();
    }
}
