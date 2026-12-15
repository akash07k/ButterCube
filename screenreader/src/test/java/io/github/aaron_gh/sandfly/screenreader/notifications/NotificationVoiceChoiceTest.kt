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

package io.github.aaron_gh.sandfly.screenreader.notifications

import android.os.Looper
import android.speech.tts.TextToSpeech
import io.github.aaron_gh.sandfly.utils.output.VoiceProfiles.VoiceProfile
import org.junit.Assert.assertEquals
import org.junit.Assert.assertFalse
import org.junit.Assert.assertTrue
import org.junit.Test
import org.junit.runner.RunWith
import org.robolectric.RobolectricTestRunner
import org.robolectric.RuntimeEnvironment
import org.robolectric.Shadows.shadowOf
import org.robolectric.annotation.Config
import org.robolectric.shadows.ShadowTextToSpeech

@RunWith(RobolectricTestRunner::class)
@Config(sdk = [34])
class NotificationVoiceChoiceTest {
  private val sandFly = NotificationReader.SANDFLY_VOICE

  @Test
  fun aDifferentVoiceIsReadOverSandFlysSpeechWithTheSwitchOn() {
    assertTrue(NotificationReader.readsOverSpeech("3", overOtherVoice = true, limited = false))
    assertFalse(NotificationReader.readsOverSpeech("3", overOtherVoice = false, limited = false))
    assertFalse(NotificationReader.readsOverSpeech("3", overOtherVoice = true, limited = true))
  }

  @Test
  fun sandFlysOwnVoiceAlwaysWaitsForSandFlysSpeech() {
    assertFalse(NotificationReader.readsOverSpeech(sandFly, overOtherVoice = true, limited = false))
  }

  @Test
  fun announcementsShareTheConnectionThatReadsNotificationsInSandFlysVoice() {
    // The notification voice is the profile SandFly speaks with, at another volume.
    assertEquals(sandFly, NotificationReader.announcingKey("3", hasVoice = true, readingKey = sandFly))
    // SandFly's own voice at another volume.
    assertEquals(sandFly, NotificationReader.announcingKey("", hasVoice = false, readingKey = sandFly))
  }

  @Test
  fun announcementsUseTheNotificationProfileOtherwise() {
    // Another profile reads notifications.
    assertEquals("3", NotificationReader.announcingKey("3", hasVoice = true, readingKey = "3"))
    // The profile SandFly speaks with, at the speech volume: notifications in SandFly's speech.
    assertEquals("3", NotificationReader.announcingKey("3", hasVoice = true, readingKey = ""))
    // SandFly's voice at the speech volume.
    assertEquals("", NotificationReader.announcingKey("", hasVoice = false, readingKey = ""))
  }

  @Test
  fun observerSeesOnlyTextSubmittedByTheSeparateVoice() {
    val submitted = mutableListOf<String>()
    val voice = NotificationVoice(RuntimeEnvironment.getApplication()) { submitted += it.toString() }
    try {
      voice.use(VoiceProfile("1", "Test", "", "", "", 100, 1f, 1f, false))
      voice.speak("discarded", flush = false, locale = null, listener = null)
      voice.speak("kept", flush = true, locale = null, listener = null)
      assertTrue(submitted.isEmpty())
      val tts = ShadowTextToSpeech.getLastTextToSpeechInstance()
      shadowOf(tts).onInitListener.onInit(TextToSpeech.SUCCESS)
      shadowOf(Looper.getMainLooper()).idle()
      assertEquals(listOf("kept"), submitted)
    } finally {
      voice.shutdown()
    }
  }
}
