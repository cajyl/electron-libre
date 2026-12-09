package com.cajyl.electronlibre

import android.Manifest
import android.content.Intent
import android.content.pm.ApplicationInfo
import androidx.car.app.CarAppService
import androidx.car.app.Screen
import androidx.car.app.Session
import androidx.car.app.validation.HostValidator
import androidx.lifecycle.DefaultLifecycleObserver
import androidx.lifecycle.LifecycleOwner

/** L'entrée de l'appli pour l'hôte de gabarits de la voiture. */
class ElectronCarAppService : CarAppService() {
    override fun createHostValidator(): HostValidator =
        if (applicationInfo.flags and ApplicationInfo.FLAG_DEBUGGABLE != 0) {
            HostValidator.ALLOW_ALL_HOSTS_VALIDATOR  // en développement : l'émulateur
        } else {
            HostValidator.Builder(applicationContext)
                .addAllowedHosts(androidx.car.app.R.array.hosts_allowlist_sample)
                .build()
        }

    override fun onCreateSession(): Session = ElectronSession()
}

class ElectronSession : Session() {
    private lateinit var reader: CarReader

    override fun onCreateScreen(intent: Intent): Screen {
        reader = CarReader(carContext)
        lifecycle.addObserver(object : DefaultLifecycleObserver {
            override fun onDestroy(owner: LifecycleOwner) = reader.stop()
        })
        // la batterie et la position : demandées une fois, l'appli marche sans (le serveur sait le reste)
        val wanted = listOf(
            Manifest.permission.ACCESS_FINE_LOCATION,
            "android.car.permission.CAR_ENERGY",
            "android.car.permission.CAR_ENERGY_PORTS",
            "android.car.permission.CAR_INFO",
        )
        val home = HomeScreen(carContext, reader)
        carContext.requestPermissions(wanted) { _, _ ->
            reader.start()
            home.reload()
        }
        return home
    }
}
