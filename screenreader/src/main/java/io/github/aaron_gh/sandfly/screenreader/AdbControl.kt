package io.github.aaron_gh.sandfly.screenreader

import android.graphics.Rect
import android.os.Build
import android.os.Handler
import android.os.Looper
import android.os.ParcelFileDescriptor
import android.os.SystemClock
import android.view.accessibility.AccessibilityEvent
import android.view.accessibility.AccessibilityNodeInfo
import io.github.aaron_gh.sandfly.screenreader.commands.Commands
import io.github.aaron_gh.sandfly.screenreader.commands.RemovedCommands
import io.github.aaron_gh.sandfly.screenreader.pause.PauseController
import io.github.aaron_gh.sandfly.utils.Role
import io.github.aaron_gh.sandfly.utils.SharedPreferencesUtils
import java.io.PrintWriter
import java.util.UUID
import java.util.concurrent.ArrayBlockingQueue
import java.util.concurrent.ExecutionException
import java.util.concurrent.FutureTask
import java.util.concurrent.LinkedBlockingQueue
import java.util.concurrent.RejectedExecutionException
import java.util.concurrent.ThreadPoolExecutor
import java.util.concurrent.TimeUnit
import java.util.concurrent.TimeoutException
import java.util.concurrent.atomic.AtomicReference
import org.json.JSONArray
import org.json.JSONObject

/** ADB requests use a separate namespace so the existing service dumps remain unchanged. */
class AdbControl(private val service: SandFlyService) {
  private val main = Handler(Looper.getMainLooper())
  private val worker = ThreadPoolExecutor(0, 1, 30, TimeUnit.SECONDS, LinkedBlockingQueue<Runnable>())
  private val waitWorker = ThreadPoolExecutor(0, 1, 30, TimeUnit.SECONDS, LinkedBlockingQueue<Runnable>())
  private val asyncWaitWorker = ThreadPoolExecutor(0, 1, 30, TimeUnit.SECONDS, ArrayBlockingQueue<Runnable>(1))
  private val inspectionWorker = ThreadPoolExecutor(0, 1, 30, TimeUnit.SECONDS, LinkedBlockingQueue<Runnable>())
  private val queryWorker = ThreadPoolExecutor(0, 1, 30, TimeUnit.SECONDS, ArrayBlockingQueue<Runnable>(1))
  private val querySlot = AtomicReference<Any?>()
  private val observations = Observations()
  private class AsyncWait(val started: Long, var response: JSONObject? = null)
  private val asyncWaits = LinkedHashMap<String, AsyncWait>()

  @Volatile private var stopping = false

  fun onServiceConnected() {
    stopping = false
  }

  fun onServiceStopping() {
    stopping = true
    observations.wake()
  }

  fun close() {
    onServiceStopping()
    worker.shutdown()
    waitWorker.shutdown()
    asyncWaitWorker.shutdown()
    inspectionWorker.shutdown()
    queryWorker.shutdownNow()
  }

  fun onAccessibilityEvent(event: AccessibilityEvent) {
    if (!enabled()) return
    when (event.eventType) {
      AccessibilityEvent.TYPE_VIEW_ACCESSIBILITY_FOCUSED,
      AccessibilityEvent.TYPE_VIEW_ACCESSIBILITY_FOCUS_CLEARED,
      AccessibilityEvent.TYPE_VIEW_FOCUSED,
      AccessibilityEvent.TYPE_WINDOW_STATE_CHANGED,
      AccessibilityEvent.TYPE_WINDOWS_CHANGED -> observations.focusChanged()
      AccessibilityEvent.TYPE_VIEW_TEXT_CHANGED,
      AccessibilityEvent.TYPE_WINDOW_CONTENT_CHANGED -> observations.contentChanged()
      else -> Unit
    }
  }

  fun onSpeech(text: CharSequence): Boolean {
    if (!enabled()) return false
    observations.speech(text.toString())
    return true
  }

