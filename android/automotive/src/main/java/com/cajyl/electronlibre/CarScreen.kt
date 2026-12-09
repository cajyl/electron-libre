package com.cajyl.electronlibre

import android.os.Handler
import android.os.Looper
import androidx.car.app.CarContext
import androidx.car.app.Screen
import androidx.car.app.model.Action
import androidx.car.app.model.Pane
import androidx.car.app.model.PaneTemplate
import androidx.car.app.model.Row
import androidx.car.app.model.Template
import androidx.core.content.ContextCompat
import androidx.lifecycle.DefaultLifecycleObserver
import androidx.lifecycle.LifecycleOwner
import java.util.concurrent.Executors

/**
 * La voiture et sa charge : le % lu en direct dans la voiture, l'objectif et l'heure limite de débranchement
 * calculés par le serveur, le mot du jour, le prochain trajet. Se met à jour chaque minute tant qu'il est affiché.
 */
class CarScreen(ctx: CarContext, private val reader: CarReader, first: Glance?) : Screen(ctx), DefaultLifecycleObserver {
    private var g: Glance? = first
    private val io = Executors.newSingleThreadExecutor()
    private val main = ContextCompat.getMainExecutor(ctx)
    private val tick = Handler(Looper.getMainLooper())
    private val every = object : Runnable {
        override fun run() {
            io.execute {
                runCatching { Api.glance() }.onSuccess { fresh -> main.execute { g = fresh; invalidate() } }
            }
            tick.postDelayed(this, 60_000)
        }
    }

    init {
        lifecycle.addObserver(this)
    }

    override fun onStart(owner: LifecycleOwner) {
        reader.onChange = { invalidate() }
        tick.post(every)
    }

    override fun onStop(owner: LifecycleOwner) {
        tick.removeCallbacks(every)
    }

    override fun onGetTemplate(): Template {
        val g = g
        val soc = reader.soc?.toDouble() ?: g?.car?.soc
        val range = reader.rangeKm?.toDouble() ?: g?.car?.rangeKm
        val live = reader.soc != null
        val pane = Pane.Builder()
        pane.addRow(
            Row.Builder()
                .setTitle("${Fmt.num(soc)} %, ${Fmt.num(range)} km")
                .text(
                    (if (live) "Lu dans la voiture" else "Dernier relevé du serveur") +
                        (reader.lastSent?.let { ", $it" } ?: "") +
                        (g?.limitPct?.let { ", limite $it %" } ?: "")
                )
                .build()
        )
        val c = g?.charge
        if (c != null && (g.car.plugged == true || g.car.charging == true)) {
            pane.addRow(
                Row.Builder()
                    .setTitle(c.targetPct?.let { "$it % vers ${Fmt.hm(c.etaTarget)}" } ?: "En charge")
                    .text(listOfNotNull(
                        g.car.powerKw?.let { "${Fmt.num(it, 1)} kW" },
                        c.station,
                        c.etaFull?.let { "100 % vers ${Fmt.hm(it)}" },
                    ).joinToString(", "))
                    .build()
            )
            if (c.unplugBy != null) {
                pane.addRow(
                    Row.Builder()
                        .setTitle("Débrancher avant ${Fmt.hm(c.unplugBy)}")
                        .text(c.unplugReason)
                        .build()
                )
            }
        } else if (g != null) {
            pane.addRow(Row.Builder().setTitle(g.briefTitle).text(g.briefDetail).build())
            g.nextTrip?.let { t ->
                pane.addRow(
                    Row.Builder()
                        .setTitle("${t.title}, ${Fmt.hm(t.depart)}")
                        .text(t.headline)
                        .build()
                )
            }
        }
        if (g == null && !live) pane.setLoading(true)
        return PaneTemplate.Builder(pane.build())
            .setTitle(g?.name ?: carContext.getString(R.string.app_name))
            .setHeaderAction(Action.BACK)
            .build()
    }
}
