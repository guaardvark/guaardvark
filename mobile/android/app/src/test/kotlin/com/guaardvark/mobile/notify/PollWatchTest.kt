package com.guaardvark.mobile.notify

import com.guaardvark.mobile.data.SavedMachine
import com.guaardvark.mobile.net.MachineAddress
import com.guaardvark.mobile.net.PairingInvite
import org.junit.Assert.assertFalse
import org.junit.Assert.assertTrue
import org.junit.Test

class PollWatchTest {
    private val lan = MachineAddress("192.168.1.20", https = true)
    private val tailnet = MachineAddress("studio.tail1234.${PairingInvite.TAILNET_DOMAIN}", 443, https = true)
    private val homeOnly = SavedMachine(name = "Studio", addresses = listOf(lan))
    private val pairedAway = SavedMachine(name = "Studio", addresses = listOf(lan, tailnet), paired = true, pin = "AB:CD")

    @Test fun onHomeWifiEveryMachineIsWatched() {
        assertTrue(canWatch(homeOnly, onHome = true, vpnUp = false))
        assertTrue(canWatch(pairedAway, onHome = true, vpnUp = false))
    }

    @Test fun awayAMachinePairedForAwayIsWatchedWhileTheVpnIsUp() {
        assertTrue(canWatch(pairedAway, onHome = false, vpnUp = true))
        assertFalse(canWatch(pairedAway, onHome = false, vpnUp = false))
    }

    @Test fun awayAHomeOnlyMachineIsNotAsked() {
        assertFalse(canWatch(homeOnly, onHome = false, vpnUp = true))
    }
}
