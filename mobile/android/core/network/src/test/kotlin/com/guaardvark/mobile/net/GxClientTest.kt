package com.guaardvark.mobile.net

import kotlinx.coroutines.test.runTest
import okhttp3.Dns
import okhttp3.mockwebserver.Dispatcher
import okhttp3.mockwebserver.MockResponse
import okhttp3.mockwebserver.MockWebServer
import okhttp3.mockwebserver.RecordedRequest
import org.junit.After
import org.junit.Assert.assertEquals
import org.junit.Assert.assertFalse
import org.junit.Assert.assertNull
import org.junit.Assert.assertTrue
import org.junit.Assert.fail
import org.junit.Before
import org.junit.Test
import java.net.InetAddress

/** The fake server answers with fixtures copied from the backend's route code. */
class GxClientTest {
    private val server = MockWebServer()
    private val routes = mutableMapOf<String, Fixture>()
    private var setCookieOnSignIn = true

    @Before fun start() {
        server.dispatcher = object : Dispatcher() {
            override fun dispatch(request: RecordedRequest): MockResponse {
                val key = "${request.method} ${request.requestUrl!!.encodedPath}"
                val f = routes[key] ?: return MockResponse().setResponseCode(404).setBody("<h1>Not Found</h1>")
                val r = MockResponse().setResponseCode(f.status).setHeader("Content-Type", "application/json").setBody(f.body)
                if (key == "POST /api/auth/session" && f.status == 200 && setCookieOnSignIn) {
                    r.addHeader("Set-Cookie", Fixture.SESSION_SET_COOKIE)
                }
                return r
            }
        }
        server.start(InetAddress.getByName("127.0.0.1"), 0)
    }

    @After fun stop() = server.shutdown()

    private fun client(key: String? = null, dns: Dns = HomeNetworkDns()) =
        GxClient(MachineAddress(server.hostName, server.port, server.port), { key }, dns = dns)

    @Test fun versionAndStatusParse() = runTest {
        routes["GET /api/version"] = Fixture.VERSION
        routes["GET /api/auth/status"] = Fixture.AUTH_NO_KEY
        val c = client()
        assertEquals("3.4.2", c.call("/api/version") { version() }.version)
        val s = c.call("/api/auth/status") { authStatus() }
        assertFalse(s.keyRequired)
        assertEquals("guaardvark-host", s.machine)
        assertEquals(14, s.protected.size)
    }

    @Test fun keyHeaderOnlyWhenSavedAndNeverOriginOrFetchMetadata() = runTest {
        routes["GET /api/version"] = Fixture.VERSION
        client().call("/api/version") { version() }
        val noKey = server.takeRequest()
        assertNull(noKey.getHeader("X-API-Key"))
        client("k-123").call("/api/version") { version() }
        val withKey = server.takeRequest()
        assertEquals("k-123", withKey.getHeader("X-API-Key"))
        for (r in listOf(noKey, withKey)) {
            assertNull(r.getHeader("Origin"))
            assertTrue(r.headers.names().none { it.startsWith("Sec-Fetch", ignoreCase = true) })
            assertTrue("key never in the URL", !r.requestUrl.toString().contains("k-123"))
        }
    }

    @Test fun signInKeepsTheCookieAndSendsItAfterwards() = runTest {
        routes["POST /api/auth/session"] = Fixture.SESSION_OK
        routes["GET /api/auth/status"] = Fixture.AUTH_KEY_OK
        val c = client("k-123")
        val setCookies = c.signIn()
        assertEquals(1, setCookies.size)
        val signIn = server.takeRequest()
        assertEquals("""{"key":"k-123"}""", signIn.body.readUtf8())
        assertEquals("application/json; charset=utf-8", signIn.getHeader("Content-Type"))
        c.call("/api/auth/status") { authStatus() }
        val next = server.takeRequest()
        assertEquals("guaardvark_session_0123456789=abc_token", next.getHeader("Cookie"))
    }

    @Test fun keyGoesOnlyToTheSavedMachine() = runTest {
        routes["GET /api/version"] = Fixture.VERSION
        val c = client("k-123")
        val elsewhere = if (server.hostName == "127.0.0.1") "localhost" else "127.0.0.1"
        c.http.newCall(okhttp3.Request.Builder().url("http://$elsewhere:${server.port}/api/version").build()).execute().close()
        assertNull(server.takeRequest().getHeader("X-API-Key"))
        c.call("/api/version") { version() }
        assertEquals("k-123", server.takeRequest().getHeader("X-API-Key"))
    }

    @Test fun signInWithoutKeySendsNothing() = runTest {
        assertTrue(client(null).signIn().isEmpty())
        assertEquals(0, server.requestCount)
    }

    @Test fun signInRefusalsAreTyped() = runTest {
        routes["POST /api/auth/session"] = Fixture.SIGN_IN_NO_KEY
        try { client("k").signIn(); fail() } catch (e: GxError.Refused) { assertEquals(RefusalCode.NO_KEY, e.code) }
        routes["POST /api/auth/session"] = Fixture.SIGN_IN_WRONG_KEY
        try { client("k").signIn(); fail() } catch (e: GxError.Refused) {
            assertEquals(RefusalCode.WRONG_KEY, e.code)
            assertEquals(401, e.status)
        }
    }

