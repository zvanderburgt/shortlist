let audio: AudioContext | undefined;

// Start audio during the click, while the browser still has user activation.
export function prepareExtractionChime() {
  try {
    audio ??= new AudioContext();
    if (audio.state !== "running") void audio.resume().catch(() => {});
    return audio;
  } catch {
    // Audio may be unavailable or blocked by browser settings.
    return undefined;
  }
}

export function playExtractionChime(context?: AudioContext) {
  // Avoid queuing a delayed chime for when the browser resumes audio.
  if (context?.state !== "running") return;

  try {
    const now = context.currentTime;
    for (const [index, frequency] of [659, 988].entries()) {
      const start = now + index * 0.16;
      const tone = context.createOscillator();
      const volume = context.createGain();
      tone.frequency.value = frequency;
      volume.gain.setValueAtTime(0, start);
      volume.gain.linearRampToValueAtTime(0.08, start + 0.012);
      volume.gain.exponentialRampToValueAtTime(0.0001, start + 0.55);
      tone.connect(volume);
      volume.connect(context.destination);
      tone.start(start);
      tone.stop(start + 0.56);
    }
  } catch {
    // Playback failure must never turn a successful extraction into an error.
  }
}
