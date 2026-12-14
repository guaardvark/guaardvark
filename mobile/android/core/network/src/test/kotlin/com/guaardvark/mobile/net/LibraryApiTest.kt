package com.guaardvark.mobile.net

import kotlinx.coroutines.test.runTest
import okhttp3.mockwebserver.Dispatcher
import okhttp3.mockwebserver.MockResponse
import okhttp3.mockwebserver.MockWebServer
import okhttp3.mockwebserver.RecordedRequest
import org.junit.After
import org.junit.Assert.assertArrayEquals
import org.junit.Assert.assertEquals
import org.junit.Assert.assertFalse
import org.junit.Assert.assertNull
import org.junit.Assert.assertTrue
import org.junit.Assert.fail
import org.junit.Before
import org.junit.Test
import java.io.ByteArrayOutputStream
import java.net.InetAddress
import java.util.concurrent.ConcurrentLinkedQueue

/**
 * Files, documents, projects, upload and download against fixtures copied from
 * the route code each test names.
 */
class LibraryApiTest {
    private val server = MockWebServer()
    private val routes = mutableMapOf<String, MockResponse>()
    private val seen = ConcurrentLinkedQueue<RecordedRequest>()
    private fun fx(n: String) = LibraryApiTest::class.java.getResource("/fixtures/$n")!!.readText()
    private fun json(code: Int, n: String) = MockResponse().setResponseCode(code).setHeader("Content-Type", "application/json").setBody(fx(n))

    @Before fun start() {
        server.dispatcher = object : Dispatcher() {
            override fun dispatch(request: RecordedRequest): MockResponse {
                seen.add(request)
                return routes["${request.method} ${request.requestUrl!!.encodedPath}"] ?: json(404, "route_not_found.json")
            }
        }
        server.start(InetAddress.getByName("127.0.0.1"), 0)
    }

    @After fun stop() = server.shutdown()
    private val c by lazy { GxClient(MachineAddress(server.hostName, server.port), { null }) }

    @Test fun browseRootListsFoldersTheLiveRepoAndMediaRows() = runTest {
        routes["GET /api/files/browse"] = json(200, "browse_root.json") // files_api.py:browse_folder
        val b = c.on(c.library, "/api/files/browse") { browse("/") }.data!!
        val repo = b.folders.first()
        assertTrue(repo.liveRepo)
        assertNull(repo.intId)
        val reports = b.folders[1]
        assertEquals(3, reports.intId)
        assertFalse(reports.liveRepo)
        assertEquals(4, reports.documentCount)
        val img = b.documents.first { it.filename == "sunset.png" }
        assertEquals("image", kindOf(img))
        assertEquals("INDEXING", img.indexStatus)
        assertTrue(img.indexStatus in IndexStatus.IN_PROGRESS)
        assertEquals("other", kindOf(b.documents.first { it.filename == "notes.pdf" }))
        val q = seen.first().requestUrl!!
        assertEquals("/", q.queryParameter("path"))
        assertEquals("media", q.queryParameter("fields"))
    }

    @Test fun mediaGalleryAsksForEveryMediaFileNewestFirst() = runTest {
        routes["GET /api/files/browse"] = json(200, "browse_media_all.json") // files_api.py:browse_folder recursive + media_only
        val b = c.on(c.library, "x") { browse("/", recursive = "1", mediaOnly = "1", sortBy = "date", sortDir = "desc", offset = 0, limit = 60) }.data!!
        assertEquals(listOf("video", "audio", "image"), b.documents.map(::kindOf))
        assertEquals(5.0, b.documents.first().durationS!!, 0.0)
        val q = seen.first().requestUrl!!
        assertEquals("1", q.queryParameter("recursive"))
        assertEquals("1", q.queryParameter("media_only"))
        assertEquals("date", q.queryParameter("sort_by"))
        assertEquals("60", q.queryParameter("limit"))
        assertEquals("api/files/thumbnail?document_id=31&size=320&v=2026-10-30T13%3A00%3A00", thumbnailPath(b.documents.first()))
        assertEquals("api/files/document/31/download", downloadPath(31))
    }

