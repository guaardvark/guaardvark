package com.guaardvark.mobile.net

import kotlinx.coroutines.test.runTest
import okhttp3.OkHttpClient
import okhttp3.mockwebserver.MockResponse
import okhttp3.mockwebserver.MockWebServer
import org.junit.After
import org.junit.Assert.assertEquals
import org.junit.Assert.assertTrue
import org.junit.Assert.fail
import org.junit.Before
import org.junit.Test
import java.net.InetAddress
import java.net.ServerSocket

/** Example names are made under the same domain the app checks for. */
private const val TS = PairingInvite.TAILNET_DOMAIN

/** The answers are the ones gvremote/proxy.py and gvremote/store.py send. */
class PairingApiTest {
    private val server = MockWebServer()
    private val plain = OkHttpClient()

    @Before fun start() = server.start(InetAddress.getByName("127.0.0.1"), 0)
    @After fun stop() = server.shutdown()

    private fun here() = MachineAddress("127.0.0.1", server.port)
    private fun nowhere() = MachineAddress("127.0.0.1", ServerSocket(0).use { it.localPort })

    @Test fun redeemSendsTheCodeAndKeepsTheToken() = runTest {
        server.enqueue(MockResponse().setBody("""{"token": "gvp_abc", "phone_id": "a5918561f9ae", "name": "Galaxy S22", "machine": "box"}"""))
        val invite = PairingInvite("the-code", "box", listOf(nowhere(), here()), MachineAddress("box.tail1234.$TS", 443, https = true))
        val pairing = PairingApi.redeem(invite, "Galaxy S22") { plain }
        assertEquals("gvp_abc", pairing.token)
        assertEquals("box", pairing.machineName)
        assertEquals("the address that answered leads, Tailscale stays last",
            listOf(invite.lan[1], invite.lan[0], invite.remote), pairing.addresses)
        val sent = server.takeRequest()
        assertEquals("/api/remote-access/phone/redeem", sent.path)
        assertEquals("""{"code":"the-code","device_name":"Galaxy S22"}""", sent.body.readUtf8())
        assertEquals(null, sent.getHeader("X-API-Key"))
    }

    @Test fun aSpentCodeIsSaidInTheMachinesWords() = runTest {
        val words = "This code has already been used. Show a new QR code on your machine and scan that one."
        server.enqueue(MockResponse().setResponseCode(400).setBody("""{"error": "$words", "code": "code_used", "machine": "box"}"""))
        try {
            PairingApi.redeem(PairingInvite("c", "box", listOf(here(), here()), null), "Phone") { plain }
            fail("expected a refusal")
        } catch (e: GxError.Server) {
            assertEquals(words, e.serverMessage)
            assertEquals("code_used", e.code)
        }
        assertEquals("a refusal is final: the second address is not asked", 1, server.requestCount)
    }

    @Test fun noAnswerAnywhereIsUnreachable() = runTest {
        try {
            PairingApi.redeem(PairingInvite("c", "box", listOf(nowhere(), nowhere()), null), "Phone") { plain }
            fail("expected unreachable")
        } catch (e: GxError.Unreachable) {
            assertTrue(e.message!!.isNotEmpty())
        }
    }

    @Test fun routesAndForgetGoOutWithTheToken() = runTest {
        server.enqueue(MockResponse().setBody(
            """{"phone_id": "a1", "name": "Phone", "machine": "box", "lan": ["https://10.42.0.1:8211", "http://10.42.0.2:8211", "https://8.8.8.8:1"], "fingerprint": "x", "remote": "https://box.tail1234.$TS"}"""))
        server.enqueue(MockResponse().setBody("""{"forgotten": true}"""))
        val client = GxClient(here(), { "gvp_abc" })
        val routes = PairingApi.routes(client)
        assertEquals(listOf(MachineAddress("10.42.0.1", 8211, https = true)), routes.lan)
        assertEquals("box.tail1234.$TS", routes.remote!!.host)
        // "x" is not a certificate fingerprint (32 bytes in base64url), so none is kept.
        assertEquals(null, routes.pin)
        PairingApi.forget(client)
        assertEquals("gvp_abc", server.takeRequest().getHeader("X-API-Key"))
        val forget = server.takeRequest()
        assertEquals("POST /api/remote-access/phone/forget", "${forget.method} ${forget.path}")
        assertEquals("gvp_abc", forget.getHeader("X-API-Key"))
    }
}
