package com.guaardvark.mobile.net

import okhttp3.Interceptor
import okhttp3.Response

/**
 * Cache keys for everything the phone keeps of a machine's files. Each key starts
 * with the machine's id, so two saved machines never share a cached picture or
 * clip, even when they answer at the same address; forgetting a machine removes
 * every key with its prefix.
 */
object CacheKeys {
    fun prefix(machineId: String) = "$machineId|"

    /** A picture (Coil memory and disk cache). The URL already carries the file's version (thumbnailPath's v=). */
    fun image(machineId: String, url: String) = prefix(machineId) + url

    /**
     * A clip or sound (Media3 cache). download_document's URL has no version, so the
     * file's updated_at is part of the key: an edited file is fetched again.
     */
    fun media(machineId: String, url: String, version: String?) = prefix(machineId) + url + "#" + (version ?: "")

    fun belongsTo(key: String, machineId: String) = key.startsWith(prefix(machineId))
}

/**
 * Decides what the OkHttp disk cache may keep. Only file GETs the backend answers
 * with validators (backend/api/files_api.py: download_document sends an ETag with
 * "no-cache, must-revalidate", so every reuse revalidates to a 304; get_thumbnail
 * sends an ETag and, with v=, max_age one week). Everything else, every
 * /api/auth/ route, and any answer that sets a cookie or varies on a credential
 * header is marked no-store, so OkHttp never writes it.
 */
object HttpCachePolicy {
    private val download = Regex("^/api/files/document/\\d+/download$")
    private const val THUMBNAIL = "/api/files/thumbnail"
    private val credentialHeaders = setOf("x-api-key", "cookie", "authorization", "*")

    fun pathMayBeCached(method: String, path: String): Boolean =
        method == "GET" && !path.startsWith("/api/auth/") && (download.matches(path) || path == THUMBNAIL)

    fun responseMayBeCached(response: Response): Boolean {
        val req = response.request
        if (!pathMayBeCached(req.method, req.url.encodedPath)) return false
        if (response.headers("Set-Cookie").isNotEmpty()) return false
        val vary = response.headers("Vary").flatMap { it.split(',') }.map { it.trim().lowercase() }
        return vary.none { it in credentialHeaders }
    }
}

/** Network interceptor applying [HttpCachePolicy] before OkHttp's cache sees a response. */
class HttpCachePolicyInterceptor : Interceptor {
    override fun intercept(chain: Interceptor.Chain): Response {
        val response = chain.proceed(chain.request())
        if (HttpCachePolicy.responseMayBeCached(response)) return response
        return response.newBuilder()
            .header("Cache-Control", "no-store")
            .removeHeader("Expires")
            .build()
    }
}
