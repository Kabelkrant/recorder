"use strict";
const $ = id => document.getElementById(id);
const video = document.querySelector("video");
let state, events = [], tab = "library", timer, current, previous;

function node(tag, text, cls) {
  const el = document.createElement(tag);
  if (text !== undefined) el.textContent = text;
  if (cls) el.className = cls;
  return el;
}

function toast(text) {
  $("toast").textContent = text;
  $("toast").hidden = false;
  clearTimeout(timer);
  timer = setTimeout(() => $("toast").hidden = true, 5000);
}

async function post(path, body = {}) {
  try {
    const res = await fetch("/api/" + path, {method:"POST",
      headers:{"Content-Type":"application/json","X-Humax":"1"}, body:JSON.stringify(body)});
    if (res.status===401) { location.replace("/"); return false; }
    if (!res.ok) {
      toast([400,409].includes(res.status) ? await res.text() : `Opdracht mislukt (${res.status})`);
      return false;
    }
    if (path==="logout" || path==="access") location.replace("/");
    else await refresh();
    return true;
  } catch { toast("Verbinding met Humax verloren."); return false; }
}

function openTab(next) {
  tab = next;
  document.querySelectorAll("main section").forEach(s => s.hidden = s.id !== tab);
  document.querySelectorAll("nav button").forEach(b => b.classList.toggle("selected", b.dataset.tab === tab));
  if (tab === "logs") refresh();
}

function size(n) {
  const [unit, scale] = n>=1e9 ? ["GB",1e9] : n>=1e6 ? ["MB",1e6] : n>=1e3 ? ["kB",1e3] : ["B",1];
  return (n/scale).toLocaleString("nl-NL",{maximumFractionDigits:2})+" "+unit;
}

function conversionStatus(job) {
  $("conversion").hidden=!job;
  if (!job) return;
  const item=state.items.find(i=>i.id===job.id);
  $("converting").textContent=item ? `Proxy maken: ${item.title}` : "Proxy maken";
  const clock=seconds=>[Math.floor(seconds/3600),Math.floor(seconds/60)%60,seconds%60]
    .map(n=>String(n).padStart(2,"0")).join(":");
  const stats=[job.route, `${clock(job.elapsed)} verstreken`];
  if (job.speed) stats.push(job.speed.toLocaleString("nl-NL")+"×");
  if (job.percent!==null) {
    stats.push(`${job.percent}%`);
    $("videoProgress").value=job.percent;
  } else {
    if (job.seconds) stats.push(`${clock(job.seconds)} verwerkt`);
    $("videoProgress").removeAttribute("value");
  }
  $("videoStats").textContent=stats.join(" · ");
}

function show(item) {
  current = item;
  const ready = item.proxy === "klaar";
  $("name").textContent = item.title;
  video.hidden = $("mp4").hidden = !ready;
  if (ready) {
    video.src = `/media/${item.id}/play`;
    $("mp4").href = `/media/${item.id}/proxy`;
  }
  $("ts").href = `/media/${item.id}/original`;
  $("retry").hidden = item.proxy !== "fout";
  const method = {qsv:"Intel Quick Sync",vaapi:"Intel VAAPI",hybrid:"Quick Sync + CPU",cpu:"CPU"}[item.pipeline] || item.codec;
  $("detail").textContent = ready ? `360p · H.264 · ${method} · Origineel ${size(item.size)}` :
    `Proxy: ${item.proxy}. Je kunt het origineel downloaden en in VLC openen.`;
  $("player").showModal();
  if (ready) video.play().catch(() => {});
}

const recordingTime = new Intl.DateTimeFormat("nl-NL",{hour:"2-digit",minute:"2-digit"});
const recordingDate = new Intl.DateTimeFormat("nl-NL",{day:"2-digit",month:"2-digit",year:"numeric"});

