package com.guaardvark.mobile.ui.shell

import androidx.lifecycle.ViewModel
import androidx.lifecycle.viewModelScope
import com.guaardvark.mobile.data.Connections
import com.guaardvark.mobile.data.MachineStore
import com.guaardvark.mobile.jobs.JobKinds
import com.guaardvark.mobile.jobs.hideGpuClaimStandIns
import com.guaardvark.mobile.jobs.parseJobEvent
import com.guaardvark.mobile.net.JobDto
import com.guaardvark.mobile.net.GxError
import dagger.hilt.android.lifecycle.HiltViewModel
import kotlinx.coroutines.delay
import kotlinx.coroutines.flow.MutableStateFlow
import kotlinx.coroutines.flow.SharingStarted
import kotlinx.coroutines.flow.StateFlow
import kotlinx.coroutines.flow.channelFlow
import kotlinx.coroutines.flow.collectLatest
import kotlinx.coroutines.flow.combine
import kotlinx.coroutines.flow.distinctUntilChanged
import kotlinx.coroutines.flow.flatMapLatest
import kotlinx.coroutines.flow.flowOf
import kotlinx.coroutines.flow.stateIn
import kotlinx.coroutines.launch
import org.json.JSONObject
import javax.inject.Inject

/** What the bars show about the selected machine without opening a screen. */
data class ShellStatus(
    /** Whether the machine answered the last time it was asked; null until the first answer. */
    val reachable: Boolean? = null,
    /** Jobs running or waiting to run: the number on the Activity bell. */
    val runningJobs: Int = 0,
)

/**
 * Keeps the bars honest while the app is on screen: asks the selected machine for its
 * jobs, follows job events between asks, and stops when nothing is collecting (the
 * app is in the background).
 */
@HiltViewModel
class ShellViewModel @Inject constructor(store: MachineStore, private val connections: Connections) : ViewModel() {
    @OptIn(kotlinx.coroutines.ExperimentalCoroutinesApi::class)
    val status: StateFlow<ShellStatus> =
        combine(store.machines, store.selectedId) { l, s -> l.firstOrNull { it.id == s } ?: l.firstOrNull() }
            .distinctUntilChanged { a, b -> a?.id == b?.id && a?.addresses == b?.addresses }
            .flatMapLatest { machine ->
                if (machine == null) return@flatMapLatest flowOf(ShellStatus())
                channelFlow {
                    val open = MutableStateFlow<Map<String, JobDto>>(emptyMap())
                    val reachable = MutableStateFlow<Boolean?>(null)
                    launch { combine(reachable, open) { r, o -> ShellStatus(r, hideGpuClaimStandIns(o.values.toList()).size) }.collectLatest { send(it) } }
                    launch {
                        val socket = connections.socket(machine)
                        runCatching { socket.connect() }
                        socket.emitSticky("jobs:all", "subscribe", JSONObject().put("job_id", "jobs:all"))
                        socket.on("job:event").collect { arg ->
                            val j = (arg as? JSONObject)?.toString()?.let(::parseJobEvent) ?: return@collect
                            open.value = if (j.status in JobKinds.TERMINAL) open.value - j.id else open.value + (j.id to j)
                            reachable.value = true
                        }
                    }
                    while (true) {
                        val c = connections.client(machine)
                        runCatching { c.on(c.ops, "/api/jobs/") { jobs(limit = 50) }.jobs }
                            .onSuccess { jobs ->
                                open.value = jobs.filter { it.status !in JobKinds.TERMINAL }.associateBy { it.id }
                                reachable.value = true
                            }
                            // A refusal or a server error is still an answer; only silence counts as away.
                            .onFailure { e -> if (e is GxError) reachable.value = !(e is GxError.Unreachable || e is GxError.HomeNetworkOnly || e is GxError.Untrusted) }
                        delay(if (reachable.value == false) RETRY_AWAY_MS else REFRESH_MS)
                    }
                }
            }
            .stateIn(viewModelScope, SharingStarted.WhileSubscribed(5_000), ShellStatus())

    private companion object {
        const val REFRESH_MS = 30_000L
        const val RETRY_AWAY_MS = 8_000L
    }
}
