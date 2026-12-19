# Rules for the release build. Retrofit, OkHttp, kotlinx.serialization, Room, Hilt, Coil and
# Media3 ship their own; what follows is only what they do not cover.

# Stack traces in a bug report stay readable after retracing.
-keepattributes SourceFile,LineNumberTable
-renamesourcefileattribute SourceFile

# Tink reads its key protos by field name.
-keepclassmembers class * extends com.google.crypto.tink.shaded.protobuf.GeneratedMessageLite { <fields>; }

# Retrofit interfaces in core:network return Response<T> from suspend functions; R8's full
# mode drops the generic signatures the converters read unless these are kept.
-keep,allowobfuscation,allowshrinking interface retrofit2.Call
-keep,allowobfuscation,allowshrinking class retrofit2.Response
-keep,allowobfuscation,allowshrinking class kotlin.coroutines.Continuation

# GxClient creates every API interface when it is built, including ones no screen calls yet
# (LongTakeApi, VideoGifApi). Retrofit's own rule keeps an interface only while one of its
# methods is used, so R8 removed those two and GxClient's constructor threw ClassCastException
# in release builds: a crash at launch once a machine was paired, and pairing itself failed.
-keepclasseswithmembers,allowobfuscation interface com.guaardvark.mobile.** { @retrofit2.http.* <methods>; }

# Optional classes named by libraries but absent on Android.
-dontwarn org.slf4j.**
-dontwarn org.json.**
-dontwarn com.google.errorprone.annotations.**
-dontwarn javax.annotation.**
