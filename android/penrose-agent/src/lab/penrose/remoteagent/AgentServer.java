package lab.penrose.remoteagent;

import android.content.Context;
import android.media.projection.MediaProjection;
import android.net.LocalServerSocket;
import android.net.LocalSocket;
import android.os.Build;

import org.json.JSONException;
import org.json.JSONObject;

import java.io.Closeable;
import java.io.DataInputStream;
import java.io.IOException;
import java.io.InputStream;
import java.io.OutputStream;
import java.net.Socket;
import java.nio.charset.StandardCharsets;

import javax.net.ssl.SSLException;
import javax.net.ssl.SSLSocket;

/**
 * Capture-side server for the Penrose mirror protocol.
 *
 * <p>The workstation reaches this server through
 * {@code adb forward tcp:PORT localabstract:SOCKET}. The server sends a single
 * hello frame that binds the stream to the workstation session token, then
 * starts the H.264 encoder. Control frames from the host adjust bitrate and
 * frame rate, request keyframes, measure clock offset and stop the session.
 * The socket is unauthenticated at the transport level on purpose: ADB already
 * provides the authenticated, per-device channel, and the hello digest proves
 * which Penrose session the stream belongs to. The QR LAN path is a TLS
 * client with a pinned workstation certificate instead of an ADB socket; the
 * hello token checks are the same on both paths.</p>
 */
final class AgentServer implements EncoderPipeline.Sink {
    private final Context context;
    private final MediaProjection projection;
    private final String socketName;
    private final String lanHost;
    private final int lanPort;
    private final String tlsFingerprint;
    private final String token;
    private final String sessionId;
    private final int bitrate;
    private final int fps;
    private final Runnable onFinished;

    private final Object writeLock = new Object();
    private volatile boolean running;
    private volatile LocalServerSocket serverSocket;
    private volatile Closeable client;
    private volatile OutputStream out;
    private volatile EncoderPipeline encoder;
    private volatile boolean clientGone;

    AgentServer(Context context, MediaProjection projection, String socketName,
                String token, String sessionId, int bitrate, int fps,
                Runnable onFinished) {
        this(context, projection, socketName, null, 0, null, token, sessionId,
                bitrate, fps, onFinished);
    }

    AgentServer(Context context, MediaProjection projection, String socketName,
                String lanHost, int lanPort, String tlsFingerprint, String token,
                String sessionId, int bitrate, int fps, Runnable onFinished) {
        this.context = context;
        this.projection = projection;
        this.socketName = socketName;
        this.lanHost = lanHost;
        this.lanPort = lanPort;
        this.tlsFingerprint = tlsFingerprint;
        this.token = token;
        this.sessionId = sessionId;
        this.bitrate = bitrate;
        this.fps = fps;
        this.onFinished = onFinished;
    }

    void start() {
        running = true;
        Thread thread = new Thread(
                lanHost == null ? this::acceptLoop : this::connectLanLoop,
                "penrose-agent-server");
        thread.setDaemon(true);
        thread.start();
    }

    void stop() {
        running = false;
        EncoderPipeline active = encoder;
        encoder = null;
        if (active != null) {
            active.stop();
        }
        closeClient();
        LocalServerSocket server = serverSocket;
        serverSocket = null;
        if (server != null) {
            try {
                server.close();
            } catch (IOException exc) {
                // Already closed.
            }
        }
    }

    private void connectLanLoop() {
        while (running) {
            SSLSocket socket = null;
            try {
                socket = TlsPin.connect(lanHost, lanPort, tlsFingerprint, 10000);
                socket.setTcpNoDelay(true);
                stream(socket);
                break;
            } catch (SSLException exc) {
                closeQuietly(socket);
                running = false;
                break;
            } catch (IOException exc) {
                closeQuietly(socket);
                if (running) sleepQuietly(1000);
            }
        }
        if (running) {
            running = false;
            runFinished();
        }
    }

    private void acceptLoop() {
        while (running) {
            LocalServerSocket server = openServer();
            if (server == null) {
                break;
            }
            try {
                LocalSocket accepted = server.accept();
                if (!running) {
                    closeQuietly(accepted);
                    break;
                }
                stream(accepted);
            } catch (IOException exc) {
                if (running) {
                    sleepQuietly(250);
                }
            } finally {
                LocalServerSocket current = serverSocket;
                serverSocket = null;
                if (current != null) {
                    try {
                        current.close();
                    } catch (IOException exc) {
                        // Already closed.
                    }
                }
            }
        }
        if (running) {
            running = false;
            runFinished();
        }
    }