  fun onSpeech(
    text: CharSequence, trace: String?, attempt: String, source: CharSequence, start: Int, end: Int,
  ): Boolean {
    if (!enabled()) return false
    observations.speech(text.toString(), trace, attempt, source.toString(), start, end)
    return true
  }

  private fun enabled(): Boolean =
    SharedPreferencesUtils.getSharedPreferences(service)
      .getBoolean(service.getString(R.string.pref_adb_control_key), false)

  fun dumpAsync(fd: ParcelFileDescriptor, args: Array<String>) {
    val deadline = SystemClock.uptimeMillis() +
      if (args.firstOrNull() == "wait") WAIT_REQUEST_TIMEOUT_MS else REQUEST_TIMEOUT_MS
    try {
      val executor = when (args.firstOrNull()) {
        "tree", "focus" -> inspectionWorker
        "wait" -> waitWorker
        else -> worker
      }
      executor.execute {
        PrintWriter(ParcelFileDescriptor.AutoCloseOutputStream(fd)).use { writer ->
          val response =
            try {
              execute(args, deadline)
            } catch (error: RequestException) {
              error(args.firstOrNull().orEmpty(), error.code, error.message ?: error.code)
            } catch (error: RuntimeException) {
              error(
                args.firstOrNull().orEmpty(),
                "internal_error",
                error.message ?: error.javaClass.simpleName,
              )
            }
          writeFrame(writer, response)
        }
      }
    } catch (error: RejectedExecutionException) {
      PrintWriter(ParcelFileDescriptor.AutoCloseOutputStream(fd)).use { writer ->
        writeFrame(writer, error(args.firstOrNull().orEmpty(), "service_stopping", "Service is stopping"))
      }
    }
  }

  internal fun execute(args: Array<String>, deadline: Long = Long.MAX_VALUE): JSONObject {
    val operation = args.firstOrNull().orEmpty()
    if (!enabled()) throw RequestException("disabled", "Enable ADB control in developer settings")
    if (stopping) throw RequestException("service_stopping", "Service is stopping")
    if (!service.isInstanceActive()) throw RequestException("service_inactive", "Screen reader is not active")
    if (SystemClock.uptimeMillis() >= deadline) throw RequestException("timeout", "Request expired before execution")
    val request = Request.parse(args)
    val result =
      when (request.operation) {
        "info" -> info()
        "commands" -> commands(request)
        "run" -> runCommand(request, deadline)
        "focus" -> query(deadline) { focus(deadline) }
        "tree" -> query(deadline) { tree(request, deadline) }
        "speech" -> observations.speechSince(request.longOption("since", 0))
        "wait" -> waitForCondition(request, deadline)
        "wait-start" -> startWait(request)
        "wait-result" -> waitResult(request)
        else -> throw RequestException("invalid_request", "Unknown operation: ${request.operation}")
      }
    return JSONObject().put("version", 1).put("ok", true).put("operation", operation).put("result", result)
  }

  private fun info(): JSONObject =
    observations.positions()
      .put("active", service.isInstanceActive())
      .put("paused", PauseController.isPaused())
      .put("package", service.packageName)

  private fun commands(request: Request): JSONObject {
    val offset = request.intOption("offset", 0, 0, Int.MAX_VALUE)
    val limit = request.intOption("limit", 100, 1, MAX_PAGE)
    val commands =
      Commands.categories(service).flatMap { category ->
        category.commands.map { command ->
          JSONObject()
            .put("id", command.value)
            .put("label", command.label)
            .put("category", service.getString(category.titleRes))
        }
      }
    return page(commands, offset, limit, "commands")
  }

