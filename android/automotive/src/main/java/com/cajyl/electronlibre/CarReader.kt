package com.cajyl.electronlibre

import android.Manifest
import android.annotation.SuppressLint
import android.content.pm.PackageManager
import android.location.Location
import android.location.LocationListener
import android.location.LocationManager
import android.os.Handler
import android.os.Looper
import android.util.Log
import androidx.car.app.CarContext
import androidx.car.app.hardware.CarHardwareManager
import androidx.car.app.hardware.common.CarValue
import androidx.car.app.hardware.common.OnCarDataAvailableListener
import androidx.car.app.hardware.info.EnergyLevel
import androidx.car.app.hardware.info.EvStatus
import androidx.core.content.ContextCompat
import org.json.JSONObject
import java.time.Instant
import java.time.OffsetDateTime
import java.util.concurrent.LinkedBlockingQueue
import java.util.concurrent.ThreadPoolExecutor
import java.util.concurrent.TimeUnit

/**
 * Ce que la voiture dit d'elle-même, en direct : % de la batterie, autonomie, prise branchée, position.
 * Chaque changement d'au moins 1 point (ou toutes les 5 minutes) part au serveur comme relevé « voiture ».
 */
class CarReader(private val ctx: CarContext) {
    var soc: Float? = null; private set
    var rangeKm: Float? = null; private set
    var plugged: Boolean? = null; private set
    var location: Location? = null; private set
    var lastSent: String? = null; private set
    var onChange: (() -> Unit)? = null

    private val main = ContextCompat.getMainExecutor(ctx)
    // un seul fil, qui s'arrête de lui-même quand il n'a plus rien à envoyer
    private val io = ThreadPoolExecutor(1, 1, 30, TimeUnit.SECONDS, LinkedBlockingQueue()).apply { allowCoreThreadTimeOut(true) }
    private var sentSoc: Float? = null
    private var sentAt = 0L
    private var sending = false
    private var started = false
    private val tick = Handler(Looper.getMainLooper())
    private val every = object : Runnable {   // la voiture ne parle que si quelque chose change : on repasse nous-mêmes
        override fun run() {
            changed()
            tick.postDelayed(this, EVERY_MS)
        }
    }

    private val info get() = ctx.getCarService(CarHardwareManager::class.java).carInfo

    private val energy = OnCarDataAvailableListener<EnergyLevel> { e ->
        e.batteryPercent.ok()?.let { soc = it }
        e.rangeRemainingMeters.ok()?.let { rangeKm = it / 1000f }
        changed()
    }

    private val ev = OnCarDataAvailableListener<EvStatus> { s ->
        s.evChargePortConnected.ok()?.let { plugged = it }
        changed()
    }

    private val where = LocationListener { l ->
        location = l
        onChange?.invoke()
    }

    fun start() {
        if (started) return
        started = true
        try {
            info.addEnergyLevelListener(main, energy)
        } catch (t: Throwable) {
            Log.w(TAG, "niveau d'énergie illisible : $t")
        }
        try {
            info.addEvStatusListener(main, ev)  // trappe et prise : pas sur toutes les voitures
        } catch (t: Throwable) {
            Log.w(TAG, "état de la prise illisible : $t")
        }
        startLocation()
        tick.postDelayed(every, EVERY_MS)
    }

    fun stop() {
        if (!started) return
        started = false
        tick.removeCallbacks(every)
        runCatching { info.removeEnergyLevelListener(energy) }
        runCatching { info.removeEvStatusListener(ev) }
        runCatching { ctx.getSystemService(LocationManager::class.java).removeUpdates(where) }
    }

    @SuppressLint("MissingPermission")
    private fun startLocation() {
        val granted = ContextCompat.checkSelfPermission(ctx, Manifest.permission.ACCESS_FINE_LOCATION) ==
            PackageManager.PERMISSION_GRANTED
        if (!granted) return
        val lm = ctx.getSystemService(LocationManager::class.java) ?: return
        val provider = listOf(LocationManager.FUSED_PROVIDER, LocationManager.GPS_PROVIDER, LocationManager.NETWORK_PROVIDER)
            .firstOrNull { runCatching { lm.isProviderEnabled(it) }.getOrDefault(false) } ?: return
        location = runCatching { lm.getLastKnownLocation(provider) }.getOrNull()
        runCatching { lm.requestLocationUpdates(provider, 60_000L, 200f, where, Looper.getMainLooper()) }
    }

    private fun changed() {
        onChange?.invoke()
        val s = soc ?: return
        val now = System.currentTimeMillis()
        val last = sentSoc
        if (last != null && kotlin.math.abs(s - last) < 1f && now - sentAt < EVERY_MS) return
        if (sending) return
        sending = true
        val r = JSONObject()
            .put("ts", OffsetDateTime.now().toString())
            .put("soc", s.toDouble())
            .put("source", "voiture")
        rangeKm?.let { r.put("range_km", it.toDouble()) }
        plugged?.let { r.put("plugged", it) }
        // l'heure de la position : au démarrage dans un parking couvert, c'est celle de la veille, et le serveur l'écarte
        location?.let {
            r.put("lat", it.latitude).put("lon", it.longitude).put("gps_ts", Instant.ofEpochMilli(it.time).toString())
        }
        io.execute {
            val ok = runCatching { Api.sendReading(r) }
            main.execute {
                sending = false
                if (ok.isSuccess) {   // un envoi raté repart au prochain passage
                    sentSoc = s
                    sentAt = now
                }
                lastSent = ok.fold({ "envoyé à ${Fmt.hm(OffsetDateTime.now().toString())}" }, { "non envoyé : ${it.message}" })
                onChange?.invoke()
            }
        }
    }

    private fun <T> CarValue<T>.ok(): T? = if (status == CarValue.STATUS_SUCCESS) value else null

    companion object {
        private const val TAG = "ElectronLibre"
        private const val EVERY_MS = 5 * 60_000L
    }
}
