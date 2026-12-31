package com.guaardvark.mobile.data

import android.content.ContentValues
import android.content.Context
import android.content.Intent
import android.media.MediaScannerConnection
import android.net.Uri
import android.os.Build
import android.os.Environment
import android.provider.MediaStore
import android.provider.OpenableColumns
import android.webkit.MimeTypeMap
import androidx.core.content.FileProvider
import com.guaardvark.mobile.net.GxClient
import com.guaardvark.mobile.net.TransferProgress
import com.guaardvark.mobile.net.download
import java.io.File
import java.io.OutputStream

/** A file on the phone a person picked or shared: its content URI, display name, size and type. */
data class LocalFile(val uri: Uri, val name: String, val size: Long?, val mime: String?)

/** Reads what the system knows about [uri] (OpenableColumns); never the content. */
fun describe(context: Context, uri: Uri): LocalFile {
    var name: String? = null
    var size: Long? = null
    runCatching {
        context.contentResolver.query(uri, arrayOf(OpenableColumns.DISPLAY_NAME, OpenableColumns.SIZE), null, null, null)?.use { c ->
            if (c.moveToFirst()) {
                val n = c.getColumnIndex(OpenableColumns.DISPLAY_NAME)
                val s = c.getColumnIndex(OpenableColumns.SIZE)
                if (n >= 0 && !c.isNull(n)) name = c.getString(n)
                if (s >= 0 && !c.isNull(s)) size = c.getLong(s)
            }
        }
    }
    val mime = context.contentResolver.getType(uri)
    val fallback = uri.lastPathSegment?.substringAfterLast('/')?.takeIf { it.isNotBlank() } ?: "shared"
    val withExt = name ?: (fallback + (MimeTypeMap.getSingleton().getExtensionFromMimeType(mime)?.let { ".$it" } ?: ""))
    return LocalFile(uri, safeName(withExt), size, mime)
}

/** A file name the backend accepts (files_api.py:document_name_problem): no path parts or reserved characters. */
fun safeName(name: String): String {
    val cleaned = name.substringAfterLast('/').substringAfterLast('\\')
        .map { if (it in "<>:\"/\\|?*" || it.code < 32) '_' else it }.joinToString("")
        .trim().trimEnd('.', ' ').trimStart('.')
    return cleaned.take(200).ifEmpty { "shared" }
}

/** Where a saved file lands, by kind, so it shows up in the phone's gallery, music or Downloads. */
enum class SaveFolder(val collectionDir: String) {
    PICTURES(Environment.DIRECTORY_PICTURES), MOVIES(Environment.DIRECTORY_MOVIES),
    MUSIC(Environment.DIRECTORY_MUSIC), DOWNLOADS(Environment.DIRECTORY_DOWNLOADS);

    /** The folder as a person finds it in a file manager, e.g. "Pictures/Guaardvark". */
    val shown: String get() = "$collectionDir/$APP_FOLDER"

    companion object {
        const val APP_FOLDER = "Guaardvark"
        fun forKind(kind: String): SaveFolder = when (kind) {
            "image" -> PICTURES
            "video" -> MOVIES
            "audio" -> MUSIC
            else -> DOWNLOADS
        }
    }
}

fun mimeFor(name: String): String =
    // Android's own table has no entry for 3D models on many versions.
    if (name.endsWith(".glb", ignoreCase = true)) "model/gltf-binary"
    else MimeTypeMap.getSingleton().getMimeTypeFromExtension(name.substringAfterLast('.', "").lowercase()) ?: "application/octet-stream"

/** This phone could not write the file (usually no room left), as opposed to the machine not sending it. */
class PhoneStorageException(cause: Throwable?) : java.io.IOException("this phone could not store the file", cause) {
    companion object {
        /** Network code wraps whatever stopped a transfer, so the causes are read too. */
        fun within(t: Throwable): Boolean = generateSequence(t) { it.cause }.take(8).any { it is PhoneStorageException }
    }
}

/** The same stream, whose own write failures say so ([PhoneStorageException]). */
fun OutputStream.guarded(): OutputStream = object : OutputStream() {
    private inline fun <T> local(block: () -> T): T = try { block() } catch (e: java.io.IOException) { throw PhoneStorageException(e) }
    override fun write(b: Int) = local { this@guarded.write(b) }
    override fun write(b: ByteArray, off: Int, len: Int) = local { this@guarded.write(b, off, len) }
    override fun flush() = local { this@guarded.flush() }
    override fun close() = local { this@guarded.close() }
}

/**
 * Downloads a machine file into the phone's shared storage (MediaStore on
 * Android 10+, the public folder below that, which needs WRITE_EXTERNAL_STORAGE)
 * under [SaveFolder.shown]. Returns the saved item's URI.
 */
suspend fun saveToPhone(context: Context, client: GxClient, path: String, name: String, kind: String, progress: TransferProgress?): Uri =
    saveToPhone(context, name, kind) { out -> client.download(path, out, progress) }

