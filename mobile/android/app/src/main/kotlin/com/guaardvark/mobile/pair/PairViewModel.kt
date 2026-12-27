package com.guaardvark.mobile.pair

import androidx.lifecycle.ViewModel
import androidx.lifecycle.viewModelScope
import com.guaardvark.mobile.data.Connections
import com.guaardvark.mobile.data.MachineStatusDao
import com.guaardvark.mobile.data.PairedMachines
import com.guaardvark.mobile.net.AwayInvite
import com.guaardvark.mobile.net.GxError
import com.guaardvark.mobile.net.PairingInvite
import dagger.hilt.android.lifecycle.HiltViewModel
import kotlinx.coroutines.flow.MutableStateFlow
import kotlinx.coroutines.flow.StateFlow
import kotlinx.coroutines.flow.asStateFlow
import kotlinx.coroutines.launch
import javax.inject.Inject

/** The Android Keystore, or the keyset it protects, failed: some phones need a restart before it works again. */
internal fun Throwable.isKeyStorageFailure(): Boolean =
    this is java.security.GeneralSecurityException || this is java.security.ProviderException || (this is java.io.IOException && this !is GxError)

/** Scanning a machine's QR code and trading its code for this phone's token. */
@HiltViewModel
class PairViewModel @Inject constructor(
    private val paired: PairedMachines,
    private val connections: Connections,
) : ViewModel() {

    sealed interface State {
        /** The camera is looking. [notice] says why the last code it saw was not used. */
        data class Scanning(val notice: PairingInvite.Problem? = null) : State
        /** A good code was read; Android 17 must still allow the home network before it is sent. */
        data class NeedsLocalNetwork(val invite: PairingInvite) : State
        data class Pairing(val machineName: String) : State
        /** A machine's second code was read: its Tailscale address is being checked and added. */
        data object AddingAway : State
        data class Failed(val error: GxError) : State
        /** The computer took the code, but this phone could not store its token. The code is used up. */
        data object KeyNotSaved : State
        data class Done(val machineId: String, val awayAdded: Boolean = false) : State
    }

    private val _state = MutableStateFlow<State>(State.Scanning())
    val state: StateFlow<State> = _state.asStateFlow()

    private var lastRejected: String? = null

    private val offeredRaw: String? = PairInbox.peek()
    private val offeredResult: Result<Any>? = offeredRaw?.let { raw ->
        if (AwayInvite.isAwayCode(raw)) AwayInvite.parse(raw) else PairingInvite.parse(raw)
    }

    /**
     * A pairing or away link that arrived from outside the app (the phone's camera app, a tapped
     * link), parsed for the confirmation screen. Nothing is sent until [confirm].
     */
    val offered: PairingInvite? = offeredResult?.getOrNull() as? PairingInvite
    val offeredAway: AwayInvite? = offeredResult?.getOrNull() as? AwayInvite
    val offeredProblem: PairingInvite.Problem? = offeredResult?.exceptionOrNull()?.let {
        (it as? PairingInvite.Invalid)?.problem ?: PairingInvite.Problem.NOT_A_PAIRING_CODE
    }

    /** The person confirmed on the confirmation screen. */
    fun confirm(deviceName: String, localNetworkAllowed: Boolean) {
        if (_state.value !is State.Scanning) return
        offered?.let { invite ->
            PairInbox.clear()
            if (invite.lan.isNotEmpty() && !localNetworkAllowed) {
                _state.value = State.NeedsLocalNetwork(invite)
                return
            }
            redeem(invite, deviceName)
            return
        }
        offeredAway?.let { invite ->
            PairInbox.clear()
            addAway(invite, offeredRaw.orEmpty())
        }
    }

    /** The person pressed Cancel: the link is dropped, unused. */
    fun decline() = PairInbox.clear()

    /** Text read from a frame. Called from the camera thread, many times a second. */
    fun onScanned(text: String, deviceName: String, localNetworkAllowed: Boolean) {
        if (_state.value !is State.Scanning || text == lastRejected) return
        if (AwayInvite.isAwayCode(text)) {
            val invite = AwayInvite.parse(text).getOrElse {
                reject(text, (it as? PairingInvite.Invalid)?.problem ?: PairingInvite.Problem.NOT_A_PAIRING_CODE)
                return
            }
            addAway(invite, text)
            return
        }
        val invite = PairingInvite.parse(text).getOrElse {
            lastRejected = text
            _state.value = State.Scanning((it as? PairingInvite.Invalid)?.problem ?: PairingInvite.Problem.NOT_A_PAIRING_CODE)
            return
        }
        if (invite.lan.isNotEmpty() && !localNetworkAllowed) {
            _state.value = State.NeedsLocalNetwork(invite)
            return
        }
        redeem(invite, deviceName)
    }

    /** After the home-network question was answered, either way: Tailscale may still reach the machine. */
    fun continueAfterLocalNetwork(deviceName: String) {
        val waiting = _state.value as? State.NeedsLocalNetwork ?: return
        redeem(waiting.invite, deviceName)
    }

    private fun redeem(invite: PairingInvite, deviceName: String) {
        _state.value = State.Pairing(invite.machineName)
        viewModelScope.launch {
            _state.value = try {
                val machine = paired.pair(invite, deviceName)
                connections.probe(machine)
                State.Done(machine.id)
            } catch (e: GxError) {
                State.Failed(e)
            } catch (e: Exception) {
                if (!e.isKeyStorageFailure()) throw e
                State.KeyNotSaved
            }
        }
    }

    /** The code that gives an already paired machine its away-from-home address. No pairing is made. */
    private fun addAway(invite: AwayInvite, raw: String) {
        _state.value = State.AddingAway
        viewModelScope.launch {
            _state.value = try {
                val machine = paired.addAwayAddress(invite)
                connections.probe(machine)
                State.Done(machine.id, awayAdded = true)
            } catch (e: PairingInvite.Invalid) {
                lastRejected = raw
                State.Scanning(e.problem)
            } catch (e: GxError) {
                State.Failed(e)
            }
        }
    }

    private fun reject(text: String, problem: PairingInvite.Problem) {
        lastRejected = text
        _state.value = State.Scanning(problem)
    }

    fun scanAgain() {
        lastRejected = null
        _state.value = State.Scanning()
    }
}