  private fun runCommand(request: Request, deadline: Long): JSONObject {
    val command = request.argument ?: throw RequestException("invalid_request", "A command ID is required")
    val resolved = RemovedCommands.current(command)
    val exists = Commands.categories(service).any { category ->
      category.commands.any { it.value == command || it.value == resolved }
    }
    if (!exists) throw RequestException("unknown_command", "Command is not available: $command")
    val waitMs = request.intOption("wait-ms", 0, 0, MAX_WAIT_MS)
    val before = observations.positions()
    val task = FutureTask {
      if (!enabled()) throw RequestException("disabled", "ADB control was disabled")
      if (stopping) throw RequestException("service_stopping", "Service is stopping")
      if (!service.isInstanceActive()) throw RequestException("service_inactive", "Screen reader is not active")
      if (SystemClock.uptimeMillis() >= deadline) {
        throw RequestException("timeout", "Request expired before command dispatch")
      }
      service.performCommand(command)
    }
    if (SystemClock.uptimeMillis() >= deadline) {
      throw RequestException("timeout", "Request expired before command dispatch")
    }
    if (!main.post(task)) throw RequestException("service_stopping", "Cannot dispatch command")
    val dispatched =
      try {
        task.get(MAIN_TIMEOUT_MS, TimeUnit.MILLISECONDS)
      } catch (error: TimeoutException) {
        task.cancel(false)
        throw RequestException("outcome_unknown", "Command dispatch timed out; it may have run")
      } catch (error: InterruptedException) {
        Thread.currentThread().interrupt()
        throw RequestException("interrupted", "Command dispatch was interrupted")
      } catch (error: ExecutionException) {
        val cause = error.cause
        if (cause is RequestException) throw cause
        throw RequestException("dispatch_failed", cause?.message ?: "Command dispatch failed")
      }
    if (!dispatched) throw RequestException("service_inactive", "Command dispatcher is unavailable")
    val remaining = (deadline - SystemClock.uptimeMillis()).coerceAtLeast(0)
    if (waitMs > 0 && remaining > 0) {
      observations.awaitChange(before, minOf(waitMs.toLong(), remaining)) { stopping || !enabled() }
    }
    return JSONObject()
      .put("command", command)
      .put("resolvedCommand", resolved)
      .put("status", "dispatched")
      .put("before", before)
      .put("after", observations.positions())
      .put("serviceStopping", stopping)
  }

  private fun query(deadline: Long, action: () -> JSONObject): JSONObject {
    val token = Any()
    if (!querySlot.compareAndSet(null, token)) {
      throw RequestException("query_busy", "An accessibility query is still running")
    }
    val task = FutureTask {
      try {
        action()
      } finally {
        querySlot.compareAndSet(token, null)
      }
    }
    try {
      queryWorker.execute {
        try {
          task.run()
        } finally {
          querySlot.compareAndSet(token, null)
        }
      }
    } catch (error: RejectedExecutionException) {
      querySlot.compareAndSet(token, null)
      throw RequestException("service_stopping", "Cannot start accessibility query")
    }
    return try {
      task.get((deadline - SystemClock.uptimeMillis()).coerceAtLeast(0), TimeUnit.MILLISECONDS)
    } catch (error: TimeoutException) {
      task.cancel(true)
      throw RequestException("timeout", "Accessibility query timed out")
    } catch (error: InterruptedException) {
      task.cancel(true)
      Thread.currentThread().interrupt()
      throw RequestException("interrupted", "Accessibility query was interrupted")
    } catch (error: ExecutionException) {
      val cause = error.cause
      if (cause is RuntimeException) throw cause
      throw RequestException("query_failed", cause?.message ?: "Accessibility query failed")
    }
  }

  private fun checkQueryDeadline(deadline: Long) {
    if (Thread.currentThread().isInterrupted || SystemClock.uptimeMillis() >= deadline) {
      throw RequestException("timeout", "Accessibility query timed out")
    }
  }

  private fun validateWait(request: Request): Int {
    val speech = request.options["speech"]
    val focusText = request.options["focus-text"]
    val focusId = request.options["focus-id"]
    if (listOf(speech, focusText, focusId).count { it != null } != 1 ||
        listOfNotNull(speech, focusText, focusId).any { it.isEmpty() }) {
      throw RequestException("invalid_request", "Specify exactly one non-empty speech, focus-text, or focus-id")
    }
    if (speech == null && request.options.containsKey("since")) {
      throw RequestException("invalid_request", "since is only valid for speech")
    }
    if (speech != null && request.options.containsKey("focus-type")) {
      throw RequestException("invalid_request", "focus-type is only valid for focus")
    }
    val focusType = request.options["focus-type"] ?: "accessibility"
    if (focusType !in setOf("accessibility", "input")) {
      throw RequestException("invalid_request", "focus-type must be accessibility or input")
    }
    if (speech != null) request.longOption("since", 0)
    return request.intOption("timeout-ms", MAX_CONDITION_WAIT_MS, 0, MAX_CONDITION_WAIT_MS)
  }

