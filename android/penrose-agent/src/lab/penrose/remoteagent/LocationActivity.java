package lab.penrose.remoteagent;

import android.Manifest;
import android.app.Activity;
import android.content.Intent;
import android.content.SharedPreferences;
import android.content.pm.PackageManager;
import android.os.Bundle;
import android.view.ViewGroup;
import android.widget.Button;
import android.widget.EditText;
import android.widget.LinearLayout;
import android.widget.ScrollView;
import android.widget.TextView;

import org.json.JSONObject;

import java.io.BufferedReader;
import java.io.InputStream;
import java.io.InputStreamReader;
import java.io.OutputStream;
import java.net.URL;
import javax.net.ssl.HttpsURLConnection;
import java.nio.charset.StandardCharsets;
import java.util.concurrent.ExecutorService;
import java.util.concurrent.Executors;

/** User-visible setup and pairing screen for Penrose Find My Phone. */
public final class LocationActivity extends Activity {
    private static final int REQUEST_LOCATION = 2510;
    private final ExecutorService worker = Executors.newSingleThreadExecutor();
    private EditText serverInput;
    private EditText codeInput;
    private TextView status;

    @Override
    protected void onCreate(Bundle state) {
        super.onCreate(state);
        SharedPreferences prefs = getSharedPreferences("penrose_find_phone", MODE_PRIVATE);
        LinearLayout root = new LinearLayout(this);
        root.setOrientation(LinearLayout.VERTICAL);
        root.setPadding(28, 36, 28, 28);

        TextView title = new TextView(this);
        title.setText("Penrose Find My Phone");
        title.setTextSize(23);
        root.addView(title);

        TextView explanation = new TextView(this);
        explanation.setText("Pair this phone with your Penrose account. Location reporting is visible and requires your Android permission.");
        explanation.setPadding(0, 14, 0, 18);
        root.addView(explanation);

        serverInput = new EditText(this);
        serverInput.setSingleLine(true);
        serverInput.setHint("Penrose server URL (https://...)");
        serverInput.setText(prefs.getString("server_url", ""));
        root.addView(serverInput, new LinearLayout.LayoutParams(
                ViewGroup.LayoutParams.MATCH_PARENT, ViewGroup.LayoutParams.WRAP_CONTENT));

        codeInput = new EditText(this);
        codeInput.setSingleLine(true);
        codeInput.setHint("8-digit pairing code");
        codeInput.setInputType(2);
        root.addView(codeInput, new LinearLayout.LayoutParams(
                ViewGroup.LayoutParams.MATCH_PARENT, ViewGroup.LayoutParams.WRAP_CONTENT));

        Button pair = new Button(this);
        pair.setText("Pair and enable location reporting");
        root.addView(pair);
        pair.setOnClickListener(v -> pair());

        Button updateServer = new Button(this);
        updateServer.setText("Save HTTPS server URL and reconnect");
        root.addView(updateServer);
        updateServer.setOnClickListener(v -> updateServerUrl());

        Button stop = new Button(this);
        stop.setText("Stop location reporting");
        root.addView(stop);
        stop.setOnClickListener(v -> {
            stopService(new Intent(this, LocationService.class));
            status.setText("Location reporting stopped.");
        });

        status = new TextView(this);
        status.setPadding(0, 18, 0, 0);
        status.setText(prefs.contains("agent_token")
                ? "This phone has a saved Penrose pairing. Tap Pair only if you have a new code."
                : "Not paired.");
        root.addView(status);
        // Keep every setup/control element reachable on short handset displays.
        ScrollView scroll = new ScrollView(this);
        scroll.setFillViewport(true);
        scroll.addView(root);
        setContentView(scroll);
    }

    private String validatedServerUrl() throws Exception {
        String base = serverInput.getText().toString().trim().replaceAll("/+$", "");
        URL server = new URL(base);
        if (!"https".equalsIgnoreCase(server.getProtocol())
                || server.getHost().isEmpty()
                || server.getUserInfo() != null
                || server.getQuery() != null
                || server.getRef() != null) {
            throw new IllegalArgumentException("Use a valid HTTPS address of your Penrose server.");
        }
        return base;
    }

    private void updateServerUrl() {
        try {
            String base = validatedServerUrl();
            SharedPreferences prefs = getSharedPreferences("penrose_find_phone", MODE_PRIVATE);
            String token = prefs.getString("agent_token", "");
            if (token.isEmpty()) {
                status.setText("Pair this phone first. A saved pairing is required to reconnect.");
                return;
            }
            prefs.edit().putString("server_url", base).apply();
            stopService(new Intent(this, LocationService.class));
            if (checkSelfPermission(Manifest.permission.ACCESS_FINE_LOCATION)
                    == PackageManager.PERMISSION_GRANTED
                    || checkSelfPermission(Manifest.permission.ACCESS_COARSE_LOCATION)
                    == PackageManager.PERMISSION_GRANTED) {
                startLocationService();
            } else {
                status.setText("HTTPS server URL saved. Grant location permission to resume reporting.");
            }
        } catch (Exception invalidUrl) {
            status.setText(safeMessage(invalidUrl));
        }
    }

