package lab.penrose.remoteagent;

import android.app.ActivityManager;
import android.content.Context;
import android.content.Intent;
import android.content.IntentFilter;
import android.hardware.Sensor;
import android.hardware.SensorManager;
import android.hardware.camera2.CameraManager;
import android.net.ConnectivityManager;
import android.net.Network;
import android.net.NetworkCapabilities;
import android.os.BatteryManager;
import android.os.Build;
import android.os.Environment;
import android.os.PowerManager;
import android.os.StatFs;

import org.json.JSONArray;
import org.json.JSONException;
import org.json.JSONObject;

import java.util.List;

/**
 * Collects public hardware facts for the authenticated hello frame.
 *
 * <p>Every value comes from an ordinary Android API. Nothing here reads a
 * serial number, IMEI, MAC address, SSID or account data. When Android does
 * not expose a value (for example the SoC name before API 31) the field is left
 * empty and the workstation shows "not reported" instead of guessing.</p>
 */
final class DeviceProfile {
    private DeviceProfile() {
    }

    static void addTo(JSONObject hello, Context context) {
        put(hello, "fingerprint", Build.FINGERPRINT);
        put(hello, "sdk", Build.VERSION.SDK_INT);
        String socManufacturer = "";
        String socModel = "";
        if (Build.VERSION.SDK_INT >= 31) {
            socManufacturer = Build.SOC_MANUFACTURER;
            socModel = Build.SOC_MODEL;
        }
        put(hello, "soc_manufacturer", socManufacturer);
        put(hello, "soc_model", socModel);
        JSONArray abis = new JSONArray();
        String[] supported = Build.SUPPORTED_ABIS;
        if (supported != null) {
            for (int i = 0; i < supported.length && i < 4; i++) {
                if (supported[i] != null && !supported[i].isEmpty()) {
                    abis.put(supported[i]);
                }
            }
        }
        try {
            hello.put("abis", abis);
        } catch (JSONException exc) {
            // The array holds plain strings.
        }
        addBattery(hello, context);
        addStorage(hello);
        addMemory(hello, context);
        addThermal(hello, context);
        addNetwork(hello, context);
        addCameras(hello, context);
        addSensors(hello, context);
    }

    private static void addBattery(JSONObject hello, Context context) {
        JSONObject battery = new JSONObject();
        try {
            BatteryManager manager = (BatteryManager) context.getSystemService(
                    Context.BATTERY_SERVICE);
            if (manager != null) {
                int capacity = manager.getIntProperty(
                        BatteryManager.BATTERY_PROPERTY_CAPACITY);
                if (capacity >= 0 && capacity <= 100) {
                    put(battery, "level", capacity);
                }
                boolean charging = manager.isCharging();
                put(battery, "charging", charging);
                put(battery, "external_power", charging);
            }
            Intent intent = context.registerReceiver(null,
                    new IntentFilter(Intent.ACTION_BATTERY_CHANGED));
            if (intent != null) {
                int level = intent.getIntExtra(BatteryManager.EXTRA_LEVEL, -1);
                int scale = intent.getIntExtra(BatteryManager.EXTRA_SCALE, -1);
                if (level >= 0 && scale > 0) {
                    put(battery, "level", Math.round(level * 100f / scale));
                }
                put(battery, "status", batteryStatus(
                        intent.getIntExtra(BatteryManager.EXTRA_STATUS, -1)));
                put(battery, "plugged", plugged(
                        intent.getIntExtra(BatteryManager.EXTRA_PLUGGED, 0)));
                int temperature = intent.getIntExtra(
                        BatteryManager.EXTRA_TEMPERATURE, Integer.MIN_VALUE);
                if (temperature != Integer.MIN_VALUE
                        && temperature > -400 && temperature < 1200) {
                    put(battery, "temperature_c", temperature / 10.0);
                }
                int voltage = intent.getIntExtra(BatteryManager.EXTRA_VOLTAGE, -1);
                if (voltage > 0 && voltage <= 12000) {
                    put(battery, "voltage_mv", voltage);
                }
                put(battery, "health", batteryHealth(
                        intent.getIntExtra(BatteryManager.EXTRA_HEALTH, -1)));
            }
        } catch (RuntimeException exc) {
            // Some vendors restrict the sticky battery broadcast; manager values remain.
        }
        try {
            hello.put("battery", battery);
        } catch (JSONException exc) {
            // Values are plain primitives.
        }
    }