  private fun startWait(request: Request): JSONObject {
    validateWait(request)
    val options = request.options.toMutableMap()
    if (options.containsKey("speech") && !options.containsKey("since")) {
      options["since"] = observations.positions().getLong("speechSequence").toString()
    }
    val waitRequest = Request("wait", null, options)
    val id = UUID.randomUUID().toString()
    val started = SystemClock.uptimeMillis()
    val session = AsyncWait(started)
    synchronized(asyncWaits) {
      asyncWaits.entries.removeAll { it.value.response != null && started - it.value.started > WAIT_RESULT_TTL_MS }
      if (asyncWaits.size >= MAX_ASYNC_WAITS || asyncWaits.values.any { it.response == null }) {
        throw RequestException("wait_busy", "Another wait is active or too many results are pending")
      }
      asyncWaits[id] = session
      try {
        asyncWaitWorker.execute {
          val response =
            try {
              JSONObject().put("version", 1).put("ok", true).put("operation", "wait")
                .put("result", waitForCondition(waitRequest, started + WAIT_REQUEST_TIMEOUT_MS))
            } catch (error: RequestException) {
              error("wait", error.code, error.message ?: error.code)
            } catch (error: RuntimeException) {
              error("wait", "internal_error", error.message ?: error.javaClass.simpleName)
            }
          synchronized(asyncWaits) { session.response = response }
        }
      } catch (error: RejectedExecutionException) {
        asyncWaits.remove(id)
        throw RequestException("service_stopping", "Cannot start wait")
      }
    }
    return JSONObject().put("id", id).put("status", "pending")
  }

  private fun waitResult(request: Request): JSONObject {
    val id = request.options["id"]?.takeIf { it.isNotEmpty() }
      ?: throw RequestException("invalid_request", "A wait id is required")
    synchronized(asyncWaits) {
      val now = SystemClock.uptimeMillis()
      asyncWaits.entries.removeAll { it.value.response != null && now - it.value.started > WAIT_RESULT_TTL_MS }
      val session = asyncWaits[id]
        ?: throw RequestException("unknown_wait", "Wait not found or expired")
      val response = session.response ?: return JSONObject().put("status", "pending")
      asyncWaits.remove(id)
      return JSONObject().put("status", "complete").put("response", response)
    }
  }

