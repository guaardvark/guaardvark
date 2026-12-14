package com.guaardvark.mobile.net

import org.junit.Assert.assertEquals
import org.junit.Assert.assertFalse
import org.junit.Assert.assertNull
import org.junit.Assert.assertTrue
import org.junit.Test

private const val DOMAIN = PairingInvite.TAILNET_DOMAIN

class AwayInviteTest {
    private val pin = "q".repeat(43)

    private fun problem(text: String) = (AwayInvite.parse(text).exceptionOrNull() as PairingInvite.Invalid).problem

    @Test fun readsNameAddressAndFingerprint() {
        val invite = AwayInvite.parse("guaardvark://away?v=1&n=den%20pc&r=https://den.tail1234.$DOMAIN&f=$pin").getOrThrow()
        assertEquals("den pc", invite.machineName)
        assertEquals(MachineAddress("den.tail1234.$DOMAIN", 443, https = true), invite.remote)
        assertEquals(pin, invite.pin)
    }

    @Test fun aFingerprintThatIsNotOneIsLeftOut() {
        assertNull(AwayInvite.parse("guaardvark://away?v=1&n=den&r=https://den.tail1234.$DOMAIN&f=short").getOrThrow().pin)
        assertNull(AwayInvite.parse("guaardvark://away?v=1&n=den&r=https://den.tail1234.$DOMAIN").getOrThrow().pin)
    }

    @Test fun onlyAnHttpsTailscaleNameIsAnAddress() {
        for (r in listOf("http://den.tail1234.$DOMAIN", "https://evil.example", "https://192.168.1.20:8211", "")) {
            assertEquals(r, PairingInvite.Problem.NO_ADDRESS, problem("guaardvark://away?v=1&n=den&r=$r"))
        }
    }

    @Test fun aNewerVersionAndOtherTextAreRefused() {
        assertEquals(PairingInvite.Problem.NEWER_VERSION, problem("guaardvark://away?v=2&n=den&r=https://den.tail1234.$DOMAIN"))
        assertEquals(PairingInvite.Problem.NOT_A_PAIRING_CODE, problem("guaardvark://away?n=den&r=https://den.tail1234.$DOMAIN"))
        assertEquals(PairingInvite.Problem.NOT_A_PAIRING_CODE, problem("guaardvark://pair?v=2&c=abc"))
    }

    @Test fun tellsTheTwoCodesApart() {
        assertTrue(AwayInvite.isAwayCode("  GUAARDVARK://away?v=1"))
        assertFalse(AwayInvite.isAwayCode("guaardvark://pair?v=2&c=abc"))
        // The pairing parser does not take the away code for a pairing code with something missing.
        assertEquals(
            PairingInvite.Problem.NOT_A_PAIRING_CODE,
            (PairingInvite.parse("guaardvark://away?v=1&n=den&r=https://den.tail1234.$DOMAIN").exceptionOrNull() as PairingInvite.Invalid).problem,
        )
    }
}
