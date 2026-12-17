/*
 * Copyright 2026 SandFly contributors
 *
 * Licensed under the Apache License, Version 2.0 (the "License"); you may not
 * use this file except in compliance with the License. You may obtain a copy of
 * the License at
 *
 * http://www.apache.org/licenses/LICENSE-2.0
 *
 * Unless required by applicable law or agreed to in writing, software
 * distributed under the License is distributed on an "AS IS" BASIS, WITHOUT
 * WARRANTIES OR CONDITIONS OF ANY KIND, either express or implied. See the
 * License for the specific language governing permissions and limitations under
 * the License.
 */

package io.github.aaron_gh.sandfly.screenreader.focusmanagement

import android.graphics.Rect
import android.os.SystemClock
import android.view.accessibility.AccessibilityEvent
import android.view.accessibility.AccessibilityNodeInfo
import androidx.core.view.accessibility.AccessibilityNodeInfoCompat
import io.github.aaron_gh.sandfly.screenreader.ActorState
import io.github.aaron_gh.sandfly.screenreader.ActorStateWritable
import io.github.aaron_gh.sandfly.screenreader.Feedback
import io.github.aaron_gh.sandfly.screenreader.Pipeline
import io.github.aaron_gh.sandfly.screenreader.SandFlyService
import io.github.aaron_gh.sandfly.screenreader.compositor.Compositor
import io.github.aaron_gh.sandfly.screenreader.focusmanagement.record.AccessibilityFocusActionHistory
import io.github.aaron_gh.sandfly.screenreader.focusmanagement.record.FocusActionInfo
import io.github.aaron_gh.sandfly.utils.Filter
import io.github.aaron_gh.sandfly.utils.FormFactorUtils
import io.github.aaron_gh.sandfly.utils.Performance.EVENT_ID_UNTRACKED
import io.github.aaron_gh.sandfly.utils.input.ScrollEventInterpreter
import org.junit.After
import org.junit.Assert.assertEquals
import org.junit.Assert.assertTrue
import org.junit.Before
import org.junit.Test
import org.junit.runner.RunWith
import org.robolectric.Robolectric
import org.robolectric.RobolectricTestRunner
import org.robolectric.RuntimeEnvironment
import org.robolectric.annotation.Config
import org.robolectric.util.ReflectionHelpers

@RunWith(RobolectricTestRunner::class)
@Config(sdk = [35])
class FocusWhileScrollingTest {
  class TestService : SandFlyService() {
    var rawFocus: AccessibilityNodeInfo? = null
    var activeRoot: AccessibilityNodeInfo? = null

    override fun findFocus(focus: Int): AccessibilityNodeInfo? =
      rawFocus?.let { AccessibilityNodeInfo.obtain(it) }

    override fun getRootInActiveWindow(): AccessibilityNodeInfo? = activeRoot
  }

  private class Node(
    id: Long,
    bounds: Rect,
    source: AccessibilityNodeInfo = AccessibilityNodeInfo.obtain(),
  ) : AccessibilityNodeInfoCompat(source) {
    var labelAfterRefresh: String? = null
    var focusedAfterRefresh: Boolean? = null
    var available = true

    init {
      ReflectionHelpers.setField(unwrap(), "mSourceNodeId", id)
      setBoundsInScreen(bounds)
      isVisibleToUser = true
    }

    override fun refresh(): Boolean {
      labelAfterRefresh?.let { text = it }
      focusedAfterRefresh?.let { isAccessibilityFocused = it }
      return available
    }
  }

  private lateinit var service: TestService
  private lateinit var processor: FocusProcessorForLogicalNavigation
  private lateinit var list: Node
  private lateinit var target: Node
  private var visibleFocus: AccessibilityNodeInfoCompat? = null
  private val feedback = ArrayList<Feedback>()
  private var acceptFeedback = true
  private val trackClass =
    FocusProcessorForLogicalNavigation::class.java.declaredClasses.single {
      it.simpleName == "ScrollTrack"
    }
  private lateinit var track: Any
  private var scrollUptime = 0L
  private var previousDirectTouch = 0L
  private var previousScrollCount = 0
  private var previousScrollEventUptime = 0L
  private var previousScrollDelta = 0

