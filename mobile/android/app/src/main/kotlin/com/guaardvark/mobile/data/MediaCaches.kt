package com.guaardvark.mobile.data

import android.content.Context
import androidx.core.content.edit
import androidx.annotation.OptIn
import androidx.media3.common.util.UnstableApi
import androidx.media3.database.StandaloneDatabaseProvider
import androidx.media3.datasource.DataSource
import androidx.media3.datasource.cache.CacheDataSource
import androidx.media3.datasource.cache.LeastRecentlyUsedCacheEvictor
import androidx.media3.datasource.cache.SimpleCache
import androidx.media3.datasource.okhttp.OkHttpDataSource
import coil3.ImageLoader
import coil3.disk.DiskCache
import coil3.memory.MemoryCache
import coil3.network.okhttp.OkHttpNetworkFetcherFactory
import com.guaardvark.mobile.net.CacheKeys
import com.guaardvark.mobile.net.GxClient
import dagger.hilt.android.qualifiers.ApplicationContext
import okio.Path.Companion.toOkioPath
import java.io.File
import java.util.WeakHashMap
import java.util.concurrent.ConcurrentHashMap
import javax.inject.Inject
import javax.inject.Singleton

/** Choices for the storage limit in App settings, in MB. */
val STORAGE_LIMIT_CHOICES = listOf(256, 512, 1024, 2048, 4096)
const val DEFAULT_STORAGE_LIMIT_MB = 1024

/** What the caches hold now, in bytes, by type. */
data class StorageUse(val images: Long, val media: Long, val files: Long, val lists: Long) {
    val total: Long get() = images + media + files + lists
}

/**
 * Every file the phone keeps of its machines, all under the app's private cache
 * directory (never backed up, cleared by the system under storage pressure):
 *
 * - `cache/images/<machine>/`: Coil's disk cache, one per machine, behind one
 *   app-wide memory cache. Keys carry the machine id ([CacheKeys.image]).
 * - `cache/media/`: one Media3 SimpleCache for clips and sounds, least recently
 *   used out first, keys per machine ([CacheKeys.media]).
 * - `cache/http/<machine>/`: OkHttp's cache for file downloads, so unchanged
 *   files come back as 304s ([com.guaardvark.mobile.net.HttpCachePolicy]).
 *
 * The person sets one limit; it is shared out as [IMAGE_SHARE], [MEDIA_SHARE]
 * and [HTTP_SHARE]. Coil, Media3 and OkHttp fix a cache's size when it opens, so
 * a new limit applies the next time the app starts. Nothing here holds the API
 * key: the key is a request header, OkHttp stores only the request headers a
 * response's Vary names, and a Vary on a credential is never stored.
 */
// Media3's cache classes are marked unstable; a property delegate cannot carry the opt-in, so the class does.
@OptIn(UnstableApi::class)
@Singleton
class MediaCaches @Inject constructor(@ApplicationContext private val context: Context) {
    private val prefs = context.getSharedPreferences(PREFS, Context.MODE_PRIVATE)
    private val root: File get() = context.cacheDir

    /** The limit read when this process started; [setLimitMb] stores the next one. */
    val limitMb: Int = prefs.getInt(KEY_LIMIT, DEFAULT_STORAGE_LIMIT_MB)
    private val limitBytes = limitMb.toLong() * 1024 * 1024

    fun pendingLimitMb(): Int = prefs.getInt(KEY_LIMIT, DEFAULT_STORAGE_LIMIT_MB)
    fun setLimitMb(mb: Int) = prefs.edit { putInt(KEY_LIMIT, mb) }

    /** One memory cache for every machine's pictures: 20 % of the app's memory class. */
    val memory: MemoryCache by lazy { MemoryCache.Builder().maxSizePercent(context, 0.20).build() }

    private val imageDisks = ConcurrentHashMap<String, DiskCache>()
    private val httpCaches = ConcurrentHashMap<String, okhttp3.Cache>()
    private val loaders = WeakHashMap<GxClient, ImageLoader>()

    private fun dir(kind: String, machineId: String) = File(root, "$kind/${safe(machineId)}")

    private fun imageDisk(machineId: String): DiskCache = imageDisks.getOrPut(machineId) {
        DiskCache.Builder().directory(dir(IMAGES, machineId).toOkioPath())
            .maxSizeBytes((limitBytes * IMAGE_SHARE).toLong()).build()
    }

