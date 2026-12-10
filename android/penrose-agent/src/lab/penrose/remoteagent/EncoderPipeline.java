package lab.penrose.remoteagent;

import android.content.Context;
import android.graphics.Point;
import android.hardware.display.DisplayManager;
import android.hardware.display.VirtualDisplay;
import android.media.MediaCodec;
import android.media.MediaCodecInfo;
import android.media.MediaFormat;
import android.media.projection.MediaProjection;
import android.os.Build;
import android.os.Bundle;
import android.os.Handler;
import android.os.Looper;
import android.util.DisplayMetrics;
import android.view.Display;
import android.view.Surface;
import android.view.WindowManager;

import java.io.IOException;
import java.nio.ByteBuffer;

/**
 * MediaProjection + MediaCodec H.264 pipeline owned by Penrose.
 *
 * The encoder emits Annex B access units so the browser can decode them with
 * WebCodecs without an external muxer or player. Rotation and display changes
 * restart the encoder and announce a new configuration to the workstation.
 */
final class EncoderPipeline implements DisplayManager.DisplayListener {
    interface Sink {
        void onVideo(byte[] payload, long ptsUs, boolean keyframe);

        void onConfig(int width, int height, int rotation, int density);

        void onStats(int frames, long ptsUs);

        void onError(String detail);
    }

    private static final String MIME = "video/avc";
    private static final int MAX_SHORT_SIDE = 720;
    private static final int MAX_LONG_SIDE = 1600;

    private final Context context;
    private final MediaProjection projection;
    private final Sink sink;
    private final DisplayManager displayManager;

    private volatile boolean running;
    private volatile boolean recreateRequested;
    private volatile boolean keyframeRequested;
    private volatile int desiredBitrate;
    private volatile int desiredFps;

    private Thread worker;
    private MediaCodec codec;
    private Surface surface;
    private VirtualDisplay virtualDisplay;
    private byte[] configPrefix;
    private boolean needsConfig = true;
    private int width;
    private int height;
    private int density;
    private int rotation;
    private long frames;
    private long statsStartedAt;

    EncoderPipeline(Context context, MediaProjection projection, Sink sink,
                    int bitrate, int fps) {
        this.context = context;
        this.projection = projection;
        this.sink = sink;
        this.displayManager = (DisplayManager) context.getSystemService(
                Context.DISPLAY_SERVICE);
        this.desiredBitrate = bitrate;
        this.desiredFps = fps;
    }

    int width() {
        return width;
    }

    int height() {
        return height;
    }

    int rotation() {
        return rotation;
    }

    int density() {
        return density;
    }

    int bitrate() {
        return desiredBitrate;
    }

    /**
     * Encoded stream size for the current rotation, computed without starting
     * the encoder so the hello frame can describe it immediately.
     */
    static int[] previewSize(Context context) {
        Point size;
        try {
            size = realSize(context);
        } catch (RuntimeException exc) {
            size = new Point(1080, 2408);
        }
        int rotation = currentRotation(context);
        if (rotation == 1 || rotation == 3) {
            int swap = size.x;
            size.x = size.y;
            size.y = swap;
        }
        return scale(size.x, size.y);
    }

    /** Physical panel size in the device's natural orientation. */
    static int[] panelSize(Context context) {
        try {
            Point size = realSize(context);
            return new int[]{size.x, size.y};
        } catch (RuntimeException exc) {
            return new int[]{1080, 2408};
        }
    }

    static int currentRotation(Context context) {
        try {
            WindowManager manager = (WindowManager) context.getSystemService(
                    Context.WINDOW_SERVICE);
            return manager.getDefaultDisplay().getRotation();
        } catch (RuntimeException exc) {
            return 0;
        }
    }

    static int densityDpi(Context context) {
        try {
            DisplayMetrics metrics = context.getResources().getDisplayMetrics();
            return metrics.densityDpi > 0 ? metrics.densityDpi : 450;
        } catch (RuntimeException exc) {
            return 450;
        }
    }

    void start() {
        if (running) {
            return;
        }
        running = true;
        displayManager.registerDisplayListener(this, new Handler(
                Looper.getMainLooper()));
        worker = new Thread(this::loop, "penrose-encoder");
        worker.start();
    }

    void stop() {
        running = false;
        displayManager.unregisterDisplayListener(this);
        Thread current = worker;
        worker = null;
        if (current != null && current != Thread.currentThread()) {
            try {
                current.join(3000);
            } catch (InterruptedException exc) {
                Thread.currentThread().interrupt();
            }
        }
    }

    void setBitrate(int bitrate) {
        desiredBitrate = Math.max(500_000, Math.min(20_000_000, bitrate));
        MediaCodec active = codec;
        if (active != null) {
            try {
                Bundle params = new Bundle();
                params.putInt(MediaCodec.PARAMETER_KEY_VIDEO_BITRATE,
                        desiredBitrate);
                active.setParameters(params);
            } catch (IllegalStateException exc) {
                // The encoder is between restarts; the new value is applied
                // when it is configured again.
            }
        }
    }