  @Before
  fun setUp() {
    previousDirectTouch =
      ReflectionHelpers.getStaticField(ScrollEventInterpreter::class.java, "lastDirectTouchUptime")
    ReflectionHelpers.setStaticField(ScrollEventInterpreter::class.java, "lastDirectTouchUptime", -1L)
    previousScrollCount =
      ReflectionHelpers.getStaticField(FocusProcessorForLogicalNavigation::class.java, "scrollActionCount")
    previousScrollEventUptime =
      ReflectionHelpers.getStaticField(FocusProcessorForLogicalNavigation::class.java, "lastScrollEventUptime")
    previousScrollDelta =
      ReflectionHelpers.getStaticField(FocusProcessorForLogicalNavigation::class.java, "scrollDeltaSumY")
    service = Robolectric.buildService(TestService::class.java).get()
    FormFactorUtils.initialize(service)
    val monitor =
      object : AccessibilityFocusMonitor(service, null, null) {
        override fun getAccessibilityFocus(
          useInputFocusIfEmpty: Boolean,
          requireEditable: Boolean,
          isCurrent: Filter<AccessibilityNodeInfoCompat>?,
        ): AccessibilityNodeInfoCompat? = visibleFocus
      }
    processor =
      FocusProcessorForLogicalNavigation(
          service,
          null,
          monitor,
          null,
          null,
          Compositor.TextComposer { _, _, _ -> null },
          null,
        )
        .apply {
          setPipeline(Pipeline.FeedbackReturner { feedback.add(it); acceptFeedback })
        }
    TraversalTreeCache.forgetScrolledAway()
    list = Node(1, Rect(0, 384, 1080, 2400))
    target = Node(2, Rect(32, 384, 1038, -684)).apply {
      text = "Post"
      isAccessibilityFocused = true
      isVisibleToUser = false
    }
    service.rawFocus = target.unwrap()
    service.activeRoot = list.unwrap()
    track =
      trackClass.declaredConstructors.single().apply { isAccessible = true }
        .newInstance(null, list, null, EVENT_ID_UNTRACKED)
    ReflectionHelpers.setField(track, "actionCountAtStart", previousScrollCount)
    scrollUptime = SystemClock.uptimeMillis()
    ReflectionHelpers.setField(processor, "lastAutoScrollUptime", scrollUptime)
    ReflectionHelpers.setStaticField(
      FocusProcessorForLogicalNavigation::class.java,
      "lastScrollEventUptime",
      SystemClock.uptimeMillis() - 200,
    )
  }

  @After
  fun tearDown() {
    TraversalTreeCache.forgetScrolledAway()
    ReflectionHelpers.setStaticField(
      ScrollEventInterpreter::class.java,
      "lastDirectTouchUptime",
      previousDirectTouch,
    )
    ReflectionHelpers.setStaticField(
      FocusProcessorForLogicalNavigation::class.java,
      "scrollActionCount",
      previousScrollCount,
    )
    ReflectionHelpers.setStaticField(
      FocusProcessorForLogicalNavigation::class.java,
      "lastScrollEventUptime",
      previousScrollEventUptime,
    )
    ReflectionHelpers.setStaticField(
      FocusProcessorForLogicalNavigation::class.java,
      "scrollDeltaSumY",
      previousScrollDelta,
    )
  }

