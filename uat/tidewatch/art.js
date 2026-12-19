// Two screen pixels per art pixel. Keep all decoration deterministic across turns.
(() => {
  const ink = '#182e40', sun = '#ffdc82', snow = '#fff2c9', shade = '#406658'
  const sprites = {
    hero: [
      '     kkkkk    ',
      '   kklllllkk  ',
      '  kllloooookk ',
      '  klooobbbbbk ',
      ' klooobffbfkk ',
      ' kobbfffffffk ',
      '  kbffkfffkfk ',
      '   kbsffffsk  ',
      '  kttttttttkk ',
      'kkttuuttutark ',
      'ktufatdddrkfk ',
      'kkkatddgyakk  ',
      '   kbbkkbbk   ',
      '   kkk  kkk   '
    ],
    crab: [
      ' kk   k  k   kk ',
      'klkk kWkkWk kklk',
      'klrkkkWkkWkkkrlk',
      'krkkkrrrrrrkkkrk',
      ' kkrllrrrrrrrrk ',
      '  krrrkkkkrrrrk ',
      ' kkrrrwwwwrrrkk ',
      'krkkbbbbbbbbkkrk',
      'kk krkkkkkkrk kk',
      '   kk      kk   '
    ],
    wolf: [
      '  kk      kk   ',
      '  ksk    ksk   ',
      '  kaskkkkask   ',
      '  kasssssaak   ',
      '  ksssssaaak  k',
      '  kWkaaaakWkkak',
      '  kawwwwsakkssk',
      '  kkwwkkwwkasak',
      '   kaswwsakakk ',
      '   kawkaswak   ',
      '   kkk kkkk    '
    ],
    trader: [
      '     kkkkk    ',
      '    kppPppk   ',
      '   kpPPppppk  ',
      '  kyyyyyyyyyk ',
      ' kkkkkkkkkkkkk',
      '   kbykkybk   ',
      '  rkbwwwbbkr  ',
      ' krkpwwwppkrk ',
      ' krkppwpyykfk ',
      '  kkPppPyPkk  ',
      '   kbbkkbbk   ',
      '   kkk  kkk   '
    ]
  }
  const palette = {
    k: ink, b: '#673b39', l: '#ffba55', o: '#bc5a30', f: '#ffce8a',
    t: '#43ffe0', u: '#0b9f9f', d: '#304661', y: sun, g: '#f19b36',
    r: '#e25139', a: '#516077', s: '#8e9db1', w: '#e9ddb7', W: snow,
    p: '#90487f', P: '#e588af'
  }

  globalThis.drawWorld = function drawWorld(ctx, s) {
    const tile = (x,y) => s.tiles[y]?.[x] || '~'
    ctx.save()
    ctx.scale(2,2)
    let ox, oy, seed
    const rect = (x,y,w,h,c) => {
      ctx.fillStyle = c
      ctx.fillRect(ox+x,oy+y,w,h)
    }
    const rand = n => {
      seed = (Math.imul(seed,1664525)+1013904223) >>> 0
      return Math.floor(n * seed / 4294967296)
    }
    function sprite(name,x,y) {
      const rows = sprites[name]
      rows.forEach((row,j) => {
        for (let i=0;i<row.length;i++)
          if (palette[row[i]]) rect(x+i,y+j,1,1,palette[row[i]])
      })
    }
    function shadow() {
      rect(4,17,16,3,shade)
      rect(6,20,12,1,shade)
    }
    function sea(x,y) {
      const land = (a,b) => !'~=X'.includes(tile(x+a,y+b))
      const up = land(0,-1), down = land(0,1), left = land(-1,0), right = land(1,0)
      rect(0,0,24,24,rand(2) ? '#24699a' : '#266c9c')
      for(let i=0;i<6;i++) {
        const a=rand(18), b=rand(22)
        rect(a,b,3+rand(4),1,'#3384ac')
        rect(a+2,b+1,2,1,'#215f8c')
      }
      for(let i=0;i<24;i+=2) {
        const wave = rand(2)
        for(const [length,color] of [[6,'#268da8'],[4,'#4ebdbb'],[2,'#beecce']]) {
          const d=length+wave
          if(up) rect(i,0,2,d+3,color)
          if(left) rect(0,i,d,2,color)
          if(right) rect(24-d,i,d,2,color)
          if(down) rect(i,24-d,2,d,color)
        }
        if(up) {
          rect(i,0,2,3+wave,'#384e60')
          rect(i,0,2,1+wave,'#a07958')
        }
      }
    }
    function field(x,y) {
      const beach = [[1,0],[-1,0],[0,1],[0,-1]].some(([a,b])=>tile(x+a,y+b)==='~')
      const colors = beach ? ['#dbbd75','#edce85','#fce59e','#b99460'] :
        ['#85b665','#90be69','#bdd874','#639850']
      rect(0,0,24,24,colors[rand(2)])
      for(let i=0;i<11;i++) {
        const a=rand(20)+1,b=rand(19)+2
        rect(a,b,1+rand(3),1,colors[rand(4)])
        if(!beach && i<3) {
          rect(a,b-1,1,2,colors[3])
          rect(a+2,b-2,1,2,colors[3])
          if(rand(4)===0) rect(a,b-2,2,1,rand(2)?snow:sun)
        }
      }
    }
    function rock(x,y) {
      rect(0,0,24,24,'#38485a')
      for(let j=0;j<3;j++) {
        let a=0
        while(a<24) {
          const w=Math.min(24-a,8+rand(9)), b=j*8
          rect(a,b,w,7,'#54617a')
          rect(a,b,w-1,5,'#738398')
          rect(a+1,b,Math.max(0,w-2),2,'#9ea6aa')
          if(w>5) rect(a+2,b+2,3,1,'#8699a6')
          a+=w
        }
      }
      if(tile(x,y-1)!=='#') {
        rect(0,0,24,2,'#607855')
        for(let i=0;i<24;i+=3) rect(i,0,3,1+rand(4),'#99ad68')
      }
      if(tile(x,y+1)!=='#') rect(0,22,24,2,ink)
    }
    function pine() {
      shadow()
      rect(10,12,4,9,ink)
      rect(11,14,2,6,'#925643')
      for(let j=2;j>=0;j--) {
        for(let i=0;i<5;i++) {
          const a=1+i+j, b=1+4*j+2*i
          rect(12-a,b,2*a,3,'#19484b')
          rect(12-a,b,2*a,1,'#276253')
          rect(12-a,b,Math.max(1,a-1),2,'#368660')
          rect(12-a,b,2,1,'#75b85e')
        }
      }
    }
    function building(shop) {
      shadow()
      rect(3,7,18,14,ink)
      rect(4,10,16,10,'#aa6040')
      rect(5,13,14,6,'#e9b16e')
      rect(9,14,6,7,'#62393a')
      rect(10,15,4,6,'#884831')
      rect(13,17,1,1,sun)
      for(const x of [5,16]) {
        rect(x,14,3,4,ink)
        rect(x+1,15,2,2,sun)
      }
      rect(16,2,4,6,ink)
      rect(17,3,2,4,'#99513f')
      for(let j=0;j<5;j++) {
        rect(5-j,2+j*2,14+2*j,4,ink)
        rect(6-j,3+j*2,12+2*j,2,shop?'#197887':'#a03837')
        rect(6-j,3+j*2,12+2*j,1,shop?'#63d0ad':'#ef7041')
      }
      if(shop) {
        for(let i=0;i<7;i++) rect(2+i*3,10,3,3,i%2?snow:'#10a69c')
      } else {
        rect(9,5,6,6,'#702e31')
        rect(11,6,2,4,snow)
        rect(10,7,4,2,snow)
      }
    }
    function bridge(x,y,broken) {
      const vertical = '=X'.includes(tile(x,y-1)) || '=X'.includes(tile(x,y+1)) ||
        (tile(x-1,y)==='~' && tile(x+1,y)==='~')
      const plank = (a,b,w,h,c) => vertical ? rect(b,a,h,w,c) : rect(a,b,w,h,c)
      for(let i=0;i<24;i+=4) {
        if(broken && (i===8||i===12)) continue
        plank(i,2,4,21,ink)
        plank(i,3,3,17,'#a86340')
        plank(i,4,3,14,'#d99654')
        plank(i,4,1,12,'#f5c277')
        plank(i+1,5,1,1,ink)
        plank(i+1,16,1,1,ink)
      }
      if(broken) for(let i=0;i<9;i++) {
        rect(7+i,7+i,2,2,'#ff704d')
        rect(15-i,7+i,2,2,'#ff704d')
      }
    }
    function feature(c,x,y) {
      switch(c) {
        case '#': rock(x,y); break
        case '^': pine(); break
        case 'X': case '=': bridge(x,y,c==='X'); break
        case 'S': case 'T': building(c==='S'); break
        case 'B':
          shadow()
          for(const a of [6,15]) rect(a,6,3,14,'#6a3a30')
          rect(3,4,18,12,ink)
          rect(4,5,16,10,'#995332')
          rect(2,3,20,2,'#6c3731')
          rect(3,3,18,1,sun)
          for(const a of [6,13]) {
            rect(a,6,5,7,snow)
            rect(a+1,8,3,1,'#b56c42')
            rect(a+1,10,2,1,'#b56c42')
          }
          rect(15,11,3,3,'#dc4534')
          break
        case 'H':
          rect(2,3,20,18,'#55616c')
          rect(3,4,18,16,ink)
          for(let i=0;i<4;i++) {
            rect(7-i,8+3*i,10+2*i,3,'#687987')
            rect(7-i,8+3*i,10+2*i,1,snow)
          }
          break
        case 'O':
          shadow()
          for(const [a,b] of [[4,11],[13,9],[8,5]]) {
            rect(a,b+2,7,7,ink)
            rect(a+1,b,5,10,ink)
            rect(a+1,b+2,5,6,'#784a97')
            rect(a+2,b+1,3,6,'#d192e3')
            rect(a+2,b+2,1,4,snow)
          }
          break
        case 'F':
          rect(2,7,20,11,'#407967')
          rect(4,5,16,15,'#407967')
          rect(3,8,18,9,'#2097b3')
          rect(5,6,14,13,'#2097b3')
          rect(6,10,10,5,ink)
          rect(8,9,6,7,ink)
          rect(7,11,8,3,snow)
          rect(9,10,5,1,'#ff9a61')
          rect(9,11,1,1,ink)
          rect(15,11,2,3,sun)
          rect(17,10,2,5,sun)
          rect(6,16,6,1,'#7edcca')
          rect(13,7,4,1,snow)
          break
        case '*': shadow(); sprite('trader',5,6); break
        case '!':
          shadow()
          sprite(x<7?'crab':'wolf',4,9)
          rect(9,1,6,7,'#9c2933')
          rect(10,1,4,7,'#f54736')
          rect(11,2,2,3,snow)
          rect(11,6,2,1,snow)
          break
      }
    }

    for(let y=0;y<11;y++) for(let x=0;x<15;x++) {
      ox=x*24
      oy=y*24
      seed=34567+x*1337+y*8513
      const c=tile(x,y)
      if('~=X'.includes(c)) sea(x,y)
      else field(x,y)
      feature(c,x,y)
      rect(0,23,24,1,'#152f411a')
      rect(23,0,1,23,'#152f411a')
      if(s.x===x && s.y===y) {
        const offset = '.='.includes(c) ? 0 : 5
        for(const a of [0,19]) for(const b of [0,19]) {
          rect(a,b?21:0,5,3,ink)
          rect(a?21:0,b,3,5,ink)
          rect(a,b?22:0,5,2,snow)
          rect(a?22:0,b,2,5,snow)
        }
        rect(6+offset,18,12,2,ink)
        sprite('hero',5+offset,5+Math.min(3,offset))
      }
    }
    ctx.restore()
  }
})()
