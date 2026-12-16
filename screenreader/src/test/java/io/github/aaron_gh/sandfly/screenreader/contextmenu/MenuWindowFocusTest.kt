/*
 * Copyright 2026 Backtalk contributors
 *
 * Licensed under the Apache License, Version 2.0 (the "License");
 * you may not use this file except in compliance with the License.
 * You may obtain a copy of the License at
 *
 *     http://www.apache.org/licenses/LICENSE-2.0
 *
 * Unless required by applicable law or agreed to in writing, software
 * distributed under the License is distributed on an "AS IS" BASIS,
 * WITHOUT WARRANTIES OR CONDITIONS OF ANY KIND, either express or implied.
 * See the License for the specific language governing permissions and
 * limitations under the License.
 */

package io.github.aaron_gh.sandfly.screenreader.contextmenu

import androidx.core.view.accessibility.AccessibilityNodeInfoCompat
import io.github.aaron_gh.sandfly.screenreader.Feedback.Focus
import io.github.aaron_gh.sandfly.screenreader.Feedback.Focus.Action
import io.github.aaron_gh.sandfly.screenreader.Interpretation
import io.github.aaron_gh.sandfly.screenreader.Interpretation.WindowChange.MenuTransition
import io.github.aaron_gh.sandfly.screenreader.Mappers
import io.github.aaron_gh.sandfly.screenreader.focusmanagement.FocusFeedbackMapper
import io.github.aaron_gh.sandfly.screenreader.focusmanagement.FocusProcessorForScreenStateChange
import io.github.aaron_gh.sandfly.utils.FormFactorUtils
import io.github.aaron_gh.sandfly.utils.Performance.EVENT_ID_UNTRACKED
import org.junit.After
import org.junit.Assert.assertEquals
import org.junit.Assert.assertNull
import org.junit.Assert.assertSame
import org.junit.Assert.assertTrue
import org.junit.Before
import org.junit.Test
import org.junit.runner.RunWith
import org.robolectric.RobolectricTestRunner
import org.robolectric.RuntimeEnvironment
import org.robolectric.annotation.Config

@RunWith(RobolectricTestRunner::class)
@Config(sdk = [34])
class MenuWindowFocusTest {
  private val menu = MenuWindowFocus()

  @Before
  fun setUp() {
    FormFactorUtils.initialize(RuntimeEnvironment.getApplication())
    FocusProcessorForScreenStateChange.setFocusNewWindows(false)
  }

  @After
  fun restoreDefault() {
    FocusProcessorForScreenStateChange.setFocusNewWindows(true)
  }

  @Test
  fun listMenuReceivesFocusAndReturnsToItsOrigin() {
    val origin = AccessibilityNodeInfoCompat.obtain()
    menu.open(10, origin)
    val opened = menu.onWindowChanged(20, true)
    assertEquals(MenuTransition.OPENED, opened)
    assertTrue(actions(opened).contains(Action.INITIAL_FOCUS_FIRST_CONTENT))
    menu.close()
    assertEquals(MenuTransition.NONE, menu.onWindowChanged(20, false))
    val target = menu.originFocus()
    val closed = menu.onWindowChanged(10, false)
    assertEquals(MenuTransition.CLOSED, closed)
    val feedback = focusActions(closed, target = target)
    assertEquals(
      listOf(Action.RESTORE_MENU_FOCUS, Action.INITIAL_FOCUS_RESTORE, Action.CLEAR),
      feedback.map { it.action() },
    )
    assertSame(origin, feedback.first().target())
    assertNull(menu.originFocus())
    assertEquals(MenuTransition.NONE, menu.onWindowChanged(10, false))
  }

  @Test
  fun differentWindowDoesNotRestoreThePreviousApp() {
    menu.open(10, AccessibilityNodeInfoCompat.obtain())
    menu.onWindowChanged(20, true)
    menu.close()
    val next = menu.onWindowChanged(30, false)
    assertEquals(MenuTransition.NONE, next)
    assertNull(menu.originFocus())
    assertEquals(listOf(Action.CLEAR), actions(next))
    assertEquals(MenuTransition.NONE, menu.onWindowChanged(10, false))
  }

  @Test
  fun windowThatChangesBeforeMenuDismissalDoesNotLeaveAStaleReturn() {
    menu.open(10, AccessibilityNodeInfoCompat.obtain())
    menu.onWindowChanged(20, true)
    assertEquals(MenuTransition.NONE, menu.onWindowChanged(30, false))
    assertNull(menu.originFocus())
    menu.close()
    assertEquals(MenuTransition.NONE, menu.onWindowChanged(10, false))
  }

