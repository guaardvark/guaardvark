package com.guaardvark.mobile.data

import android.content.Context
import android.net.Uri
import android.provider.DocumentsContract

/** A file inside a folder the person picked, with its path from that folder ("Trip/day 1/a.jpg"). */
data class TreeFile(val uri: Uri, val name: String, val relativePath: String, val size: Long?, val mime: String?)

/** The folder's own name and every file below it; a hidden sub-folder is listed in [hiddenDirs] and not entered. */
data class TreeListing(val name: String, val files: List<TreeFile>, val hiddenDirs: Int)

/**
 * Walks a folder picked with ACTION_OPEN_DOCUMENT_TREE through DocumentsContract, as the web
 * page walks a dropped folder: every level, file paths kept relative to the picked folder with
 * its name first, and a folder whose name starts with "." counted once and never entered.
 */
fun walkTree(context: Context, tree: Uri): TreeListing {
    val resolver = context.contentResolver
    val rootId = DocumentsContract.getTreeDocumentId(tree)
    val rootName = resolver.query(
        DocumentsContract.buildDocumentUriUsingTree(tree, rootId),
        arrayOf(DocumentsContract.Document.COLUMN_DISPLAY_NAME), null, null, null,
    )?.use { c -> if (c.moveToFirst()) c.getString(0) else null } ?: rootId.substringAfterLast(':').substringAfterLast('/')
    val files = mutableListOf<TreeFile>()
    var hidden = 0
    val queue = ArrayDeque(listOf(rootId to rootName))
    val cols = arrayOf(
        DocumentsContract.Document.COLUMN_DOCUMENT_ID, DocumentsContract.Document.COLUMN_DISPLAY_NAME,
        DocumentsContract.Document.COLUMN_MIME_TYPE, DocumentsContract.Document.COLUMN_SIZE,
    )
    while (queue.isNotEmpty()) {
        val (docId, prefix) = queue.removeFirst()
        resolver.query(DocumentsContract.buildChildDocumentsUriUsingTree(tree, docId), cols, null, null, null)?.use { c ->
            while (c.moveToNext()) {
                val id = c.getString(0) ?: continue
                val name = c.getString(1) ?: continue
                val mime = c.getString(2)
                if (mime == DocumentsContract.Document.MIME_TYPE_DIR) {
                    if (name.startsWith(".")) hidden++ else queue.addLast(id to "$prefix/$name")
                } else {
                    val size = if (c.isNull(3)) null else c.getLong(3)
                    files += TreeFile(DocumentsContract.buildDocumentUriUsingTree(tree, id), name, "$prefix/$name", size, mime)
                }
            }
        }
    }
    return TreeListing(rootName, files.sortedBy { it.relativePath }, hidden)
}
