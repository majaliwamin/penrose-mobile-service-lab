package lab.penrose.remoteagent;

import android.app.Notification;
import android.app.NotificationChannel;
import android.app.NotificationManager;
import android.app.PendingIntent;
import android.app.Service;
import android.content.Intent;
import android.content.pm.ServiceInfo;
import android.media.projection.MediaProjection;
import android.media.projection.MediaProjectionManager;
import android.os.Build;
import android.os.Handler;
import android.os.IBinder;
import android.os.Looper;

/**
 * Foreground capture service.
 *
 * <p>Android requires a visible foreground notification for MediaProjection
 * capture. Penrose never hides this notification: it is the operator's
 * evidence that the handset is being mirrored. The service also opens the
 * local abstract socket that the workstation reaches through
 * {@code adb forward}, and it closes the projection when the host stops the
 * session or the technician removes the notification.</p>
 */
public final class CaptureService extends Service {
    static final String CHANNEL = "penrose_remote_capture";
    static final int NOTIFICATION_ID = 2402;

    static final String EXTRA_RESULT_CODE = "penrose_result_code";
    static final String EXTRA_RESULT_DATA = "penrose_result_data";
    static final String EXTRA_TOKEN = "penrose_token";
    static final String EXTRA_SESSION_ID = "penrose_session_id";
    static final String EXTRA_SOCKET = "penrose_socket";
    static final String EXTRA_LAN_HOST = "penrose_lan_host";
    static final String EXTRA_LAN_PORT = "penrose_lan_port";
    static final String EXTRA_LAN_TLS_FINGERPRINT = "penrose_lan_tls_fingerprint";
    static final String EXTRA_BITRATE = "penrose_bitrate";
    static final String EXTRA_FPS = "penrose_fps";

    private MediaProjection projection;
    private AgentServer server;
    private final Handler handler = new Handler(Looper.getMainLooper());

    @Override
    public void onCreate() {
        super.onCreate();
        NotificationManager manager = (NotificationManager) getSystemService(
                NOTIFICATION_SERVICE);
        if (manager != null) {
            NotificationChannel channel = new NotificationChannel(
                    CHANNEL, "Penrose remote capture",
                    NotificationManager.IMPORTANCE_LOW);
            channel.setDescription(
                    "Visible while the Penrose workstation mirrors this screen.");
            manager.createNotificationChannel(channel);
        }
    }

    @Override
    public int onStartCommand(Intent intent, int flags, int startId) {
        if (intent == null) {
            stopSelf();
            return START_NOT_STICKY;
        }
        Notification notification = buildNotification();
        if (Build.VERSION.SDK_INT >= Build.VERSION_CODES.Q) {
            startForeground(NOTIFICATION_ID, notification,
                    ServiceInfo.FOREGROUND_SERVICE_TYPE_MEDIA_PROJECTION);
        } else {
            startForeground(NOTIFICATION_ID, notification);
        }
        int resultCode = intent.getIntExtra(EXTRA_RESULT_CODE, 0);
        Intent data = intent.getParcelableExtra(EXTRA_RESULT_DATA);
        String token = intent.getStringExtra(EXTRA_TOKEN);
        String sessionId = intent.getStringExtra(EXTRA_SESSION_ID);
        String socket = intent.getStringExtra(EXTRA_SOCKET);
        String lanHost = intent.getStringExtra(EXTRA_LAN_HOST);
        int lanPort = intent.getIntExtra(EXTRA_LAN_PORT, 0);
        String lanTlsFingerprint = intent.getStringExtra(EXTRA_LAN_TLS_FINGERPRINT);
        int bitrate = intent.getIntExtra(EXTRA_BITRATE, 4_000_000);
        int fps = intent.getIntExtra(EXTRA_FPS, 30);
        if (projection == null) {
            MediaProjectionManager manager =
                    (MediaProjectionManager) getSystemService(MEDIA_PROJECTION_SERVICE);
            if (manager == null || data == null) {
                stopSelf();
                return START_NOT_STICKY;
            }
            projection = manager.getMediaProjection(resultCode, data);
            if (projection == null) {
                stopSelf();
                return START_NOT_STICKY;
            }
            projection.registerCallback(new MediaProjection.Callback() {
                @Override
                public void onStop() {
                    handler.post(CaptureService.this::shutdown);
                }
            }, handler);
            server = new AgentServer(this, projection, socket, lanHost, lanPort,
                    lanTlsFingerprint, token, sessionId, bitrate, fps,
                    this::shutdown);
            server.start();
        }
        return START_NOT_STICKY;
    }

    private Notification buildNotification() {
        Intent stop = new Intent(this, CaptureService.class);
        stop.setAction("lab.penrose.remoteagent.STOP");
        PendingIntent pending = PendingIntent.getService(
                this, 0, stop,
                PendingIntent.FLAG_UPDATE_CURRENT | PendingIntent.FLAG_IMMUTABLE);
        return new Notification.Builder(this, CHANNEL)
                .setContentTitle("Penrose remote workstation")
                .setContentText("Screen capture is active. Stop it from the workstation.")
                .setSmallIcon(android.R.drawable.presence_video_online)
                .setOngoing(true)
                .addAction(new Notification.Action.Builder(
                        android.graphics.drawable.Icon.createWithResource(
                                "android",
                                android.R.drawable.ic_menu_close_clear_cancel),
                        "Stop capture", pending).build())
                .build();
    }

    @Override
    public void onDestroy() {
        shutdown();
        super.onDestroy();
    }

    @Override
    public IBinder onBind(Intent intent) {
        return null;
    }

    private void shutdown() {
        AgentServer active = server;
        server = null;
        if (active != null) {
            active.stop();
        }
        MediaProjection current = projection;
        projection = null;
        if (current != null) {
            try {
                current.stop();
            } catch (RuntimeException exc) {
                // Already stopped by the platform.
            }
        }
        stopForeground(STOP_FOREGROUND_REMOVE);
        stopSelf();
    }
}
