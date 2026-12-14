package com.guaardvark.mobile.net

import okhttp3.Cache
import okhttp3.Request
import okhttp3.mockwebserver.Dispatcher
import okhttp3.mockwebserver.MockResponse
import okhttp3.mockwebserver.MockWebServer
import okhttp3.mockwebserver.RecordedRequest
import org.junit.After
import org.junit.Assert.assertEquals
import org.junit.Assert.assertFalse
import org.junit.Assert.assertNotEquals
import org.junit.Assert.assertNull
import org.junit.Assert.assertTrue
import org.junit.Before
import org.junit.Test
import java.io.File
import java.net.InetAddress
import java.nio.file.Files

/**
 * The fake server answers as backend/api/files_api.py does:
 * download_document (send_file conditional=True: ETag, 304 on If-None-Match,
 * then Cache-Control "no-cache, must-revalidate"), get_thumbnail with size and v
 * (conditional=True, max_age one week), and backend/api/auth_api.py:sign_in
 * (Set-Cookie guaardvark_session_…).
 */
class CachePolicyTest {
    private val server = MockWebServer()
    private val etag = "\"1730000000.0-2048-123456\""
    private val dirs = mutableListOf<File>()

    @Before fun start() {
        server.dispatcher = object : Dispatcher() {
            override fun dispatch(request: RecordedRequest): MockResponse {
                val path = request.requestUrl!!.encodedPath
                return when {
                    path.matches(Regex("/api/files/document/\\d+/download")) ->
                        if (request.getHeader("If-None-Match") == etag) MockResponse().setResponseCode(304).setHeader("ETag", etag)
                            .setHeader("Cache-Control", "no-cache, must-revalidate")
                        else MockResponse().setHeader("ETag", etag).setHeader("Cache-Control", "no-cache, must-revalidate")
                            .setHeader("Content-Type", "image/png").setBody("PNGBYTES")
                    path == "/api/files/thumbnail" -> MockResponse().setHeader("ETag", etag).setHeader("Cache-Control", "public, max-age=604800")
                        .setHeader("Content-Type", "image/webp").setBody("WEBP")
                    path == "/api/auth/status" -> MockResponse().setHeader("Cache-Control", "public, max-age=600")
                        .setHeader("Content-Type", "application/json").setBody("""{"key_required":true,"key_ok":true}""")
                    path == "/api/files/browse" -> MockResponse().setHeader("Cache-Control", "public, max-age=600")
                        .setHeader("ETag", etag).setHeader("Content-Type", "application/json").setBody("""{"success":true,"data":{}}""")
                    else -> MockResponse().setResponseCode(404)
                }
            }
        }
        server.start(InetAddress.getByName("127.0.0.1"), 0)
    }

    @After fun stop() {
        server.shutdown()
        dirs.forEach { it.deleteRecursively() }
    }

    private fun cacheDir(): File = Files.createTempDirectory("gxhttp").toFile().also { dirs += it }

    private fun client(cache: Cache, key: String? = "secret-api-key-123") =
        GxClient(MachineAddress(server.hostName, server.port, server.port), { key }, cache = cache)

    private fun get(c: GxClient, path: String): okhttp3.Response =
        c.http.newCall(Request.Builder().url(c.resolve(path)).build()).execute()

    @Test fun keysCarryTheMachine() {
        val url = "http://192.168.1.20:5000/api/files/thumbnail?document_id=4&size=320&v=1"
        assertNotEquals(CacheKeys.image("machine-a", url), CacheKeys.image("machine-b", url))
        assertTrue(CacheKeys.belongsTo(CacheKeys.image("machine-a", url), "machine-a"))
        assertFalse(CacheKeys.belongsTo(CacheKeys.image("machine-a", url), "machine-b"))
        // An id that is a prefix of another id does not claim the other's keys.
        assertFalse(CacheKeys.belongsTo(CacheKeys.image("machine-ab", url), "machine-a"))
        val dl = "http://192.168.1.20:5000/api/files/document/4/download"
        assertNotEquals(CacheKeys.media("m", dl, "2026-10-01T10:00:00"), CacheKeys.media("m", dl, "2026-10-02T10:00:00"))
        assertNotEquals(CacheKeys.media("a", dl, "v"), CacheKeys.media("b", dl, "v"))
    }