    void setFrameRate(int fps) {
        desiredFps = Math.max(5, Math.min(60, fps));
        recreateRequested = true;
    }

    void requestKeyframe() {
        keyframeRequested = true;
    }

    void resendConfig() {
        needsConfig = true;
        keyframeRequested = true;
        Sink target = sink;
        if (width > 0 && height > 0) {
            target.onConfig(width, height, rotation, density);
        }
    }

    @Override
    public void onDisplayAdded(int displayId) {
    }

    @Override
    public void onDisplayRemoved(int displayId) {
    }

    @Override
    public void onDisplayChanged(int displayId) {
        if (displayId == Display.DEFAULT_DISPLAY) {
            recreateRequested = true;
        }
    }

    private void loop() {
        try {
            configure();
            while (running) {
                if (recreateRequested) {
                    recreateRequested = false;
                    releaseEncoder();
                    configure();
                }
                if (keyframeRequested) {
                    keyframeRequested = false;
                    requestSyncFrame();
                }
                drainEncoder();
            }
        } catch (Throwable exc) {
            sink.onError("encoder failed: " + exc.getClass().getSimpleName());
        } finally {
            releaseEncoder();
        }
    }

    private void configure() throws IOException {
        Point size = realSize();
        rotation = displayRotation();
        density = densityDpi();
        if (rotation == 1 || rotation == 3) {
            int swap = size.x;
            size.x = size.y;
            size.y = swap;
        }
        int[] scaled = scale(size.x, size.y);
        width = scaled[0];
        height = scaled[1];

        MediaFormat format = MediaFormat.createVideoFormat(MIME, width, height);
        format.setInteger(MediaFormat.KEY_COLOR_FORMAT,
                MediaCodecInfo.CodecCapabilities.COLOR_FormatSurface);
        format.setInteger(MediaFormat.KEY_BIT_RATE, desiredBitrate);
        format.setInteger(MediaFormat.KEY_FRAME_RATE, desiredFps);
        format.setInteger(MediaFormat.KEY_I_FRAME_INTERVAL, 1);
        if (Build.VERSION.SDK_INT >= Build.VERSION_CODES.LOLLIPOP) {
            format.setInteger(
                    MediaFormat.KEY_BITRATE_MODE,
                    MediaCodecInfo.EncoderCapabilities.BITRATE_MODE_CBR);
        }
        format.setInteger(MediaFormat.KEY_PROFILE,
                MediaCodecInfo.CodecProfileLevel.AVCProfileBaseline);

        codec = MediaCodec.createEncoderByType(MIME);
        codec.configure(format, null, null, MediaCodec.CONFIGURE_FLAG_ENCODE);
        surface = codec.createInputSurface();
        codec.start();
        virtualDisplay = projection.createVirtualDisplay(
                "penrose-capture", width, height, density,
                DisplayManager.VIRTUAL_DISPLAY_FLAG_AUTO_MIRROR,
                surface, null, null);
        needsConfig = true;
        keyframeRequested = true;
        sink.onConfig(width, height, rotation, density);
    }

    private void releaseEncoder() {
        VirtualDisplay display = virtualDisplay;
        virtualDisplay = null;
        if (display != null) {
            try {
                display.release();
            } catch (RuntimeException exc) {
                // Already released by the platform.
            }
        }
        Surface input = surface;
        surface = null;
        if (input != null) {
            input.release();
        }
        MediaCodec active = codec;
        codec = null;
        if (active != null) {
            try {
                active.stop();
            } catch (IllegalStateException exc) {
                // Encoder was never started or already stopped.
            }
            active.release();
        }
        configPrefix = null;
        needsConfig = true;
    }

    private void drainEncoder() {
        MediaCodec active = codec;
        if (active == null) {
            return;
        }
        MediaCodec.BufferInfo info = new MediaCodec.BufferInfo();
        int index = active.dequeueOutputBuffer(info, 10_000);
        if (index == MediaCodec.INFO_OUTPUT_FORMAT_CHANGED) {
            MediaFormat format = active.getOutputFormat();
            configPrefix = buildConfigPrefix(format);
            needsConfig = true;
            return;
        }
        if (index < 0) {
            return;
        }
        ByteBuffer buffer;
        try {
            buffer = active.getOutputBuffer(index);
        } catch (IllegalStateException exc) {
            return;
        }
        if (buffer != null && info.size > 0) {
            byte[] annexB = toAnnexB(buffer, info.offset, info.size);
            boolean keyframe = (info.flags
                    & MediaCodec.BUFFER_FLAG_KEY_FRAME) != 0;
            if (keyframe && needsConfig && configPrefix != null) {
                byte[] combined = new byte[configPrefix.length + annexB.length];
                System.arraycopy(configPrefix, 0, combined, 0,
                        configPrefix.length);
                System.arraycopy(annexB, 0, combined, configPrefix.length,
                        annexB.length);
                annexB = combined;
                needsConfig = false;
            }
            sink.onVideo(annexB, info.presentationTimeUs, keyframe);
            frames++;
            long now = System.currentTimeMillis();
            if (statsStartedAt == 0) {
                statsStartedAt = now;
            } else if (now - statsStartedAt >= 1000) {
                sink.onStats((int) frames, now - statsStartedAt);
            }
        }
        active.releaseOutputBuffer(index, false);
    }