    private LocalServerSocket openServer() {
        for (int attempt = 0; running && attempt < 20; attempt++) {
            try {
                LocalServerSocket server = new LocalServerSocket(socketName);
                serverSocket = server;
                return server;
            } catch (IOException exc) {
                sleepQuietly(100);
            }
        }
        return null;
    }

    private void stream(LocalSocket accepted) {
        try {
            accepted.setSoTimeout(0);
            stream(accepted, accepted.getInputStream(), accepted.getOutputStream());
        } catch (IOException exc) {
            closeQuietly(accepted);
        }
    }

    private void stream(Socket accepted) throws IOException {
        stream(accepted, accepted.getInputStream(), accepted.getOutputStream());
    }

    private void stream(Closeable accepted, InputStream input, OutputStream output) {
        clientGone = false;
        client = accepted;
        final DataInputStream reader;
        try {
            reader = new DataInputStream(input);
            out = output;
        } catch (Exception exc) {
            closeClient();
            return;
        }
        try {
            sendHello();
        } catch (IOException | JSONException exc) {
            closeClient();
            return;
        }
        EncoderPipeline pipeline = new EncoderPipeline(context, projection,
                this, bitrate, fps);
        encoder = pipeline;
        Thread control = new Thread(() -> readControl(reader),
                "penrose-agent-control");
        control.setDaemon(true);
        control.start();
        pipeline.start();
        try {
            control.join();
        } catch (InterruptedException exc) {
            Thread.currentThread().interrupt();
        }
        pipeline.stop();
        if (encoder == pipeline) {
            encoder = null;
        }
        closeClient();
        if (running) {
            sleepQuietly(150);
        }
    }

    private void sendHello() throws IOException, JSONException {
        int[] size = EncoderPipeline.previewSize(context);
        JSONObject hello = new JSONObject();
        hello.put("protocol", Protocol.PROTOCOL);
        hello.put("codec", "h264");
        hello.put("width", size[0]);
        hello.put("height", size[1]);
        hello.put("panel_width", EncoderPipeline.panelSize(context)[0]);
        hello.put("panel_height", EncoderPipeline.panelSize(context)[1]);
        hello.put("rotation", EncoderPipeline.currentRotation(context));
        hello.put("density", EncoderPipeline.densityDpi(context));
        hello.put("agent_version", Protocol.randomVersion());
        hello.put("token_digest", Protocol.sha256Hex(token));
        hello.put("session_id", sessionId);
        hello.put("model", Build.MODEL == null ? "" : Build.MODEL);
        hello.put("manufacturer", Build.MANUFACTURER == null
                ? "" : Build.MANUFACTURER);
        hello.put("android", Build.VERSION.RELEASE == null
                ? "" : Build.VERSION.RELEASE);
        hello.put("brand", Build.BRAND == null ? "" : Build.BRAND);
        hello.put("device", Build.DEVICE == null ? "" : Build.DEVICE);
        hello.put("product", Build.PRODUCT == null ? "" : Build.PRODUCT);
        hello.put("board", Build.BOARD == null ? "" : Build.BOARD);
        hello.put("hardware", Build.HARDWARE == null ? "" : Build.HARDWARE);
        hello.put("build_id", Build.ID == null ? "" : Build.ID);
        DeviceProfile.addTo(hello, context);
        write(Protocol.frame(Protocol.TYPE_HELLO, 0, 0,
                Protocol.json(hello.toString())));
    }

    private void readControl(DataInputStream input) {
        try {
            while (running && !clientGone) {
                Protocol.Header header = Protocol.readHeader(input);
                byte[] payload = new byte[header.length];
                input.readFully(payload);
                if (header.type != Protocol.TYPE_CONTROL) {
                    continue;
                }
                JSONObject message = new JSONObject(
                        new String(payload, StandardCharsets.UTF_8));
                handleControl(message);
            }
        } catch (IOException exc) {
            // Host closed the stream or the agent is stopping.
        } catch (JSONException exc) {
            // Ignore malformed control payloads; the stream stays usable.
        } finally {
            clientGone = true;
        }
    }