    /** The machine's OkHttp cache, given to its [GxClient] when the client is built. */
    fun httpCache(machineId: String): okhttp3.Cache = httpCaches.getOrPut(machineId) {
        okhttp3.Cache(dir(HTTP, machineId), (limitBytes * HTTP_SHARE).toLong())
    }

    /**
     * The one ImageLoader for [client]: its OkHttp (key header, cookie,
     * home-network checks), the shared memory cache and the machine's disk cache.
     */
    fun imageLoader(machineId: String, client: GxClient): ImageLoader = synchronized(loaders) {
        loaders.getOrPut(client) {
            ImageLoader.Builder(context)
                .memoryCache { memory }
                .diskCache { imageDisk(machineId) }
                .components { add(OkHttpNetworkFetcherFactory(callFactory = { client.http })) }
                .build()
        }
    }

    @OptIn(UnstableApi::class)
    private val mediaCache: SimpleCache by lazy {
        SimpleCache(File(root, MEDIA), LeastRecentlyUsedCacheEvictor((limitBytes * MEDIA_SHARE).toLong()), StandaloneDatabaseProvider(context))
    }

    /**
     * Media3 reads through the cache first: a replay or a seek back never touches
     * the network. Upstream is the machine's OkHttp without its HTTP cache (Range
     * answers are 206s, which OkHttp does not keep anyway, and the bytes are already
     * kept here).
     */
    @OptIn(UnstableApi::class)
    fun mediaDataSource(machineId: String, client: GxClient, version: String?): DataSource.Factory =
        CacheDataSource.Factory()
            .setCache(mediaCache)
            .setUpstreamDataSourceFactory(OkHttpDataSource.Factory(client.http.newBuilder().cache(null).build()))
            .setCacheKeyFactory { spec -> CacheKeys.media(machineId, spec.uri.toString(), version) }
            .setFlags(CacheDataSource.FLAG_IGNORE_CACHE_ON_ERROR)

    fun use(listsBytes: Long): StorageUse = StorageUse(
        images = File(root, IMAGES).sizeOnDisk(),
        media = File(root, MEDIA).sizeOnDisk(),
        files = File(root, HTTP).sizeOnDisk(),
        lists = listsBytes,
    )

    /** Removes one machine's pictures, clips and cached downloads. */
    @OptIn(UnstableApi::class)
    fun forget(machineId: String) {
        memory.keys.filter { CacheKeys.belongsTo(it.key, machineId) }.forEach { memory.remove(it) }
        imageDisks.remove(machineId)?.let { it.clear(); it.shutdown() }
        dir(IMAGES, machineId).deleteRecursively()
        httpCaches.remove(machineId)?.let { runCatching { it.evictAll(); it.close() } }
        dir(HTTP, machineId).deleteRecursively()
        mediaCache.keys.filter { CacheKeys.belongsTo(it, machineId) }.forEach { mediaCache.removeResource(it) }
    }

    /** Clear in App settings: every machine's cached files. */
    @OptIn(UnstableApi::class)
    fun clearAll() {
        memory.clear()
        imageDisks.values.forEach { it.clear() }
        File(root, IMAGES).listFiles()?.filter { d -> imageDisks.keys.none { safe(it) == d.name } }?.forEach { it.deleteRecursively() }
        httpCaches.values.forEach { runCatching { it.evictAll() } }
        File(root, HTTP).listFiles()?.filter { d -> httpCaches.keys.none { safe(it) == d.name } }?.forEach { it.deleteRecursively() }
        mediaCache.keys.toList().forEach { mediaCache.removeResource(it) }
    }

    companion object {
        const val PREFS = "gx_storage"
        const val KEY_LIMIT = "limit_mb"
        const val IMAGES = "images"
        const val MEDIA = "media"
        const val HTTP = "http"
        const val IMAGE_SHARE = 0.35
        const val MEDIA_SHARE = 0.50
        const val HTTP_SHARE = 0.15

        /** A machine id as a directory name: ids are UUIDs, anything else is reduced to safe characters. */
        fun safe(machineId: String) = machineId.replace(Regex("[^A-Za-z0-9_-]"), "_")
    }
}

private fun File.sizeOnDisk(): Long = if (!exists()) 0L else walkTopDown().filter { it.isFile }.sumOf { it.length() }
