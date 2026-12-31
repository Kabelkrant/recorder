"use strict";

// Eén sessie per geopend venster. Een nieuwe encoderpoging krijgt een eigen URL.
let playback, hlsLibrary;

function loadHls() {
  if (!hlsLibrary) hlsLibrary = new Promise((resolve,reject)=>{
    const script = document.createElement("script");
    script.src = "/static/vendor/hls-1.7.5/hls.light.min.js";
    script.onload = ()=>resolve(window.Hls);
    script.onerror = ()=>{ hlsLibrary=null; reject(new Error("HLS laden mislukt")); };
    document.head.append(script);
  });
  return hlsLibrary;
}

function unloadSource() {
  video.onloadedmetadata = video.onwaiting = video.onplaying = video.ontimeupdate = null;
  video.onended = video.onerror = video.onclick = video.onvolumechange = null;
  video.onplay = video.onpause = video.ondurationchange = null;
  $("togglePlay").onclick = $("mute").onclick = $("expand").onclick = null;
  $("seek").oninput = $("seek").onkeydown = $("volume").oninput = null;
  $("screen").onfullscreenchange = null;
  playback?.hls?.destroy();
  if (playback) playback.hls = null;
  video.pause();
  video.removeAttribute("src");
  video.removeAttribute("poster");
  video.load();
  video.controls = true;
  $("screen").hidden = $("transport").hidden = true;
}

function closePlayer() {
  unloadSource();
  playback = current = null;
}

function show(item) {
  if (playback) closePlayer();
  current = item;
  playback = {position:0, playing:true};
  $("name").textContent = item.title;
  $("player").showModal();
  updatePlayer();
}

function updatePlayer() {
  if (!playback || !$("player").open) return;
  const incoming = incomingVideo();
  const item = incoming?.id===current.id ? incoming : state.items.find(i=>i.id===current.id);
  if (!item) {
    $("player").close();
    return;
  }
  if (current.title!==item.title) $("name").textContent = item.title;
  current = item;
  $("ts").hidden = !!item.incoming;
  if (item.incoming) $("ts").removeAttribute("href");
  else $("ts").href = `/media/${item.id}/original`;
  const ready = item.proxy==="klaar";
  const job = item.proxy==="bezig" && state.conversion?.id===item.id ? state.conversion : null;
  // De conversie kan precies tussen de catalogus- en voortgangsmetingen eindigen.
  if (item.proxy==="bezig" && !job && playback.source) return;
  $("retry").hidden = item.proxy!=="fout";
  $("mp4").hidden = !ready;
  $("mp4").title = item.hls ? "De gewone MP4 wordt bij het downloaden gemaakt. Dit kan even duren." : "";
  if (ready) $("mp4").href = `/media/${item.id}/proxy`;
  else $("mp4").removeAttribute("href");
  const source = ready ? item.hls || "mp4" : job?.preview;
  if (source!==playback.source) {
    // Alleen een nieuwe encoderpoging krijgt een andere HLS-bron.
    const position = video.readyState ? video.currentTime : playback.position;
    const playing = playback.playing;
    unloadSource();
    playback = {source,position,playing,available:0};
    if (source==="mp4") playFile(playback);
  }
  playback.complete = ready;
  if (ready && playback.failed && !playback.direct) playFile(playback);
  const streaming = source && !playback.direct && !playback.failed;
  const catchingUp = streaming && !ready && !playback.started && playback.position>=job.available;
  if (playback.error) $("detail").textContent = playback.error;
  else if (ready) {
    const resolution = video.videoHeight ? `${video.videoHeight}p · ` : "";
    $("detail").textContent = `${resolution}H.264 · ${conversionMethod(item)} · Origineel ${size(item.size)}`;
  } else if (job) {
    const phase = item.incoming && state.download?.phase;
    const label = catchingUp ? "Wachten op de vorige positie…" : phase==="checking" ? "Eindcontrole" :
      phase==="recording" ? "Wordt opgenomen" : source ? "Proxy maken" : "Wachten op de eerste fragmenten…";
    const parts = [label,job.route];
    if (job.percent!=null) parts.push(`${job.percent}%${job.byBytes ? " ingelezen" : ""}`);
    if (job.speed) parts.push(job.speed.toLocaleString("nl-NL")+"×");
    $("detail").textContent = parts.join(" · ");
  } else {
    $("detail").textContent = `Proxy: ${item.proxy}. Je kunt het origineel downloaden en in VLC openen.`;
  }
  if (streaming) {
    playback.total = job?.duration || item.duration;
    playback.available = ready ? item.duration : job.available;
    if (!playback.started && !catchingUp) {
      playback.started = true;
      startHls(playback);
    }
    drawTransport();
  }
}

function playFile(session) {
  session.direct = true;
  session.error = null;
  $("screen").hidden = false;
  video.onloadedmetadata = ()=>{
    if (session.position) video.currentTime = Math.min(session.position,video.duration);
    updatePlayer();
  };
  video.onerror = ()=>{
    session.error = "De browser kan de proxy niet afspelen. Je kunt de MP4 downloaden.";
    updatePlayer();
  };
  video.src = `/media/${current.id}/play`;
  if (session.playing) video.play().catch(()=>{});
}

