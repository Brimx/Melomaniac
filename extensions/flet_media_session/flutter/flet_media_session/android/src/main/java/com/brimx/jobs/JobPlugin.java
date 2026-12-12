package com.brimx.jobs;

import android.content.Context;
import android.content.Intent;
import android.os.Build;
import io.flutter.embedding.engine.plugins.FlutterPlugin;
import io.flutter.plugin.common.MethodChannel;

public final class JobPlugin implements FlutterPlugin {
    private MethodChannel channel;

    @Override public void onAttachedToEngine(FlutterPluginBinding binding) {
        Context app = binding.getApplicationContext();
        channel = new MethodChannel(binding.getBinaryMessenger(), "melomaniac/jobs");
        channel.setMethodCallHandler((call, result) -> {
            Intent intent = new Intent(app, JobService.class);
            try {
                switch (call.method) {
                    case "start":
                        JobService.expired = false;
                        if (Build.VERSION.SDK_INT >= 26) app.startForegroundService(intent);
                        else app.startService(intent);
                        result.success(true);
                        break;
                    case "pulse":
                        result.success(JobService.pulse());
                        break;
                    case "stop":
                        app.stopService(intent);
                        result.success(true);
                        break;
                    default: result.notImplemented();
                }
            } catch (RuntimeException denied) {
                result.success(false);
            }
        });
    }

    @Override public void onDetachedFromEngine(FlutterPluginBinding binding) {
        channel.setMethodCallHandler(null);
        Context app = binding.getApplicationContext();
        app.stopService(new Intent(app, JobService.class));
    }
}
