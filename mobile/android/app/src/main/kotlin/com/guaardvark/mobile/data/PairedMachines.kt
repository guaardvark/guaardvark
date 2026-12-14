package com.guaardvark.mobile.data

import com.guaardvark.mobile.net.AwayInvite
import com.guaardvark.mobile.net.GxError
import com.guaardvark.mobile.net.PairingApi
import com.guaardvark.mobile.net.PairingInvite
import kotlinx.coroutines.flow.first
import kotlinx.coroutines.withTimeoutOrNull
import javax.inject.Inject
import javax.inject.Singleton

/**
 * Machines added by scanning their QR code. Pairing trades the code for this phone's own
 * token on that machine; the token is kept in [SecretStore] like an API key and is all
 * the phone sends from then on.
 */
@Singleton
class PairedMachines @Inject constructor(
    private val store: MachineStore,
    private val secrets: SecretStore,
    private val connections: Connections,
) {
    /** Redeems [invite] and saves the machine, selected. Throws the machine's refusal as a [GxError]. */
    suspend fun pair(invite: PairingInvite, deviceName: String): SavedMachine {
        val pairing = PairingApi.redeem(invite, deviceName) { address -> connections.transient(address, null, invite.pin).http }
        val machine = SavedMachine(
            name = pairing.machineName.ifBlank { invite.machineName }.ifBlank { pairing.addresses.first().host },
            addresses = pairing.addresses,
            paired = true,
            pin = pairing.pin,
        )
        secrets.setApiKey(machine.id, pairing.token)
        store.upsert(machine)
        store.select(machine.id)
        return machine
    }

    /**
     * Asks the machine for its addresses and saves them when they changed: a phone paired
     * at home learns the Tailscale address once the machine has one. Silent when the
     * machine does not answer.
     */
    suspend fun refreshRoutes(machine: SavedMachine) {
        if (!machine.paired || machine.isDemo) return
        val routes = try {
            PairingApi.routes(connections.client(machine))
        } catch (e: GxError) {
            return
        }
        // Home-network addresses are of use only with the pin from the QR code; a machine paired through
        // Tailscale alone keeps to its Tailscale address until it is scanned at home.
        val fresh = if (machine.pin == null) listOfNotNull(routes.remote) else routes.addresses
        if (fresh.isEmpty() || fresh == machine.addresses) return
        store.upsert(machine.copy(addresses = fresh))
        connections.forget(machine.id)
    }

    /**
     * Adds the Tailscale address from a machine's second QR code to the paired machine it is for:
     * the one pinned to the code's fingerprint, else the only one of that name. The address is
     * saved once it has proved it is that machine ([PairingApi.proves]); this phone's token is not
     * sent to it before then. Throws [PairingInvite.Invalid] with AWAY_NO_MACHINE or
     * AWAY_NOT_PROVEN, or the [GxError] of an address that did not answer.
     */
    suspend fun addAwayAddress(invite: AwayInvite): SavedMachine {
        val paired = store.machines.first().filter { it.paired && !it.isDemo }
        val byPin = invite.pin?.let { pin -> paired.filter { it.pin == pin } }.orEmpty()
        val byName = paired.filter { invite.machineName.isNotBlank() && it.name.equals(invite.machineName, ignoreCase = true) }
        val machine = byPin.singleOrNull() ?: byName.singleOrNull().takeIf { byPin.isEmpty() }
            ?: throw PairingInvite.Invalid(PairingInvite.Problem.AWAY_NO_MACHINE)
        if (invite.remote in machine.addresses) return machine
        val token = secrets.apiKey(machine.id) ?: throw PairingInvite.Invalid(PairingInvite.Problem.AWAY_NO_MACHINE)
        if (!PairingApi.proves(invite.remote, token, connections.transient(invite.remote, null).http)) {
            throw PairingInvite.Invalid(PairingInvite.Problem.AWAY_NOT_PROVEN)
        }
        // One Tailscale address per machine: a new name replaces the old one.
        val kept = machine.addresses.filterNot { PairingInvite.isTailnetName(it.host) }
        val updated = machine.copy(addresses = kept + invite.remote)
        store.upsert(updated)
        connections.forget(machine.id)
        return updated
    }

    /** Tells the machine to drop this phone's token. The phone forgets it either way. */
    suspend fun unpair(machine: SavedMachine) {
        if (!machine.paired || machine.isDemo) return
        withTimeoutOrNull(UNPAIR_TIMEOUT_MS) {
            try {
                PairingApi.forget(connections.client(machine))
            } catch (e: GxError) {
                // Away or already revoked there: removing it from this phone is what is left to do.
            }
        }
    }

    private companion object {
        const val UNPAIR_TIMEOUT_MS = 12_000L
    }
}