function recordingRow(item) {
  const el = node("li", undefined, "recording");
  el.dataset.id = item.id;
  const open = node("button", undefined, "open-recording");
  open.setAttribute("aria-label", "Open " + item.title);
  open.onclick = () => show(item);

  const ready = item.proxy === "klaar";
  const thumb = node("span", undefined, "thumbnail");
  thumb.setAttribute("aria-hidden", "true");
  if (item.poster) {
    const image = node("img");
    image.alt = "";
    image.loading = "lazy";
    image.src = `/media/${item.id}/poster`;
    image.onerror = () => image.remove();
    if (ready) thumb.innerHTML = '<svg viewBox="0 0 24 24" class="play"><path d="M6 4l13 8-13 8z"/></svg>';
    thumb.prepend(image);
  } else {
    thumb.innerHTML = '<svg viewBox="0 0 24 24"><rect x="2" y="5" width="20" height="14" rx="2"/><path d="M6 5v14M18 5v14M2 10h4m12 0h4M2 14h4m12 0h4"/></svg>';
  }

  const info = node("span", undefined, "recording-info");
  const title = node("strong", item.title, "recording-title");
  title.title = item.title;
  const meta = node("span", undefined, "recording-meta");
  meta.id = "meta-"+item.id;
  open.setAttribute("aria-describedby", meta.id);
  const date = new Date(item.recorded);
  const when = node("time");
  when.append(node("span",recordingTime.format(date)),node("span",recordingDate.format(date)));
  when.dateTime = item.recorded;
  meta.append(when);
  if (ready) {
    const duration = item.duration<60 ? Math.max(1,Math.round(item.duration))+" sec" : Math.ceil(item.duration/60)+" min";
    meta.append(node("span", duration, "duration"));
  } else {
    const status = {bezig:"Proxy maken…",wachtrij:"In wachtrij",fout:"Conversie mislukt"};
    meta.append(node("span", status[item.proxy], item.proxy==="fout" ? "warning" : ""));
  }
  meta.append(node("span",size(item.size),"file-size"));
  if (item.missing) {
    const warning = node("span","Ontbreekt op Humax sinds ","warning");
    warning.append(node("time",recordingDate.format(new Date(item.missing*1000))));
    meta.append(warning);
  }
  if (!item.managed) {
    const local = node("span","Lokaal");
    local.append(node("span"," · blijft bewaard","retention-note"));
    local.title = "Deze lokale opname blijft bewaard";
    meta.append(local);
  }
  info.append(title, meta);
  open.append(thumb, info);
  if (ready) {
    const quality = node("span","360p","quality");
    quality.title = "Resolutie van de afspeelversie";
    open.append(quality);
  }

  const lock = node("button", undefined, "lock" + (item.locked ? " locked":""));
  lock.title = item.locked ? "Ontgrendelen" : "Vergrendelen";
  lock.setAttribute("aria-label", lock.title+": "+item.title);
  const shackle = item.locked ? "M7 10V7a5 5 0 0 1 10 0v3" : "M7 10V7a5 5 0 0 1 9.6-2";
  lock.innerHTML = `<svg viewBox="0 0 24 24"><rect x="4" y="10" width="16" height="12" rx="3"/><path d="M12 15v2${shackle}"/></svg>`;
  lock.onclick = () => {
    if (item.locked && item.missing && !confirm("Deze opname ontbreekt op de Humax. Na ontgrendelen kan hij bij de volgende controle verdwijnen. Doorgaan?")) return;
    post(`items/${item.id}/${item.locked?"unlock":"lock"}`);
  };
  el.append(open, lock);
  return el;
}

$("recordings").onkeydown = event => {
  if (!["ArrowUp","ArrowDown"].includes(event.key)) return;
  const row = event.target.closest(".recording");
  if (!row) return;
  const next = event.key==="ArrowUp" ? row.previousElementSibling : row.nextElementSibling;
  if (next) {
    event.preventDefault();
    next.querySelector(event.target.matches(".lock") ? ".lock" : ".open-recording").focus();
  }
};

function render() {
  if (!state) return;
  const filters = {all:()=>true, locked:i=>i.locked, missing:i=>i.missing, ready:i=>i.proxy==="klaar",
    error:i=>i.proxy==="fout", pending:i=>["bezig","wachtrij"].includes(i.proxy)};
  const sorts = {new:(a,b)=>b.recorded.localeCompare(a.recorded),old:(a,b)=>a.recorded.localeCompare(b.recorded),
    title:(a,b)=>a.title.localeCompare(b.title,"nl"),size:(a,b)=>b.size-a.size};
  const items = state.items.filter(filters[$("filter").value])
    .filter(i=>i.title.toLowerCase().includes($("search").value.toLowerCase().trim())).sort(sorts[$("sort").value]);
  $("count").textContent = items.length;
  const active = document.activeElement;
  const focused = active.closest(".recording");
  const rows = items.map(recordingRow);
  $("recordings").replaceChildren(...rows);
  if (focused) {
    const row = rows.find(r=>r.dataset.id===focused.dataset.id);
    row?.querySelector(active.matches(".lock") ? ".lock" : ".open-recording").focus({preventScroll:true});
  }
  $("empty").hidden = !!items.length;
  $("emptyTitle").textContent = state.items.length ? "Geen resultaten" : "Nog geen opnames";
  $("emptyNote").textContent = state.items.length ? "Pas je zoekopdracht of filter aan." :
    state.configured ? "Zet de Humax aan en kies ‘Nu synchroniseren’." : "Stel het Humax-adres en de FTP-pincode in om je eerste opnames op te halen.";
  $("setup").hidden = !!state.items.length || state.configured;
}

