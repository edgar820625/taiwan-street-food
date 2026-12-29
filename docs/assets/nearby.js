/* 料理頁「附近哪裡吃得到」：Google 地圖嵌入（Maps Embed API 的 search 模式）。
 * 按下按鈕才詢問位置；座標取到小數 3 位（約 100 公尺）後放進地圖網址傳給 Google，本站不儲存。
 * 沒有金鑰（assets/config.js）或拿不到位置時，改成開啟 Google 地圖。 */
(function () {
  const T = window.TSF, esc = T.esc;

  /* ---- 找店用的字：預設用料理名稱；少有專賣店的料理改找店家類型 ---- */
  const BY_REGION = { '客家': '客家菜', '宜蘭': '宜蘭菜', '川菜': '川菜餐廳', '粵菜': '港式飲茶' };
  const BY_CATEGORY = {
    '台菜熱炒類': (d) => BY_REGION[d.region] || '熱炒',
    '辦桌菜類': () => '台菜餐廳',
    '國宴菜類': () => '台菜餐廳',
    '手搖飲類': () => '手搖飲',
    '早餐類': () => '早餐店',
    '西式早午餐': () => '早午餐',
    '韓式料理': () => '韓式料理',
    '中式各地料理': (d) => BY_REGION[d.region] || '中式餐廳',
  };
  // 上面分類裡，仍適合直接用名稱找的料理
  const USE_NAME = new Set(('白斬雞 八寶芋泥 龍鬚糖 虱目魚丸湯 珍珠奶茶 黑糖珍珠鮮奶 楊枝甘露 飯糰 蛋餅 燒餅油條 饅頭 豆漿 鹹豆漿 '
    + '美式漢堡 韓式炸雞 韓式烤肉 部隊鍋 嫩豆腐鍋 酸菜魚 麻辣香鍋 螺螄粉 酸辣粉 煲仔飯 砂鍋粥').split(' '));
  // 其餘分類裡，改用店家類型或較常見說法的料理
  const GROUPS = {
    '鹹酥雞': '炸花枝丸 甜不辣 炸地瓜 炸芋丸 雞米花 炸雞皮 炸魷魚 炸花枝圈 炸杏鮑菇 炸四季豆 炸香菇 炸豆乾 炸洋蔥圈 炸薯條 炸薯餅 炸豆腐 雞屁股 炸甜粿',
    '熱炒': '鹽酥蝦 鹹酥蝦 炸魚 椒鹽排骨 生菜蝦鬆 炒冬粉 炒泡麵 蒜泥白肉',
    '炸雞': '台式炸雞腿 炸雞翅',
    '滷味': '滷蛋 滷豆乾 滷牛腱 滷大腸 滷雞翅 滷海帶 滷花生',
    '麵店': '皮蛋豆腐 涼拌小黃瓜 涼拌秋葵 涼拌豆干 涼拌海帶 涼拌木耳 涼拌茄子 涼拌干絲 涼拌海蜇皮 醃小黃瓜 醃蘿蔔 台式泡菜 黃金泡菜',
    '小吃店': '苦瓜排骨湯 菜頭排骨湯 竹筍湯 玉米排骨湯 山藥排骨湯 蓮藕排骨湯 冬瓜排骨湯 番茄蛋花湯 紫菜蛋花湯 莧菜魩仔魚 豬肝湯',
    '雞湯': '香菇雞湯 芥菜雞湯 蒜頭雞湯 鳳梨苦瓜雞 四物雞湯 蛤蜊雞湯',
    '果汁': '西瓜汁 柳橙汁 檸檬汁 百香果汁 酪梨牛奶 西瓜牛奶 香蕉牛奶',
    '手搖飲': '薑茶 菊花茶 麥茶 桂圓紅棗茶 蜂蜜柚子茶',
    '甜湯': '西米露 綠豆薏仁 八寶粥 紫米粥 銀耳湯 芝麻糊 蜜地瓜 蜜芋頭 地瓜湯 雪花糕',
    '糕餅店': '沙琪瑪 綠豆糕 鹹蛋糕 地瓜酥 椪餅',
    '日本料理': '生魚片 味噌湯 日式天婦羅 茶碗蒸 可樂餅 味噌鍋',
    '壽司': '握壽司 花壽司 豆皮壽司',
    '日式拉麵': '豚骨拉麵',
    '泰式料理': '打拋豬 綠咖哩雞 月亮蝦餅 泰式酸辣湯 泰式椒麻雞 鳳梨炒飯',
    '越南料理': '越南生春捲',
    '義大利麵': '培根蛋義大利麵 番茄肉醬義大利麵 青醬義大利麵',
    '披薩': '瑪格麗特披薩',
    '鬆餅': '美式鬆餅 比利時鬆餅',
    '牛排': '黑胡椒牛排 夜市牛排',
    '火鍋': '牛奶鍋 起司鍋 沙茶火鍋',
    '飯糰': '紫米飯糰',
    '蛋餅': '起司蛋餅 鮪魚蛋餅',
    '江浙菜': '紅燒獅子頭 東坡肉',
    '湯包': '灌湯包',
    '串燒': '烤雞翅 烤雞腿 烤肉串',
  };
  const BY_DISH = {};
  Object.entries(GROUPS).forEach(([q, names]) => names.split(' ').forEach((n) => { BY_DISH[n] = q; }));
  T.shopQuery = (d) => {
    if (USE_NAME.has(d.name)) return d.name;
    return BY_DISH[d.name] || (BY_CATEGORY[d.category] ? BY_CATEGORY[d.category](d) : d.name);
  };

  /* ---- 網址 ---- */
  T.mapsLink = (q) => 'https://www.google.com/maps/search/?' + new URLSearchParams({ api: 1, query: q });
  T.mapsEmbed = (key, q, lat, lng) => 'https://www.google.com/maps/embed/v1/search?'
    + new URLSearchParams({ key, q, center: `${lat.toFixed(3)},${lng.toFixed(3)}`, zoom: 15, language: 'zh-TW', region: 'TW' });

  /* ---- 畫面 ---- */
  const mapsKey = () => String(window.TSF_MAPS_KEY || '').trim();
  const road = (d, w, c) => `<path d="${d}" stroke="${c}" stroke-width="${w}" fill="none"/>`;
  const BG = `<svg class="nmap-bg" viewBox="0 0 540 240" preserveAspectRatio="xMidYMid slice" aria-hidden="true"><rect width="540" height="240" fill="#EDEBE4"/>
    <path d="M0 187C108 168 173 228 248 240H0Z" fill="#BFD9E6"/><rect x="367" y="24" width="92" height="62" fill="#CFE3C4"/>
    ${[49, 108, 167, 281, 340, 475].map((x) => road(`M${x} 0L${x + 16} 240`, 5, '#fff')).join('')}${[41, 79, 158, 202].map((y) => road(`M0 ${y}L540 ${y - 12}`, 5, '#fff')).join('')}
    ${road('M0 132L540 108', 13, '#F3D98B')}${road('M227 0L248 240', 11, '#F3D98B')}</svg>`;

  T.nearbyHTML = (d) => {
    const q = T.shopQuery(d);
    return `<section class="nearby" id="nearby" aria-label="附近店家">
      <div class="k">附近哪裡吃得到${esc(d.name)}</div>
      <div class="nmap" id="nmap" aria-live="polite"></div>
      <p class="muted">${q === d.name ? '店家由 Google 提供' : `以「${esc(q)}」搜尋`}，不一定有賣這道菜${mapsKey() ? ` · <a href="${esc(T.mapsLink(q))}" target="_blank" rel="noopener" style="white-space:nowrap">在 Google 地圖開啟 →</a>` : ''}</p>
    </section>`;
  };

  T.nearbyInit = (d) => {
    const box = document.getElementById('nmap'); if (!box) return;
    const q = T.shopQuery(d), key = mapsKey();
    const out = (label) => `<a class="btn" href="${esc(T.mapsLink(q))}" target="_blank" rel="noopener">${label}</a>`;
    const panel = (html) => { box.innerHTML = `${BG}<div class="nmap-in">${html}</div>`; };
    const failed = (why) => panel(`<b>${why}</b>${out('直接在 Google 地圖找')}<button type="button" class="nmap-retry">再試一次</button>`);

    if (!key || !navigator.geolocation) {
      panel(`${out(`在 Google 地圖找「${esc(q)}」`)}<span>會開啟 Google 地圖，由 Google 依你的位置列出店家</span>`);
      return;
    }
    const locate = () => {
      panel('<b>正在取得你的位置…</b><span>瀏覽器詢問時，請選「允許」</span>');
      navigator.geolocation.getCurrentPosition((p) => {
        const f = document.createElement('iframe');
        f.title = `Google 地圖：附近的「${q}」`;
        f.referrerPolicy = 'strict-origin-when-cross-origin';   // 金鑰限制網站時，Google 要看得到來源網址
        f.allowFullscreen = true;
        f.src = T.mapsEmbed(key, q, p.coords.latitude, p.coords.longitude);
        box.replaceChildren(f);
      }, (e) => failed(e.code === 1 ? '沒有取得你的位置（瀏覽器未允許定位）' : '暫時無法取得你的位置'),
      { enableHighAccuracy: false, timeout: 10000, maximumAge: 300000 });
    };
    panel('<button type="button" class="btn nmap-go">用我的位置找店家</button><span>位置只傳給 Google 查詢（<a href="https://policies.google.com/privacy?hl=zh-TW" target="_blank" rel="noopener">隱私權政策</a>），本站不儲存</span>');
    box.addEventListener('click', (e) => { if (e.target.closest('.nmap-go, .nmap-retry')) locate(); });
  };
})();
