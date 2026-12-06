package io.github.aaron_gh.sandfly.screenreader

import android.accessibilityservice.AccessibilityService
import android.content.ClipData
import android.content.ClipboardManager
import android.content.Context
import android.os.Handler
import android.os.Looper
import android.os.ParcelFileDescriptor
import android.os.PersistableBundle
import androidx.core.content.FileProvider
import androidx.core.view.accessibility.AccessibilityNodeInfoCompat
import io.github.aaron_gh.sandfly.libraries.utils.log.LogUtils
import io.github.aaron_gh.sandfly.screenreader.preference.PreferencesActivityUtils
import io.github.aaron_gh.sandfly.screenreader.scripting.ItemInspector
import io.github.aaron_gh.sandfly.utils.ClipboardHistory
import io.github.aaron_gh.sandfly.utils.Logger
import io.github.aaron_gh.sandfly.utils.TreeDebug
import java.io.File
import java.io.IOException
import java.io.PrintWriter
import java.util.Locale
import java.util.concurrent.LinkedBlockingQueue
import java.util.concurrent.ThreadPoolExecutor
import java.util.concurrent.TimeUnit
import java.util.function.Consumer

object ScreenTreeDebug {
  enum class Action { DUMP, COPY_DEBUG, COPY_SCREEN }

  @JvmStatic
  fun enabled(context: Context): Boolean =
    PreferencesActivityUtils.getDiagnosticPref(
      context, R.string.pref_tree_debug_key, R.bool.pref_tree_debug_default,
    )

  @JvmStatic
  fun run(service: AccessibilityService, action: Action): String {
    if (!enabled(service)) return service.getString(R.string.screen_tree_debug_disabled)
    val root = service.rootInActiveWindow?.let(AccessibilityNodeInfoCompat::wrap)
      ?: return service.getString(R.string.script_tree_none)
    val text =
      if (action == Action.COPY_SCREEN) {
        val tree = ItemInspector.screenTree(service, root)
          ?: return service.getString(R.string.script_tree_none)
        ItemInspector.treeText(tree.first)
      } else {
        render(root)
      }
    if (!enabled(service)) return service.getString(R.string.screen_tree_debug_disabled)
    if (action == Action.DUMP) return text

    return try {
      if (text.length > ClipboardHistory.MAX_LENGTH) {
        val file = copyLargeTree(service, text)
          ?: return service.getString(R.string.screen_tree_debug_disabled)
        if (action == Action.COPY_SCREEN) ClipboardHistory.record(service, text)
        removeOldReports(service, file)
        return service.getString(R.string.screen_tree_copied_file)
      }
      val copied =
        if (action == Action.COPY_SCREEN) {
          ClipboardHistory.copy(service, text)
        } else {
          val clipboard = service.getSystemService(ClipboardManager::class.java)
            ?: return service.getString(
              R.string.screen_tree_copy_failed, service.getString(R.string.screen_tree_clipboard_unavailable),
            )
          val clip = ClipData.newPlainText(service.getString(R.string.script_tree_clip_label), text)
          clip.description.extras = PersistableBundle().apply {
            putBoolean("android.content.extra.IS_SENSITIVE", true)
          }
          clipboard.setPrimaryClip(clip)
          true
        }
      if (copied) {
        removeOldReports(service, null)
        service.getString(R.string.screen_tree_copied)
      }
      else service.getString(
        R.string.screen_tree_copy_failed, service.getString(R.string.screen_tree_clipboard_unavailable),
      )
    } catch (error: IOException) {
      service.getString(R.string.screen_tree_copy_failed, error.message ?: error.javaClass.simpleName)
    } catch (error: RuntimeException) {
      service.getString(R.string.screen_tree_copy_failed, error.message ?: error.javaClass.simpleName)
    }
  }

  private fun copyLargeTree(context: Context, text: String): File? {
    val clipboard = context.getSystemService(ClipboardManager::class.java)
      ?: throw IOException(context.getString(R.string.screen_tree_clipboard_unavailable))
    val dir = File(context.cacheDir, "screen_tree")
    if (!dir.isDirectory && !dir.mkdirs() && !dir.isDirectory) {
      throw IOException("Could not create the screen tree cache")
    }
    val file = File.createTempFile("screen-tree-", ".txt", dir)
    var copied = false
    try {
      file.writeText(text, Charsets.UTF_8)
      val uri = FileProvider.getUriForFile(context, context.packageName + ".providers.FileProvider", file)
      val clip = ClipData.newUri(context.contentResolver, context.getString(R.string.script_tree_clip_label), uri)
      clip.description.extras = PersistableBundle().apply {
        putBoolean("android.content.extra.IS_SENSITIVE", true)
      }
      if (!enabled(context)) return null
      clipboard.setPrimaryClip(clip)
      copied = true
      return file
    } finally {
      if (!copied) deleteReport(file)
    }
  }

  private fun removeOldReports(context: Context, keep: File?) {
    val dir = File(context.cacheDir, "screen_tree")
    if (!dir.exists()) return
    val files = dir.listFiles()
    if (files == null) {
      LogUtils.w("ScreenTreeDebug", "Could not list cached screen tree reports")
      return
    }
    files.filter { it != keep && it.name.startsWith("screen-tree-") && it.name.endsWith(".txt") }
      .forEach(::deleteReport)
  }

  private fun deleteReport(file: File) {
    if (file.exists() && !file.delete()) {
      LogUtils.w("ScreenTreeDebug", "Could not remove cached screen tree report: %s", file)
    }
  }

  @JvmStatic
  fun copyAsync(service: AccessibilityService, done: Consumer<String>) {
    val main = Handler(Looper.getMainLooper())
    worker.execute {
      val message =
        try {
          run(service, Action.COPY_DEBUG)
        } catch (error: RuntimeException) {
          service.getString(R.string.screen_tree_dump_failed, error.message ?: error.javaClass.simpleName)
        }
      main.post { done.accept(message) }
    }
  }

  @JvmStatic
  fun dumpAsync(
    fd: ParcelFileDescriptor,
    args: Set<String>,
    components: List<DumpComponent>,
  ) {
    worker.execute {
      PrintWriter(ParcelFileDescriptor.AutoCloseOutputStream(fd)).use { writer ->
        val logger = Logger { format, values ->
          writer.println(String.format(Locale.ROOT, format, *(values ?: emptyArray())))
        }
        try {
          SandFlyServiceDumpHelper.dump(logger, args, components)
        } catch (error: RuntimeException) {
          writer.println("Screen tree dump failed: ${error.message ?: error.javaClass.simpleName}")
        }
      }
    }
  }

  internal fun render(root: AccessibilityNodeInfoCompat): String {
    val text = StringBuilder()
    val logger = Logger { format, args ->
      text.append(String.format(Locale.ROOT, format, *(args ?: emptyArray()))).append('\n')
    }
    logger.log("Package: %s", root.packageName)
    logger.log("------------Node tree------------")
    TreeDebug.logNodeTree(root, logger)
    logger.log("------------Node tree traversal order----------")
    TreeDebug.logOrderedTraversalTree(root, logger, null, true)
    return text.toString()
  }

  private val worker by lazy {
    ThreadPoolExecutor(0, 1, 30, TimeUnit.SECONDS, LinkedBlockingQueue<Runnable>())
  }
}
