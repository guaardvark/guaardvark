package com.guaardvark.mobile.net

import com.guaardvark.mobile.demo.DemoMachine
import com.guaardvark.mobile.demo.NoNetwork
import kotlinx.coroutines.Dispatchers
import kotlinx.coroutines.withContext
import kotlinx.serialization.encodeToString
import okhttp3.Cookie
import okhttp3.CookieJar
import okhttp3.HttpUrl
import okhttp3.Interceptor
import okhttp3.MediaType.Companion.toMediaType
import okhttp3.OkHttpClient
import okhttp3.Request
import okhttp3.RequestBody.Companion.toRequestBody
import okhttp3.Response
import okhttp3.logging.HttpLoggingInterceptor
import retrofit2.Retrofit
import retrofit2.converter.kotlinx.serialization.asConverterFactory
import java.net.Proxy
import java.util.concurrent.TimeUnit

/**
 * Sends X-API-Key to the saved machine when a key is saved; never Origin or Sec-Fetch-*,
 * which a native client must not carry. A picture link in a chat event can name any host,
 * and the home-network check alone would let the key reach another device on the network.
 */
class ApiKeyInterceptor(private val machineHost: String, private val key: () -> String?) : Interceptor {
    override fun intercept(chain: Interceptor.Chain): Response {
        val request = chain.request()
        val b = request.newBuilder()
            .removeHeader("Origin")
            .removeHeader("Sec-Fetch-Site")
            .removeHeader("Sec-Fetch-Mode")
            .removeHeader("Sec-Fetch-Dest")
        if (request.url.host.equals(machineHost, ignoreCase = true)) {
            key()?.takeIf { it.isNotBlank() }?.let { b.header(API_KEY_HEADER, it) }
        }
        return chain.proceed(b.build())
    }

    companion object {
        const val API_KEY_HEADER = "X-API-Key"
    }
}

/** Cookies for one machine, in memory: the sign-in cookie is re-obtained after a restart of the app. */
class MachineCookieJar : CookieJar {
    private val cookies = mutableListOf<Cookie>()

    @Synchronized
    override fun saveFromResponse(url: HttpUrl, cookies: List<Cookie>) {
        for (c in cookies) {
            this.cookies.removeAll { it.name == c.name && it.domain == c.domain && it.path == c.path }
            if (c.expiresAt > System.currentTimeMillis()) this.cookies.add(c)
        }
    }

    @Synchronized
    override fun loadForRequest(url: HttpUrl): List<Cookie> {
        val now = System.currentTimeMillis()
        cookies.removeAll { it.expiresAt <= now }
        return cookies.filter { it.matches(url) }
    }

    @Synchronized
    fun all(): List<Cookie> = cookies.toList()

    @Synchronized
    fun clear() = cookies.clear()
}

/**
 * HTTP logging for debug builds. Never constructed in release builds; the key
 * and cookies are redacted even here.
 */
fun redactingLogger(sink: (String) -> Unit): HttpLoggingInterceptor =
    HttpLoggingInterceptor { sink(it) }.apply {
        level = HttpLoggingInterceptor.Level.HEADERS
        redactHeader(ApiKeyInterceptor.API_KEY_HEADER)
        redactHeader("Cookie")
        redactHeader("Set-Cookie")
    }

/**
 * Everything that talks to one saved machine: one OkHttp client (key header,
 * cookie jar, home-network checks, timeouts), the Retrofit API on its backend
 * port, and the same client for the socket and the WebView's sign-in.
 */
