package com.cajyl.electronlibre

import org.json.JSONArray
import org.json.JSONObject
import java.io.IOException
import java.net.HttpURLConnection
import java.net.URL

// Les formes de l'API v1 du serveur (docs/API.md), réduites à ce que l'écran de la voiture montre.

data class CarState(
    val soc: Double?, val rangeKm: Double?, val plugged: Boolean?, val charging: Boolean?, val powerKw: Double?,
    val place: String?, val ageMin: Double?,
)

data class ChargeInfo(
    val station: String?, val dc: Boolean?, val targetPct: Int?, val etaTarget: String?, val etaFull: String?,
    val unplugBy: String?, val unplugReason: String?, val status: String?, val speedLabel: String?,
)

data class Trip(val title: String, val depart: String?, val headline: String?, val verdict: String?)

data class Glance(
    val name: String, val car: CarState, val limitPct: Int?, val charge: ChargeInfo?, val briefTitle: String,
    val briefDetail: String?, val briefTone: String, val nextTrip: Trip?,
)

data class Station(
    val id: String, val name: String, val address: String?, val lat: Double, val lon: Double, val distanceKm: Double?,
    val dc: Boolean, val maxKw: Double?, val free: Int?, val total: Int?, val eurKwh: Double?, val eur: Double?,
    val minutes: Int?, val reliability: Int?, val reliabilityLabel: String?, val reasons: List<String>,
    val favoriteRank: Int?, val open: Boolean?, val hours: String?, val states: List<String> = emptyList(),
) {
    /** Ce qu'on sait des prises, en mots : une borne dont on ne sait rien le dit. */
    fun stateText(): String = when {
        states.isNotEmpty() && states.all { it == "hs" } -> "hors service"
        states.any { it == "douteux" } -> "état à vérifier"
        else -> Fmt.free(free, total) ?: "état inconnu"
    }
}

/** Le client de l'API v1. Appels bloquants : à faire hors du fil principal. */
object Api {
    private val base get() = BuildConfig.SERVER_URL.trimEnd('/')

    private fun call(path: String, method: String = "GET", body: JSONObject? = null): String {
        val c = URL(base + path).openConnection() as HttpURLConnection
        try {
            c.requestMethod = method
            c.connectTimeout = 10_000
            c.readTimeout = 15_000
            if (BuildConfig.API_KEY.isNotEmpty()) c.setRequestProperty("Authorization", "Bearer ${BuildConfig.API_KEY}")
            if (body != null) {
                c.doOutput = true
                c.setRequestProperty("Content-Type", "application/json")
                c.outputStream.use { it.write(body.toString().toByteArray()) }
            }
            val code = c.responseCode
            val text = (if (code in 200..299) c.inputStream else c.errorStream)?.bufferedReader()?.use { it.readText() } ?: ""
            if (code == 401) throw IOException("Clé refusée par le serveur")
            if (code !in 200..299) {
                val detail = runCatching { JSONObject(text).optString("detail") }.getOrNull()
                throw IOException(if (detail.isNullOrBlank()) "Le serveur a répondu $code" else detail)
            }
            return text
        } catch (e: IOException) {
            throw if (e.message.isNullOrBlank()) IOException("Serveur injoignable") else e
        } finally {
            c.disconnect()
        }
    }

    fun glance(): Glance {
        val j = JSONObject(call("/api/v1/glance"))
        val car = j.getJSONObject("car")
        val brief = j.getJSONObject("brief")
        val ch = j.optJSONObject("charge")
        val trip = j.optJSONObject("next_trip")
        Fmt.vat = j.optJSONObject("prices")?.takeIf { it.optBoolean("ht") }?.optDouble("vat_rate", 20.0) ?: 0.0
        return Glance(
            name = j.optString("name", "Ta voiture"),
            car = CarState(car.d("soc"), car.d("range_km"), car.b("plugged"), car.b("charging"), car.d("power_kw"),
                car.s("place"), car.d("age_min")),
            limitPct = j.i("limit_pct"),
            charge = ch?.let {
                ChargeInfo(it.s("station"), it.b("dc"), it.i("target_pct"), it.s("eta_target"), it.s("eta_full"),
                    it.s("unplug_by"), it.s("unplug_reason"), it.s("status"), it.s("speed_label"))
            },
            briefTitle = brief.optString("title"), briefDetail = brief.s("detail"), briefTone = brief.optString("tone", "ok"),
            nextTrip = trip?.let { Trip(it.optString("title"), it.s("depart"), it.s("headline"), it.s("verdict")) },
        )
    }

    /** Les bornes autour d'un point ; sans point, autour de la dernière position connue de la voiture. */
    fun near(lat: Double?, lon: Double?, limit: Int = 12): List<Station> {
        val q = StringBuilder("/api/v1/chargers/near?limit=$limit")
        if (lat != null && lon != null) q.append("&lat=").append(lat).append("&lon=").append(lon)
        val a = JSONArray(call(q.toString()))
        return (0 until a.length()).map { k ->
            val x = a.getJSONObject(k)
            val reasons = x.optJSONArray("reasons")
            Station(
                id = x.getString("id_station"), name = x.optString("name"), address = x.s("address"),
                lat = x.getDouble("lat"), lon = x.getDouble("lon"), distanceKm = x.d("distance_km"),
                dc = x.optBoolean("dc"), maxKw = x.d("max_kw"), free = x.i("free"), total = x.i("total"),
                eurKwh = x.d("eur_kwh"), eur = x.d("eur"), minutes = x.i("minutes"), reliability = x.i("reliability"),
                reliabilityLabel = x.s("reliability_label"),
                reasons = (0 until (reasons?.length() ?: 0)).map { reasons!!.getString(it) },
                favoriteRank = x.i("favorite_rank"), open = x.b("open"), hours = x.s("hours"),
                states = x.optJSONArray("plugs")?.let { p -> (0 until p.length()).mapNotNull { p.getJSONObject(it).s("state") } } ?: emptyList(),
            )
        }
    }

    /** Un relevé lu dans la voiture, sans l'heure de retard du cloud Renault. */
    fun sendReading(r: JSONObject): Boolean =
        JSONObject(call("/api/v1/vehicle/readings", "POST", r)).optBoolean("stored")
}

// ---- lecture tolérante du JSON : absent ou null donne null
private fun JSONObject.d(k: String): Double? = if (isNull(k)) null else optDouble(k).takeIf { !it.isNaN() }
private fun JSONObject.i(k: String): Int? = if (isNull(k)) null else optInt(k)
private fun JSONObject.b(k: String): Boolean? = if (isNull(k)) null else optBoolean(k)
private fun JSONObject.s(k: String): String? = if (isNull(k)) null else optString(k).takeIf { it.isNotEmpty() }
