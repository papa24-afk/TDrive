package app.tdrive

import android.app.Notification
import android.app.NotificationChannel
import android.app.NotificationManager
import android.app.Service
import android.content.Context
import android.content.Intent
import android.content.pm.ServiceInfo
import android.os.Build
import android.os.IBinder

class ShareKeepAliveService : Service() {
    override fun onBind(intent: Intent?): IBinder? = null

    override fun onStartCommand(intent: Intent?, flags: Int, startId: Int): Int {
        if (intent?.action == ACTION_STOP) {
            stopForeground(STOP_FOREGROUND_REMOVE)
            stopSelf()
            return START_NOT_STICKY
        }
        val nm = getSystemService(NotificationManager::class.java)
        val channel = NotificationChannel(CHANNEL_ID, "Share link", NotificationManager.IMPORTANCE_LOW)
        nm.createNotificationChannel(channel)
        val notif = Notification.Builder(this, CHANNEL_ID)
            .setContentTitle("TDrive share link active")
            .setContentText("Keeping your download link reachable")
            .setSmallIcon(android.R.drawable.stat_sys_upload)
            .setOngoing(true)
            .build()
        if (Build.VERSION.SDK_INT >= 29) {
            startForeground(NOTIF_ID, notif, ServiceInfo.FOREGROUND_SERVICE_TYPE_DATA_SYNC)
        } else {
            startForeground(NOTIF_ID, notif)
        }
        return START_STICKY
    }

    companion object {
        private const val CHANNEL_ID = "tdrive_share"
        private const val NOTIF_ID = 101
        private const val ACTION_STOP = "app.tdrive.STOP_SHARE"

        fun start(context: Context) {
            val i = Intent(context, ShareKeepAliveService::class.java)
            context.startForegroundService(i)
        }

        fun stop(context: Context) {
            val i = Intent(context, ShareKeepAliveService::class.java).setAction(ACTION_STOP)
            context.startService(i)
        }
    }
}
