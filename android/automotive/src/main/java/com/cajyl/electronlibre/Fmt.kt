package com.cajyl.electronlibre

import java.time.OffsetDateTime
import java.time.ZoneId
import java.time.format.DateTimeFormatter
import java.util.Locale

/** Nombres et heures à la française : virgule décimale, « 16h50 ». */
object Fmt {
    private val fr = Locale.FRANCE
    private val hm = DateTimeFormatter.ofPattern("HH'h'mm", fr)

    fun num(v: Double?, digits: Int = 0): String = if (v == null) "?" else String.format(fr, "%.${digits}f", v)

    fun eur(v: Double?): String = if (v == null) "?" else "${num(v, 2)} €"

    fun km(v: Double?): String = when {
        v == null -> ""
        v < 10 -> "${num(v, 1)} km"
        else -> "${num(v)} km"
    }

    fun hm(iso: String?): String = runCatching {
        OffsetDateTime.parse(iso).atZoneSameInstant(ZoneId.systemDefault()).format(hm)
    }.getOrDefault("?")

    /** « Rapide 150 kW », « 22 kW », « Rapide » : la puissance seulement si la borne l'annonce. */
    fun power(dc: Boolean, kw: Double?): String {
        val p = kw?.takeIf { it > 0 }?.let { "${num(it)} kW" }
        return when {
            dc && p != null -> "Rapide $p"
            dc -> "Rapide"
            else -> p ?: "Lente"
        }
    }

    /** « 1 libre sur 2 », « aucune libre », ou rien si la borne ne publie pas son état. */
    fun free(free: Int?, total: Int?): String? = when {
        free == null || total == null || total == 0 -> null
        free == 0 -> "aucune libre sur $total"
        free == 1 -> "1 libre sur $total"
        else -> "$free libres sur $total"
    }
}

/** Ajoute une ligne de texte seulement si elle dit quelque chose (l'hôte refuse les lignes vides). */
internal fun androidx.car.app.model.Row.Builder.text(s: String?): androidx.car.app.model.Row.Builder =
    if (s.isNullOrBlank()) this else addText(s)
