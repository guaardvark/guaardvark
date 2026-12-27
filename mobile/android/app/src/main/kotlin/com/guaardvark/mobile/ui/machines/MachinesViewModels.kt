package com.guaardvark.mobile.ui.machines

import androidx.lifecycle.SavedStateHandle
import androidx.lifecycle.ViewModel
import androidx.lifecycle.viewModelScope
import com.guaardvark.mobile.data.ApproverKeys
import com.guaardvark.mobile.data.Connections
import com.guaardvark.mobile.data.DemoMode
import com.guaardvark.mobile.data.MachineData
import com.guaardvark.mobile.data.MachineStatusDao
import com.guaardvark.mobile.data.MachineStatusEntity
import com.guaardvark.mobile.data.MachineStore
import com.guaardvark.mobile.data.PairedMachines
import com.guaardvark.mobile.data.SavedMachine
import com.guaardvark.mobile.data.SecretStore
import com.guaardvark.mobile.data.toEntity
import com.guaardvark.mobile.net.GxError
import com.guaardvark.mobile.net.HomeNetworkOnlyException
import com.guaardvark.mobile.net.InvalidAddress
import com.guaardvark.mobile.net.MachineAddress
import com.guaardvark.mobile.net.ProbeResult
import com.guaardvark.mobile.net.UnreachableReason
import com.guaardvark.mobile.net.probe
import com.guaardvark.mobile.pair.isKeyStorageFailure
import dagger.hilt.android.lifecycle.HiltViewModel
import kotlinx.coroutines.Dispatchers
import kotlinx.coroutines.async
import kotlinx.coroutines.awaitAll
import kotlinx.coroutines.flow.MutableStateFlow
import kotlinx.coroutines.flow.SharingStarted
import kotlinx.coroutines.flow.StateFlow
import kotlinx.coroutines.flow.asStateFlow
import kotlinx.coroutines.flow.combine
import kotlinx.coroutines.flow.first
import kotlinx.coroutines.flow.map
import kotlinx.coroutines.flow.stateIn
import kotlinx.coroutines.flow.update
import kotlinx.coroutines.launch
import kotlinx.coroutines.withContext
import javax.inject.Inject

data class MachineRow(
    val machine: SavedMachine,
    val status: MachineStatusEntity?,
    val keySaved: Boolean,
    val selected: Boolean,
    /** What the last check in this session failed with; the saved status keeps only that it failed. */
    val error: GxError? = null,
)

@HiltViewModel
class MachinesViewModel @Inject constructor(
    private val store: MachineStore,
    private val statusDao: MachineStatusDao,
    private val secrets: SecretStore,
    private val connections: Connections,
    private val demo: DemoMode,
    private val paired: PairedMachines,
) : ViewModel() {
    val demoOn = demo.on.stateIn(viewModelScope, SharingStarted.Eagerly, false)

    fun enterDemo() = viewModelScope.launch { demo.enter() }
    fun leaveDemo() = viewModelScope.launch { demo.leave() }

    private val errors = MutableStateFlow<Map<String, GxError?>>(emptyMap())

    val rows: StateFlow<List<MachineRow>?> = combine(
        store.machines, store.selectedId, statusDao.observeAll(), secrets.changes, errors,
    ) { machines, selected, statuses, _, failed ->
        val byId = statuses.associateBy { it.machineId }
        machines.map { m -> MachineRow(m, byId[m.id], secrets.hasKey(m.id), m.id == (selected ?: machines.firstOrNull()?.id), failed[m.id]) }
    }.stateIn(viewModelScope, SharingStarted.WhileSubscribed(5_000), null)

    private val _refreshing = MutableStateFlow(false)
    val refreshing: StateFlow<Boolean> = _refreshing.asStateFlow()
    private var checking: kotlinx.coroutines.Job? = null
    val pulls = com.guaardvark.mobile.ui.common.PullRefresh(viewModelScope)

    /** Checks every machine; a check already under way is the answer. */
    fun refreshAll(): kotlinx.coroutines.Job {
        checking?.takeIf { it.isActive }?.let { return it }
        return viewModelScope.launch {
            _refreshing.value = true
            try {
                store.machines.first().map { m ->
                    async {
                        val result = connections.probe(m)
                        errors.update { it + (m.id to result.error) }
                        if (result.reachable) paired.refreshRoutes(m)
                    }
                }.awaitAll()
            } finally {
                _refreshing.value = false
            }
        }.also { checking = it }
    }

    /** Pull to refresh: every machine checked again. */
    fun pull() = pulls.pull { refreshAll().join() }

    fun select(id: String) = viewModelScope.launch { store.select(id) }
}

