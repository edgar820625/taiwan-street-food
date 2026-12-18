// 用網站真正的搜尋程式（docs/assets/app.js 的 T.search）掃描混合搜尋的照片比重，給 tsfe/imgeval.py 用。
// node tools/hybrid_eval.mjs 輸入.json 輸出.json
import fs from 'fs';
import vm from 'vm';
import path from 'path';
import { fileURLToPath } from 'url';

const docs = path.join(path.dirname(fileURLToPath(import.meta.url)), '..', 'docs');
const [, , inp, out] = process.argv;
const store = { getItem: () => null, setItem() {}, removeItem() {} };
const ctx = {
  console, URLSearchParams, URL, setTimeout, localStorage: store, sessionStorage: store, location: { search: '', href: 'http://localhost/' },
  document: { documentElement: { dataset: { theme: 'b' } }, querySelector: () => null, querySelectorAll: () => [], addEventListener() {}, body: {} },
  fetch: async (u) => { const b = fs.readFileSync(path.join(docs, u)); return { ok: true, json: async () => JSON.parse(b), arrayBuffer: async () => b.buffer.slice(b.byteOffset, b.byteOffset + b.length) }; },
};
ctx.window = ctx;
vm.createContext(ctx);
vm.runInContext(fs.readFileSync(path.join(docs, 'assets/app.js'), 'utf8'), ctx);
const D = await ctx.TSF.load();
const { alphas, cases } = JSON.parse(fs.readFileSync(inp, 'utf8'));
const W = D.meta.weights.hybrid, share = W.text + W.image;
const res = cases.map(({ q, img }) => {
  const scores = D.dishes.map((d) => ({ s: img[d.id] ?? 0, photo: img[d.id] != null ? {} : null }));
  return alphas.map((a) => { W.text = share * (1 - a); W.image = share * a; return ctx.TSF.search(q, [], 10, scores).results.map((r) => r.id); });
});
fs.writeFileSync(out, JSON.stringify(res));
