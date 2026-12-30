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
  return (n/1e9).toLocaleString("nl-NL",{maximumFractionDigits:2})+" GB";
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
  $("detail").textContent = ready ? `360p · H.264 · ${item.codec} · Origineel ${size(item.size)}` :
    `Proxy: ${item.proxy}. Je kunt het origineel downloaden en in VLC openen.`;
  $("player").showModal();
  if (ready) video.play().catch(() => {});
}

function card(item) {
  const el = node("div", undefined, "card");
  const preview = node("button", undefined, "preview");
  preview.setAttribute("aria-label", "Open " + item.title);
  preview.onclick = () => show(item);
  if (item.proxy === "klaar") {
    const image = node("img");
    image.alt = "";
    image.loading = "lazy";
    image.src = `/media/${item.id}/poster`;
    image.onerror = () => image.remove();
    const icon = node("span");
    icon.innerHTML = '<svg viewBox="0 0 24 24"><path d="M5 3l15 9-15 9z"/></svg>';
    preview.append(image, icon, node("strong","360p"), node("small", Math.ceil(item.duration/60)+" min"));
  } else {
    preview.append(node("span", {bezig:"Proxy maken…",wachtrij:"In wachtrij",fout:"Conversie mislukt"}[item.proxy]));
  }
  const lock = node("button", undefined, "lock" + (item.locked ? " locked":""));
  lock.title = item.locked ? "Ontgrendelen" : "Vergrendelen";
  lock.setAttribute("aria-label", lock.title);
  lock.innerHTML = '<svg viewBox="0 0 24 24"><rect x="4" y="10" width="16" height="12" rx="3"/><path d="M12 15v2M7 10V7a5 5 0 0 1 10 0'+(item.locked?"v3":"")+'"/></svg>';
  lock.onclick = () => {
    if (item.locked && item.missing && !confirm("Deze opname ontbreekt op de Humax. Na ontgrendelen kan hij bij de volgende controle verdwijnen. Doorgaan?")) return;
    post(`items/${item.id}/${item.locked?"unlock":"lock"}`);
  };
  const date = new Date(item.recorded).toLocaleString("nl-NL",{dateStyle:"medium",timeStyle:"short"});
  el.append(preview, lock, node("h2",item.title), node("p",`${date} · ${size(item.size)}`));
  if (item.missing) el.append(node("p","Ontbreekt op Humax sinds "+new Date(item.missing*1000).toLocaleDateString("nl-NL"),"warning"));
  if (!item.managed) el.append(node("p","Lokale opname · blijft bewaard"));
  return el;
}

function render() {
  if (!state) return;
  const filters = {all:()=>true, locked:i=>i.locked, missing:i=>i.missing, ready:i=>i.proxy==="klaar",
    error:i=>i.proxy==="fout", pending:i=>["bezig","wachtrij"].includes(i.proxy)};
  const sorts = {new:(a,b)=>b.recorded.localeCompare(a.recorded),old:(a,b)=>a.recorded.localeCompare(b.recorded),
    title:(a,b)=>a.title.localeCompare(b.title,"nl"),size:(a,b)=>b.size-a.size};
  const items = state.items.filter(filters[$("filter").value])
    .filter(i=>i.title.toLowerCase().includes($("search").value.toLowerCase().trim())).sort(sorts[$("sort").value]);
  $("count").textContent = items.length;
  $("grid").replaceChildren(...items.map(card));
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
  const targets={windows:"schedule", encoder:"quickSync"};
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
      $("quickSync").checked=opts.encoder==="auto";
      for (const id of [...generalFields,"bind","port"]) $(id).value=opts[id];
    }
    showSources();
    $("limit").textContent=opts.minutes;
    $("pin").placeholder=state.pin_set ? "Ingesteld" : "Vier cijfers";
    $("scan").disabled=$("sync").disabled=$("diagnose").disabled=$("videoTest").disabled=!!state.activity;
    $("device").textContent=state.qsv ? "Intel-apparaat toegankelijk. Controleer de werking met de videotest." :
      "Geen toegang tot /dev/dri/renderD128. Recorder gebruikt de CPU.";
    $("videoResult").textContent=state.activity==="Videotest" ? "Test loopt…" : state.video_test ?
      `${state.video_test.tijd}\nCPU: ${state.video_test.CPU}\nQuick Sync: ${state.video_test["Quick Sync"]}` : "";
    $("activity").textContent=state.activity ? state.activity+"…" : !state.configured ? "FTP nog instellen" :
      opts.windows.length ? "Dagelijks · "+opts.windows.map(w=>w.join("–")).join(", ") : "Planning uit";
    $("disk").textContent=size(state.free)+" vrij";
    $("disk").title="Gemeten bij de laatste bibliotheekscan of videoconversie";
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
  if (await post("video",{encoder:$("quickSync").checked?"auto":"cpu"})) toast("Videoinstellingen opgeslagen");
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