    @Test fun downloadRevalidatesWithEtagAndIsServedFromCache() {
        val c = client(Cache(cacheDir(), 10L * 1024 * 1024))
        get(c, "api/files/document/4/download").use { assertEquals("PNGBYTES", it.body.string()) }
        get(c, "api/files/document/4/download").use { r ->
            assertEquals("PNGBYTES", r.body.string())
            assertEquals(304, r.networkResponse?.code)
            assertTrue(r.cacheResponse != null)
        }
        server.takeRequest()
        assertEquals(etag, server.takeRequest().getHeader("If-None-Match"))
    }

    @Test fun authAndListRoutesAreNeverStored() {
        val cache = Cache(cacheDir(), 10L * 1024 * 1024)
        val c = client(cache)
        repeat(2) { get(c, "api/auth/status").use { it.body.string() } }
        repeat(2) { get(c, "api/files/browse").use { it.body.string() } }
        assertEquals(4, server.requestCount)
        assertEquals(0, cache.writeSuccessCount())
    }

    @Test fun responseThatSetsACookieIsNotStored() {
        server.dispatcher = object : Dispatcher() {
            override fun dispatch(request: RecordedRequest) = MockResponse().setHeader("ETag", etag)
                .setHeader("Cache-Control", "public, max-age=600")
                .addHeader("Set-Cookie", "guaardvark_session_ab12=hmac; HttpOnly; SameSite=Strict; Path=/").setBody("X")
        }
        val cache = Cache(cacheDir(), 10L * 1024 * 1024)
        get(client(cache), "api/files/document/5/download").use { it.body.string() }
        assertEquals(0, cache.writeSuccessCount())
    }

    @Test fun varyOnACredentialIsNotStored() {
        server.dispatcher = object : Dispatcher() {
            override fun dispatch(request: RecordedRequest) = MockResponse().setHeader("ETag", etag)
                .setHeader("Cache-Control", "public, max-age=600").setHeader("Vary", "Origin, X-API-Key").setBody("X")
        }
        val cache = Cache(cacheDir(), 10L * 1024 * 1024)
        get(client(cache), "api/files/thumbnail?document_id=1&size=320&v=1").use { it.body.string() }
        assertEquals(0, cache.writeSuccessCount())
    }

    @Test fun nothingOnDiskHoldsTheKey() {
        val dir = cacheDir()
        val c = client(Cache(dir, 10L * 1024 * 1024), key = "secret-api-key-123")
        get(c, "api/files/document/4/download").use { it.body.string() }
        get(c, "api/files/thumbnail?document_id=4&size=320&v=1").use { it.body.string() }
        assertNull(server.takeRequest().getHeader("Cookie"))
        val files = dir.walkTopDown().filter { it.isFile }.toList()
        assertTrue(files.isNotEmpty())
        files.forEach { f -> assertFalse("${f.name} holds the key", String(f.readBytes(), Charsets.ISO_8859_1).contains("secret-api-key-123")) }
    }

    @Test fun twoMachinesKeepSeparateCaches() {
        val a = Cache(cacheDir(), 10L * 1024 * 1024)
        val b = Cache(cacheDir(), 10L * 1024 * 1024)
        get(client(a), "api/files/thumbnail?document_id=4&size=320&v=1").use { it.body.string() }
        // The same URL on another saved machine is fetched from the network, not from machine A's copy.
        get(client(b), "api/files/thumbnail?document_id=4&size=320&v=1").use { r ->
            r.body.string()
            assertNull(r.cacheResponse)
        }
        assertEquals(2, server.requestCount)
    }
}
