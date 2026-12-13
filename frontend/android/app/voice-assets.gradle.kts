import groovy.json.JsonSlurper
import java.io.OutputStream
import java.net.URI
import java.nio.file.Files
import java.nio.file.StandardCopyOption
import java.security.DigestInputStream
import java.security.MessageDigest
import java.util.HexFormat

// Android builds must also work on Flutter-only machines without Python.
val model = file("../../../weights/onnx/phowhisper-tiny")
val manifest = model.resolve("manifest.json")
val bundle = file("../../assets/models/phowhisper-tiny")
val release = "https://github.com/Drista4real/Project1/releases/download/model3-phowhisper-tiny-int8-v1"
val names = listOf("encoder.int8.onnx", "decoder.int8.onnx", "tokens.txt")
val offline = gradle.startParameter.isOffline

fun File.matchesArtifact(info: Map<*, *>): Boolean {
    if (!isFile || length() != (info["bytes"] as Number).toLong()) return false
    val digest = MessageDigest.getInstance("SHA-256")
    DigestInputStream(inputStream(), digest).use { it.transferTo(OutputStream.nullOutputStream()) }
    return HexFormat.of().formatHex(digest.digest()) == info["sha256"]
}

val prepareVoiceAssets = tasks.register("prepareVoiceAssets") {
    inputs.file(manifest)
    inputs.property("release", release)
    outputs.files((names + "manifest.json").map { bundle.resolve(it) })
    doLast {
        val artifacts = (JsonSlurper().parse(manifest) as Map<*, *>)["artifacts"] as Map<*, *>
        bundle.mkdirs()
        for (name in names) {
            val info = artifacts[name] as Map<*, *>
            val target = bundle.resolve(name)
            if (target.matchesArtifact(info)) continue
            val local = model.resolve(name)
            val staged = temporaryDir.resolve(name)
            if (local.matchesArtifact(info)) {
                local.copyTo(staged, overwrite = true)
            } else {
                check(!offline) { "Missing PhoWhisper $name. See docs/MODEL3_SETUP.md before building offline." }
                logger.lifecycle("Downloading PhoWhisper $name for offline voice input")
                val connection = URI("$release/$name").toURL().openConnection()
                connection.connectTimeout = 15000
                connection.readTimeout = 120000
                connection.getInputStream().use { input ->
                    staged.outputStream().use { input.copyTo(it) }
                }
            }
            check(staged.matchesArtifact(info)) { "Invalid PhoWhisper $name. See docs/MODEL3_SETUP.md." }
            Files.move(staged.toPath(), target.toPath(), StandardCopyOption.REPLACE_EXISTING)
        }
        manifest.copyTo(bundle.resolve("manifest.json"), overwrite = true)
    }
}

// Flutter snapshots the asset directory during compilation, before APK packaging.
tasks.matching { it.name.startsWith("compileFlutterBuild") }.configureEach {
    dependsOn(prepareVoiceAssets)
    inputs.files(prepareVoiceAssets)
}
