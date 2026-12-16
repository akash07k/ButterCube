/* Copyright 2026 SandFly contributors. Licensed under the Apache License, Version 2.0. */
package io.github.aaron_gh.sandfly.utils.traversal

import android.view.accessibility.AccessibilityNodeInfo
import androidx.core.view.accessibility.AccessibilityNodeInfoCompat
import org.junit.Assert.assertEquals
import org.junit.Assert.assertNull
import org.junit.Assert.assertTrue
import org.junit.Test
import org.junit.runner.RunWith
import org.robolectric.RobolectricTestRunner
import org.robolectric.annotation.Config

@RunWith(RobolectricTestRunner::class)
@Config(sdk = [34])
class OrderedTraversalOrderTest {
  @Test
  fun alreadyOrderedNodesKeepUnlinkedContentInPlace() {
    val back = Node("back")
    val assistant = Node("assistant")
    val first = Node("first")
    val heading = Node("heading")
    val link = Node("link")
    val last = Node("last")
    val code = Node("code")
    val codeContainer = Node("code container", code)
    val content = Node("content", first, heading, link, last, codeContainer)
    val root = Node("root", back, assistant, content)
    back.before = assistant
    assistant.before = first
    first.before = heading
    heading.before = last
    last.before = code

    assertEquals(
      listOf("root", "back", "assistant", "content", "first", "heading", "link", "last", "code container", "code"),
      order(root),
    )
  }

  @Test
  fun beforeStillReordersNodesWhenNeeded() {
    val first = Node("first")
    val middle = Node("middle")
    val last = Node("last")
    val root = Node("root", first, middle, last)
    last.before = first

    assertEquals(listOf("root", "last", "first", "middle"), order(root))
  }

  @Test
  fun aReversedLinkKeepsItsEarlierLinkedPredecessor() {
    val first = Node("first")
    val middle = Node("middle")
    val last = Node("last")
    val root = Node("root", last, first, middle)
    first.before = middle
    middle.before = last

    assertEquals(listOf("root", "first", "middle", "last"), order(root))
  }

  @Test
  fun anAfterLinkStillReordersWhenBeforeLinksAlreadyHold() {
    val first = Node("first")
    val middle = Node("middle")
    val last = Node("last")
    val root = Node("root", first, middle, last)
    first.before = last
    middle.after = last

    assertEquals(listOf("root", "first", "last", "middle"), order(root))
  }

  @Test
  fun unrelatedReversedLinkKeepsOrderedContent() {
    val first = Node("first")
    val skipped = Node("skipped")
    val second = Node("second")
    val a = Node("a")
    val b = Node("b")
    val root = Node("root", first, skipped, second, a, b)
    first.before = second
    b.before = a

    assertEquals(listOf("root", "first", "skipped", "second", "b", "a"), order(root))
  }

  @Test
  fun unrelatedAfterLinkKeepsOrderedContent() {
    val first = Node("first")
    val skipped = Node("skipped")
    val second = Node("second")
    val b = Node("b")
    val a = Node("a")
    val root = Node("root", first, skipped, second, b, a)
    first.before = second
    b.after = a

    assertEquals(listOf("root", "first", "skipped", "second", "a", "b"), order(root))
  }

  @Test
  fun alreadySatisfiedAfterLinkKeepsInterveningContent() {
    val first = Node("first")
    val skipped = Node("skipped")
    val last = Node("last")
    val root = Node("root", first, skipped, last)
    last.after = first

    assertEquals(listOf("root", "first", "skipped", "last"), order(root))
  }

  @Test
  fun laterBeforeMoveDoesNotInvalidateAnAfterLink() {
    val first = Node("first")
    val middle = Node("middle")
    val last = Node("last")
    val root = Node("root", first, middle, last)
    first.after = middle
    last.before = middle

    assertEquals(listOf("root", "last", "middle", "first"), order(root))
  }

  @Test
  fun cyclicLinksStillLeaveTheTreeTraversable() {
    val first = Node("first")
    val middle = Node("middle")
    val last = Node("last")
    val root = Node("root", first, middle, last)
    first.before = last
    last.before = first

    assertEquals(listOf("root", "middle", "first", "last"), order(root))
  }

  @Test
  fun linkAcrossContainersKeepsInterveningContent() {
    val first = Node("first")
    val middle = Node("middle")
    val last = Node("last")
    val root = Node("root", Node("left", first, middle), Node("right", last))
    first.before = last

    assertEquals(listOf("root", "left", "first", "middle", "right", "last"), order(root))
  }

  @Test
  fun cancellationDuringReorderingDoesNotPublishAPartialTree() {
    val first = Node("first")
    val skipped = Node("skipped")
    val last = Node("last")
    val root = Node("root", first, skipped, last)
    last.before = first
    var collected = false
    var checks = 0
    last.onBeforeRead = { collected = true }
    val controller = OrderedTraversalController()
    controller.setSpeakingNodesCache(HashMap())
    controller.initOrder(root, false) { collected && ++checks >= 7 }

    assertTrue(checks >= 7)
    assertTrue(controller.missesChildren())
    assertNull(controller.findFirst())
  }

  @Test
  fun initialFocusIsRetainedWhenTraversalLinksAreAlreadySatisfied() {
    val first = Node("first")
    val last = Node("last")
    val root = Node("root", first, last)
    first.before = last
    last.unwrap().setRequestInitialAccessibilityFocus(true)
    val controller = OrderedTraversalController()
    controller.setSpeakingNodesCache(HashMap())
    controller.initOrder(root, false)

    assertEquals(last, controller.findInitial(root))
  }

  private fun order(root: Node): List<String> {
    val controller = OrderedTraversalController()
    controller.setSpeakingNodesCache(HashMap())
    controller.initOrder(root, false)
    val names = mutableListOf<String>()
    var node = controller.findFirst()
    while (node != null && names.size < 30) {
      names += (node as Node).name
      node = controller.findNext(node)
    }
    assertNull("Traversal must end", node)
    return names
  }

  @Suppress("DEPRECATION")
  private class Node(val name: String, vararg children: Node) :
    AccessibilityNodeInfoCompat(AccessibilityNodeInfo.obtain()) {
    private val children = children.toList()
    var before: Node? = null
    var after: Node? = null
    var onBeforeRead: (() -> Unit)? = null

    override fun getChildCount() = children.size
    override fun getChild(index: Int): AccessibilityNodeInfoCompat = children[index]
    override fun getTraversalBefore(): AccessibilityNodeInfoCompat? {
      onBeforeRead?.invoke()
      return before
    }
    override fun getTraversalAfter(): AccessibilityNodeInfoCompat? = after
    override fun equals(other: Any?) = this === other
    override fun hashCode() = System.identityHashCode(this)
  }
}