  private fun show(serial: Int = 0) {
    val method =
      FocusProcessorForLogicalNavigation::class.java.getDeclaredMethod(
        "showWhenListStops",
        AccessibilityNodeInfoCompat::class.java,
        AccessibilityNodeInfoCompat::class.java,
        Int::class.javaPrimitiveType,
        trackClass,
        Int::class.javaPrimitiveType,
        Long::class.javaPrimitiveType,
      )
    method.isAccessible = true
    method.invoke(processor, list, target, serial, track, 0, scrollUptime)
  }

  private fun scrolls() = feedback.flatMap { it.failovers() }.mapNotNull { it.scroll() }

  private fun prepareScrollAhead(): ScrollAhead {
    val ahead: ScrollAhead = ReflectionHelpers.getField(processor, "scrollAhead")
    ReflectionHelpers.setField(ahead, "focused", target)
    ReflectionHelpers.setField(ahead, "pages", 1)
    ReflectionHelpers.setField(ahead, "pageList", list)
    ReflectionHelpers.setField(ahead, "pageItemBounds", Rect(0, 453, 1080, 2354))
    ReflectionHelpers.setField(ahead, "lastPageUptime", scrollUptime)
    ReflectionHelpers.setField(ahead, "actionCountAtPage", previousScrollCount)
    ReflectionHelpers.setField(ahead, "deltaSumAtScroll", previousScrollDelta)
    ReflectionHelpers.setStaticField(
      FocusProcessorForLogicalNavigation::class.java,
      "scrollDeltaSumY",
      previousScrollDelta + 1743,
    )
    val listBounds: Rect = ReflectionHelpers.getField(ahead, "pageListBounds")
    listBounds.set(0, 384, 1080, 2400)
    return ahead
  }

  private fun finishScrollAhead() {
    val ahead = prepareScrollAhead()
    ReflectionHelpers.callInstanceMethod<Any?>(ahead, "step")
  }

  @Test
  fun scrollAheadMovingFocusedItemOffScreen_bringsItBack() {
    finishScrollAhead()
    assertEquals(Feedback.Scroll.Action.ENSURE_ON_SCREEN, scrolls().single().action())
    assertEquals(target, scrolls().single().nodeToMoveOnScreen())
  }

  @Test
  fun scrollAheadDoesNotRestoreFocusAfterItMovesElsewhere() {
    service.rawFocus = Node(3, Rect(32, 400, 1038, 600)).unwrap()
    finishScrollAhead()
    assertTrue(scrolls().isEmpty())
  }

  @Test
  fun scrollAheadDoesNotRestoreAfterDirectTouch() {
    ScrollEventInterpreter.clearNavigationAt(scrollUptime)
    finishScrollAhead()
    assertTrue(scrolls().isEmpty())
  }

  @Test
  fun touchEventCancelsScrollAheadRecovery() {
    val ahead = prepareScrollAhead()
    ScrollAhead.onAccessibilityEvent(
      AccessibilityEvent.obtain(AccessibilityEvent.TYPE_TOUCH_INTERACTION_START)
    )
    ReflectionHelpers.callInstanceMethod<Any?>(ahead, "step")
    assertTrue(scrolls().isEmpty())
  }

  @Test
  fun scrollAheadDoesNotRestoreAfterNewNavigationOrScroll() {
    ReflectionHelpers.setField(processor, "navigationSerial", 1)
    finishScrollAhead()
    ReflectionHelpers.setField(processor, "navigationSerial", 0)
    ReflectionHelpers.setStaticField(
      FocusProcessorForLogicalNavigation::class.java,
      "scrollActionCount",
      previousScrollCount + 1,
    )
    finishScrollAhead()
    assertTrue(scrolls().isEmpty())
  }

  @Test
  fun scrollAheadDoesNotRestoreDetachedItemOrInactiveWindow() {
    target.available = false
    finishScrollAhead()
    target.available = true
    service.activeRoot = null
    finishScrollAhead()
    assertTrue(scrolls().isEmpty())
  }

