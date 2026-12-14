package lab.penrose.remoteagent;

import android.app.Activity;
import android.content.Intent;
import android.media.projection.MediaProjectionManager;
import android.os.Bundle;
import android.widget.Toast;
import android.net.Uri;

/**
 * Minimal consent activity for the Penrose capture agent.
 *
 * <p>The activity has no user interface of its own. It is launched by the
 * Penrose workstation with a session token, shows the platform
 * MediaProjection consent dialog, and hands the granted projection to the
 * foreground capture service. The technician must approve the dialog; a
 * cancelled dialog never starts a capture.</p>
 */
public final class MainActivity extends Activity {
    static final int REQUEST_CAPTURE = 2401;

    private String token;
    private String sessionId;
    private String socketName;
    private int bitrate;
    private int fps;

    @Override
    protected void onCreate(Bundle state) {
        super.onCreate(state);
        Intent source = getIntent();
        Uri enrollment = source.getData();
        if (enrollment != null && "penrose".equals(enrollment.getScheme())
                && "enroll".equals(enrollment.getHost())) {
            redeemEnrollment(enrollment);
            return;
        }
        token = source.getStringExtra("penrose_session_token");
        sessionId = source.getStringExtra("penrose_session_id");
        socketName = source.getStringExtra("penrose_socket");
        bitrate = source.getIntExtra("penrose_bitrate", 4_000_000);
        fps = source.getIntExtra("penrose_fps", 30);
        if (token == null || token.isEmpty()
                || sessionId == null || sessionId.isEmpty()
                || socketName == null || socketName.isEmpty()) {
            Toast.makeText(this, "Penrose session details are missing.",
                    Toast.LENGTH_LONG).show();
            finish();
            return;
        }
        MediaProjectionManager manager = (MediaProjectionManager) getSystemService(
                MEDIA_PROJECTION_SERVICE);
        if (manager == null) {
            Toast.makeText(this, "Screen capture is unavailable on this device.",
                    Toast.LENGTH_LONG).show();
            finish();
            return;
        }
        startActivityForResult(manager.createScreenCaptureIntent(),
                REQUEST_CAPTURE);
    }

    private void redeemEnrollment(Uri enrollment) {
        String endpoint = enrollment.getQueryParameter("endpoint");
        String attemptId = enrollment.getQueryParameter("attempt_id");
        String qrSession = enrollment.getQueryParameter("session_id");
        String qrToken = enrollment.getQueryParameter("token");
        if (endpoint == null || attemptId == null || qrSession == null
                || qrToken == null || qrToken.length() < 32) {
            Toast.makeText(this, "Invalid Penrose enrollment QR.", Toast.LENGTH_LONG).show();
            finish();
            return;
        }
        Toast.makeText(this, "Contacting Penrose workstation…", Toast.LENGTH_SHORT).show();
        EnrollmentClient.redeem(endpoint, attemptId, qrSession, qrToken,
                (success, message) -> {
                    Toast.makeText(this, message, Toast.LENGTH_LONG).show();
                    finish();
                });
    }

    @Override
    protected void onActivityResult(int requestCode, int resultCode, Intent data) {
        super.onActivityResult(requestCode, resultCode, data);
        if (requestCode != REQUEST_CAPTURE) {
            finish();
            return;
        }
        if (resultCode != RESULT_OK || data == null) {
            Toast.makeText(this,
                    "Screen capture was not approved; no mirroring started.",
                    Toast.LENGTH_LONG).show();
            finish();
            return;
        }
        Intent service = new Intent(this, CaptureService.class);
        service.putExtra(CaptureService.EXTRA_RESULT_CODE, resultCode);
        service.putExtra(CaptureService.EXTRA_RESULT_DATA, data);
        service.putExtra(CaptureService.EXTRA_TOKEN, token);
        service.putExtra(CaptureService.EXTRA_SESSION_ID, sessionId);
        service.putExtra(CaptureService.EXTRA_SOCKET, socketName);
        service.putExtra(CaptureService.EXTRA_BITRATE, bitrate);
        service.putExtra(CaptureService.EXTRA_FPS, fps);
        startForegroundService(service);
        finish();
    }
}
