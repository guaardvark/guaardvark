package com.guaardvark.mobile.net

import org.junit.Assert.assertEquals
import org.junit.Assert.assertFalse
import org.junit.Assert.assertNull
import org.junit.Assert.assertTrue
import org.junit.Test

/** Example names are made under the same domain the app checks for. */
private const val TS = PairingInvite.TAILNET_DOMAIN

/** An address in the range Tailscale hands out, the shared address space of RFC 6598. */
private val TAILNET_IP = listOf(100, 100, 1, 2).joinToString(".")

class PairingInviteTest {
    private val pin = "q".repeat(43)

    private fun problem(text: String) = (PairingInvite.parse(text).exceptionOrNull() as PairingInvite.Invalid).problem

    @Test fun readsCodeNameFingerprintAndBothKindsOfAddress() {
        val invite = PairingInvite.parse(
            "guaardvark://pair?v=2&c=Zm9v-YmFy_1&n=Studio%20box&f=$pin&l=https://192.168.1.41:8211&l=https://10.42.0.1:8211&r=https://box.tail1234.$TS"
        ).getOrThrow()
        assertEquals("Zm9v-YmFy_1", invite.code)
        assertEquals("Studio box", invite.machineName)
        assertEquals(pin, invite.pin)
        assertEquals(listOf(MachineAddress("192.168.1.41", 8211, https = true), MachineAddress("10.42.0.1", 8211, https = true)), invite.lan)
        assertEquals("https://10.42.0.1:8211/", invite.lan[1].apiBase.toString())
        assertEquals(MachineAddress("box.tail1234.$TS", 443, https = true), invite.remote)
        assertEquals("https://box.tail1234.$TS/", invite.remote!!.apiBase.toString())
        assertEquals(invite.lan + invite.remote!!, invite.addresses)
    }

    @Test fun worksWithoutTailscale() {
        val invite = PairingInvite.parse("guaardvark://pair?v=2&c=abc&n=box&f=$pin&l=https://10.42.0.1:8211").getOrThrow()
        assertNull(invite.remote)
        assertEquals(1, invite.addresses.size)
    }

    @Test fun worksWithTailscaleAlone() {
        val invite = PairingInvite.parse("  GUAARDVARK://pair?v=2&c=abc&r=https://box.tail1234.$TS\n").getOrThrow()
        assertTrue(invite.lan.isEmpty())
        assertNull(invite.pin)
        assertEquals("", invite.machineName)
        assertEquals("box.tail1234.$TS", invite.remote!!.host)
    }

    @Test fun aHomeAddressWithoutAFingerprintIsNotKept() {
        assertEquals(PairingInvite.Problem.NO_ADDRESS, problem("guaardvark://pair?v=2&c=abc&l=https://10.42.0.1:8211"))
        assertEquals(PairingInvite.Problem.NO_ADDRESS, problem("guaardvark://pair?v=2&c=abc&f=tooshort&l=https://10.42.0.1:8211"))
        val invite = PairingInvite.parse("guaardvark://pair?v=2&c=abc&l=https://10.42.0.1:8211&r=https://box.tail1234.$TS").getOrThrow()
        assertTrue(invite.lan.isEmpty())
    }

    @Test fun plainHttpOnTheHomeNetworkIsNotAccepted() {
        assertEquals(PairingInvite.Problem.NO_ADDRESS, problem("guaardvark://pair?v=1&c=abc&n=box&l=http://10.42.0.1:8211"))
        assertEquals(PairingInvite.Problem.NO_ADDRESS, problem("guaardvark://pair?v=2&c=abc&f=$pin&l=http://10.42.0.1:8211"))
    }

    @Test fun otherTextIsNotAPairingCode() {
        for (text in listOf("", "https://example.com", "WIFI:S:Guaardvark;T:WPA;P:x;;", "guaardvark://pair", "guaardvark://pair?c=abc&f=$pin&l=https://10.0.0.1:1",
            "guaardvark://pair?v=2&f=$pin&l=https://10.0.0.1:1", "guaardvark://pair?v=2&c=&f=$pin&l=https://10.0.0.1:1", "guaardvark://pair?v=2&c=abc&" + "x".repeat(3000))) {
            assertEquals(text.take(40), PairingInvite.Problem.NOT_A_PAIRING_CODE, problem(text))
        }
    }

    @Test fun aNewerFormatAsksForAnUpdate() {
        assertEquals(PairingInvite.Problem.NEWER_VERSION, problem("guaardvark://pair?v=3&c=abc&f=$pin&l=https://10.0.0.1:1"))
    }

    @Test fun addressesTheAppWouldNotConnectToAreDropped() {
        val invite = PairingInvite.parse(
            "guaardvark://pair?v=2&c=abc&f=$pin" +
                "&l=https://8.8.8.8:8211" +            // not a home-network address
                "&l=https://evil.example:8211" +        // a name, not an address on this network
                "&l=http://10.42.0.1:8211" +            // not encrypted
                "&l=https://$TAILNET_IP:8211" +         // Tailscale's range is not the home network
                "&l=ftp://10.42.0.1" +
                "&l=https://10.42.0.1:8211" +
                "&l=https://10.42.0.1:8211" +
                "&r=https://box.tail1234.$TS"
        ).getOrThrow()
        assertEquals(listOf(MachineAddress("10.42.0.1", 8211, https = true)), invite.lan)
    }

    @Test fun onlyTailscaleNamesOverHttpsCountAsRemote() {
        for (r in listOf("http://box.tail1234.$TS", "https://evil.example", "https://ts.net.evil.example", "https://.$TS", "https://10.42.0.1")) {
            assertNull(r, PairingInvite.remoteAddress(r))
        }
        assertEquals(PairingInvite.Problem.NO_ADDRESS, problem("guaardvark://pair?v=2&c=abc&f=$pin&r=https://evil.example&l=https://8.8.8.8:1"))
    }

    @Test fun homeAddressesComeBeforeTheTailscaleName() {
        val home = MachineAddress("10.42.0.1", 8211, https = true)
        val away = MachineAddress("box.tail1234.$TS", 443, https = true)
        assertEquals(listOf(home, away), listOf(away, home).homeFirst())
        assertTrue(PairingInvite.isTailnetName(away.host))
        assertFalse(PairingInvite.isTailnetName(home.host))
    }
}
