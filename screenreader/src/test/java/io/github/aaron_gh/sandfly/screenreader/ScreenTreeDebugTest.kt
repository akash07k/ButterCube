package io.github.aaron_gh.sandfly.screenreader

import android.accessibilityservice.AccessibilityService
import android.content.ClipData
import android.content.ClipboardManager
import android.content.Context
import android.content.res.Configuration
import android.net.Uri
import android.os.ParcelFileDescriptor
import android.view.accessibility.AccessibilityEvent
import android.view.accessibility.AccessibilityNodeInfo
import androidx.core.content.FileProvider
import androidx.core.view.accessibility.AccessibilityNodeInfoCompat
import io.github.aaron_gh.sandfly.utils.ClipboardHistory
import io.github.aaron_gh.sandfly.utils.SharedPreferencesUtils
import java.io.File
import java.util.Locale
import java.util.concurrent.TimeUnit
import org.junit.Assert.assertEquals
import org.junit.Assert.assertFalse
import org.junit.Assert.assertTrue
import org.junit.Assume.assumeFalse
import org.junit.Test
import org.junit.runner.RunWith
import org.robolectric.Robolectric
import org.robolectric.RobolectricTestRunner
import org.robolectric.Shadows.shadowOf
import org.robolectric.annotation.Config
import org.robolectric.annotation.Implementation
import org.robolectric.annotation.Implements
import org.robolectric.annotation.RealObject

@RunWith(RobolectricTestRunner::class)
@Config(sdk = [34])
class ScreenTreeDebugTest {
  @Implements(value = FileProvider::class, isInAndroidSdk = false)
  class PortableFileProvider {
    @RealObject private lateinit var provider: FileProvider

    @Implementation
    fun getType(uri: Uri): String = "text/plain"

    @Implementation
    fun openFile(uri: Uri, mode: String): ParcelFileDescriptor =
      ParcelFileDescriptor.open(
        File(File(provider.context!!.cacheDir, "screen_tree"), uri.lastPathSegment!!),
        ParcelFileDescriptor.MODE_READ_ONLY,
      )

    companion object {
      var fail = false
      var onGetUri: (() -> Unit)? = null

      @Implementation
      @JvmStatic
      fun getUriForFile(context: Context, authority: String, file: File): Uri {
        if (fail) throw IllegalArgumentException("Provider unavailable")
        onGetUri?.invoke()
        return Uri.Builder().scheme("content").authority(authority).appendPath(file.name).build()
      }
    }
  }

  class TestService : AccessibilityService() {
    var root: AccessibilityNodeInfo? = null
    override fun getRootInActiveWindow(): AccessibilityNodeInfo? = root
    override fun onAccessibilityEvent(event: AccessibilityEvent?) {}
    override fun onInterrupt() {}
  }

  private val service = Robolectric.buildService(TestService::class.java).get()
  private val prefs = SharedPreferencesUtils.getSharedPreferences(service)
  private val clipboard = service.getSystemService(ClipboardManager::class.java)

  @Test
  fun untranslatedConsentWarningIncludesAllExposurePaths() {
    val configuration = Configuration(service.resources.configuration).apply { setLocale(Locale.FRENCH) }
    val localized = service.createConfigurationContext(configuration)
    val warning = localized.getString(R.string.dialog_message_enable_tree_debug_sensitive)
    assertTrue(warning.contains("device logs, ADB, and the clipboard"))
    assertFalse(localized.getString(R.string.dialog_message_enable_tree_debug).contains("ADB"))
  }

  private fun enable() {
    prefs.edit().putBoolean(service.getString(R.string.pref_tree_debug_key), true).commit()
  }

  private fun tree() {
    val root = AccessibilityNodeInfo.obtain().apply {
      className = "android.widget.FrameLayout"
      packageName = "example.app"
      isVisibleToUser = true
    }
    val child = AccessibilityNodeInfo.obtain().apply {
      className = "android.widget.Button"
      text = "Send 100%"
      viewIdResourceName = "example.app:id/send"
      isVisibleToUser = true
      isClickable = true
      addAction(AccessibilityNodeInfo.AccessibilityAction.ACTION_CLICK)
      addAction(AccessibilityNodeInfo.AccessibilityAction(123456, "Custom action"))
    }
    shadowOf(root).addChild(child)
    service.root = root
  }

  @Test
  fun disabledCommandsDoNotReadOrReplaceTheClipboard() {
    clipboard.setPrimaryClip(ClipData.newPlainText("old", "previous"))
    tree()
    for (action in ScreenTreeDebug.Action.entries) {
      assertEquals("Enable node tree debugging first", ScreenTreeDebug.run(service, action))
      assertEquals("previous", clipboard.primaryClip!!.getItemAt(0).text)
    }
  }