    @Test fun documentErrorAndMissingDocument() = runTest {
        routes["GET /api/files/document/21"] = json(200, "file_document.json") // files_api.py:get_document
        routes["GET /api/files/document/99"] = json(404, "file_not_found_404.json") // error_response DOCUMENT_NOT_FOUND
        val d = c.on(c.library, "x") { document(21) }.data!!
        assertEquals("No text could be extracted", d.errorMessage)
        assertEquals(2, d.projectId)
        try { c.on(c.library, "/api/files/document/99") { document(99) }; fail() } catch (e: GxError.Server) {
            assertEquals(404, e.status)
            assertEquals("Document not found", e.serverMessage)
            assertEquals("DOCUMENT_NOT_FOUND", e.code)
        }
    }

    @Test fun deleteGoesThroughBulkDeleteAndAProtectedRefusalKeepsItsText() = runTest {
        routes["POST /api/files/bulk-delete"] = json(200, "bulk_delete.json") // files_api.py:bulk_delete
        val r = c.on(c.library, "x") { bulkDelete(BulkDeleteBody(listOf(BulkDeleteItem("folder", 3), BulkDeleteItem("document", 11)))) }.data!!
        assertEquals(1, r.deletedFolders)
        assertTrue(seen.last().body.readUtf8().contains("\"items\":[{\"type\":\"folder\",\"id\":3},{\"type\":\"document\",\"id\":11}]"))
        routes["POST /api/files/bulk-delete"] = json(401, "refusal_api_key_required.json") // auth_guard: /api/files/ non-GET
        try { c.on(c.library, "x") { bulkDelete(BulkDeleteBody(listOf(BulkDeleteItem("document", 11)))) }; fail() } catch (e: GxError.Refused) {
            assertEquals(RefusalCode.API_KEY_REQUIRED, e.code)
        }
    }

    @Test fun indexOneBulkAndPaused() = runTest {
        routes["POST /api/index/21"] = json(202, "index_started_202.json") // indexing_api.py:trigger_document_indexing
        routes["POST /api/index/bulk"] = json(202, "index_bulk_202.json") // indexing_api.py:trigger_bulk_indexing
        assertEquals("Indexing started.", c.on(c.library, "x") { index(21) }.message)
        val b = c.on(c.library, "x") { indexBulk(IndexBulkBody(listOf(3), listOf(11))) }
        assertEquals(3, b.totalDocuments)
        assertEquals(1, b.skipped)
        val words = { k: String, a: Map<String, Any?> -> "$k$a" }
        assertTrue(indexingMessage(b.totalDocuments, b.skipped, 1, words).startsWith("documents.indexing.startedFromFoldersSkipped"))
        assertEquals("documents.indexing.alreadyIndexedOne{}", indexingMessage(0, 1, 0, words))
        assertEquals("documents.indexing.nothing{}", indexingMessage(0, 0, 0, words))
        routes["POST /api/index/bulk"] = json(423, "index_paused_423.json")
        try { c.on(c.library, "x") { indexBulk(IndexBulkBody(documentIds = listOf(11))) }; fail() } catch (e: GxError.Server) {
            assertEquals(423, e.status)
            assertEquals("Indexing is paused. Resume in Settings before bulk operations.", e.serverMessage)
        }
    }

    @Test fun projectsDocumentsAndClients() = runTest {
        routes["GET /api/projects"] = json(200, "projects.json") // projects_api.py:get_projects_route
        routes["GET /api/projects/2"] = json(200, "project.json") // get_project_route
        routes["GET /api/docs/"] = json(200, "docs_project.json") // docs_api.py:list_documents
        routes["DELETE /api/docs/51"] = json(200, "doc_delete.json") // docs_api.py:manage_document
        routes["DELETE /api/projects/2"] = json(200, "project_delete.json") // delete_project_route
        routes["POST /api/projects/"] = json(400, "project_no_client_400.json") // create_project_route
        routes["GET /api/clients"] = json(200, "clients.json") // clients_api.py:get_clients
        val p = c.on(c.library, "x") { projects() }.single()
        assertEquals("Neon Harbor", p.client!!.name)
        assertEquals(4, p.documentCount)
        assertEquals("Website relaunch", c.on(c.library, "x") { project(2) }.name)
        val docs = c.on(c.library, "x") { docs(projectId = 2) }.documents
        assertEquals("INDEXED", docs.single().indexStatus)
        assertEquals("2", seen.last().requestUrl!!.queryParameter("project_id"))
        c.on(c.library, "x") { deleteDoc(51) }
        c.on(c.library, "x") { deleteProject(2) }
        assertEquals("Neon Harbor", c.on(c.library, "x") { clients() }.single().name)
        try { c.on(c.library, "x") { createProject(ProjectBody("x", "", 0)) }; fail() } catch (e: GxError.Server) {
            assertEquals("Missing required field: client_id", e.serverMessage)
        }
    }

