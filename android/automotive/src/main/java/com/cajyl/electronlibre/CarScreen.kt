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

    override fun onDestroy(owner: LifecycleOwner) {
        io.shutdown()
    }

    override fun onGetTemplate(): Template {
        val g = g
        val soc = reader.soc?.toDouble() ?: g?.car?.soc
        val range = reader.rangeKm?.toDouble() ?: g?.car?.rangeKm
        val live = reader.soc != null
        val pane = Pane.Builder()
        if (g == null && !live) {   // rien à montrer encore : un panneau en chargement ne porte aucune ligne, sinon l'appli s'arrête
            return PaneTemplate.Builder(pane.setLoading(true).build())
                .setTitle(carContext.getString(R.string.app_name))
                .setHeaderAction(Action.BACK)
                .build()
        }
        // titres fixes, valeurs dans le texte : un titre qui change compte comme un écran de plus, et l'hôte ferme l'appli au cinquième
        pane.addRow(
            Row.Builder()
                .setTitle("Batterie")
                .text("${Fmt.num(soc)} %, ${Fmt.num(range)} km")
                .text(
                    (if (live) "Lu dans la voiture" else "Dernier relevé du serveur") +
                        (reader.lastSent?.let { ", $it" } ?: "") +
                        (g?.limitPct?.let { ", limite $it %" } ?: "")
                )
                .build()
        )
        val c = g?.charge
        if (c != null && reader.plugged != false && (g.car.plugged == true || g.car.charging == true)) {
            pane.addRow(
                Row.Builder()
                    .setTitle(if (c.status == null || c.status == "charging") "En charge" else "Branchée")
                    .text(
                        if (c.status != null && c.status != "charging") c.speedLabel   // « aucun courant ne passe »
                        else c.targetPct?.let { if (c.etaTarget != null) "$it % vers ${Fmt.hm(c.etaTarget)}" else "objectif $it %" }
                    )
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
                        .setTitle("À débrancher")
                        .text("avant ${Fmt.hm(c.unplugBy)}")
                        .text(c.unplugReason)
                        .build()
                )
            }
        } else if (g != null) {
            pane.addRow(Row.Builder().setTitle("Aujourd'hui").text(g.briefTitle).text(g.briefDetail).build())
            g.nextTrip?.let { t ->
                pane.addRow(
                    Row.Builder()
                        .setTitle("Prochain trajet")
                        .text("${t.title}, ${Fmt.hm(t.depart)}")
                        .text(t.headline)
                        .build()
                )
            }
        }
        // quatre lignes au plus sur cet écran : la batterie, deux de charge ou de trajet, et celle-ci
        pane.addRow(Row.Builder().setTitle("Sources et licences")
            .text("Bornes et tarifs : data.gouv.fr, Licence Ouverte 2.0").text("Le reste : page Plus de l'appli web ou de l'iPhone").build())
        return PaneTemplate.Builder(pane.build())
            .setTitle(g?.name ?: carContext.getString(R.string.app_name))
            .setHeaderAction(Action.BACK)
            .build()
    }
}
