"use strict";
const el = id => document.getElementById(id);
const msg = text => {el("notice").textContent = text};
const stamp = n => new Date(n*1000).toLocaleString("id-ID",{timeZone:"Asia/Jakarta",day:"numeric",month:"short",hour:"2-digit",minute:"2-digit"});
const money = n => "USD "+n.toLocaleString("id-ID",{minimumFractionDigits:2,maximumFractionDigits:2});
const labels = {running:"Berjalan",settling:"Menutup simulasi",incomplete:"Hasil belum lengkap",finished:"Selesai",stopped:"Dihentikan"};
const actions = {HOLD:"Tunggu",POSITION_OPEN:"Posisi aktif",NO_CONTROL_ENTRY:"Tanpa kandidat",INELIGIBLE:"Tidak memenuhi syarat",VETO:"Ditahan Gemini",ERROR:"Opini gagal",REJECTED:"Ditolak",SKIPPED:"Dilewati",RISK_REJECTED:"Ditolak RiskGate",CASH_LIMIT:"Batas kas"};
function add(parent,tag,text){
  const node = document.createElement(tag);
  node.textContent=text;
  parent.append(node);
  return node;
}
let timer, busy=false;
async function request(path,data){
  const headers={"content-type":"application/json"};
  if(data && !path.endsWith("/login")){
    const csrf=document.cookie.split("; ").find(s=>s.startsWith("asteria_csrf_token="));
    if(!csrf) throw Error("Sesi halaman habis. Muat ulang dan masuk kembali.");
    headers["csrf-token"]=csrf.slice(csrf.indexOf("=")+1);
  }
  const r=await fetch(path,{headers,method:data?"POST":"GET",body:data?JSON.stringify(data):undefined,redirect:"error",cache:"no-store",credentials:"same-origin"});
  if(r.status===401){
    el("login").hidden=false;
    el("begin").hidden=el("dashboard").hidden=true;
    throw Error(path.endsWith("/login")?"Periksa email dan kata sandi.":"Masuk untuk memeriksa status uji.");
  }
  const value=await r.json();
  if(!r.ok) throw Error(value.detail||"Permintaan gagal.");
  return value;
}
function card(id,title,r){
  const section=el(id);
  section.replaceChildren();
  add(section,"h2",title);
  add(section,"strong",money(r.equity));
  const list=add(section,"dl","");
  for(const [k,v] of [
    ["Hasil",money(r.net)],["Menang / tutup",r.wins+" / "+r.closed],
    ["Win rate",r.win_rate===null?"—":r.win_rate+"%"],["Terbuka",r.open],["Drawdown maks.",r.drawdown+"%"]
  ]){
    add(list,"dt",k);
    add(list,"dd",v);
  }
  for(const exit of r.exits){
    add(section,"p",stamp(exit.at)+" · "+exit.reason+" · "+money(exit.pnl));
  }
}
function render(d){
  msg("");
  el("login").hidden=true;
  el("begin").hidden=d.state!=="ready";
  el("dashboard").hidden=!d.summary;
  if(!d.summary){
    if(d.state==="no_key")msg("Gemini belum terhubung di akun ini.");
    return;
  }
  const n=d.summary.journal.length;
  el("state").textContent=labels[d.state];
  el("counter").textContent=n+" / 24 CANDLE";
  el("progress").value=n;
  el("times").textContent=stamp(d.started)+" → "+stamp(d.end)+" WIB"+(d.next?" · Candle berikutnya "+stamp(d.next):"");
  el("heartbeat").textContent=d.last?"Pembaruan terakhir "+stamp(d.last):d.probe?"Harga awal "+money(d.probe.price)+" · "+stamp(d.probe.at):"Menunggu konfirmasi antrean.";
  el("calls").textContent=d.calls+" / 24 panggilan dipesan · "+d.tokens+" token tercatat"+(d.pending?" · Menunggu Gemini":"");
  el("stop").hidden=d.state!=="running";
  if(d.missed.length || d.error || d.state==="incomplete")msg("Periksa kelengkapan data. Candle terlewat "+d.missed.length+". "+(d.error||""));
  if(!d.probe && !d.last && d.state==="running" && Date.now()/1000-d.started>120)msg("Antrean belum terkonfirmasi. Periksa kembali sebelum menilai hasil.");
  card("control","Tanpa AI",d.summary.control);
  card("gemini","Filter Gemini",d.summary.gemini);
  const log=el("journal");
  log.replaceChildren();
  if(!n)add(log,"p","Belum ada keputusan pada candle yang baru tutup.");
  for(const row of [...d.summary.journal].reverse()){
    const a=add(log,"article","");
    add(a,"b",stamp(row.slot)+" · BTC · "+money(row.price));
    add(a,"p","1j "+row.trend1+" · 4j "+row.trend4+" · "+row.regime);
    add(a,"p","Tanpa AI  "+(actions[row.control]||row.control)+"  /  Gemini  "+(actions[row.gemini]||row.gemini));
    add(a,"small",row.error||row.reason);
  }
  if(["running","settling"].includes(d.state))timer=setTimeout(()=>act(),d.probe?60000:15000);
}
async function act(op="status",login){
  if(busy)return;
  busy=true;clearTimeout(timer);
  const buttons=document.querySelectorAll("button");
  buttons.forEach(b=>b.disabled=true);
  try{
    if(login)await request("/api/v1/auth/login",login);
    if(op==="start")msg("Menjadwalkan pemeriksaan di Vercel…");
    render(await request("/api/m12/"+op,op==="status"?undefined:{}));
  }catch(e){msg(e.message)}
  finally{busy=false;buttons.forEach(b=>b.disabled=false)}
}
el("auth").onsubmit=e=>{
  e.preventDefault();
  const auth={email:el("email").value,password:el("password").value};
  el("auth").reset();
  act("status",auth);
};
el("start").onclick=()=>act("start");
el("refresh").onclick=()=>act();
el("stop").onclick=()=>{if(confirm("Hentikan simulasi ini secara permanen? Hasil sementara tetap tersimpan."))act("stop")};
act();
