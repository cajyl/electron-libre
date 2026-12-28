package com.cajyl.electronlibre

import androidx.car.app.CarContext
import androidx.car.app.Screen
import androidx.car.app.constraints.ConstraintManager
import androidx.car.app.model.Action
import androidx.car.app.model.ActionStrip
import androidx.car.app.model.CarColor
import androidx.car.app.model.CarLocation
import androidx.car.app.model.Distance
import androidx.car.app.model.DistanceSpan
import androidx.car.app.model.ItemList
import androidx.car.app.model.MessageTemplate
import androidx.car.app.model.Metadata
import androidx.car.app.model.Place
import androidx.car.app.model.PlaceListMapTemplate
import androidx.car.app.model.PlaceMarker
import androidx.car.app.model.Row
import androidx.car.app.model.Template
import androidx.car.app.versioning.CarAppApiLevels
import android.text.SpannableString
import android.text.Spanned
import androidx.core.content.ContextCompat
import androidx.lifecycle.DefaultLifecycleObserver
import androidx.lifecycle.LifecycleOwner
import java.util.concurrent.Executors

/**
 * L'accueil dans la voiture : la batterie en tête, puis les bornes favorites et celles autour, sur la carte.
 * Un appui sur une borne ouvre sa fiche (prix pour la voiture, fiabilité, « Y aller »).
 */
class HomeScreen(ctx: CarContext, private val reader: CarReader) : Screen(ctx), DefaultLifecycleObserver {
    private var glance: Glance? = null
    private var stations: List<Station> = emptyList()
    private var error: String? = null
    private var loading = true
    private val io = Executors.newSingleThreadExecutor()
    private val main = ContextCompat.getMainExecutor(ctx)

    init {
        lifecycle.addObserver(this)
    }

    override fun onStart(owner: LifecycleOwner) {
        reader.onChange = { invalidate() }  // repris en revenant d'une autre fiche
        reload()
    }

    override fun onDestroy(owner: LifecycleOwner) {
        io.shutdown()
    }

    fun reload() {
        val here = reader.location
        io.execute {
            val g = runCatching { Api.glance() }
            val s = runCatching { Api.near(here?.latitude, here?.longitude) }
            main.execute {
                g.onSuccess { glance = it }
                s.onSuccess { list -> stations = list.sortedWith(compareBy({ it.favoriteRank ?: 99 }, { it.distanceKm ?: 999.0 })) }
                error = (g.exceptionOrNull() ?: s.exceptionOrNull())?.message
                loading = false
                invalidate()
            }
        }
    }

    override fun onGetTemplate(): Template {
        val g = glance
        if (!loading && g == null && stations.isEmpty()) {
            return MessageTemplate.Builder(error ?: "Pas de données")
                .setTitle(carContext.getString(R.string.app_name))
                .setHeaderAction(Action.APP_ICON)
                .addAction(Action.Builder().setTitle("Réessayer").setOnClickListener { loading = true; invalidate(); reload() }.build())
                .build()
        }
        val b = PlaceListMapTemplate.Builder()
            .setTitle(carContext.getString(R.string.app_name))
            .setHeaderAction(Action.APP_ICON)
        if (loading) return b.setLoading(true).build()

        val items = ItemList.Builder().setNoItemsMessage("Aucune borne autour")
        // la batterie : lue dans la voiture si possible (en direct), sinon la dernière connue du serveur
        val soc = reader.soc?.toDouble() ?: g?.car?.soc
        val range = reader.rangeKm?.toDouble() ?: g?.car?.rangeKm
        // titre fixe : une ligne dont le titre change compte comme un écran de plus, et l'hôte ferme l'appli au cinquième
        val carRow = Row.Builder()
            .setTitle("Batterie")
            .text("${Fmt.num(soc)} %, ${Fmt.num(range)} km" + if (g?.car?.charging == true && reader.plugged != false) ", en charge" else "")
            .text(g?.briefTitle ?: error)
            .setBrowsable(true)
            .setOnClickListener { screenManager.push(CarScreen(carContext, reader, g)) }
        items.addItem(carRow.build())

        val room = limit() - 1
        stations.take(room).forEachIndexed { k, st ->
            val mark = st.favoriteRank?.let { "★$it" } ?: "${k + 1}"
            val line1 = listOfNotNull(
                Fmt.power(st.dc, st.maxKw),
                st.stateText(),
            ).joinToString(", ")
            val rest = listOfNotNull(st.eurKwh?.let { if (it == 0.0) "gratuite" else "${Fmt.eur(it)}/kWh" }, st.reliabilityLabel).joinToString(", ")
            val line2 = SpannableString(if (rest.isEmpty()) " " else " , $rest").apply {
                setSpan(DistanceSpan.create(Distance.create(st.distanceKm ?: 0.0, Distance.UNIT_KILOMETERS)), 0, 1,
                    Spanned.SPAN_INCLUSIVE_INCLUSIVE)
            }
            items.addItem(
                Row.Builder()
                    .setTitle(st.name)
                    .text(line1)
                    .addText(line2)
                    .setMetadata(
                        Metadata.Builder().setPlace(
                            Place.Builder(CarLocation.create(st.lat, st.lon))
                                .setMarker(
                                    PlaceMarker.Builder()
                                        .setLabel(mark.take(3))
                                        // libre : allumé ; prise ou sans état publié : la couleur neutre de l'hôte
                                        .setColor(if ((st.free ?: 0) > 0) CarColor.BLUE else CarColor.DEFAULT)
                                        .build()
                                ).build()
                        ).build()
                    )
                    .setOnClickListener { screenManager.push(StationScreen(carContext, st)) }
                    .build()
            )
        }
        b.setItemList(items.build())
        b.setActionStrip(
            ActionStrip.Builder()
                .addAction(Action.Builder().setTitle("Actualiser").setOnClickListener { loading = true; invalidate(); reload() }.build())
                .build()
        )
        if (reader.location != null) b.setCurrentLocationEnabled(true)
        return b.build()
    }

    /** Combien de lignes l'hôte accepte dans une liste de lieux (souvent 6). */
    private fun limit(): Int =
        if (carContext.carAppApiLevel >= CarAppApiLevels.LEVEL_2) {
            carContext.getCarService(ConstraintManager::class.java)
                .getContentLimit(ConstraintManager.CONTENT_LIMIT_TYPE_PLACE_LIST)
        } else {
            6
        }
}
