/*
 * Copyright 2026 SandFly contributors
 *
 * Licensed under the Apache License, Version 2.0 (the "License"); you may not
 * use this file except in compliance with the License. You may obtain a copy of
 * the License at http://www.apache.org/licenses/LICENSE-2.0
 */

package io.github.aaron_gh.sandfly.utils.output

import android.os.Bundle
import android.os.Handler
import android.os.Looper
import android.speech.tts.TextToSpeech
import io.github.aaron_gh.sandfly.utils.output.VoiceProfiles.VoiceProfile
import org.junit.Assert.assertEquals
import org.junit.Assert.assertTrue
import org.junit.Test
import org.junit.runner.RunWith
import org.robolectric.RobolectricTestRunner
import org.robolectric.RuntimeEnvironment
import org.robolectric.Shadows.shadowOf
import org.robolectric.annotation.Config
import org.robolectric.annotation.Implementation
import org.robolectric.annotation.Implements
import org.robolectric.shadows.ShadowTextToSpeech

@RunWith(RobolectricTestRunner::class)
@Config(sdk = [34], shadows = [ProfileVoiceDiagnosticTest.QuietSpeech::class])
class ProfileVoiceDiagnosticTest {
  @Implements(TextToSpeech::class)
  class QuietSpeech : ShadowTextToSpeech() {
    @Implementation
    override fun speak(text: CharSequence, queueMode: Int, params: Bundle?, utteranceId: String?): Int =
      TextToSpeech.SUCCESS
  }

  @Test
  fun acceptedThenFailedVoiceReportsItsTraceBeforeFallback() {
    val submitted = mutableListOf<Pair<String, String?>>()
    var fallback = false
    val voice = ProfileVoice(
      RuntimeEnvironment.getApplication(),
      Handler(Looper.getMainLooper()),
      object : ProfileVoice.Listener {
        override fun onStart(utteranceId: String) {}
        override fun onDone(utteranceId: String, success: Boolean) {}
        override fun onSubmitted(text: CharSequence, trace: String?, attempt: String) {
          submitted += text.toString() to trace
        }
      },
      "DiagnosticProfile",
    )
    try {
      voice.setProfile(VoiceProfile("1", "Test", "", "", "", 100, 1f, 1f, false), null)
      voice.speak("utterance", "hello", 1f, 1f, null, "trace") { fallback = true }
      val tts = ShadowTextToSpeech.getLastTextToSpeechInstance()
      shadowOf(tts).onInitListener.onInit(TextToSpeech.SUCCESS)
      shadowOf(Looper.getMainLooper()).runOneTask()
      assertEquals(listOf("hello" to "trace"), submitted)
      shadowOf(tts).utteranceProgressListener.onError("DiagnosticProfile_0")
      shadowOf(Looper.getMainLooper()).idle()
      assertTrue(fallback)
    } finally {
      voice.shutdown()
    }
  }
}