async function startHls(session) {
  const url = `/media/${current.id}/preview/${session.source}/index.m3u8`;
  const active = ()=>playback===session && $("player").open && !session.failed;
  const failed = ()=>{
    if (!active()) return;
    session.position = video.currentTime || session.position;
    session.failed = true;
    session.error = "HLS afspelen lukt niet. De speler probeert het bestand zodra de conversie klaar is.";
    unloadSource();
    updatePlayer();
    refresh();
  };
  try {
    const native = video.canPlayType("application/vnd.apple.mpegurl");
    const Hls = native && !window.MediaSource ? null : await loadHls();
    if (!active()) return;
    video.controls = false;
    if (current.poster) video.poster = `/media/${current.id}/poster`;
    $("screen").hidden = $("transport").hidden = false;
    video.onwaiting = ()=>{ session.waiting=true; drawTransport(); };
    video.onplaying = ()=>{ session.waiting=false; drawTransport(); };
    video.ontimeupdate = video.onvolumechange = drawTransport;
    video.onplay = ()=>{ session.playing=true; drawTransport(); };
    video.onpause = ()=>{
      if (!video.ended && !video.error) session.playing=false;
      drawTransport();
    };
    video.onended = ()=>{ session.waiting=!session.complete; drawTransport(); };
    video.onerror = failed;
    $("togglePlay").onclick = video.onclick = ()=>{
      if (video.paused) video.play().catch(()=>{});
      else video.pause();
    };
    $("mute").onclick = ()=>{
      const silent = video.muted || !video.volume;
      if (!video.volume) video.volume=1;
      video.muted = !silent;
    };
    $("volume").oninput = e=>{ video.volume=Number(e.target.value); video.muted=false; };
    const screen = $("screen");
    $("expand").hidden = !screen.requestFullscreen && !video.webkitEnterFullscreen;
    $("expand").onclick = ()=>{
      if (document.fullscreenElement) document.exitFullscreen();
      else if (screen.requestFullscreen) screen.requestFullscreen().catch(()=>{});
      else video.webkitEnterFullscreen();
    };
    screen.onfullscreenchange = ()=>{
      $("expand").setAttribute("aria-label",document.fullscreenElement ? "Volledig scherm verlaten" : "Volledig scherm");
    };
    $("seek").oninput = e=>seekPreview(Number(e.target.value));
    $("seek").onkeydown = e=>{
      if (["ArrowLeft","ArrowRight"].includes(e.key)) {
        e.preventDefault();
        seekPreview(video.currentTime+(e.key==="ArrowLeft" ? -5 : 5));
      }
    };
    const extend = end=>{
      if (!active() || !Number.isFinite(end)) return;
      session.loaded = end;
      if (session.waiting && session.playing && video.ended && end>video.currentTime+0.25) {
        video.currentTime = Math.max(0,video.currentTime-0.1);
        video.play().catch(()=>{});
      }
      drawTransport();
    };
    if (Hls?.isSupported()) {
      const hls = session.hls = new Hls({enableWorker:false, lowLatencyMode:false,
        startPosition:session.position, backBufferLength:30, maxBufferLength:20, maxMaxBufferLength:40});
      hls.on(Hls.Events.ERROR,(_,data)=>{ if (data.fatal) failed(); });
      hls.on(Hls.Events.LEVEL_UPDATED,(_,data)=>{
        session.finalLength = data.details.live ? null : data.details.totalduration;
        extend(data.details.totalduration);
      });
      hls.loadSource(url);
      hls.attachMedia(video);
    } else if (native) {
      // Een groeiende HLS-stream kan in Safari een oneindige duur melden.
      video.ondurationchange = ()=>extend(video.seekable.length ?
        video.seekable.end(video.seekable.length-1) : video.duration);
      video.src = url;
    } else return failed();
    video.onloadedmetadata = ()=>{
      video.currentTime=session.position;
      updatePlayer();
    };
    drawTransport();
    if (session.playing) video.play().catch(()=>{ if (active()) drawTransport(); });
  } catch { failed(); }
}

function availableTime() {
  const {available,loaded,finalLength} = playback;
  if (finalLength) return finalLength;
  if (!playback.hls && video.seekable.length) {
    return Math.min(available,video.seekable.end(video.seekable.length-1));
  }
  return Math.min(available,loaded || available);
}

function seekPreview(seconds) {
  const limit = availableTime();
  video.currentTime = Math.max(0,Math.min(seconds,limit-0.25));
  drawTransport();
}

function drawTransport() {
  if (!playback || $("transport").hidden) return;
  const {total,waiting} = playback;
  const available = availableTime();
  const end = playback.finalLength || Math.max(available,total || 0,1);
  const time = Math.min(available,video.currentTime);
  const seek = $("seek");
  seek.max = end;
  seek.value = time;
  seek.disabled = !video.readyState;
  seek.style.setProperty("--played",`${100*time/end}%`);
  seek.style.setProperty("--available",`${100*available/end}%`);
  $("position").textContent = clock(Math.floor(time));
  $("length").textContent = total ? clock(Math.round(end)) : "–:–";
  const limit = `Beschikbaar tot ${clock(Math.floor(available))}`;
  seek.setAttribute("aria-valuetext",`${$("position").textContent} · ${limit}`);
  const wait = current.incoming && state.download?.phase==="checking" ? "Wachten op eindcontrole…" :
    current.incoming ? "Wachten op download of conversie…" : "Wachten op conversie…";
  $("available").textContent = playback.complete ? "" :
    waiting && playback.playing && time>=available-0.5 ? wait : limit;
  const button = $("togglePlay");
  button.title = video.paused ? "Afspelen" : "Pauzeren";
  button.setAttribute("aria-label",button.title);
  button.querySelector("path").setAttribute("d",video.paused ? "M6 4l13 8-13 8z" : "M6 5h4v14H6zM14 5h4v14h-4z");
  const silent = video.muted || !video.volume;
  $("mute").title = silent ? "Geluid aan" : "Geluid uit";
  $("mute").setAttribute("aria-label",$("mute").title);
  $("soundWaves").setAttribute("d",silent ? "M16 9l6 6m0-6l-6 6" : "M16 8q4 4 0 8M19 5q7 7 0 14");
  $("volume").value = video.muted ? 0 : video.volume;
}
