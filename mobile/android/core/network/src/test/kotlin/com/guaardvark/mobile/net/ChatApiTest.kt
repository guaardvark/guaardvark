package com.guaardvark.mobile.net

import kotlinx.coroutines.test.runTest
import kotlinx.serialization.json.JsonObject
import okhttp3.mockwebserver.Dispatcher
import okhttp3.mockwebserver.MockResponse
import okhttp3.mockwebserver.MockWebServer
import okhttp3.mockwebserver.RecordedRequest
import org.junit.After
import org.junit.Assert.assertEquals
import org.junit.Assert.assertFalse
import org.junit.Assert.assertTrue
import org.junit.Assert.fail
import org.junit.Before
import org.junit.Test
import java.net.InetAddress

/** Chat and approvals routes against fixtures copied from their route code (named in each line). */
class ChatApiTest {
    private val server = MockWebServer()
    private val routes = mutableMapOf<String, Pair<Int, String>>()

    private fun fx(name: String) = ChatApiTest::class.java.getResource("/fixtures/$name")!!.readText()

    @Before fun start() {
        server.dispatcher = object : Dispatcher() {
            override fun dispatch(request: RecordedRequest): MockResponse {
                val key = "${request.method} ${request.requestUrl!!.encodedPath}"
                val (code, body) = routes[key] ?: return MockResponse().setResponseCode(404)
                    .setBody(fx("route_not_found.json"))
                return MockResponse().setResponseCode(code).setHeader("Content-Type", "application/json").setBody(body)
            }
        }
        server.start(InetAddress.getByName("127.0.0.1"), 0)
    }

    @After fun stop() = server.shutdown()

    private val c by lazy { GxClient(MachineAddress(server.hostName, server.port), { null }) }

    @Test fun sessionsAndHistory() = runTest {
        routes["GET /api/enhanced-chat/sessions"] = 200 to fx("sessions.json") // enhanced_chat_api.py:list_chat_sessions
        routes["GET /api/enhanced-chat/s1/history"] = 200 to fx("history.json") // enhanced_chat_api.py:get_chat_history
        assertEquals("Find my invoice", c.on(c.chat, "/api/enhanced-chat/sessions") { sessions() }.sessions.single().preview)
        val h = c.on(c.chat, "/api/enhanced-chat/s1/history") { history("s1") }
        assertEquals(3, h.messages.size)
        assertEquals("search_documents", h.messages[1].toolCalls!!.single().toolCalls.single().toolName)
        assertEquals("plan", h.messages[2].messageType)
        assertTrue(h.messages[2].extraData!!.containsKey("plan"))
    }

    @Test fun sendAndItsRefusals() = runTest {
        routes["POST /api/chat/unified"] = 200 to fx("send_ack.json") // unified_chat_api.py:unified_chat
        val ack = c.on(c.chat, "/api/chat/unified") { send(SendBody("s1", "hi", images = listOf("AAA", "BBB"))) }
        assertEquals("r1", ack.requestId)
        val body = server.takeRequest().body.readUtf8()
        assertTrue(body.contains("\"images\":[\"AAA\",\"BBB\"]"))
        assertFalse("one picture field only", body.contains("\"image\":"))
        routes["POST /api/chat/unified"] = 409 to fx("send_busy_409.json")
        try { c.on(c.chat, "/api/chat/unified") { send(SendBody("s1", "hi")) }; fail() } catch (e: GxError.Server) {
            assertEquals(409, e.status)
            assertTrue(e.serverMessage!!.startsWith("A previous request"))
        }
        routes["POST /api/chat/unified"] = 413 to fx("send_too_large_413.json")
        try { c.on(c.chat, "/api/chat/unified") { send(SendBody("s1", "hi")) }; fail() } catch (e: GxError.Server) {
            assertEquals("attachment_too_large", e.code)
        }
    }

    @Test fun modelsConfigAndMode() = runTest {
        routes["GET /api/model/list"] = 200 to fx("model_list.json") // model_api.py:list_models
        routes["GET /api/model/"] = 200 to fx("model_current.json") // model_api.py:get_current_model
        routes["POST /api/model/set"] = 202 to fx("model_set_202.json") // model_api.py:set_current_model
        routes["GET /api/chat/config"] = 200 to fx("chat_config.json") // unified_chat_api.py:chat_config
        routes["GET /api/chat-sessions/s1/mode"] = 200 to fx("session_mode.json") // chat_sessions_api.py:get_session_mode
        assertEquals(listOf("llama3.1:8b", "qwen3:14b"), c.on(c.chat, "m") { models() }.data!!.models.map { it.name })
        assertEquals("llama3.1:8b", c.on(c.chat, "m") { currentModel() }.data!!.model)
        c.on(c.chat, "m") { setModel(SetModelBody("qwen3:14b")) }
        assertEquals(8388608L, c.on(c.chat, "c") { config() }.data!!.attachmentMaxBytes)
        assertTrue(c.on(c.chat, "x") { sessionMode("s1") }.planModeAvailable)
    }