  private fun waitForCondition(request: Request, deadline: Long): JSONObject {
    val timeout = validateWait(request)
    val speech = request.options["speech"]
    val focusText = request.options["focus-text"]
    val focusId = request.options["focus-id"]
    val focusType = request.options["focus-type"] ?: "accessibility"
    val end = minOf(deadline, SystemClock.uptimeMillis() + timeout)
    var before = observations.positions(includeContent = speech == null)
    val since = if (speech != null) request.longOption("since", before.getLong("speechSequence")) else 0
    var firstCheck = true
    var nextFocusCheck = 0L
    while (true) {
      if (!enabled()) throw RequestException("disabled", "ADB control was disabled")
      if (stopping) throw RequestException("service_stopping", "Service is stopping")
      if (!service.isInstanceActive()) throw RequestException("service_inactive", "Screen reader is not active")
      if (!firstCheck && speech == null) {
        val pause = minOf(nextFocusCheck, end) - SystemClock.uptimeMillis()
        if (pause > 0) {
          try {
            Thread.sleep(pause)
          } catch (error: InterruptedException) {
            Thread.currentThread().interrupt()
            throw RequestException("interrupted", "Focus wait was interrupted")
          }
        }
        if (!enabled()) throw RequestException("disabled", "ADB control was disabled")
        if (stopping) throw RequestException("service_stopping", "Service is stopping")
        if (!service.isInstanceActive()) throw RequestException("service_inactive", "Screen reader is not active")
      }
      val finalCheck = !firstCheck && SystemClock.uptimeMillis() >= end
      firstCheck = false
      if (speech != null) {
        val result = observations.speechSince(since)
        val entries = result.getJSONArray("entries")
        for (i in 0 until entries.length()) {
          val entry = entries.getJSONObject(i)
          if (entry.getLong("uptimeMs") <= end && entry.getString("text").contains(speech)) {
            return JSONObject().put("status", "matched").put("entry", entry)
              .put("missed", result.getBoolean("missed"))
          }
        }
        if (result.getBoolean("missed")) {
          throw RequestException("speech_missed", "Speech entries were evicted before they could be checked")
        }
      } else {
        val queryDeadline =
          if (timeout == 0 || finalCheck) minOf(deadline, SystemClock.uptimeMillis() + IMMEDIATE_QUERY_TIMEOUT_MS)
          else end
        val current = query(queryDeadline) { focus(queryDeadline) }
        nextFocusCheck = SystemClock.uptimeMillis() + FOCUS_QUERY_INTERVAL_MS
        val key = if (focusType == "input") "inputFocus" else "accessibilityFocus"
        val node = current.optJSONObject(key)
        if (node != null && (
            (focusId != null && node.optString("id") == focusId) ||
              (focusText != null &&
                (node.optString("text").contains(focusText) ||
                  node.optString("description").contains(focusText)))
            )) {
          return JSONObject().put("status", "matched").put("focus", node)
            .put("sequences", current.getJSONObject("sequences"))
        }
      }
      val remaining = end - SystemClock.uptimeMillis()
      if (!finalCheck && remaining <= 0 && speech == null && timeout > 0) continue
      if (finalCheck || remaining <= 0) {
        return JSONObject().put("status", "timeout").put("sequences", observations.positions())
      }
      observations.awaitChange(before, remaining) { stopping || !enabled() }
      before = observations.positions(includeContent = speech == null)
    }
  }

  private fun focus(deadline: Long): JSONObject {
    checkQueryDeadline(deadline)
    val accessibilityFocus = service.findFocus(AccessibilityNodeInfo.FOCUS_ACCESSIBILITY)
    checkQueryDeadline(deadline)
    val inputFocus = service.findFocus(AccessibilityNodeInfo.FOCUS_INPUT)
    checkQueryDeadline(deadline)
    return JSONObject()
      .put("sequences", observations.positions())
      .put("accessibilityFocus", nodeOrNull(accessibilityFocus))
      .put("inputFocus", nodeOrNull(inputFocus))
  }