function slot(start="", end="") {
  const line = node("div",undefined,"slot");
  for (const [label,value] of [["Van",start],["Tot",end]]) {
    const input = node("input");
    input.type="time";
    input.required=true;
    input.value=value;
    input.setAttribute("aria-label",label);
    if (label==="Tot") line.append("tot");
    line.append(input);
  }
  const remove = node("button","×");
  remove.type="button";
  remove.setAttribute("aria-label","Tijdvak verwijderen");
  remove.onclick=()=>line.remove();
  line.append(remove);
  $("windows").append(line);
}

function logs() {
  const rows = events.filter(e=>(!$("category").value || e.kind===$("category").value)
    && e.message.toLowerCase().includes($("logsearch").value.toLowerCase())).map(e=>{
    const line = node("div");
    line.append(node("time",e.at), node("b",e.kind), node("span",e.message));
    return line;
  });
  $("events").replaceChildren(...(rows.length ? rows : [node("div","Geen meldingen")]));
}

const generalFields=["host","ftpPort","activeIp","timezone","minutes","days","layout"];
function showSources() {
  const targets={windows:"schedule"};
  document.querySelectorAll("[data-source]").forEach(label=>{
    const key=label.dataset.source;
    const locked=!!state.locked[key];
    $(targets[key] || key).disabled=locked;
    label.textContent=locked ? `Docker · ${state.sources[key]}` : state.sources[key];
    label.classList.toggle("managed",locked);
  });
  $("managed").hidden=!Object.keys(state.locked).length;
  $("videoOptions").querySelector("button").disabled=!!state.locked.encoder;
  $("listener").querySelector("button").disabled=!!(state.locked.bind && state.locked.port);
  $("options").querySelector(".accent").disabled=[...generalFields,"pin","cleanup","windows"].every(k=>state.locked[k]);
  $("restart").hidden=!state.restart;
  $("restart").textContent="Herstart de container om het nieuwe luisteradres of de interne poort toe te passen. Controleer ook de poortkoppelingen in Compose.";
}

async function saveChanges(values) {
  const edits=Object.fromEntries(Object.entries(values).filter(([key,value])=>
    !state.locked[key] && JSON.stringify(value)!==JSON.stringify(state.options[key])));
  if (!Object.keys(edits).length) { toast("Geen wijzigingen"); return false; }
  return post("options",edits);
}

async function refresh() {
  try {
    const first = !state;
    const res = await fetch("/api");
    if (res.status===401) { location.replace("/"); return; }
    if (!res.ok) throw new Error();
    state = await res.json();
    const opts = state.options;
    if (first) {
      opts.windows.forEach(w=>slot(...w));
      $("cleanup").checked=opts.cleanup;
      $("encoder").value=opts.encoder;
      for (const id of [...generalFields,"bind","port"]) $(id).value=opts[id];
    }
    showSources();
    conversionStatus(state.conversion);
    $("limit").textContent=opts.minutes;
    $("pin").placeholder=state.pin_set ? "Ingesteld" : "Vier cijfers";
    $("scan").disabled=$("sync").disabled=$("diagnose").disabled=$("videoTest").disabled=!!state.activity;
    $("sync").hidden=state.can_stop || state.stopping;
    $("stop").hidden=!$("sync").hidden;
    $("stop").disabled=state.stopping;
    $("stop").querySelector("span").textContent=state.stopping ? "Stoppen…" : "Synchronisatie stoppen";
    $("device").textContent=state.qsv ? "Renderapparaat toegankelijk. Controleer de werking met de videotest." :
      "Geen toegang tot /dev/dri/renderD128. Bij verplichte hardware kan Recorder geen nieuwe proxy maken.";
    $("videoResult").textContent=state.activity==="Videotest" ? "Test loopt…" : state.video_test ?
      [state.video_test.tijd,...Object.entries(state.video_test).filter(([k])=>k!=="tijd")
        .map(([k,v])=>`${k}: ${v}`)].join("\n") : "";
    $("activity").textContent=state.activity ? state.activity+"…" : !state.configured ? "FTP nog instellen" :
      opts.windows.length ? "Dagelijks · "+opts.windows.map(w=>w.join("–")).join(", ") : "Planning uit";
    $("disk").textContent=size(state.free)+" vrij";
    $("disk").title="Gemeten bij de laatste download, bibliotheekscan of videoconversie";
    $("report").textContent=state.report ? JSON.stringify(state.report,null,2) : "";
    $("copy").hidden=!state.report;
    const fingerprint=JSON.stringify([state.items,state.configured]);
    if (previous!==fingerprint) { render(); previous=fingerprint; }
    if (tab==="logs") { events=await (await fetch("/api/events")).json(); logs(); }
  } catch { $("activity").textContent="Geen verbinding met de container"; }
}