/** The machine the app is working with: the selected one, or the first. */
@HiltViewModel
class CurrentMachineViewModel @Inject constructor(
    store: MachineStore,
    statusDao: MachineStatusDao,
    private val demo: DemoMode,
) : ViewModel() {
    fun leaveDemo() = viewModelScope.launch { demo.leave() }

    val machines = store.machines.stateIn(viewModelScope, SharingStarted.Eagerly, null)
    val current: StateFlow<SavedMachine?> = combine(store.machines, store.selectedId) { list, sel ->
        list.firstOrNull { it.id == sel } ?: list.firstOrNull()
    }.stateIn(viewModelScope, SharingStarted.Eagerly, null)
    val statuses = statusDao.observeAll().map { l -> l.associateBy { it.machineId } }
        .stateIn(viewModelScope, SharingStarted.Eagerly, emptyMap())
    val settings = store.settings.stateIn(viewModelScope, SharingStarted.Eagerly, null)
}

/**
 * Checks [address], and when Guaardvark is not on the normal port and the person named none
 * ([portTyped]), the port a Mac install uses. Returns the address that answered with its answer,
 * or [address] with the first failure when neither did.
 */
internal suspend fun probeWithMacPort(
    address: MachineAddress,
    portTyped: Boolean,
    probe: suspend (MachineAddress) -> ProbeResult,
): Pair<MachineAddress, ProbeResult> {
    val first = probe(address)
    if (portTyped || address.apiPort != MachineAddress.DEFAULT_API_PORT || !first.isNotGuaardvark()) return address to first
    val mac = address.copy(apiPort = MachineAddress.MAC_API_PORT)
    val second = probe(mac)
    return if (second.isNotGuaardvark()) address to first else mac to second
}

/** Nothing answered there, or something else did, as macOS itself does on port 5000. */
private fun ProbeResult.isNotGuaardvark(): Boolean = when (val e = error) {
    null, is GxError.Refused, is GxError.HomeNetworkOnly -> false
    is GxError.Unreachable -> e.reason != UnreachableReason.NAME_NOT_FOUND
    else -> version == null
}

/** The add-machine form: check the address (and key) against the machine before saving. */
@HiltViewModel
class AddMachineViewModel @Inject constructor(
    private val store: MachineStore,
    private val secrets: SecretStore,
    private val connections: Connections,
    private val statusDao: MachineStatusDao,
) : ViewModel() {

    sealed interface Check {
        data object Idle : Check
        data object Running : Check
        data class Done(val address: MachineAddress, val result: ProbeResult, val keyGiven: Boolean) : Check {
            /** Saving needs an answer, and key_ok when a key was given. */
            val canSave: Boolean get() = result.reachable && result.error == null && (!keyGiven || result.auth?.keyOk == true)
        }
        /** [problem] is null for a valid address outside the home network. */
        data class Invalid(val problem: InvalidAddress.Problem?) : Check
        /** The computer answered, but this phone could not store the API key. */
        data object KeyNotSaved : Check

        /** True when the last press ended without a computer that can be saved. */
        val failed: Boolean get() = this is Invalid || this is KeyNotSaved || (this is Done && !canSave)
    }

    private val _check = MutableStateFlow<Check>(Check.Idle)
    val check: StateFlow<Check> = _check.asStateFlow()

    fun reset() { _check.value = Check.Idle }

    fun check(addressText: String, apiPort: String, uiPort: String, key: String) {
        val parsed = MachineAddress.parse(addressText, apiPort.trim().toIntOrNull(), uiPort.trim().toIntOrNull())
        val address = parsed.getOrElse {
            _check.value = Check.Invalid(if (it is HomeNetworkOnlyException) null else (it as? InvalidAddress)?.problem ?: InvalidAddress.Problem.NOT_AN_ADDRESS)
            return
        }
        _check.value = Check.Running
        viewModelScope.launch {
            val k = key.trim().takeIf { it.isNotEmpty() }
            val (answered, result) = probeWithMacPort(address, MachineAddress.typedApiPort(addressText) != null) { probe(connections.transient(it, k)) }
            _check.value = Check.Done(answered, result, k != null)
        }
    }

    fun save(name: String, key: String, onSaved: (String) -> Unit) {
        val done = _check.value as? Check.Done ?: return
        if (!done.canSave) return
        viewModelScope.launch {
            val label = name.trim().ifEmpty { done.result.auth?.machine ?: done.address.host }
            val machine = SavedMachine(name = label, addresses = listOf(done.address))
            try {
                key.trim().takeIf { it.isNotEmpty() }?.let { secrets.setApiKey(machine.id, it) }
            } catch (e: Exception) {
                if (!e.isKeyStorageFailure()) throw e
                _check.value = Check.KeyNotSaved
                return@launch
            }
            store.upsert(machine)
            store.select(machine.id)
            statusDao.upsert(done.result.toEntity(machine.id))
            onSaved(machine.id)
        }
    }
}