  private fun tree(request: Request, deadline: Long): JSONObject {
    checkQueryDeadline(deadline)
    val windowOption = request.options["window"] ?: "active"
    val windows = service.windows.orEmpty()
    checkQueryDeadline(deadline)
    val windowList = JSONArray()
    for (window in windows) {
      checkQueryDeadline(deadline)
      val bounds = Rect()
      window.getBoundsInScreen(bounds)
      windowList.put(
        JSONObject()
          .put("id", window.id)
          .put("type", window.type)
          .put("layer", window.layer)
          .put("active", window.isActive)
          .put("focused", window.isFocused)
          .put("accessibilityFocused", window.isAccessibilityFocused)
          .putOpt("title", window.title?.toString())
          .put("bounds", bounds(bounds)),
      )
    }
    if (windowOption == "all") return JSONObject().put("windows", windowList)
    val root =
      if (windowOption == "active") {
        service.rootInActiveWindow
      } else {
        val id = windowOption.toIntOrNull()
          ?: throw RequestException("invalid_request", "Window must be active, all, or a numeric ID")
        windows.firstOrNull { it.id == id }?.root
      } ?: throw RequestException("no_window", "Requested window has no accessible root")
    checkQueryDeadline(deadline)
    val path = request.options["path"].orEmpty()
    var node = root
    if (path.isNotEmpty()) {
      for (part in path.split('.')) {
        checkQueryDeadline(deadline)
        val index = part.toIntOrNull()?.takeIf { it >= 0 }
          ?: throw RequestException("invalid_request", "Path must contain non-negative child indices")
        node = node.getChild(index)
          ?: throw RequestException("no_node", "No node at path: $path")
      }
    }
    val offset = request.intOption("offset", 0, 0, Int.MAX_VALUE)
    val limit = request.intOption("limit", 50, 1, MAX_PAGE)
    val childCount = node.childCount
    val end = minOf(childCount.toLong(), offset.toLong() + limit).toInt()
    val children = JSONArray()
    for (index in offset until end) {
      checkQueryDeadline(deadline)
      val childPath = if (path.isEmpty()) "$index" else "$path.$index"
      val child = node.getChild(index)
      children.put(
        JSONObject()
          .put("path", childPath)
          .put("node", nodeOrNull(child))
          .put("available", child != null),
      )
    }
    checkQueryDeadline(deadline)
    return JSONObject()
      .put("windows", windowList)
      .put("windowId", root.windowId)
      .put("path", path)
      .put("node", describeNode(node))
      .put("children", children)
      .put("offset", offset)
      .put("totalChildren", childCount)
      .put("hasMore", end < childCount)
      .put("nextOffset", if (end < childCount) end else JSONObject.NULL)
  }

  private fun nodeOrNull(node: AccessibilityNodeInfo?): Any =
    if (node == null) JSONObject.NULL else describeNode(node)

  private fun describeNode(node: AccessibilityNodeInfo): JSONObject {
    val rect = Rect()
    node.getBoundsInScreen(rect)
    val actions = JSONArray()
    for (action in node.actionList) {
      actions.put(JSONObject().put("id", action.id).putOpt("label", action.label?.toString()))
    }
    return JSONObject()
      .put("windowId", node.windowId)
      .putOpt("package", node.packageName?.toString())
      .putOpt("class", node.className?.toString())
      .put("role", Role.roleToString(Role.getRole(node)))
      .putOpt("id", node.viewIdResourceName)
      .putOpt("text", node.text?.toString())
      .putOpt("description", node.contentDescription?.toString())
      .putOpt("hint", node.hintText?.toString())
      .putOpt("state", if (Build.VERSION.SDK_INT >= 30) node.stateDescription?.toString() else null)
      .put("bounds", bounds(rect))
      .put("accessibilityFocused", node.isAccessibilityFocused)
      .put("inputFocused", node.isFocused)
      .put("visible", node.isVisibleToUser)
      .put("enabled", node.isEnabled)
      .put("clickable", node.isClickable)
      .put("longClickable", node.isLongClickable)
      .put("scrollable", node.isScrollable)
      .put("focusable", node.isFocusable)
      .put("editable", node.isEditable)
      .put("checkable", node.isCheckable)
      .put("checked", node.isChecked)
      .put("selected", node.isSelected)
      .put("password", node.isPassword)
      .put("childCount", node.childCount)
      .put("actions", actions)
  }

  private fun bounds(rect: Rect): JSONObject =
    JSONObject().put("left", rect.left).put("top", rect.top).put("right", rect.right).put("bottom", rect.bottom)

  private fun page(items: List<JSONObject>, offset: Int, limit: Int, key: String): JSONObject {
    val end = minOf(items.size.toLong(), offset.toLong() + limit).toInt()
    val selected = JSONArray()
    if (offset < end) for (index in offset until end) selected.put(items[index])
    return JSONObject()
      .put(key, selected)
      .put("offset", offset)
      .put("total", items.size)
      .put("hasMore", end < items.size)
      .put("nextOffset", if (end < items.size) end else JSONObject.NULL)
  }