    @Test fun refusalCarriesBackendText() = runTest {
        routes["GET /api/jobs/"] = Fixture.API_KEY_REQUIRED
        try {
            client().call("/api/jobs/") { jobs() }
            fail()
        } catch (e: GxError.Refused) {
            assertEquals(RefusalCode.API_KEY_REQUIRED, e.code)
            assertTrue(e.serverMessage.startsWith("This action needs guaardvark-host's API key."))
        }
    }

    @Test fun missingRouteIsNotFound() = runTest {
        try {
            client().call("/api/gpu/memory/status") { gpuMemoryStatus() }
            fail()
        } catch (e: GxError.NotFound) {
            assertEquals("/api/gpu/memory/status", e.path)
        }
    }

    @Test fun nameResolvingToPublicAddressIsRefusedBeforeAnyRequest() = runTest {
        val dns = HomeNetworkDns(Dns { host ->
            if (host == "public.example") listOf(InetAddress.getByName("93.184.216.34"))
            else listOf(InetAddress.getByName("127.0.0.1"))
        })
        val c = GxClient(MachineAddress("public.example", server.port, server.port), { null }, dns = dns)
        try {
            c.call("/api/version") { version() }
            fail()
        } catch (e: GxError.HomeNetworkOnly) {
            assertTrue(e.message!!.contains("home network"))
        }
        assertEquals(0, server.requestCount)
        routes["GET /api/version"] = Fixture.VERSION
        val named = GxClient(MachineAddress("box.local", server.port, server.port), { null }, dns = dns)
        assertEquals("3.4.2", named.call("/api/version") { version() }.version)
    }

    @Test fun jobsAndDocumentsParse() = runTest {
        routes["GET /api/jobs/"] = Fixture.JOBS
        routes["GET /api/docs/"] = Fixture.DOCUMENTS
        val c = client()
        val j = c.call("/api/jobs/") { jobs(5) }
        assertEquals("running", j.jobs.single().status)
        assertEquals(42.0, j.jobs.single().progress!!, 0.0)
        assertEquals(1, c.call("/api/docs/") { documents(1, 5) }.total)
    }

    @Test fun debugLoggingRedactsKeyAndCookies() = runTest {
        routes["POST /api/auth/session"] = Fixture.SESSION_OK
        routes["GET /api/version"] = Fixture.VERSION
        val lines = mutableListOf<String>()
        val c = GxClient(MachineAddress(server.hostName, server.port, server.port), { "secret-key" }, debugLog = { lines += it })
        c.signIn()
        c.call("/api/version") { version() }
        val log = lines.joinToString("\n")
        assertTrue(log.contains("X-API-Key: ██"))
        assertTrue(log.contains("Set-Cookie: ██"))
        assertTrue(log.contains("Cookie: ██"))
        assertFalse(log.contains("secret-key"))
        assertFalse(log.contains("abc_token"))
    }

    @Test fun noLoggingWithoutDebugSink() {
        val c = client("k")
        assertTrue(c.http.networkInterceptors.isEmpty())
    }

    /**
     * Every client a machine's requests go through gives up eventually: connecting, each read and
     * each write have a limit, the long-work client included, and none of them takes a proxy.
     */
    @Test fun everyClientHasBoundedTimeoutsAndNoProxy() {
        val c = client("k")
        assertEquals(8_000, c.http.connectTimeoutMillis)
        assertEquals(30_000, c.http.readTimeoutMillis)
        assertEquals(30_000, c.http.writeTimeoutMillis)
        assertTrue(c.http.retryOnConnectionFailure)
        assertFalse("work-starting calls go out once", c.httpOnce.retryOnConnectionFailure)
        assertEquals(c.http.connectTimeoutMillis, c.httpOnce.connectTimeoutMillis)
        val long = c.httpOnceLong
        assertFalse(long.retryOnConnectionFailure)
        assertEquals(GxClient.LONG_WAIT_MINUTES * 60_000, long.readTimeoutMillis.toLong())
        assertTrue("the long-work client is not unlimited", long.readTimeoutMillis > 0)
        for (h in listOf(c.http, c.httpOnce, long)) {
            assertEquals(java.net.Proxy.NO_PROXY, h.proxy)
            assertTrue(h.socketFactory is HomeNetworkSocketFactory)
            assertTrue(h.dns is HomeNetworkDns)
            assertTrue(h.connectTimeoutMillis > 0 && h.writeTimeoutMillis > 0)
        }
    }

    /** A long call that never answers ends at its read timeout instead of holding its thread. */
    @Test fun aSilentMachineEndsTheCallAtTheReadTimeout() = runTest {
        server.dispatcher = object : Dispatcher() {
            override fun dispatch(request: RecordedRequest): MockResponse =
                MockResponse().setHeader("Content-Type", "application/json").setBody("{}")
                    .setHeadersDelay(5, java.util.concurrent.TimeUnit.SECONDS)
        }
        val quick = client().http.newBuilder().readTimeout(300, java.util.concurrent.TimeUnit.MILLISECONDS).build()
        val started = System.nanoTime()
        val error = runCatching {
            quick.newCall(okhttp3.Request.Builder().url(server.url("/api/version")).build()).execute().close()
        }.exceptionOrNull()
        assertTrue("timed out, got $error", error is java.net.SocketTimeoutException || error?.cause is java.net.SocketTimeoutException)
        assertTrue((System.nanoTime() - started) / 1_000_000 < 4_000)
        assertTrue(GxError.from(error!!) is GxError.Unreachable)
    }
}