document.querySelectorAll("nav button").forEach(b=>b.onclick=()=>openTab(b.dataset.tab));
for (const id of ["filter","sort","search"]) $(id).oninput=render;
$("category").oninput=$("logsearch").oninput=logs;
$("setup").onclick=()=>openTab("settings");
$("add").onclick=()=>slot();
$("sync").onclick=()=>post("start/sync");
$("stop").onclick=async()=>{
  if (!confirm("Synchronisatie stoppen? De lopende download gaat verloren en begint de volgende keer opnieuw. Voltooide opnames blijven bewaard en videoconversies gaan door.")) return;
  $("stop").disabled=true;
  if (!await post("stop")) await refresh();
};
$("scan").onclick=async()=>{
  $("scan").disabled=true;
  if (await post("start/scan")) toast("Lokale bibliotheekscan gestart");
  $("scan").disabled=!!state?.activity;
};
$("diagnose").onclick=()=>post("start/diagnose");
$("logout").onclick=()=>post("logout");
$("videoTest").onclick=()=>post("start/video");
const sections=["general","video","server"];
for (const section of sections) {
  $(section+"Tab").onclick=()=>{
    for (const id of sections) {
      $(id+"Settings").hidden=id!==section;
      $(id+"Tab").setAttribute("aria-pressed",String(id===section));
    }
  };
}
$("videoOptions").onsubmit=async e=>{
  e.preventDefault();
  if (await post("video",{encoder:$("encoder").value})) toast("Opgeslagen voor de volgende conversie");
};
$("close").onclick=()=>$("player").close();
$("player").onclose=()=>{ video.removeAttribute("src"); video.load(); };
$("retry").onclick=async()=>{ if (await post(`items/${current.id}/retry`)) $("player").close(); };
$("copy").onclick=async()=>{
  try { await navigator.clipboard.writeText($("report").textContent); toast("Rapport gekopieerd"); }
  catch { toast("Selecteer het rapport en kopieer het handmatig."); }
};
$("options").onsubmit=async e=>{
  e.preventDefault();
  const cleanup=$("cleanup").checked;
  const days=Number($("days").value);
  if (cleanup && (!state.options.cleanup || days<state.options.days)
    && !confirm(`Opnames die minstens ${days} dag(en) ontbreken kunnen bij de volgende controle definitief worden gewist. Doorgaan?`)) return;
  const windows=Array.from(document.querySelectorAll(".slot"),line=>Array.from(line.querySelectorAll("input"),i=>i.value));
  const edits={windows,cleanup,days,host:$("host").value.trim(),activeIp:$("activeIp").value.trim(),ftpPort:Number($("ftpPort").value),
    minutes:Number($("minutes").value),timezone:$("timezone").value.trim(),layout:$("layout").value};
  if ($("pin").value) edits.pin=$("pin").value;
  if (await saveChanges(edits)) {
    $("pin").value="";
    toast("Instellingen opgeslagen");
  }
};
$("listener").onsubmit=async e=>{
  e.preventDefault();
  if (await saveChanges({bind:$("bind").value.trim(),port:Number($("port").value)}))
    toast("Webserver opgeslagen. Herstart de container om dit toe te passen.");
};
$("accessForm").onsubmit=async e=>{
  e.preventDefault();
  const access=$("newCode").value;
  if (access!==$("repeatCode").value) return toast("De nieuwe codes komen niet overeen.");
  await post("access",{current:$("currentCode").value,access});
};
refresh();
setInterval(refresh,5000);