  companion object {
    const val NAMESPACE = "adb_control"
    const val BEGIN = "BUTTERCUBE_ADB_JSON_BEGIN"
    const val END = "BUTTERCUBE_ADB_JSON_END"
    private const val MAIN_TIMEOUT_MS = 1500L
    private const val REQUEST_TIMEOUT_MS = 3000L
    private const val WAIT_REQUEST_TIMEOUT_MS = 12000L
    private const val MAX_CONDITION_WAIT_MS = 10000
    private const val IMMEDIATE_QUERY_TIMEOUT_MS = 1000L
    private const val FOCUS_QUERY_INTERVAL_MS = 100L
    private const val WAIT_RESULT_TTL_MS = 60000L
    private const val MAX_ASYNC_WAITS = 16
    private const val MAX_WAIT_MS = 1500
    private const val MAX_PAGE = 100

    @JvmStatic fun isRequest(args: Array<String>?): Boolean = args?.firstOrNull() == NAMESPACE

    @JvmStatic fun writeTransportError(writer: PrintWriter, message: String?) {
      writeFrame(writer, error("", "transport_error", message ?: "Cannot open output"))
    }

    private fun error(operation: String, code: String, message: String): JSONObject =
      JSONObject()
        .put("version", 1)
        .put("ok", false)
        .put("operation", operation)
        .put("error", JSONObject().put("code", code).put("message", message))

    private fun writeFrame(writer: PrintWriter, response: JSONObject) {
      writer.println(BEGIN)
      writer.println(response.toString())
      writer.println(END)
      writer.flush()
    }
  }
}

internal class RequestException(val code: String, message: String) : RuntimeException(message)

internal data class Request(
  val operation: String,
  val argument: String?,
  val options: Map<String, String>,
) {
  fun intOption(name: String, default: Int, min: Int, max: Int): Int {
    val value = options[name] ?: return default
    return value.toIntOrNull()?.takeIf { it in min..max }
      ?: throw RequestException("invalid_request", "$name must be between $min and $max")
  }

  fun longOption(name: String, default: Long): Long {
    val value = options[name] ?: return default
    return value.toLongOrNull()?.takeIf { it >= 0 }
      ?: throw RequestException("invalid_request", "$name must be a non-negative integer")
  }

  companion object {
    fun parse(args: Array<String>): Request {
      val operation = args.firstOrNull()
        ?: throw RequestException("invalid_request", "An operation is required")
      val supported =
        when (operation) {
          "info", "focus" -> emptySet()
          "commands" -> setOf("offset", "limit")
          "run" -> setOf("wait-ms")
          "tree" -> setOf("window", "path", "offset", "limit")
          "speech" -> setOf("since")
          "wait", "wait-start" -> setOf("speech", "focus-text", "focus-id", "focus-type", "since", "timeout-ms")
          "wait-result" -> setOf("id")
          else -> throw RequestException("invalid_request", "Unknown operation: $operation")
        }
      var argument: String? = null
      val options = mutableMapOf<String, String>()
      for (arg in args.drop(1)) {
        if (arg.startsWith("--")) {
          val equals = arg.indexOf('=')
          if (equals <= 2) throw RequestException("invalid_request", "Options must use --name=value")
          val name = arg.substring(2, equals)
          if (name !in supported || options.put(name, arg.substring(equals + 1)) != null) {
            throw RequestException("invalid_request", "Unknown or duplicate option: $name")
          }
        } else if (operation == "run" && argument == null) {
          argument = arg
        } else {
          throw RequestException("invalid_request", "Unexpected argument: $arg")
        }
      }
      if (operation == "run" && argument.isNullOrEmpty()) {
        throw RequestException("invalid_request", "A command ID is required")
      }
      return Request(operation, argument, options)
    }
  }
}

internal class Observations {
  private data class Speech(val sequence: Long, val time: Long, val text: String)
  private data class SubmittedRange(val attempt: String, val start: Int, val end: Int, val sequence: Long)
  private data class SubmittedSource(
    val text: String, val ranges: MutableList<SubmittedRange> = mutableListOf(),
  )
  private val monitor = Object()
  private val speeches = ArrayDeque<Speech>()
  private val submittedSources = LinkedHashMap<String, SubmittedSource>(16, 0.75f, true)
  private var focusSequence = 0L
  private var speechSequence = 0L
  private var contentSequence = 0L

