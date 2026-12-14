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
