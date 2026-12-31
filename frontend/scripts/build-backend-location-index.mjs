/** Build the backend location index used by app/services/location_resolver.py.
 *
 * Combines:
 *  - canonical state/district names from `india-state-district`
 *  - curated + generated areas from public/areas-catalog.json
 *  - pincode -> state/district and main-office localities from `india-pincode`
 *
 * Output: ../backend/app/data/location_index.json
 *
 * Usage (from frontend/):
 *   node scripts/build-backend-location-index.mjs
 */
import fs from 'node:fs';
import path from 'node:path';
import zlib from 'node:zlib';
import { fileURLToPath } from 'node:url';
import { createRequire } from 'node:module';

const require = createRequire(import.meta.url);
const { getAllStates, getDistricts } = require('india-state-district');

const ROOT = path.resolve(path.dirname(fileURLToPath(import.meta.url)), '..');
const OUT = path.resolve(ROOT, '..', 'backend', 'app', 'data', 'location_index.json');
const PINCODE_GZ = path.join(ROOT, 'node_modules', 'india-pincode', 'data', 'pincodes.json.gz');
const AREAS_JSON = path.join(ROOT, 'public', 'areas-catalog.json');
const CURATED_TS = path.join(ROOT, 'src', 'components', 'areaByDistrict.ts');

const norm = (s) => String(s || '').toLowerCase().replace(/[^a-z0-9]/g, '');

const NOISE = /\b(?:university|college|school|hospital|dispensary|clinic|bank|police|court|secretariat|assembly|parliament|ministry|directorate|commissioner|collectorate|treasury|customs|excise|passport|telegraph|telecom|airport|railway|stn|station|bus stand|industrial estate|indl estate|indl area|factory|training command|air force|navy|army|camp|barracks|hostel|ashram|museum|library|institute|academy|office|counter|road|street|avenue|boulevard|marg|lane|salai|gali|chowrastha|bridge|circle|board|building|bldg|records|patrika|market|corporation|polytechnic|technical|bhavan|bhawan|exchange|telephone|zone|campus|cbpo|dpi|mdo|ndso|dso|ndc)\b/i;

function titleCase(s) {
  return s.toLowerCase().replace(/(^|[\s\-/])([a-z])/g, (_, a, b) => a + b.toUpperCase());
}

function cleanOffice(raw) {
  let s = String(raw || '').trim();
  s = s.replace(/\([^)]*\)/g, ' ');
  s = s.replace(/\s*\b(?:sub[\s-]*office|head[\s-]*office|branch[\s-]*office|post[\s-]*office|g\.?p\.?o\.?|s\.?o\.?|h\.?o\.?|b\.?o\.?|p\.?o\.?)\b.*$/i, '');
  s = s.replace(/["'\\,]+/g, ' ').replace(/\s+/g, ' ').trim();
  if (!s || /^\d/.test(s) || s.length < 3 || s.length > 60) return '';
  if (NOISE.test(s)) return '';
  return titleCase(s);
}

// 1. Canonical districts.
const districts = [];
for (const st of getAllStates()) {
  for (const d of getDistricts(st.code)) districts.push({ s: st.name, d });
}

// 2. Curated/generated area catalog (keys: "<norm state>|<norm district>").
const areas = [];
const seenArea = new Set();
const addArea = (s, d, n) => {
  const name = String(n || '').trim();
  if (!name) return;
  const key = `${norm(s)}|${norm(d)}|${norm(name)}`;
  if (seenArea.has(key)) return;
  seenArea.add(key);
  areas.push({ s, d, n: name });
};
if (fs.existsSync(AREAS_JSON)) {
  const catalog = JSON.parse(fs.readFileSync(AREAS_JSON, 'utf8'));
  for (const [key, list] of Object.entries(catalog)) {
    const [sk, dk] = key.split('|');
    const state = getAllStates().find((x) => norm(x.name) === sk)?.name || sk;
    const district = getDistricts(getAllStates().find((x) => norm(x.name) === sk)?.code || '')
      .find((x) => norm(x) === dk) || dk;
    for (const a of list) addArea(state, district, a);
  }
}

// 2b. Curated neighbourhood lists from src/components/areaByDistrict.ts.
if (fs.existsSync(CURATED_TS)) {
  const ts = fs.readFileSync(CURATED_TS, 'utf8');
  const block = ts.slice(ts.indexOf('CURATED_AREAS'));
  for (const m of block.matchAll(/'([^']+)':\s*\[([\s\S]*?)\]/g)) {
    const [stateName, districtName] = m[1].split('|').map((x) => x.trim());
    const state = getAllStates().find((x) => norm(x.name) === norm(stateName))?.name || stateName;
    const code = getAllStates().find((x) => norm(x.name) === norm(stateName))?.code || '';
    const district = getDistricts(code).find((x) => norm(x) === norm(districtName)) || districtName;
    for (const a of m[2].matchAll(/'([^']+)'/g)) addArea(state, district, a[1]);
  }
}

// 3. india-pincode: pincode index + main-office localities.
const pincodes = {};
if (fs.existsSync(PINCODE_GZ)) {
  const records = JSON.parse(zlib.gunzipSync(fs.readFileSync(PINCODE_GZ)).toString());
  for (const r of records) {
    const state = titleCase(String(r.s || '').trim());
    const district = titleCase(String(r.i || '').trim());
    const pin = String(r.p || '').trim();
    if (/^[1-9]\d{5}$/.test(pin) && state && district && !pincodes[pin]) {
      pincodes[pin] = [state, district];
    }
    if (['SO', 'HO', 'GPO', 'PO'].includes(r.t)) {
      const name = cleanOffice(r.o);
      if (name && state && district) addArea(state, district, name);
    }
  }
} else {
  console.warn('india-pincode data not found — pincode index skipped.');
}

fs.mkdirSync(path.dirname(OUT), { recursive: true });
fs.writeFileSync(OUT, JSON.stringify({ districts, pincodes, areas }));
const kb = (fs.statSync(OUT).size / 1024).toFixed(0);
console.log(`Wrote ${OUT}`);
console.log(`districts=${districts.length} pincodes=${Object.keys(pincodes).length} areas=${areas.length} size=${kb} KB`);
