package com.guaardvark.mobile.pair

import com.guaardvark.mobile.data.SavedMachine
import com.guaardvark.mobile.net.MachineAddress
import com.guaardvark.mobile.net.PairingInvite
import org.junit.Assert.assertEquals
import org.junit.Assert.assertFalse
import org.junit.Assert.assertNull
import org.junit.Assert.assertTrue
import org.junit.Test

/** What a saved pairing says about itself, and the link inbox the confirmation screen reads. */
class PairedMachineTest {
    private val home = MachineAddress("10.42.0.1", 8211, https = true)
    private val away = MachineAddress("box.tail1234.${PairingInvite.TAILNET_DOMAIN}", 443, https = true)
    private val pin = "q".repeat(43)

    @Test fun aPairingWithEncryptedAddressesAndItsPinIsCurrent() {
        val m = SavedMachine(name = "box", addresses = listOf(home, away), paired = true, pin = pin)
        assertFalse(m.needsNewScan)
        assertEquals(away, m.remote)
    }

    @Test fun aPairingFromBeforeEncryptionAsksForANewScan() {
        val old = SavedMachine(name = "box", addresses = listOf(MachineAddress("10.42.0.1", 8211), away), paired = true)
        assertTrue(old.needsNewScan)
        // A home address without the pin it must be checked against is no better.
        assertTrue(SavedMachine(name = "box", addresses = listOf(home), paired = true).needsNewScan)
    }

    @Test fun tailscaleAloneNeedsNoPin() {
        val m = SavedMachine(name = "box", addresses = listOf(away), paired = true)
        assertFalse(m.needsNewScan)
        assertEquals(away, m.remote)
    }

    @Test fun aTypedMachineIsNotAPairing() {
        val m = SavedMachine(name = "box", addresses = listOf(MachineAddress("10.42.0.1")))
        assertFalse(m.needsNewScan)
        assertNull(m.remote)
    }

    @Test fun aLinkWaitsInTheInboxUntilItIsUsedOrDeclined() {
        PairInbox.clear()
        assertNull(PairInbox.peek())
        PairInbox.offer("guaardvark://pair?v=2&c=one")
        PairInbox.offer("guaardvark://pair?v=2&c=two")
        assertEquals("the newest link is the one shown", "guaardvark://pair?v=2&c=two", PairInbox.peek())
        assertEquals("guaardvark://pair?v=2&c=two", PairInbox.peek())
        PairInbox.clear()
        assertNull(PairInbox.peek())
    }
}
