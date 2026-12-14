package com.guaardvark.mobile.net

import kotlinx.coroutines.test.runTest
import okhttp3.mockwebserver.Dispatcher
import okhttp3.mockwebserver.MockResponse
import okhttp3.mockwebserver.MockWebServer
import okhttp3.mockwebserver.RecordedRequest
import org.junit.After
import org.junit.Assert.assertEquals
import org.junit.Assert.assertFalse
import org.junit.Assert.assertNull
import org.junit.Assert.assertTrue
import org.junit.Test
import java.net.InetAddress

class ProbeTest {
    private val server = MockWebServer()
    private val routes = mutableMapOf<String, Fixture>()

    private fun start() {
        server.dispatcher = object : Dispatcher() {
            override fun dispatch(request: RecordedRequest): MockResponse {
                val f = routes[request.requestUrl!!.encodedPath] ?: return MockResponse().setResponseCode(404)
                return MockResponse().setResponseCode(f.status).setBody(f.body)
            }
        }
        server.start(InetAddress.getByName("127.0.0.1"), 0)
    }

    @After fun stop() = server.shutdown()

    private fun client(key: String?) = GxClient(MachineAddress(server.hostName, server.port), { key })

    @Test fun fullProbe() = runTest {
        routes["/api/version"] = Fixture.VERSION
        routes["/api/auth/status"] = Fixture.AUTH_KEY_OK
        routes["/api/gpu/memory/status"] = Fixture.GPU
        start()
        val p = probe(client("k"))
        assertTrue(p.reachable)
        assertEquals("3.4.2", p.version)
        assertTrue(p.keySaved)
        assertTrue(p.auth!!.keyOk)
        assertTrue(p.auth!!.canRunProtected)
        assertEquals("NVIDIA GeForce RTX 3090", p.gpu!!.vram!!.gpuName)
        assertNull(p.error)
    }

    @Test fun gpuUnknownWhenNotQueriedOrMissing() = runTest {
        routes["/api/version"] = Fixture.VERSION
        routes["/api/auth/status"] = Fixture.AUTH_NO_KEY
        start()
        val p = probe(client(null))
        assertTrue(p.gpuError is GxError.NotFound)
        assertNull(p.error)
        routes["/api/gpu/memory/status"] = Fixture.GPU_UNQUERIED
        assertFalse(probe(client(null)).gpu!!.vram!!.queried)
    }

    @Test fun olderMachineWithoutAuthStatusNeedsUpdate() = runTest {
        routes["/api/version"] = Fixture.VERSION
        start()
        val p = probe(client(null))
        assertTrue(p.needsUpdate)
    }

    @Test fun unreachable() = runTest {
        start()
        val port = server.port
        server.shutdown()
        val p = probe(GxClient(MachineAddress("127.0.0.1", port), { null }))
        assertFalse(p.reachable)
        assertTrue(p.error is GxError.Unreachable)
    }

    @Test fun versionCompare() {
        assertTrue(compareVersions("3.10.0", "3.9.1") > 0)
        assertTrue(compareVersions("v3.4.2", "3.4.2") == 0)
        assertTrue(NativeScreen.MACHINES.machineIsOlder("3.4.1"))
        assertFalse(NativeScreen.MACHINES.machineIsOlder("3.4.2"))
    }
}