    private static void addStorage(JSONObject hello) {
        JSONObject storage = new JSONObject();
        try {
            StatFs stat = new StatFs(Environment.getDataDirectory().getPath());
            put(storage, "total_bytes", stat.getTotalBytes());
            put(storage, "available_bytes", stat.getAvailableBytes());
        } catch (RuntimeException exc) {
            // Storage statistics are unavailable on this device.
        }
        try {
            hello.put("storage", storage);
        } catch (JSONException exc) {
            // Values are plain integers.
        }
    }

    private static void addMemory(JSONObject hello, Context context) {
        JSONObject memory = new JSONObject();
        try {
            ActivityManager manager = (ActivityManager) context.getSystemService(
                    Context.ACTIVITY_SERVICE);
            if (manager != null) {
                ActivityManager.MemoryInfo info = new ActivityManager.MemoryInfo();
                manager.getMemoryInfo(info);
                put(memory, "total_bytes", info.totalMem);
                put(memory, "available_bytes", info.availMem);
                put(memory, "low_memory", info.lowMemory);
            }
        } catch (RuntimeException exc) {
            // Memory information is unavailable on this device.
        }
        try {
            hello.put("memory", memory);
        } catch (JSONException exc) {
            // Values are plain primitives.
        }
    }

    private static void addThermal(JSONObject hello, Context context) {
        JSONObject thermal = new JSONObject();
        try {
            PowerManager manager = (PowerManager) context.getSystemService(
                    Context.POWER_SERVICE);
            if (manager != null) {
                put(thermal, "status", thermalStatus(manager.getCurrentThermalStatus()));
            }
        } catch (RuntimeException exc) {
            // Thermal status is unavailable on this device.
        }
        try {
            hello.put("thermal", thermal);
        } catch (JSONException exc) {
            // Values are plain strings.
        }
    }

    private static void addNetwork(JSONObject hello, Context context) {
        JSONObject network = new JSONObject();
        try {
            ConnectivityManager manager = (ConnectivityManager) context.getSystemService(
                    Context.CONNECTIVITY_SERVICE);
            if (manager != null) {
                Network active = manager.getActiveNetwork();
                NetworkCapabilities caps = active == null
                        ? null : manager.getNetworkCapabilities(active);
                put(network, "connected", caps != null);
                String transport = "none";
                if (caps != null) {
                    if (caps.hasTransport(NetworkCapabilities.TRANSPORT_WIFI)) {
                        transport = "wifi";
                    } else if (caps.hasTransport(NetworkCapabilities.TRANSPORT_CELLULAR)) {
                        transport = "cellular";
                    } else if (caps.hasTransport(NetworkCapabilities.TRANSPORT_ETHERNET)) {
                        transport = "ethernet";
                    } else if (caps.hasTransport(NetworkCapabilities.TRANSPORT_VPN)) {
                        transport = "vpn";
                    } else {
                        transport = "other";
                    }
                }
                put(network, "transport", transport);
            }
        } catch (RuntimeException exc) {
            // Network state needs ACCESS_NETWORK_STATE; without it the field stays empty.
        }
        try {
            hello.put("network", network);
        } catch (JSONException exc) {
            // Values are plain primitives.
        }
    }

