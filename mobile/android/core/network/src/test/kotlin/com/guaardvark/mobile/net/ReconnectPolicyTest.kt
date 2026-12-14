package com.guaardvark.mobile.net

import org.junit.Assert.assertThrows
import org.junit.Assert.assertTrue
import org.junit.Test

class ReconnectPolicyTest {

    /** The longest Socket.IO's backoff can wait over all attempts: each delay doubles up to the cap, then jitter stretches it. */
    private fun worstCaseMs(p: ReconnectPolicy): Long =
        (0 until p.attempts).sumOf { n -> (minOf(p.delayMs shl minOf(n, 30), p.delayMaxMs) * (1 + p.randomization)).toLong() }

    @Test fun theDefaultsGiveUpWithinAQuarterOfAnHour() {
        val p = ReconnectPolicy()
        assertTrue("finite attempts", p.attempts in 1..100)
        assertTrue("first retry within a few seconds", p.delayMs <= 5_000)
        assertTrue("no wait longer than a minute", p.delayMaxMs <= 60_000)
        val typical = worstCaseMs(p.copy(randomization = 0.0))
        assertTrue("without jitter it gives up within 15 minutes, not $typical ms", typical <= 15 * 60_000)
        assertTrue("with the worst jitter within 20 minutes, not ${worstCaseMs(p)} ms", worstCaseMs(p) <= 20 * 60_000)
        assertTrue("but it rides out a machine restart of a few minutes", typical >= 5 * 60_000)
    }

    @Test fun nonsensePoliciesAreRefused() {
        assertThrows(IllegalArgumentException::class.java) { ReconnectPolicy(attempts = 0) }
        assertThrows(IllegalArgumentException::class.java) { ReconnectPolicy(delayMs = 0) }
        assertThrows(IllegalArgumentException::class.java) { ReconnectPolicy(delayMs = 5_000, delayMaxMs = 1_000) }
        assertThrows(IllegalArgumentException::class.java) { ReconnectPolicy(randomization = 1.5) }
        assertThrows(IllegalArgumentException::class.java) { ReconnectPolicy(timeoutMs = 0) }
    }
}
