(() => {
  const gold = '#ebc882', ivory = '#fff2ce', mint = '#86f0cd', dusk = '#0c192b';
  const gems = [
    null,
    ['Sun', '#f5aa38', '#fff3a3', '#cc5c20'],
    ['Moon', '#68aeff', '#d2edff', '#5b58bf'],
    ['Leaf', '#3ed6ab', '#ceffcd', '#11837c']
  ];

  globalThis.drawExpedition = function drawExpedition(ctx, info) {
    ctx.save();
    ctx.textAlign = 'center';
    ctx.textBaseline = 'middle';
    ctx.lineWidth = 1;
    function text(value, x, y, size, color, width, font = '"Trebuchet MS", sans-serif') {
      ctx.font = 'bold ' + size + 'px ' + font;
      ctx.fillStyle = color;
      ctx.fillText(value, x, y, width);
    }
    function panel(x,y,w,h,r,fill,stroke) {
      ctx.beginPath();
      ctx.roundRect(x,y,w,h,r);
      ctx.fillStyle = fill;
      ctx.fill();
      ctx.strokeStyle = stroke;
      ctx.stroke();
    }
    function shape(color,...points) {
      ctx.beginPath();
      ctx.moveTo(points[0],points[1]);
      for (let i=2; i<points.length; i+=2) ctx.lineTo(points[i],points[i+1]);
      ctx.closePath();
      ctx.fillStyle = color;
      ctx.fill();
    }
    function star(x,y,r,color) {
      const d = r/4;
      shape(color,x,y-r,x+d,y-d,x+r,y,x+d,y+d,x,y+r,x-d,y+d,x-r,y,x-d,y-d);
    }
    function rune(id,x,y,scale) {
      const [,color,light,dark] = gems[id];
      ctx.save();
      ctx.translate(x,y);
      ctx.scale(scale,scale);
      const halo = ctx.createRadialGradient(0,0,2,0,0,38);
      halo.addColorStop(0,color+'50');
      halo.addColorStop(1,color+'00');
      ctx.fillStyle = halo;
      ctx.fillRect(-38,-38,76,76);
      if (id === 1) {
        for(let i=0;i<8;i++) {
          shape(i%2 ? color : light, -4,-17,0,-27,4,-17,0,-15);
          ctx.rotate(Math.PI/4);
        }
        shape(color,-14,0,-10,-10,0,-14,10,-10,14,0,10,10,0,14,-10,10);
        shape(dark,-14,0,0,8,14,0,10,10,0,14,-10,10);
        shape(light,-14,0,-10,-10,0,-14,10,-10,-3,-7);
        shape(ivory,-6,0,0,-6,6,0,0,6);
      } else if (id === 2) {
        shape(color,7,-23,-5,-10,-5,2,4,11,13,13,23,10,13,21,0,24,-15,18,-23,4,-20,-10,-10,-20);
        shape(light,7,-23,-10,-20,-20,-10,-23,4,-13,-6);
        shape(dark,-23,4,-10,11,0,24,-15,18);
        shape(light,-5,2,4,11,13,13,23,10,10,17,-6,10);
        shape(dark,0,24,10,17,23,10,13,21);
        star(10,-6,10,light);
        star(21,-17,4,ivory);
      } else {
        shape(color,-17,16,-21,3,-16,-10,-5,-17,21,-23,19,2,10,15,-3,20);
        shape(light,-17,16,-21,3,-16,-10,-5,-17,21,-23,-8,-6);
        shape(dark,-17,16,-3,20,10,15,19,2,0,9);
        shape(dark,-23,23,-20,17,15,-17,-13,17);
        shape(light,-4,4,14,-2,3,5);
        shape(dark,-8,6,-8,-8,-4,2);
      }
      ctx.restore();
    }

    const puzzle = info.challenge;
    if (!puzzle) {
      const elapsed = Math.floor(info.seconds);
      panel(265.5,4.5,429,31,9,'#0c192bf2','#997a52');
      star(281,20,8,gold);
      text('Kills ' + info.kills + '/' + info.total,338,21,15,ivory,94);
      text('Clears ' + info.clears,441,21,15,mint,89);
      text('+' + info.xp + ' XP',542,21,15,gold,91);
      text(Math.floor(elapsed/60) + ':' + String(elapsed%60).padStart(2,'0'),640,21,15,ivory,76);
      for (const x of [391,491,594]) star(x,20,4,'#9a896c');
      ctx.restore();
      return;
    }

    ctx.fillStyle = '#030b1bba';
    ctx.fillRect(0,0,960,540);
    const night = ctx.createLinearGradient(0,54,0,486);
    night.addColorStop(0,'#243a50');
    night.addColorStop(0.48,dusk);
    night.addColorStop(1,'#17283b');
    panel(174,54,612,432,25,night,gold);
    panel(181,61,598,418,20,'#00000000','#967950');
    for (const x of [198,762]) {
      for (const y of [78,462]) star(x,y,13,gold);
      star(x,270,9,mint);
      for (const y of [147,367]) shape('#a1906e',x,y-73,x+1,y,x,y+73,x-1,y);
    }
    text('E X P E D I T I O N    P A U S E D',480,83,12,mint,240);
    text('The Rune Seal',480,115,33,ivory,360,'Georgia, serif');
    text('Match the runes from left to right using keys 1, 2 and 3.',480,148,16,'#e1e9ee',530);
    puzzle.sequence.forEach((id,i) => {
      const x = 324+i*104;
      const done = i < puzzle.progress, active = i === puzzle.progress;
      if (active) panel(x-42,165,84,84,17,'#cb9545',ivory);
      panel(x-39,168,78,78,14,done ? '#193e43' : dusk,done ? mint : '#54647a');
      rune(id,x,207,1);
      if (i<3) shape('#81929f',x+49,201,x+56,207,x+49,213,x+52,207);
      if (done) {
        shape(mint,x-10,258,x-3,263,x+9,251,x+11,255,x-3,269,x-11,262);
      } else if (active) {
        shape(gold,x,251,x-8,262,x+8,262);
      }
    });
    text(puzzle.progress + ' of ' + puzzle.sequence.length + ' matched',480,286,16,mint,220);
    for(let id=1;id<=3;id++) {
      const x = 192+144*id;
      const [name,color] = gems[id];
      panel(x-63,318,126,106,14,'#243c51',color);
      rune(id,x,354,0.92);
      panel(x-43,386,27,27,6,ivory,gold);
      text(id,x-29,400,18,dusk,25);
      text(name,x+16,400,17,ivory,61);
    }
    text(puzzle.mistakes ? 'Misses so far  ' + puzzle.mistakes : 'Take your time',480,452,15,gold,380);
    ctx.restore();
  };
})();
