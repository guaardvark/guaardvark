package com.guaardvark.mobile.pair

import android.os.Bundle
import android.util.Log
import androidx.activity.ComponentActivity
import androidx.lifecycle.lifecycleScope
import com.guaardvark.mobile.data.PairedMachines
import com.guaardvark.mobile.net.PairingInvite
import dagger.hilt.EntryPoint
import dagger.hilt.InstallIn
import dagger.hilt.android.EntryPointAccessors
import dagger.hilt.components.SingletonComponent
import kotlinx.coroutines.flow.first
import kotlinx.coroutines.launch
import okhttp3.MediaType.Companion.toMediaType
import okhttp3.RequestBody.Companion.toRequestBody

/**
 * Debug builds only. Pairs from the text of a QR code handed over adb, for a test phone
 * that sits on a cable and cannot be pointed at the machine's screen:
 *
 *     adb shell am start -n com.guaardvark.mobile/.pair.PairProbeActivity --es text 'guaardvark://pair?…'
 *
 * It runs the same parsing and pairing as the scan screen and logs the outcome under the
 * tag PairProbe. With `--ez screen true` the text goes to the open scan screen instead, as
 * if its camera had read it. With `--es call "POST /api/…" --es body '{…}'` it makes that one
 * request to the selected machine as the app would, with the phone's own token, and logs the
 * status and the start of the answer. Release builds do not contain this activity.
 */
class PairProbeActivity : ComponentActivity() {
    @EntryPoint
    @InstallIn(SingletonComponent::class)
    interface Deps {
        fun pairedMachines(): PairedMachines
        fun machineStore(): com.guaardvark.mobile.data.MachineStore
        fun connections(): com.guaardvark.mobile.data.Connections
    }

    override fun onCreate(savedInstanceState: Bundle?) {
        super.onCreate(savedInstanceState)
        val text = intent.getStringExtra("text").orEmpty()
        if (intent.getBooleanExtra("screen", false)) {
            Log.i(TAG, "handed to the scan screen: ${ScanFeed.texts.tryEmit(text)}")
            finish()
            return
        }
        val deps = EntryPointAccessors.fromApplication(applicationContext, Deps::class.java)
        val paired = deps.pairedMachines()
        val call = intent.getStringExtra("call")
        if (call != null) {
            lifecycleScope.launch {
                val line = runCatching { request(deps, call, intent.getStringExtra("body")) }.getOrElse { "failed ${it.javaClass.simpleName}: ${it.message}" }
                Log.i(TAG, "call $call -> $line")
                finish()
            }
            return
        }
        lifecycleScope.launch {
            val outcome = runCatching {
                val invite = PairingInvite.parse(text).getOrThrow()
                paired.pair(invite, deviceName(this@PairProbeActivity))
            }
            outcome.onSuccess { Log.i(TAG, "paired id=${it.id} name=${it.name} addresses=${it.addresses.map { a -> a.apiBase }}") }
                .onFailure { Log.i(TAG, "failed ${it.javaClass.simpleName}: ${it.message}") }
            finish()
        }
    }

    private suspend fun request(deps: Deps, call: String, body: String?): String = kotlinx.coroutines.withContext(kotlinx.coroutines.Dispatchers.IO) {
        val machines = deps.machineStore().machines.first()
        val selected = deps.machineStore().selectedId.first()
        val machine = machines.firstOrNull { it.id == selected } ?: machines.first()
        val client = deps.connections().client(machine)
        val (method, path) = call.split(" ", limit = 2)
        val url = client.address.apiBase.resolve(path.removePrefix("/")) ?: error("bad path")
        val payload = body?.toRequestBody("application/json".toMediaType())
        client.http.newCall(okhttp3.Request.Builder().url(url).method(method, payload).build()).execute().use { r ->
            "${r.code} ${r.body.string().replace(Regex("\\s+"), " ").take(300)}"
        }
    }

    private companion object {
        const val TAG = "PairProbe"
    }
}
