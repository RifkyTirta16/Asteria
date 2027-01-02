"use strict";
const byId = id => document.getElementById(id);
const notice = msg => {byId("notice").textContent = msg};
const wait = ms => new Promise(resolve => setTimeout(resolve,ms));
let active = false;
async function api(url, data) {
  const headers = {"Content-Type":"application/json"};
  if (data && !url.endsWith("/login")) {
    const entry = document.cookie.split("; ").find(s => s.startsWith("asteria_csrf_token="));
    if (!entry) throw Error("Sesi habis. Muat ulang halaman dan masuk kembali.");
    headers["csrf-token"] = entry.slice(entry.indexOf("=")+1);
  }
  const response = await fetch(url, {headers,method:data?"POST":"GET",
    body:data?JSON.stringify(data):undefined,cache:"no-store",credentials:"same-origin",redirect:"error"});
  if (response.status === 401) throw Error("Periksa email dan kata sandi, lalu masuk kembali.");
  if(!response.ok) {
    const info=await response.json().catch(()=>({}));
    throw Error(typeof info.detail==="string"?info.detail:"Layanan belum siap. Muat ulang halaman.");
  }
  return response.json();
}
function describe(row) {
  const wr = row.win_rate===null ? "tidak terdefinisi (tanpa transaksi)" : row.win_rate+"%";
  return "Win rate "+wr+" · "+row.wins+" menang, "+row.losses+" rugi dari "+row.trades+" transaksi\nHasil bersih USD "+row.net_usd+" · Penurunan maksimum "+row.drawdown_pct+"%\nBiaya dua kali lipat USD "+row.stress_net_usd;
}
async function render(state) {
  byId("login").hidden=true; byId("bench").hidden=false;
  byId("bar").value=state.valid;
  byId("counter").textContent=state.valid+" dari 24 jawaban valid · "+state.used+" panggilan dipesan · "+state.tokens+" token";
  byId("go").disabled=true;
  if (state.pending) {notice("Sinyal dalam proses. Tunggu tanpa mengirim ulang.");return false;}
  if (state.error || state.valid===24) {
    notice("Menghitung ulang kedua simulasi…");
    const {summary} = await api("/api/m11/results");
    notice(state.error ? "Uji terhenti ("+state.error+"). Hasil parsial hanya untuk periode lengkap." : "Uji selesai. Sampel historis ini terbatas.");
    byId("go").hidden=true;
    byId("result").textContent=summary ? summary.periods+" periode · "+summary.scored+" sinyal\n\nTANPA AI\n"+describe(summary.control)+"\n\nGEMINI\n"+describe(summary.gemini)+"\nRugi dihindari "+summary.gemini.avoided+" · Untung terlewat "+summary.gemini.missed : "Belum ada periode lengkap.";
    return false;
  }
  byId("go").textContent=active?"Sedang menguji…":state.used?"Lanjutkan uji":"Uji 24 sinyal";
  byId("go").disabled=active;
  notice(active?"Penilaian dilakukan bergiliran.":"BYOK Gemini terdeteksi di akun yang masuk.");
  return true;
}
async function status() {return api("/api/m11/status")}
byId("auth").onsubmit=async e=>{
  e.preventDefault();
  byId("enter").disabled=true;
  try{
    await api("/api/v1/auth/login",{email:byId("email").value,password:byId("password").value});
    byId("auth").reset();
    await render(await status());
  } catch(error){notice(error.message)}
  finally{byId("password").value="";byId("enter").disabled=false}
};
byId("go").onclick=async()=>{
  if(active) return;
  active=true;byId("go").disabled=true;
  try {
    let state=await status();
    while(await render(state)){
      if(state.used) await wait(13500);
      state=await api("/api/m11/step/"+state.used,{});
    }
  } catch(error){notice(error.message+" Muat ulang untuk memeriksa status.")}
  finally{active=false;}
};
status().then(render).catch(()=>{});
