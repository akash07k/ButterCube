/*
 * Copyright 2026 SandFly contributors
 *
 * Licensed under the Apache License, Version 2.0 (the "License"); you may not
 * use this file except in compliance with the License. You may obtain a copy of
 * the License at http://www.apache.org/licenses/LICENSE-2.0
 */

package io.github.aaron_gh.sandfly.utils.output;

import java.util.concurrent.atomic.AtomicLong;
import org.checkerframework.checker.nullness.qual.Nullable;

/** Internal identity and submission information for speech diagnostics. */
public final class DiagnosticSpeech {
  public static final String PARAM_TRACE = "sandfly.internal.diagnostic_speech_trace";
  private static final AtomicLong nextTrace = new AtomicLong();

  private DiagnosticSpeech() {}

  public static String newTrace() {
    return Long.toString(nextTrace.incrementAndGet());
  }

  @FunctionalInterface
  public interface Observer {
    void onSubmitted(
        CharSequence text, @Nullable String trace, String attempt, CharSequence source,
        int start, int end);
  }
}