  @Test
  fun missingWindowDoesNotReplaceClipboard() {
    enable()
    clipboard.setPrimaryClip(ClipData.newPlainText("old", "previous"))
    assertEquals("No window to copy", ScreenTreeDebug.run(service, ScreenTreeDebug.Action.COPY_DEBUG))
    assertEquals("previous", clipboard.primaryClip!!.getItemAt(0).text)
  }

  @Test
  fun detailedDumpAndCopyIncludeTheHierarchyActionsAndTraversal() {
    enable()
    tree()
    val dump = ScreenTreeDebug.run(service, ScreenTreeDebug.Action.DUMP)
    assertTrue(dump, dump.contains("Package: example.app"))
    assertTrue(dump, dump.contains("Node tree------------"))
    assertTrue(dump, dump.contains("Node tree traversal order"))
    assertTrue(dump, dump.contains("example.app:id/send"))
    assertTrue(dump, dump.contains("TEXT{Send 100%}"))
    assertTrue(dump, dump.contains("123456=Custom action"))
    assertTrue(dump, dump.indexOf("FrameLayout") < dump.indexOf("Button"))
    clipboard.setPrimaryClip(ClipData.newPlainText("old", "previous"))
    assertEquals("Screen tree copied", ScreenTreeDebug.run(service, ScreenTreeDebug.Action.COPY_DEBUG))
    assertEquals(dump, clipboard.primaryClip!!.getItemAt(0).text)
    assertTrue(clipboard.primaryClip!!.description.extras!!.getBoolean("android.content.extra.IS_SENSITIVE"))
  }

  @Test
  fun webDescendantsAppearInEstimatedTraversalOrder() {
    val root = AccessibilityNodeInfo.obtain().apply {
      className = "android.webkit.WebView"
      isVisibleToUser = true
      addAction(AccessibilityNodeInfo.ACTION_NEXT_HTML_ELEMENT)
      addAction(AccessibilityNodeInfo.ACTION_PREVIOUS_HTML_ELEMENT)
    }
    val child = AccessibilityNodeInfo.obtain().apply {
      className = "android.widget.Button"
      text = "Web link"
      isVisibleToUser = true
    }
    shadowOf(root).addChild(child)
    val output = ScreenTreeDebug.render(AccessibilityNodeInfoCompat.wrap(root))
      .substringAfter("Node tree traversal order")
    assertTrue(output, output.contains("TEXT{Web link}"))
    assertTrue(output, output.contains("Web content order is estimated"))
  }

  @Test
  @Config(shadows = [PortableFileProvider::class])
  fun largeCopyUsesAReadableFileAndSmallCopyRemovesIt() = checkLargeCopy()

  @Test
  fun largeCopyUsesConfiguredFileProvider() {
    // AndroidX FileProvider assumes Android's slash separator, which Robolectric on Windows lacks.
    assumeFalse(System.getProperty("os.name").startsWith("Windows"))
    checkLargeCopy()
  }

  private fun checkLargeCopy() {
    enable()
    service.root = AccessibilityNodeInfo.obtain().apply {
      className = "android.widget.TextView"
      text = "x".repeat(120_000)
      isVisibleToUser = true
    }
    clipboard.setPrimaryClip(ClipData.newPlainText("old", "previous"))
    assertEquals("Screen tree copied as a temporary file", ScreenTreeDebug.run(service, ScreenTreeDebug.Action.COPY_DEBUG))
    val clip = clipboard.primaryClip!!
    val uri = clip.getItemAt(0).uri
    assertTrue(clip.description.extras!!.getBoolean("android.content.extra.IS_SENSITIVE"))
    assertEquals(
      ScreenTreeDebug.render(AccessibilityNodeInfoCompat.wrap(service.root!!)),
      service.contentResolver.openInputStream(uri)!!.bufferedReader().use { it.readText() },
    )
    assertEquals(
      ScreenTreeDebug.render(AccessibilityNodeInfoCompat.wrap(service.root!!)),
      clip.getItemAt(0).coerceToText(service).toString(),
    )
    val files = File(service.cacheDir, "screen_tree").listFiles()!!
    assertEquals(1, files.size)
    tree()
    assertEquals("Screen tree copied", ScreenTreeDebug.run(service, ScreenTreeDebug.Action.COPY_DEBUG))
    assertFalse(files[0].exists())
  }