    private void handleControl(JSONObject message) throws JSONException {
        String op = message.optString("op");
        EncoderPipeline pipeline = encoder;
        switch (op) {
            case "sync":
            case "ping": {
                JSONObject pong = new JSONObject();
                pong.put("op", "pong");
                pong.put("device_us", System.nanoTime() / 1000L);
                pong.put("host_us", message.optLong("host_us", 0));
                sendJson(Protocol.TYPE_CONTROL, pong);
                break;
            }
            case "set_bitrate":
                if (pipeline != null) {
                    pipeline.setBitrate(message.optInt("value", bitrate));
                }
                sendControlAck("bitrate");
                break;
            case "set_frame_rate":
                if (pipeline != null) {
                    pipeline.setFrameRate(message.optInt("value", fps));
                }
                sendControlAck("frame_rate");
                break;
            case "request_keyframe":
                if (pipeline != null) {
                    pipeline.requestKeyframe();
                }
                sendControlAck("keyframe");
                break;
            case "stop":
                sendBye("technician_stop");
                running = false;
                runFinished();
                break;
            default:
                break;
        }
    }

    private void sendControlAck(String op) {
        try {
            JSONObject ack = new JSONObject();
            ack.put("op", op);
            sendJson(Protocol.TYPE_CONTROL, ack);
        } catch (JSONException exc) {
            // Values are plain strings and cannot fail in practice.
        }
    }

    private void sendBye(String reason) {
        try {
            JSONObject bye = new JSONObject();
            bye.put("op", "bye");
            bye.put("reason", reason);
            sendJson(Protocol.TYPE_BYE, bye);
        } catch (JSONException exc) {
            // Ignore.
        }
    }

    private void sendJson(int type, JSONObject value) {
        try {
            write(Protocol.frame(type, 0, 0,
                    Protocol.json(value.toString())));
        } catch (IOException exc) {
            clientGone = true;
        }
    }

    private void write(byte[] frame) throws IOException {
        OutputStream stream = out;
        if (stream == null) {
            throw new IOException("stream is not connected");
        }
        synchronized (writeLock) {
            stream.write(frame);
            stream.flush();
        }
    }

    @Override
    public void onVideo(byte[] payload, long ptsUs, boolean keyframe) {
        try {
            write(Protocol.frame(Protocol.TYPE_VIDEO,
                    keyframe ? Protocol.FRAME_KEY : 0, ptsUs, payload));
        } catch (IOException exc) {
            clientGone = true;
        }
    }

    @Override
    public void onConfig(int width, int height, int rotation, int density) {
        try {
            JSONObject config = new JSONObject();
            config.put("codec", "h264");
            config.put("width", width);
            config.put("height", height);
            config.put("rotation", rotation);
            config.put("density", density);
            sendJson(Protocol.TYPE_CONFIG, config);
        } catch (JSONException exc) {
            // Values are integers.
        }
    }

    @Override
    public void onStats(int frames, long windowMs) {
        try {
            JSONObject stats = new JSONObject();
            stats.put("frames", frames);
            stats.put("window_ms", windowMs);
            stats.put("fps", windowMs <= 0 ? 0
                    : Math.round(frames * 1000.0 / windowMs));
            EncoderPipeline pipeline = encoder;
            if (pipeline != null) {
                stats.put("stream_width", pipeline.width());
                stats.put("stream_height", pipeline.height());
                stats.put("bitrate", pipeline.bitrate());
            }
            sendJson(Protocol.TYPE_STATS, stats);
        } catch (JSONException exc) {
            // Ignore.
        }
    }

    @Override
    public void onError(String detail) {
        try {
            JSONObject error = new JSONObject();
            error.put("op", "error");
            error.put("detail", detail == null ? "encoder failure" : detail);
            sendJson(Protocol.TYPE_CONTROL, error);
        } catch (JSONException exc) {
            // Ignore.
        }
        running = false;
        runFinished();
    }

    private void runFinished() {
        Runnable callback = onFinished;
        if (callback != null) {
            callback.run();
        }
    }

    private void closeClient() {
        clientGone = true;
        out = null;
        Closeable socket = client;
        client = null;
        if (socket != null) {
            try {
                socket.close();
            } catch (IOException exc) {
                // Already closed.
            }
        }
    }

    private static void closeQuietly(Socket socket) {
        try {
            socket.close();
        } catch (IOException exc) {
            // Already closed.
        }
    }

    private static void closeQuietly(LocalSocket socket) {
        try {
            socket.close();
        } catch (IOException exc) {
            // Already closed.
        }
    }

    private static void sleepQuietly(long millis) {
        try {
            Thread.sleep(millis);
        } catch (InterruptedException exc) {
            Thread.currentThread().interrupt();
        }
    }
}