    @Test fun chatModelsAnnounceChatOnlyWhenTheServiceIsOffline() = runTest {
        routes["GET /api/model/list"] = 200 to fx("model_list.json")
        routes["POST /api/gpu/memory/intent"] = 200 to """{"route":"/chat"}""" // gpu_orchestrator_api.py:gpu_intent
        c.chatModels()
        assertEquals("online: no announcement", 1, server.requestCount)
        routes["GET /api/model/list"] = 200 to fx("model_list.json").replace("\"decision_models\"", "\"ollama_offline\": true, \"decision_models\"")
        c.chatModels()
        assertEquals(4, server.requestCount)
        repeat(2) { server.takeRequest() }
        assertEquals("""{"route":"/chat"}""", server.takeRequest().body.readUtf8())
    }

    @Test fun planRoutes() = runTest {
        routes["GET /api/chat/plans/p1"] = 200 to fx("plan_get.json") // chat_plans_api.py:get_plan
        routes["POST /api/chat/plans/p1/approve"] = 409 to fx("plan_conflict_409.json") // chat_plans_api.py:approve_plan
        routes["GET /api/chat/plans/nope"] = 404 to fx("plan_not_found.json") // chat_plans_api.py:_plan_or_404
        assertEquals(2, c.on(c.chat, "p") { plan("p1") }.plan!!.steps.size)
        try { c.on(c.chat, "p") { approvePlan("p1", ApprovePlanBody("ask", 1)) }; fail() } catch (e: GxError.Server) {
            assertEquals("This plan has a newer revision.", e.serverMessage)
        }
        try { c.on(c.chat, "p") { plan("nope") }; fail() } catch (e: GxError.Server) {
            assertEquals("an item 404 is not a missing route", "No such plan.", e.serverMessage)
        }
        try { c.on(c.chat, "/api/chat/plans/x/replan") { replan("x") }; fail() } catch (e: GxError.NotFound) {
            assertEquals("/api/chat/plans/x/replan", e.path)
        }
    }

    @Test fun approvalsRoutes() = runTest {
        routes["GET /api/connections/publishes"] = 200 to fx("publishes.json") // connections_api.py:list_publishes
        routes["GET /api/connections"] = 200 to fx("connections.json") // connections_api.py:list_connections_route
        routes["GET /api/social-outreach/queue"] = 200 to fx("outreach_queue.json") // social_outreach_api.py:get_queue
        routes["GET /api/settings/inbound_guard/scans"] = 200 to fx("scans.json") // inbound_guard_api.py:list_scans
        routes["GET /api/settings/inbound_guard/scans/9"] = 200 to fx("scan_detail.json") // inbound_guard_api.py:get_scan
        routes["GET /api/settings/chat_tools_always_approved"] = 200 to fx("always_approved.json") // settings_api.py
        routes["POST /api/connections/publishes/12/approve"] = 409 to fx("publish_edited_409.json") // connections_api.py:approve_publish
        val p = c.on(c.approvals, "x") { publishes("awaiting_approval") }.publishes.single()
        assertEquals(2, p.revision)
        assertTrue(p.aiDisclosure)
        assertEquals("Team channel", c.on(c.approvals, "x") { connections() }.connections.single().displayName)
        assertEquals("Nice write-up.", c.on(c.approvals, "x") { outreachQueue() }.single().draftText)
        val scans = c.on(c.approvals, "x") { scans() }.data!!.scans
        assertEquals(listOf(9), scans.filter { it.actionable }.map { it.id })
        val d = c.on(c.approvals, "x") { scan(9) }.data!!
        assertEquals("apply", d.effect)
        assertTrue(d.diff!!.contains("+import requests"))
        assertEquals(listOf("web_search"), c.on(c.approvals, "x") { alwaysApproved() }.data!!.tools)
        try { c.on(c.approvals, "x") { approvePublish(12, RevisionBody(2)) }; fail() } catch (e: GxError.Server) {
            assertEquals("edited_since", e.code)
            assertEquals(409, e.status)
        }
        assertTrue(server.takeRequestOrNull().isNotEmpty())
    }

    private fun MockWebServer.takeRequestOrNull(): List<RecordedRequest> =
        generateSequence { takeRequest(10, java.util.concurrent.TimeUnit.MILLISECONDS) }.toList()

    @Suppress("unused") private val unused = JsonObject(emptyMap())
}
