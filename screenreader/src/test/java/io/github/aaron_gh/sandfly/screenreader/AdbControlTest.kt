package io.github.aaron_gh.sandfly.screenreader

import android.os.Bundle
import android.os.Looper
import android.os.ParcelFileDescriptor
import android.view.accessibility.AccessibilityNodeInfo
import android.view.accessibility.AccessibilityWindowInfo
import io.github.aaron_gh.sandfly.screenreader.commands.Commands
import io.github.aaron_gh.sandfly.utils.FormFactorUtils
import io.github.aaron_gh.sandfly.utils.Performance.EventId
import io.github.aaron_gh.sandfly.utils.SharedPreferencesUtils
import io.github.aaron_gh.sandfly.utils.output.CommandVoice
import io.github.aaron_gh.sandfly.utils.output.DiagnosticSpeech
import io.github.aaron_gh.sandfly.utils.output.FailoverTextToSpeech
import io.github.aaron_gh.sandfly.utils.output.FeedbackController
import io.github.aaron_gh.sandfly.utils.output.FeedbackFragment
import io.github.aaron_gh.sandfly.utils.output.FeedbackItem
import io.github.aaron_gh.sandfly.utils.output.SpeechController
import io.github.aaron_gh.sandfly.utils.output.SpeechControllerImpl
import java.util.Locale
import java.util.concurrent.CountDownLatch
import java.util.concurrent.Executors
import java.util.concurrent.TimeUnit
import org.json.JSONObject
import org.junit.After
import org.junit.Assert.assertEquals
import org.junit.Assert.assertFalse
import org.junit.Assert.assertNotNull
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
    @Volatile var root: AccessibilityNodeInfo? = null
    var command: String? = null
    var rootProvider: (() -> AccessibilityNodeInfo?)? = null
    var focusQueried: (() -> Unit)? = null

    override fun isInstanceActive(): Boolean = active
    override fun getRootInActiveWindow(): AccessibilityNodeInfo? = rootProvider?.invoke() ?: root
    override fun getWindows(): MutableList<AccessibilityWindowInfo> = mutableListOf()
    override fun findFocus(focus: Int): AccessibilityNodeInfo? {
      focusQueried?.invoke()
      return root
    }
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
  fun linkedSpeechRetriesSuppressOnlyPreviouslySubmittedRanges() {
    val observations = Observations()
    observations.speech("hello ", "first", "original", "hello world", 0, 6)
    observations.speech("world", "first", "original", "hello world", 6, 11)
    observations.speech("hello world", "first", "retry", "hello world", 0, 11)
    observations.speech("hello world", "second", "original", "hello world", 0, 11)
    observations.speech("different", "first", "retry", "different", 0, 9)
    val entries = observations.speechSince(0).getJSONArray("entries")
    assertEquals(4, entries.length())
    assertEquals("hello world", entries.getJSONObject(2).getString("text"))
    assertEquals("different", entries.getJSONObject(3).getString("text"))
  }

  @Test
  fun partialOrUnidentifiableRetryIsStillReported() {
    val observations = Observations()
    observations.speech("hello ", "first", "original", "hello world", 0, 6)
    observations.speech("hello world", "first", "retry", "hello world", 0, 11)
    observations.speech("world", "first", "retry", "world", 0, 5)
    assertEquals(3, observations.speechSince(0).getJSONArray("entries").length())
  }

  @Test
  fun submissionsWithinOneAttemptRemainDistinct() {
    val observations = Observations()
    observations.speech("same", "one", "attempt", "same", 0, 4)
    observations.speech("same", "one", "attempt", "same", 0, 4)
    observations.speech("same", "one", "retry", "same", 0, 4)
    assertEquals(2, observations.speechSince(0).getJSONArray("entries").length())
  }

  @Test
  fun retryIsRecordedWhenTheOriginalHasLeftTheSpeechBuffer() {
    val observations = Observations()
    observations.speech("hello", "one", "original", "hello", 0, 5)
    repeat(200) { observations.speech("later") }
    observations.speech("hello", "one", "retry", "hello", 0, 5)
    val entries = observations.speechSince(201).getJSONArray("entries")
    assertEquals(1, entries.length())
    assertEquals("hello", entries.getJSONObject(0).getString("text"))
  }

  @Test
  fun disabledSubmissionDoesNotSuppressAnEnabledRetry() {
    assertFalse(control.onSpeech("hello", "one", "original", "hello", 0, 5))
    enable()
    assertTrue(control.onSpeech("hello", "one", "retry", "hello", 0, 5))
    assertEquals(1, control.execute(arrayOf("speech")).getJSONObject("result")
      .getJSONArray("entries").length())
  }

  private fun commandVoiceFallback(submitInitially: Boolean, enabledInitially: Boolean) {
    if (enabledInitially) enable()
    var fallbackTrace: String? = null
    val tts = object : FailoverTextToSpeech(service) {
      override fun isReady() = true
      override fun speak(
        text: CharSequence?, locale: Locale?, pitch: Float, rate: Float,
        params: MutableMap<String, String>?, customFlags: MutableMap<String, Int>?,
        stream: Int, volume: Float, preventDeviceSleep: Boolean, flushGlobalTtsQueue: Boolean,
        eventId: EventId?,
      ) {
        fallbackTrace = params?.get(DiagnosticSpeech.PARAM_TRACE)
        val source = text ?: return
        control.onSpeech(source, fallbackTrace, "main", source, 0, source.length)
      }
    }
    val delegate = object : SpeechController.Delegate {
      override fun isAudioPlaybackActive() = false
      override fun isMicrophoneActiveAndHeadphoneOff() = false
      override fun isSsbActive() = false
      override fun isPhoneCallActive() = false
      override fun onSpeakingForcedFeedback() {}
    }
    var callback: CommandVoice.Callback? = null
    var firstTrace: String? = null
    val voice = object : CommandVoice {
      override fun isActive() = true
      override fun isOverSpeech() = false
      override fun say(
        text: CharSequence, group: Int, usage: Int?, pitch: Float, result: CommandVoice.Callback?,
      ) {
        callback = result
        firstTrace = result?.diagnosticTrace()
        if (submitInitially) control.onSpeech(text, firstTrace, "profile", text, 0, text.length)
      }
      override fun stop(includingOverSpeech: Boolean) {}
      override fun stopGroup(group: Int, includingOverSpeech: Boolean) {}
    }
    try {
      val controller = SpeechControllerImpl(service, delegate, FeedbackController(service), tts, false)
      controller.setCommandVoice(voice)
      controller.speak("hello", SpeechController.QUEUE_MODE_QUEUE, FeedbackItem.FLAG_COMMAND_FEEDBACK, null, null)
      assertTrue(firstTrace != null)
      enable()
      callback!!.onUnavailable()
      shadowOf(Looper.getMainLooper()).idle()
      assertEquals(firstTrace, fallbackTrace)
      val entries = control.execute(arrayOf("speech")).getJSONObject("result").getJSONArray("entries")
      assertEquals(1, entries.length())
      assertEquals("hello", entries.getJSONObject(0).getString("text"))
    } finally {
      tts.shutdown()
    }
  }

  @Test
  fun commandVoiceAcceptedThenFailedIsObservedOnce() = commandVoiceFallback(true, true)

  @Test
  fun commandVoiceFailureBeforeAcceptanceStillObservesFallback() = commandVoiceFallback(false, true)

  @Test
  fun commandVoiceFallbackIsObservedWhenControlWasInitiallyDisabled() =
    commandVoiceFallback(true, false)

  @Test
  fun repeatingNotificationFallbackStartsANewSpeechObservation() {
    enable()
    val trace = DiagnosticSpeech.newTrace()
    control.onSpeech("hello", trace, "notification", "hello", 0, 5)
    var repeatedTrace: String? = null
    val tts = object : FailoverTextToSpeech(service) {
      override fun isReady() = true
      override fun speak(
        text: CharSequence?, locale: Locale?, pitch: Float, rate: Float,
        params: MutableMap<String, String>?, customFlags: MutableMap<String, Int>?,
        stream: Int, volume: Float, preventDeviceSleep: Boolean, flushGlobalTtsQueue: Boolean,
        eventId: EventId?,
      ) {
        repeatedTrace = params?.get(DiagnosticSpeech.PARAM_TRACE)
        val source = text ?: return
        control.onSpeech(source, repeatedTrace, "main", source, 0, source.length)
      }
    }
    val delegate = object : SpeechController.Delegate {
      override fun isAudioPlaybackActive() = false
      override fun isMicrophoneActiveAndHeadphoneOff() = false
      override fun isSsbActive() = false
      override fun isPhoneCallActive() = false
      override fun onSpeakingForcedFeedback() {}
    }
    try {
      val params = Bundle().apply { putString(DiagnosticSpeech.PARAM_TRACE, trace) }
      val item = FeedbackItem(null as EventId?).apply {
        addFragment(FeedbackFragment("hello", params))
      }
      val controller = SpeechControllerImpl(service, delegate, FeedbackController(service), tts, false)
      assertTrue(controller.repeatUtterance(item))
      shadowOf(Looper.getMainLooper()).idle()
      assertTrue(repeatedTrace != null && repeatedTrace != trace)
      assertEquals(trace, item.fragments[0].speechParams.getString(DiagnosticSpeech.PARAM_TRACE))
      assertEquals(2, control.execute(arrayOf("speech")).getJSONObject("result")
        .getJSONArray("entries").length())
    } finally {
      tts.shutdown()
    }
  }

  @Test
  fun waitMatchesRecordedSpeechAfterCursorAndReportsTimeout() {
    enable()
    control.onSpeech("old message")
    control.onSpeech("new message")
    val match = control.execute(arrayOf("wait", "--speech=message", "--since=1", "--timeout-ms=0"))
      .getJSONObject("result")
    assertEquals("matched", match.getString("status"))
    assertEquals("new message", match.getJSONObject("entry").getString("text"))
    val timeout = control.execute(arrayOf("wait", "--speech=missing", "--since=0", "--timeout-ms=0"))
      .getJSONObject("result")
    assertEquals("timeout", timeout.getString("status"))
    repeat(200) { control.onSpeech("later") }
    assertEquals("speech_missed", assertThrows(RequestException::class.java) {
      control.execute(arrayOf("wait", "--speech=missing", "--since=0", "--timeout-ms=0"))
    }.code)
  }

  @Test
  fun asynchronousWaitKeepsItsCursorAndReturnsAConsumableResult() {
    enable()
    val id = control.execute(arrayOf("wait-start", "--speech=ready", "--timeout-ms=1000"))
      .getJSONObject("result").getString("id")
    assertEquals("pending", control.execute(arrayOf("wait-result", "--id=$id"))
      .getJSONObject("result").getString("status"))
    assertEquals("wait_busy", assertThrows(RequestException::class.java) {
      control.execute(arrayOf("wait-start", "--speech=other"))
    }.code)
    control.onSpeech("ready now")
    val result = (1..100).firstNotNullOfOrNull {
      val state = control.execute(arrayOf("wait-result", "--id=$id")).getJSONObject("result")
      if (state.getString("status") == "complete") state else {
        Thread.sleep(10)
        null
      }
    }
    assertNotNull(result)
    val response = result!!.getJSONObject("response")
    assertTrue(response.getBoolean("ok"))
    assertEquals("ready now", response.getJSONObject("result").getJSONObject("entry").getString("text"))
    assertEquals("unknown_wait", assertThrows(RequestException::class.java) {
      control.execute(arrayOf("wait-result", "--id=$id"))
    }.code)
  }

  @Test
  fun asynchronousWaitRejectsInvalidConditionsBeforeStarting() {
    enable()
    assertEquals("invalid_request", assertThrows(RequestException::class.java) {
      control.execute(arrayOf("wait-start", "--speech=one", "--focus-text=two"))
    }.code)
    assertEquals("unknown_wait", assertThrows(RequestException::class.java) {
      control.execute(arrayOf("wait-result", "--id=missing"))
    }.code)
  }

  @Test
  fun waitMatchesFocusedNodeAndRejectsAmbiguousConditions() {
    enable()
    service.root = AccessibilityNodeInfo.obtain().apply {
      text = "Send message"
      viewIdResourceName = "example:id/send"
    }
    assertEquals("matched", control.execute(arrayOf("wait", "--focus-text=message", "--timeout-ms=0"))
      .getJSONObject("result").getString("status"))
    assertEquals("matched", control.execute(arrayOf("wait", "--focus-id=example:id/send", "--timeout-ms=0"))
      .getJSONObject("result").getString("status"))
    assertEquals("timeout", control.execute(arrayOf("wait", "--focus-id=missing", "--timeout-ms=0"))
      .getJSONObject("result").getString("status"))
    assertEquals("invalid_request", assertThrows(RequestException::class.java) {
      control.execute(arrayOf("wait", "--speech=one", "--focus-text=two"))
    }.code)
  }

  @Test
  fun waitWakesWhenMatchingSpeechArrives() {
    enable()
    val executor = Executors.newSingleThreadExecutor()
    try {
      val future = executor.submit<JSONObject> {
        control.execute(arrayOf("wait", "--speech=ready", "--since=0", "--timeout-ms=1000"))
      }
      control.onSpeech("not yet")
      control.onSpeech("ready now")
      assertEquals("matched", future.get(3, TimeUnit.SECONDS).getJSONObject("result").getString("status"))
    } finally {
      executor.shutdownNow()
    }
  }

  @Test
  fun waitWakesWhenFocusChangesToMatchingItem() {
    enable()
    service.root = AccessibilityNodeInfo.obtain().apply { text = "before" }
    val queried = CountDownLatch(1)
    service.focusQueried = { queried.countDown() }
    val executor = Executors.newSingleThreadExecutor()
    try {
      val future = executor.submit<JSONObject> {
        control.execute(arrayOf("wait", "--focus-text=ready", "--timeout-ms=1000"))
      }
      assertTrue(queried.await(1, TimeUnit.SECONDS))
      service.root = AccessibilityNodeInfo.obtain().apply { text = "ready now" }
      control.onAccessibilityEvent(
        android.view.accessibility.AccessibilityEvent.obtain(
          android.view.accessibility.AccessibilityEvent.TYPE_VIEW_ACCESSIBILITY_FOCUSED
        )
      )
      assertEquals("matched", future.get(3, TimeUnit.SECONDS).getJSONObject("result").getString("status"))
    } finally {
      executor.shutdownNow()
    }
  }

  @Test
  fun focusWaitWakesOnContentChangeWithoutChangingFocusSequence() {
    enable()
    service.root = AccessibilityNodeInfo.obtain().apply { text = "Sending" }
    val queried = CountDownLatch(1)
    service.focusQueried = { queried.countDown() }
    val executor = Executors.newSingleThreadExecutor()
    try {
      val future = executor.submit<JSONObject> {
        control.execute(arrayOf("wait", "--focus-text=Sent", "--timeout-ms=1000"))
      }
      assertTrue(queried.await(1, TimeUnit.SECONDS))
      service.root = AccessibilityNodeInfo.obtain().apply { text = "Sent" }
      control.onAccessibilityEvent(
        android.view.accessibility.AccessibilityEvent.obtain(
          android.view.accessibility.AccessibilityEvent.TYPE_WINDOW_CONTENT_CHANGED
        )
      )
      assertEquals("matched", future.get(3, TimeUnit.SECONDS).getJSONObject("result").getString("status"))
      assertEquals(0L, control.execute(arrayOf("info")).getJSONObject("result").getLong("focusSequence"))
    } finally {
      executor.shutdownNow()
    }
  }

  @Test
  fun focusWaitChecksOnceMoreAtDeadlineWithoutAnEvent() {
    enable()
    service.root = AccessibilityNodeInfo.obtain().apply { text = "before" }
    val queried = CountDownLatch(1)
    service.focusQueried = { queried.countDown() }
    val executor = Executors.newSingleThreadExecutor()
    try {
      val future = executor.submit<JSONObject> {
        control.execute(arrayOf("wait", "--focus-text=ready", "--timeout-ms=300"))
      }
      assertTrue(queried.await(1, TimeUnit.SECONDS))
      Thread.sleep(100)
      service.root = AccessibilityNodeInfo.obtain().apply { text = "ready" }
      shadowOf(Looper.getMainLooper()).idleFor(350, TimeUnit.MILLISECONDS)
      assertEquals("matched", future.get(3, TimeUnit.SECONDS).getJSONObject("result").getString("status"))
    } finally {
      executor.shutdownNow()
    }
  }

  @Test
  fun focusWaitBoundsASlowAccessibilityQuery() {
    enable()
    val release = CountDownLatch(1)
    service.focusQueried = { release.await(5, TimeUnit.SECONDS) }
    val started = System.nanoTime()
    try {
      assertEquals("timeout", assertThrows(RequestException::class.java) {
        control.execute(arrayOf("wait", "--focus-text=ready", "--timeout-ms=100"))
      }.code)
      assertTrue(TimeUnit.NANOSECONDS.toMillis(System.nanoTime() - started) < 2000)
    } finally {
      release.countDown()
    }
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
  fun waitingForSpeechDoesNotBlockInfo() {
    enable()
    val waitPipe = ParcelFileDescriptor.createPipe()
    val infoPipe = ParcelFileDescriptor.createPipe()
    control.dumpAsync(waitPipe[1], arrayOf("wait", "--speech=ready", "--since=0", "--timeout-ms=5000"))
    control.dumpAsync(infoPipe[1], arrayOf("info"))
    val deadline = System.nanoTime() + TimeUnit.SECONDS.toNanos(2)
    while (infoPipe[1].fileDescriptor.valid() && System.nanoTime() < deadline) Thread.sleep(10)
    assertFalse("Info was blocked by the wait", infoPipe[1].fileDescriptor.valid())
    val info = ParcelFileDescriptor.AutoCloseInputStream(infoPipe[0]).bufferedReader().use { it.readText() }
    assertTrue(JSONObject(info.lines()[1]).getBoolean("ok"))
    control.onSpeech("ready")
    val waitDeadline = System.nanoTime() + TimeUnit.SECONDS.toNanos(2)
    while (waitPipe[1].fileDescriptor.valid() && System.nanoTime() < waitDeadline) Thread.sleep(10)
    assertFalse("Wait did not complete", waitPipe[1].fileDescriptor.valid())
    val output = ParcelFileDescriptor.AutoCloseInputStream(waitPipe[0]).bufferedReader().use { it.readText() }
    assertEquals("matched", JSONObject(output.lines()[1]).getJSONObject("result").getString("status"))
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