  @Test
  fun rejectedScrollAheadRecoveryKeepsLostItemFallback() {
    acceptFeedback = false
    finishScrollAhead()
    assertEquals(Feedback.Scroll.Action.ENSURE_ON_SCREEN, scrolls().single().action())
    assertTrue(TraversalTreeCache.continuesAfterScrolledAway(target.windowId))
  }

  @Test
  fun scrollAheadDoesNotRestoreItemLosingFocusDuringRefresh() {
    target.focusedAfterRefresh = false
    finishScrollAhead()
    assertTrue(scrolls().isEmpty())
  }

  @Test
  fun scrollAheadRestoresFocusedItemWithUpdatedLabel() {
    target.labelAfterRefresh = "Updated post"
    finishScrollAhead()
    assertEquals(target, scrolls().single().nodeToMoveOnScreen())
  }

  @Test
  fun focusedItemScrolledAboveList_isBroughtBack() {
    show()
    assertEquals(Feedback.Scroll.Action.ENSURE_ON_SCREEN, scrolls().single().action())
    assertEquals(target, scrolls().single().nodeToMoveOnScreen())
  }

  @Test
  fun focusedItemScrolledBelowList_isBroughtBack() {
    target.setBoundsInScreen(Rect(32, 2600, 1038, 2400))
    show()
    assertEquals(target, scrolls().single().nodeToMoveOnScreen())
  }

  @Test
  fun focusedItemExactlyAtListEdge_isBroughtBack() {
    target.setBoundsInScreen(Rect(32, 384, 1038, 384))
    show()
    assertEquals(target, scrolls().single().nodeToMoveOnScreen())
  }

  @Test
  fun focusedItemClippedAtEdge_isStillShown() {
    target.setBoundsInScreen(Rect(32, 2100, 1038, 2400))
    target.isVisibleToUser = true
    visibleFocus = target
    show()
    assertEquals(target, scrolls().single().nodeToMoveOnScreen())
  }

  @Test
  fun focusMovedToAnotherNode_doesNotScrollBack() {
    service.rawFocus = Node(3, Rect(32, 400, 1038, 600)).unwrap()
    show()
    assertTrue(scrolls().isEmpty())
  }

  @Test
  fun newNavigation_doesNotScrollBack() {
    ReflectionHelpers.setField(processor, "navigationSerial", 1)
    show()
    assertTrue(scrolls().isEmpty())
  }

  @Test
  fun focusedItemWithUpdatedLabelBeforeLookup_isBroughtBack() {
    service.rawFocus = AccessibilityNodeInfo.obtain(target.unwrap()).apply { text = "Updated post" }
    target.labelAfterRefresh = "Updated post"
    show()
    assertEquals(target, scrolls().single().nodeToMoveOnScreen())
  }

  @Test
  fun focusedItemWithLabelUpdatedDuringRefresh_isBroughtBack() {
    target.labelAfterRefresh = "Updated post"
    show()
    assertEquals(target, scrolls().single().nodeToMoveOnScreen())
  }

  @Test
  fun focusedItemWithUpdatedDescription_isBroughtBack() {
    target.contentDescription = "Post"
    service.rawFocus = AccessibilityNodeInfo.obtain(target.unwrap()).apply {
      contentDescription = "Updated post"
    }
    show()
    assertEquals(target, scrolls().single().nodeToMoveOnScreen())
  }

  @Test
  fun visibleFocusedItemWithUpdatedLabel_isBroughtBack() {
    visibleFocus = Node(
      2, Rect(32, 2100, 1038, 2400), AccessibilityNodeInfo.obtain(target.unwrap()),
    ).apply {
      text = "Updated post"
      isAccessibilityFocused = true
    }
    assertEquals(target, visibleFocus)
    show()
    assertEquals(visibleFocus, scrolls().single().nodeToMoveOnScreen())
  }

