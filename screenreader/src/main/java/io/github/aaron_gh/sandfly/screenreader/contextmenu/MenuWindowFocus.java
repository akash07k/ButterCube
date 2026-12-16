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

package io.github.aaron_gh.sandfly.screenreader.contextmenu;

import androidx.core.view.accessibility.AccessibilityNodeInfoCompat;
import io.github.aaron_gh.sandfly.screenreader.Interpretation.WindowChange.MenuTransition;
import org.checkerframework.checker.nullness.qual.Nullable;

/** Tracks the window to return to after a list menu closes. */
final class MenuWindowFocus {
  private static final int NO_WINDOW = -1;

  private int originWindow = NO_WINDOW;
  private int menuWindow = NO_WINDOW;
  private @Nullable AccessibilityNodeInfoCompat originFocus;
  private boolean showing;
  private boolean awaitingReturn;

  void open(int windowId, @Nullable AccessibilityNodeInfoCompat focus) {
    originWindow = windowId;
    originFocus = windowId == NO_WINDOW ? null : focus;
    menuWindow = NO_WINDOW;
    showing = true;
    awaitingReturn = false;
  }

  void showSubmenu() {
    showing = true;
    awaitingReturn = false;
  }

  int originWindow() {
    return originWindow;
  }

  @Nullable AccessibilityNodeInfoCompat originFocus() {
    return originFocus;
  }

  void close() {
    if (showing) {
      showing = false;
      awaitingReturn = originWindow != NO_WINDOW;
      if (!awaitingReturn) {
        originFocus = null;
      }
    }
  }

  MenuTransition onWindowChanged(int windowId, boolean ownMenuWindow) {
    if (showing && ownMenuWindow) {
      menuWindow = windowId;
      return MenuTransition.OPENED;
    }
    if (showing && windowId != originWindow && windowId != menuWindow) {
      originWindow = NO_WINDOW;
      originFocus = null;
    }
    if (!showing && awaitingReturn && windowId != menuWindow) {
      awaitingReturn = false;
      MenuTransition transition =
          windowId == originWindow ? MenuTransition.CLOSED : MenuTransition.NONE;
      originFocus = null;
      return transition;
    }
    return MenuTransition.NONE;
  }
}