    @Test fun uploadStreamsMultipartWithFolderAndProjectAndReportsProgress() = runTest {
        routes["POST /api/files/upload"] = json(201, "upload_201.json") // files_api.py:upload_file
        val content = ByteArray(300_000) { (it % 251).toByte() }
        val ticks = mutableListOf<Long>()
        var opened = 0
        val doc = c.uploadFile("big.bin", "application/octet-stream", content.size.toLong(), UploadTarget("/", 2), { d, _ -> ticks += d }) {
            opened++; content.inputStream()
        }
        assertEquals("7c9e6679-7425-40de-944b-e07fc1f90ae7", doc.jobId)
        assertEquals(1, opened)
        assertEquals(content.size.toLong(), ticks.last())
        assertTrue(ticks.size > 2)
        val req = seen.last()
        assertTrue(req.getHeader("Content-Type")!!.startsWith("multipart/form-data"))
        val body = req.body.readByteArray()
        val text = String(body, Charsets.ISO_8859_1)
        assertTrue(text.contains("name=\"file\"; filename=\"big.bin\""))
        assertTrue(Regex("name=\"folder_path\"\r\n(?:[^\r]+\r\n)*\r\n/\r\n").containsMatchIn(text))
        assertTrue(Regex("name=\"project_id\"\r\n(?:[^\r]+\r\n)*\r\n2\r\n").containsMatchIn(text))
        assertTrue(String(body, Charsets.ISO_8859_1).contains(String(content.copyOfRange(0, 1000), Charsets.ISO_8859_1)))
        assertNull(req.getHeader("Origin"))
    }

    @Test fun uploadLargerThanTheMachineLimitIsRefusedBeforeSending() = runTest {
        try {
            c.uploadFile("huge.mov", "video/quicktime", MACHINE_UPLOAD_LIMIT_BYTES + 1, UploadTarget("/")) { error("must not open") }
            fail()
        } catch (e: GxError.Server) {
            assertEquals(413, e.status)
        }
        assertTrue(seen.isEmpty())
    }

    @Test fun uploadRefusalIsParsed() = runTest {
        routes["POST /api/files/upload"] = json(403, "refusal_outside_local_network.json")
        try { c.uploadFile("a.txt", "text/plain", 1, UploadTarget("/")) { "a".byteInputStream() }; fail() } catch (e: GxError.Refused) {
            assertEquals(RefusalCode.OUTSIDE_LOCAL_NETWORK, e.code)
        }
    }

    @Test fun downloadStreamsBytesWithProgress() = runTest {
        val bytes = ByteArray(200_000) { (it % 7).toByte() }
        routes["GET /api/files/document/31/download"] = MockResponse().setResponseCode(200).setHeader("Content-Type", "video/mp4")
            .setBody(okio.Buffer().write(bytes)) // files_api.py:download_document
        val out = ByteArrayOutputStream()
        var last = 0L to (null as Long?)
        val n = c.download(downloadPath(31), out) { d, t -> last = d to t }
        assertEquals(bytes.size.toLong(), n)
        assertArrayEquals(bytes, out.toByteArray())
        assertEquals(bytes.size.toLong(), last.second)
        routes["GET /api/files/document/99/download"] = json(404, "file_not_found_404.json")
        try { c.download(downloadPath(99), ByteArrayOutputStream()); fail() } catch (e: GxError.Server) { assertEquals(404, e.status) }
    }
}