  @Test
  fun visibleFocusedItemWithLabelUpdatedDuringRefresh_isBroughtBack() {
    visibleFocus = Node(
      2, Rect(32, 2100, 1038, 2400), AccessibilityNodeInfo.obtain(target.unwrap()),
    ).apply {
      text = "Post"
      labelAfterRefresh = "Updated post"
      isAccessibilityFocused = true
    }
    assertEquals(target, visibleFocus)
    show()
    assertEquals(visibleFocus, scrolls().single().nodeToMoveOnScreen())
  }

  @Test
  fun visibleFocusedItemWithUpdatedDescription_isBroughtBack() {
    target.contentDescription = "Post"
    visibleFocus = Node(
      2, Rect(32, 2100, 1038, 2400), AccessibilityNodeInfo.obtain(target.unwrap()),
    ).apply {
      contentDescription = "Updated post"
      isAccessibilityFocused = true
    }
    assertEquals(target, visibleFocus)
    show()
    assertEquals(visibleFocus, scrolls().single().nodeToMoveOnScreen())
  }

  @Test
  fun nodeLosingFocusDuringRefresh_doesNotScrollBack() {
    target.focusedAfterRefresh = false
    show()
    assertTrue(scrolls().isEmpty())
  }

  @Test
  fun visibleNodeLosingFocusDuringRefresh_doesNotScrollBack() {
    visibleFocus = Node(
      2, Rect(32, 2100, 1038, 2400), AccessibilityNodeInfo.obtain(target.unwrap()),
    ).apply {
      text = "Post"
      isAccessibilityFocused = true
      focusedAfterRefresh = false
    }
    assertEquals(target, visibleFocus)
    show()
    assertTrue(scrolls().isEmpty())
  }

  @Test
  fun missingOrUnfocusedNode_doesNotScrollBack() {
    target.available = false
    show()
    target.available = true
    target.isAccessibilityFocused = false
    show()
    service.rawFocus = null
    show()
    assertTrue(scrolls().isEmpty())
  }

  @Test
  fun differentActiveWindow_doesNotScrollBack() {
    service.activeRoot = Node(3, Rect(0, 0, 1080, 2400)).apply {
      ReflectionHelpers.setField(unwrap(), "mWindowId", 1)
    }.unwrap()
    show()
    service.activeRoot = null
    show()
    assertTrue(scrolls().isEmpty())
  }

  @Test
  fun newerScroll_doesNotScrollBack() {
    ReflectionHelpers.setField(processor, "lastAutoScrollUptime", scrollUptime + 1)
    show()
    assertTrue(scrolls().isEmpty())
  }

  @Test
  fun newerScrollAtSameTime_doesNotScrollBack() {
    ReflectionHelpers.setStaticField(
      FocusProcessorForLogicalNavigation::class.java,
      "scrollActionCount",
      previousScrollCount + 1,
    )
    show()
    assertTrue(scrolls().isEmpty())
  }

  @Test
  fun touchExplorationOrWindowChange_doesNotScrollBack() {
    for (source in listOf(FocusActionInfo.TOUCH_EXPLORATION, FocusActionInfo.SCREEN_STATE_CHANGE)) {
      val history = AccessibilityFocusActionHistory(RuntimeEnvironment.getApplication())
      history.onAccessibilityFocusAction(
        target,
        FocusActionInfo.builder().setSourceAction(source).build(),
        scrollUptime,
        null,
      )
      processor.setActorState(
        ActorState(
          ActorStateWritable(
            null, null, null, null, history.reader, null, null, null, null, null, null, null, null, null,
          )
        )
      )
      show()
      assertTrue(scrolls().isEmpty())
    }
  }

  @Test
  fun directTouchAfterScroll_doesNotScrollBack() {
    target.setBoundsInScreen(Rect(32, 2100, 1038, 2400))
    target.isVisibleToUser = true
    visibleFocus = target
    ScrollEventInterpreter.clearNavigationAt(SystemClock.uptimeMillis())
    show()
    assertTrue(scrolls().isEmpty())
  }
}
