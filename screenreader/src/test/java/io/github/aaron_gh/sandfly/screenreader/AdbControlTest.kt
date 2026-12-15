package io.github.aaron_gh.sandfly.screenreader

import android.os.Looper
import android.os.ParcelFileDescriptor
import android.view.accessibility.AccessibilityNodeInfo
import android.view.accessibility.AccessibilityWindowInfo
import io.github.aaron_gh.sandfly.screenreader.commands.Commands
import io.github.aaron_gh.sandfly.utils.FormFactorUtils
import io.github.aaron_gh.sandfly.utils.SharedPreferencesUtils
import java.util.concurrent.Executors
import java.util.concurrent.CountDownLatch
import java.util.concurrent.TimeUnit
import org.json.JSONObject
import org.junit.After
import org.junit.Assert.assertEquals
import org.junit.Assert.assertFalse
import org.junit.Assert.assertThrows
import org.junit.Assert.assertTrue
import org.junit.Before
import org.junit.Test
import org.junit.runner.RunWith
import org.robolectric.Robolectric
import org.robolectric.RobolectricTestRunner
import org.robolectric.Shadows.shadowOf
import org.robolectric.annotation.Config

@RunWith(RobolectricTestRunner::class)
@Config(sdk = [34])
class AdbControlTest {
  class TestService : SandFlyService() {
    var active = true
    var root: AccessibilityNodeInfo? = null
    var command: String? = null
    var rootProvider: (() -> AccessibilityNodeInfo?)? = null

    override fun isInstanceActive(): Boolean = active
    override fun getRootInActiveWindow(): AccessibilityNodeInfo? = rootProvider?.invoke() ?: root
    override fun getWindows(): MutableList<AccessibilityWindowInfo> = mutableListOf()
    override fun findFocus(focus: Int): AccessibilityNodeInfo? = root
    override fun performCommand(value: String): Boolean {
      command = value
      return true
    }
  }

  private lateinit var service: TestService
  private lateinit var control: AdbControl

  @Before
  fun setUp() {
    service = Robolectric.buildService(TestService::class.java).get()
    FormFactorUtils.initialize(service)
    control = AdbControl(service)
    SharedPreferencesUtils.getSharedPreferences(service).edit().clear().commit()
  }

  @After
  fun tearDown() {
    control.close()
  }

  private fun enable() {
    SharedPreferencesUtils.getSharedPreferences(service).edit()
      .putBoolean(service.getString(R.string.pref_adb_control_key), true).commit()
  }

  @Test
  fun diagnosisModeDoesNotEnableControl() {
    SharedPreferencesUtils.getSharedPreferences(service).edit()
      .putBoolean(service.getString(R.string.pref_diagnosis_mode_key), true).commit()
    assertEquals("disabled", assertThrows(RequestException::class.java) {
      control.execute(arrayOf("info"))
    }.code)
    enable()
    assertTrue(control.execute(arrayOf("info")).getBoolean("ok"))
    service.active = false
    assertEquals("service_inactive", assertThrows(RequestException::class.java) {
      control.execute(arrayOf("info"))
    }.code)
  }

  @Test
  fun parsesArgumentsWithoutLosingOrderOrAcceptingUnknownOptions() {
    val request = Request.parse(arrayOf("run", "OPEN_APP:app with spaces", "--wait-ms=12"))
    assertEquals("OPEN_APP:app with spaces", request.argument)
    assertEquals(12, request.intOption("wait-ms", 0, 0, 1500))
    for (args in listOf(
      arrayOf("run"),
      arrayOf("info", "--bad=1"),
      arrayOf("tree", "--offset=1", "--offset=2"),
      arrayOf("focus", "extra"),
    )) {
      assertEquals("invalid_request", assertThrows(RequestException::class.java) {
        Request.parse(args)
      }.code)
    }
  }

  @Test
  fun repeatedSpeechHasDistinctSequencesAndReportsEviction() {
    val observations = Observations()
    observations.speech("same")
    observations.speech("same")
    val result = observations.speechSince(0)
    assertEquals(2, result.getJSONArray("entries").length())
    assertEquals(2L, result.getLong("speechSequence"))
    repeat(200) { observations.speech("later") }
    val after = observations.speechSince(0)
    assertTrue(after.getBoolean("missed"))
    assertEquals(200, after.getJSONArray("entries").length())
  }

  @Test
  fun expiredRequestNeverDispatches() {
    enable()
    assertEquals("timeout", assertThrows(RequestException::class.java) {
      control.execute(arrayOf("run", service.getString(R.string.shortcut_value_next)), 0)
    }.code)
    assertEquals(null, service.command)
  }

  @Test
  fun treePagesChildrenAndIncludesActionsAndFocus() {
    enable()
    val root = AccessibilityNodeInfo.obtain().apply {
      className = "android.widget.LinearLayout"
      isVisibleToUser = true
    }
    repeat(3) { index ->
      val child = AccessibilityNodeInfo.obtain().apply {
        className = "android.widget.Button"
        text = "Button $index"
        isClickable = true
        isAccessibilityFocused = index == 1
        addAction(AccessibilityNodeInfo.AccessibilityAction.ACTION_CLICK)
      }
      shadowOf(root).addChild(child)
    }
    service.root = root
    val first = control.execute(arrayOf("tree", "--limit=2")).getJSONObject("result")
    assertEquals(3, first.getInt("totalChildren"))
    assertTrue(first.getBoolean("hasMore"))
    assertEquals("Button 1", first.getJSONArray("children").getJSONObject(1)
      .getJSONObject("node").getString("text"))
    val child = control.execute(arrayOf("tree", "--path=1")).getJSONObject("result")
      .getJSONObject("node")
    assertTrue(child.getBoolean("accessibilityFocused"))
    assertTrue(child.has("role"))
    assertEquals(AccessibilityNodeInfo.ACTION_CLICK, child.getJSONArray("actions").getJSONObject(0).getInt("id"))
    val last = control.execute(arrayOf("tree", "--offset=2", "--limit=2")).getJSONObject("result")
    assertEquals(1, last.getJSONArray("children").length())
    assertFalse(last.getBoolean("hasMore"))
  }

