/* Recording and playback stay on this device until the user finishes a recording. */
(() => {
  "use strict";
  const mic = $("#btn-mic");
  const status = $("#voice-status");
  const message = $("#voice-message");
  const cancelButton = $("#voice-cancel");
  const setting = $("#reply-audio");
  const speech = window.speechSynthesis;
  const canRecord = !!(navigator.mediaDevices?.getUserMedia && window.MediaRecorder);
  // Ask for a codec the server accepts: AAC in MP4 (Safari), else Opus in WebM or MP4 (Chromium).
  const formats = ["audio/mp4;codecs=mp4a.40.2", "audio/webm;codecs=opus", "audio/mp4;codecs=opus", "audio/mp4", "audio/webm"];
  let capture = null;
  let press = null;
  let skipClick = false;
  let playing = null;
  let reading = null;
  const busy = () => !!capture;
  const clock = seconds => {
    const s = Math.max(0, Math.floor(Number(seconds) || 0));
    return `${Math.floor(s / 60)}:${String(s % 60).padStart(2, "0")}`;
  };

  function update() {
    mic.disabled = !!S.run || !navigator.onLine || capture?.phase === "uploading";
    mic.classList.toggle("recording", capture?.phase === "recording");
    mic.setAttribute("aria-label", capture?.mode === "dictation" && capture.phase === "recording"
      ? "Finish dictation" : "Microphone");
    mic.setAttribute("aria-pressed", String(capture?.phase === "recording"));
  }

  function show(text, time = "") {
    status.hidden = !text;
    message.textContent = time ? `${time}  ·  ${text}` : text;
  }

  function release(state) {
    clearInterval(state.timer);
    clearTimeout(state.limit);
    state.stream?.getTracks().forEach(track => track.stop());
    if (capture === state) {
      capture = null;
      show("");
      updateComposer();
    }
  }

  function cancel() {
    if (press) clearTimeout(press.hold);
    press = null;
    if (!capture) return;
    const state = capture;
    state.cancelled = true;
    state.upload?.abort();
    if (state.recorder?.state === "recording") state.recorder.stop();
    release(state);
  }

  async function upload(state) {
    // Release the microphone before waiting for the transcription.
    clearInterval(state.timer);
    clearTimeout(state.limit);
    state.stream?.getTracks().forEach(track => track.stop());
    if (capture !== state || state.cancelled) return;
    state.phase = "uploading";
    state.upload = new AbortController();
    show("Transcribing…");
    updateComposer();
    const blob = new Blob(state.chunks, {type: state.recorder.mimeType || state.format});
    if (!blob.size) {
      release(state);
      toast("I didn't hear anything. Try again.");
      return;
    }
    try {
      const response = await fetch(state.mode === "note" ? "/api/stt?note=1" : "/api/stt", {
        method: "POST", body: blob, signal: state.upload.signal,
      });
      if (capture !== state) return;
      if (response.status === 401) { showLogin(); return; }
      const data = await response.json().catch(() => ({}));
      if (!response.ok) {
        toast(response.status === 413 ? "That recording is too long. Try a shorter one."
          : response.status === 429 ? "Another recording is being transcribed. Try again in a moment."
          : response.status === 422 ? "I didn't catch that. Try speaking a little closer."
          : "Couldn't transcribe the recording. Please try again.");
        return;
      }
      if (!data.text) { toast("I didn't hear anything. Try again."); return; }
      if (state.mode === "note" && data.voice) {
        release(state);
        await send(data.text, {voice: data.voice});
      } else {
        const before = el.input.value;
        const join = before && !/\s$/.test(before) ? " " : "";
        el.input.value = before + join + data.text;
        updateComposer();
        el.input.setSelectionRange(el.input.value.length, el.input.value.length);
      }
    } catch (error) {
      if (!state.cancelled) toast(NET_ERR);
    } finally { release(state); }
  }

  function finish() {
    if (!capture) return;
    if (capture.phase === "opening") { cancel(); return; }
    if (capture.recorder?.state === "recording") {
      capture.phase = "finishing";
      capture.recorder.stop();
    }
  }

  async function record(mode, held = false) {
    if (capture || S.run || !navigator.onLine || el.chat.hidden) return;
    const state = {mode, held, phase:"opening", chunks:[]};
    capture = state;
    show("Opening the microphone…");
    updateComposer();
    try {
      const stream = await navigator.mediaDevices.getUserMedia({audio:true});
      if (state.cancelled || capture !== state) {
        stream.getTracks().forEach(track => track.stop());
        return;
      }
      state.stream = stream;
      state.format = formats.find(type => MediaRecorder.isTypeSupported?.(type));
      const recorder = new MediaRecorder(stream, state.format ? {mimeType:state.format} : undefined);
      state.recorder = recorder;
      recorder.addEventListener("dataavailable", event => { if (event.data.size) state.chunks.push(event.data); });
      recorder.addEventListener("stop", () => upload(state), {once:true});
      recorder.addEventListener("error", () => {
        if (capture !== state) return;
        cancel();
        toast("The microphone stopped. Please try again.");
      }, {once:true});
      recorder.start();
      state.phase = "recording";
      const start = performance.now();
      const label = mode === "dictation" ? "Listening · tap the mic when done"
        : held ? "Release to send · slide left to cancel" : "Press Shift and Enter to send";
      const tick = () => {
        // The live region announces mode changes; the clock is visual only.
        if (!state.clock) {
          state.clock = document.createElement("span");
          state.clock.className = "recording-clock";
          state.clock.setAttribute("aria-hidden", "true");
          show(label);
          message.prepend(state.clock);
        }
        state.clock.textContent = clock((performance.now() - start) / 1000) + "  ·  ";
      };
      tick();
      state.timer = setInterval(tick, 250);
      state.limit = setTimeout(finish, 59000);
      updateComposer();
    } catch (error) {
      const current = capture === state;
      release(state);
      if (current) toast(error.name === "NotAllowedError"
        ? "Allow microphone access to record." : "Couldn't start the microphone.");
    }
  }

  mic.addEventListener("pointerdown", event => {
    if (!event.isPrimary || event.button !== 0 || capture || S.run) return;
    skipClick = false;
    const point = {id:event.pointerId, x:event.clientX, held:false};
    press = point;
    mic.setPointerCapture(event.pointerId);
    point.hold = setTimeout(() => {
      point.held = true;
      skipClick = true;
      void record("note", true);
    }, 320);
  });
  mic.addEventListener("pointermove", event => {
    if (press?.id !== event.pointerId || press.x - event.clientX < 72) return;
    skipClick = true;
    cancel();
    toast("Recording cancelled");
  });
  mic.addEventListener("pointerup", event => {
    if (press?.id !== event.pointerId) return;
    const point = press;
    clearTimeout(point.hold);
    press = null;
    if (point.held) finish();
  });
  mic.addEventListener("pointercancel", () => {
    if (press) { skipClick = true; cancel(); }
  });
  mic.addEventListener("contextmenu", event => event.preventDefault());
  mic.addEventListener("click", event => {
    if (skipClick && event.detail) { skipClick = false; return; }
    skipClick = false;
    if (capture?.mode === "dictation") finish();
    else if (!capture) void record("dictation");
  });
  mic.addEventListener("keydown", event => {
    if (event.key !== "Enter" || !event.shiftKey) return;
    event.preventDefault();
    if (event.repeat) return;
    if (capture?.mode === "note") finish();
    else if (!capture) void record("note");
  });
  cancelButton.addEventListener("click", cancel);
  document.addEventListener("visibilitychange", () => {
    if (document.hidden && capture?.phase !== "uploading") cancel();
  });

  function bubble(node, text, voice) {
    node.classList.add("voice-bubble");
    const player = h(`<div class="voice-player">
      <button class="voice-play" type="button" aria-label="Play voice note">▶</button>
      <div class="waveform" aria-hidden="true"></div><span class="voice-duration"></span>
      <audio preload="none"></audio></div>`);
    const audio = $("audio", player);
    const button = $("button", player);
    audio.src = "/api/voice/" + encodeURIComponent(voice.id);
    const wave = $(".waveform", player);
    for (const amplitude of voice.waveform || []) {
      const bar = document.createElement("i");
      bar.style.setProperty("--amplitude", Math.max(.12, Math.min(1, Number(amplitude) || 0)));
      wave.append(bar);
    }
    const duration = $(".voice-duration", player);
    duration.textContent = clock(voice.duration);
    duration.setAttribute("aria-label", `Duration ${clock(voice.duration)}`);
    const updateTime = () => {
      const fraction = audio.currentTime / (audio.duration || voice.duration || 1);
      [...wave.children].forEach((bar, index) => bar.classList.toggle("played", index < fraction * wave.children.length));
    };
    const playingState = on => {
      button.textContent = on ? "Ⅱ" : "▶";
      button.setAttribute("aria-label", on ? "Pause voice note" : "Play voice note");
    };
    audio.addEventListener("timeupdate", updateTime);
    audio.addEventListener("play", () => playingState(true));
    audio.addEventListener("pause", () => playingState(false));
    audio.addEventListener("ended", () => { audio.currentTime = 0; playingState(false); });
    button.onclick = async () => {
      if (!audio.paused) { audio.pause(); return; }
      if (playing && playing !== audio) playing.pause();
      playing = audio;
      try { await audio.play(); } catch { toast("Couldn't play that recording. Try again."); }
    };
    const transcript = h('<details class="voice-transcript"><summary>Transcript</summary><p></p></details>');
    $("p", transcript).textContent = text;
    node.append(player, transcript);
  }

  function reply(node) {
    if (!speech || !$(".md", node)?.textContent.trim()) return;
    const button = h(`<button type="button" class="read-reply" aria-label="Read reply aloud">
      <svg viewBox="0 0 24 24" aria-hidden="true"><path d="M4 9h4l4-3v12l-4-3H4zM15 9a4 4 0 0 1 0 6m2-9a8 8 0 0 1 0 12"/></svg></button>`);
    button.onclick = () => {
      const wasReading = reading === button;
      if (reading) reading.setAttribute("aria-label", "Read reply aloud");
      speech.cancel();
      reading = null;
      if (wasReading) return;
      if (playing) playing.pause();
      const words = new SpeechSynthesisUtterance($(".md", node).innerText);
      words.lang = "en-GB";
      reading = button;
      button.setAttribute("aria-label", "Stop reading aloud");
      function done() {
        if (reading !== button) return;
        reading = null;
        button.setAttribute("aria-label", "Read reply aloud");
      }
      words.onend = words.onerror = done;
      speech.speak(words);
    };
    node.append(button);
  }

  if (speech) {
    $("#reply-audio-setting").hidden = false;
    setting.checked = localStorage.getItem("readReplies") === "1";
    app.classList.toggle("read-replies", setting.checked);
    setting.addEventListener("change", () => {
      localStorage.setItem("readReplies", setting.checked ? "1" : "0");
      app.classList.toggle("read-replies", setting.checked);
      if (!setting.checked) speech.cancel();
    });
  }
  mic.hidden = !canRecord;
  window.voiceUI = {busy, update, bubble, reply, cancel};
})();