    private void requestSyncFrame() {
        MediaCodec active = codec;
        if (active == null) {
            return;
        }
        try {
            Bundle params = new Bundle();
            params.putInt(MediaCodec.PARAMETER_KEY_REQUEST_SYNC_FRAME, 0);
            active.setParameters(params);
        } catch (IllegalStateException exc) {
            // Encoder is restarting.
        }
    }

    private Point realSize() {
        return realSize(context);
    }

    private static Point realSize(Context context) {
        WindowManager manager = (WindowManager) context.getSystemService(
                Context.WINDOW_SERVICE);
        Point point = new Point();
        Display display = manager.getDefaultDisplay();
        display.getRealSize(point);
        if (point.x <= 0 || point.y <= 0) {
            point.x = 1080;
            point.y = 2408;
        }
        return point;
    }

    private int displayRotation() {
        WindowManager manager = (WindowManager) context.getSystemService(
                Context.WINDOW_SERVICE);
        return manager.getDefaultDisplay().getRotation();
    }

    private int densityDpi() {
        DisplayMetrics metrics = context.getResources().getDisplayMetrics();
        return metrics.densityDpi > 0 ? metrics.densityDpi : 450;
    }

    private static int[] scale(int width, int height) {
        double factor = Math.min(
                1.0,
                Math.min((double) MAX_SHORT_SIDE / Math.min(width, height),
                        (double) MAX_LONG_SIDE / Math.max(width, height)));
        int scaledWidth = Math.max(2, (int) Math.round(width * factor));
        int scaledHeight = Math.max(2, (int) Math.round(height * factor));
        if ((scaledWidth & 1) != 0) {
            scaledWidth--;
        }
        if ((scaledHeight & 1) != 0) {
            scaledHeight--;
        }
        return new int[]{scaledWidth, scaledHeight};
    }

    private static byte[] buildConfigPrefix(MediaFormat format) {
        ByteBuffer sps = format.getByteBuffer("csd-0");
        ByteBuffer pps = format.getByteBuffer("csd-1");
        int size = lengthOf(sps) + lengthOf(pps);
        if (size == 0) {
            return null;
        }
        byte[] out = new byte[size];
        int offset = 0;
        offset = copyWithStartCode(sps, out, offset);
        offset = copyWithStartCode(pps, out, offset);
        if (offset == 0) {
            return null;
        }
        if (offset < out.length) {
            byte[] trimmed = new byte[offset];
            System.arraycopy(out, 0, trimmed, 0, offset);
            return trimmed;
        }
        return out;
    }

    private static int lengthOf(ByteBuffer buffer) {
        return buffer == null ? 0 : buffer.remaining();
    }

    private static int copyWithStartCode(ByteBuffer buffer, byte[] out,
                                         int offset) {
        if (buffer == null || buffer.remaining() <= 0) {
            return offset;
        }
        ByteBuffer copy = buffer.duplicate();
        int start = copy.position();
        if (copy.remaining() >= 4
                && copy.get(start) == 0 && copy.get(start + 1) == 0
                && copy.get(start + 2) == 0 && copy.get(start + 3) == 1) {
            int count = copy.remaining();
            copy.get(out, offset, count);
            return offset + count;
        }
        out[offset] = 0;
        out[offset + 1] = 0;
        out[offset + 2] = 0;
        out[offset + 3] = 1;
        offset += 4;
        int count = Math.min(copy.remaining(), out.length - offset);
        copy.get(out, offset, count);
        return offset + count;
    }

    private static byte[] toAnnexB(ByteBuffer buffer, int offset, int size) {
        byte[] source = new byte[size];
        ByteBuffer copy = buffer.duplicate();
        copy.position(offset);
        copy.get(source, 0, size);
        if (size >= 4 && source[0] == 0 && source[1] == 0
                && source[2] == 0 && source[3] == 1) {
            return source;
        }
        int capacity = size + 8;
        byte[] out = new byte[capacity];
        int read = 0;
        int write = 0;
        while (read + 4 <= size) {
            int length = ((source[read] & 0xFF) << 24)
                    | ((source[read + 1] & 0xFF) << 16)
                    | ((source[read + 2] & 0xFF) << 8)
                    | (source[read + 3] & 0xFF);
            read += 4;
            if (length <= 0 || read + length > size) {
                break;
            }
            if (write + 4 + length > capacity) {
                capacity = (write + 4 + length) * 2;
                byte[] grown = new byte[capacity];
                System.arraycopy(out, 0, grown, 0, write);
                out = grown;
            }
            out[write] = 0;
            out[write + 1] = 0;
            out[write + 2] = 0;
            out[write + 3] = 1;
            write += 4;
            System.arraycopy(source, read, out, write, length);
            write += length;
            read += length;
        }
        if (write == 0) {
            return source;
        }
        if (write == out.length) {
            return out;
        }
        byte[] trimmed = new byte[write];
        System.arraycopy(out, 0, trimmed, 0, write);
        return trimmed;
    }
}
