package com.guaardvark.mobile.ui.chat

import com.guaardvark.mobile.chat.ChatTurn
import com.guaardvark.mobile.chat.MediaItem
import com.guaardvark.mobile.chat.MediaKind
import com.guaardvark.mobile.chat.TurnStatus
import com.guaardvark.mobile.chat.stepsToToolCalls
import com.guaardvark.mobile.net.GxJson
import com.guaardvark.mobile.net.HistoryMessageDto
import com.guaardvark.mobile.net.PlanDto
import kotlinx.serialization.json.JsonObject
import kotlinx.serialization.json.JsonPrimitive
import kotlinx.serialization.json.booleanOrNull
import kotlinx.serialization.json.contentOrNull

/** One row of the conversation. */
sealed interface ChatItem {
    val key: String

    data class User(override val key: String, val text: String, val imageUrls: List<String> = emptyList(), val localImages: Int = 0) : ChatItem
    data class Assistant(override val key: String, val turn: ChatTurn) : ChatItem
    /** A line from the app itself (a slash command's answer, a failed send), never sent to the model. */
    data class Notice(override val key: String, val text: String, val isError: Boolean = false) : ChatItem
}

/**
 * Saved messages as ChatPage hydrates them from get_chat_history: tool steps
 * from toolCalls, pictures from generatedImages and imageUrl(s), the plan of a
 * plan message from extra_data.plan, and the turn's indicators from extra_data.
 */
fun historyToItems(messages: List<HistoryMessageDto>): List<ChatItem> = messages.mapNotNull { m ->
    when (m.role) {
        "user" -> ChatItem.User("h${m.id}", m.content, (m.imageUrls ?: listOfNotNull(m.imageUrl)))
        "assistant" -> {
            val extra = m.extraData ?: JsonObject(emptyMap())
            val plan = (extra["plan"] as? JsonObject)?.let { runCatching { GxJson.decodeFromJsonElement(PlanDto.serializer(), it) }.getOrNull() }
            val images = m.generatedImages.orEmpty().mapNotNull { img ->
                val url = (img["url"] as? JsonPrimitive)?.contentOrNull ?: return@mapNotNull null
                MediaItem(MediaKind.IMAGE, url, (img["alt"] as? JsonPrimitive)?.contentOrNull, (img["caption"] as? JsonPrimitive)?.contentOrNull)
            }
            val provenance = extra["provenance"] as? JsonObject
            ChatItem.Assistant(
                "h${m.id}",
                ChatTurn(
                    requestId = (provenance?.get("request_id") as? JsonPrimitive)?.contentOrNull,
                    messageId = m.messageId,
                    status = TurnStatus.COMPLETE,
                    content = m.content,
                    reasoning = (extra["thinking"] as? JsonPrimitive)?.contentOrNull.orEmpty(),
                    toolCalls = stepsToToolCalls(m.toolCalls.orEmpty()),
                    media = images,
                    plan = plan,
                    truncated = (extra["truncated"] as? JsonPrimitive)?.booleanOrNull == true,
                    synthesized = (extra["synthesized"] as? JsonPrimitive)?.booleanOrNull == true,
                    verified = (extra["verified"] as? JsonPrimitive)?.booleanOrNull,
                    webSearchOffer = m.webSearchOffer,
                    selfAnalysis = extra["self_analysis"] as? JsonObject,
                ),
            )
        }
        "system" -> ChatItem.Notice("h${m.id}", m.content)
        else -> null
    }
}

/** Markdown images in a reply (agent screenshots arrive this way); the text keeps the rest. */
private val MD_IMAGE = Regex("""!\[([^\]]*)]\(([^)\s]+)\)""")

fun splitImages(content: String): Pair<String, List<MediaItem>> {
    val images = MD_IMAGE.findAll(content).map { MediaItem(MediaKind.IMAGE, it.groupValues[2], it.groupValues[1], null) }.toList()
    return MD_IMAGE.replace(content, "").trim() to images
}