class GxClient(
    val address: MachineAddress,
    private val key: () -> String?,
    val cookies: MachineCookieJar = MachineCookieJar(),
    debugLog: ((String) -> Unit)? = null,
    dns: okhttp3.Dns = HomeNetworkDns(),
    /** The machine's own HTTP cache directory; only file GETs are kept ([HttpCachePolicy]). */
    cache: okhttp3.Cache? = null,
    /** For a paired machine with more than one address: picks the one each request goes to. */
    val routes: RouteChooser? = null,
    /** For a paired machine: the certificate its home-network addresses must show. */
    pinned: PinnedTls? = null,
    /**
     * The demo: every request is answered on the phone from bundled data. Its interceptor
     * goes first and never calls on, and should anything get past it the lookup and the
     * socket both refuse, so a demo client cannot reach a network.
     */
    val demo: DemoMachine? = null,
) {
    init {
        // A demo client has no address to choose and no certificate to check; a client that pins or reroutes is a real machine's.
        require(demo == null || (routes == null && pinned == null)) { "The demo takes no routes and no pinned certificate." }
    }

    val http: OkHttpClient = OkHttpClient.Builder()
        .proxy(Proxy.NO_PROXY)
        .dns(if (demo != null) NoNetwork.dns else dns)
        .socketFactory(if (demo != null) NoNetwork.sockets else HomeNetworkSocketFactory())
        .apply { if (demo != null) addInterceptor(demo.interceptor) }
        .cookieJar(cookies)
        .addInterceptor(ApiKeyInterceptor(address.apiBase.host, key))
        // After the key: the key is added for the address the request was written for, then the request is rerouted.
        .apply { if (routes != null) addInterceptor(RouteInterceptor(routes)) }
        .apply { pinned?.applyTo(this) }
        .apply { if (cache != null) cache(cache).addNetworkInterceptor(HttpCachePolicyInterceptor()) }
        .apply { if (debugLog != null) addNetworkInterceptor(redactingLogger(debugLog)) }
        .connectTimeout(8, TimeUnit.SECONDS)
        .readTimeout(30, TimeUnit.SECONDS)
        .writeTimeout(30, TimeUnit.SECONDS)
        .callTimeout(0, TimeUnit.SECONDS)
        .retryOnConnectionFailure(true)
        .build()

    /**
     * For calls that start work. OkHttp can repeat a request on a dropped connection, and the
     * backend cannot tell a repeat from a new job, so these go out once.
     */
    val httpOnce: OkHttpClient = http.newBuilder().retryOnConnectionFailure(false).build()

    /**
     * For calls that answer only when long work is done (an agent run, a render, a plugin start). Not
     * unlimited: a connection that died without a word (Wi-Fi gone mid-call) would otherwise hold its
     * thread until the screen closes. An hour is well past the longest the backend gives such work
     * (a Video Editor render, 1200 s); the work goes on on the machine either way.
     */
    internal val httpOnceLong: OkHttpClient by lazy { httpOnce.newBuilder().readTimeout(LONG_WAIT_MINUTES, TimeUnit.MINUTES).build() }

    private val retrofit: Retrofit = Retrofit.Builder()
        .baseUrl(address.apiBase)
        .client(http)
        .addConverterFactory(GxJson.asConverterFactory("application/json".toMediaType()))
        .build()

    val api: GuaardvarkApi = retrofit.create(GuaardvarkApi::class.java)
    val chat: ChatApi = retrofit.create(ChatApi::class.java)
    val approvals: ApprovalsApi = retrofit.create(ApprovalsApi::class.java)
    val ops: OpsApi = retrofit.create(OpsApi::class.java)
    val library: LibraryApi = retrofit.create(LibraryApi::class.java)
    val voice: VoiceApi = retrofit.create(VoiceApi::class.java)

    /** Gates go out once: approving twice could start a second render. */
    val directors: DirectorsApi = retrofit.newBuilder()
        .callFactory { request -> (if (request.method == "GET") http else httpOnce).newCall(request) }
        .build().create(DirectorsApi::class.java)

    val notes: NotesApi = retrofit.create(NotesApi::class.java)

    /** McBeak's approvals: an answer and an enrollment code each work once, so they go out once. */
    val mcbeak: McBeakApi = retrofit.newBuilder()
        .callFactory { request -> (if (request.method == "GET") http else httpOnce).newCall(request) }
        .build().create(McBeakApi::class.java)

    /** Bulk Import: starting an import and making a folder go out once; a repeat would start a second import. */
    val bulkImport: BulkImportApi = retrofit.newBuilder()
        .callFactory { request -> (if (request.method == "GET") http else httpOnce).newCall(request) }
        .build().create(BulkImportApi::class.java)

    /** Writes go out once: a repeated create or OAuth exchange would fail or double up. */
    val connections: ConnectionsApi = retrofit.newBuilder()
        .callFactory { request -> (if (request.method == "GET") http else httpOnce).newCall(request) }
        .build().create(ConnectionsApi::class.java)

    /** Agent Memory: writes go out once, since a repeated add would save the text twice. */
    val memory: MemoryApi = retrofit.newBuilder()
        .callFactory { request -> (if (request.method == "GET") http else httpOnce).newCall(request) }
        .build().create(MemoryApi::class.java)

    /**
     * Agents: a test run answers only when the agent has finished, so execute and the
     * orchestrator's plan wait up to an hour for the answer; every write goes out once.
     */
    val agents: AgentsApi = retrofit.newBuilder()
        .callFactory { request ->
            val path = request.url.encodedPath
            when {
                request.method == "GET" -> http
                path.endsWith("/agents/execute") || path.endsWith("/orchestrator/plan") -> httpOnceLong
                else -> httpOnce
            }.newCall(request)
        }
        .build().create(AgentsApi::class.java)

    /** Agent Tools: a tool run answers when the tool is done, so it goes out once waiting up to an hour for the answer. */
    val tools: ToolsApi = retrofit.newBuilder()
        .callFactory { request -> (if (request.method == "GET") http else httpOnceLong).newCall(request) }
        .build().create(ToolsApi::class.java)

    /** MCP servers: connecting starts the server and waits for its handshake, so writes go out once waiting up to an hour for the answer. */
    val mcp: McpApi = retrofit.newBuilder()
        .callFactory { request -> (if (request.method == "GET") http else httpOnceLong).newCall(request) }
        .build().create(McpApi::class.java)

    /** Rules & Prompts: writes go out once, so a repeated create cannot add the rule twice. */
    val rules: RulesApi = retrofit.newBuilder()
        .callFactory { request -> (if (request.method == "GET") http else httpOnce).newCall(request) }
        .build().create(RulesApi::class.java)

    /**
     * File Gen: the XML batch and the single file answer only when the file is written, so starting
     * work goes out once waiting up to an hour for the answer.
     */
    val fileGen: FileGenApi = retrofit.newBuilder()
        .callFactory { request -> (if (request.method == "GET") http else httpOnceLong).newCall(request) }
        .build().create(FileGenApi::class.java)

    /** The Work pages: Clients, Websites, WordPress, Social and Outreach. Writes go out once. */
    private val workPages: Retrofit by lazy {
        retrofit.newBuilder()
            .callFactory { request -> (if (request.method == "GET") http else httpOnce).newCall(request) }
            .build()
    }
    val clients: ClientsApi by lazy { workPages.create(ClientsApi::class.java) }
    /** Outreach: a redraft answers only when the drafter has written it, so it waits up to an hour for the answer. */
    val outreach: OutreachApi by lazy {
        retrofit.newBuilder()
            .callFactory { request ->
                when {
                    request.method == "GET" -> http
                    request.url.encodedPath.endsWith("/draft-comment") || request.url.encodedPath.endsWith("/scout-url") -> httpOnceLong
                    else -> httpOnce
                }.newCall(request)
            }
            .build().create(OutreachApi::class.java)
    }
    val social: SocialApi by lazy { workPages.create(SocialApi::class.java) }
    val websites: WebsitesApi by lazy { workPages.create(WebsitesApi::class.java) }
    /** Pulling a site's list and processing pages answer only when the work is done, so those wait. */
    val wordpress: WordPressApi by lazy {
        retrofit.newBuilder()
            .callFactory { request ->
                val path = request.url.encodedPath
                when {
                    request.method == "GET" -> http
                    path.contains("/api/wordpress/process/") || path.contains("/api/wordpress/pull/") -> httpOnceLong
                    else -> httpOnce
                }.newCall(request)
            }
            .build().create(WordPressApi::class.java)
    }

    val work: WorkApi = retrofit.newBuilder()
        .callFactory { request -> (if (request.method == "GET") http else httpOnce).newCall(request) }
        .build().create(WorkApi::class.java)

    /** Queueing and installing start work, so they go out once. */
    val infographic: InfographicApi = retrofit.newBuilder()
        .callFactory { request -> (if (request.method == "GET") http else httpOnce).newCall(request) }
        .build().create(InfographicApi::class.java)

    /** Start and stop wait for the service to settle, so they wait up to an hour for the answer and go out once. */
    val plugins: PluginsApi = retrofit.newBuilder()
        .callFactory { request -> (if (request.method == "GET") http else httpOnceLong).newCall(request) }
        .build().create(PluginsApi::class.java)
    /** CSV Gen: a retry answers only when its rows are written, so it goes out once waiting up to an hour for the answer. */
    val outputs: OutputsApi = retrofit.newBuilder()
        .callFactory { request -> (if (request.method == "GET") http else httpOnceLong).newCall(request) }
        .build().create(OutputsApi::class.java)
    /**
     * Arranging a song answers only when the plan is written, which takes longer than the usual
     * read timeout while the planner loads; the backend allows its own call 600 s
     * (GENERATION_TIMEOUT in backend/api/audio_foundry_api.py), so the phone waits as long.
     */
    private val httpOnceSlow: OkHttpClient by lazy { httpOnce.newBuilder().readTimeout(600, TimeUnit.SECONDS).build() }

    val create: CreateApi = retrofit.newBuilder()
        .callFactory { request ->
            when {
                request.method == "GET" -> http
                request.url.encodedPath.endsWith("/plan-music") -> httpOnceSlow
                else -> httpOnce
            }.newCall(request)
        }
        .build().create(CreateApi::class.java)

    /**
     * The System Dashboard. Its actions go out once; the self-test and entity indexing answer
     * only when they finish, so they wait as long as a slow plan does.
     */
    val dashboard: DashboardApi = retrofit.newBuilder()
        .callFactory { request ->
            val path = request.url.encodedPath
            when {
                request.method == "GET" -> http
                path.endsWith("/selftest") || path.endsWith("/index-all") || path.endsWith("/cleanup_stuck_jobs") -> httpOnceSlow
                else -> httpOnce
            }.newCall(request)
        }
        .build().create(DashboardApi::class.java)

    /**
     * The Cast Library. Planning a sheet and syncing the bible from photos answer only when the
     * Casting Director or the vision model has finished, so those two wait as long as arranging does.
     */
    val cast: CastApi = retrofit.newBuilder()
        .callFactory { request ->
            val path = request.url.encodedPath
            when {
                request.method == "GET" -> http
                path.endsWith("/plan") || path.endsWith("/bible/from-refs") -> httpOnceSlow
                else -> httpOnce
            }.newCall(request)
        }
        .build().create(CastApi::class.java)

    /**
     * The Video Editor's render, a clip's re-analysis and the Video Text page's overlay answer only
     * when the work is written (the backend gives a render 1200 s), as the web UI waits for them:
     * those POSTs wait up to an hour for the answer. Every other write goes out once.
     */
    val editor: EditorApi = retrofit.newBuilder()
        .callFactory { request ->
            val path = request.url.encodedPath
            when {
                request.method == "GET" -> http
                path.endsWith("/compose-arrangement") || path.endsWith("/rescan-clip") || path.endsWith("/video-overlay/text") -> httpOnceLong
                else -> httpOnce
            }.newCall(request)
        }
        .build().create(EditorApi::class.java)

    /** VarkVid: a plan, a render and a stop each start or change work, so they go out once. */
    val varkvid: VarkVidApi = retrofit.newBuilder()
        .callFactory { request -> (if (request.method == "GET") http else httpOnce).newCall(request) }
        .build().create(VarkVidApi::class.java)

    /** Long Take: every stage is a claim on the take, so writes go out once. */
    val longTake: LongTakeApi = retrofit.newBuilder()
        .callFactory { request -> (if (request.method == "GET") http else httpOnce).newCall(request) }
        .build().create(LongTakeApi::class.java)

    /**
     * Video to GIF: the conversion answers when the GIF is written (the backend allows ffmpeg
     * 180 s), so it goes out once and waits as long as a slow plan does.
     */
    val videoGif: VideoGifApi = retrofit.newBuilder()
        .callFactory { request -> (if (request.method == "GET") http else httpOnceSlow).newCall(request) }
        .build().create(VideoGifApi::class.java)

    /** 3D: a run takes the graphics card for minutes, so it goes out once. */
    val imageTo3d: ImageTo3dApi = retrofit.newBuilder()
        .callFactory { request -> (if (request.method == "GET") http else httpOnce).newCall(request) }
        .build().create(ImageTo3dApi::class.java)

    /**
     * Self-Improvement. Applying a fix and reverting a self-edit run the machine's checks before
     * they answer, so they wait as long as a slow plan does; every write goes out once.
     */
    val selfImprovement: SelfImprovementApi = retrofit.newBuilder()
        .callFactory { request ->
            val path = request.url.encodedPath
            when {
                request.method == "GET" -> http
                path.endsWith("/apply") || path.endsWith("/revert") -> httpOnceSlow
                else -> httpOnce
            }.newCall(request)
        }
        .build().create(SelfImprovementApi::class.java)

    /** Autoresearch: starting a run or regenerating the eval pairs goes out once. */
    val autoresearch: AutoresearchApi = retrofit.newBuilder()
        .callFactory { request ->
            val path = request.url.encodedPath
            when {
                request.method == "GET" -> http
                path.endsWith("/regenerate") -> httpOnceSlow
                else -> httpOnce
            }.newCall(request)
        }
        .build().create(AutoresearchApi::class.java)

    /** System Map: dispatch, dismiss and the rebuilds go out once. */
    val systemMap: SystemMapApi = retrofit.newBuilder()
        .callFactory { request -> (if (request.method == "GET") http else httpOnce).newCall(request) }
        .build().create(SystemMapApi::class.java)

    /**
     * The Code Editor. Running code answers when the program ends (the backend allows it 30 s, more
     * under load), formatting and linting when the tool has run; every write goes out once.
     */
    val codeEditor: CodeEditorApi = retrofit.newBuilder()
        .callFactory { request ->
            when {
                request.method == "GET" -> http
                request.url.encodedPath.contains("/code-execution/") -> httpOnceSlow
                else -> httpOnce
            }.newCall(request)
        }
        .build().create(CodeEditorApi::class.java)

    /**
     * The Settings page. Its writes go out once and may take minutes (a backup, a restore, the
     * test answer, clearing history), so they wait as long as arranging a song does.
     */
    val settings: SettingsApi = retrofit.newBuilder()
        .callFactory { request -> (if (request.method == "GET") http else httpOnceSlow).newCall(request) }
        .build().create(SettingsApi::class.java)

    /**
     * One frame of the agent screen: POST capture/raw with the viewer's body
     * ({quality, auto_start}), answered with JPEG bytes. A frame under 100 bytes is
     * empty, as AgentScreenViewer treats it; 503 means the display is not running.
     */
    suspend fun captureFrame(quality: Int = 60): ByteArray = withContext(Dispatchers.IO) {
        val url = address.apiBase.resolve(CAPTURE_PATH) ?: error("bad base")
        val body = """{"quality":$quality,"auto_start":true}""".toRequestBody("application/json".toMediaType())
        try {
            http.newCall(Request.Builder().url(url).post(body).build()).execute().use { r ->
                if (!r.isSuccessful) throw RefusalParser.parse(r.code, r.body.string(), "/$CAPTURE_PATH")
                r.body.bytes()
            }
        } catch (e: GxError) {
            throw e
        } catch (t: Throwable) {
            throw GxError.from(t)
        }
    }

    companion object {
        /** The longest [httpOnceLong] waits for an answer to start arriving. */
        const val LONG_WAIT_MINUTES = 60L
    }

    /** An absolute URL for a path the backend hands out ("/api/outputs/x.png"), or the URL itself. */
    fun resolve(url: String): String = address.apiBase.resolve(url)?.toString() ?: url

    val hasKey: Boolean get() = !key().isNullOrBlank()

    /** Runs one Retrofit call; any failure becomes a [GxError] with the backend's text. */
    suspend fun <T> call(path: String, block: suspend GuaardvarkApi.() -> retrofit2.Response<T>): T = on(api, path, block)

    /** [call] for any of this client's APIs ([chat], [approvals]). */
    suspend fun <A, T> on(service: A, path: String, block: suspend A.() -> retrofit2.Response<T>): T {
        val response = try {
            block(service)
        } catch (t: Throwable) {
            if (t is kotlinx.coroutines.CancellationException) throw t
            throw GxError.from(t)
        }
        if (response.isSuccessful) {
            return response.body() ?: throw GxError.Malformed(IllegalStateException("empty body from $path"))
        }
        val body = withContext(Dispatchers.IO) { response.errorBody()?.string() }
        throw RefusalParser.parse(response.code(), body, path)
    }

    /**
     * POST /api/auth/session at [origin] (the backend port, or the web UI port
     * through its proxy) with the saved key. Returns the Set-Cookie headers, which
     * this client's jar also keeps. Without a saved key returns an empty list.
     */
    suspend fun signIn(origin: HttpUrl = address.apiBase): List<String> = withContext(Dispatchers.IO) {
        val k = key()?.takeIf { it.isNotBlank() } ?: return@withContext emptyList()
        val url = origin.resolve("api/auth/session") ?: error("bad origin")
        val req = Request.Builder().url(url)
            .post(GxJson.encodeToString(SignInBody(k)).toRequestBody("application/json".toMediaType()))
            .build()
        try {
            http.newCall(req).execute().use { r ->
                if (!r.isSuccessful) throw RefusalParser.parse(r.code, r.body.string(), "/api/auth/session")
                r.headers("Set-Cookie")
            }
        } catch (e: GxError) {
            throw e
        } catch (t: Throwable) {
            throw GxError.from(t)
        }
    }
}
