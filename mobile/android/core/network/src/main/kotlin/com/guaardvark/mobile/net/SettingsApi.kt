package com.guaardvark.mobile.net

import kotlinx.serialization.json.JsonObject
import okhttp3.MultipartBody
import retrofit2.Response
import retrofit2.http.Body
import retrofit2.http.GET
import retrofit2.http.HTTP
import retrofit2.http.Multipart
import retrofit2.http.POST
import retrofit2.http.PUT
import retrofit2.http.Part
import retrofit2.http.Url

/**
 * The Settings page (pages/SettingsPage.jsx and components/settings/) reaches about seventy
 * routes across settings_api, model_api, meta, backups, auth, claude, agent-control,
 * interconnector and more, most of them a flag or a short object. They are read here as JSON
 * objects by path, and the screen reads each field as the page does ([payload] for the
 * success_response envelope). Writes go out once: a repeated backup, restore or key change
 * would do it twice.
 */
interface SettingsApi {
    @GET
    suspend fun get(@Url path: String): Response<JsonObject>

    @POST
    suspend fun post(@Url path: String, @Body body: JsonObject = JsonObject(emptyMap())): Response<JsonObject>

    @PUT
    suspend fun put(@Url path: String, @Body body: JsonObject = JsonObject(emptyMap())): Response<JsonObject>

    @HTTP(method = "DELETE", hasBody = true)
    suspend fun delete(@Url path: String, @Body body: JsonObject = JsonObject(emptyMap())): Response<JsonObject>

    /** POST /api/settings/branding: the logo and the nickname as the page's FormData sends them. */
    @Multipart
    @POST
    suspend fun postForm(@Url path: String, @Part parts: List<MultipartBody.Part>): Response<JsonObject>
}
