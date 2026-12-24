/* 看板的像素画：页头后面的风景、每个 Agent 的小人、开关拨动时飞过去的方块。
   只负责画，不读接口、不改数据；app.js 通过 SPPixel 告诉它现在是哪一页、选中了谁。
   没有加载成功时看板照常可用，只是没有风景。 */
(() => {
  const PALETTE = {
    c: '#D97757', C: '#B85C3E', b: '#5566E8', B: '#3F4EC4', w: '#FFFDF8', k: '#25221E', g: '#6FAE4E', y: '#F2B632',
    o: '#F0803C', r: '#E24B4B', t: '#36A89A', v: '#8A6BE0', a: '#3F86F7', d: '#2E9C8C', l: '#D8D3C8', m: '#8B857A',
    n: '#3A3631', p: '#E58AA8', P: '#C25E80', s: '#E3F2FA', G: '#2F7D4F',
    e: '#A9A23C', E: '#7F7A2A', f: '#DDD072', F: '#A99A3C', u: '#9288DA', U: '#6A60B4', h: '#2F7F6B', i: '#E8B4E0', I: '#C47FBC', q: '#B83F9C',
    j: '#9A5A2C', x: '#DDA04F', X: '#B67A31', R: '#A93131', S: '#C3D3E4',
  };
  const SPRITES = {
    claude: ['..cccccccccc..', '..cccccccccc..', '..cckcccckcc..', 'cccckcccckcccc', 'cccccccccccccc', '..cccccccccc..', '..CCCCCCCCCC..', '..c.c....c.c..', '..c.c....c.c..'],
    codex: ['.......bbbb.....', '..bbbbbbbbbbb...', '.bbbbbbbbbbbbbb.', '.bbbbbbbbbbbbbbb', 'bbbwwbbbbbbbbbbb', 'bbbbwwbbbbbbbbbb', 'bbbbbwwbbbbbbbbb', 'bbbbwwbbbbbbbbbb', '.bbwwbbbwwwwbbb.', '.bbbbbbbbbbbbbb.', '..BBBB.BBBB.BB..'],
    antigravity: ['.....gyor.....', '....ggyoor....', '....gkyokr....', '...ttkyokvv...', '...tttaavvv...', '...aaaaaaaa...', '..aaaa..aaaa..', '..aaa....aaa..', '.aaa......aaa.', '.aa........aa.'],
    dsh: ['..........d.d.', '...dddd...ddd.', '..dddddd...d..', '.ddkddddddddd.', '.dddddddddddd.', '.wwwwwddddd...', '...wwwwdd.....'],
    cursor: ['.....ll.....', '...llllll...', '.llllllllll.', '.mmllllllnn.', '.mmmmllnnnn.', '.mkmmmnnkn..', '.mmmmmnnnnn.', '...mmmnnn...', '.....mn.....'],
    doubao: ['....pppp....', '..pppppppp..', '.pppppppppp.', 'pppkppppkppp', 'pppppkkppppp', 'pppppppppppp', '.PPPPPPPPPP.'],
    // 其他 Agent 共用一个小机器人，颜色跟着它自己的颜色走。
    other: ['.....zz.....', '.....z......', '..zzzzzzzz..', '.zzzzzzzzzz.', '.zzkzzzzkzz.', '.zzkzzzzkzz.', '.zzzzzzzzzz.', '..ZZZZZZZZ..', '..zz....zz..'],
    // 团队页的海底居民，不对应任何 Agent。
    star: ['......p......', '.....ppp.....', '.....ppp.....', '....wwpww....', '....wkpkw....', 'ppppppppppppp', '.ppppprrpppp.', '..ppppppppp..', '...ppppppp...', '...bbbbbbb...', '..bbbb.bbbb..', '..pp.....pp..'],
    captain: ['....fffff....', '...fffffff...', 'j..FFFfFFF..j', 'jj.wwkfwwk.jj', '.jjfffffffjj.', '..jFFFFFFFj..', '...fffffff...', '..bfffffffb..', '..bfffffffb..', '..bfffffffb..', '...fffffff...', '...F.....F...'],
    soda: ['...hhhhh.....', '..hhhhhhhh...', '..uuuuuuu....', '.uwwuwwuuu...', '.uwkuwkuuu.U.', '.uuuuuuuuuUU.', '.uuuwuuuuuUU.', '.uurrruuuu.U.', '..urwruuuu...', '..urrruuu....', '...uuuuu.....', '...U...U.....'],
    phone: ['...eeeee....', '..eeeeeee...', '.wwewweeeE..', '.wkewkeeeEE.', 'leeeeeeeeEE.', 'leEEEEeeeEE.', 'leeeeeeeeE..', 'eeeeeeeeee..', '..eeeeeee...', '...eeeee....', '...E...E....'],
    cheer: ['o.........o', 'oo.wwoww.oo', '.o.wkowk.o.', '.o.ooooo.o.', '..ooooooo..', '...rwwwr...', '...rrrrr...', '..gooooog..', '.ggouuuogg.', '...uuuuu...', '...C...C...'],
    scope: ['..bbbb......', '.bbbwwww....', '.bbuwkwk....', '.ouueeeekkkk', '.ouueeeekksk', '.ouuueeekkkk', '..uuuueeee..', '..uuuuuee...', '...uuuu.....', '...U..U.....'],
    coin: ['.yy.......yy.', 'yyy.yyyyy.yyy', 'yyyyiiiiiyyyy', '.y.iwwiwwi.y.', '.y.iwkiwki.y.', '...iiiiiii...', '...iirrrii...', '..qqqqqyyy...', '..qqqqyyoyy..', '..qqqqyyoyy..', '...qqqqyyy...', '...I...I.....'],
    bow: ['..pp.pp.....', '..ppPpp.....', '...eeeee....', '..eEEEeEEE..', '..eewkeewk..', '.eeeeeeeeooo', '.eeeeeerrroo', '.eeeeeeeeoo.', '..eeeeeeee..', '...eeeeee...', '...E....E...'],
    beret: ['....hhhhh....', '...hhhhhhhh..', '.yyyyyyyyyyy.', 'yyyiiiiiiiyyy', 'yyyiwwiwwiyyy', 'yyyiwkiwkiyyy', '.yyiiiiiiiyy.', '.yyiirrriiyy.', '..iddddddddi.', '...dddddddd..', '...dddddddd..', '....w....w...', '....k....k...'],
    dog: ['..xxxx.........', '.xxxxxXx.......', '.rrrrrXX.....x.', '.rkrkrXX....xx.', 'kxxxxxXX...xx..', '.xxxxxxxxxxxx..', '..nnnnxxxxxxx..', '...ngnxxxxxxx..', '...xxxxxxxxxx..', '...xx.X..xx.X..', '...xx.X..xx.X..'],
  };
  /* 哭脸：左眼、右眼在第几列，眼睛底边在第几行；后三个数是撇嘴的位置和宽度，不写就不画。 */
  const CRY = {
    claude: [4, 9, 3, 6, 4, 2], codex: [5, 11, 6, 7, 8, 2], antigravity: [5, 8, 3, 6, 4, 2], dsh: [3, 3, 3], cursor: [2, 8, 5, 5, 6, 2],
    doubao: [3, 8, 3, 5, 4, 2], other: [3, 8, 5, 5, 6, 2], star: [5, 7, 4, 6, 6, 1], captain: [5, 9, 3, 6, 5, 2], soda: [3, 6, 4, 4, 7, 1],
    phone: [2, 5, 3, 3, 5, 2], cheer: [4, 7, 2, 5, 5, 1], scope: [5, 7, 2, 6, 6, 1], coin: [5, 8, 4, 6, 5, 1], bow: [5, 9, 4, 7, 6, 1],
    beret: [5, 8, 5, 6, 6, 1], dog: [2, 4, 3],
  };
  // Codex 平时没有眼睛，哭的时候把提示符换成两只流泪的眼睛。
  const CODEX_CRY = ['.......bbbb.....', '..bbbbbbbbbbb...', '.bbbbbbbbbbbbbb.', '.bbbbbbbbbbbbbbb', 'bbbbwwwbbbwwwbbb', 'bbbbbwbbbbbwbbbb', 'bbbbbwbbbbbwbbbb', 'bbbbbbbbbbbbbbbb', '.bbbbbbbbbbbbbb.', '.bbbbbbbbbbbbbb.', '..BBBB.BBBB.BB..'];
  /* 每个 Agent 的地盘：天空三层、地面三层（边线、主色、暗部）。 */
  const TERRAIN = {
    codex: [['#A9B5F9', '#C3CDFB', '#DDE2FD'], ['#FFFDF8', '#E4E8FD', '#C9D1FB']],
    claude: [['#F3D9CC', '#F6E3D9', '#F9EDE4'], ['#EDA98F', '#D97757', '#B85C3E']],
    antigravity: [['#DCE7FB', '#E9EFFA', '#F5F5F0'], ['#8DB8FA', '#3F86F7', '#2F6AD0']],
    dsh: [['#BFE3DC', '#D3ECE6', '#E8F4EF'], ['#7CC8BB', '#2E9C8C', '#1F7A6D']],
    cursor: [['#D5D0C6', '#E1DDD4', '#EDEAE2'], ['#8B857A', '#57524A', '#3A3631']],
    doubao: [['#F6D3DF', '#F9E0E8', '#FBEDF0'], ['#F3B4C8', '#E58AA8', '#C25E80']],
    land: [['#86C3E6', '#A9D6EE', '#CFE9F2'], ['#F8EBCB', '#EAD5A8', '#D2B37A']],   // 其他页是海底
  };
  /* 海底的小东西，只摆在导航两边露出来的地方。 */
  const SEA = {
    coral: ['.r....r..', '.r.r..r.r', '.rrr..rrr', '...rr.r..', 'r...rrr..', 'rr.rr....', '.rrr.....', '..rr.....'],
    fan: ['.o.o.o.', 'oo.o.oo', '.ooooo.', '..ooo..', '...o...'],
    jelly: ['..ppp..', '.pwppp.', 'ppppppp', 'pkpppkp', 'PPPPPPP'],
    ship: ['...cccc.........', '....c...........', '....bbbbbbbb....', '...Bbbbbbkkbbc..', '.yyBbbbbkswkbcc.', 'yoyBbbbbksskbccc',
      'yoyBbbbbkSskbccc', '.yyBbbbbbkkbbcc.', '...BbbbbbbbbBc..', '....BBBBBBBB....', '....c...........', '...cccc.........'],
    star: ['..c..', 'ccccc', '.ccc.', '.c.c.'],
  };
  /* 节日装扮：from、to 是自动换上和换回的月日（含当天）。 */
  const FESTIVALS = {christmas: {from: 1218, to: 1226}};
  const XMAS = {
    sky: [['#6FA5D3', '#97C1E3', '#C6DFEF'], ['#FFFDF8', '#EAF1F8', '#BCD0E4']],
    hat: ['...rr..', '..rrrrw', '..rrrww', '.rrrrr.', 'SSSSSSS'],
    pine: ['......y......', '.....yyy.....', '......G......', '.....GGG.....', '....GGrGG....', '...GGGGGGG...', '.....GGG.....', '....GyGGG....', '...GGGGGrG...',
      '..GGGbGGGGG..', '....GGGGG....', '...GrGGGyG...', '..GGGGGGGGG..', '.GGyGGGbGGrG.', '......j......', '......j......'],
    gift: ['..y.y..', '...y...', 'rrryrrr', 'rrryrrr', 'yyyyyyy', 'rrryrrr'],
    parcel: ['.w.w.', '..w..', 'GGwGG', 'wwwww', 'GGwGG'],
    // 雪橇：前面是红鼻子的驯鹿，后面满满一车礼物。
    ship: ['...................j.j...', '...GG.yy............jj...', '..GGrGyyy...........jjj..', '..GGGryyyy...r.....jjkjj.', 'rr.GGGyyyy..rrnnnn.jjjjr.', 'rrrrrrrrrrrrrr..jjjjjjj..',
      '.rrrrrrrrrrrr..jjjjjjj...', '.RRRRRRRRRRRR...jjjjjj...', '..y......y..y...j.j.j.j..', 'yyyyyyyyyyyyy...j.j.j.j..'],
  };
  const SKY = ['#93A1F6', '#AEB9F9', '#CBD3FB', '#E6E6F3', '#F6E9DD'];
  const BAYER = [0, 8, 2, 10, 12, 4, 14, 6, 3, 11, 1, 9, 15, 7, 13, 5];
  const bayer = (x, y) => (BAYER[(y & 3) * 4 + (x & 3)] + 0.5) / 16;
  const wrap = (value, size) => ((value % size) + size) % size;
  const channels = hex => [1, 3, 5].map(at => parseInt(hex.slice(at, at + 2), 16));
  const mix = (hex, target, amount) => '#' + channels(hex).map((value, i) =>
    Math.round(value + (channels(target)[i] - value) * amount).toString(16).padStart(2, '0')).join('');

  /* 自己接入的 Agent 编号各不相同，所以编号和名字都认。 */
  function kindOf(agent) {
    const text = `${agent.id} ${agent.name || ''}`.toLowerCase();
    if (text.includes('豆包')) return 'doubao';
    return ['claude', 'codex', 'antigravity', 'dsh', 'cursor', 'doubao'].find(kind => text.includes(kind)) || 'other';
  }

  const BRAND = {claude: '#D97757', codex: '#5566E8', antigravity: '#3F86F7', dsh: '#2E9C8C', cursor: '#3A3631', doubao: '#C25E80'};
  const fontUrl = document.currentScript?.src.replace('pixel.js', 'pixel-digits.ttf');
  if (fontUrl) new FontFace('SP Pixel Digits', `url("${fontUrl}")`).load().then(font => document.fonts.add(font), () => {});

  const reduced = matchMedia('(prefers-reduced-motion: reduce)');
  const holder = document.getElementById('pixel-scene');
  const canvas = holder?.firstElementChild;
  let g = canvas?.getContext('2d');
  if (!g) return;

  let agents = new Map();
  let page = 'home';
  const visiting = {};         // 技能页和插件页各自正在看哪个 Agent
  let focused = null;          // 首页正指着的 Agent
  let focusedAt = -9;
  let share = 1;               // 指着的 Agent 用了多少比例的技能，决定飘起来的方块数
  let hopAt = -9;
  let pixel = 4;
  let side = 0;                // 导航左边露出多少格
  let width = 0, height = 0, lift = 0, nav = 17;   // nav：导航底边在第几格，画面里的东西都让到它下面
  let layers = {};
  let choice = document.documentElement.dataset.festivalChoice || 'auto', festival = '';
  let now = 0;
  const enter = {land: 1, arch: 1, sky: 1, cast: 1};
  const pointer = {x: 0, y: 0, on: false};
  const started = performance.now() - 3000;
  const clock = () => reduced.matches ? 3 : (performance.now() - started) / 1000;

  function sheet(w, h) {
    const surface = document.createElement('canvas');
    surface.width = w;
    surface.height = h;
    return surface;
  }

  function pickFestival() {
    const today = new Date(), day = (today.getMonth() + 1) * 100 + today.getDate();
    festival = FESTIVALS[choice] ? choice : choice === 'off' ? ''
      : Object.keys(FESTIVALS).find(name => day >= FESTIVALS[name].from && day <= FESTIVALS[name].to) || '';
    document.documentElement.dataset.festival = festival;
  }

  /* 帽子戴在头顶：从上往下第一段连着三格以上的地方就是头，帽檐压住它的第一行。 */
  function crown(rows) {
    for (let y = 0; y < rows.length; y++) {
      const [head] = [...rows[y].matchAll(/[^.]{3,}/g)].sort((a, b) => b[0].length - a[0].length);
      if (head) return [Math.round(head.index + head[0].length / 2 - 3.5), y - 4];
    }
    return [0, -4];
  }

  function put(target, agent, x, y, {scale = 1, flip = false} = {}) {
    const rows = SPRITES[agent.kind];
    rows.forEach((row, j) => [...row].forEach((key, i) => {
      if (key === '.') return;
      target.fillStyle = key === 'z' ? agent.color : key === 'Z' ? mix(agent.color, '#25221E', 0.3) : PALETTE[key];
      target.fillRect(x + i * scale, y + (flip ? rows.length - 1 - j : j) * scale, scale, scale);
    }));
  }

  /* 卡片左边的底板：各用自己的材质。 */
  function tile(agent) {
    const surface = sheet(28, 42);
    const t = surface.getContext('2d');
    for (let y = 0; y < 42; y++) for (let x = 0; x < 28; x++) {
      const b = bayer(x, y);
      t.fillStyle = agent.kind === 'claude'
        ? (y > 27 + Math.round(Math.sin(x / 6) * 1.5) ? (b < (y - 27) / 22 ? '#E9A78E' : '#F0C2AF') : '#F7E6DC')
        : agent.kind === 'antigravity' ? '#EEF1F0'
          : b < 1 - y / 34 ? mix(agent.color, '#FFFDF8', 0.62) : mix(agent.color, '#FFFDF8', 0.84);
      t.fillRect(x, y, 1, 1);
    }
    if (agent.kind === 'antigravity') {
      for (const [x, y, key] of [[4, 5, 'g'], [22, 7, 'r'], [13, 4, 'y'], [3, 20, 't'], [24, 24, 'v'], [7, 35, 'a'], [19, 37, 'o'], [24, 14, 'a'], [13, 33, 't']]) {
        t.fillStyle = PALETTE[key];
        t.fillRect(x, y, 1, 1);
      }
    }
    return surface;
  }

  /* 小人和底板写成样式变量，页面上凡是带 Agent 编号的地方都能直接用。 */
  const style = document.head.appendChild(document.createElement('style'));
  const ATTRIBUTES = ['agent', 'home-agent', 'pick-agent', 'plugin-agent', 'pet'];
  const cap = sheet(7, 5);
  XMAS.hat.forEach((row, y) => [...row].forEach((key, x) => {
    if (key === '.') return;
    cap.getContext('2d').fillStyle = PALETTE[key];
    cap.getContext('2d').fillRect(x, y, 1, 1);
  }));
  const hatUrl = cap.toDataURL();
  function weep(agent) {
    const rows = SPRITES[agent.kind], [, , , x, y, wide] = CRY[agent.kind];
    const face = sheet(rows[0].length, rows.length), ink = face.getContext('2d');
    put(ink, agent, 0, 0);
    const dot = (at, row, color) => { ink.fillStyle = color; ink.fillRect(at, row, 1, 1); };
    if (agent.kind === 'codex') CODEX_CRY.forEach((row, j) => [...row].forEach((key, i) => { if (key !== '.') dot(i, j, PALETTE[key]); }));
    if (wide) {
      const color = agent.kind === 'codex' ? PALETTE.w : PALETTE.k;
      for (let i = 0; i < wide; i++) dot(x + i, y, color);
      dot(x - 1, y + 1, color);
      dot(x + wide, y + 1, color);
    }
    return face;
  }

  function setAgents(list) {
    const next = list.map(agent => ({...agent, kind: kindOf(agent)}));
    if (next.length === agents.size && next.every(agent => agents.get(agent.id)?.color === agent.color)) return;
    agents = new Map(next.map(agent => [agent.id, agent]));
    style.textContent = [...next, ...RESIDENTS].map(agent => {
      const rows = SPRITES[agent.kind], [hatX, hatY] = crown(rows);
      const figure = sheet(rows[0].length, rows.length);
      put(figure.getContext('2d'), agent, 0, 0);
      const id = CSS.escape(agent.id), cry = weep(agent), [eyeA, eyeB, eyeY] = CRY[agent.kind];
      return `:is(${ATTRIBUTES.map(name => `[data-${name}="${id}"]`).join(',')}){--sprite:url(${figure.toDataURL()});--sprite-w:${rows[0].length};--sprite-h:${rows.length};--hat-x:${hatX};--hat-y:${hatY};--cry:url(${cry.toDataURL()});--eye-x:${eyeA};--eye-y:${eyeY};--eye-gap:${eyeB - eyeA};${agent.color ? `--tile:url(${tile(agent).toDataURL()})` : ''}}`;
    }).join('\n') + `\n:root{--hat:url(${hatUrl})}`;
    paint();
    settlePets();
  }

  /* 首页的地面起伏；整块地贴着风景底边，窗口矮时先收天空。 */
  const ground = x => Math.round(84 + Math.sin(x / 31) * 3 + Math.sin(x / 13 + 1) * 1.5);
  const keepBelowNav = (y, gap) => Math.max(y, nav + gap - lift);
  /* 拱门立在画面正中，Claude 站在门里，另外两位飘在两边；位置都跟着拱门走，窗口多宽都是一组。 */
  const middle = () => Math.round(width * (width < 340 ? 0.55 : 0.5));
  const low = () => lift < -28;   // 窗口矮，拱门跟着变小，Claude 就站到门外
  const spot = {
    arch: middle,
    claude: () => middle() - (low() ? 43 : 7),
    codex: () => middle() - (low() ? 62 : 56),
    antigravity: () => middle() + 42,
    guest: () => Math.min(width - 18, middle() + 66),   // 右边空，光圈不会压到左边的字
  };

  const clouds = {};
  function cloud(x, y, size) {
    if (!clouds[size]) {
      const surface = clouds[size] = sheet(48, 30);
      const t = surface.getContext('2d');
      for (const [dx, dy, r] of [[0, 0, 5], [7, -3, 7], [15, -1, 6], [21, 1, 4]]) {
        for (let j = -r; j <= r; j++) for (let i = -r; i <= r; i++) {
          if (i * i + j * j > r * r + 1 || dy + j >= 4) continue;
          const X = Math.round(10 + (dx + i) * size), Y = Math.round(14 + (dy + j) * size);
          t.fillStyle = dy + j > 1 && bayer(X, Y) < 0.5 ? '#C9D1FB' : '#FFFDF8';
          t.fillRect(X, Y, Math.ceil(size), Math.ceil(size));
        }
      }
    }
    g.drawImage(clouds[size], Math.round(x) - 10, Math.round(y) - 14);
  }

  function flower(x, y) {
    g.fillStyle = '#FFFDF8';
    for (const [i, j] of [[0, 0], [-1, -1], [1, -1], [-1, 1], [1, 1], [0, -2], [0, 2], [-2, 0], [2, 0]]) g.fillRect(x + i, y + j, 1, 1);
    g.fillStyle = '#B85C3E';
    g.fillRect(x, y, 1, 1);
  }

  /* 不动的图层只画一次；开场还在动的时候照实重画。 */
  function layer(name, shift, draw) {
    if (Math.min(enter.land, enter.arch, enter.sky) < 1) { draw(); return; }
    if (!layers[name]) {
      const surface = sheet(width, height);
      const live = g;
      g = surface.getContext('2d');
      g.setTransform(1, 0, 0, 1, 0, shift);
      draw();
      g = live;
      layers[name] = surface;
    }
    g.drawImage(layers[name], 0, -shift);
  }

  function drawSky(colors, depth) {
    for (let y = 0; y < height; y++) {
      const place = Math.min(y / depth, 0.999) * (colors.length - 1);
      const base = Math.floor(place);
      for (let x = 0; x < width; x++) {
        g.fillStyle = colors[base + (place - base > bayer(x, y) ? 1 : 0)];
        g.fillRect(x, y, 1, 1);
      }
    }
  }

  function drawFar() {
    const sunX = Math.min(width - 20, middle() + 104), sunY = nav + 15 - lift + Math.round((1 - enter.sky) * 30);
    for (let y = -14; y <= 14; y++) for (let x = -14; x <= 14; x++) {
      const d = Math.hypot(x, y);
      if (d >= 8.5 && !(d < 14 && (14 - d) / 9 > bayer(x + 400, y + 400))) continue;
      g.fillStyle = d < 8.5 ? '#FFF3D0' : '#FBE3C4';
      g.fillRect(sunX + x, sunY + y, 1, 1);
    }
    for (let x = 0; x < width; x++) {
      const top = Math.round(75 + Math.sin(x / 38 + 2) * 5 + Math.sin(x / 15) * 1.5) + Math.round((1 - enter.land) * 30);
      for (let y = top; y < 92; y++) {
        g.fillStyle = bayer(x, y) < (y - top) / 22 ? '#EDBFAB' : '#E5C9CB';
        g.fillRect(x, y, 1, 1);
      }
    }
  }

  function archColor(v, u) {
    if (v > 0.5) return 'a';
    if (v > 0.34) return u < 0 ? 't' : 'v';
    return u < -0.22 ? 'g' : u < 0.02 ? 'y' : u < 0.24 ? 'o' : 'r';
  }

  function drawArch() {
    const center = spot.arch(), top = keepBelowNav(22, 4), base = 88;
    const ratio = Math.max(0.6, (base - top) / 64), spread = (width < 200 ? 26 : 34) * ratio;
    for (let x = -Math.round(spread * 1.75); x <= spread * 1.75; x++) {
      const outer = base - (base - top) * Math.exp(-((x / spread) ** 2) * 1.5);
      const inner = base + 6 - (base - top - 22 * ratio) * Math.exp(-((x / (spread * 0.74)) ** 2) * 1.5);
      for (let y = Math.round(outer); y < Math.min(inner, base + 6); y++) {
        const b = bayer(x + 400, y) - 0.5;
        if (1 - (y - top) / (base + 6 - top) >= enter.arch * 1.3 - b * 0.3 - 0.15) continue;
        g.fillStyle = PALETTE[archColor((y - top) / (base - top) + b * 0.22, x / spread + b * 0.3)];
        g.fillRect(center + x, y, 1, 1);
      }
    }
  }

  function drawGround() {
    for (let x = 0; x < width; x++) {
      const top = ground(x) + Math.round((1 - enter.land) * 20);
      for (let y = top; y < 100; y++) {
        const d = y - top;
        g.fillStyle = festival === 'christmas' && d < 3 + Math.round(Math.sin(x / 5) + Math.sin(x / 11)) ? (d < 2 ? '#FFFDF8' : '#D5E1EE') : d < 1 ? '#EDA98F' : bayer(x, y) < (d - 3) / 16 ? '#B85C3E' : '#D97757';
        g.fillRect(x, y, 1, 1);
      }
    }
    if (festival === 'christmas') {
      const down = Math.round((1 - enter.land) * 24);
      const copy = (marker()?.getBoundingClientRect().left || 0) / pixel;
      const clear = at => width * at < copy - 8 || width * at > copy + 76;   // 不摆在左边的数字和按钮后面
      for (const at of (width < 200 ? [0.04, 0.9] : [0.05, 0.36, 0.86, 0.95]).filter(clear)) stamp(XMAS.pine, width * at - 6, ground(Math.round(width * at)) - 15 + down);
      for (const at of [0.31, 0.72].filter(clear)) { stamp(XMAS.gift, width * at, ground(Math.round(width * at)) - 5 + down); stamp(XMAS.parcel, width * at + 9, ground(Math.round(width * at) + 11) - 4 + down); }
      return;
    }
    for (let x = 9; x < width; x += 37) flower(x, ground(x) - 3 + Math.round((1 - enter.land) * 24));
  }

  const agentOf = kind => [...agents.values()].find(agent => agent.kind === kind);
  const jump = agent => {
    if (!agent || !focused || focused.id !== agent.id) return 0;
    const d = now - focusedAt;
    return d > 1.2 ? 0 : Math.round(Math.abs(Math.sin(d / 0.4 * Math.PI)) * 9 * (1 - d / 1.4));
  };

  /* 三位主角常在画面里；其他 Agent 被指到时才从地里跳出来。 */
  function place(agent) {
    if (agent.kind === 'claude' && agentOf('claude') === agent) return [spot.claude() + 7, 76];
    if (agent.kind === 'codex' && agentOf('codex') === agent) return [spot.codex() + 8, keepBelowNav(38, 7) + 5];
    if (agent.kind === 'antigravity' && agentOf('antigravity') === agent) return [spot.antigravity() + 7, keepBelowNav(46, 8) + 5];
    return [spot.guest() + 6, 76, true];
  }

  function drawGlow() {
    if (!pointer.on && !focused) return;
    const radius = focused ? 30 : 20;
    const [cx, cy] = focused ? place(focused) : [Math.round(pointer.x), Math.round(pointer.y) - lift];
    const color = focused ? focused.color : '#FFFDF8';
    for (let y = Math.max(-lift, cy - radius); y < Math.min(100, cy + radius); y++) for (let x = cx - radius; x < cx + radius; x++) {
      const d = Math.hypot(x - cx, y - cy) / radius, b = bayer(x + 400, y);
      const core = focused && d < 0.48;
      if (core ? 1.5 - d * 2 <= b : d >= 1 || (1 - d) * (focused ? 0.9 : 0.62) <= b) continue;
      g.fillStyle = core ? '#FFFDF8' : color;
      g.fillRect(x, y, 1, 1);
    }
  }

  function block(x, y, size, color) {
    g.fillStyle = color;
    g.fillRect(x, y, size, size);
    g.fillStyle = '#FFFDF8';
    g.fillRect(x, y, 1, 1);
  }

  function drawHome(t) {
    g.setTransform(1, 0, 0, 1, 0, lift);
    layer('sky', lift, () => { g.setTransform(1, 0, 0, 1, 0, 0); drawSky(SKY, height * 0.8); g.setTransform(1, 0, 0, 1, 0, lift); drawFar(); });
    drawGlow();
    // 云停在没有东西的空位里，只左右轻轻晃，不飘到数字、小人和太阳前后去。
    [[-90, 34, 0.9, 340], [70, 32, 0.8, 300], [136, 40, 1.1, 340]].forEach(([dx, y, size, room], i) => {
      if (width < room) return;
      cloud(middle() + dx + Math.round(Math.sin(t / 7 + i * 2) * 4) + Math.round((1 - enter.sky) * (i % 2 ? -1 : 1) * width * 0.6),
        keepBelowNav(y, 10 + i * 3), size);
    });
    layer('arch', lift, drawArch);
    layer('ground', lift, drawGround);

    // 技能方块失重上升，穿过拱门。
    const count = focused ? Math.ceil(9 * share) : 9;
    if (enter.cast > 0.5) ['c', 'b', 'y', 't', 'r', 'v', 'a', 'g', 'o'].slice(0, count).forEach((key, i) => block(
      spot.arch() - 20 + i * 5 + Math.round(Math.sin(t / 2 + i) * 2), Math.round(82 - wrap(t * (1.6 + i % 3 * 0.5) + i * 17, Math.min(66, 80 - nav + lift))), 3,
      focused ? focused.color : PALETTE[key]));

    const drop = Math.round((1 - enter.cast) * 90);
    const claude = agentOf('claude'), codex = agentOf('codex'), anti = agentOf('antigravity');
    if (claude) {
      const x = spot.claude(), hop = Math.floor(t * 2) % 2 + jump(claude) + drop, floor = ground(x + 7);
      put(g, claude, x, floor - 9 - hop);
      if (festival === 'christmas') wearHat(claude, x, floor - 9 - hop);
      else ['b', 'y', 't'].slice(0, lift < -28 ? 1 : lift < -14 ? 2 : 3).forEach((key, i) => block(x + 5, floor - 13 - hop - i * 4, 4, PALETTE[key]));
    }
    if (codex) {
      const y = keepBelowNav(38, 7) + Math.round(Math.sin(t) * 2) - jump(codex) - drop;
      put(g, codex, spot.codex(), y);
      wearHat(codex, spot.codex(), y);
    }
    if (anti) {
      // 平时倒着飘；戴着圣诞帽就正过来。
      const y = keepBelowNav(46, 8) + Math.round(Math.sin(t * 0.8 + 2) * 4) - jump(anti) - drop;
      put(g, anti, spot.antigravity(), y, {flip: festival !== 'christmas' && focused?.id !== anti.id});
      wearHat(anti, spot.antigravity(), y);
    }
    if (festival === 'christmas') drawSnow(t, 84);
    if (focused && place(focused)[2]) {
      const x = spot.guest(), tall = SPRITES[focused.kind].length;
      put(g, focused, x, ground(x + 6) + 2 - Math.round(Math.min(1, (t - focusedAt) / 0.25) * (tall + 2)) - jump(focused));
    }
  }

  function edge(kind, x, t) {
    const base = height - 6;
    if (kind === 'codex') return base - 1 - Math.round(Math.abs(Math.sin((x + t * 2) / 9)) * 4 + Math.sin(x / 23) * 1.5);
    if (kind === 'cursor') return base - [0, 3, 1, 4, 0, 2][Math.floor(x / 12) % 6];
    if (kind === 'dsh') return base - 1 + Math.round(Math.sin(x / 6 + t * 2) * 1.2);
    if (kind === 'antigravity') return base;
    return base + Math.round(Math.sin(x / 17) * 2);
  }

  function stamp(rows, x, y, scale = 1) {
    rows.forEach((row, j) => [...row].forEach((key, i) => {
      if (key === '.') return;
      g.fillStyle = PALETTE[key];
      g.fillRect(Math.round(x) + i * scale, Math.round(y) + j * scale, scale, scale);
    }));
  }

  const wearHat = (agent, x, y, scale = 1) => {
    if (festival !== 'christmas') return;
    const [left, top] = crown(SPRITES[agent.kind]);
    stamp(XMAS.hat, x + left * scale, y + top * scale, scale);
  };

  /* 雪花从上往下慢慢飘；画面多宽就下多少，减少动态效果时停在半空。 */
  function drawSnow(t, floor) {
    g.fillStyle = '#FFFDF8';
    for (let i = 0; i < width / 7; i++) {
      const size = i % 5 ? 1 : 2;
      g.fillRect(Math.round(wrap(i * 47.3 + Math.sin(t * 0.7 + i) * 4, width)), Math.round(wrap(t * (4 + i % 4 * 1.5) + i * 31.7, floor + 4)) - 4, size, size);
    }
  }

  /* 珊瑚上的彩灯，一明一暗。 */
  function lights(x, y, spots, t) {
    spots.forEach(([i, j], at) => {
      g.fillStyle = (Math.floor(t * 1.5) + at) % 3 ? PALETTE[['y', 'a', 'G', 'w'][at % 4]] : '#FFF3D0';
      g.fillRect(Math.round(x) + i, Math.round(y) + j, 1, 1);
    });
  }

  /* 沙地后面的一层：气泡、水母、海草，还有一艘慢慢开过去的小飞船。 */
  function drawSea(t) {
    const right = width - side;
    if (side > 14) {
      // 从左边开进导航后面，歇一下再从右边开出来，不在后面磨蹭。
      const ship = festival === 'christmas' ? XMAS.ship : SEA.ship, long = ship[0].length;
      const lane = side + long, at = wrap(t * 4 + side * 0.4, lane * 2 + 24);
      if (at < lane || at > lane + 12) stamp(ship, at < lane ? at - long : right - long + at - lane - 12, Math.max(2, height - 22) + Math.sin(t));
    }
    for (const [x, pace] of side > 18 ? [[side * 0.24, 2], [side * 0.8, 3], [right + side * 0.3, 2.5], [right + side * 0.72, 2]] : []) {
      const rise = wrap(t * pace + x * 3, height), size = pace > 2 ? 1 : 2;
      g.fillStyle = '#F4FBFD';
      g.fillRect(Math.round(x + Math.sin(t + x)), Math.round(height - 6 - rise), size, size);
    }
    if (side > 14) {
      const x = right + side * 0.55 - 3, y = (festival === 'christmas' ? 7 : 4) + Math.sin(t * 0.9) * 2, sway = Math.floor(t * 2) % 2;
      stamp(SEA.jelly, x, y);
      if (festival === 'christmas') stamp(XMAS.hat, x, y - 4);
      g.fillStyle = PALETTE.p;
      for (let i = 0; i < 3; i++) for (let j = 0; j < 3; j++) g.fillRect(Math.round(x) + 1 + i * 2 + (j + sway) % 2 - (j === 2 ? 1 : 0), Math.round(y) + 5 + j, 1, 1);
    }
    for (const [x, tall] of [[side * 0.5, 9], [side * 0.5 + 4, 6], [right + side * 0.2, 7], [right + side * 0.2 + 4, 10]]) {
      if (side < 14 || festival === 'christmas') break;   // 圣诞时这里种的是圣诞树
      g.fillStyle = PALETTE.t;
      for (let j = 0; j < tall; j++) g.fillRect(Math.round(x + Math.sin(j * 0.9 + t * 1.2) * (j / tall) * 1.6), height - 5 - j, 2, 1);
    }
  }

  function drawReef(t) {
    const right = width - side, foot = x => edge('land', Math.round(x), t);
    if (side > 14) {
      stamp(SEA.coral, side * 0.2 - 4, foot(side * 0.2) - 7);
      if (festival === 'christmas') {
        lights(side * 0.2 - 4, foot(side * 0.2) - 7, [[1, 0], [6, 0], [3, 2], [8, 1], [0, 4], [5, 4], [2, 6]], t);
        stamp(XMAS.pine, side * 0.55 - 6, foot(side * 0.55) - 15);
        stamp(XMAS.pine, right + side * 0.26 - 6, foot(right + side * 0.26) - 15);
      }
      stamp(SEA.fan, right + side * 0.72, foot(right + side * 0.72 + 3) - 4);
    }
    if (side > 40) stamp(SEA.fan, side * 0.76, foot(side * 0.76 + 3) - 4);
    if (festival === 'christmas') {
      for (const at of [0.31, 0.68]) stamp(XMAS.gift, width * at, height - 7);
      for (const at of [0.33, 0.66]) stamp(XMAS.parcel, width * at, height - 6);
    } else for (const at of [0.31, 0.68]) stamp(SEA.star, width * at, height - 5);
  }

  /* 技能页、插件页站在当前 Agent 的地盘上；其他页是一条安静的海底。 */
  function drawTerrain(t) {
    g.setTransform(1, 0, 0, 1, 0, 0);
    const agent = agents.get(visiting[page]);
    const kind = agent ? agent.kind : 'land';
    const [sky, soil] = kind === 'land' && festival === 'christmas' ? XMAS.sky : TERRAIN[kind] || [[0.6, 0.72, 0.84].map(amount => mix(agent.color, '#FFFDF8', amount)), [mix(agent.color, '#FFFDF8', 0.4), agent.color, mix(agent.color, '#25221E', 0.3)]];
    layer('terrain-sky', 0, () => drawSky(sky, height * 0.76));
    if (kind === 'land') drawSea(t);
    if (kind === 'codex') cloud(width * 0.55 + Math.sin(t / 6) * 8, Math.max(26, height - 25), 0.7);
    if (kind === 'antigravity') {
      ['g', 'r', 'y', 't', 'v', 'a', 'o', 'b'].forEach((key, i) => {
        g.fillStyle = PALETTE[key];
        g.fillRect(Math.round(width * (0.4 + i * 0.06)), height - 8 - Math.round((t * 2 + i * 9) % Math.max(8, height - 29)), 2, 2);
      });
    }
    for (let x = 0; x < width; x++) {
      const top = edge(kind, x, t);
      for (let y = top; y < height; y++) {
        g.fillStyle = y === top ? soil[0] : bayer(x, y) < (y - top - 2) / 9 ? soil[2] : soil[1];
        g.fillRect(x, y, 1, 1);
      }
    }
    if (festival === 'christmas') drawSnow(t, height - 6);
    if (kind === 'land') drawReef(t);
    if (kind === 'claude') for (let x = 9; x < width; x += 29) flower(x, edge(kind, x, t) - 3);
    if (!agent) return;
    const head = document.querySelector('.page-section:not([hidden]) .agent-head');
    if (!head) return;
    const rows = SPRITES[agent.kind], wide = rows[0].length * 2;
    const x0 = Math.round((head.getBoundingClientRect().left) / pixel);
    const d = t - hopAt;
    const hop = d >= 0 && d < 0.8 ? Math.round(Math.abs(Math.sin(d / 0.4 * Math.PI)) * 5) : 0;
    const floating = kind === 'codex' || kind === 'antigravity' ? Math.round(Math.sin(t * 1.5)) : 0;
    const floor = Math.min(...Array.from({length: wide}, (_, i) => edge(kind, x0 + i, t)));
    const y0 = floor - rows.length * 2 - hop + floating + (kind === 'codex' ? 1 : kind === 'antigravity' ? -1 : 0);
    put(g, agent, x0, y0, {scale: 2});
    wearHat(agent, x0, y0, 2);
  }

  function paint() {
    if (!width || !height) return;
    now = clock();
    // 首次使用时首页只有一张引导卡，风景只剩窄窄一条，也画海底。
    if (page === 'home' && height > 44) drawHome(now); else drawTerrain(now);
  }

  /* 风景的高度跟着内容走：首页到技能总数那一块为止，技能页到 Agent 名字为止，其他页只在导航后面。 */
  const marker = () => document.querySelector(page === 'home' ? '#home-main:not([hidden]) .home-hero-copy' : `#page-${page} .agent-head:not(:empty)`);
  function measure() {
    const cell = innerWidth >= 2300 && innerHeight >= 1100 ? 6 : 4;
    const mark = marker();
    const bar = document.querySelector('.topbar').getBoundingClientRect();
    const bottom = mark?.offsetParent ? mark.getBoundingClientRect().bottom + scrollY : bar.bottom + scrollY + 28;
    const w = Math.ceil(document.documentElement.clientWidth / cell), h = Math.ceil(bottom / cell);
    const under = Math.ceil((bar.bottom + scrollY) / cell);
    side = Math.max(0, Math.floor(document.querySelector('.topbar-row').getBoundingClientRect().left / cell));
    if (w === width && h === height && cell === pixel && under === nav) return;
    nav = under;
    pixel = cell;
    width = w;
    height = h;
    lift = h - 100;
    layers = {};
    canvas.width = w;
    canvas.height = h;
    canvas.style.width = `${w * cell}px`;
    canvas.style.height = `${h * cell}px`;
    paint();
  }
  let waiting = false;
  function remeasure() {
    if (waiting) return;
    waiting = true;
    requestAnimationFrame(() => { waiting = false; measure(); });
  }
  const watcher = new ResizeObserver(remeasure);
  for (const box of [document.querySelector('.topbar'), document.querySelector('.home-hero-copy'), document.querySelector('main')]) watcher.observe(box);
  addEventListener('resize', remeasure);

  function repaint() { layers = {}; remeasure(); paint(); }

  document.addEventListener('pointermove', event => {
    if (page !== 'home') return;
    pointer.x = event.pageX / pixel;
    pointer.y = event.pageY / pixel;
    pointer.on = pointer.y < height;
  }, {passive: true});

  /* 拨开关：一颗技能方块飞向（撤下时飞离）左边的小人。 */
  document.addEventListener('click', event => {
    const button = event.target.closest?.('.switch[data-agent]:not(:disabled)');
    if (!button || reduced.matches) return;
    const agent = agents.get(button.dataset.agent);
    const home = document.querySelector(`[data-pick-agent="${CSS.escape(button.dataset.agent)}"] .swatch`);
    if (!agent || !home?.offsetParent) return;
    // 捕获阶段先于 app.js 处理，这里读到的还是拨之前的样子。
    const turnedOn = button.getAttribute('aria-checked') !== 'true';
    let from = button.getBoundingClientRect(), to = home.getBoundingClientRect();
    if (!turnedOn) [from, to] = [to, from];
    const dot = document.body.appendChild(document.createElement('i'));
    dot.className = 'pixel-fly';
    dot.style.background = agent.color;
    const middle = box => [box.left + box.width / 2 - 6, box.top + box.height / 2 - 6];
    const [x0, y0] = middle(from), [x1, y1] = middle(to);
    dot.animate(Array.from({length: 9}, (_, i) => {
      const k = i / 8;
      return {transform: `translate(${Math.round((x0 + (x1 - x0) * k) / 4) * 4}px, ${Math.round((y0 + (y1 - y0) * k - Math.sin(k * Math.PI) * 70) / 4) * 4}px)`};
    }), {duration: 380, easing: 'steps(20)'}).onfinish = () => {
      dot.remove();
      if (turnedOn) hopAt = clock();
    };
  }, true);


  /* 团队页的小宠物（海底居民和各 Agent 的小人）：在标题那一行的空地上散步，踩着下面卡片的上沿。
     指到卡片，最近的一只跑过来看；点它，它随手翻一张卡片。只看不改，点卡片仍由 app.js 处理。 */
  const RESIDENTS = [['captain', '扛桨船长'], ['star', '粉色海星'], ['soda', '汽水鱼'], ['phone', '电话鱼'], ['cheer', '欢呼鱼'], ['scope', '望远镜鱼'], ['coin', '金币姑娘'],
    ['bow', '蝴蝶结鱼'], ['beret', '贝雷帽姑娘'], ['dog', '眼镜金毛']].map(([kind, name]) => ({id: `resident-${kind}`, kind, name}));
  // 名单比空地长，船长和海星总在，其他居民每次打开换着露面。
  const crew = [...RESIDENTS.slice(0, 2), ...RESIDENTS.slice(2).map(one => [Math.random(), one]).sort((a, b) => a[0] - b[0]).map(pair => pair[1])];
  const LOOKS = {dsh: -1, dog: -1, scope: 1, bow: 1};   // 侧着画的，走路时脸朝前
  const PET_CELL = 3, PET_GAP = 14;
  const PET_CARDS = '.store-pack-strip, .doc-card, .deliverable-card, .store-card:not(.is-skeleton), .store-board-row, .store-gh-row, .store-row';
  const PET_TITLES = '.store-pack-strip-title, .doc-card-title, h3, .store-card-title, .github-card-title, .store-board-name .t, .store-row-name .t';
  const yard = document.getElementById('team-pets');
  const panel = yard?.parentElement;
  const say = yard?.appendChild(document.createElement('p'));
  // 拎在手里和扒在墙上的小宠物放这一层，不会被名单框裁掉。
  const ready = document.getElementById('team-ready');
  const walls = yard && ready.appendChild(document.createElement('div'));
  if (walls) walls.id = 'pet-walls';
  let petsOn = document.documentElement.dataset.pets !== 'off';
  let pets = [], paths = [], picked = null, quiet = 0, nosy = 0;
  if (say) { say.className = 'pet-say'; say.setAttribute('role', 'status'); }

  /* 相对名单框的位置；用排版位置算，换页动画进行到一半也不会量错。 */
  function spotIn(node) {
    let x = 0, y = 0;
    for (let at = node; at && at !== panel; at = at.offsetParent) { x += at.offsetLeft; y += at.offsetTop; }
    return {left: x, top: y, right: x + node.offsetWidth, bottom: y + node.offsetHeight};
  }
  const textEnd = node => {
    const range = document.createRange();
    range.selectNodeContents(node);
    return spotIn(node).left + range.getBoundingClientRect().width;
  };

  function findPaths() {
    paths = [];
    if (!petsOn || page !== 'team' || !panel?.offsetParent) return;
    for (const head of panel.querySelectorAll('.shelf-head, .store-all-head')) {
      if (!head.offsetParent) continue;
      const items = [...head.children].filter(item => item.offsetParent);
      const box = spotIn(head), end = items.at(-1);
      const pushed = items.length > 1 && spotIn(end).right > box.right - 8;
      let left = Math.max(...(pushed ? items.slice(0, -1) : items).map(item => spotIn(item).right));
      let floor = head.nextElementSibling;
      while (floor && (!floor.offsetHeight || floor.matches('.shelf-note'))) {
        if (floor.offsetHeight) left = Math.max(left, textEnd(floor));
        floor = floor.nextElementSibling;
      }
      if (!floor) continue;
      left += PET_GAP;
      const right = (pushed ? spotIn(end).left : box.right) - PET_GAP;
      // 太窄走不开，就不放。
      if (right - left >= 180) paths.push({left, right, floor: spotIn(floor).top, shelf: head.parentElement});
    }
  }

  function settlePets() {
    if (!yard) return;
    findPaths();
    const stars = ['claude', 'codex', 'antigravity'].map(agentOf).filter(Boolean);
    const team = [...stars, ...[...agents.values()].filter(agent => !stars.includes(agent))];
    // 两位居民配一个 Agent 小人，混着站。
    const line = [];
    for (let i = 0; i < Math.max(crew.length / 2, team.length); i++) line.push(...crew.slice(i * 2, i * 2 + 2), ...team.slice(i, i + 1));
    if (line.map(agent => agent.id).join('|') !== pets.map(pet => pet.agent.id).join('|')) {
      for (const pet of pets) pet.node.remove();
      pets = line.map(agent => {
        const node = document.createElement('button');
        node.type = 'button';
        node.className = 'pet';
        node.dataset.pet = agent.id;
        node.setAttribute('aria-label', `让 ${agent.name || agent.id} 随手翻一张`);
        yard.append(node);
        return {agent, node, wide: SPRITES[agent.kind][0].length * PET_CELL, x: null, goal: null, path: null, fast: false, rest: 0, hop: -9, air: null, wall: null, cross: 0};
      });
    }
    let next = 0;
    paths.forEach((path, at) => {
      const room = Math.min(at ? 5 : 6, Math.floor((path.right - path.left) / 100));
      const group = pets.slice(next, next + room);
      next += room;
      group.forEach((pet, i) => {
        const home = path.left + (path.right - path.left) * (i + 0.5) / group.length - pet.wide / 2;
        if (pet.path?.shelf !== path.shelf || pet.x === null) { pet.x = home; pet.goal = null; pet.air = null; }
        pet.path = path;
        pet.x = within(pet, pet.x);
        if (pet.goal !== null) pet.goal = within(pet, pet.goal);
      });
    });
    pets.forEach((pet, i) => {
      if (i >= next) { pet.path = null; pet.air = null; }
      if (!petsOn && pet.wall) offWall(pet);
      if (!pet.air && !pet.wall) goHome(pet);
      pet.node.hidden = !pet.path && !pet.wall;
    });
    if (picked?.card && (!petsOn || !picked.card.isConnected)) hush();
    drawPets();
  }
  const within = (pet, x) => Math.max(pet.path.left, Math.min(pet.path.right - pet.wide, x));

  function drawPets() {
    if (!panel.offsetParent) return;
    const shift = walls.firstChild ? toLayer(walls, ...corner(yard)) : null;
    for (const pet of pets) {
      if (pet.wall) { drawOnWall(pet); continue; }
      if (!pet.path) continue;
      const over = pet.node.parentElement === walls ? shift : {x: 0, y: 0};
      const t = clock(), d = t - pet.hop;
      const up = d >= 0 && d < 0.6 ? Math.round(Math.abs(Math.sin(d / 0.3 * Math.PI)) * 3) : pet.goal !== null && Math.floor(t * (pet.fast ? 12 : 6)) % 2;
      const x = Math.round((pet.air?.x ?? pet.x) / PET_CELL) * PET_CELL, floor = pet.air?.y ?? pet.path.floor;
      pet.node.style.translate = `${x + over.x}px ${floor + over.y - (pet.air ? 0 : up * PET_CELL)}px`;
      if (picked?.pet !== pet) continue;
      if (say.parentElement !== yard) yard.append(say);
      // 话写在小宠物旁边，右边放不下就换到左边。
      const room = (pet.air ? panel.clientWidth : pet.path.right) - x - pet.wide - 8, wide = say.offsetWidth;
      say.style.transform = `translate(${Math.max(0, room >= wide ? x + pet.wide + 8 : x - wide - 8)}px, ${floor - 6}px)`;
    }
  }

  function movePets(step) {
    const t = clock();
    if (picked && t > quiet) hush();
    for (const pet of pets) {
      if (!pet.path || pet.air || pet.wall) continue;
      if (pet.cross && t > pet.cross) calm(pet);
      if (pet.cross && !pet.fast && t > pet.rest && dodge(pet)) continue;
      if (picked?.pet === pet && pet.goal === null || pet.node.matches(':hover, :focus-visible') && !pet.fast) continue;
      if (pet.goal === null) {
        if (t < pet.rest || picked?.pet.path === pet.path) continue;   // 有同伴在说话就先别走过去挡着
        // 只在左右邻居之间的空地里走，不从别人身上穿过去。
        let from = pet.path.left, to = pet.path.right - pet.wide;
        for (const other of pets) {
          if (other === pet || other.wall || other.path !== pet.path) continue;
          if (other.x < pet.x) from = Math.max(from, other.x + other.wide + 10, (other.goal ?? 0) + other.wide + 10);
          else to = Math.min(to, other.x - pet.wide - 10, (other.goal ?? other.x) - pet.wide - 10);
        }
        const goal = Math.max(from, Math.min(to, pet.x + (Math.random() - 0.5) * 320));
        if (to < from || Math.abs(goal - pet.x) < 12) pet.rest = t + 0.5 + Math.random(); else pet.goal = goal;
        continue;
      }
      const left = pet.goal - pet.x, stride = (pet.fast ? 420 : 30) * step;
      if (LOOKS[pet.agent.kind]) pet.node.style.scale = left * LOOKS[pet.agent.kind] < 0 ? '-1 1' : '';
      if (Math.abs(left) > stride) { pet.x += Math.sign(left) * stride; continue; }
      pet.x = pet.goal;
      pet.goal = null;
      if (pet.fast) pet.hop = t;
      pet.rest = t + (pet.cross ? 0.15 : pet.fast ? 4 : 1 + Math.random() * 4);
      pet.fast = false;
    }
    drawPets();
  }

  /* 站定的那只（连同它说的话）占着一段，其他同伴按原来的先后往两边让。 */
  function makeRoom(pet) {
    let from = pet.goal - 12, to = pet.goal + pet.wide + 12;
    if (picked?.pet === pet) {
      const wide = say.offsetWidth + 8;
      if (pet.path.right - pet.goal - pet.wide >= wide) to += wide; else from -= wide;
    }
    const at = other => other.goal ?? other.x, need = group => group.reduce((sum, other) => sum + other.wide + 10, 0);
    const near = pets.filter(other => other !== pet && !other.wall && other.path === pet.path).sort((a, b) => at(a) - at(b));
    const left = near.filter(other => at(other) + other.wide / 2 < pet.goal + pet.wide / 2), right = near.slice(left.length);
    const spareLeft = from - pet.path.left, spareRight = pet.path.right - to;
    // 一边站不下，就让最靠近中间的换到另一边。
    while (left.length && need(left) > spareLeft && need(right) + left.at(-1).wide + 10 <= spareRight) right.unshift(left.pop());
    while (right.length && need(right) > spareRight && need(left) + right[0].wide + 10 <= spareLeft) left.push(right.shift());
    const slots = new Map();
    let edgeAt = from;
    for (const other of [...left].reverse()) { const x = Math.min(at(other), edgeAt - other.wide); slots.set(other, x); edgeAt = x - 10; }
    edgeAt = pet.path.left;
    for (const other of left) { const x = Math.max(slots.get(other), edgeAt); slots.set(other, x); edgeAt = x + other.wide + 10; }
    edgeAt = to;
    for (const other of right) { const x = Math.max(at(other), edgeAt); slots.set(other, x); edgeAt = x + other.wide + 10; }
    edgeAt = pet.path.right;
    for (const other of [...right].reverse()) { const x = Math.min(slots.get(other), edgeAt - other.wide); slots.set(other, x); edgeAt = x - 10; }
    for (const [other, x] of slots) {
      if (Math.abs(x - at(other)) < 1) continue;
      if (reduced.matches) other.x = x; else { other.goal = x; other.fast = true; }
    }
  }

  /* 跑到卡片上方；减少动态效果时直接站过去。 */
  function sendPet(pet, card) {
    const box = spotIn(card);
    pet.goal = within(pet, (box.left + box.right - pet.wide) / 2);
    pet.fast = true;
    makeRoom(pet);
    if (reduced.matches) { pet.x = pet.goal; pet.goal = null; pet.fast = false; drawPets(); }
  }

  function hush() {
    picked?.card?.classList.remove('is-picked');
    picked = null;
    say.textContent = '';
  }

  /* 拎起来砸：长按或拖动拎起，松手飞出去；落地生气，自己跳回原位，一分钟内躲着鼠标走。 */
  const SULK = 60, GRUMBLES = ['好痛！', '干嘛砸我！', '哼，不理你了', '我记住你了！'], STRUCK = ['谁砸我！', '关我什么事！', '看着点呀！'];
  const oneOf = list => list[Math.floor(Math.random() * list.length)];
  const mouse = {x: 0, y: 0, on: false};
  let hold = null, thrown = false, soaring = 0;

  /* 大屏会整体放大，屏幕上的距离要折算回排版里的距离。 */
  function toLayer(layer, x, y) {
    const box = layer.getBoundingClientRect(), zoom = box.width / layer.offsetWidth || 1;
    return {x: (x - box.left) / zoom, y: (y - box.top) / zoom};
  }
  const toYard = (x, y) => toLayer(yard, x, y);
  const corner = node => { const box = node.getBoundingClientRect(); return [box.left, box.top]; };
  function bounds() {
    const box = panel.getBoundingClientRect();
    return {top: toYard(0, Math.max(0, box.top)).y, bottom: toYard(0, Math.min(box.bottom, innerHeight)).y - 6};
  }

  /* 三道墙：目录左边、目录和名单中间、名单右边；窄屏目录在上面，只有左右两道。位置按墙那一层算。 */
  function wallSpots(wide) {
    const edge = node => { const box = node.getBoundingClientRect(); return {left: toLayer(walls, box.left, 0).x, right: toLayer(walls, box.right, 0).x}; };
    const rail = edge(document.getElementById('team-rail')), main = edge(panel.parentElement), stacked = rail.right > main.left;
    const spots = {
      left: {x: Math.max(toLayer(walls, 0, 0).x + 8, (stacked ? main : rail).left + 8 - wide), face: 1},
      right: {x: Math.min(toLayer(walls, document.documentElement.clientWidth, 0).x - 8 - wide, main.right - 8), face: -1},
    };
    if (!stacked) spots.middle = {x: (rail.right + main.left - wide) / 2, face: 1};
    return spots;
  }

  function goHome(pet) {
    if (pet.node.parentElement !== yard) yard.append(pet.node);
  }

  function offWall(pet) {
    pet.wall = null;
    pet.node.style.clipPath = pet.node.style.visibility = '';
    pet.node.classList.remove('is-cling');
    if (picked?.pet === pet) hush();
  }

  /* 目录不滚动，扒在它左边的就不动；另外两道边跟着名单一起滚，滚出名单框就看不见。 */
  function wallRange(side) {
    if (side === 'left') return {from: 0, top: 0, bottom: ready.offsetHeight};
    const top = toLayer(walls, ...corner(panel)).y;
    return {from: toLayer(walls, ...corner(yard)).y, top, bottom: top + panel.clientHeight};
  }

  /* 松手时挨着哪道墙就扒上去；同一道墙上已经有同伴，就挪到旁边空着的高度。 */
  function cling(pet, must) {
    const shift = toLayer(walls, ...corner(yard)), x = pet.air.x + shift.x, y = pet.air.y + shift.y;
    const near = Object.entries(wallSpots(pet.wide)).map(([side, spot]) => ({side, far: Math.abs(spot.x - x)})).sort((a, b) => a.far - b.far)[0];
    if (near.far > 36 && !must) return false;
    const taken = pets.filter(other => other !== pet && other.wall?.side === near.side).map(other => other.wall.y);
    const range = wallRange(near.side), top = range.top - range.from + pet.node.offsetHeight + 14, bottom = range.bottom - range.from - 6, spot = y - range.from;
    const free = [0, 1, -1, 2, -2, 3, -3, 4, -4, 5, -5].map(step => spot + step * 54)
      .find(at => at >= top && at <= bottom && taken.every(other => Math.abs(other - at) >= 53));
    pet.air = null;
    pet.wall = {side: near.side, y: free ?? Math.max(top, Math.min(bottom, spot))};
    pet.cross = 0;
    clearTimeout(pet.calming);
    pet.node.classList.remove('is-cross');
    pet.node.classList.add('is-cling');
    speak(pet, ['呜呜呜……']);
    drawPets();
    return true;
  }

  function drawOnWall(pet) {
    const {x, face} = wallSpots(pet.wide)[pet.wall.side] || wallSpots(pet.wide).left;
    const {from, top, bottom} = wallRange(pet.wall.side), tall = pet.node.offsetHeight;
    const y = from + Math.min(pet.wall.y, (pet.wall.side === 'left' ? ready.offsetHeight : panel.scrollHeight) - 6), turned = face * (LOOKS[pet.agent.kind] || 1) < 0 && LOOKS[pet.agent.kind];
    pet.node.style.scale = turned ? '-1 1' : '';
    pet.node.style.setProperty('--lean', turned ? -face : face);
    pet.node.style.translate = `${Math.round(x)}px ${Math.round(y)}px`;
    const gone = y < top || y - tall - 14 > bottom;
    pet.node.style.visibility = gone ? 'hidden' : '';
    pet.node.style.clipPath = y - tall - 20 < top || y + 24 > bottom ? `inset(${Math.round(top - y + tall)}px -40px ${Math.round(y - bottom)}px)` : '';
    if (picked?.pet !== pet) return;
    if (gone) { hush(); return; }
    if (say.parentElement !== walls) walls.append(say);
    say.style.transform = `translate(${Math.round(pet.wall.side === 'right' ? x - say.offsetWidth - 8 : x + pet.wide + 8)}px, ${Math.round(y) - 6}px)`;
  }

  function puff(pet, name) {
    const mark = yard.appendChild(document.createElement('i'));
    mark.className = name;
    mark.style.left = `${Math.round((pet.air?.x ?? pet.x) + pet.wide / 2) - 9}px`;
    mark.style.top = `${(pet.air?.y ?? pet.path.floor) - (name === 'pet-heart' ? 46 : 12)}px`;
    mark.addEventListener('animationend', () => mark.remove());
  }

  function upset(pet, words) {
    pet.cross = clock() + SULK;
    pet.node.classList.add('is-cross');
    clearTimeout(pet.calming);
    // 减少动态效果时没有动画循环，用定时器消气。
    if (reduced.matches) pet.calming = setTimeout(() => calm(pet), SULK * 1000);
    if (words) speak(pet, words);
  }

  function speak(pet, words) {
    hush();
    const mine = picked = {pet, card: null};
    quiet = clock() + 2.4;
    if (reduced.matches) setTimeout(() => { if (picked === mine) hush(); }, 2400);
    say.textContent = oneOf(words);
  }

  function calm(pet) {
    pet.cross = 0;
    pet.node.classList.remove('is-cross');
    if (!reduced.matches && pet.path) puff(pet, 'pet-heart');
  }

  function leap(pet, from, high) {
    if (from.x >= 0 && from.x <= panel.clientWidth - pet.wide) goHome(pet);
    pet.air = {mode: 'back', x: from.x, y: from.y, from, high, at: clock()};
    if (!soaring) soaring = requestAnimationFrame(soar);
  }

  /* 鼠标靠近就跑开；跑到边上没路了，从鼠标头上跳到另一边。 */
  function dodge(pet) {
    if (!mouse.on || hold) return false;
    const at = toYard(mouse.x, mouse.y), middle = pet.x + pet.wide / 2;
    if (Math.abs(at.x - middle) > 90 || at.y < pet.path.floor - 100 || at.y > pet.path.floor + 50) return false;
    const away = middle >= at.x ? 1 : -1;
    const goal = within(pet, pet.x + away * 170);
    pet.fast = true;
    if (Math.abs(goal - pet.x) >= 70) { pet.goal = goal; makeRoom(pet); return true; }
    const from = {x: pet.x, y: pet.path.floor};
    pet.goal = within(pet, at.x - away * 190 - pet.wide / 2);
    makeRoom(pet);
    pet.x = pet.goal;
    pet.goal = null;
    pet.fast = false;
    pet.rest = clock() + 0.7;
    leap(pet, from, 54);
    return true;
  }

  let soarAt = 0;
  function soar(at) {
    const step = Math.min(0.05, Math.max(0, (at - (soarAt || at)) / 1000)), t = clock();
    soarAt = at;
    for (const pet of pets) {
      const air = pet.air;
      if (!air || !pet.path) continue;
      if (air.mode === 'fly') {
        air.vy += 2600 * step;
        air.x += air.vx * step;
        air.y += air.vy * step;
        const edge = Math.max(air.min, Math.min(air.max, air.x));
        if (edge !== air.x) { air.x = edge; air.vx *= -0.5; }
        for (const other of pets) {
          if (other === pet || !other.path || other.air || other.wall || air.hit) continue;
          if (Math.abs(other.x + other.wide / 2 - air.x - pet.wide / 2) > (other.wide + pet.wide) / 2 - 8 || Math.abs(other.path.floor - air.y) > 30) continue;
          air.hit = true;
          air.vx *= -0.4;
          other.goal = null;
          other.fast = false;
          other.hop = t;
          puff(other, 'pet-bump');
          upset(other, STRUCK);
        }
        if (air.y >= air.ground) {
          air.y = air.ground;
          air.mode = 'down';
          air.at = t;
          pet.node.classList.add('is-hurt');
          puff(pet, 'pet-bump');
          upset(pet, air.hit ? null : GRUMBLES);
        }
      } else if (air.mode === 'down' && t - air.at > 1) {
        pet.node.classList.remove('is-hurt');
        leap(pet, {x: air.x, y: air.y}, 40);
      } else if (air.mode === 'back') {
        const done = Math.min(1, (t - air.at) / 0.5);
        air.x = air.from.x + (pet.x - air.from.x) * done;
        air.y = air.from.y + (pet.path.floor - air.from.y) * done - Math.sin(done * Math.PI) * air.high;
        if (done === 1) { pet.air = null; goHome(pet); }
      }
    }
    drawPets();
    const busy = pets.some(pet => pet.air && pet.air.mode !== 'held');
    soaring = busy ? requestAnimationFrame(soar) : 0;
    if (!busy) soarAt = 0;
  }

  function pickUp(event) {
    const {pet} = hold;
    hold.up = true;
    hold.trail = [];
    if (picked?.pet === pet) hush();
    if (pet.wall) offWall(pet);
    walls.append(pet.node);
    pet.goal = null;
    pet.fast = false;
    pet.node.style.scale = '';
    pet.node.classList.remove('is-hurt');
    pet.node.classList.add('is-held');
    pet.node.setPointerCapture(hold.id);
    carry(event);
  }

  function carry(event) {
    const {pet, trail} = hold, at = toYard(event.clientX, event.clientY), tall = pet.node.offsetHeight;
    const shift = toLayer(walls, ...corner(yard)), spots = wallSpots(pet.wide), min = spots.left.x - shift.x, max = spots.right.x - shift.x;
    const top = Math.max(-shift.y, toYard(0, 0).y), bottom = Math.min(ready.offsetHeight - shift.y, toYard(0, innerHeight).y) - 6;
    pet.air = {
      mode: 'held', min, max,
      x: Math.max(min, Math.min(max, at.x - pet.wide / 2)),
      y: Math.max(top + tall, Math.min(bottom, at.y + tall / 2)),
    };
    trail.push({x: pet.air.x, y: pet.air.y, at: performance.now()});
    while (trail.length > 1 && trail.at(-1).at - trail[0].at > 100) trail.shift();
    drawPets();
  }

  function letGo() {
    if (!hold) return;
    const {pet, up, trail, timer} = hold;
    clearTimeout(timer);
    hold = null;
    if (!up) return;
    thrown = true;
    pet.node.classList.remove('is-held');
    if (!pet.air) return;
    if (cling(pet, !pet.path)) return;
    if (reduced.matches) { pet.air = null; goHome(pet); upset(pet, GRUMBLES); drawPets(); return; }
    const first = trail[0], last = trail.at(-1), span = Math.max(16, performance.now() - first.at) / 1000;
    const speed = (to, from) => Math.max(-1500, Math.min(1500, (to - from) / span));
    const {x, y, min, max} = pet.air, floor = pet.path.floor;
    // 在自己那一排上面松手就落回那一排，拖到下面松手就砸到框底。
    pet.air = {mode: 'fly', x, y, min, max, vx: speed(last.x, first.x), vy: speed(last.y, first.y), ground: y <= floor + 4 ? floor : Math.max(y, bounds().bottom), hit: false};
    if (!soaring) soaring = requestAnimationFrame(soar);
  }

  function pickCard(pet) {
    const frame = panel.getBoundingClientRect(), bottom = Math.min(frame.bottom, innerHeight);
    const cards = [...pet.path.shelf.querySelectorAll(PET_CARDS)].filter(card => card.offsetParent && card.querySelector(PET_TITLES));
    const seen = cards.filter(card => {
      const box = card.getBoundingClientRect();
      return box.top >= Math.max(0, frame.top) - 4 && box.top + 60 < bottom;
    });
    let pool = seen.length ? seen : cards.slice(0, 1);
    if (pool.length > 1) pool = pool.filter(card => card !== picked?.card);
    const card = pool[Math.floor(Math.random() * pool.length)];
    pet.hop = clock();
    if (!card) return;
    hush();
    picked = {pet, card};
    quiet = clock() + 6;
    if (reduced.matches) setTimeout(() => { if (picked?.card === card) hush(); }, 6000);
    card.classList.add('is-picked');
    say.textContent = `翻到「${card.querySelector(PET_TITLES).textContent.trim()}」`;
    sendPet(pet, card);
    if (!seen.length) card.scrollIntoView({block: 'nearest'});
  }

  if (yard) {
    let queued = false;
    const resettle = () => {
      if (queued) return;
      queued = true;
      requestAnimationFrame(() => { queued = false; settlePets(); });
    };
    new MutationObserver(resettle).observe(document.getElementById('store-shelves'), {childList: true});
    const size = new ResizeObserver(resettle);
    panel.addEventListener('scroll', () => { if (pets.some(pet => pet.wall)) drawPets(); }, {passive: true});
    for (const box of [panel, document.getElementById('store-shelves'), document.getElementById('store-all')]) size.observe(box);
    for (const layer of [yard, walls]) layer.addEventListener('click', event => {
      const pet = pets.find(item => item.node === event.target.closest('.pet'));
      if (thrown) { thrown = false; return; }   // 刚砸完的那一下不算点击
      if (pet?.wall) { speak(pet, ['呜呜，放我下来', '我怕高……', '把我拖下去嘛']); drawPets(); return; }
      if (!pet?.path || pet.air) return;
      if (pet.cross) upset(pet, ['还在生气，别碰我']); else pickCard(pet);
    });
    yard.addEventListener('pointerover', event => {
      const pet = pets.find(item => item.node === event.target.closest('.pet'));
      if (!pet || reduced.matches || pet.node.contains(event.relatedTarget) || pet.air || pet.cross) return;
      pet.hop = clock();
      puff(pet, 'pet-heart');
    });
    for (const layer of [yard, walls]) layer.addEventListener('pointerdown', event => {
      const pet = pets.find(item => item.node === event.target.closest('.pet'));
      thrown = false;
      if (!pet?.path && !pet?.wall || event.button || hold) return;
      hold = {pet, id: event.pointerId, x: event.clientX, y: event.clientY, up: false, trail: []};
      hold.timer = setTimeout(() => { if (hold && !hold.up) pickUp(event); }, 220);
    });
    for (const layer of [yard, walls]) layer.addEventListener('contextmenu', event => { if (hold) event.preventDefault(); });   // 触屏长按不弹菜单
    document.addEventListener('pointermove', event => {
      Object.assign(mouse, {x: event.clientX, y: event.clientY, on: event.pointerType !== 'touch'});
      if (hold?.id !== event.pointerId) return;
      if (hold.up) carry(event);
      else if (Math.hypot(event.clientX - hold.x, event.clientY - hold.y) > 5) { clearTimeout(hold.timer); pickUp(event); }
    });
    document.documentElement.addEventListener('pointerleave', () => { mouse.on = false; });
    for (const end of ['pointerup', 'pointercancel']) document.addEventListener(end, event => { if (hold?.id === event.pointerId) letGo(); });
    panel.addEventListener('pointerover', event => {
      const card = event.target.closest?.(PET_CARDS);
      clearTimeout(nosy);
      if (!card || reduced.matches || picked || hold) return;
      // 停一下才算在看这张，鼠标只是路过时不来回跑。
      nosy = setTimeout(() => {
        if (picked || hold || !card.isConnected) return;
        const near = pets.filter(pet => pet.path?.shelf.contains(card) && !pet.air && !pet.wall && !pet.cross);
        const box = spotIn(card), center = (box.left + box.right) / 2;
        near.sort((a, b) => Math.abs(a.x - center) - Math.abs(b.x - center));
        if (near[0]) sendPet(near[0], card);
      }, 160);
    });
  }

  let last = 0;
  requestAnimationFrame(function frame(at) {
    if (!reduced.matches && at - last > 66) {
      if (page === 'team' && paths.length) movePets(Math.min(0.2, (at - last) / 1000));
      last = at;
      if (scrollY < height * pixel) paint();
    }
    requestAnimationFrame(frame);
  });
  reduced.addEventListener('change', repaint);

  globalThis.SPPixel = {
    brand: agent => BRAND[kindOf(agent)],
    agents: setAgents,
    festival(picked) {
      choice = picked;
      pickFestival();
      repaint();
    },
    pets(picked) {
      petsOn = picked === 'on';
      settlePets();
    },
    page(name) {
      page = name;
      pickFestival();   // 看板开着跨过日子，换页时跟着换
      focused = null;
      pointer.on = false;
      document.documentElement.dataset.page = name;
      repaint();
      settlePets();
    },
    terrain(where, id) {
      if (visiting[where] === id) return;
      visiting[where] = id;
      if (where !== page) return;
      hopAt = clock();
      repaint();
    },
    focus(id, part) {
      focused = agents.get(id) || null;
      focusedAt = clock();
      share = part;
      if (reduced.matches) paint();
    },
    /* 开场：天空、地面、拱门、小人依次就位，跟着首页那条时间线一起被打断。 */
    intro(timeline) {
      globalThis.gsap.ticker.lagSmoothing(0);   // 电脑忙的时候跳几帧赶上，不拖慢开场
      timeline.add(globalThis.gsap.timeline()
        .from(enter, {land: 0, duration: 0.5, ease: 'power3.out'}, 0)
        .from(enter, {sky: 0, duration: 0.7, ease: 'power2.out'}, 0)
        .from(enter, {arch: 0, duration: 0.6, ease: 'none'}, 0.15)
        .from(enter, {cast: 0, duration: 0.6, ease: 'bounce.out'}, 0.5), 0);
    },
  };
})();
