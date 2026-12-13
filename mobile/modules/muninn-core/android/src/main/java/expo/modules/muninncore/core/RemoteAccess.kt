// Protocol v8 helpers for PCs: recordings list / chunked download and profile-name checks.
// Kept in its own file so SessionManager.kt stays close to the Android parity branch.
package expo.modules.muninncore.core

import io.imuninn.proto.ControlMessage
import io.imuninn.proto.Error as PbError
import io.imuninn.proto.ReadRecording
import io.imuninn.proto.RecordingChunk
import io.imuninn.proto.RecordingInfo
import java.io.RandomAccessFile

object RemoteAccess {
  const val DEFAULT_CHUNK = 256 * 1024
  const val MAX_CHUNK = 1024 * 1024

  fun error(code: Int, message: String): PbError = PbError.newBuilder().setCode(code).setMessage(message).build()

  /** Plain names only: no path separators, nothing hidden. */
  fun validName(name: String): Boolean =
    name.isNotBlank() && !name.contains('/') && !name.contains('\\') && !name.startsWith(".")

  fun recordingInfos(file: FileSink): List<RecordingInfo> {
    val active = if (file.isRecording) file.file?.name else null
    return (file.directory.listFiles() ?: emptyArray())
      .filter { it.extension == "imuninn" }
      .sortedByDescending { it.name }
      .map {
        RecordingInfo.newBuilder().setName(it.name).setBytes(it.length())
          .setModifiedUnixMs(it.lastModified()).setActive(it.name == active).build()
      }
  }

  /** Fills `reply` with one chunk or an Error. The file being recorded is refused. */
  fun readRecording(file: FileSink, r: ReadRecording, reply: ControlMessage.Builder) {
    val f = java.io.File(file.directory, r.name)
    if (!validName(r.name) || !r.name.endsWith(".imuninn") || !f.isFile || f.parentFile?.canonicalPath != file.directory.canonicalPath) {
      reply.error = error(404, "no recording named ${r.name}"); return
    }
    if (file.isRecording && file.file?.name == r.name) {
      reply.error = error(409, "${r.name} is being recorded; stop recording first"); return
    }
    val want = if (r.length == 0) DEFAULT_CHUNK else minOf(r.length, MAX_CHUNK)
    try {
      RandomAccessFile(f, "r").use { raf ->
        val total = raf.length()
        val offset = minOf(r.offset, total)
        raf.seek(offset)
        val buf = ByteArray(minOf(want.toLong(), total - offset).toInt())
        raf.readFully(buf)
        reply.recordingChunk = RecordingChunk.newBuilder().setName(r.name).setOffset(offset)
          .setData(com.google.protobuf.ByteString.copyFrom(buf)).setTotalBytes(total)
          .setEof(offset + buf.size >= total).build()
      }
    } catch (e: Exception) {
      reply.error = error(500, "cannot read ${r.name}: $e")
    }
  }
}
