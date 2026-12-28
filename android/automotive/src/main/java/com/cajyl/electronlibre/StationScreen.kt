package com.cajyl.electronlibre

import android.content.Intent
import android.net.Uri
import androidx.car.app.CarContext
import androidx.car.app.CarToast
import androidx.car.app.Screen
import androidx.car.app.model.Action
import androidx.car.app.model.CarColor
import androidx.car.app.model.Pane
import androidx.car.app.model.PaneTemplate
import androidx.car.app.model.Row
import androidx.car.app.model.Template

/** La fiche d'une borne : libre ou pas, ce qu'elle coûte pour ta voiture, si on peut lui faire confiance, y aller. */
class StationScreen(ctx: CarContext, private val st: Station) : Screen(ctx) {

    override fun onGetTemplate(): Template {
        val pane = Pane.Builder()
        pane.addRow(
            Row.Builder()
                .setTitle(st.stateText().replaceFirstChar { it.uppercase() })
                .text(listOfNotNull(
                    Fmt.power(st.dc, st.maxKw),
                    Fmt.km(st.distanceKm).ifEmpty { null },
                ).joinToString(", "))
                .build()
        )
        pane.addRow(
            Row.Builder()
                .setTitle(st.eurKwh?.let { if (it == 0.0) "Gratuite" else "${Fmt.eur(it)} le kWh pour ta voiture" } ?: "Prix inconnu")
                .text(if (st.eur != null && st.eur > 0 && st.minutes != null) "Jusqu'à 80 % : ${Fmt.eur(st.eur)} en ${st.minutes} min" else null)
                .build()
        )
        pane.addRow(
            Row.Builder()
                .setTitle("Fiabilité ${st.reliability ?: "?"} sur 100" + (st.reliabilityLabel?.let { ", $it" } ?: ""))
                .text(st.reasons.joinToString(" ; ").ifEmpty { "pas de retour récent" })
                .build()
        )
        pane.addRow(
            Row.Builder()
                .setTitle(st.address ?: st.name)
                .text(listOfNotNull(
                    when (st.open) { true -> "Ouverte"; false -> "Fermée en ce moment"; null -> null },
                    st.hours,
                ).joinToString(", "))
                .build()
        )
        pane.addAction(
            Action.Builder()
                .setTitle("Y aller")
                .setBackgroundColor(CarColor.BLUE)
                .setOnClickListener { navigate() }
                .build()
        )
        return PaneTemplate.Builder(pane.build())
            .setTitle(st.name)
            .setHeaderAction(Action.BACK)
            .build()
    }

    /** Confie l'itinéraire à l'appli de navigation de la voiture. */
    private fun navigate() {
        val uri = Uri.parse("geo:0,0?q=${st.lat},${st.lon}(${Uri.encode(st.name)})")
        try {
            carContext.startCarApp(Intent(CarContext.ACTION_NAVIGATE, uri))
        } catch (e: Exception) {
            CarToast.makeText(carContext, "Pas d'appli de navigation dans la voiture", CarToast.LENGTH_LONG).show()
        }
    }
}