  @Test
  fun commandDiscoveryAndDispatchUseTheSameValues() {
    enable()
    val next = service.getString(R.string.shortcut_value_next)
    val keyboard = Commands.categories(service).flatMap { it.commands }
      .first { it.value.startsWith(Commands.KEYBOARD_PREFIX) }.value
    assertTrue("Next item must be discoverable", CommandsAvailable.contains(control, next))
    assertTrue("Keyboard command must be discoverable", CommandsAvailable.contains(control, keyboard))
    val executor = Executors.newSingleThreadExecutor()
    try {
      for (command in listOf(next, keyboard)) {
        val future = executor.submit<JSONObject> { control.execute(arrayOf("run", command)) }
        val deadline = System.nanoTime() + TimeUnit.SECONDS.toNanos(10)
        while (!future.isDone && System.nanoTime() < deadline) {
          shadowOf(Looper.getMainLooper()).idle()
          Thread.sleep(10)
        }
        val result = future.get(1, TimeUnit.SECONDS).getJSONObject("result")
        assertEquals("dispatched", result.getString("status"))
        assertEquals(command, service.command)
      }
    } finally {
      executor.shutdownNow()
    }
    assertEquals("unknown_command", assertThrows(RequestException::class.java) {
      control.execute(arrayOf("run", "NOT_A_REAL_COMMAND"))
    }.code)
  }

  @Test
  fun dumpWorkerReturnsFramedErrorAndClosesPipe() {
    val pipe = ParcelFileDescriptor.createPipe()
    val writeFd = pipe[1].fileDescriptor
    control.dumpAsync(pipe[1], arrayOf("info"))
    val deadline = System.nanoTime() + TimeUnit.SECONDS.toNanos(5)
    while (writeFd.valid() && System.nanoTime() < deadline) Thread.sleep(10)
    assertFalse("Dump worker did not close the pipe", writeFd.valid())
    val output = ParcelFileDescriptor.AutoCloseInputStream(pipe[0]).bufferedReader().use { it.readText() }
    val lines = output.lines()
    assertEquals(AdbControl.BEGIN, lines[0])
    assertEquals("disabled", JSONObject(lines[1]).getJSONObject("error").getString("code"))
    assertEquals(AdbControl.END, lines[2])
  }

  @Test
  fun timedOutTreeDoesNotBlockLaterRequestsOrStartMoreQueries() {
    enable()
    val started = CountDownLatch(1)
    val release = CountDownLatch(1)
    val finished = CountDownLatch(1)
    service.rootProvider = {
      started.countDown()
      try {
        while (release.count > 0) {
          try {
            release.await()
          } catch (_: InterruptedException) {
            // Simulate a provider call that does not respond to interruption.
          }
        }
        AccessibilityNodeInfo.obtain()
      } finally {
        finished.countDown()
      }
    }
    try {
      val treePipe = ParcelFileDescriptor.createPipe()
      val treeFd = treePipe[1].fileDescriptor
      control.dumpAsync(treePipe[1], arrayOf("tree"))
      assertTrue(started.await(1, TimeUnit.SECONDS))
      val infoPipe = ParcelFileDescriptor.createPipe()
      val infoFd = infoPipe[1].fileDescriptor
      control.dumpAsync(infoPipe[1], arrayOf("info"))
      val deadline = System.nanoTime() + TimeUnit.SECONDS.toNanos(2)
      while (infoFd.valid() && System.nanoTime() < deadline) Thread.sleep(10)
      assertFalse("Info request remained blocked", infoFd.valid())
      val info = ParcelFileDescriptor.AutoCloseInputStream(infoPipe[0]).bufferedReader().use { it.readText() }
      assertTrue(JSONObject(info.lines()[1]).getBoolean("ok"))
      val treeDeadline = System.nanoTime() + TimeUnit.SECONDS.toNanos(5)
      while (treeFd.valid() && System.nanoTime() < treeDeadline) Thread.sleep(10)
      assertFalse("Tree request did not time out", treeFd.valid())
      val tree = ParcelFileDescriptor.AutoCloseInputStream(treePipe[0]).bufferedReader().use { it.readText() }
      assertEquals("timeout", JSONObject(tree.lines()[1]).getJSONObject("error").getString("code"))
      assertEquals("query_busy", assertThrows(RequestException::class.java) {
        control.execute(arrayOf("tree"))
      }.code)
    } finally {
      release.countDown()
      assertTrue(finished.await(5, TimeUnit.SECONDS))
    }
  }

  @Test
  fun completedQueriesCanBeFollowedImmediatelyByAnotherQuery() {
    enable()
    service.root = AccessibilityNodeInfo.obtain()
    repeat(100) {
      assertTrue(control.execute(arrayOf("tree")).getBoolean("ok"))
    }
  }

  private object CommandsAvailable {
    fun contains(control: AdbControl, id: String): Boolean {
      var offset = 0
      do {
        val page = control.execute(arrayOf("commands", "--offset=$offset")).getJSONObject("result")
        val commands = page.getJSONArray("commands")
        for (index in 0 until commands.length()) {
          if (commands.getJSONObject(index).getString("id") == id) return true
        }
        if (!page.getBoolean("hasMore")) return false
        offset = page.getInt("nextOffset")
      } while (true)
    }
  }
}