/** The same for bytes from anywhere: [write] fills the file, and a failed one leaves nothing behind. */
suspend fun saveToPhone(context: Context, name: String, kind: String, write: suspend (OutputStream) -> Unit): Uri {
    val folder = SaveFolder.forKind(kind)
    // MediaStore numbers a second "x.glb" as "x.glb (1)" when Android itself does not know the
    // extension; as plain bytes it becomes "x (1).glb", which other apps still open.
    val known = MimeTypeMap.getSingleton().hasExtension(name.substringAfterLast('.', "").lowercase())
    val mime = if (known) mimeFor(name) else "application/octet-stream"
    val resolver = context.contentResolver
    if (Build.VERSION.SDK_INT >= Build.VERSION_CODES.Q) {
        val collection = when (folder) {
            SaveFolder.PICTURES -> MediaStore.Images.Media.getContentUri(MediaStore.VOLUME_EXTERNAL_PRIMARY)
            SaveFolder.MOVIES -> MediaStore.Video.Media.getContentUri(MediaStore.VOLUME_EXTERNAL_PRIMARY)
            SaveFolder.MUSIC -> MediaStore.Audio.Media.getContentUri(MediaStore.VOLUME_EXTERNAL_PRIMARY)
            SaveFolder.DOWNLOADS -> MediaStore.Downloads.getContentUri(MediaStore.VOLUME_EXTERNAL_PRIMARY)
        }
        val values = ContentValues().apply {
            put(MediaStore.MediaColumns.DISPLAY_NAME, name)
            put(MediaStore.MediaColumns.MIME_TYPE, mime)
            put(MediaStore.MediaColumns.RELATIVE_PATH, folder.shown)
            put(MediaStore.MediaColumns.IS_PENDING, 1)
        }
        val uri = resolver.insert(collection, values) ?: error("MediaStore refused $name")
        try {
            resolver.openOutputStream(uri)?.guarded()?.use { out -> write(out) } ?: error("cannot write $name")
            resolver.update(uri, ContentValues().apply { put(MediaStore.MediaColumns.IS_PENDING, 0) }, null, null)
            return uri
        } catch (t: Throwable) {
            resolver.delete(uri, null, null)
            throw t
        }
    }
    @Suppress("DEPRECATION")
    val dir = File(Environment.getExternalStoragePublicDirectory(folder.collectionDir), SaveFolder.APP_FOLDER).apply { mkdirs() }
    val file = uniqueFile(dir, name)
    try {
        file.outputStream().guarded().use { out -> write(out) }
    } catch (t: Throwable) {
        file.delete()
        throw t
    }
    MediaScannerConnection.scanFile(context, arrayOf(file.absolutePath), arrayOf(mime), null)
    return Uri.fromFile(file)
}

private fun uniqueFile(dir: File, name: String): File {
    var f = File(dir, name)
    var i = 1
    val stem = name.substringBeforeLast('.')
    val ext = name.substringAfterLast('.', "").let { if (it.isEmpty()) "" else ".$it" }
    while (f.exists()) f = File(dir, "$stem (${i++})$ext")
    return f
}

/**
 * The app's private copies of machine files handed to another app (share or
 * open), under cache/shared/: excluded from backup, cleared by the system, and
 * replaced on the next hand-off. Exposed only through the FileProvider.
 */
object HandOff {
    private const val DIR = "shared"

    fun authority(context: Context) = "${context.packageName}.files"

    /** Downloads [path] into the cache and returns a content URI another app may read once granted. */
    suspend fun fetch(context: Context, client: GxClient, path: String, name: String, progress: TransferProgress?): Uri =
        put(context, name) { out -> client.download(path, out, progress) }

    /** The same for bytes from anywhere: [write] fills the copy. */
    suspend fun put(context: Context, name: String, write: suspend (OutputStream) -> Unit): Uri {
        val dir = File(context.cacheDir, DIR).apply { mkdirs() }
        dir.listFiles()?.filter { System.currentTimeMillis() - it.lastModified() > 60 * 60 * 1000 }?.forEach { it.delete() }
        val file = File(dir, safeName(name))
        try {
            file.outputStream().guarded().use { out -> write(out) }
        } catch (t: Throwable) {
            file.delete()
            throw t
        }
        return FileProvider.getUriForFile(context, authority(context), file)
    }

    /** [text] travels with the file (a caption in the apps that take one). */
    fun shareIntent(uri: Uri, name: String, text: String? = null): Intent =
        Intent.createChooser(
            Intent(Intent.ACTION_SEND).setType(mimeFor(name)).putExtra(Intent.EXTRA_STREAM, uri)
                .apply { if (text != null) putExtra(Intent.EXTRA_TEXT, text) }
                // The sheet's own preview reads the file through this.
                .apply { clipData = android.content.ClipData.newRawUri(name, uri) }
                .addFlags(Intent.FLAG_GRANT_READ_URI_PERMISSION),
            null,
        )

    /** Several files in one share. The type is the one they have in common, down to "any file". */
    fun shareManyIntent(uris: List<Uri>, names: List<String>): Intent {
        val types = names.map { mimeFor(it) }
        val type = when {
            types.distinct().size == 1 -> types.first()
            types.map { it.substringBefore('/') }.distinct().size == 1 -> types.first().substringBefore('/') + "/*"
            else -> "*/*"
        }
        val clip = android.content.ClipData.newRawUri(names.first(), uris.first()).apply {
            uris.drop(1).forEach { addItem(android.content.ClipData.Item(it)) }
        }
        return Intent.createChooser(
            Intent(Intent.ACTION_SEND_MULTIPLE).setType(type).putParcelableArrayListExtra(Intent.EXTRA_STREAM, ArrayList(uris))
                .apply { clipData = clip }.addFlags(Intent.FLAG_GRANT_READ_URI_PERMISSION),
            null,
        )
    }

    fun viewIntent(uri: Uri, name: String): Intent =
        Intent(Intent.ACTION_VIEW).setDataAndType(uri, mimeFor(name)).addFlags(Intent.FLAG_GRANT_READ_URI_PERMISSION)
}
