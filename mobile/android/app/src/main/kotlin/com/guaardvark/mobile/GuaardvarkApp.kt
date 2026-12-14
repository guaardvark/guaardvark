package com.guaardvark.mobile

import android.app.Application
import androidx.lifecycle.ProcessLifecycleOwner
import com.guaardvark.mobile.data.MachineStore
import com.guaardvark.mobile.data.QueueWorker
import com.guaardvark.mobile.notify.ForegroundWatcher
import com.guaardvark.mobile.notify.Notifier
import com.guaardvark.mobile.notify.PollWorker
import dagger.hilt.android.HiltAndroidApp
import kotlinx.coroutines.CoroutineScope
import kotlinx.coroutines.Dispatchers
import kotlinx.coroutines.SupervisorJob
import kotlinx.coroutines.flow.distinctUntilChanged
import kotlinx.coroutines.flow.map
import kotlinx.coroutines.launch
import javax.inject.Inject

@HiltAndroidApp
class GuaardvarkApp : Application() {
    @Inject lateinit var store: MachineStore
    @Inject lateinit var voice: com.guaardvark.mobile.voice.VoiceController
    @Inject lateinit var appLock: com.guaardvark.mobile.lock.AppLock
    @Inject lateinit var connections: com.guaardvark.mobile.data.Connections

    private val appScope = CoroutineScope(SupervisorJob() + Dispatchers.Default)

    override fun onCreate() {
        super.onCreate()
        val connectivity = getSystemService(android.net.ConnectivityManager::class.java)
        com.guaardvark.mobile.net.HomeNetwork.vpnUp = {
            @Suppress("DEPRECATION")
            connectivity.allNetworks.any {
                connectivity.getNetworkCapabilities(it)?.hasTransport(android.net.NetworkCapabilities.TRANSPORT_VPN) == true
            }
        }
        // Coming home or leaving: a paired machine's home address is checked again at once.
        connectivity.registerDefaultNetworkCallback(object : android.net.ConnectivityManager.NetworkCallback() {
            override fun onAvailable(network: android.net.Network) = connections.networkChanged()
        })
        Notifier.createChannels(this)
        ProcessLifecycleOwner.get().lifecycle.addObserver(ForegroundWatcher(this))
        ProcessLifecycleOwner.get().lifecycle.addObserver(appLock)
        // Leaving the app closes the mic, unless hands-free was set to keep listening with the screen off.
        ProcessLifecycleOwner.get().lifecycle.addObserver(object : androidx.lifecycle.DefaultLifecycleObserver {
            override fun onStop(owner: androidx.lifecycle.LifecycleOwner) {
                val s = voice.state.value
                if (s.mic != null && !(s.mic == com.guaardvark.mobile.voice.MicKind.HANDSFREE && voice.settings.value.keepListening)) voice.stop()
            }
        })
        // Anything queued while the machine was away is sent once it answers.
        QueueWorker.schedule(this)
        // Widgets name the current machine.
        appScope.launch {
            kotlinx.coroutines.flow.combine(store.machines, store.selectedId) { l, sel -> (l.firstOrNull { it.id == sel } ?: l.firstOrNull())?.name }
                .distinctUntilChanged()
                .collect { com.guaardvark.mobile.launch.ShortcutsWidget.refresh(this@GuaardvarkApp) }
        }
        // The background poll follows the interval chosen in App settings.
        appScope.launch {
            store.settings.map { it.pollMinutes }.distinctUntilChanged().collect {
                // WorkManager is absent only in unit tests (no app startup there).
                runCatching { PollWorker.schedule(this@GuaardvarkApp, it) }
            }
        }
    }
}