  @Test
  fun openingAnotherMenuReplacesThePreviousOrigin() {
    val first = AccessibilityNodeInfoCompat.obtain()
    val second = AccessibilityNodeInfoCompat.obtain()
    menu.open(10, first)
    menu.onWindowChanged(20, true)
    menu.close()
    menu.open(30, second)
    assertSame(second, menu.originFocus())
    menu.onWindowChanged(40, true)
    menu.close()
    assertEquals(MenuTransition.CLOSED, menu.onWindowChanged(30, false))
    assertNull(menu.originFocus())
  }

  @Test
  fun submenuReturnsToTheOriginalWindow() {
    val origin = AccessibilityNodeInfoCompat.obtain()
    menu.open(10, origin)
    menu.onWindowChanged(20, true)
    menu.close()
    menu.showSubmenu()
    assertEquals(MenuTransition.OPENED, menu.onWindowChanged(21, true))
    assertSame(origin, menu.originFocus())
    menu.close()
    assertEquals(MenuTransition.CLOSED, menu.onWindowChanged(10, false))
  }

  @Test
  fun unrelatedWindowsStillFollowTheSetting() {
    assertEquals(listOf(Action.CLEAR), actions(MenuTransition.NONE))
    FocusProcessorForScreenStateChange.setFocusNewWindows(true)
    assertTrue(actions(MenuTransition.NONE).contains(Action.INITIAL_FOCUS_FIRST_CONTENT))
  }

  @Test
  fun openingAMenuWithTheSettingOffDoesNotRestoreACachedAppNode() {
    assertTrue(!actions(MenuTransition.OPENED, force = true).contains(Action.RESTORE_TO_CACHE))
    FocusProcessorForScreenStateChange.setFocusNewWindows(true)
    assertTrue(actions(MenuTransition.OPENED, force = true).contains(Action.RESTORE_TO_CACHE))
  }

  @Test
  fun menuWithoutOriginFocusFallsBackToHistory() {
    menu.open(10, null)
    menu.onWindowChanged(20, true)
    menu.close()
    assertEquals(MenuTransition.CLOSED, menu.onWindowChanged(10, false))
    assertEquals(
      listOf(Action.INITIAL_FOCUS_RESTORE, Action.CLEAR),
      actions(MenuTransition.CLOSED),
    )
  }

  @Test
  fun closingMenuDoesNotUseTheSharedDialogCache() {
    val origin = AccessibilityNodeInfoCompat.obtain()
    val feedback = focusActions(MenuTransition.CLOSED, force = true, target = origin)
    assertEquals(Action.RESTORE_MENU_FOCUS, feedback.first().action())
    assertTrue(feedback.none { it.action() == Action.RESTORE_TO_CACHE })
  }

  @Test
  fun normalWindowFocusBehaviorIsUnchangedWhenSettingIsOn() {
    FocusProcessorForScreenStateChange.setFocusNewWindows(true)
    val origin = AccessibilityNodeInfoCompat.obtain()
    val feedback = focusActions(MenuTransition.CLOSED, force = true, target = origin)
    assertEquals(Action.RESTORE_TO_CACHE, feedback.first().action())
    assertTrue(feedback.none { it.action() == Action.RESTORE_MENU_FOCUS })
  }

  @Test
  fun menuWithoutOriginWindowDoesNotKeepOrRestoreItsFocus() {
    menu.open(-1, AccessibilityNodeInfoCompat.obtain())
    assertNull(menu.originFocus())
    menu.onWindowChanged(20, true)
    menu.close()
    assertEquals(MenuTransition.NONE, menu.onWindowChanged(10, false))
  }

  private fun actions(transition: MenuTransition, force: Boolean = false): List<Action> =
    focusActions(transition, force).map { it.action() }

  private fun focusActions(
    transition: MenuTransition,
    force: Boolean = false,
    target: AccessibilityNodeInfoCompat? = null,
  ): List<Focus> {
    val variables =
      Mappers.Variables(
        RuntimeEnvironment.getApplication(),
        null,
        Interpretation.WindowChange.create(force, null, transition, target),
        null,
      )
    return FocusFeedbackMapper.mapWindowChangeToFocusAction(EVENT_ID_UNTRACKED, variables, 0)
      .failovers()
      .mapNotNull { it.focus() }
  }
}
