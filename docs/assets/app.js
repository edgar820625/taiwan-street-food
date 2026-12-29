/* 台灣小吃誌：網站共用程式
 * 沒設定 API 時，所有搜尋都在瀏覽器裡用規則式完成（與 tsfe/nlqa.py、tsfe/search.py 同一套邏輯）。
 * 在「設定」填入 API 網址（python -m tsfe api）後，搜尋、外觀相似與食譜內容改由後端的 CLIP 模型提供。
 */
(function () {
  'use strict';
  const T = {};
  window.TSF = T;

  /* ---------------- 共用小工具 ---------------- */
  const $ = (s, el = document) => el.querySelector(s);
  const esc = (s) => String(s ?? '').replace(/[&<>"']/g, (c) => ({ '&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;', "'": '&#39;' }[c]));
  T.$ = $; T.esc = esc;

  const FULL = /[！-～]/g;
  // 常見食材的簡體字轉正體（和 tsfe/lexicon.py 的 VARIANTS 一致）
  const SIMP = '鸡猪鱼虾鸭鹅汤鲜酱卤饭萝丝笋姜麦盐贝蛎鲍鳗鱿蚝鳕鲑鲈鳝蛏莲荞芦苋莴苹柠凤龙枣黄绿红乌腊肠蚬鲨鲔鳞饺馄饨团烧炖凉浓锅条粮饼绞块头钱鸽蛳鳅蚂虫鲫鲤苏诺带叶茧软丽', TRAD = '雞豬魚蝦鴨鵝湯鮮醬滷飯蘿絲筍薑麥鹽貝蠣鮑鰻魷蠔鱈鮭鱸鱔蟶蓮蕎蘆莧萵蘋檸鳳龍棗黃綠紅烏臘腸蜆鯊鮪鱗餃餛飩糰燒燉涼濃鍋條糧餅絞塊頭錢鴿螄鰍螞蟲鯽鯉蘇諾帶葉繭軟麗';
  const SIMP_RE = new RegExp('[' + SIMP + '葱麪麫鷄蝨塩]', 'g'), SIMP_MAP = Object.fromEntries([...SIMP].map((c, i) => [c, TRAD[i]]).concat([['葱', '蔥'], ['麪', '麵'], ['麫', '麵'], ['鷄', '雞'], ['蝨', '虱'], ['塩', '鹽']]));
  T.norm = (s) => String(s || '').replace(FULL, (c) => String.fromCharCode(c.charCodeAt(0) - 0xFEE0)).replace(/　|\s+/g, '').replace(/臺/g, '台').replace(SIMP_RE, (c) => SIMP_MAP[c]);

  /* ---------------- 設定（API 網址） ---------------- */
  T.api = () => { try { return (localStorage.getItem('tsfe_api') || '').replace(/\/$/, ''); } catch (e) { return ''; } };
  T.setApi = (u) => { try { u ? localStorage.setItem('tsfe_api', u) : localStorage.removeItem('tsfe_api'); } catch (e) {} };

  /* ---------------- 介面風格（B 預設，G 為夜市霓虹） ---------------- */
  T.theme = () => (document.documentElement.dataset.theme === 'g' ? 'g' : 'b');
  T.setTheme = (t) => { t = t === 'g' ? 'g' : 'b'; document.documentElement.dataset.theme = t; try { localStorage.setItem('tsfe_theme', t); } catch (e) {} };
  if (!document.documentElement.dataset.theme) document.documentElement.dataset.theme = (() => { try { return localStorage.getItem('tsfe_theme') === 'g' ? 'g' : 'b'; } catch (e) { return 'b'; } })();

  /* ---------------- 我的廚房（慣用廚具、常備食材，只存在這台瀏覽器） ---------------- */
  const KITCHEN_KEY = 'tsfe_kitchen';
  T.kitchen = () => {
    try {
      const k = JSON.parse(localStorage.getItem(KITCHEN_KEY) || '{}');
      return { equipment: Array.isArray(k.equipment) ? k.equipment.map(String) : [], pantry: Array.isArray(k.pantry) ? k.pantry.map(String) : [] };
    } catch (e) { return { equipment: [], pantry: [] }; }
  };
  T.setKitchen = (k) => { try { localStorage.setItem(KITCHEN_KEY, JSON.stringify({ equipment: k.equipment || [], pantry: k.pantry || [] })); return true; } catch (e) { return false; } };

  /* ---------------- 圖示（食材線稿，自繪） ---------------- */
  const D = {
    garlic: '<path d="M24 8c-2 4-10 8-10 18a10 10 0 0 0 20 0c0-10-8-14-10-18z"/><path d="M24 16v20M19 22c1.5 6 1.5 10 0 14M29 22c-1.5 6-1.5 10 0 14"/>',
    chili: '<path d="M9 35c9 2 23-5 27-19"/><path d="M9 35c6-6 14-12 22-22"/><path d="M33 14c1-3 3-5 6-5"/>',
    scallion: '<path d="M12 42 28 6M17 42 35 9M12 42h6"/><path d="M22 20l6-3"/>',
    egg: '<ellipse cx="24" cy="26" rx="11" ry="14"/>',
    shrimp: '<path d="M34 14c-10-4-22 4-20 16 2 8 10 10 16 6"/><path d="M14 30l-6 6M14 30l-7 1M34 14l5-7M34 14l8-2"/><path d="M20 20l4 4M18 26l5 2"/>',
    clam: '<path d="M8 30c4-15 28-15 32 0z"/><path d="M14 30 24 15 34 30M24 15v15"/>',
    anise: '<path d="M24 6l3 13 13-3-10 9 10 9-13-3-3 13-3-13-13 3 10-9-10-9 13 3z"/><circle cx="24" cy="25" r="2"/>',
    basil: '<path d="M10 38C10 18 26 10 40 10c0 14-8 30-30 28z"/><path d="M10 38 31 17"/>',
    mushroom: '<path d="M8 24a16 12 0 0 1 32 0z"/><path d="M20 24v14h8V24"/>',
    lemon: '<circle cx="24" cy="24" r="13"/><circle cx="24" cy="24" r="9"/><path d="M24 15v18M15 24h18M18 18l12 12M30 18 18 30"/>',
  };
  const DK = Object.keys(D);
  const COLORS = ['#FF4F8B', '#36E2D6', '#FFC94A'];
  T.icon = (i, cls = 'icon') => `<svg class="${cls}" viewBox="0 0 48 48" fill="none" stroke="${COLORS[i % 3]}" stroke-width="2.4" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true">${D[DK[i % DK.length]]}</svg>`;
  T.heroArt = () => {
    const pos = [[60, 50, 80, -20, 0], [1180, 40, 90, -10, 4], [150, 250, 70, 5, 5], [1230, 250, 70, 15, 7], [300, 30, 70, 20, 2], [1050, 270, 56, 0, 3], [1010, 40, 56, 20, 6], [280, 290, 56, -10, 8]];
    const g = pos.map(([x, y, s, r, k], i) => `<g transform="translate(${x} ${y}) rotate(${r} ${s / 2} ${s / 2}) scale(${s / 48})" fill="none" stroke="${COLORS[i % 3]}" stroke-width="${2.6 * 48 / s}" stroke-linecap="round" stroke-linejoin="round" style="filter:drop-shadow(0 0 6px ${COLORS[i % 3]})">${D[DK[k]]}</g>`).join('');
    return `<svg class="hero-art" viewBox="0 0 1440 380" preserveAspectRatio="xMidYMin slice" aria-hidden="true">${g}</svg>`;
  };
  T.ph = (i, label = '料理照片', no = '', img = '') =>
    `<div class="ph">${T.icon(i)}${img ? `<img src="${esc(img)}" alt="" loading="lazy" referrerpolicy="no-referrer" onerror="this.remove()">` : ''}<span>${img ? '' : esc(label)}</span>${no ? `<span class="no">${esc(no)}</span>` : ''}</div>`;

  /* ---------------- 頁首、頁尾 ---------------- */
  T.chrome = (active) => {
    const items = [['搜尋', 'index.html'], ['冰箱食材', 'fridge.html'], ['外觀相似', 'visual.html']];
    const nav = items.map(([l, h]) => `<a href="${h}"${l === active ? ' aria-current="page"' : ''}>${l}</a>`).join('');
    const head = `<div class="ticker">480 道在台灣吃得到的料理 · 多份食譜 · 每人份營養估算</div>
      <header class="mast"><div class="wrap">
        <nav class="nav" aria-label="主要分頁">${nav}</nav>
        <a class="brand" href="index.html" aria-label="台灣小吃誌 首頁"><span class="lanterns"><i></i><i></i><i></i><i></i><i></i></span>
          <b><span class="glow pink">台灣</span><span class="glow cyan">小吃</span>誌</b></a>
        <div class="mast-r"><span class="k en">TAIWANESE STREET FOOD EXPLORER</span>
          <div class="theme-sw" role="group" aria-label="介面風格"><button type="button" data-theme="b" title="方案 B 食譜雜誌">介面 B</button><button type="button" data-theme="g" title="方案 G 夜市霓虹">介面 G</button></div>
          <button type="button" class="settings-btn${T.api() ? ' on' : ''}" id="settings-open">${T.api() ? 'API 已連線' : '設定'}</button></div>
      </div></header>`;
    document.body.insertAdjacentHTML('afterbegin', head);
    document.body.insertAdjacentHTML('beforeend', `<footer><div class="wrap">台灣小吃多模態搜尋系統（課程專題）· 料理清單與食材同義詞為自行整理 · 食譜內容版權屬原作者，介面會標示來源並連回原始頁面 ·
      <a href="https://github.com/edgar820625/taiwan-street-food">GitHub 原始碼</a></div></footer>
      <dialog id="settings"><form method="dialog">
        <h2 class="h">連接後端 API</h2>
        <p class="muted" style="font-size:14px"><b>一般使用不需要設定。</b>網站本身就能用文字、條件、食材和照片搜尋（照片用瀏覽器裡的 CLIP 模型比對），食譜、營養也都已經整理好。<br>這裡只給開發者用：在自己的電腦執行 <code>python -m tsfe api</code> 後，把網址填在這裡（例如 <code>http://localhost:8000</code>），搜尋就改由後端處理，可以用較大的 jina-clip-v2 模型。</p>
        <label class="k" for="api-url">API 網址</label>
        <input type="url" id="api-url" placeholder="http://localhost:8000" value="${esc(T.api())}">
        <p id="api-status" class="muted" style="font-size:13px;min-height:20px"></p>
        <div style="display:flex;gap:10px;justify-content:flex-end">
          <button type="button" class="ghost" id="api-test">測試連線</button>
          <button type="button" class="ghost" id="api-clear">清除</button>
          <button class="btn" id="api-save" value="save">儲存</button>
        </div></form></dialog>`);
    // 介面切換：B（食譜雜誌，預設）／G（夜市霓虹），記在這台瀏覽器
    const paintTheme = () => document.querySelectorAll('.theme-sw button').forEach((b) => b.setAttribute('aria-pressed', String(b.dataset.theme === T.theme())));
    $('.theme-sw').addEventListener('click', (e) => { const b = e.target.closest('button[data-theme]'); if (b) { T.setTheme(b.dataset.theme); paintTheme(); } });
    paintTheme();
    const dlg = $('#settings');
    $('#settings-open').addEventListener('click', () => dlg.showModal());
    $('#api-test').addEventListener('click', async () => {
      const u = $('#api-url').value.replace(/\/$/, '');
      $('#api-status').textContent = '連線中…';
      try {
        const r = await fetch(u + '/api/health');
        const j = await r.json();
        $('#api-status').textContent = `連線成功：${j.dishes} 道料理，向量${j.vectors ? '已建立' : '尚未建立'}`;
      } catch (e) { $('#api-status').textContent = '連不上，請確認 API 已啟動，且網址正確。'; }
    });
    $('#api-clear').addEventListener('click', () => { T.setApi(''); location.reload(); });
    $('#api-save').addEventListener('click', () => { T.setApi($('#api-url').value.trim()); setTimeout(() => location.reload(), 50); });
  };

  /* ---------------- 資料 ---------------- */
  let DATA = null;
  T.load = async () => {
    if (DATA) return DATA;
    const [dishes, ing, meta] = await Promise.all(['data/dishes.json', 'data/ingredients.json', 'data/meta.json'].map((u) => fetch(u, { cache: 'no-cache' }).then((r) => r.json())));
    const names = {};
    // 每份食譜的廚具：export_web.py 把名稱編成 meta.equipment 的位置字元（"01" → 平底鍋／炒鍋、湯鍋）
    const EQ = meta.equipment || [];
    dishes.forEach((d) => {
      [d.name, ...d.aliases].forEach((n) => { if (!(n in names)) names[n] = d.id; }); d.coreSet = new Set(d.core);
      d.equipSets = (d.equip || []).map((code) => [...code].map((ch) => EQ[parseInt(ch, 36)]).filter(Boolean));
    });
    const aliasKeys = Object.keys(ing.alias).sort((a, b) => b.length - a.length);
    let wiki = {};
    try { const r = await fetch('data/wiki_photos.json'); if (r.ok) wiki = await r.json(); } catch (e) { wiki = {}; }
    // 照片太少的料理另外補的自由授權照片：只用來標示出處（T.credit）
    try { const r = await fetch('data/wiki_extra.json'); if (r.ok) Object.entries(await r.json()).forEach(([k, ws]) => { if (!k.startsWith('_')) ws.forEach((w, i) => { wiki[`${k}#${i}`] = w; }); }); } catch (e) { /* 沒有也沒關係 */ }
    dishes.forEach((d) => { if (!d.photo && wiki[d.id]) d.photo = wiki[d.id].url; });
    DATA = { dishes, byId: Object.fromEntries(dishes.map((d) => [d.id, d])), ing, meta, names, aliasKeys, wiki };
    return DATA;
  };

  /* ---------------- 詞庫 ---------------- */
  const canon = (w) => {
    const a = DATA.ing.alias; w = T.norm(w);
    if (a[w]) return a[w];
    let w2 = w.replace(/^(新鮮|冷凍|去殼|去皮|切片|切絲|切丁|少許|適量)+/, '').replace(/[0-9一二三四五六七八九十半兩.]+.*$/, '');
    if (a[w2]) return a[w2];
    let best = null;
    for (const k of DATA.aliasKeys) { if (k.length >= 2 && w.includes(k)) { best = a[k]; break; } }
    return best;
  };
  const expand = (w) => { const out = new Set(); const c = canon(w); if (c) out.add(c); (DATA.ing.children[T.norm(w)] || []).forEach((x) => out.add(x)); return [...out]; };
  T.canon = canon;

  /* ---------------- 自然語言條件抽取（對應 tsfe/nlqa.py） ---------------- */
  const SOFT = ['最好', '希望', '盡量', '儘量', '適合', '大約', '大概', '偏', '可以的話'];
  const NEG_RE = /(不要|不含|不加|沒有|不吃|避開|除了|去掉|不想吃)(吃|加|放|有|含)?[ ,、]?$/;
  const STOP = ['冰箱', '料理', '一道', '一些', '什麼', '推薦', '可以做', '可以煮'];
  const CN = { 一: 1, 兩: 2, 二: 2, 三: 3, 四: 4, 五: 5, 六: 6, 七: 7, 八: 8, 九: 9, 十: 10, 半: 0.5 };
  const SCENES = [
    [/夜市/, ['炸物類', '煎餅包類', '滷味小菜類', '羹湯類', '手搖飲類'], '夜市小吃'],
    [/下午茶/, ['糕餅類', '甜品冰品類'], '下午茶'],
    [/宵夜|消夜/, ['滷味小菜類', '羹湯類', '麵食類', '炸物類', '鍋物類'], '宵夜'],
    [/下飯|配飯|配白飯/, ['台菜熱炒類', '滷味小菜類'], '下飯菜'],
    [/消暑|解暑|清涼|冰品/, ['甜品冰品類', '飲品類', '手搖飲類'], '消暑', '冰'],
    [/點心/, ['糕餅類', '粿類', '煎餅包類', '甜品冰品類'], '點心'],
    [/飲料|飲品|喝的/, ['飲品類', '手搖飲類'], '飲料'],
    [/家常菜|家常料理|便當菜|配菜/, ['台菜熱炒類', '羹湯類', '滷味小菜類'], '家常菜'],
  ];
  const CAT = { 飯: '飯類', 粥: '粥類', 麵: '麵食類', 羹: '羹湯類', 湯: '羹湯類', 火鍋: '鍋物類', 鍋: '鍋物類', 炸物: '炸物類', 小菜: '滷味小菜類', 滷味: '滷味小菜類', 熱炒: '台菜熱炒類', 粿: '粿類', 甜點: '甜品冰品類', 甜品: '甜品冰品類', 冰品: '甜品冰品類', 糕餅: '糕餅類', 糕點: '糕餅類', 飲料: '飲品類', 手搖: '手搖飲類', 早餐: '早餐類', 早午餐: '西式早午餐', 辦桌: '辦桌菜類', 國宴: '國宴菜類', 日式: '日式料理', 韓式: '韓式料理', 泰式: '東南亞料理', 越南: '東南亞料理', 川菜: '中式各地料理' };
  const REGIONS = ['台北', '新北', '基隆', '桃園', '新竹', '台中', '彰化', '南投', '雲林', '嘉義', '台南', '高雄', '屏東', '宜蘭', '花蓮', '台東', '澎湖', '金門', '馬祖', '蘭嶼', '客家', '眷村', '原住民', '清真'];
  const TEX_SYN = { 香脆: '脆', 香酥: '酥', 酥酥: '酥', 酥脆: '脆', 脆脆: '脆', QQ: 'Q彈', Q: 'Q彈', 彈牙: 'Q彈', 黏: '黏糯', 糯: '黏糯', 嫩: '滑嫩', 綿: '綿密', 嚼勁: '有嚼勁', 爆汁: '多汁', 稠: '濃稠' };
  const FLA_SYN = { 甜甜: '甜', 鹹鹹: '鹹', 酸酸: '酸', 辣辣: '辣', 麻辣: '辣', 鮮甜: '鮮', 重口味: '濃郁', 口味重: '濃郁', 重鹹: '濃郁', 清爽: '清淡', 爽口: '清淡', 不油膩: '清淡', 口味淡: '清淡' };
  // 素食（蛋奶素）：排除這些大類與葷料
  const MEAT_GROUPS = ['豬肉類', '禽肉類', '牛羊肉類', '海鮮水產', '魚漿製品'];
  const MEAT_EXTRA = ['叉燒', '培根', '火腿', '肉燥', '肉鬆', '臘腸', '貢丸', '香腸', '豬血糕', '餛飩', '豬油', '糯米腸', '蠔油', '魚露', '雞高湯', '柴魚', '扁魚', '蝦皮', '蝦米', '干貝'];
  // 廚具：和 tsfe/nlqa.py 的 EQUIP_WORDS、parse_equipment 相同
  const EQUIP_WORDS = { '平底鍋／炒鍋': '平底鍋|炒鍋|不沾鍋|炒菜鍋', 湯鍋: '湯鍋|燉鍋|鑄鐵鍋|砂鍋', 電鍋: '電鍋|電子鍋', '蒸籠／蒸鍋': '蒸籠|蒸鍋|蒸爐',
    烤箱: '小?烤箱', 氣炸鍋: '氣炸鍋|氣炸', 微波爐: '微波爐|微波', '果汁機／調理機': '果汁機|調理機|料理機', 壓力鍋: '壓力鍋|快鍋|萬用鍋',
    '攪拌機／打蛋器': '攪拌機|打蛋器', '專用機器／模具': '鬆餅機|章魚燒機|雞蛋糕機' };
  const EQUIP_NEG = '(?:沒有|沒|不用|不想用|不要用|不使用|不需要用?|不必用?|免用?|無)\\s*(?:到|開)?';
  T.parseEquipment = (t) => {
    const out = [], owned = [];
    const only = /只有([^,，。；;!！?？]*)/.exec(t);
    const oS = only ? only.index + 2 : -1, oE = only ? only.index + only[0].length : -1;
    Object.entries(EQUIP_WORDS).forEach(([eq, pat]) => {
      const m = new RegExp(pat).exec(t); if (!m) return;
      const span = [m.index, m.index + m[0].length];
      if (new RegExp(EQUIP_NEG + '(?:' + pat + ')').test(t)) out.push([{ kind: 'equip_not', value: eq, hard: true, text: '不用' + eq }, span]);
      else if (only && oS <= m.index && m.index < oE) { owned.push(eq); out.push([null, span]); }
      else if (new RegExp('(?:用|有|拿|靠)[^,，。；;]{0,8}?(?:' + pat + ')').test(t) || new RegExp('^(?:' + pat + ')(?:料理|食譜|做的|可以做的?|能做的?)?(?:什麼|甚麼)?$').test(t.replace(/[ 。.!！?？]+$/, '')))
        out.push([{ kind: 'equip', value: eq, hard: true, text: '用到' + eq }, span]);
    });
    if (owned.length) out.push([{ kind: 'equip_only', value: owned, hard: true, text: '只用' + owned.join('、') + '就做得出來' }, [oS, oE]]);
    return out;
  };
  // 食譜需要的廚具都在 owned 裡（電鍋可以代替蒸籠、壓力鍋可以代替湯鍋；tsfe/analysis.py 的 can_make_with）
  T.canMakeWith = (needed, owned) => { const sub = DATA.meta.equip_substitute || {}; return needed.every((e) => owned.includes(e) || (sub[e] || []).some((x) => owned.includes(x))); };
  // 廚具清單：資料檔（meta.json）還是舊版時，用這裡的名稱（和 tsfe/analysis.py 的 EQUIPMENT 相同）
  T.equipmentList = () => (DATA && DATA.meta.equipment) || Object.keys(EQUIP_WORDS);
  // 文字裡提到的廚具（「常備食材」欄誤填「電鍋」時用來提示）
  T.equipmentIn = (text) => Object.entries(EQUIP_WORDS).filter(([, pat]) => new RegExp('^(?:' + pat + ')$').test(T.norm(text))).map(([eq]) => eq);
  T.equipShare = (d, e) => (d.equipSets && d.equipSets.length ? d.equipSets.filter((s) => s.includes(e)).length / d.equipSets.length : 0);

  const num = (s) => { if (/^\d+(\.\d+)?$/.test(s)) return +s; if (!s) return null; if (s.includes('十')) { const [a, b] = s.split('十'); return (a ? CN[a] || 1 : 1) * 10 + (b ? CN[b] || 0 : 0); } return CN[s[0]] ?? null; };

  T.parse = (query) => {
    const M = DATA.meta, t = T.norm(query), conds = [], used = [];
    const soft = (pos) => SOFT.some((m) => t.slice(Math.max(0, pos - 8), pos).includes(m));
    const neg = (pos, s = t) => NEG_RE.test(s.slice(Math.max(0, pos - 5), pos));
    const isUsed = (i) => used.some(([s, e]) => s <= i && i < e);
    const add = (kind, value, hard, text, span) => { conds.push({ kind, value, hard, text }); if (span) used.push(span); };
    let ings = [];
    STOP.forEach((w) => { let i = -1; while ((i = t.indexOf(w, i + 1)) >= 0) used.push([i, i + w.length]); });
    Object.keys(DATA.names).sort((a, b) => b.length - a.length).forEach((n) => {
      const i = t.indexOf(T.norm(n)); if (n.length >= 2 && i >= 0 && !isUsed(i)) add('dish', DATA.names[n], false, '料理：' + n, [i, i + n.length]);
    });
    // 廚具：要比做法、分類早（「氣炸鍋」不是「炸」也不是鍋物）
    T.parseEquipment(t).forEach(([c, span]) => { if (c) conds.push(c); used.push(span); });
    // 鄉鎮地名（鹽水、關廟…）：當成所屬縣市的地區條件，不拆成食材（「鹽水」不是鹽和水）
    Object.keys(M.places || {}).sort((a, b) => b.length - a.length).forEach((pl) => {
      let i = -1;
      while ((i = t.indexOf(pl, i + 1)) >= 0) {
        // 前後接著動作時是一般詞，不是地名（「加鹽水煮」「泡鹽水」）
        if (isUsed(i) || (i > 0 && '加用泡以放倒入沾浸淋灑撒調'.includes(t[i - 1])) || '煮泡浸醃燙洗沖漬滷蒸'.includes(t[i + pl.length] || '　')) continue;
        // 地名是食材名稱的一部分時（關廟麵是一種麵條）以食材為準
        if (DATA.aliasKeys.some((a) => a.length > pl.length && a.includes(pl) && t.indexOf(a) >= 0 && t.indexOf(a) <= i && i < t.indexOf(a) + a.length)) continue;
        const county = M.places[pl];
        if (!conds.some((c) => c.kind === 'region' && c.value === county)) conds.push({ kind: 'region', value: county, hard: !soft(i), text: `地區：${county}（${pl}）` });
        used.push([i, i + pl.length]);
      }
    });
    ['海鮮', '海產', '水產', '肉類'].forEach((w) => {
      const i = t.indexOf(w); if (i < 0) return; const ng = neg(i); const names = expand(w === '肉類' ? '肉' : w);
      add(ng ? 'exclude' : 'include', names, true, (ng ? '不含' : '含') + w, [i, i + w.length]); if (!ng) ings = ings.concat(names);
    });
    let m = t.match(/台灣(料理|小吃|味|菜)/);
    if (m) add('scope', '台灣小吃', !soft(m.index), '範圍：台灣小吃', [m.index, m.index + m[0].length]);
    const reT = /(\d+|[一二兩三四五六七八九十半]+)(個)?(分鐘|小時)(內|以內|之內)?|(?:不超過|少於|低於|在)(\d+|[一二兩三四五六七八九十半]+)(分鐘|小時)/g;
    for (const x of t.matchAll(reT)) {
      const n = num(x[1] || x[5]); const unit = x[3] || x[6]; if (n == null) continue; const mins = unit === '小時' ? n * 60 : n;
      add('minutes', mins, !soft(x.index), `製作時間 ≤ ${mins} 分鐘`, [x.index, x.index + x[0].length]);
    }
    if (t.includes('快速')) add('minutes', 30, false, '製作時間 ≤ 30 分鐘', [t.indexOf('快速'), t.indexOf('快速') + 2]);
    m = t.match(/(\d+|[一二兩三四五六七八九十])(個人|人份|人吃|位|人)/);
    if (m) { const n = num(m[1]); add('servings', n, false, `約 ${n} 人份`, [m.index, m.index + m[0].length]); }   // 份數一律當軟條件：多數食譜沒寫份數
    m = t.match(/(\d+)(大卡|卡|kcal)/i);
    if (m) add('kcal', +m[1], !soft(m.index), `每人份 ≤ ${m[1]} kcal`, [m.index, m.index + m[0].length]);
    if (/低卡|低熱量|減肥|減脂/.test(t)) add('kcal', 500, false, '每人份 ≤ 500 kcal');
    // 素食（蛋奶素）：排除肉、海鮮與葷料
    { const m = t.match(/素食|吃素|素的|蔬食|全素|蛋奶素|素料理/); if (m) { add('exclude', [...new Set([...Object.keys(DATA.ing.group || {}).filter((n) => MEAT_GROUPS.includes(DATA.ing.group[n])), ...MEAT_EXTRA])], true, '素食（不含肉、海鮮）', [m.index, m.index + m[0].length]); conds.push({ kind: 'veg_main', value: [...Object.keys(DATA.ing.group || {}).filter((n) => VEG_GROUPS.includes(DATA.ing.group[n])), ...VEG_EXTRA], hard: false, text: '以蔬菜、豆製品為主' }); } }
    // 青菜、蔬菜：主要食材是蔬菜的排前面（炒高麗菜、燙地瓜葉）
    { const m = t.match(/青菜|蔬菜|時蔬|葉菜/); if (m && !conds.some((c) => c.kind === 'veg_main')) add('veg_main', Object.keys(DATA.ing.group || {}).filter((n) => ['葉菜', '芽菜'].includes(DATA.ing.parent[n]) || (!['青菜', '葉菜'].includes(m[0]) && (DATA.ing.group[n] === '菇蕈' || (DATA.ing.parent[n] === '瓜果' && !['玉米', '冬瓜'].includes(n))))), false, '以蔬菜為主', [m.index, m.index + m[0].length]); }
    // 情境詞：對應到幾個分類（軟條件），和 tsfe/nlqa.py 的 SCENES 相同
    SCENES.forEach(([re, cats, text, extra]) => {
      const m = t.match(re); if (!m || isUsed(m.index)) return;
      // 炸物點心（已講分類）、甜甜的點心（交給甜點規則）不套用「點心」情境
      if (text === '點心' && (Object.keys(CAT).some((w) => w.length > 1 && t.includes(w)) || /甜|糕餅|餅乾|餅干/.test(t))) return;
      add('category_any', cats, false, '情境：' + text, [m.index, m.index + m[0].length]);
      for (const x of t.matchAll(new RegExp(re.source, 'g'))) used.push([x.index, x.index + x[0].length]);   // 同一情境的其他關鍵詞（消暑的「冰品」）
      if (extra) conds.push({ kind: 'name_has', value: extra, hard: false, text: `名稱有「${extra}」` });
    });
    Object.entries(CAT).forEach(([w, c]) => {
      const i = t.indexOf(w); if (i < 0 || isUsed(i) || conds.some((x) => x.kind === 'category' && x.value === c)) return;
      if (conds.some((x) => x.kind === 'category_any' && x.value.includes(c))) return;   // 已經在情境裡（下午茶甜點的「甜點」）
      // 「麵」是食材名稱的一部分（關廟麵、意麵），不當成分類
      if (['湯', '麵', '飯'].includes(w) && (canon(t.slice(i, i + 2)) || DATA.aliasKeys.some((a) => a.length >= 2 && a.includes(w) && t.indexOf(a) >= 0 && t.indexOf(a) <= i && i < t.indexOf(a) + a.length))) return;
      // 湯、羹、麵、飯、粥、鍋在句尾就是要找的東西（「清淡的湯」「藥膳鍋」），當硬條件；其他位置、其他分類當軟條件
      add('category', c, ['湯', '羹', '麵', '飯', '粥'].includes(w) && i + w.length === t.replace(/[。！？!?.\s]+$/, '').length && !soft(i), '分類：' + c, [i, i + w.length]);
    });
    REGIONS.forEach((r) => { const i = t.indexOf(r); if (i >= 0 && !isUsed(i) && !conds.some((c) => c.kind === 'region' && c.value === r)) add('region', r, !soft(i), '地區：' + r, [i, i + r.length]); });
    M.methods.forEach((mth) => {
      const i = t.indexOf(mth); if (i < 0 || isUsed(i)) return; const ng = neg(i);
      add(ng ? 'method_not' : 'method', mth, ng || (!soft(i) && !t.includes('炸物')), (ng ? '不要' : '做法：') + mth, [i, i + mth.length]);
    });
    M.difficulty.forEach((d) => { const i = t.indexOf(d); if (i >= 0) add('difficulty', d, false, '難易度：' + d, [i, i + d.length]); });
    if (t.includes('新手')) add('difficulty', '簡單', false, '難易度：簡單');
    const tex = [...Object.entries(TEX_SYN), ...M.textures.map((x) => [x, x])].sort((a, b) => b[0].length - a[0].length);
    tex.forEach(([w, tag]) => { const i = t.indexOf(w); if (i >= 0 && !isUsed(i) && !conds.some((c) => c.kind === 'texture' && c.value === tag)) add('texture', tag, false, '口感：' + tag, [i, i + w.length]); });
    if (t.includes('麻辣') && !conds.some((c) => c.kind === 'flavor' && c.value === '麻')) conds.push({ kind: 'flavor', value: '麻', hard: false, text: '風味：麻' });
    const fla = [...Object.entries(FLA_SYN), ...[...M.flavors, ...M.intensity, ...M.aromas].map((x) => [x, x])].sort((a, b) => b[0].length - a[0].length);
    fla.forEach(([w, tag]) => {
      const i = t.indexOf(w); if (i < 0 || isUsed(i)) return;
      const kind = M.intensity.includes(tag) ? 'intensity' : M.aromas.includes(tag) ? 'aroma' : 'flavor';
      if (conds.some((c) => (c.kind === kind || c.kind === kind + '_not') && c.value === tag)) return;
      const ng = neg(i); add(kind + (ng ? '_not' : ''), tag, ng, ng ? '不要' + tag : (kind === 'intensity' ? tag : '風味：' + tag), [i, i + w.length]);
    });
    // 「米製、米做的、米食」：所有米（白米、糯米、在來米…），不是只有白米
    { const m = t.match(/米製|米做|米食|米類/); if (m && !isUsed(m.index)) add('include', [...new Set(['米', ...(DATA.ing.children['米'] || [])])], false, '含 米（各種米）', [m.index, m.index + m[0].length]); }
    // 食材
    const masked = [...t].map((ch, i) => (isUsed(i) ? ' ' : ch)).join('');
    const hits = [];
    DATA.aliasKeys.forEach((a) => {
      let i = -1; while ((i = masked.indexOf(a, i + 1)) >= 0) { const s = i, e = i + a.length; if (!hits.some((h) => h.s < e && s < h.e)) hits.push({ s, e, c: DATA.ing.alias[a] }); }
    });
    const seen = new Set();
    hits.sort((a, b) => a.s - b.s).forEach((h) => {
      if (seen.has(h.c)) return; seen.add(h.c);
      const ng = neg(h.s, masked); const names = [...new Set([h.c, ...(DATA.ing.children[h.c] || [])])];
      add(ng ? 'exclude' : 'include', names, !soft(h.s), (ng ? '不含 ' : '含 ') + h.c, [h.s, h.e]); if (!ng) ings = ings.concat(names);
    });
    // 想吃甜的、點心、餅乾，又沒提到正餐（飯、麵、肉…）時，偏向甜點與糕餅；「甜湯」偏向甜品
    const SWEET_SNACK = ['甜點', '點心', '零食', '下午茶', '甜食', '糕點', '小點'];
    const wantsSweet = conds.some((c) => c.kind === 'flavor' && c.value === '甜') || SWEET_SNACK.some((w) => t.includes(w)) || /餅乾|餅干/.test(t);
    const savory = /飯|麵|粥|羹|肉|鍋|菜|海鮮|雞|豬|牛|魚|蝦/.test(t.replace(/菜脯|甜不辣/g, ''));
    // 已經明講了別的分類（「炸物點心」的炸物）：「點心」只是泛稱，不改成甜點，也不另外算成糕餅類
    const otherCat = conds.some((c) => c.kind === 'category' && !['糕餅類', '甜品冰品類'].includes(c.value));
    if (otherCat && t.includes('點心') && !t.includes('糕餅')) for (let k = conds.length - 1; k >= 0; k--) if (conds[k].kind === 'category' && conds[k].value === '糕餅類' && !conds[k].hard) conds.splice(k, 1);
    if (wantsSweet && !savory && !otherCat && !conds.some((c) => ['include', 'dish', 'category_any'].includes(c.kind))) {
      const pref = /餅乾|餅干/.test(t) ? ['糕餅類'] : t.includes('湯') ? ['甜品冰品類'] : ['糕餅類', '甜品冰品類'];
      for (let k = conds.length - 1; k >= 0; k--) if (conds[k].kind === 'category' && !conds[k].hard) conds.splice(k, 1);
      conds.push({ kind: 'category_any', value: pref, hard: false, text: pref.length > 1 ? '偏甜點、糕餅' : (pref[0] === '糕餅類' ? '偏糕餅、餅乾' : '偏甜湯、甜品') });
    }
    const residual = [...t].map((ch, i) => (isUsed(i) ? ' ' : ch)).join('').replace(/\s+/g, ' ').trim() || t;
    return { query, conds, ingredients: [...new Set(ings)], residual };
  };

  /* ---------------- 檢索（對應 tsfe/search.py 的規則式版本） ---------------- */
  const METHOD_MIN = { 炸: 15, 氣炸: 15, 煎: 10, 炒: 8, 蒸: 25, 煮: 15, 燙: 5, 滷: 60, 燉: 90, 烤: 25, 涼拌: 5, 免開火: 5 };
  const FILLER = /我想找|我想要|我想|想要|想吃|有沒有|請問|推薦|適合|含有|而且|還有|製作時間|時間|一道|可以|的|吃|找|和|跟|與|或|[，。、,.!?！？\s]/g;
  T.cleanResidual = (s) => T.norm(s).replace(FILLER, '');
  const bigrams = (s) => { s = T.norm(s); const out = new Set(s.length < 2 ? s : []); for (let i = 0; i < s.length - 1; i++) out.add(s.slice(i, i + 2)); return out; };
  const minmax = (a) => { const lo = Math.min(...a), hi = Math.max(...a); return hi - lo < 1e-9 ? a.map(() => 0) : a.map((x) => (x - lo) / (hi - lo)); };
  T.estMinutes = (d) => d.minutes ?? (d.methods.length ? d.methods.reduce((s, m) => s + (METHOD_MIN[m] || 10), 0) + 2 * d.ingredients.length : null);

  T.check = (d, c) => {
    const tags = d.tags || {}, v = c.value;
    switch (c.kind) {
      case 'scope': return d.scope === v;
      case 'category': return d.category === v;
      case 'category_any': return v.includes(d.category);
      case 'region': return d.region.includes(v);
      case 'include': { const lv = Math.max(0, ...v.map((i) => T.ingLevel(d, i))); return lv === 2 ? true : lv === 1 ? null : false; }   // 只有少數食譜用到：無法確定，結果太少時才補進來
      // 不含：食材清單之外也看名稱（食譜資料不完整時，例：鴨賞的食材沒列鴨肉）；「雞蛋」裡的雞不算
      case 'exclude': { const nm = d.name.replace(/雞蛋|蛋/g, ''); return !v.some((i) => d.ingredients.includes(i) || (i.length >= 2 && nm.includes(i))) && !(c.text.startsWith('素食') && /[肉雞鴨鵝豬牛羊魚蝦蟹蚵]/.test(nm)); }
      case 'minutes': { const m = T.estMinutes(d); return m == null ? null : m <= v; }
      case 'servings': return d.servings == null ? null : Math.abs(d.servings - v) <= 1;
      case 'kcal': return d.nutrition ? d.nutrition.kcal <= v : null;
      case 'texture': case 'flavor': case 'aroma': case 'intensity': return (tags[c.kind] || []).includes(v);
      case 'method': return d.main_method === v || d.name.includes(v);   // 主要做法，或名稱就寫了（清蒸肉圓、烤玉米、滷肉飯）
      case 'name_has': return d.name.includes(v);
      case 'veg_main': return T.vegShare(d, v) >= 0.5;
      case 'difficulty': return d.difficulty == null ? null : d.difficulty === v;
      case 'dish': return d.id === v;
      // 廚具：沒有食譜的料理無法判斷（tsfe/search.py 的 check 相同）
      case 'equip': { if (!(d.equipSets || []).length) return null; const sh = Math.max(...[].concat(v).map((e) => T.equipShare(d, e))); return sh >= 0.3 ? true : sh > 0 ? null : false; }
      case 'equip_only': return (d.equipSets || []).length ? d.equipSets.some((s) => T.canMakeWith(s, v)) : null;
      case 'equip_not': return (d.equipSets || []).length ? d.equipSets.some((s) => !s.includes(v)) : null;
      default:
        if (c.kind.endsWith('_not')) { const k = c.kind.slice(0, -4); return !(tags[k] || []).includes(v) && !d.methods.includes(v); }
        return null;
    }
  };

  /* 軟條件符合程度：口感、風味的標籤依強弱排序，第 1 個標籤 1 分、第 2 個 0.7、第 3 個 0.5；其他條件符合就 1 分 */
  // 素食加分：主要食材裡蔬菜、菇、豆製品、堅果、水果占多少（蒜、薑、辣椒這類配料不算）
  const VEG_GROUPS = ['蔬菜', '菇蕈', '豆類與豆製品', '堅果與種子', '水果'];
  const VEG_EXTRA = ['仙草', '愛玉子', '愛玉'];
  const VEG_SKIP = ['蒜頭', '蒜', '薑', '辣椒', '香菜', '九層塔', '蔥花'];
  T.vegShare = (d, veg) => { const core = (d.core || []).filter((i) => !VEG_SKIP.includes(i)); return core.length ? core.filter((i) => veg.includes(i)).length / core.length : 0; };
  // 含某食材的程度：核心食材或名稱裡有 1；其他依出現在幾成食譜（只在一份變化版食譜出現的很低）
  T.ingWeight = (d, i) => {
    if ((d.core || []).includes(i) || (i.length >= 2 && [d.name, ...(d.aliases || [])].some((n) => n.includes(i)))) return 1;
    if (!d.ingredients.includes(i)) return 0;
    return 0.15 + 0.6 * ((d.ratio || {})[i] ?? 0.5);
  };
  // 2 確實含有（主要食材、名稱有、或至少三成食譜用到）；1 只有少數食譜用到；0 沒有
  // 料理名稱（不含別名）裡就有這個食材或它的同義詞：主角就是它（滷豆乾、炸豆乾），排在只是配料的前面
  let SYN_OF = null;
  T.nameHasIng = (d, i) => {
    if (!SYN_OF) { SYN_OF = {}; Object.entries(DATA.ing.alias || {}).forEach(([w, s]) => { if (w.length >= 2) (SYN_OF[s] = SYN_OF[s] || new Set([s])).add(w); }); }
    return [...(SYN_OF[i] || [i])].some((w) => w.length >= 2 && d.name.includes(w));
  };
  T.ingLevel = (d, i) => { const w = T.ingWeight(d, i); return w === 0 ? 0 : w === 1 || ((d.ratio || {})[i] ?? 1) >= 0.3 ? 2 : 1; };
  T.minorNote = (d, i) => { const n = d.n_recipes || 0; return n ? `少數食譜用到 ${i}（${n} 篇中 ${Math.max(1, Math.round(((d.ratio || {})[i] || 0) * n))} 篇）` : `少數食譜用到 ${i}`; };
  const softGrade = (d, soft) => {
    const cs = soft.filter((c) => c.kind !== 'dish');
    if (!cs.length) return 0;
    return cs.reduce((sum, c) => {
      if (['texture', 'flavor', 'aroma', 'intensity'].includes(c.kind)) {
        const k = (d.tags[c.kind] || []).indexOf(c.value);
        return sum + (k < 0 ? 0 : [1, 0.7, 0.5][k] ?? 0.4);
      }
      if (c.kind === 'method' && T.check(d, c) !== true) return sum + (d.methods.includes(c.value) ? 0.3 : 0);   // 只有部分食譜這樣做
      if (c.kind === 'veg_main') return sum + T.vegShare(d, c.value);   // 主要食材是蔬菜、菇、豆製品的比例
      if (c.kind === 'category_any') { const k = c.value.indexOf(d.category); return sum + (k < 0 ? 0 : Math.max(0.5, 1 - 0.12 * k)); }   // 排在前面的分類比較典型
      return sum + (T.check(d, c) === true ? 1 : 0);
    }, 0) / cs.length;
  };

  T.search = (text, extra = [], topK = 12, imgScores = null) => {
    const p = text ? T.parse(text) : { query: '', conds: [], ingredients: [], residual: '' };
    if (!text && !extra.length && !imgScores) return { answer: '', parsed: p, relaxed: [], results: [] };
    const seenC = new Set();
    const conds = [...p.conds, ...extra].filter((c) => { const k = c.kind + JSON.stringify(c.value); if (seenC.has(k)) return false; seenC.add(k); return true; });
    const dishes = DATA.dishes;
    const W = DATA.meta.weights[imgScores ? (text ? 'hybrid' : 'image') : 'text'];
    const sImg = imgScores ? minmax(imgScores.map((x) => x.s)) : dishes.map(() => 0);
    const resid = T.cleanResidual(p.residual || '');
    const qb = bigrams(resid);
    const sText = minmax(dishes.map((d) => {
      if (!text || !qb.size) return 0;
      const db = bigrams(d.name + d.aliases.join('') + d.category + d.region + d.ingredients.join('') + Object.values(d.tags || {}).flat().join(''));
      const nameHit = [d.name, ...d.aliases].some((n) => T.norm(text).includes(T.norm(n))) ? 1 : 0;
      let inter = 0; qb.forEach((x) => { if (db.has(x)) inter++; });
      return 0.6 * nameHit + 0.4 * inter / (qb.size || 1);
    }));
    // 每個「含某食材」條件算一次：命中核心食材 1、非核心 0.5，取平均（對應 search.py）
    const groups = conds.filter((c) => c.kind === 'include').map((c) => new Set(c.value));
    const hits = dishes.map((d) => [...new Set(groups.flatMap((g) => [...g]))].filter((i) => T.ingWeight(d, i) > 0));
    const sIng = minmax(dishes.map((d) => groups.length ? groups.reduce((s, g) => s + Math.max(0, ...[...g].map((i) => T.ingWeight(d, i))), 0) / groups.length : 0));
    let hard = conds.filter((c) => c.hard), soft = conds.filter((c) => !c.hard);
    const relaxed = [];
    // 時間、份數、熱量、難易度沒有資料的料理：先只留「確定符合」的；確定符合的不到 3 道，才把資料不足的也算進來
    const DATA_KINDS = ['minutes', 'servings', 'kcal', 'difficulty', 'include', 'equip', 'equip_only', 'equip_not'];
    const keepStrict = (strict) => dishes.map((d) => hard.every((c) => { const r = T.check(d, c); return strict && DATA_KINDS.includes(c.kind) ? r === true : r !== false; }));
    const keepOf = () => { const k = keepStrict(true); return k.filter(Boolean).length >= 3 ? k : keepStrict(false); };
    let keep = keepOf();
    while (keep.filter(Boolean).length < 3 && hard.length) { const x = hard.pop(); relaxed.push(x.text); soft.push({ ...x, hard: false }); keep = keepOf(); }
    const pen = dishes.map((d) => soft.filter((c) => T.check(d, c) === false).length / (soft.length || 1));
    const score = dishes.map((d, i) => W.text * sText[i] + W.image * sImg[i] + W.ingredient * sIng[i] - W.penalty * pen[i] + (conds.some((c) => c.kind === 'dish' && c.value === d.id) ? 0.5 : 0)
      + 0.3 * softGrade(d, soft) + 0.02 * Math.min(d.n_recipes || 0, 10) / 10 - 1e-5 * i
      - 0.3 * hard.filter((c) => DATA_KINDS.includes(c.kind) && c.kind !== 'include' && T.check(d, c) == null).length
      - 0.5 * conds.filter((c) => c.kind === 'include' && T.check(d, c) == null).length
      + 0.15 * conds.filter((c) => c.kind === 'include' && c.value.length <= 3 && c.value.some((x) => T.nameHasIng(d, x))).length);   // 名稱就有這個食材的排前面   // 只有少數食譜用到該食材的，排在確實含有的後面   // 資料不足、無法確認的排在確定符合的後面
    const order = dishes.map((_, i) => i).filter((i) => keep[i]).sort((a, b) => score[b] - score[a]).slice(0, topK);
    const results = order.map((i) => {
      const d = dishes[i], why = [], warn = [];
      const strong = hits[i].filter((x) => T.ingLevel(d, x) === 2);
      if (strong.length) why.push('含有 ' + strong.join('、'));
      else hits[i].filter((x) => T.ingLevel(d, x) === 1).forEach((x) => why.push(T.minorNote(d, x)));
      const ok = hard.filter((c) => T.check(d, c) === true).map((c) => c.text);
      if (ok.length) why.push('符合：' + ok.join('、'));
      const softOk = soft.filter((c) => c.kind !== 'dish' && T.check(d, c) === true).map((c) => c.text);
      if (softOk.length) why.push('也符合：' + softOk.join('、'));
      hard.forEach((c) => {
        if (!DATA_KINDS.includes(c.kind) || c.kind === 'include' || T.check(d, c) != null) return;
        if (c.kind === 'equip' && (d.equipSets || []).length) warn.push(`只有少數食譜用到${[].concat(c.value).join('、')}（${d.equipSets.length} 篇中 ${d.equipSets.filter((x) => [].concat(c.value).some((e) => x.includes(e))).length} 篇）`);
        else if (c.kind.startsWith('equip')) warn.push(c.text + (d.n_recipes ? '：廚具資料還沒建立，無法確認' : '：還沒有食譜資料，無法確認廚具'));
        else warn.push(c.text + '：資料不足，無法確認');
      });
      soft.forEach((c) => { const r = T.check(d, c); if (r === false) warn.push('不符合軟條件：' + c.text); else if (r == null && ['servings', 'minutes', 'kcal'].includes(c.kind)) warn.push(c.text + '：資料不足，無法確認'); });
      if (!hits[i].length && sText[i] > 0.6) why.push('文字描述相符');
      const im = imgScores && imgScores[i];
      if (im && im.prob >= 0.1) why.push(`照片可能是這道料理（可能性 ${Math.round(im.prob * 100)}%）`);
      else if (im && (im.vis ?? sImg[i]) > 0.8) why.push('外觀與你的照片相似');
      return { ...d, score: +score[i].toFixed(4), parts: { text: sText[i], image: sImg[i], ingredient: sIng[i], penalty: pen[i] }, why, warn, match: imgScores ? imgScores[i].photo : null };
    });
    let answer = '找不到符合條件的料理，試著減少條件或換個說法。';
    if (results.length) {
      const hs = conds.filter((c) => c.hard && c.kind !== 'dish').map((c) => c.text.replace('範圍：', ''));
      answer = `找到 <b>${results.length} 攤</b>` + (hs.length ? `符合「${esc(hs.join('、'))}」的料理` : '相關料理');
      const ss = conds.filter((c) => !c.hard && c.kind !== 'dish').map((c) => c.text);
      if (ss.length) answer += `，${esc(ss.join('、'))} 的排在前面`;
      answer += '。';
      const nMinor = results.filter((d) => conds.some((c) => c.kind === 'include' && T.check(d, c) == null)).length;
      if (nMinor) answer += `其中 ${nMinor} 攤只有少數食譜用到，排在後面。`;
    }
    return { answer, parsed: p, relaxed, results };
  };

  /* ---------------- 冰箱食材 ---------------- */
  // 辛香料（蒜頭、薑、辣椒）：多數家庭常備，可選擇視為已有，不讓炒青菜只因為缺蒜頭就排到「還差一點」
  T.AROMATICS = ['蒜頭', '薑', '辣椒'];
  /* opts.extra：另外視為已有的食材（我的廚房的常備食材）；opts.equipment：只留用這些廚具做得出來的料理
   * （沒有食譜、無法判斷廚具的料理保留，標 equipUnknown） */
  T.fridge = (input, usePantry = true, maxMissing = 2, useAromatics = true, opts = {}) => {
    // 先依逗號、頓號、空白切開，再正規化（正規化會去掉空白，先做會把「雞蛋 番茄」黏成一個詞）
    const words = (Array.isArray(input) ? input : String(input || '').split(/[,，;；、\s　]+/)).map((w) => w.trim()).filter(Boolean);
    const have = new Set(), mapped = [], unknown = [];
    words.forEach((w) => { const c = canon(w); if (c) { have.add(c); if (w !== c) mapped.push(`${w} → ${c}`); } else unknown.push(w); });
    const stock = new Set();   // 常備食材：算已有，但不算「你有的食材」，避免只靠常備品就排進來
    (opts.extra || []).forEach((w) => { const c = canon(w); if (c && !have.has(c)) { have.add(c); stock.add(c); } });
    const eqOnly = opts.equipment && opts.equipment.length ? { kind: 'equip_only', value: opts.equipment } : null;
    const pantry = new Set(DATA.meta.pantry);
    if (usePantry) pantry.forEach((x) => have.add(x));
    if (useAromatics) T.AROMATICS.forEach((x) => { have.add(x); pantry.add(x); });
    const ready = [], almost = [];
    DATA.dishes.forEach((d) => {
      // 必備食材以人工整理的主要食材為準（fridge_core），只扣掉常備調味料
      const base = d.fridge_core || d.core;
      const core = base.filter((x) => !((usePantry || T.AROMATICS.includes(x)) && pantry.has(x)));
      if (!core.length) return;
      const missing = core.filter((x) => !have.has(x));
      const got = core.filter((x) => have.has(x));
      if (!got.some((x) => !stock.has(x))) return;
      const eqOk = eqOnly ? T.check(d, eqOnly) : true;
      if (eqOk === false) return;
      const extra = (d.sauces || []).filter((x) => !have.has(x));
      const item = { ...d, have: got.filter((x) => !stock.has(x)), stock: got.filter((x) => stock.has(x)), missing, extra, coverage: got.length / core.length, equipUnknown: eqOk == null };
      if (!missing.length) ready.push(item); else if (missing.length <= maxMissing) almost.push(item);
    });
    ready.sort((a, b) => b.have.length - a.have.length || b.coverage - a.coverage);
    almost.sort((a, b) => a.missing.length - b.missing.length || b.coverage - a.coverage);
    return { have: [...have].filter((x) => !pantry.has(x) && !stock.has(x)), stock: [...stock], mapped, unknown, ready, almost };
  };

  /* ---------------- 瀏覽器內 CLIP（照片搜尋、外觀相似） ----------------
   * 管線跑完後 docs/data 會有 photo_vecs.bin（每張食譜照片的 Chinese-CLIP ViT-B/16 向量，int8）。
   * 使用者上傳照片時，用 transformers.js 在瀏覽器裡算同一個模型的向量，與所有照片比對。
   * 模型約 90 MB，只在第一次用照片時下載，之後瀏覽器會快取。 */
  let VIS = null, CLIP = null;
  T.hasPhotos = () => !!(DATA && DATA.meta.photos);
  T.loadVectors = async () => {
    if (VIS || !T.hasPhotos()) return VIS;
    const [pj, pb, rj, rb] = await Promise.all([fetch('data/photos.json', { cache: 'no-cache' }).then((r) => r.json()), fetch('data/photo_vecs.bin', { cache: 'no-cache' }).then((r) => r.arrayBuffer()),
      fetch('data/recipe_vecs.json', { cache: 'no-cache' }).then((r) => r.json()), fetch('data/recipe_vecs.bin', { cache: 'no-cache' }).then((r) => r.arrayBuffer())]);
    VIS = { photos: pj, pv: new Int8Array(pb), recipes: rj, rv: new Int8Array(rb) };
    // 每道料理的「平均照片」：該料理所有照片向量相加後正規化（tsfe/imgscore.py 同樣的算法）
    const dim = pj.dim, mean = {};
    pj.items.forEach((x, r) => {
      const m = mean[x.dish] || (mean[x.dish] = new Float32Array(dim));
      for (let k = 0; k < dim; k++) m[k] += VIS.pv[r * dim + k];
    });
    Object.values(mean).forEach((m) => { let n = 0; for (let k = 0; k < dim; k++) n += m[k] * m[k]; n = Math.sqrt(n) || 1; for (let k = 0; k < dim; k++) m[k] /= n; });
    VIS.mean = mean;
    // 照片分類層（tsfe/photoclf.py）：LDA 權重＋英文外觀描述的文字向量；沒有就退回只看平均照片
    if (DATA.meta.visual.clf) {
      try {
        const cj = await fetch('data/photo_clf.json', { cache: 'no-cache' }).then((r) => r.json());
        const cw = new Int8Array(await fetch('data/photo_clf.bin', { cache: 'no-cache' }).then((r) => r.arrayBuffer()));
        const tv = cj.text ? new Int8Array(await fetch('data/dish_text_vecs.bin', { cache: 'no-cache' }).then((r) => r.arrayBuffer())) : null;
        if (cw.length === cj.dish.length * cj.dim && (!tv || tv.length === cw.length)) VIS.clf = { ...cj, W: cw, tv };
      } catch (e) { console.warn('照片分類層載入失敗，改用平均照片', e); }
    }
    return VIS;
  };
  /* 每道料理的機率（softmax）：a × LDA 分數 + c × 100 × cos(照片, 英文描述)。
   * LDA 分數 = W ·（照片向量 − 所有照片的平均，再正規化）+ b。回傳 {料理編號: 機率}，沒有分類層就回傳 null。 */
  T.photoProbs = async (vec) => {
    const V = await T.loadVectors(); const C = V && V.clf; if (!C) return null;
    const dim = C.dim, q = new Float32Array(dim);
    let n = 0; for (let k = 0; k < dim; k++) { q[k] = vec[k] - C.g[k]; n += q[k] * q[k]; }
    n = Math.sqrt(n) || 1; for (let k = 0; k < dim; k++) q[k] /= n;
    const z = C.dish.map((_, r) => {
      let s = 0, t = 0; const o = r * dim;
      for (let k = 0; k < dim; k++) s += C.W[o + k] * q[k];
      if (C.tv) for (let k = 0; k < dim; k++) t += C.tv[o + k] * vec[k];
      return C.a * (s * C.w_scale[r] + C.b[r]) + (C.tv ? C.c * 100 * t / C.text_scale : 0);
    });
    const mx = Math.max(...z), e = z.map((x) => Math.exp(x - mx)), sum = e.reduce((a, b) => a + b, 0), out = {};
    C.dish.forEach((d, r) => { out[d] = e[r] / sum; });
    return out;
  };
  /* 模型檔第一次會從網路下載（約 90 MB），transformers.js 會存進瀏覽器快取（Cache Storage「transformers-cache」）；
   * 之後每次開頁面只是從快取讀出來再初始化，不會重新下載。
   * 已經有快取時，頁面一打開就先在背景載入，上傳照片時就不用等。
   * 模型放在網站自己的 models/ 資料夾（tools/export_chinese_clip.py 匯出）。照片向量和模型要是同一個：
   * 換模型時改 CLIP_ID 並重跑資料管線；photos.json 的 model 不一樣時（瀏覽器快取到舊資料）會提示重新整理。 */
  const CLIP_ID = 'chinese-clip-vit-base-patch16';
  let clipLoading = null;
  T.clipCached = async () => {
    try {
      if (!('caches' in window)) return false;
      const keys = await (await caches.open('transformers-cache')).keys();
      return keys.some((r) => r.url.includes('/models/' + CLIP_ID + '/') && r.url.includes('vision_model'));
    } catch (e) { return false; }
  };
  // 進度一律送給最後一個呼叫的人：背景預載或上一張照片還在下載時換照片，畫面也看得到進度
  let clipSay = () => {}, clipLast = null;
  const loadClip = (say) => {
    if (CLIP) return Promise.resolve(CLIP);
    if (say) clipSay = say;
    if (clipLoading) { if (clipLast) clipSay(...clipLast); return clipLoading; }
    const onStatus = (msg, pct) => { clipLast = [msg, pct]; clipSay(msg, pct); };
    clipLoading = (async () => {
      const cached = await T.clipCached();
      onStatus(cached ? '正在從瀏覽器快取載入 CLIP 模型（不需重新下載）…' : '第一次使用，正在下載 CLIP 模型（約 90 MB，之後會存在瀏覽器裡）…');
      // 套件從 CDN 載入；第一個 CDN 連不上時換下一個
      let tf = null;
      for (const u of ['https://cdn.jsdelivr.net/npm/@huggingface/transformers@3', 'https://esm.sh/@huggingface/transformers@3', 'https://unpkg.com/@huggingface/transformers@3?module']) {
        try { tf = await import(u); break; } catch (e) { console.warn('載入失敗', u, e); }
      }
      // 下載進度：把各檔案已下載／總大小加起來
      const prog = {};
      const progress_callback = (e) => {
        if (cached || e.status !== 'progress' || !e.total) return;
        prog[e.file] = [e.loaded, e.total];
        const [l, t] = Object.values(prog).reduce((a, [x, y]) => [a[0] + x, a[1] + y], [0, 0]);
        if (t < 1048576) return;   // 還不知道檔案大小時，維持原本的「正在下載」說明
        onStatus(`第一次使用，正在下載 CLIP 模型… ${Math.round(l / 1048576)} / ${Math.round(t / 1048576)} MB（之後會存在瀏覽器裡）`, Math.min(100, Math.round(l / t * 100)));
      };
      try {
        if (!tf) throw new Error('transformers.js 無法載入');
        // 從網站自己的 models/ 下載。設成 remoteHost 而不是 localModelPath，transformers.js 才會存進瀏覽器快取
        tf.env.allowLocalModels = false;
        tf.env.remoteHost = new URL('.', location.href).href;
        tf.env.remotePathTemplate = 'models/{model}/';
        // 刪掉以前下載的 ViT-B/32（約 90 MB），不再佔使用者的空間
        window.caches?.open('transformers-cache').then(async (c) => { for (const r of await c.keys()) if (r.url.includes('Xenova/clip-vit-base-patch32')) c.delete(r); }).catch(() => {});
        CLIP = { tf, proc: await tf.AutoProcessor.from_pretrained(CLIP_ID, { progress_callback }),
          model: await tf.CLIPVisionModelWithProjection.from_pretrained(CLIP_ID, { dtype: 'q8', progress_callback }) };
        return CLIP;
      } catch (e) { clipLoading = null; clipLast = null; const err = new Error('CLIP 模型下載失敗：' + e.message); err.code = 'model'; throw err; }
    })();
    return clipLoading;
  };
  // 已經下載過（瀏覽器有快取）才在背景預先載入；沒下載過就等使用者真的上傳照片，避免一進頁面就下載 90 MB
  T.preloadClip = async () => { if (!CLIP && !clipLoading && T.hasPhotos() && !T.api() && await T.clipCached()) loadClip().catch(() => {}); };
  T.embedImage = async (file, onStatus = () => {}) => {
    const V = await T.loadVectors();
    if (V && V.photos.model !== CLIP_ID) { const err = new Error('照片向量和模型版本不同'); err.code = 'stale'; throw err; }
    if (!CLIP) await loadClip(onStatus);
    onStatus('正在分析照片…');
    const url = URL.createObjectURL(file);
    const img = await CLIP.tf.RawImage.fromURL(url).finally(() => URL.revokeObjectURL(url));
    const { image_embeds } = await CLIP.model(await CLIP.proc(img));
    const v = Array.from(image_embeds.data); const n = Math.hypot(...v) || 1;
    return v.map((x) => x / n);
  };
  const dishMax = (vec, mat, dim, owners, scale) => {
    const best = {};
    for (let r = 0; r < owners.length; r++) {
      let s = 0; const o = r * dim;
      for (let k = 0; k < dim; k++) s += vec[k] * mat[o + k];
      s /= scale;
      const d = owners[r]; if (!(d in best) || s > best[d].s) best[d] = { s, r };
    }
    return best;
  };
  /* 外觀分數 = 0.8 × 和這道料理「平均照片」的相似度 + 0.2 × 和最像那張照片的相似度（tsfe/imgscore.py，權重見 meta.visual.image_w）。
   * 平均照片比只看最像的一張穩定：單張照片常因碗盤、背景剛好相近而搶到第一名。
   * 離線評估（每道台灣小吃最多 3 張照片當查詢、扣掉自己）：Top-1 0.180 → 0.260、Top-5 0.388 → 0.517。 */
  T.imageScores = async (vec) => {
    const V = await T.loadVectors(); if (!V) return null;
    const w = DATA.meta.visual.image_w || { mean: 0.8, max: 0.2 };
    const pp = dishMax(vec, V.pv, V.photos.dim, V.photos.items.map((x) => x.dish), V.photos.scale);
    const pr = w.recipe ? dishMax(vec, V.rv, V.recipes.dim, V.recipes.dish, V.recipes.scale) : {};
    const dim = V.photos.dim;
    return DATA.dishes.map((d) => {
      const m = V.mean[d.id]; if (!m) return { s: 0, photo: null };
      let c = 0; for (let k = 0; k < dim; k++) c += vec[k] * m[k];
      return { s: (w.mean || 0) * c + (w.max || 0) * (pp[d.id]?.s ?? 0) + (w.recipe || 0) * (pr[d.id]?.s ?? 0), photo: V.photos.items[pp[d.id].r] };
    });
  };
  /* 搜尋頁的照片分數 = 照片分類層的機率（最高的當 1）+ 0.1 × 外觀分數（換算成 0～1）。
   * 機率決定「照片是哪道菜」，但集中在前幾名；後面的名次靠外觀分數排。沒有分類層就只用外觀分數。
   * 離線評估（684 組文字＋照片、查詢照片不參與訓練）：只有照片時 Top-1 0.374 → 0.457、Top-5 0.699 → 0.770；
   * 文字＋照片的綜合 nDCG@10 0.659 → 0.686。純機率的綜合分數略高（0.691），但第 2～12 名同分類比例會下降。 */
  const CLF_VIS = 0.1;
  T.photoScores = async (vec) => {
    const base = await T.imageScores(vec); if (!base) return null;
    const prob = await T.photoProbs(vec);
    const has = base.filter((x) => x.photo).map((x) => x.s), lo = Math.min(...has), hi = Math.max(...has);
    const top = prob ? Math.max(...Object.values(prob)) : 1;
    return base.map((x, i) => {
      if (!x.photo) return { ...x, vis: 0, prob: null };
      const vis = (x.s - lo) / ((hi - lo) || 1), p = prob ? prob[DATA.dishes[i].id] ?? 0 : null;
      return { ...x, s: p == null ? vis : p / top + CLF_VIS * vis, vis, prob: p };
    });
  };
  /* 外觀相似的清單：只看照片時，顏色、碗盤相近的料理（牛汶水 → 珍珠奶茶、四神湯）容易排在前面。
   * 改成「外觀分數 + 0.3 × 和最可能那幾道料理的食材相近度 + 0.08 × 同分類」：
   * 取外觀分數前 5 名的料理，依分數加權（softmax，溫度 60）當成「這張照片大概是什麼」，
   * 每道候選和它們比主要食材（Jaccard，食材先歸到上位食材、去掉常備調料）與分類。
   * 離線評估（每道台灣小吃取一張照片當查詢、扣掉該照片）：同分類比例 31.7% → 37.3%，
   * 主要食材相近度 0.162 → 0.216，照片相似度 0.846 → 0.833（幾乎不變）。 */
  const VIS_SOFT = 5, VIS_TAU = 60, VIS_LAM = 0.3, VIS_MU = 0.08;
  const coreP = (d) => new Set((d.core || []).filter((x) => !DATA.meta.pantry.includes(x)).map((x) => (DATA.ing.parent || {})[x] || x));
  const jac = (a, b) => { let i = 0; a.forEach((x) => { if (b.has(x)) i++; }); const u = new Set([...a, ...b]).size; return u ? i / u : 0; };
  T.visual = async (vec, scope) => {
    const sc0 = await T.imageScores(vec);
    const prob = await T.photoProbs(vec);
    // 有分類層時「這張照片是哪道菜」看分類層的機率；相似清單仍依外觀分數（平均照片）排序
    const key = prob ? (i) => prob[DATA.dishes[i].id] ?? 0 : (i) => sc0[i].s;
    const order0 = sc0.map((x, i) => i).filter((i) => sc0[i].photo).sort((p, q) => key(q) - key(p));
    const [first, second] = order0;
    // 最可能的料理單獨顯示、不列進相似清單；excl（有把握）＝分類層機率達門檻，或（沒有分類層時）第 1 名比第 2 名高出 margin 以上
    const guess = DATA.dishes[first];
    const excl = prob ? key(first) >= DATA.meta.visual.clf.conf : sc0[first].s - sc0[second].s >= DATA.meta.visual.margin;
    const top = order0.slice(0, VIS_SOFT);
    const w = prob ? top.map(key) : top.map((i) => Math.exp(VIS_TAU * (sc0[i].s - sc0[top[0]].s))), z = w.reduce((a, b) => a + b, 0);
    const anchors = top.map((i, k) => ({ d: DATA.dishes[i], c: coreP(DATA.dishes[i]), w: w[k] / z }));
    const sc = sc0.map((x, i) => {
      if (!x.photo) return x;
      const d = DATA.dishes[i], c = coreP(d);
      const aff = anchors.reduce((a, an) => a + an.w * (VIS_LAM * jac(an.c, c) + VIS_MU * (an.d.category === d.category ? 1 : 0)), 0);
      return { ...x, s: x.s + aff, vis: x.s };
    });
    const order = sc.map((x, i) => i).sort((p, q) => sc[q].s - sc[p].s);
    const per = {}, out = [];
    for (const i of order) {
      const d = DATA.dishes[i];
      if (!sc[i].photo || i === first || (scope && d.scope !== scope) || (per[d.category] || 0) >= DATA.meta.visual.cap) continue;
      per[d.category] = (per[d.category] || 0) + 1;
      out.push({ ...d, score: sc[i].vis ?? sc[i].s, match: sc[i].photo, shared: d.core.filter((x) => guess.core.includes(x) && !DATA.meta.pantry.includes(x)) });
      if (out.length >= 6) break;
    }
    return { guess, score: sc0[first].s, prob: prob ? key(first) : null, excluded: excl, results: out };
  };

  T.similarByPhoto = async (d, k = 4) => {
    const V = await T.loadVectors(); if (!V) return null;
    const idx = V.photos.items.findIndex((x) => x.dish === d.id); if (idx < 0) return null;
    const dim = V.photos.dim, vec = Array.from(V.pv.subarray(idx * dim, (idx + 1) * dim), (x) => x / V.photos.scale);
    const r = await T.visual(vec, d.scope);
    return r.results.filter((x) => x.id !== d.id).slice(0, k);
  };

  /* ---------------- 食材相似（沒有照片向量時的替代） ---------------- */
  T.similarByIngredients = (d, k = 4, sameScope = true) => {
    const a = new Set(d.core);
    return DATA.dishes.filter((x) => x.id !== d.id && (!sameScope || x.scope === d.scope))
      .map((x) => { const b = new Set(x.core); let inter = 0; a.forEach((i) => { if (b.has(i)) inter++; }); return { x, s: inter / (new Set([...a, ...b]).size || 1) + (x.category === d.category ? 0.15 : 0) }; })
      .sort((p, q) => q.s - p.s).slice(0, k).map((p) => p.x);
  };

  /* ---------------- API ---------------- */
  T.post = async (path, fields) => {
    const fd = new FormData();
    Object.entries(fields).forEach(([k, v]) => { if (v != null) fd.append(k, v); });
    const r = await fetch(T.api() + path, { method: 'POST', body: fd });
    if (!r.ok) throw new Error(r.status);
    return r.json();
  };
  T.get = async (path) => { const r = await fetch(T.api() + path); if (!r.ok) throw new Error(r.status); return r.json(); };

  /* 維基圖片的出處（自由授權需標示作者與授權） */
  T.credit = (url) => {
    const w = Object.values(DATA.wiki || {}).find((x) => x.url === url);
    return w ? `<p class="muted" style="font-size:12px;margin:4px 0 0">圖片：<a href="${esc(w.file_page || w.page)}" target="_blank" rel="noopener">${esc(w.file)}</a> · ${esc(w.author)} · ${esc(w.license)}（${esc(w.source || '維基共享資源')}）${w.note ? ' · ' + esc(w.note) : ''}</p>` : '';
  };

  /* ---------------- 結果卡片 ---------------- */
  T.tagList = (d, n = 4) => Object.values(d.tags || {}).flat().slice(0, n).map((t) => `<span class="tag">${esc(t)}</span>`).join('');
  /* 「為什麼推薦」的來源：搜尋、冰箱、外觀相似、相似料理各頁點進料理時，把當時的理由存起來帶過去 */
  T.dishLink = (id, from, info) => {
    try { sessionStorage.setItem(`tsfe_w_${from}_${id}`, JSON.stringify(info)); } catch (e) {}
    return `dish.html?id=${id}&from=${from}`;
  };
  T.whyFrom = (id) => {
    const from = new URLSearchParams(location.search).get('from');
    if (!from) return null;
    try { return JSON.parse(sessionStorage.getItem(`tsfe_w_${from}_${id}`) || 'null'); } catch (e) { return null; }
  };
  T.whyList = (r) => `<ul class="why">${(r.why || []).map((w) => `<li>✓ ${esc(w)}</li>`).join('')}${(r.warn || []).map((w) => `<li class="w">! ${esc(w)}</li>`).join('')}</ul>`;
  T.metaLine = (d) => [d.category, d.main_method, T.estMinutes(d) != null ? `約 ${Math.round(T.estMinutes(d))} 分鐘${d.minutes == null ? '（估）' : ''}` : null, d.difficulty].filter(Boolean).map(esc).join(' · ');
})();
