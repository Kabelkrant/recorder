"use strict";

function infoButton(item) {
  const button = node("button", undefined, "info");
  button.title = "Opname-informatie";
  button.setAttribute("aria-label", "Informatie over " + item.title);
  button.setAttribute("aria-haspopup", "dialog");
  button.innerHTML = '<svg aria-hidden="true" viewBox="0 0 24 24"><circle cx="12" cy="12" r="9"/><path d="M11 11h1v5m-1 0h2M12 7.5v.25"/></svg>';
  button.onclick = () => showInformation(item);
  return button;
}

function properties(panel, entries) {
  const list = node("dl");
  for (const [label, value] of entries) {
    if (!value) continue;
    const row = node("div");
    row.append(node("dt", label), node("dd", value));
    list.append(row);
  }
  panel.append(list);
}

function showProgram(panel, p, item) {
  const when = seconds => seconds && new Date(seconds*1000).toLocaleString("nl-NL", {
    timeZone: state.options.timezone, dateStyle:"short", timeStyle:"medium"
  });
  if (!Object.keys(p).length) {
    panel.append(node("p", "Geen leesbare programmagegevens. Het .hmt-bestand ontbreekt of heeft een onbekende indeling."));
    const date = new Date(item.recorded);
    properties(panel, [["Opnamedatum", recordingDate.format(date)+" · "+recordingTime.format(date)]]);
    return;
  }
  for (const text of [p.summary, p.description]) {
    if (text) panel.append(node("p", text, "synopsis"));
  }
  properties(panel, [
    ["Programma", p.title], ["Zender", [p.channelNumber,p.channel].filter(Boolean).join(" · ")],
    ["Genre", p.genre], ["Geplande start", when(p.scheduled)],
    ["Programmaduur", p.scheduledDuration && clock(p.scheduledDuration)],
    ["Opname gestart", when(p.start)], ["Opname gestopt", when(p.end)],
    ["Opnameduur", p.duration && clock(p.duration)]
  ]);
}

function showTechnical(panel, data, item, proxy) {
  const info = data.fields, v = info.video || {};
  const bitrate = n => Number(n)>0 && Math.round(n/1000).toLocaleString("nl-NL")+" kbit/s";
  const codec = s => ({h264:"H.264",hevc:"HEVC",mpeg2video:"MPEG-2",ac3:"AC-3",
    dvb_subtitle:"DVB",dvb_teletext:"Teletekst"}[s] || s?.toUpperCase());
  const scan = {tt:"Interlaced (bovenste veld eerst)",bb:"Interlaced (onderste veld eerst)",
    tb:"Interlaced",bt:"Interlaced",progressive:"Progressief"};
  const rows = [
    ["Bestand", data.name], ["Grootte", size(data.size)],
    ["Speelduur", Number(info.duration)>0 && clock(+info.duration)],
    ["Totale bitrate", bitrate(info.bit_rate)],
    ["Videocodec", [codec(v.codec_name),v.profile].filter(Boolean).join(" · ")],
    ["Resolutie", v.width && v.height && `${v.width} × ${v.height}`],
    ["Beeldverhouding", v.display_aspect_ratio],
    ["Framerate", v.fps && v.fps.toLocaleString("nl-NL")+" fps"],
    ["Beeldopbouw", scan[v.field_order]], ["Pixelformaat", v.pix_fmt],
    ["Videobitrate", bitrate(v.bit_rate)]
  ];
  if (proxy) rows.push(["Opslag", item.hls ? "HLS · gefragmenteerde MP4" : "MP4"],["Conversie", conversionMethod(item)]);
  for (const [i,a] of (info.audio || []).entries()) {
    const channels = a.channel_layout || (a.channels && `${a.channels} kanalen`);
    const rate = a.sample_rate && Number(a.sample_rate).toLocaleString("nl-NL")+" Hz";
    rows.push([`Audio ${i+1}`, [codec(a.codec_name),a.profile,channels,rate,bitrate(a.bit_rate),
      a.language!=="und" && a.language].filter(Boolean).join(" · ")]);
  }
  for (const [i,s] of (info.subtitle || []).entries()) {
    rows.push([`Ondertiteling ${i+1}`, [codec(s.codec_name),s.language!=="und" && s.language].filter(Boolean).join(" · ")]);
  }
  properties(panel,rows);
  if (!info.video) panel.append(node("p","De technische gegevens konden niet worden gelezen."));
}

let infoRequest;
function showInformation(item) {
  const dialog = $("information");
  const kinds = ["program","media","proxy"];
  $("infoTitle").textContent = item.title;
  $("infoClose").onclick = () => dialog.close();
  infoRequest?.abort();
  const controller = infoRequest = new AbortController();
  // Een eerder close-event kan pas na het openen van de volgende opname aankomen.
  dialog.onclose = () => { if (!dialog.open) controller.abort(); };
  let loading = Promise.resolve();

  async function load(kind, panel) {
    if (controller.signal.aborted) return;
    const latest = state.items.find(i=>i.id===item.id) || item;
    if (latest.incoming || ["remote","download"].includes(latest.proxy)) {
      panel.textContent = "De opname staat nog niet volledig in de bibliotheek. De gegevens zijn beschikbaar na de download.";
      return;
    }
    if (kind==="proxy" && latest.proxy!=="klaar") {
      panel.textContent = {fout:"De conversie is mislukt.",bezig:"De proxy wordt gemaakt.",
        wachtrij:"De proxy staat in de wachtrij."}[latest.proxy];
      return;
    }
    try {
      const res = await fetch(`/api/items/${item.id}/info/${kind}`, {signal:controller.signal});
      if (res.status===401) return location.replace("/");
      if (res.status===409) { panel.textContent = await res.text(); panel.dataset.retry = "true"; return; }
      if (!res.ok) throw new Error();
      const data = await res.json();
      panel.replaceChildren();
      if (kind==="program") showProgram(panel,data.fields,latest);
      else showTechnical(panel,data,latest,kind==="proxy");
    } catch {
      if (!controller.signal.aborted) {
        panel.textContent = "Informatie niet beschikbaar. Vernieuw de opnamelijst en probeer opnieuw.";
        panel.dataset.retry = "true";
      }
    }
  }

  function select(kind) {
    for (const key of kinds) {
      const active = kind===key, button = $(key+"Tab");
      button.setAttribute("aria-selected", String(active));
      button.tabIndex = active ? 0 : -1;
      $(key+"Info").hidden = !active;
    }
    $(kind+"Tab").focus();
    const panel = $(kind+"Info");
    if (!panel.hasChildNodes() || panel.firstChild.dataset.retry) {
      const content = node("div",kind==="program" ? "Gegevens ophalen…" : "Bestand analyseren…");
      panel.replaceChildren(content);
      loading = loading.then(()=>load(kind,content));
    }
  }

  kinds.forEach((kind,i)=>{
    $(kind+"Info").replaceChildren();
    const button = $(kind+"Tab");
    button.onclick = () => select(kind);
    button.onkeydown = event => {
      const index = {ArrowLeft:(i+2)%3,ArrowRight:(i+1)%3,Home:0,End:2}[event.key];
      if (index!==undefined) {
        event.preventDefault();
        select(kinds[index]);
      }
    };
  });
  dialog.showModal();
  select("program");
}