    private void pair() {
        String base;
        try {
            base = validatedServerUrl();
        } catch (Exception invalidUrl) {
            status.setText("Use a valid HTTPS address of your Penrose server.");
            return;
        }
        String code = codeInput.getText().toString().trim();
        if (!code.matches("[0-9]{8}")) {
            status.setText("Enter the eight-digit code shown in your Penrose account.");
            return;
        }
        status.setText("Pairing with Penrose…");
        worker.execute(() -> {
            try {
                JSONObject payload = new JSONObject();
                payload.put("pairing_code", code);
                payload.put("agent_version", "1.0-location");
                JSONObject response = post(base + "/api/find-my-phone/agent/pair", payload, null);
                String token = response.getString("agent_token");
                getSharedPreferences("penrose_find_phone", MODE_PRIVATE).edit()
                        .putString("server_url", base)
                        .putString("agent_token", token)
                        .apply();
                runOnUiThread(() -> {
                    status.setText("Phone paired. Grant location permission to start the visible reporting service.");
                    requestLocationPermission();
                });
            } catch (Exception e) {
                runOnUiThread(() -> status.setText("Pairing failed: " + safeMessage(e)));
            }
        });
    }

    private void requestLocationPermission() {
        if (checkSelfPermission(Manifest.permission.ACCESS_FINE_LOCATION)
                == PackageManager.PERMISSION_GRANTED
                || checkSelfPermission(Manifest.permission.ACCESS_COARSE_LOCATION)
                == PackageManager.PERMISSION_GRANTED) {
            startLocationService();
            return;
        }
        requestPermissions(new String[] {
                Manifest.permission.ACCESS_FINE_LOCATION,
                Manifest.permission.ACCESS_COARSE_LOCATION
        }, REQUEST_LOCATION);
    }

    @Override
    public void onRequestPermissionsResult(int requestCode, String[] permissions, int[] results) {
        super.onRequestPermissionsResult(requestCode, permissions, results);
        if (requestCode != REQUEST_LOCATION) return;
        boolean granted = false;
        for (int result : results) if (result == PackageManager.PERMISSION_GRANTED) granted = true;
        if (granted) startLocationService();
        else status.setText("Location permission was not granted. This phone remains paired but cannot report location.");
    }

    private void startLocationService() {
        startForegroundService(new Intent(this, LocationService.class));
        status.setText("Location reporting is active. Android displays an ongoing Penrose notification.");
    }

    static JSONObject post(String endpoint, JSONObject payload, String token) throws Exception {
        URL url = new URL(endpoint);
        if (!"https".equalsIgnoreCase(url.getProtocol())) {
            throw new SecurityException("Penrose Find My Phone requires HTTPS.");
        }
        HttpsURLConnection connection = (HttpsURLConnection) url.openConnection();
        connection.setInstanceFollowRedirects(false);
        connection.setRequestMethod("POST");
        connection.setConnectTimeout(10000);
        connection.setReadTimeout(15000);
        connection.setDoOutput(true);
        connection.setRequestProperty("Content-Type", "application/json; charset=utf-8");
        connection.setRequestProperty("Accept", "application/json");
        if (token != null) connection.setRequestProperty("Authorization", "Bearer " + token);
        byte[] bytes = payload.toString().getBytes(StandardCharsets.UTF_8);
        try (OutputStream out = connection.getOutputStream()) { out.write(bytes); }
        int code = connection.getResponseCode();
        if (code >= 300 && code < 400) {
            connection.disconnect();
            throw new SecurityException("Server redirects are not followed by Find My Phone.");
        }
        InputStream stream = code >= 200 && code < 300
                ? connection.getInputStream() : connection.getErrorStream();
        StringBuilder text = new StringBuilder();
        try (BufferedReader reader = new BufferedReader(
                new InputStreamReader(stream, StandardCharsets.UTF_8))) {
            String line;
            while ((line = reader.readLine()) != null) text.append(line);
        }
        connection.disconnect();
        JSONObject result = new JSONObject(text.toString());
        if (code < 200 || code >= 300) throw new IllegalStateException(
                result.optString("error", "HTTP " + code));
        return result;
    }

    private static String safeMessage(Exception error) {
        String message = error.getMessage();
        return message == null ? error.getClass().getSimpleName() : message;
    }

    @Override
    protected void onDestroy() {
        worker.shutdown();
        super.onDestroy();
    }
}
