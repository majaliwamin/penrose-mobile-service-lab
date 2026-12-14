package lab.penrose.remoteagent;

import android.os.Handler;
import android.os.Looper;

import org.json.JSONObject;

import java.io.ByteArrayOutputStream;
import java.io.OutputStream;
import java.net.HttpURLConnection;
import java.net.URL;
import java.nio.charset.StandardCharsets;

/** Redeems a short-lived workstation enrollment link without logging its token. */
final class EnrollmentClient {
    interface Callback {
        void complete(boolean success, String message);
    }

    private EnrollmentClient() {}

    static void redeem(String endpoint, String attemptId, String sessionId,
                       String token, Callback callback) {
        Handler main = new Handler(Looper.getMainLooper());
        Thread worker = new Thread(() -> {
            HttpURLConnection connection = null;
            boolean success = false;
            String message = "Enrollment could not be completed.";
            try {
                URL url = new URL(endpoint.replaceAll("/+$", "")
                        + "/api/remote/enrollment/redeem");
                connection = (HttpURLConnection) url.openConnection();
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
                success = status >= 200 && status < 300;
                message = success
                        ? "Penrose enrollment token accepted. The workstation must still verify the live device connection."
                        : "Enrollment rejected by workstation (HTTP " + status + ").";
            } catch (Exception exception) {
                message = "Could not reach workstation. Check that both devices are on the same network.";
            } finally {
                if (connection != null) connection.disconnect();
            }
            final boolean result = success;
            final String detail = message;
            main.post(() -> callback.complete(result, detail));
        }, "penrose-enrollment");
        worker.setDaemon(true);
        worker.start();
    }
}