    private static void addCameras(JSONObject hello, Context context) {
        JSONObject cameras = new JSONObject();
        try {
            CameraManager manager = (CameraManager) context.getSystemService(
                    Context.CAMERA_SERVICE);
            if (manager != null) {
                String[] ids = manager.getCameraIdList();
                put(cameras, "count", ids == null ? 0 : ids.length);
            }
        } catch (Exception exc) {
            // Camera inventory is unavailable or restricted on this device.
        }
        try {
            hello.put("cameras", cameras);
        } catch (JSONException exc) {
            // Values are plain integers.
        }
    }

    private static void addSensors(JSONObject hello, Context context) {
        JSONObject sensors = new JSONObject();
        try {
            SensorManager manager = (SensorManager) context.getSystemService(
                    Context.SENSOR_SERVICE);
            if (manager != null) {
                List<Sensor> all = manager.getSensorList(Sensor.TYPE_ALL);
                put(sensors, "count", all == null ? 0 : all.size());
            }
        } catch (RuntimeException exc) {
            // Sensor inventory is unavailable on this device.
        }
        try {
            hello.put("sensors", sensors);
        } catch (JSONException exc) {
            // Values are plain integers.
        }
    }

    private static String batteryStatus(int value) {
        switch (value) {
            case BatteryManager.BATTERY_STATUS_CHARGING:
                return "charging";
            case BatteryManager.BATTERY_STATUS_FULL:
                return "full";
            case BatteryManager.BATTERY_STATUS_DISCHARGING:
                return "discharging";
            case BatteryManager.BATTERY_STATUS_NOT_CHARGING:
                return "not_charging";
            default:
                return "unknown";
        }
    }

    private static String plugged(int value) {
        switch (value) {
            case BatteryManager.BATTERY_PLUGGED_AC:
                return "ac";
            case BatteryManager.BATTERY_PLUGGED_USB:
                return "usb";
            case BatteryManager.BATTERY_PLUGGED_WIRELESS:
                return "wireless";
            default:
                return "none";
        }
    }

    private static String batteryHealth(int value) {
        switch (value) {
            case BatteryManager.BATTERY_HEALTH_GOOD:
                return "good";
            case BatteryManager.BATTERY_HEALTH_OVERHEAT:
                return "overheat";
            case BatteryManager.BATTERY_HEALTH_DEAD:
                return "dead";
            case BatteryManager.BATTERY_HEALTH_OVER_VOLTAGE:
                return "over_voltage";
            case BatteryManager.BATTERY_HEALTH_COLD:
                return "cold";
            default:
                return "unknown";
        }
    }

    private static String thermalStatus(int value) {
        switch (value) {
            case PowerManager.THERMAL_STATUS_NONE:
                return "none";
            case PowerManager.THERMAL_STATUS_LIGHT:
                return "light";
            case PowerManager.THERMAL_STATUS_MODERATE:
                return "moderate";
            case PowerManager.THERMAL_STATUS_SEVERE:
                return "severe";
            case PowerManager.THERMAL_STATUS_CRITICAL:
                return "critical";
            case PowerManager.THERMAL_STATUS_EMERGENCY:
                return "emergency";
            case PowerManager.THERMAL_STATUS_SHUTDOWN:
                return "shutdown";
            default:
                return "unknown";
        }
    }

    private static void put(JSONObject target, String key, String value) {
        try {
            target.put(key, value == null ? "" : value);
        } catch (JSONException exc) {
            // Plain string value.
        }
    }

    private static void put(JSONObject target, String key, int value) {
        try {
            target.put(key, value);
        } catch (JSONException exc) {
            // Plain integer value.
        }
    }

    private static void put(JSONObject target, String key, long value) {
        try {
            target.put(key, value);
        } catch (JSONException exc) {
            // Plain integer value.
        }
    }

    private static void put(JSONObject target, String key, double value) {
        try {
            target.put(key, value);
        } catch (JSONException exc) {
            // Plain number value.
        }
    }

    private static void put(JSONObject target, String key, boolean value) {
        try {
            target.put(key, value);
        } catch (JSONException exc) {
            // Plain boolean value.
        }
    }
}