  @Test
  @Config(shadows = [PortableFileProvider::class])
  fun failedLargeCopyLeavesTheClipboardUnchanged() {
    enable()
    service.root = AccessibilityNodeInfo.obtain().apply {
      text = "x".repeat(120_000)
      isVisibleToUser = true
    }
    clipboard.setPrimaryClip(ClipData.newPlainText("old", "previous"))
    PortableFileProvider.fail = true
    try {
      assertEquals(
        "Could not copy screen tree: Provider unavailable",
        ScreenTreeDebug.run(service, ScreenTreeDebug.Action.COPY_DEBUG),
      )
    } finally {
      PortableFileProvider.fail = false
    }
    assertEquals("previous", clipboard.primaryClip!!.getItemAt(0).text)
    assertTrue(File(service.cacheDir, "screen_tree").listFiles()!!.isEmpty())
  }

  @Test
  @Config(shadows = [PortableFileProvider::class])
  fun disablingDebuggingDuringFileCreationCancelsTheCopy() {
    enable()
    service.root = AccessibilityNodeInfo.obtain().apply {
      text = "x".repeat(120_000)
      isVisibleToUser = true
    }
    clipboard.setPrimaryClip(ClipData.newPlainText("old", "previous"))
    PortableFileProvider.onGetUri = {
      prefs.edit().putBoolean(service.getString(R.string.pref_tree_debug_key), false).commit()
    }
    try {
      assertEquals("Enable node tree debugging first", ScreenTreeDebug.run(service, ScreenTreeDebug.Action.COPY_DEBUG))
    } finally {
      PortableFileProvider.onGetUri = null
    }
    assertEquals("previous", clipboard.primaryClip!!.getItemAt(0).text)
    assertTrue(File(service.cacheDir, "screen_tree").listFiles()!!.isEmpty())
  }

  @Test
  @Config(shadows = [PortableFileProvider::class])
  fun largeScriptCopyKeepsTheExistingHistoryBehavior() {
    enable()
    val root = AccessibilityNodeInfo.obtain().apply {
      className = "android.widget.FrameLayout"
      isVisibleToUser = true
    }
    repeat(2) {
      val child = AccessibilityNodeInfo.obtain().apply {
        className = "android.widget.TextView"
        text = "x".repeat(110_000)
        isVisibleToUser = true
      }
      shadowOf(root).addChild(child)
    }
    service.root = root
    assertEquals("Screen tree copied as a temporary file", ScreenTreeDebug.run(service, ScreenTreeDebug.Action.COPY_SCREEN))
    val text = clipboard.primaryClip!!.getItemAt(0).coerceToText(service).toString()
    assertTrue(text.length > ClipboardHistory.MAX_LENGTH)
    assertEquals(text.take(ClipboardHistory.MAX_LENGTH), ClipboardHistory.entries(service).first())
  }

  @Test
  fun adbCopyUsesTheExistingScriptReport() {
    enable()
    tree()
    assertEquals("Screen tree copied", ScreenTreeDebug.run(service, ScreenTreeDebug.Action.COPY_SCREEN))
    val text = clipboard.primaryClip!!.getItemAt(0).text.toString()
    assertTrue(text, text.contains("level 1: Button"))
    assertFalse(text, text.contains("Node tree traversal order"))
  }

  @Test
  fun diagnosisModeEnablesDebugCommands() {
    prefs.edit().putBoolean(service.getString(R.string.pref_diagnosis_mode_key), true).commit()
    tree()
    assertTrue(ScreenTreeDebug.run(service, ScreenTreeDebug.Action.DUMP).contains("Node tree"))
  }

  @Test
  fun dumpWorkerWritesAndClosesItsPipe() {
    enable()
    tree()
    val pipe = ParcelFileDescriptor.createPipe()
    val component = DumpComponent("screen_tree", "test", conditionGivenArgs) { logger ->
      logger.log("%s", ScreenTreeDebug.run(service, ScreenTreeDebug.Action.DUMP))
    }
    val writeFd = pipe[1].fileDescriptor
    ScreenTreeDebug.dumpAsync(pipe[1], setOf("screen_tree"), listOf(component))
    // Robolectric implements pipes as files, so a read does not wait for the writer.
    val deadline = System.nanoTime() + TimeUnit.SECONDS.toNanos(5)
    while (writeFd.valid() && System.nanoTime() < deadline) Thread.sleep(10)
    assertFalse("Dump worker did not close the pipe", writeFd.valid())
    val output = ParcelFileDescriptor.AutoCloseInputStream(pipe[0]).bufferedReader().use { it.readText() }
    assertTrue(output, output.contains("TEXT{Send 100%}"))
    assertTrue(output, output.contains("Node tree traversal order"))
  }
}
