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

async function post(path, body = {}, onResult) {
  try {
    const res = await fetch("/api/" + path, {method:"POST",
      headers:{"Content-Type":"application/json","X-Humax":"1"}, body:JSON.stringify(body)});
    if (res.status===401) { location.replace("/"); return false; }
    if (!res.ok) {
      toast([400,409].includes(res.status) ? await res.text() : `Opdracht mislukt (${res.status})`);
      return false;
    }
    if (onResult) onResult(await res.json());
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

function clock(seconds) {
  const t=Math.ceil(seconds), parts=[Math.floor(t/60)%60,t%60];
  if (t>=3600) parts.unshift(Math.floor(t/3600));
  return parts.map((n,i)=>String(n).padStart(i ? 2 : 1,"0")).join(":");
}

function meter(item, kind, label) {
  const line=node("div",undefined,"meter "+kind);
  const bar=node("progress");
  bar.max=100;
  bar.setAttribute("aria-label",`${label}: ${item.title}`);
  line.append(node("strong",label),bar,node("span","", "percent"),node("span","", "stats"));
  return line;
}

function updateMeter(kind, job) {
  const line=document.querySelector(".meter."+kind);
  if (!line) return;
  const bar=line.querySelector("progress");
  if (!job || line.parentElement.dataset.id!==job.id) {
    bar.removeAttribute("value");
    line.querySelector(".percent").textContent="";
    line.querySelector(".stats").textContent="";
    return;
  }
  const stats=[];
  let percent, remaining;
  if (kind==="download" && job.phase) {
    percent=null;
    stats.push(job.phase==="checking" ? "Eindcontrole" : "Wordt opgenomen",`${size(job.received)} ontvangen`);
    if (job.phase==="recording" && job.speed) stats.push(size(job.speed)+"/s");
  } else if (kind==="download") {
    percent=Math.floor(100*job.received/job.total);
    stats.push(`${size(job.received)} / ${size(job.total)}`);
    if (job.speed) {
      stats.push(size(job.speed)+"/s");
      remaining=(job.total-job.received)/job.speed;
    }
    if (job.received===job.total) stats.push("Controleren…");
  } else {
    percent=job.percent;
    stats.push(job.route,`${clock(job.elapsed)} verstreken`);
    if (job.byBytes) stats.push("op basis van ingelezen bytes");
    if (job.speed) stats.push(job.speed.toLocaleString("nl-NL")+"×");
    if (job.duration && job.speed) remaining=(job.duration-job.seconds)/job.speed;
    if (!job.duration && job.seconds) stats.push(`${clock(job.seconds)} verwerkt`);
  }
  if (remaining>0 && Number.isFinite(remaining)) stats.push(`±\u00a0${clock(remaining)}\u00a0resterend`);
  if (percent===null) bar.removeAttribute("value");
  else bar.value=percent;
  line.querySelector(".percent").textContent=percent===null ? "" : `${percent}%`;
  line.querySelector(".stats").textContent=stats.join(" · ");
}

function updateMeters() {
  updateMeter("download",state.download);
  updateMeter("conversion",state.conversion);
  updatePlayer();
  const active = document.querySelector(".recording.converting");
  if (active) {
    const available = active.dataset.id===state.conversion?.id && !!state.conversion.preview;
    active.classList.toggle("playable", available);
    const icon = active.querySelector(".play");
    if (available && !icon) addPlay(active.querySelector(".thumbnail"));
    if (!available) icon?.remove();
  }
}

function incomingVideo() {
  const {download,conversion} = state;
  if (!download || !conversion?.incoming || conversion.id!==download.id) return null;
  const {id,recorded,size} = download;
  const title = state.items.find(i=>i.id===id)?.title || download.title;
  return {id,title,recorded,size,proxy:"bezig",incoming:true,managed:true,poster:conversion.poster};
}

function summary() {
  const queued=state.items.filter(i=>i.proxy==="wachtrij").length;
  const jobs=[];
  if (state.download) jobs.push("1 download");
  if (state.conversion || state.items.some(i=>i.proxy==="bezig")) jobs.push("1 conversie");
  if (queued) jobs.push(`${queued} in wachtrij`);
  $("jobs").hidden=!jobs.length;
  $("jobs").textContent=jobs.join(" · ");
}

function conversionMethod(item) {
  return {qsv:"Intel Quick Sync",vaapi:"Intel VAAPI",hybrid:"Quick Sync + CPU",cpu:"CPU"}[item.pipeline] || item.codec;
}

function addPlay(thumb) {
  thumb.insertAdjacentHTML("beforeend",'<svg viewBox="0 0 24 24" class="play"><path d="M6 4l13 8-13 8z"/></svg>');
}

const recordingTime = new Intl.DateTimeFormat("nl-NL",{hour:"2-digit",minute:"2-digit"});
const recordingDate = new Intl.DateTimeFormat("nl-NL",{day:"2-digit",month:"2-digit",year:"numeric"});

function listStart(item) {
  return item.scheduledLocal || item.recorded;
}

function recordingRow(item) {
  const el = node("li", undefined, "recording");
  el.dataset.id = item.id;
  const pending = item.proxy==="download" || item.proxy==="remote";
  const open = node(pending ? "div" : "button", undefined, "open-recording");
  if (pending) {
    open.tabIndex=0;
    el.classList.add("incoming");
  } else {
    open.setAttribute("aria-label", "Open " + item.title);
    open.onclick = () => show(item);
  }

  const ready = item.proxy === "klaar";
  if (item.proxy==="bezig") el.classList.add("converting");
  const thumb = node("span", undefined, "thumbnail");
  thumb.setAttribute("aria-hidden", "true");
  if (item.poster) {
    const image = node("img");
    image.alt = "";
    image.loading = "lazy";
    image.src = `/media/${item.id}/poster`;
    image.onerror = () => image.remove();
    if (ready) addPlay(thumb);
    thumb.prepend(image);
  } else if (item.remote) {
    thumb.innerHTML = '<svg viewBox="0 0 24 24"><circle cx="12" cy="12" r="8"/><circle cx="12" cy="12" r="4" fill="currentColor"/></svg>';
    thumb.classList.toggle("growing",item.remote==="growing");
  } else if (pending) {
    thumb.innerHTML = '<svg viewBox="0 0 24 24"><path d="M12 3v12m-5-5 5 5 5-5M4 16v4h16v-4"/></svg>';
  } else {
    thumb.innerHTML = '<svg viewBox="0 0 24 24"><rect x="2" y="5" width="20" height="14" rx="2"/><path d="M6 5v14M18 5v14M2 10h4m12 0h4M2 14h4m12 0h4"/></svg>';
  }

  const info = node("span", undefined, "recording-info");
  const title = node("strong", item.title, "recording-title");
  title.title = item.title;
  const meta = node("span", undefined, "recording-meta");
  meta.id = "meta-"+item.id;
  open.setAttribute("aria-describedby", meta.id);
  const start = listStart(item);
  const when = node("time");
  // Beide tijden zijn al lokaal voor de recorder, ook in een andere browsertijdzone.
  const date = `${start.slice(8,10)}/${start.slice(5,7)}`;
  when.append(node("span",start.slice(11,16)),node("span",date));
  when.dateTime = start;
  when.title = `${item.scheduledLocal ? "Geplande start" : "Opnametijd"}: ${date}/${start.slice(0,4)} ${start.slice(11,16)}`;
  meta.append(when);
  if (item.duration) {
    const duration = item.duration<60 ? Math.max(1,Math.round(item.duration))+"sec." : Math.ceil(item.duration/60)+"min.";
    meta.append(node("span", duration, "duration"));
  } else if (item.channel) {
    // Houd de zenderkolom ook bij een onbekende speelduur op zijn plaats.
    meta.append(node("span", undefined, "duration"));
  }
  if (item.channel) meta.append(node("span",item.channel,"channel"));
  if (!ready && !pending && item.proxy!=="bezig") {
    const status = {wachtrij:"In wachtrij",fout:"Conversie mislukt"};
    meta.append(node("span", status[item.proxy], item.proxy==="fout" ? "warning" : ""));
  }
  if (item.remote) {
    const labels={measuring:"Stabiliteit controleren",growing:"Wordt opgenomen",
      deferred:"Wacht op stabiele opname",queued:"Wacht op download"};
    meta.append(node("span",labels[item.remote],item.remote));
  }
  if (item.missing) {
    const warning = node("span","Ontbreekt op Humax sinds ","warning");
    warning.append(node("time",recordingDate.format(new Date(item.missing*1000))));
    meta.append(warning);
  } else if (item.emptyList) {
    const warning = node("span","Niet gevonden op Humax","warning");
    warning.title = "De Humax geeft een lege lijst terug. De bewaartermijn start hierdoor niet.";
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
  const actions = node("div", undefined, "recording-actions");
  actions.append(infoButton(item));
  if (!pending && !item.incoming) actions.append(lockButton(item));
  el.append(open,actions);
  if (item.id===state.download?.id) el.append(meter(item,"download","Downloaden"));
  if (item.proxy==="bezig") el.append(meter(item,"conversion","Proxy maken"));
  return el;
}

function lockButton(item) {
  const lock = node("button", undefined, "lock" + (item.locked ? " locked":""));
  lock.title = item.locked ? "Ontgrendelen" : "Vergrendelen";
  lock.setAttribute("aria-label", lock.title+": "+item.title);
  const shackle = item.locked ? "M7 10V7a5 5 0 0 1 10 0v3" : "M7 10V7a5 5 0 0 1 9.6-2";
  lock.innerHTML = `<svg viewBox="0 0 24 24"><rect x="4" y="10" width="16" height="12" rx="3"/><path d="M12 15v2${shackle}"/></svg>`;
  lock.onclick = () => {
    if (item.locked && item.missing && !confirm("Deze opname ontbreekt op de Humax. Na ontgrendelen kan hij bij de volgende controle verdwijnen. Doorgaan?")) return;
    post(`items/${item.id}/${item.locked?"unlock":"lock"}`);
  };
  return lock;
}

$("recordings").onkeydown = event => {
  if (!["ArrowUp","ArrowDown"].includes(event.key)) return;
  const row = event.target.closest(".recording");
  if (!row) return;
  const next = event.key==="ArrowUp" ? row.previousElementSibling : row.nextElementSibling;
  if (next) {
    event.preventDefault();
    rowAction(next,event.target).focus();
  }
};

function rowAction(row, active) {
  if (active.matches(".info")) return row.querySelector(".info");
  if (active.matches(".lock") && row.querySelector(".lock")) return row.querySelector(".lock");
  return row.querySelector(".open-recording");
}

function render() {
  if (!state) return;
  const filters = {all:()=>true, locked:i=>i.locked, missing:i=>i.missing || i.emptyList,
    ready:i=>i.proxy==="klaar" || (i.id===state.conversion?.id && state.conversion.preview),
    active:i=>i.proxy==="bezig" || i.remote || i.id===state.download?.id,
    error:i=>i.proxy==="fout", pending:i=>["bezig","wachtrij"].includes(i.proxy)};
  const sorts = {new:(a,b)=>listStart(b).localeCompare(listStart(a)),old:(a,b)=>listStart(a).localeCompare(listStart(b)),
    title:(a,b)=>a.title.localeCompare(b.title,"nl"),size:(a,b)=>b.size-a.size};
  const job=state.download;
  const emptyList = state.tuner.empty === "repeated";
  const byId=new Map(state.items.map(i=>[i.id,emptyList && i.managed && !i.missing ? {...i,emptyList:true} : i]));
  for (const remote of state.tuner.pending) {
    if (remote.id===job?.id) continue;
    const local=byId.get(remote.id);
    byId.set(remote.id,local ? {...local,remote:remote.remote} :
      {...remote,proxy:"remote",managed:true});
  }
  if (job && !byId.has(job.id)) byId.set(job.id,{...job,proxy:"download",managed:true});
  const incoming=incomingVideo();
  if (incoming) byId.set(incoming.id,incoming);
  else if (state.conversion?.poster) {
    const item=byId.get(state.conversion.id);
    if (item) byId.set(item.id,{...item,poster:true});
  }
  const library=Array.from(byId.values());
  const items = library.filter(filters[$("filter").value])
    .filter(i=>i.title.toLowerCase().includes($("search").value.toLowerCase().trim())).sort(sorts[$("sort").value]);
  $("count").textContent = items.length;
  const active = document.activeElement;
  const focused = active.closest(".recording");
  const focusIndex = focused ? Array.prototype.indexOf.call($("recordings").children,focused) : -1;
  // Behoud bestaande miniaturen wanneer een andere opname van status wisselt.
  const existing = new Map(Array.from($("recordings").children,row=>[row.dataset.id,row]));
  const rows = items.map(item=>{
    const key=JSON.stringify([item,item.id===job?.id]);
    const row=existing.get(item.id);
    if (row?.recordingKey===key) return row;
    const fresh=recordingRow(item);
    fresh.recordingKey=key;
    return fresh;
  });
  $("recordings").replaceChildren(...rows);
  updateMeters();
  if (focused) {
    const row = rows.find(r=>r.dataset.id===focused.dataset.id);
    const target=row || rows[Math.min(focusIndex,rows.length-1)];
    (target ? rowAction(target,active) : $("filter")).focus({preventScroll:true});
  }
  $("empty").hidden = !!items.length;
  $("emptyTitle").textContent = library.length ? "Geen resultaten" : "Nog geen opnames";
  $("emptyNote").textContent = library.length ? "Pas je zoekopdracht of filter aan." :
    state.configured ? "Zet de Humax aan om opnames op te halen." : "Stel het Humax-adres en de FTP-pincode in om je eerste opnames op te halen.";
  $("setup").hidden = !!library.length || state.configured;
}

const syncActions={
  pause:["Synchronisatie onderbreken","M6 5h4v14H6zM14 5h4v14h-4z"],
  resume:["Synchronisatie hervatten","M7 4l12 8-12 8z"],
  "start/sync":["Nu synchroniseren","M20 5v6h-6M4 19v-6h6M5 8a8 8 0 0 1 15 3M4 13a8 8 0 0 0 15 3"],
  stop:["Synchronisatie stoppen","M5 5h14v14H5z"]
};

function syncButton() {
  const button=$("sync");
  const action=state.options.automatic
    ? (state.tuner.paused ? "resume" : "pause")
    : (state.can_stop || state.stopping ? "stop" : "start/sync");
  const [label,icon]=syncActions[action];
  button.dataset.action=action;
  button.querySelector("span").textContent=label;
  button.querySelector("path").setAttribute("d",icon);
  button.disabled=state.stopping || (action==="start/sync" && !!state.activity);
  button.hidden=false;
}

function tunerStatus() {
  const t=state.tuner;
  const parts=[];
  if (state.activity) parts.push(state.activity+"…");
  if (!state.configured) parts.push("FTP nog instellen");
  else if (t.paused) parts.push("Synchronisatie gepauzeerd");
  else {
    parts.push(t.message || (t.online ? "Humax online" : t.online===false ? "Humax offline" : "Nog niet gecontroleerd"));
    if (t.empty==="checking") parts.push("Opnamelijst leeg, wacht op bevestiging");
    if (t.empty==="repeated") parts.push("Opnamelijst leeg, geen automatische verwijdering");
    if (t.last) parts.push("Laatste controle "+recordingTime.format(new Date(t.last*1000)));
    if (t.next===null) parts.push("Handmatig");
    else {
      const left=Math.max(0,t.next-Math.floor((performance.now()-state.receivedAt)/1000));
      if (left) parts.push((t.online===false ? "Nieuwe poging" : "Volgende controle")+" over "+clock(left));
      else if (state.download) parts.push("Controle na download");
      else if (!state.activity) parts.push("Controle gepland");
    }
  }
  $("activity").classList.toggle("online",!!t.online && !t.paused && !t.message);
  $("activity").textContent=parts.join(" · ");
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

const generalFields=["host","ftpPort","timezone","interval","connectTimeout","stableChecks","days","layout"];
const videoFields=["encoder","intel","audio","speed"];
function showSources() {
  document.querySelectorAll("[data-source]").forEach(label=>{
    const key=label.dataset.source;
    const locked=!!state.locked[key];
    $(key).disabled=locked;
    label.textContent=locked ? `Docker · ${state.sources[key]}` : state.sources[key];
    label.classList.toggle("managed",locked);
  });
  $("managed").hidden=!Object.keys(state.locked).length;
  $("videoOptions").querySelector("button").disabled=videoFields.every(k=>state.locked[k]);
  $("listener").querySelector("button").disabled=!!(state.locked.bind && state.locked.port);
  $("options").querySelector(".accent").disabled=[...generalFields,"pin","cleanup","automatic","growing"].every(k=>state.locked[k]);
  $("restart").hidden=!state.restart;
  $("restart").textContent="Herstart de container om het nieuwe luisteradres of de HTTP-poort toe te passen.";
}

async function saveChanges(values) {
  const edits=Object.fromEntries(Object.entries(values).filter(([key,value])=>
    !state.locked[key] && JSON.stringify(value)!==JSON.stringify(state.options[key])));
  if (!Object.keys(edits).length) { toast("Geen wijzigingen"); return false; }
  return post("options",edits);
}

let reviewCode, lastBenchmark;
function performanceResult() {
  const report=state.benchmark;
  const running=state.activity==="Prestatietest";
  $("benchmark").disabled=!!state.activity || state.items.some(i=>i.proxy==="bezig");
  $("benchStatus").textContent=running ? "Prestatietest loopt…" :
    report?.error || (report ? `Laatste meting: ${new Date(report.time).toLocaleString("nl-NL")}` :
    "Start als er geen conversie of synchronisatie loopt.");
  $("benchTable").hidden=running || !report?.rows?.length;
  if ($("benchTable").hidden || lastBenchmark===JSON.stringify(report)) return;
  lastBenchmark=JSON.stringify(report);
  $("benchRows").replaceChildren(...report.rows.map(r=>{
    const row=node("tr");
    for (const value of [r.route,r.method,r.height+"p25",r.audio]) row.append(node("td",value));
    if (r.error) {
      const error=node("td",`Mislukt (${r.error})`);
      error.colSpan=5;
      row.append(error);
    } else {
      const fmt=n=>n.toLocaleString("nl-NL");
      for (const value of [fmt(r.speed)+"×",fmt(r.load)+"%",fmt(r.cpu)+" s",fmt(r.perHour),size(r.size)])
        row.append(node("td",value));
    }
    return row;
  }));
}

let refreshId=0;
async function refresh() {
  const requestId=++refreshId;
  try {
    const first = !state;
    const res = await fetch("/api");
    if (res.status===401) { location.replace("/"); return; }
    if (!res.ok) throw new Error();
    const data=await res.json();
    if (requestId!==refreshId) return;
    state=data;
    state.receivedAt=performance.now();
    const opts = state.options;
    if (first) {
      $("automatic").checked=opts.automatic;
      $("growing").checked=opts.growing;
      $("cleanup").checked=opts.cleanup;
      for (const id of videoFields) $(id).value=opts[id];
      for (const id of [...generalFields,"bind","port"]) $(id).value=opts[id];
    }
    showSources();
    summary();
    performanceResult();
    $("pin").placeholder=state.pin_set ? "Ingesteld" : "Vier cijfers";
    $("scan").disabled=$("diagnose").disabled=$("videoTest").disabled=!!state.activity;
    syncButton();
    $("device").textContent=state.qsv ? "Intel-renderapparaat toegankelijk." :
      "Geen toegang tot /dev/dri/renderD128. Bij verplichte hardware kan Recorder geen nieuwe proxy maken.";
    $("videoResult").textContent=state.activity==="Videotest" ? "Test loopt…" : state.video_test ?
      [state.video_test.tijd,...Object.entries(state.video_test).filter(([k])=>k!=="tijd")
        .map(([k,v])=>`${k}: ${v}`)].join("\n") : "";
    tunerStatus();
    $("disk").textContent=size(state.free)+" vrij";
    $("disk").title="Gemeten bij de laatste download, bibliotheekscan of videoconversie";
    $("report").textContent=state.activity==="Diagnose" ? "Diagnose loopt…" : state.report ? JSON.stringify(state.report,null,2) : "";
    $("copy").hidden=state.activity==="Diagnose" || !state.report;
    const fingerprint=JSON.stringify([state.items,state.configured,state.download?.id,state.tuner.pending,state.tuner.empty,
      state.conversion?.id,state.conversion?.incoming,state.conversion?.poster,state.conversion?.preview]);
    if (previous!==fingerprint) { render(); previous=fingerprint; }
    else updateMeters();
    if (tab==="logs") { events=await (await fetch("/api/events")).json(); logs(); }
  } catch { $("activity").textContent="Geen verbinding met de container"; }
}

document.querySelectorAll("nav button").forEach(b=>b.onclick=()=>openTab(b.dataset.tab));
for (const id of ["filter","sort","search"]) $(id).oninput=render;
$("category").oninput=$("logsearch").oninput=logs;
$("setup").onclick=()=>openTab("settings");
$("sync").onclick=async()=>{
  const action=$("sync").dataset.action;
  if (action==="pause" && state.can_stop &&
      !confirm("Synchronisatie onderbreken? De lopende download en de bijbehorende conversie beginnen na hervatten opnieuw. Conversies van volledig gedownloade opnames gaan door.")) return;
  if (action==="stop" &&
      !confirm("Synchronisatie stoppen? De lopende download en de bijbehorende conversie beginnen de volgende keer opnieuw. Voltooide opnames blijven bewaard en hun conversies gaan door.")) return;
  $("sync").disabled=true;
  if (!await post(action)) await refresh();
};
$("scan").onclick=async()=>{
  $("scan").disabled=true;
  if (await post("start/scan")) toast("Lokale bibliotheekscan gestart");
  $("scan").disabled=!!state?.activity;
};
$("diagnose").onclick=()=>post("start/diagnose");
$("logout").onclick=()=>post("logout");
$("videoTest").onclick=()=>post("start/video");
$("benchmark").onclick=async()=>{
  $("benchmark").disabled=true;
  if (!await post("start/benchmark")) performanceResult();
};
$("findOld").onclick=async()=>{
  $("findOld").disabled=true;
  $("reviewOld").hidden=true;
  reviewCode=null;
  await post("remnants",{},result=>{
    reviewCode=result.review;
    const total=result.files.reduce((sum,f)=>sum+f.size,0);
    $("oldCount").textContent=result.files.length ?
      `Gevonden: ${result.files.length} · ${size(total)}. De controle is vijf minuten geldig.` :
      "Geen herkenbare oude restanten gevonden.";
    $("oldFiles").replaceChildren(...result.files.map(f=>{
      const entry=node("li",f.path);
      entry.append(node("small",`${size(f.size)} · ${new Date(f.modified*1000).toLocaleString("nl-NL")}`));
      return entry;
    }));
    $("reviewOld").hidden=false;
    $("removeOld").hidden=!reviewCode;
  });
  $("findOld").disabled=false;
};
$("removeOld").onclick=async()=>{
  if (!reviewCode || !confirm("Alle getoonde tijdelijke proxybestanden definitief verwijderen? Controleer eerst of er geen oudere Recorder meer draait.")) return;
  const confirmCode=reviewCode;
  reviewCode=null;
  $("removeOld").hidden=true;
  $("findOld").disabled=true;
  $("oldFiles").replaceChildren();
  $("oldCount").textContent="Opnieuw controleren…";
  if (!await post("remnants",{confirm:confirmCode},result=>{
    $("oldCount").textContent=`Verwijderd: ${result.removed} (${size(result.size)}). Overgeslagen: ${result.skipped}.`;
  })) $("oldCount").textContent="Zoek opnieuw om de actuele lijst te bekijken.";
  $("findOld").disabled=false;
};
const sections=["general","video","server","diagnose"];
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
  const edits={};
  for (const id of videoFields) {
    const value=id==="speed" ? Number($(id).value) : $(id).value;
    if (!state.locked[id] && state.options[id]!==value) edits[id]=value;
  }
  if (!Object.keys(edits).length) return toast("Geen wijzigingen");
  if (await post("video",edits)) toast("Opgeslagen voor de volgende conversie");
};
for (const dialog of [$("player"), $("information")]) {
  if ("closedBy" in dialog) {
    dialog.closedBy = "any";
    continue;
  }
  // Oudere browsers: sluit alleen als de klik buiten het venster begint én eindigt.
  const outside = event => {
    if (event.target!==dialog) return false;
    const {left,right,top,bottom} = dialog.getBoundingClientRect();
    return event.clientX<left || event.clientX>=right || event.clientY<top || event.clientY>=bottom;
  };
  let startedOutside = false;
  dialog.addEventListener("pointerdown", event => {
    startedOutside = event.isPrimary && event.button===0 && outside(event);
  });
  dialog.addEventListener("click", event => {
    if (startedOutside && outside(event)) dialog.close();
    startedOutside = false;
  });
}
$("close").onclick=()=>$("player").close();
$("player").onclose=()=>{ if (!$("player").open) closePlayer(); };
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
  const edits={automatic:$("automatic").checked,growing:$("growing").checked,cleanup,days,host:$("host").value.trim(),ftpPort:Number($("ftpPort").value),
    interval:Number($("interval").value),connectTimeout:Number($("connectTimeout").value),
    stableChecks:Number($("stableChecks").value),timezone:$("timezone").value.trim(),layout:$("layout").value};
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
// Tussen twee catalogusupdates alleen de twee kleine voortgangsberichten ophalen.
let ticks=0, polling=false;
async function poll() {
  if (polling) return;
  polling=true;
  try {
    if (state && performance.now()-state.receivedAt<6000) tunerStatus();
    if (++ticks>=5) {
      ticks=0;
      await refresh();
    } else if (state && (state.can_stop || !$("jobs").hidden)) {
      const before=state;
      const res=await fetch("/api/progress");
      if (res.status===401) return location.replace("/");
      if (!res.ok) throw new Error();
      const jobs=await res.json();
      if (before!==state) return;
      if (state.download?.id!==jobs.download?.id || state.conversion?.id!==jobs.conversion?.id ||
          state.conversion?.incoming!==jobs.conversion?.incoming || state.conversion?.poster!==jobs.conversion?.poster ||
          state.conversion?.preview!==jobs.conversion?.preview) {
        await refresh();
      } else {
        Object.assign(state,jobs);
        updateMeters();
      }
    }
  } catch { $("activity").textContent="Geen verbinding met de container"; }
  finally { polling=false; }
}
refresh();
setInterval(poll,1000);
