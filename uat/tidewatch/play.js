(() => {
  "use strict";
  const $ = id => document.getElementById(id);
  const params = new URLSearchParams(location.search);
  const seed = Number(params.get("seed") || 17);
  const s = Tidewatch.create(seed);
  const ctx = $("map").getContext("2d");
  const slot = "tidewatch.v1." + seed;
  const history = [];
  let paused = false, saved = true;
  try {
    const prior = JSON.parse(localStorage.getItem(slot) || "[]");
    if (Array.isArray(prior)) for (const key of prior) {
      if (!Tidewatch.keys.includes(key)) break;
      Tidewatch.step(s,key);
      history.push(key);
    }
  } catch { saved = false; }
  const meters = [["hp","Health",24],["gear","Gear",7],["xp","XP",50]];
  for (const [key,name] of meters) {
    $("stats").insertAdjacentHTML("beforeend", `<div class="stat"><span>${name}</span><div class="track"><i id="${key}"></i></div><span class="output" id="${key}Value"></span></div>`);
  }

  function render() {
    const tiles = Tidewatch.tiles(s);
    ctx.save();
    drawWorld(ctx,{tiles,x:s.x,y:s.y});
    ctx.restore();
    ctx.textAlign = "center";
    ctx.font = "600 12px -apple-system, sans-serif";
    const names = {F:"Fish", O:"Ore", B:"Board", T:"Inn", S:"Shop", "*":"Trader", X:"Flooded"};
    function badge(x,y,label) {
      const width = Math.ceil(ctx.measureText(label).width) + 12;
      ctx.fillStyle = "#0b171dea";
      ctx.beginPath(); ctx.roundRect(x-width/2,y-13,width,18,5); ctx.fill();
      ctx.fillStyle = "#fff0c7"; ctx.fillText(label,x,y);
    }
    tiles.forEach((row,y) => [...row].forEach((tile,x) => {
      if (names[tile]) badge(x*48+24,y*48+48,names[tile]);
    }));
    for (const node of s.nodes) if (node.ready > s.turn)
      badge(node.x*48+24,node.y*48+48,node.item+" · "+(node.ready-s.turn));
    for (const enemy of s.foes) if (enemy.hp > 0)
      badge(enemy.x*48+24,enemy.y*48+48,enemy.hp+" HP");
    const cx = 48*s.x+24, top = 48*s.y;
    ctx.save();
    ctx.strokeStyle = "#fff49a"; ctx.lineWidth = 3;
    ctx.strokeRect(cx-22,top+2,44,44);
    ctx.fillStyle = "#fff49a"; ctx.strokeStyle = "#293332"; ctx.lineWidth=2;
    ctx.beginPath(); ctx.moveTo(cx-8,top-9); ctx.lineTo(cx+8,top-9); ctx.lineTo(cx,top);
    ctx.closePath(); ctx.fill(); ctx.stroke();
    ctx.restore();
    $("clock").textContent = "Island "+seed+"  ·  Turn "+s.turn;
    $("rank").textContent = "Lv. "+Tidewatch.rank(s);
    for (const [key,,max] of meters) {
      $(key).style.width = (key==="xp" && s.xp<200 ? s.xp%50*2 : Math.min(100,s[key]*100/max))+"%";
      $(key+"Value").textContent = key==="xp" ? s.xp : s[key]+" / "+max;
    }
    $("cargo").innerHTML = [["Gold",s.gold],["Tonics",s.tonics],["Fish",s.fish],["Ore",s.ore],["Blade",s.blade],["Deaths",s.deaths]]
      .map(([label,value])=>`<span>${label} <b>${value}</b></span>`).join("");
    $("space").textContent = (s.ore+s.fish)+" / 4 cargo";
    $("stock").textContent = s.stock+" tonics left";
    $("completed").textContent = s.deliveries+" delivered";
    $("notice").textContent = s.message;
    $("pos").textContent = "X "+s.x+"   ·   Y "+s.y;
    $("tide").textContent = "Tide shifts in "+Tidewatch.due(s)+" turns";
    const c = s.contract;
    $("jobTitle").textContent = c ? "Active job" : "Contracts";
    $("jobs").innerHTML = c ?
      `<div class="job">Bring ${c.count} ${c.item} to Board<b>${c.reward}g</b></div>` :
      ["fish","ore"].map((item,i)=>`<div class="job"><kbd>${i+1}</kbd> Deliver 2 ${item}<b>${Tidewatch.offer(s,item).reward}g</b></div>`).join("");
    $("advice").textContent = !c ? "Choose at the board. Earn 5g extra for a quick delivery." :
      (s.turn > c.deadline ? "Bonus expired. You can still deliver." : "Bonus ends in "+(c.deadline-s.turn)+" turns.");
  }
  function pause() {
    paused = !paused;
    $("veil").hidden = !paused;
    $("pause").textContent = paused ? "Resume" : "Pause";
    $("saveState").textContent = saved ? "This journey is saved on this device." : "Storage unavailable. Export the run before leaving.";
  }
  $("pause").onclick = $("resume").onclick = pause;
  $("save").onclick = () => {
    const a = document.createElement("a");
    const blob = new Blob([JSON.stringify({version:1,seed,keys:history})], {type:"application/json"});
    a.href = URL.createObjectURL(blob); a.download = "tidewatch-"+seed+".json";
    a.click(); setTimeout(()=>URL.revokeObjectURL(a.href),1000);
  };
  addEventListener("keydown", e => {
    if (e.altKey || e.ctrlKey || e.metaKey || e.isComposing) return;
    if (e.key === "Escape") { if (!e.repeat) pause(); return; }
    const key = e.key.length === 1 ? e.key.toLowerCase() : e.key;
    if (paused || !Tidewatch.keys.includes(key)) return;
    e.preventDefault();
    if (e.repeat && !key.startsWith("Arrow")) return;
    Tidewatch.step(s,key);
    history.push(key);
    try { localStorage.setItem(slot,JSON.stringify(history)); } catch { saved = false; }
    render();
  });
  render();
})();
