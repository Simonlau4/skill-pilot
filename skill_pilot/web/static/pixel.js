/* 看板的像素画：页头后面的风景、每个 Agent 的小人、开关拨动时飞过去的方块。
   只负责画，不读接口、不改数据；app.js 通过 SPPixel 告诉它现在是哪一页、选中了谁。
   没有加载成功时看板照常可用，只是没有风景。 */
(() => {
  const PALETTE = {
    c: '#D97757', C: '#B85C3E', b: '#5566E8', B: '#3F4EC4', w: '#FFFDF8', k: '#25221E', g: '#6FAE4E', y: '#F2B632',
    o: '#F0803C', r: '#E24B4B', t: '#36A89A', v: '#8A6BE0', a: '#3F86F7', d: '#2E9C8C', l: '#D8D3C8', m: '#8B857A',
    n: '#3A3631', p: '#E58AA8', P: '#C25E80',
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
  };
  /* 每个 Agent 的地盘：天空三层、地面三层（边线、主色、暗部）。 */
  const TERRAIN = {
    codex: [['#A9B5F9', '#C3CDFB', '#DDE2FD'], ['#FFFDF8', '#E4E8FD', '#C9D1FB']],
    claude: [['#F3D9CC', '#F6E3D9', '#F9EDE4'], ['#EDA98F', '#D97757', '#B85C3E']],
    antigravity: [['#DCE7FB', '#E9EFFA', '#F5F5F0'], ['#8DB8FA', '#3F86F7', '#2F6AD0']],
    dsh: [['#BFE3DC', '#D3ECE6', '#E8F4EF'], ['#7CC8BB', '#2E9C8C', '#1F7A6D']],
    cursor: [['#D5D0C6', '#E1DDD4', '#EDEAE2'], ['#8B857A', '#57524A', '#3A3631']],
    doubao: [['#F6D3DF', '#F9E0E8', '#FBEDF0'], ['#F3B4C8', '#E58AA8', '#C25E80']],
    land: [['#B9C3FA', '#D3DAFC', '#E9E9F4'], ['#EDA98F', '#D97757', '#B85C3E']],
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
  let width = 0, height = 0, lift = 0;
  let layers = {};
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
  const ATTRIBUTES = ['agent', 'home-agent', 'pick-agent', 'plugin-agent'];
  function setAgents(list) {
    const next = list.map(agent => ({...agent, kind: kindOf(agent)}));
    if (next.length === agents.size && next.every(agent => agents.get(agent.id)?.color === agent.color)) return;
    agents = new Map(next.map(agent => [agent.id, agent]));
    style.textContent = next.map(agent => {
      const rows = SPRITES[agent.kind];
      const figure = sheet(rows[0].length, rows.length);
      put(figure.getContext('2d'), agent, 0, 0);
      const id = CSS.escape(agent.id);
      return `:is(${ATTRIBUTES.map(name => `[data-${name}="${id}"]`).join(',')}){--sprite:url(${figure.toDataURL()});--sprite-w:${rows[0].length};--sprite-h:${rows.length};--tile:url(${tile(agent).toDataURL()})}`;
    }).join('\n');
    paint();
  }

  /* 首页的地面起伏；整块地贴着风景底边，窗口矮时先收天空。 */
  const ground = x => Math.round(84 + Math.sin(x / 31) * 3 + Math.sin(x / 13 + 1) * 1.5);
  const keepBelowNav = (y, room) => Math.max(y, room - lift);
  const spot = {
    claude: () => Math.round(width * 0.47),
    codex: () => Math.round(width * 0.56),
    arch: () => Math.round(width * 0.7),
    antigravity: () => Math.min(width - 16, Math.round(width * 0.84)),
    guest: () => Math.round(width * 0.36),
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
    const sunX = Math.round(width * 0.93), sunY = 22 - lift + Math.round((1 - enter.sky) * 30);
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
    const center = spot.arch(), top = keepBelowNav(24, 19), base = 88;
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
        g.fillStyle = d < 1 ? '#EDA98F' : bayer(x, y) < (d - 3) / 16 ? '#B85C3E' : '#D97757';
        g.fillRect(x, y, 1, 1);
      }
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
    if (agent.kind === 'codex' && agentOf('codex') === agent) return [spot.codex() + 8, keepBelowNav(34, 23) + 5];
    if (agent.kind === 'antigravity' && agentOf('antigravity') === agent) return [spot.antigravity() + 7, keepBelowNav(50, 24) + 5];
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
    [[0.36, 34, 1], [0.52, 48, 0.8], [0.9, 36, 1.1]].forEach(([x, y, size], i) => cloud(
      Math.round(wrap(width * x + t * (0.6 + i * 0.25) + 30, width + 60) - 30) + Math.round((1 - enter.sky) * (i % 2 ? -1 : 1) * width * 0.6),
      keepBelowNav(y, 26 + i * 3), size));
    layer('arch', lift, drawArch);
    layer('ground', lift, drawGround);

    // 技能方块失重上升，穿过拱门。
    const count = focused ? Math.ceil(9 * share) : 9;
    if (enter.cast > 0.5) ['c', 'b', 'y', 't', 'r', 'v', 'a', 'g', 'o'].slice(0, count).forEach((key, i) => block(
      spot.arch() - 20 + i * 5 + Math.round(Math.sin(t / 2 + i) * 2), Math.round(82 - wrap(t * (1.6 + i % 3 * 0.5) + i * 17, 66)), 3,
      focused ? focused.color : PALETTE[key]));

    const drop = Math.round((1 - enter.cast) * 90);
    const claude = agentOf('claude'), codex = agentOf('codex'), anti = agentOf('antigravity');
    if (claude) {
      const x = spot.claude(), hop = Math.floor(t * 2) % 2 + jump(claude) + drop, floor = ground(x + 7);
      put(g, claude, x, floor - 9 - hop);
      ['b', 'y', 't'].slice(0, lift < -28 ? 1 : lift < -14 ? 2 : 3).forEach((key, i) => block(x + 5, floor - 13 - hop - i * 4, 4, PALETTE[key]));
    }
    if (codex) put(g, codex, spot.codex(), keepBelowNav(34, 23) + Math.round(Math.sin(t) * 2) - jump(codex) - drop);
    if (anti) put(g, anti, spot.antigravity(), keepBelowNav(50, 24) + Math.round(Math.sin(t * 0.8 + 2) * 4) - jump(anti) - drop, {flip: focused?.id !== anti.id});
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

  /* 技能页、插件页站在当前 Agent 的地盘上；其他页是一条安静的天际线。 */
  function drawTerrain(t) {
    g.setTransform(1, 0, 0, 1, 0, 0);
    const agent = agents.get(visiting[page]);
    const kind = agent ? agent.kind : 'land';
    const [sky, soil] = TERRAIN[kind] || [[0.6, 0.72, 0.84].map(amount => mix(agent.color, '#FFFDF8', amount)), [mix(agent.color, '#FFFDF8', 0.4), agent.color, mix(agent.color, '#25221E', 0.3)]];
    layer('terrain-sky', 0, () => drawSky(sky, height * 0.76));
    if (kind === 'codex' || kind === 'land') cloud(width * 0.55 + Math.sin(t / 6) * 8, Math.max(26, height - 25), 0.7);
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
    if (kind === 'claude' || kind === 'land') for (let x = 9; x < width; x += 29) flower(x, edge(kind, x, t) - 3);
    if (!agent) return;
    const head = document.querySelector('.page-section:not([hidden]) .agent-head');
    if (!head) return;
    const rows = SPRITES[agent.kind], wide = rows[0].length * 2;
    const x0 = Math.round((head.getBoundingClientRect().left) / pixel);
    const d = t - hopAt;
    const hop = d >= 0 && d < 0.8 ? Math.round(Math.abs(Math.sin(d / 0.4 * Math.PI)) * 5) : 0;
    const floating = kind === 'codex' || kind === 'antigravity' ? Math.round(Math.sin(t * 1.5)) : 0;
    const floor = Math.min(...Array.from({length: wide}, (_, i) => edge(kind, x0 + i, t)));
    put(g, agent, x0, floor - rows.length * 2 - hop + floating + (kind === 'codex' ? 1 : kind === 'antigravity' ? -1 : 0), {scale: 2});
  }

  function paint() {
    if (!width || !height) return;
    now = clock();
    // 首次使用时首页只有一张引导卡，风景只剩窄窄一条，也画天际线。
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
    if (w === width && h === height && cell === pixel) return;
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

  let last = 0;
  requestAnimationFrame(function frame(at) {
    if (!reduced.matches && at - last > 66 && scrollY < height * pixel) { last = at; paint(); }
    requestAnimationFrame(frame);
  });
  reduced.addEventListener('change', repaint);

  globalThis.SPPixel = {
    brand: agent => BRAND[kindOf(agent)],
    agents: setAgents,
    page(name) {
      page = name;
      focused = null;
      pointer.on = false;
      document.documentElement.dataset.page = name;
      repaint();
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