  fun focusChanged() = synchronized(monitor) {
    focusSequence++
    monitor.notifyAll()
  }

  fun contentChanged() = synchronized(monitor) {
    contentSequence++
    monitor.notifyAll()
  }

  fun speech(text: String) = synchronized(monitor) {
    speechSequence++
    speeches.addLast(Speech(speechSequence, SystemClock.uptimeMillis(), text))
    if (speeches.size > MAX_SPEECH) speeches.removeFirst()
    monitor.notifyAll()
  }

  fun speech(
    text: String, trace: String?, attempt: String, source: String, start: Int, end: Int,
  ) = synchronized(monitor) {
    val valid = source.length <= MAX_TRACKED_SOURCE &&
      start >= 0 && end > start && end <= source.length && source.substring(start, end) == text
    if (trace != null && valid) {
      var existing = submittedSources[trace]
      if (existing != null) {
        val earliest = speeches.firstOrNull()?.sequence ?: (speechSequence + 1)
        existing.ranges.removeAll { it.sequence < earliest }
        if (existing.ranges.isEmpty()) {
          submittedSources.remove(trace)
          existing = null
        }
      }
      if (existing == null) {
        if (submittedSources.size == MAX_SPEECH) submittedSources.remove(submittedSources.keys.first())
        submittedSources[trace] =
          SubmittedSource(source, mutableListOf(SubmittedRange(attempt, start, end, speechSequence + 1)))
      } else if (existing.text == source) {
        var coveredUntil = start
        for (range in existing.ranges.filter { it.attempt != attempt }.sortedBy { it.start }) {
          if (range.start > coveredUntil) break
          coveredUntil = maxOf(coveredUntil, range.end)
          if (coveredUntil >= end) return@synchronized
        }
        if (existing.ranges.size < MAX_TRACKED_RANGES) {
          existing.ranges.add(SubmittedRange(attempt, start, end, speechSequence + 1))
        } else {
          submittedSources.remove(trace)
        }
      }
    }
    speech(text)
  }

  fun positions(includeContent: Boolean = false): JSONObject = synchronized(monitor) {
    JSONObject().put("focusSequence", focusSequence).put("speechSequence", speechSequence).apply {
      if (includeContent) put("contentSequence", contentSequence)
    }
  }

  fun speechSince(since: Long): JSONObject = synchronized(monitor) {
    val entries = JSONArray()
    speeches.filter { it.sequence > since }.forEach {
      entries.put(JSONObject().put("sequence", it.sequence).put("uptimeMs", it.time).put("text", it.text))
    }
    val earliest = speeches.firstOrNull()?.sequence ?: (speechSequence + 1)
    JSONObject()
      .put("speechSequence", speechSequence)
      .put("earliestSequence", earliest)
      .put("missed", since < earliest - 1)
      .put("stage", "submitted")
      .put("entries", entries)
  }

  fun awaitChange(before: JSONObject, timeoutMs: Long, stop: () -> Boolean) = synchronized(monitor) {
    val deadline = SystemClock.uptimeMillis() + timeoutMs
    while (
      focusSequence == before.getLong("focusSequence")
        && speechSequence == before.getLong("speechSequence")
        && (!before.has("contentSequence") || contentSequence == before.getLong("contentSequence"))
        && !stop()
    ) {
      val remaining = deadline - SystemClock.uptimeMillis()
      if (remaining <= 0) break
      try {
        monitor.wait(remaining)
      } catch (error: InterruptedException) {
        Thread.currentThread().interrupt()
        break
      }
    }
  }

  fun wake() = synchronized(monitor) { monitor.notifyAll() }

  companion object {
    private const val MAX_SPEECH = 200
    private const val MAX_TRACKED_SOURCE = 8192
    private const val MAX_TRACKED_RANGES = 256
  }
}
