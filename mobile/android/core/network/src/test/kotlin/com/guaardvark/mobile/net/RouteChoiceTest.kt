package com.guaardvark.mobile.net

import okhttp3.HttpUrl
import okhttp3.HttpUrl.Companion.toHttpUrl
import okhttp3.OkHttpClient
import okhttp3.Request
import okhttp3.mockwebserver.MockResponse
import okhttp3.mockwebserver.MockWebServer
import org.junit.After
import org.junit.Assert.assertEquals
import org.junit.Assert.assertFalse
import org.junit.Assert.assertNull
import org.junit.Assert.assertTrue
import org.junit.Assert.fail
import org.junit.Test
import java.io.IOException
import java.net.ConnectException
import java.net.ServerSocket
import java.net.SocketTimeoutException
import java.net.UnknownHostException
import java.util.concurrent.Executor

/** Example names are made under the same domain the app checks for. */
private const val TS = PairingInvite.TAILNET_DOMAIN

/** Which address a paired machine is reached at: home network when it answers, Tailscale otherwise. */
class RouteChoiceTest {
    private val lan = "http://10.42.0.1:8211/".toHttpUrl()
    private val lan2 = "http://192.168.1.111:8211/".toHttpUrl()
    private val remote = "https://box.tail1234.$TS/".toHttpUrl()
    private val inline = Executor { it.run() }
    private val servers = mutableListOf<MockWebServer>()

    @After fun stop() = servers.forEach { it.shutdown() }

    @Test fun startsAtHome() {
        val c = RouteChooser(listOf(lan, remote), answers = { false }, background = inline)
        assertEquals(0, c.current())
    }

    @Test fun movesToTheNextAddressWhenHomeDoesNotAnswer() {
        val c = RouteChooser(listOf(lan, lan2, remote), answers = { false }, background = inline)
        assertEquals(1, c.next(0, setOf(0)))
        assertEquals(2, c.next(1, setOf(0, 1)))
        assertNull(c.next(2, setOf(0, 1, 2)))
        c.worked(2)
        assertEquals(2, c.current())
    }

    @Test fun staysOnTailscaleWhileHomeIsStillAway() {
        var now = 0L
        var asked = 0
        val c = RouteChooser(listOf(lan, remote), answers = { asked++; false }, background = inline, nanoTime = { now }, recheckAfterNanos = 30)
        c.worked(1)
        assertEquals(1, c.current())
        assertEquals("not rechecked before the interval", 0, asked)
        now = 31
        assertEquals(1, c.current())
        assertEquals(1, asked)
        assertEquals(1, c.current())
        assertEquals("the failed recheck starts a new interval", 1, asked)
    }

    @Test fun returnsHomeOnceHomeAnswersAgain() {
        var now = 0L
        var home = false
        val asked = mutableListOf<HttpUrl>()
        val c = RouteChooser(listOf(lan, remote), answers = { asked += it; home }, background = inline, nanoTime = { now }, recheckAfterNanos = 30)
        c.worked(1)
        home = true
        now = 31
        c.current()
        assertEquals(0, c.current())
        assertEquals("only earlier addresses are rechecked", listOf(lan), asked)
    }

    @Test fun aNetworkChangeRechecksAtOnce() {
        var home = false
        val c = RouteChooser(listOf(lan, remote), answers = { home }, background = inline)
        c.networkChanged()
        assertEquals(0, c.current())
        c.worked(1)
        home = true
        c.networkChanged()
        assertEquals(0, c.current())
    }

    @Test fun onlyFailuresBeforeConnectingMoveOn() {
        assertTrue(RouteInterceptor.neverConnected(ConnectException("Failed to connect to /10.42.0.1:8211")))
        assertTrue(RouteInterceptor.neverConnected(UnknownHostException("box.tail1234.$TS")))
        assertTrue(RouteInterceptor.neverConnected(SocketTimeoutException("failed to connect to /10.42.0.1 (port 8211) after 2500ms")))
        assertTrue(RouteInterceptor.neverConnected(HomeNetworkOnlyException("box.tail1234.$TS", null)))
        assertFalse(RouteInterceptor.neverConnected(SocketTimeoutException("Read timed out")))
        assertFalse(RouteInterceptor.neverConnected(IOException("unexpected end of stream")))
    }

    private fun server(body: String) = MockWebServer().also {
        it.enqueue(MockResponse().setBody(body)); it.enqueue(MockResponse().setBody(body)); it.start(); servers += it
    }

    private fun deadBase(): HttpUrl {
        val port = ServerSocket(0).use { it.localPort }
        return "http://127.0.0.1:$port/".toHttpUrl()
    }

    @Test fun aRequestWrittenForHomeIsSentToTheAddressThatAnswers() {
        val away = server("from the second address")
        val chooser = RouteChooser(listOf(deadBase(), away.url("/")), answers = { false }, background = inline)
        val http = OkHttpClient.Builder()
            .addInterceptor(ApiKeyInterceptor(chooser.bases[0].host, { "gvp_token" }))
            .addInterceptor(RouteInterceptor(chooser)).build()
        val written = chooser.bases[0].resolve("api/version?x=1")!!
        http.newCall(Request.Builder().url(written).build()).execute().use { r ->
            assertEquals("from the second address", r.body.string())
        }
        val got = away.takeRequest()
        assertEquals("/api/version?x=1", got.path)
        assertEquals("gvp_token", got.getHeader("X-API-Key"))
        assertEquals(1, chooser.current())
        // The next request goes straight there.
        http.newCall(Request.Builder().url(written).build()).execute().close()
        assertEquals(2, away.requestCount)
    }

    @Test fun homeIsUsedWhenItAnswers() {
        val home = server("from home")
        val away = server("from away")
        val chooser = RouteChooser(listOf(home.url("/"), away.url("/")), answers = { true }, background = inline)
        val http = OkHttpClient.Builder().addInterceptor(RouteInterceptor(chooser)).build()
        http.newCall(Request.Builder().url(home.url("/api/version")).build()).execute().use { r ->
            assertEquals("from home", r.body.string())
        }
        assertEquals(0, away.requestCount)
    }

    @Test fun requestsToOtherHostsAreLeftAlone() {
        val other = server("elsewhere")
        val chooser = RouteChooser(listOf(deadBase(), deadBase()), answers = { false }, background = inline)
        val http = OkHttpClient.Builder().addInterceptor(RouteInterceptor(chooser)).build()
        http.newCall(Request.Builder().url(other.url("/picture.png")).build()).execute().use { r ->
            assertEquals("elsewhere", r.body.string())
        }
    }

    @Test fun whenNothingAnswersTheFailureIsThrown() {
        val chooser = RouteChooser(listOf(deadBase(), deadBase()), answers = { false }, background = inline)
        val http = OkHttpClient.Builder().addInterceptor(RouteInterceptor(chooser)).build()
        try {
            http.newCall(Request.Builder().url(chooser.bases[0]).build()).execute()
            fail("expected a connection failure")
        } catch (e: IOException) {
            assertTrue(RouteInterceptor.neverConnected(e))
        }
    }
}
