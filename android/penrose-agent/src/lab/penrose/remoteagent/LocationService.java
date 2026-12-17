package lab.penrose.remoteagent;

import android.Manifest;
import android.app.Notification;
import android.app.NotificationChannel;
import android.app.NotificationManager;
import android.app.Service;
import android.content.Intent;
import android.content.SharedPreferences;
import android.content.pm.PackageManager;
import android.location.Location;
import android.location.LocationListener;
import android.location.LocationManager;
import android.os.Build;
import android.os.Bundle;
import android.os.Handler;
import android.os.IBinder;
import android.os.Looper;

import org.json.JSONObject;

import java.util.concurrent.ExecutorService;
import java.util.concurrent.Executors;

/**
 * User-visible location foreground service. It reports only after explicit
 * Android location permission and a one-time account pairing operation.
 */
public final class LocationService extends Service implements LocationListener {
    private static final String CHANNEL = "penrose_find_phone_location";
    private static final int NOTIFICATION_ID = 2511;
    private static final long MIN_INTERVAL_MS = 5 * 60 * 1000L;
    private static final float MIN_DISTANCE_METRES = 100f;

    private final Handler handler = new Handler(Looper.getMainLooper());
    private final ExecutorService worker = Executors.newSingleThreadExecutor();
    private LocationManager locations;
    private boolean requesting;
    private final Runnable heartbeat = new Runnable() {
        @Override public void run() {
            sendHeartbeat();
            handler.postDelayed(this, 15 * 60 * 1000L);
        }
    };

    @Override
    public void onCreate() {
        super.onCreate();
        locations = (LocationManager) getSystemService(LOCATION_SERVICE);
        NotificationManager manager = (NotificationManager) getSystemService(NOTIFICATION_SERVICE);
        if (manager != null) {
            manager.createNotificationChannel(new NotificationChannel(
                    CHANNEL, "Penrose phone location",
                    NotificationManager.IMPORTANCE_LOW));
        }
    }

    @Override
    public int onStartCommand(Intent intent, int flags, int startId) {
        SharedPreferences prefs = getSharedPreferences("penrose_find_phone", MODE_PRIVATE);
        if (prefs.getString("agent_token", "").isEmpty()
                || prefs.getString("server_url", "").isEmpty()) {
            stopSelf();
            return START_NOT_STICKY;
        }
        boolean fine = checkSelfPermission(Manifest.permission.ACCESS_FINE_LOCATION)
                == PackageManager.PERMISSION_GRANTED;
        boolean coarse = checkSelfPermission(Manifest.permission.ACCESS_COARSE_LOCATION)
                == PackageManager.PERMISSION_GRANTED;
        if (!fine && !coarse) {
            stopSelf();
            return START_NOT_STICKY;
        }
        Notification notification = new Notification.Builder(this, CHANNEL)
                .setContentTitle("Penrose Find My Phone")
                .setContentText("Location reporting is active while this service runs.")
                .setSmallIcon(android.R.drawable.ic_menu_mylocation)
                .setOngoing(true)
                .build();
        if (Build.VERSION.SDK_INT >= Build.VERSION_CODES.Q) {
            startForeground(NOTIFICATION_ID, notification,
                    android.content.pm.ServiceInfo.FOREGROUND_SERVICE_TYPE_LOCATION);
        } else {
            startForeground(NOTIFICATION_ID, notification);
        }
        beginUpdates();
        handler.removeCallbacks(heartbeat);
        handler.post(heartbeat);
        return START_STICKY;
    }

    private void beginUpdates() {
        if (requesting || locations == null) return;
        boolean fine = checkSelfPermission(Manifest.permission.ACCESS_FINE_LOCATION)
                == PackageManager.PERMISSION_GRANTED;
        boolean coarse = checkSelfPermission(Manifest.permission.ACCESS_COARSE_LOCATION)
                == PackageManager.PERMISSION_GRANTED;
        if (!fine && !coarse) {
            stopSelf();
            return;
        }
        try {
            if (locations.isProviderEnabled(LocationManager.GPS_PROVIDER)) {
                locations.requestLocationUpdates(LocationManager.GPS_PROVIDER,
                        MIN_INTERVAL_MS, MIN_DISTANCE_METRES, this, Looper.getMainLooper());
                requesting = true;
            }
            if (locations.isProviderEnabled(LocationManager.NETWORK_PROVIDER)) {
                locations.requestLocationUpdates(LocationManager.NETWORK_PROVIDER,
                        MIN_INTERVAL_MS, MIN_DISTANCE_METRES, this, Looper.getMainLooper());
                requesting = true;
            }
            Location last = null;
            if (fine && locations.isProviderEnabled(LocationManager.GPS_PROVIDER)) {
                last = locations.getLastKnownLocation(LocationManager.GPS_PROVIDER);
            }
            if (last == null && locations.isProviderEnabled(LocationManager.NETWORK_PROVIDER)) {
                last = locations.getLastKnownLocation(LocationManager.NETWORK_PROVIDER);
            }
            if (last != null) onLocationChanged(last);
            if (!requesting) stopSelf();
        } catch (SecurityException error) {
            stopSelf();
        }
    }

    @Override
    public void onLocationChanged(Location location) {
        if (location == null) return;
        SharedPreferences prefs = getSharedPreferences("penrose_find_phone", MODE_PRIVATE);
        String base = prefs.getString("server_url", "");
        String token = prefs.getString("agent_token", "");
        if (base.isEmpty() || token.isEmpty()) return;
        worker.execute(() -> {
            try {
                JSONObject payload = new JSONObject();
                payload.put("latitude", location.getLatitude());
                payload.put("longitude", location.getLongitude());
                if (location.hasAccuracy()) payload.put("accuracy_metres", location.getAccuracy());
                payload.put("recorded_at", location.getTime() / 1000L);
                payload.put("location_permission", true);
                LocationActivity.post(base + "/api/find-my-phone/agent/location",
                        payload, token);
            } catch (Exception ignored) {
                // Keep the foreground service alive; the next fix retries delivery.
            }
        });
    }

    private void sendHeartbeat() {
        SharedPreferences prefs = getSharedPreferences("penrose_find_phone", MODE_PRIVATE);
        String base = prefs.getString("server_url", "");
        String token = prefs.getString("agent_token", "");
        if (base.isEmpty() || token.isEmpty()) return;
        boolean permitted = checkSelfPermission(Manifest.permission.ACCESS_FINE_LOCATION)
                == PackageManager.PERMISSION_GRANTED
                || checkSelfPermission(Manifest.permission.ACCESS_COARSE_LOCATION)
                == PackageManager.PERMISSION_GRANTED;
        worker.execute(() -> {
            try {
                JSONObject payload = new JSONObject();
                payload.put("location_permission", permitted);
                LocationActivity.post(base + "/api/find-my-phone/agent/heartbeat",
                        payload, token);
            } catch (Exception ignored) {
                // Connectivity failures are retried by the next heartbeat/location fix.
            }
        });
    }

    @Override public void onProviderEnabled(String provider) { }
    @Override public void onProviderDisabled(String provider) { }
    @Override public void onStatusChanged(String provider, int status, Bundle extras) { }

    @Override
    public void onDestroy() {
        handler.removeCallbacks(heartbeat);
        if (locations != null && requesting) {
            try { locations.removeUpdates(this); } catch (SecurityException ignored) { }
        }
        requesting = false;
        worker.shutdown();
        stopForeground(STOP_FOREGROUND_REMOVE);
        super.onDestroy();
    }

    @Override public IBinder onBind(Intent intent) { return null; }
}
