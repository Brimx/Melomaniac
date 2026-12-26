package com.brimx.jobs;

import android.app.*;
import android.content.Intent;
import android.content.pm.ServiceInfo;
import android.os.*;

/** Keeps user-initiated Python work alive only while the owning loop renews it. */
public final class JobService extends Service {
    private static final String CHANNEL = "melomaniac.transfers";
    private static final int ID = 7821;
    private static final long LEASE_MS = 120000L;
    private static JobService active;
    static boolean expired;
    private final Handler main = new Handler(Looper.getMainLooper());
    private PowerManager.WakeLock lock;
    private final Runnable expiry = this::finishWork;

    // All lifecycle and platform-channel calls run on the main thread.
    static boolean pulse() {
        if (active == null || expired) return false;
        active.main.removeCallbacks(active.expiry);
        active.main.postDelayed(active.expiry, LEASE_MS);
        if (active.lock != null) active.lock.acquire(LEASE_MS);
        return true;
    }

    @Override public int onStartCommand(Intent intent, int flags, int startId) {
        try {
            Notification.Builder builder;
            if (Build.VERSION.SDK_INT >= 26) {
                getSystemService(NotificationManager.class).createNotificationChannel(
                    new NotificationChannel(CHANNEL, "Melomaniac", NotificationManager.IMPORTANCE_LOW));
                builder = new Notification.Builder(this, CHANNEL);
            } else {
                builder = new Notification.Builder(this);
            }
            boolean es = "es".equals(java.util.Locale.getDefault().getLanguage());
            builder.setContentTitle("Melomaniac")
                .setContentText(es ? "Descargas y transferencias en curso" : "Downloads and transfers in progress")
                .setSmallIcon(android.R.drawable.stat_sys_download)
                .setOngoing(true).setOnlyAlertOnce(true);
            Intent launch = getPackageManager().getLaunchIntentForPackage(getPackageName());
            if (launch != null) builder.setContentIntent(PendingIntent.getActivity(
                this, 0, launch, PendingIntent.FLAG_IMMUTABLE | PendingIntent.FLAG_UPDATE_CURRENT));
            if (Build.VERSION.SDK_INT >= 29) {
                startForeground(ID, builder.build(), ServiceInfo.FOREGROUND_SERVICE_TYPE_DATA_SYNC);
            } else {
                startForeground(ID, builder.build());
            }
            if (lock == null) {
                lock = getSystemService(PowerManager.class).newWakeLock(
                    PowerManager.PARTIAL_WAKE_LOCK, "Melomaniac:Transfers");
                lock.setReferenceCounted(false);
            }
            active = this;
            pulse();
        } catch (RuntimeException denied) {
            finishWork();
        }
        return START_NOT_STICKY;
    }

    private void finishWork() {
        expired = true;
        stopForeground(STOP_FOREGROUND_REMOVE);
        stopSelf();
    }

    @Override public void onTaskRemoved(Intent rootIntent) {
        finishWork();
        super.onTaskRemoved(rootIntent);
    }

    @Override public void onTimeout(int startId, int type) { finishWork(); }
    @Override public IBinder onBind(Intent intent) { return null; }

    @Override public void onDestroy() {
        main.removeCallbacks(expiry);
        if (active == this) active = null;
        if (lock != null && lock.isHeld()) lock.release();
        super.onDestroy();
    }
}
