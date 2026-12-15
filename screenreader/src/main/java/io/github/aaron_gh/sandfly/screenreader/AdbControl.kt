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
  private val inspectionWorker = ThreadPoolExecutor(0, 1, 30, TimeUnit.SECONDS, LinkedBlockingQueue<Runnable>())
  private val queryWorker = ThreadPoolExecutor(0, 1, 30, TimeUnit.SECONDS, ArrayBlockingQueue<Runnable>(1))
  private val querySlot = AtomicReference<Any?>()
  private val observations = Observations()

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
      else -> Unit
    }
  }

  fun onSpeech(text: CharSequence) {
    if (enabled()) observations.speech(text.toString())
  }

  private fun enabled(): Boolean =
    SharedPreferencesUtils.getSharedPreferences(service)
      .getBoolean(service.getString(R.string.pref_adb_control_key), false)

  fun dumpAsync(fd: ParcelFileDescriptor, args: Array<String>) {
    val deadline = SystemClock.uptimeMillis() + REQUEST_TIMEOUT_MS
    try {
      val executor = if (args.firstOrNull() in setOf("tree", "focus")) inspectionWorker else worker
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
  private val monitor = Object()
  private val speeches = ArrayDeque<Speech>()
  private var focusSequence = 0L
  private var speechSequence = 0L

  fun focusChanged() = synchronized(monitor) {
    focusSequence++
    monitor.notifyAll()
  }

  fun speech(text: String) = synchronized(monitor) {
    speechSequence++
    speeches.addLast(Speech(speechSequence, SystemClock.uptimeMillis(), text))
    if (speeches.size > MAX_SPEECH) speeches.removeFirst()
    monitor.notifyAll()
  }

  fun positions(): JSONObject = synchronized(monitor) {
    JSONObject().put("focusSequence", focusSequence).put("speechSequence", speechSequence)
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
  }
}
