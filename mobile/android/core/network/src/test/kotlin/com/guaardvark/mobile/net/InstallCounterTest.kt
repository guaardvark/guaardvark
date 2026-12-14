package com.guaardvark.mobile.net

import kotlinx.coroutines.test.runTest
import kotlinx.serialization.json.JsonObject
import kotlinx.serialization.json.JsonPrimitive
import kotlinx.serialization.json.jsonObject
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

/** /api/settings/install_counter (settings_api.py, services/install_counter.py) through SettingsApi, against fixtures/settings. */
class InstallCounterTest {
    private val server = MockWebServer()
    private val routes = mutableMapOf<String, MockResponse>()
    private fun fx(n: String) = InstallCounterTest::class.java.getResource("/fixtures/$n")!!.readText()
    private fun json(code: Int, n: String) = MockResponse().setResponseCode(code).setHeader("Content-Type", "application/json").setBody(fx(n))

    @Before fun start() {
        server.dispatcher = object : Dispatcher() {
            override fun dispatch(request: RecordedRequest): MockResponse =
                routes["${request.method} ${request.requestUrl!!.encodedPath}"] ?: json(404, "route_not_found.json")
        }
        server.start(InetAddress.getByName("127.0.0.1"), 0)
    }

    @After fun stop() = server.shutdown()
    private val c by lazy { GxClient(MachineAddress(server.hostName, server.port), { null }) }
    private val path = "api/settings/install_counter"

    @Test fun offAsAMachineAnswersIt() = runTest {
        routes["GET /api/settings/install_counter"] = json(200, "settings/install_counter_off.json")
        val s = InstallCounterStatus.from(c.on(c.settings, "/$path") { get(path) })!!
        assertFalse(s.enabled)
        assertFalse(s.hasId)
        assertEquals("count.guaardvark.com", s.host)
        assertNull(s.lastDay)
        assertNull(s.shown)
        // The web card's JSON.stringify(payload, null, 2), keys in the order they arrived.
        assertEquals("{\n  \"id\": \"\",\n  \"kind\": \"native\",\n  \"os\": \"linux\",\n  \"version\": \"3.10.0\"\n}", s.bodyText)
    }

    @Test fun turningOnSendsTheSwitchAndShowsThisPress() = runTest {
        routes["POST /api/settings/install_counter"] = json(200, "settings/install_counter_on_counted.json")
        val r = c.on(c.settings, "/$path") { post(path, JsonObject(mapOf("enabled" to JsonPrimitive(true)))) }
        assertEquals("""{"enabled":true}""", server.takeRequest().body.readUtf8())
        val s = InstallCounterStatus.from(r)!!
        assertTrue(s.enabled && s.hasId && s.countedToday)
        assertEquals("counted", s.shown!!.code)
        assertTrue(s.bodyText!!.contains("\"id\": \"3f0c9a52-6d1e-4b7a-9c2e-1a5b8d7e4f60\""))
    }

    @Test fun forgetRefusedKeepsTheIdAndSaysWhy() = runTest {
        routes["POST /api/settings/install_counter/forget"] = json(200, "settings/install_counter_forget_refused.json")
        val s = InstallCounterStatus.from(c.on(c.settings, "/$path/forget") { post("$path/forget") })!!
        assertEquals("/api/settings/install_counter/forget", server.takeRequest().requestUrl!!.encodedPath)
        assertFalse(s.enabled)
        assertTrue(s.hasId)
        assertEquals("refused", s.result!!.code)
        assertEquals("2026-12-14T22:25:41+00:00", s.shown!!.at)
    }

    @Test fun aPhoneWithoutTheKeyIsRefused() = runTest {
        // auth_guard: /api/settings/install_counter is in MUTATION_PROTECTED_PREFIXES.
        routes["POST /api/settings/install_counter"] = json(401, "refusal_api_key_required.json")
        try {
            c.on(c.settings, "/$path") { post(path, JsonObject(mapOf("enabled" to JsonPrimitive(true)))) }
            fail()
        } catch (e: GxError.Refused) {
            assertEquals(RefusalCode.API_KEY_REQUIRED, e.code)
        }
    }

    @Test fun tolerantOfMissingAndNewFields() {
        val bare = InstallCounterStatus.from(parse("""{"data": {"enabled": true, "extra": [1], "last_outcome": {"code": "future_code", "new": 2}}}"""))!!
        assertTrue(bare.enabled)
        assertNull(bare.host)
        assertFalse(bare.hasId)
        assertNull(bare.bodyText)
        assertEquals("future_code", bare.shown!!.code)
        // Not enveloped, as a bare jsonify would answer.
        assertTrue(InstallCounterStatus.from(parse("""{"enabled": false, "payload": {}}"""))!!.bodyText == "{}")
    }

    @Test fun anAnswerWithoutTheSwitchIsNotSaved() {
        assertNull(InstallCounterStatus.from(null))
        assertNull(InstallCounterStatus.from(parse("""{"data": {}}""")))
        assertNull(InstallCounterStatus.from(parse("""{"data": {"enabled": "true"}}""")))
        assertNull(InstallCounterStatus.from(parse("""{"data": {"enabled": null}}""")))
        assertNull(InstallCounterStatus.from(parse("""{"success": false, "error": {"code": "X", "message": "no"}}""")))
    }

    private fun parse(s: String) = GxJson.parseToJsonElement(s).jsonObject
}
