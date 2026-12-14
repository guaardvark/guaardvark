package com.guaardvark.mobile.net

import kotlinx.coroutines.test.runTest
import okhttp3.mockwebserver.Dispatcher
import okhttp3.mockwebserver.MockResponse
import okhttp3.mockwebserver.MockWebServer
import okhttp3.mockwebserver.RecordedRequest
import okio.Buffer
import org.junit.After
import org.junit.Assert.assertEquals
import org.junit.Assert.assertFalse
import org.junit.Assert.assertNull
import org.junit.Assert.assertTrue
import org.junit.Assert.fail
import org.junit.Before
import org.junit.Test
import java.net.InetAddress

/** Jobs, status, kill switch and agent routes against fixtures copied from their route code. */
class OpsApiTest {
    private val server = MockWebServer()
    private val routes = mutableMapOf<String, MockResponse>()
    private fun fx(n: String) = OpsApiTest::class.java.getResource("/fixtures/$n")!!.readText()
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

    @Test fun jobsListHistoryDetailAndCancel() = runTest {
        routes["GET /api/jobs/"] = json(200, "jobs.json") // unified_jobs_resource_api.py:list_jobs
        routes["GET /api/jobs/history"] = json(200, "job_history.json") // unified_jobs_resource_api.py:job_history
        routes["POST /api/jobs/task:5/cancel"] = json(200, "job_cancel_refused.json") // cancel_job_route
        routes["GET /api/jobs/task:99"] = json(404, "job_not_found.json") // job_detail
        assertEquals("running", c.on(c.ops, "x") { jobs(kind = "task") }.jobs.single().status)
        val h = c.on(c.ops, "x") { history("task") }.history.single()
        assertEquals("completed", h.status)
        assertEquals(5, h.nativeId!!.asText()!!.toInt())
        val r = c.on(c.ops, "x") { cancel("task:5") }
        assertFalse(r.cancelled)
        assertEquals("Cancel transport refused or kind not cancellable", r.reason)
        try { c.on(c.ops, "x") { job("task:99") }; fail() } catch (e: GxError.Server) { assertEquals("Job not found: task:99", e.serverMessage) }
        assertTrue(server.takeRequest().requestUrl!!.query!!.contains("kind=task"))
    }

    @Test fun cancelRefusedByAuthGuardCarriesTheBackendText() = runTest {
        routes["POST /api/jobs/task:5/cancel"] = json(401, "refusal_api_key_required.json") // auth_guard: /api/jobs mutation-protected
        try { c.on(c.ops, "x") { cancel("task:5") }; fail() } catch (e: GxError.Refused) {
            assertEquals(RefusalCode.API_KEY_REQUIRED, e.code)
            assertTrue(e.serverMessage.contains("API key"))
        }
    }

    @Test fun metricsHealthKillSwitch() = runTest {
        routes["GET /api/meta/metrics"] = json(200, "metrics.json")
        routes["GET /api/health"] = json(200, "health.json")
        routes["GET /api/voice/system-status"] = json(200, "system_status.json")
        routes["POST /api/voice/kill-all-processes"] = json(200, "kill_result.json")
        routes["POST /api/batch-video/retry/b42"] = json(200, "video_retry.json")
        val m = c.on(c.ops, "x") { metrics() }
        assertEquals(23.99, m.gpuMemTotalGb!!, 0.0)
        assertEquals("ok", c.on(c.ops, "x") { health() }["status"].asText())
        assertEquals(2, c.on(c.ops, "x") { systemStatus() }.systemStatus!!.activeProcesses)
        val k = c.on(c.ops, "x") { killAll() }
        assertEquals(1, k.totalKilled)
        assertEquals(false, k.webAccess!!.allowWebSearch)
        assertTrue(k.webAccess!!.agentBrowser!!.taskStopped)
        assertEquals("b43", c.on(c.ops, "x") { retryVideoBatch("b42") }.data!!["batch_id"].asText())
        val noGpu: MetricsDto = GxJson.decodeFromString(fx("metrics_no_gpu.json"))
        assertNull(noGpu.gpuMemTotalGb)
        assertEquals(false, noGpu.gpuToolsAvailable)
    }

    @Test fun agentDisplayAndCapture() = runTest {
        routes["POST /api/agent-control/start-display"] = json(200, "start_display.json") // agent_control_api.py:start_display
        routes["GET /api/agent-control/status"] = json(200, "agent_status_failed.json") // get_status
        routes["GET /api/agent-control/learn/demonstrations"] = json(200, "demonstrations.json")
        routes["POST /api/agent-control/display-idle-arm"] = json(200, "start_display.json")
        val frame = OpsApiTest::class.java.getResource("/fixtures/frame.jpg")!!.readBytes()
        routes["POST /api/agent-control/capture/raw"] = MockResponse().setHeader("Content-Type", "image/jpeg").setBody(Buffer().write(frame))
        assertEquals(true, c.on(c.ops, "x") { startDisplay() }["display_running"].asText()?.toBoolean())
        assertEquals("stuck", c.on(c.ops, "x") { agentStatus() }.status!!.lastResult!!.reason)
        assertEquals("guided", c.on(c.ops, "x") { demonstrations() }.demonstrations.single().autonomyLevel)
        c.on(c.ops, "x") { armIdle() }
        assertEquals(frame.size, c.captureFrame().size)
        val requests = generateSequence { server.takeRequest(10, java.util.concurrent.TimeUnit.MILLISECONDS) }.toList()
        assertTrue(requests.first { it.path!!.endsWith("display-idle-arm") }.body.readUtf8().contains("\"seconds\":300"))
        assertEquals("""{"quality":60,"auto_start":true}""", requests.last().body.readUtf8())
        routes["POST /api/agent-control/capture/raw"] = json(503, "capture_not_running_503.json")
        try { c.captureFrame(); fail() } catch (e: GxError.Server) { assertEquals(503, e.status) }
    }
}
