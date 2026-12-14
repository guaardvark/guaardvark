package com.guaardvark.mobile.net

import kotlinx.coroutines.test.runTest
import okhttp3.HttpUrl.Companion.toHttpUrl
import okhttp3.OkHttpClient
import okhttp3.Request
import okhttp3.mockwebserver.MockResponse
import okhttp3.mockwebserver.MockWebServer
import okhttp3.tls.HandshakeCertificates
import okhttp3.tls.HeldCertificate
import org.junit.After
import org.junit.Assert.assertEquals
import org.junit.Assert.assertFalse
import org.junit.Assert.assertTrue
import org.junit.Assert.fail
import org.junit.Test
import java.lang.reflect.Proxy
import java.net.InetAddress
import java.security.cert.Certificate
import java.util.concurrent.Executor
import javax.net.ssl.SSLException
import javax.net.ssl.SSLSession

/** A paired machine's home-network address must show the certificate from its QR code, and only there. */
class PinnedTlsTest {
    private val machine = HeldCertificate.Builder().commonName("Guaardvark Remote Access (box)").build()
    private val impostor = HeldCertificate.Builder().commonName("Guaardvark Remote Access (box)").build()
    private val servers = mutableListOf<MockWebServer>()

    @After fun stop() = servers.forEach { it.shutdown() }

    private fun server(shows: HeldCertificate?, body: String = "ok") = MockWebServer().also {
        if (shows != null) it.useHttps(HandshakeCertificates.Builder().heldCertificate(shows).build().sslSocketFactory(), false)
        repeat(3) { _ -> it.enqueue(MockResponse().setBody(body)) }
        it.start(InetAddress.getByName("127.0.0.1"), 0)
        servers += it
    }

    private fun pinnedTo(cert: HeldCertificate) = PinnedTls(PinnedTls.fingerprint(cert.certificate))

    private fun get(client: OkHttpClient, url: String): String =
        client.newCall(Request.Builder().url(url).build()).execute().use { it.body.string() }

    @Test fun thePinnedCertificateIsAcceptedAtAHomeAddress() {
        val s = server(machine, "from the machine")
        val client = pinnedTo(machine).applyTo(OkHttpClient.Builder()).build()
        assertEquals("from the machine", get(client, "https://127.0.0.1:${s.port}/api/version"))
    }

    @Test fun anotherCertificateAtTheSameAddressIsRefusedBeforeAnythingIsSent() {
        val s = server(impostor)
        val client = pinnedTo(machine).applyTo(OkHttpClient.Builder()).build()
        try {
            get(client, "https://127.0.0.1:${s.port}/api/version")
            fail("expected a refusal")
        } catch (e: SSLException) {
            assertEquals("no request reached the impostor", 0, s.requestCount)
        }
    }

    @Test fun thePinnedCertificateProvesNothingUnderAnotherName() {
        val s = server(machine)
        // The name resolves here, not through the host's own lookup: on some hosts "localhost" is
        // ::1 first, where nothing listens, and the connection would fail before TLS is reached.
        val loopback = InetAddress.getByAddress("localhost", byteArrayOf(127, 0, 0, 1))
        val client = pinnedTo(machine).applyTo(OkHttpClient.Builder()).dns { listOf(loopback) }.build()
        try {
            get(client, "https://localhost:${s.port}/api/version")
            fail("expected a refusal")
        } catch (e: SSLException) {
            assertEquals(0, s.requestCount)
        }
    }

    @Test fun withoutAPinASelfSignedCertificateIsRefused() {
        val s = server(machine)
        try {
            get(OkHttpClient(), "https://127.0.0.1:${s.port}/")
            fail("expected a refusal")
        } catch (e: SSLException) {
            assertEquals(0, s.requestCount)
        }
    }

    private fun sessionShowing(vararg certs: Certificate): SSLSession =
        Proxy.newProxyInstance(javaClass.classLoader, arrayOf(SSLSession::class.java)) { _, method, _ ->
            if (method.name == "getPeerCertificates") certs else null
        } as SSLSession

    @Test fun aHomeAddressNeedsThePinWhateverElseVouchesForIt() {
        val verifier = pinnedTo(machine).hostnameVerifier
        for (host in listOf("10.42.0.1", "192.168.1.111", "172.16.3.4", "127.0.0.1")) {
            assertTrue(host, verifier.verify(host, sessionShowing(machine.certificate)))
            // Reached only when the trust manager let the certificate through, as a system authority would.
            assertFalse(host, verifier.verify(host, sessionShowing(impostor.certificate)))
            assertFalse(host, verifier.verify(host, sessionShowing()))
        }
    }

    @Test fun fingerprintsAreRecognised() {
        val fp = PinnedTls.fingerprint(machine.certificate)
        assertEquals(43, fp.length)
        assertTrue(PinnedTls.isFingerprint(fp))
        for (bad in listOf("", "abc", fp.dropLast(1), fp + "A", fp.replaceRange(0, 1, "*"))) assertFalse(bad, PinnedTls.isFingerprint(bad))
        assertTrue(pinnedTo(machine).matches(machine.certificate))
        assertFalse(pinnedTo(machine).matches(impostor.certificate))
        assertFalse(pinnedTo(machine).matches(null))
    }

    @Test fun aRefusalReachesTheAppAsUntrusted() = runTest {
        val s = server(impostor)
        val client = GxClient(MachineAddress("127.0.0.1", s.port, https = true), { "gvp_token" }, pinned = pinnedTo(machine))
        try {
            client.call("/api/version") { version() }
            fail("expected a refusal")
        } catch (e: GxError.Untrusted) {
            assertEquals(0, s.requestCount)
        }
    }

    @Test fun anImpostorAtTheHomeAddressDoesNotStopTheNextAddress() {
        val wrong = server(impostor)
        val right = server(machine, "from the machine")
        val chooser = RouteChooser(
            listOf("https://127.0.0.1:${wrong.port}/".toHttpUrl(), "https://127.0.0.1:${right.port}/".toHttpUrl()),
            answers = { false }, background = Executor { it.run() },
        )
        val client = pinnedTo(machine).applyTo(
            OkHttpClient.Builder().addInterceptor(ApiKeyInterceptor("127.0.0.1", { "gvp_token" })).addInterceptor(RouteInterceptor(chooser))
        ).build()
        assertEquals("from the machine", get(client, "https://127.0.0.1:${wrong.port}/api/version"))
        assertEquals("the token went only to the machine", 0, wrong.requestCount)
        assertEquals("gvp_token", right.takeRequest().getHeader("X-API-Key"))
    }

    @Test fun theDemoTakesNoPinAndNoRoutes() {
        val demo = com.guaardvark.mobile.demo.DemoMachine(com.guaardvark.mobile.demo.DemoAssets { null })
        val address = MachineAddress("127.0.0.1")
        try {
            GxClient(address, { null }, demo = demo, pinned = pinnedTo(machine))
            fail("a demo client must not be built with a pinned certificate")
        } catch (e: IllegalArgumentException) {
            // expected
        }
        try {
            GxClient(address, { null }, demo = demo, routes = RouteChooser(listOf(address.apiBase, address.apiBase)))
            fail("a demo client must not be built with routes")
        } catch (e: IllegalArgumentException) {
            // expected
        }
    }
}