/** One machine: status, key management, removal. */
@HiltViewModel
class MachineDetailViewModel @Inject constructor(
    savedState: SavedStateHandle,
    private val store: MachineStore,
    private val secrets: SecretStore,
    private val connections: Connections,
    private val statusDao: MachineStatusDao,
    private val machineData: MachineData,
    private val paired: PairedMachines,
    private val approverKeys: ApproverKeys,
) : ViewModel() {
    val id: String = checkNotNull(savedState["id"])

    val machine = store.machines.map { l -> l.firstOrNull { it.id == id } }
        .stateIn(viewModelScope, SharingStarted.Eagerly, null)
    val status = statusDao.observeAll().map { l -> l.firstOrNull { it.machineId == id } }
        .stateIn(viewModelScope, SharingStarted.Eagerly, null)
    val keySaved = secrets.changes.map { secrets.hasKey(id) }
        .stateIn(viewModelScope, SharingStarted.Eagerly, secrets.hasKey(id))

    private val _probe = MutableStateFlow<ProbeResult?>(null)
    val probe: StateFlow<ProbeResult?> = _probe.asStateFlow()

    sealed interface KeyState {
        data object Idle : KeyState
        data object Checking : KeyState
        data class Failed(val error: GxError?, val keyNotAccepted: Boolean) : KeyState
        data object Saved : KeyState
        /** The computer accepted the key, but this phone could not store it. */
        data object NotSaved : KeyState
    }

    private val _keyState = MutableStateFlow<KeyState>(KeyState.Idle)
    val keyState: StateFlow<KeyState> = _keyState.asStateFlow()

    val pulls = com.guaardvark.mobile.ui.common.PullRefresh(viewModelScope)

    /** Pull to refresh: the machine checked again. */
    fun pull() = pulls.pull { refresh().join() }

    fun refresh() = viewModelScope.launch {
        val m = machine.value ?: store.get(id) ?: return@launch
        val result = connections.probe(m)
        _probe.value = result
        if (result.reachable) paired.refreshRoutes(m)
    }

    /** Checks the key with GET /api/auth/status (key_ok must be true) before keeping it. */
    fun setKey(key: String) {
        val m = machine.value ?: return
        val k = key.trim()
        if (k.isEmpty()) return
        _keyState.value = KeyState.Checking
        viewModelScope.launch {
            val r = probe(connections.transient(m.primary, k))
            if (r.error == null && r.auth?.keyOk == true) {
                try {
                    secrets.setApiKey(id, k)
                } catch (e: Exception) {
                    if (!e.isKeyStorageFailure()) throw e
                    _keyState.value = KeyState.NotSaved
                    return@launch
                }
                connections.forget(id)
                _keyState.value = KeyState.Saved
                refresh()
            } else {
                _keyState.value = KeyState.Failed(r.error, keyNotAccepted = r.error == null)
            }
        }
    }

    fun removeKey() {
        secrets.removeApiKey(id)
        connections.forget(id)
        _keyState.value = KeyState.Idle
        refresh()
    }

    fun rename(name: String) = viewModelScope.launch {
        val m = machine.value ?: return@launch
        if (name.isNotBlank()) store.upsert(m.copy(name = name.trim()))
    }

    private val _removing = MutableStateFlow(false)
    val removing: StateFlow<Boolean> = _removing.asStateFlow()

    /** A paired machine is told first, so this phone's token stops working there too. */
    fun remove(onRemoved: () -> Unit) = viewModelScope.launch {
        _removing.value = true
        (machine.value ?: store.get(id))?.let { paired.unpair(it) }
        machineData.forget(id)
        withContext(Dispatchers.IO) { runCatching { approverKeys.forget(id) } }
        store.remove(id)
        onRemoved()
    }
}
