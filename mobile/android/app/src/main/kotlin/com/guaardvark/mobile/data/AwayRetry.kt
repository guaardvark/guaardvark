package com.guaardvark.mobile.data

import android.content.Context
import android.net.ConnectivityManager
import android.net.Network
import dagger.hilt.android.qualifiers.ApplicationContext
import kotlinx.coroutines.CoroutineScope
import kotlinx.coroutines.channels.awaitClose
import kotlinx.coroutines.delay
import kotlinx.coroutines.flow.Flow
import kotlinx.coroutines.flow.callbackFlow
import kotlinx.coroutines.flow.channelFlow
import kotlinx.coroutines.flow.collectLatest
import kotlinx.coroutines.launch
import javax.inject.Inject
import javax.inject.Singleton

/**
 * Brings a screen showing its saved copy back to live data when the machine
 * returns: it retries when the phone joins a network and every [EVERY_MS] while
 * the screen is still away. Nothing is shown while it tries.
 */
@Singleton
class AwayRetry @Inject constructor(@ApplicationContext private val context: Context) {

    /** Emits each time the phone gets a network. */
    private fun networkChanges(): Flow<Unit> = callbackFlow {
        val cm = context.getSystemService(ConnectivityManager::class.java)
        if (cm == null) {
            awaitClose { }
            return@callbackFlow
        }
        val cb = object : ConnectivityManager.NetworkCallback() {
            override fun onAvailable(network: Network) {
                trySend(Unit)
            }
        }
        runCatching { cm.registerDefaultNetworkCallback(cb) }
        awaitClose { runCatching { cm.unregisterNetworkCallback(cb) } }
    }

    private fun ticks(): Flow<Unit> = channelFlow {
        launch { networkChanges().collect { send(Unit) } }
        while (true) {
            delay(EVERY_MS)
            send(Unit)
        }
    }

    fun retryWhileAway(scope: CoroutineScope, isAway: () -> Boolean, retry: suspend () -> Unit) {
        scope.launch {
            ticks().collectLatest { if (isAway()) retry() }
        }
    }

    companion object {
        const val EVERY_MS = 30_000L
    }
}
