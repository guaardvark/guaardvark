package com.guaardvark.mobile.net

import org.junit.Assert.assertEquals
import org.junit.Assert.assertFalse
import org.junit.Assert.assertTrue
import org.junit.Test

class RefusalParserTest {
    private fun refused(f: Fixture): GxError.Refused {
        val e = RefusalParser.parse(f.status, f.body, "/api/x")
        assertTrue("${f.source} should parse as a refusal, got $e", e is GxError.Refused)
        return e as GxError.Refused
    }

    @Test fun everyAuthGuardRefusalIsTypedAndKeepsTheBackendText() {
        val expected = mapOf(
            Fixture.LOCAL_ONLY to RefusalCode.LOCAL_ONLY,
            Fixture.API_KEY_REQUIRED to RefusalCode.API_KEY_REQUIRED,
            Fixture.OUTSIDE_NETWORK to RefusalCode.OUTSIDE_LOCAL_NETWORK,
            Fixture.RUNS_CODE to RefusalCode.RUNS_CODE_KEY_REQUIRED,
            Fixture.FLEET to RefusalCode.FLEET_KEY_REQUIRED,
            Fixture.SCREENSHOT to RefusalCode.SCREENSHOT_LINK_INVALID,
        )
        for ((f, code) in expected) {
            val r = refused(f)
            assertEquals(f.source, code, r.code)
            assertEquals(f.status, r.status)
            assertTrue(r.serverMessage.contains("guaardvark-host") || code == RefusalCode.SCREENSHOT_LINK_INVALID)
            assertEquals("guaardvark-host", r.machine)
            assertFalse(r.credentialRejected)
        }
    }

    @Test fun networkAccessRefusalSaysWhichSettingLetsThisPhoneIn() {
        fun parse(needed: String) = RefusalParser.parse(403,
            """{"error":"Network Access on box is set to This machine only.","code":"network_access_device_refused","needed":"$needed","mode":"off"}""", "/api/version") as GxError.Refused
        assertEquals(RefusalCode.NETWORK_ACCESS_DEVICE_REFUSED, parse("local").code)
        assertEquals("local", parse("local").needed)
        assertEquals("internet", parse("internet").needed)
        assertFalse("a key does not open Network Access", parse("local").code.keyHelps)
    }

    @Test fun unreachableSaysWhy() {
        fun reason(t: Throwable) = (GxError.from(t) as GxError.Unreachable).reason
        fun wrapped(cause: java.io.IOException) = java.net.ConnectException("Failed to connect to /192.168.1.20:5000").apply { initCause(cause) }
        assertEquals(UnreachableReason.NAME_NOT_FOUND, reason(java.net.UnknownHostException("box")))
        assertEquals(UnreachableReason.REFUSED, reason(wrapped(java.net.ConnectException("Connection refused"))))
        assertEquals(UnreachableReason.REFUSED, reason(wrapped(java.net.ConnectException("failed to connect to /192.168.1.20 (port 5000) from /192.168.1.7 (port 40000) after 8000ms: isConnected failed: ECONNREFUSED (Connection refused)"))))
        assertEquals(UnreachableReason.NO_ANSWER, reason(java.net.SocketTimeoutException("failed to connect to /192.168.1.20 (port 5000) from /192.168.1.7 (port 40000) after 8000ms")))
        assertEquals(UnreachableReason.NO_ANSWER, reason(java.net.SocketTimeoutException("Connect timed out")))
        assertEquals(UnreachableReason.NO_ANSWER, reason(wrapped(java.net.NoRouteToHostException("No route to host"))))
        assertEquals("connected, then slow", UnreachableReason.OTHER, reason(java.net.SocketTimeoutException("timeout")))
        assertEquals(UnreachableReason.OTHER, reason(java.io.IOException("unexpected end of stream")))
    }

    @Test fun aRealClosedPortReadsAsRefused() = kotlinx.coroutines.runBlocking<Unit> {
        val port = java.net.ServerSocket(0).use { it.localPort }
        val error = probe(GxClient(MachineAddress("127.0.0.1", port), { null })).error
        assertEquals(UnreachableReason.REFUSED, (error as GxError.Unreachable).reason)
    }

    @Test fun credentialRejectedIsRead() {
        assertTrue(refused(Fixture.API_KEY_REJECTED).credentialRejected)
    }

    @Test fun hostCheck421() {
        val r = refused(Fixture.HOST_NOT_ALLOWED)
        assertEquals(RefusalCode.HOST_NOT_ALLOWED, r.code)
        assertTrue(r.serverMessage.startsWith("Refused: this Guaardvark does not answer to the name"))
    }

    @Test fun crossSite403() {
        assertEquals(RefusalCode.CROSS_SITE_REQUEST, refused(Fixture.CROSS_SITE).code)
    }

    @Test fun signInRefusals() {
        val noKey = refused(Fixture.SIGN_IN_NO_KEY)
        assertEquals(RefusalCode.NO_KEY, noKey.code)
        assertFalse(noKey.code.keyHelps)
        val wrong = refused(Fixture.SIGN_IN_WRONG_KEY)
        assertEquals(RefusalCode.WRONG_KEY, wrong.code)
        assertEquals("That is not this install's API key.", wrong.serverMessage)
    }

    @Test fun notFoundMeansTheMachineLacksTheRoute() {
        val e = RefusalParser.parse(404, "<html>Not Found</html>", "/api/gpu/memory/status")
        assertTrue(e is GxError.NotFound)
    }

    @Test fun otherErrorsKeepTheirText() {
        val e = RefusalParser.parse(500, """{"error": "Server error fetching documents", "details": "x"}""", "/api/docs/")
        assertTrue(e is GxError.Server)
        assertEquals("Server error fetching documents", (e as GxError.Server).serverMessage)
        val nested = RefusalParser.parse(400, """{"error": {"code": "bad", "message": "Bad thing"}}""", "/x")
        assertEquals("Bad thing", (nested as GxError.Server).serverMessage)
    }
}
