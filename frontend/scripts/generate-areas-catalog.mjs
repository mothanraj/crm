/** Generate the all-India Areas catalog for the Project List AreaSelect.
 *
 * Sources (both MIT-licensed, official India Post data):
 *  - `india-pincode` (node_modules/india-pincode/data/pincodes.json.gz):
 *    165,000+ post offices — inner-city localities (SO/HO/GPO/PO areas).
 *  - https://github.com/bilal-webdev/india-postal-pincode-dataset
 *    (india-postal-lgd-mapping.csv): blocks / talukas / towns per district.
 *
 * Output: public/areas-catalog.json keyed by "<normalized state>|<normalized
 * district>" matching the names from `india-state-district`. Curated
 * neighbourhood lists in src/components/areaByDistrict.ts are merged on top at
 * runtime.
 *
 * Usage:
 *   node scripts/generate-areas-catalog.mjs [--csv path/to/india-postal-lgd-mapping.csv]
 */
import fs from 'node:fs';
import path from 'node:path';
import zlib from 'node:zlib';
import { fileURLToPath } from 'node:url';

const ROOT = path.resolve(path.dirname(fileURLToPath(import.meta.url)), '..');
const OUT = path.join(ROOT, 'public', 'areas-catalog.json');
const CSV_URL = 'https://raw.githubusercontent.com/bilal-webdev/india-postal-pincode-dataset/main/csv/india-postal-lgd-mapping.csv';

const norm = (s) => String(s || '').toLowerCase().replace(/[^a-z0-9]/g, '');

const STATE_ALIASES = {
  dadraandnagarhavelianddamananddiu: 'dadraandnagarhavelidamananddiu',
};

/** Explicit spellings / renames between india-state-district and India Post.
 * Key: "<norm(pkg state)>|<norm(pkg district)>", value: norm(postal district). */
const DISTRICT_ALIASES = {
  // Andhra Pradesh
  'andhrapradesh|allurisitharamaraju': 'allurisitaramaraju',
  'andhrapradesh|konaseema': 'drbrambedkarkonaseema',
  'andhrapradesh|nandamuritarakaramaorao': 'ntr',
  'andhrapradesh|anantapur': 'ananthapuramu',
  'andhrapradesh|srisathyaysr': 'ysr',
  // Assam
  'assam|darrang': 'darang',
  'assam|kamrup': 'kamruprural',
  'assam|kamrupmetropolitan': 'kamrupmetro',
  'assam|karimganj': 'sribhumi',
  'assam|morigaon': 'marigaon',
  'assam|sivasagar': 'sibsagar',
  'assam|southsalmaramankachar': 'southsalmara',
  'assam|westkarbianglong': 'westkarbianaglong',
  // Bihar
  'bihar|eastchamparan': 'purbachamparan',
  'bihar|westchamparan': 'pashchimchamparan',
  'bihar|kaimur': 'kaimurbhabua',
  // Chhattisgarh
  'chhattisgarh|balodabazarbhatapara': 'balodabazar',
  'chhattisgarh|dantewada': 'dakshinbastardantewara',
  'chhattisgarh|gariaband': 'gariyaband',
  'chhattisgarh|gaurellapendramarwahi': 'gaurelapendramarwahi',
  'chhattisgarh|kabirdham': 'kawardhakabirdham',
  'chhattisgarh|kanker': 'uttarbastarkanker',
  // Gujarat
  'gujarat|ahmedabad': 'ahmadabad',
  'gujarat|aravalli': 'arvalli',
  'gujarat|chhotaudaipur': 'chhotaudepur',
  'gujarat|dang': 'dangs',
  'gujarat|kutch': 'kachchh',
  'gujarat|mehsana': 'mahesana',
  'gujarat|panchmahal': 'panchmahals',
  // Haryana
  'haryana|charkhidadri': 'charkidadri',
  // Himachal Pradesh
  'himachalpradesh|lahaulandspiti': 'lahulspiti',
  // Jharkhand
  'jharkhand|hazaribag': 'hazaribagh',
  'jharkhand|seraikelakharsawan': 'saraikelakharsawan',
  // Karnataka
  'karnataka|ballari': 'ballari',
  'karnataka|belgaum': 'belagavi',
  'karnataka|bangalorerural': 'bengalururural',
  'karnataka|bangaloreurban': 'bengaluruurban',
  'karnataka|chikkaballapur': 'chikkaballapura',
  'karnataka|chikmagalur': 'chikkamagaluru',
  'karnataka|davanagere': 'davangere',
  'karnataka|gulbarga': 'kalaburagi',
  'karnataka|koppala': 'koppal',
  'karnataka|mysore': 'mysuru',
  'karnataka|shimoga': 'shivamogga',
  // Madhya Pradesh
  'madhyapradesh|khandwaeastnimar': 'khandwa',
  'madhyapradesh|khargonewestnimar': 'khargone',
  'madhyapradesh|narsinghpur': 'narsimhapur',
  // Maharashtra
  'maharashtra|ahmednagar': 'ahilyanagar',
  'maharashtra|aurangabad': 'chhatrapatisambhajinagar',
  'maharashtra|mumbaicity': 'mumbai',
  'maharashtra|osmanabad': 'dharashiv',
  // Odisha
  'odisha|angul': 'anugul',
  'odisha|boudhbauda': 'boudh',
  'odisha|bargarhbaragarh': 'bargarh',
  'odisha|debagarhdeogarh': 'deogarh',
  'odisha|jajpur': 'jajapur',
  'odisha|kendujhar': 'keonjharkendujhar',
  'odisha|nabarangpur': 'nabarangapur',
  'odisha|nuapada': 'nuaparha',
  'odisha|rayagada': 'rayagarha',
  'odisha|subarnapursonepur': 'subarnapur',
  // Punjab
  'punjab|sahibzadaajitsinghnagar': 'sasnagarsahibzadaajitsinghnagar',
  // Rajasthan
  'rajasthan|chittorgarh': 'chittaurgarh',
  'rajasthan|dholpur': 'dhaulpur',
  'rajasthan|sriganganagar': 'ganganagar',
  'rajasthan|jhunjhunu': 'jhunjhunun',
  'rajasthan|jalore': 'jalor',
  // Sikkim (postal snapshot uses the older district names)
  'sikkim|eastsikkim': 'gangtok',
  'sikkim|westsikkim': 'gyalshing',
  'sikkim|northsikkim': 'mangan',
  'sikkim|southsikkim': 'namchi',
  // Tamil Nadu
  'tamilnadu|kanchipuram': 'kancheepuram',
  'tamilnadu|kanyakumari': 'kanniyakumari',
  'tamilnadu|nilgiris': 'thenilgiris',
  'tamilnadu|tirupattur': 'tirupathur',
  'tamilnadu|tiruvarur': 'thiruvarur',
  // Telangana
  'telangana|hanamkonda': 'hanumakonda',
  'telangana|jayashankarbhupalpally': 'jayashankarbhupalpalli',
  'telangana|kumurambheemasifabad': 'kumurambheem',
  // Tripura
  'tripura|gomati': 'gomti',
  // Uttar Pradesh
  'uttarpradesh|allahabad': 'prayagraj',
  'uttarpradesh|bagpat': 'baghpat',
  'uttarpradesh|faizabad': 'ayodhya',
  'uttarpradesh|lakhimpurkheri': 'kheri',
  'uttarpradesh|maharajganj': 'mahrajganj',
  'uttarpradesh|shravasti': 'shrawasti',
  // Uttarakhand
  'uttarakhand|didihat': 'pithoragarh',
  'uttarakhand|ranikhet': 'almora',
  // West Bengal
  'westbengal|paschimbardhaman': 'paschimbarddhaman',
  'westbengal|purbabardhaman': 'purbabarddhaman',
  'westbengal|coochbehar': 'kochbihar',
  'westbengal|hooghly': 'hugli',
  'westbengal|purulia': 'puruliya',
  // Andaman and Nicobar Islands
  'andamanandnicobarislands|nicobar': 'nicobars',
  'andamanandnicobarislands|southandaman': 'southandamans',
  // Jammu and Kashmir
  'jammuandkashmir|budgam': 'badgam',
  'jammuandkashmir|bandipore': 'bandipura',
  'jammuandkashmir|baramulla': 'baramula',
  'jammuandkashmir|poonch': 'punch',
  'jammuandkashmir|rajouri': 'rajauri',
  'jammuandkashmir|reasi': 'riasi',
  'jammuandkashmir|shopian': 'shupiyan',
  // Delhi
  'delhi|centraldelhi': 'central',
  'delhi|eastdelhi': 'east',
  'delhi|northdelhi': 'north',
  'delhi|northeastdelhi': 'northeast',
  'delhi|northwestdelhi': 'northwest',
  'delhi|shahdaradistrict': 'shahdara',
  'delhi|southdelhi': 'south',
  'delhi|southeastdelhi': 'southeast',
  'delhi|southwestdelhi': 'southwest',
  'delhi|westdelhi': 'west',
};

/** State name differences in the `india-pincode` dataset. */
const LOCALITY_STATE_ALIASES = {
  dadraandnagarhavelianddamananddiu: 'thedadraandnagarhavelianddamananddiu',
};

/** District spelling/renames specific to `india-pincode`.
 * Key: "<norm(pkg state)>|<norm(pkg district)>", value: norm(locality district). */
const LOCALITY_DISTRICT_ALIASES = {
  'andhrapradesh|visakhapatnam': 'visakhapatnamam',
  'andhrapradesh|srisathyaysr': 'srisathya',
  'andhrapradesh|sripottisriramulunellore': 'spsrnellore',
  'andhrapradesh|nandamuritarakaramaorao': 'ntr',
  'arunachalpradesh|upperdibangvalley': 'dibangvalley',
  'assam|southsalmaramankachar': 'southsalmaramancachar',
  'bihar|eastchamparan': 'purbachamparan',
  'chhattisgarh|gaurellapendramarwahi': 'gaurellapendramarwahi',
  'gujarat|dahod': 'dohad',
  'himachalpradesh|lahaulandspiti': 'lahulandspiti',
  'jharkhand|eastsinghbhum': 'eastsinghbum',
  'jharkhand|sahibganj': 'sahebganj',
  'karnataka|bellary': 'ballari',
  'karnataka|vijayanagara': 'vijaynagar',
  'madhyapradesh|narmadapuram': 'eastnimar',
  'madhyapradesh|khandwaeastnimar': 'eastnimar',
  'madhyapradesh|narsinghpur': 'narsinghpur',
  'odisha|balasore': 'baleshwar',
  'odisha|jagatsinghpur': 'jagatsinghapur',
  'odisha|kendujhar': 'kendujhar',
  'odisha|subarnapursonepur': 'sonepur',
  'punjab|firozpur': 'firozepur',
  'punjab|sahibzadaajitsinghnagar': 'sasnagar',
  'sikkim|eastsikkim': 'eastdistrict',
  'sikkim|westsikkim': 'westdistrict',
  'sikkim|northsikkim': 'northdistrict',
  'sikkim|southsikkim': 'southdistrict',
  'tamilnadu|thoothukudi': 'tuticorin',
  'tamilnadu|tiruvallur': 'thiruvallur',
  'tamilnadu|viluppuram': 'villupuram',
  'telangana|jagtial': 'jagitial',
  'telangana|jangaon': 'jangoan',
  'telangana|jayashankarbhupalpally': 'jayashankarbhupalapally',
  'telangana|mahbubnagar': 'mahabubnagar',
  'uttarpradesh|santkabirnagar': 'santkabeernagar',
  'uttarakhand|udhamsinghnagar': 'udamsinghnagar',
  'westbengal|coochbehar': 'coochbehar',
  'westbengal|dakshindinajpur': 'dinajpurdakshin',
  'westbengal|uttardinajpur': 'dinajpuruttar',
  'westbengal|north24parganas': '24paraganasnorth',
  'westbengal|south24parganas': '24paraganassouth',
  'westbengal|paschimmedinipur': 'medinipurwest',
  'westbengal|purbamedinipur': 'medinipureast',
  'jammuandkashmir|bandipore': 'bandipora',
  'ladakh|leh': 'lehladakh',
  'lakshadweep|lakshadweep': 'lakshadweepdistrict',
  'puducherry|mah': 'mahe',
  'puducherry|puducherry': 'pondicherry',
};

/** Words that mark an office name as an institution or street rather than a locality. */
const NON_LOCALITY_WORDS = /\b(?:univeristy|university|vishwavidyalaya|college|school|shala|hospital|dispensary|clinic|bank|police|court|secretariat|assembly|parliament|ministry|directorate|commissioner|collectorate|treasury|customs|excise|passport|telegraph|telecom|airport|railway|stn|station|bus stand|stand|industrial estate|indl estate|indl area|factory|training command|air force|navy|army|camp|lines|barracks|hostel|ashram|museum|library|institute|academy|office|offices|counter|road|street|avenue|boulevard|marg|lane|salai|sarani|gali|chowrastha|sabha|bridge|circle|board|building|bldg|records|patrika|market|corporation|polytechnic|technical|bhavan|bhawan|exchange|telephone|zone|campus|cbpo|dpi|mdo|ndso|dso|ndc|h o|s o|b o|p o)\b/i;

/** Cap extremely large districts so react-select stays snappy (curated areas are added on top). */
const MAX_AREAS = 300;

const NOISE = new Set([
  'na', 'n.a', 'none', 'nill', 'nil', 'unknown', 'other', 'others', 'tbc',
]);
const KEEP_UPPER = new Set([
  'DLF', 'NTR', 'BHEL', 'SAS', 'HUDCO', 'NSG', 'CESU', 'BSNL', 'ONGC', 'IOCL',
  'NTPC', 'SECL', 'BCCL', 'SAIL', 'AIIMS', 'IIT', 'NIT', 'DRDO', 'ISRO', 'HAL',
  'BEL', 'BHEL', 'HMT', 'ITI', 'PSU', 'RTO', 'CTO', 'SP', 'DM', 'SDM', 'SDMO',
  'NH', 'SH', 'MDR', 'PMGSY', 'JNNURM', 'AMRUT', 'NPA', 'PHE', 'PHED', 'RWS',
  'IB', 'BSF', 'CRPF', 'CISF', 'ITBP', 'SSB', 'NIA', 'CBI', 'ED', 'SEBI',
]);
const TRAILING_TOKENS = /\s*\b(?:taluk|tahsil|tehsil|block|sub\s*tehsil|sub\s*division|subdivision|circle|ho|so|bo|s\.?o\.?|b\.?o\.?|h\.?o\.?|rs|r\.?s\.?)\s*$/i;

function cleanArea(raw) {
  let s = String(raw || '').trim();
  if (!s || NOISE.has(s.toLowerCase().replace(/[.\s]+/g, ''))) return '';
  s = s.replace(/["'\\]+/g, '').replace(/\s+/g, ' ').trim();
  s = s.replace(TRAILING_TOKENS, '').trim();
  if (!s || NOISE.has(s.toLowerCase().replace(/[.\s]+/g, ''))) return '';
  if (s.length < 2 || s.length > 120) return '';
  // Title case all-caps names, preserving known acronyms and hyphenated parts.
  if (s === s.toUpperCase()) {
    s = s.split(/([-\s/]+)/).map((part) => {
      if (/^[-\s/]+$/.test(part)) return part;
      const compact = part.replace(/[^A-Z0-9]/g, '');
      if (KEEP_UPPER.has(compact)) return part;
      if (/^\d+$/.test(part)) return part;
      return part.toLowerCase().replace(/(^|[^a-z0-9])([a-z])/g, (_, a, b) => a + b.toUpperCase());
    }).join('');
  }
  return s;
}

function cleanLocality(raw) {
  let s = String(raw || '').trim();
  s = s.replace(/\([^)]*\)/g, ' '); // strip "(Chennai)", "(Bengaluru)" qualifiers
  s = s.replace(/\s*\b(?:sub[\s-]*office|head[\s-]*office|branch[\s-]*office|post[\s-]*office|g\.?p\.?o\.?|s\.?o\.?|h\.?o\.?|b\.?o\.?|p\.?o\.?|mdo|ndso|dso|ndc|h\s?o|s\s?o|b\s?o|p\s?o)\b.*$/i, '');
  s = s.replace(/^(.{4,}?)\s+(?:north|south|east|west)?\s*delhi$/i, '$1');
  s = s.replace(/["'\\,]+/g, ' ').replace(/\s+/g, ' ').trim();
  s = s.replace(/\b[A-Z]{5,}\b/g, ' ').replace(/\s+/g, ' ').trim(); // opaque uppercase codes
  if (!s || /^\d/.test(s) || NON_LOCALITY_WORDS.test(s)) return '';
  if (s.length < 3 || s.length > 60) return '';
  const compact = norm(s);
  // Drop opaque short/long uppercase codes (e.g. "DPI", "MMTCSTC").
  if (!/[aeiou]/.test(compact) && (compact.length <= 5 || compact.length >= 7)) return '';
  return cleanArea(s);
}

/** Add a cleaned name to a compact-keyed map, preferring the shortest readable form. */
function putArea(map, clean) {
  if (!clean) return;
  const compact = norm(clean);
  const prev = map.get(compact);
  if (!prev || clean.length < prev.length
    || (clean.length === prev.length && / /.test(clean) && !/ /.test(prev))) {
    map.set(compact, clean);
  }
}

/** Load inner-city locality names from the `india-pincode` module's dataset. */
function loadLocalities() {
  const gzPath = path.join(ROOT, 'node_modules', 'india-pincode', 'data', 'pincodes.json.gz');
  if (!fs.existsSync(gzPath)) {
    console.warn('india-pincode data not found; skipping locality extraction. Run npm install.');
    return { main: new Map(), branch: new Map() };
  }
  const records = JSON.parse(zlib.gunzipSync(fs.readFileSync(gzPath)).toString());
  const main = new Map();
  const branch = new Map();
  for (const r of records) {
    const sk = norm(LOCALITY_STATE_ALIASES[norm(r.s)] || STATE_ALIASES[norm(r.s)] || r.s);
    const dk = norm(r.i);
    if (sk === 'na' || dk === 'na') continue;
    const key = `${sk}|${dk}`;
    const isMain = ['SO', 'HO', 'GPO', 'PO'].includes(r.t);
    const target = isMain ? main : branch;
    if (!target.has(key)) target.set(key, new Map());
    putArea(target.get(key), cleanLocality(r.o));
  }
  return { main, branch };
}

function parseCSV(text) {
  const rows = [];
  let row = [];
  let field = '';
  let inQuotes = false;
  for (let i = 0; i < text.length; i += 1) {
    const c = text[i];
    if (inQuotes) {
      if (c === '"') {
        if (text[i + 1] === '"') { field += '"'; i += 1; }
        else inQuotes = false;
      } else field += c;
    } else if (c === '"') inQuotes = true;
    else if (c === ',') { row.push(field); field = ''; }
    else if (c === '\n' || c === '\r') {
      if (c === '\r' && text[i + 1] === '\n') i += 1;
      row.push(field);
      field = '';
      if (row.some((x) => x.trim())) rows.push(row);
      row = [];
    } else field += c;
  }
  row.push(field);
  if (row.some((x) => x.trim())) rows.push(row);
  return rows;
}

async function loadCSV(csvPath) {
  if (csvPath) return fs.readFileSync(csvPath, 'utf8');
  const res = await fetch(CSV_URL);
  if (!res.ok) throw new Error(`Failed to download postal CSV: ${res.status}`);
  return res.text();
}

async function main() {
  const csvArgIndex = process.argv.indexOf('--csv');
  const csvPath = csvArgIndex >= 0 ? process.argv[csvArgIndex + 1] : '';
  const text = await loadCSV(csvPath);
  const rows = parseCSV(text);
  const header = rows.shift();
  const idx = (name) => header.findIndex((h) => h.trim().toLowerCase() === name);
  const iState = idx('state');
  const iDistrict = idx('district');
  const iBlocks = idx('blocks');
  if (iState < 0 || iDistrict < 0 || iBlocks < 0) {
    throw new Error('Unexpected CSV header: ' + header.join(','));
  }

  // Aggregate all cleaned block names by (state, district).
  // Dedupe on the compact form so spelling/spacing variants like
  // "Bangalore North" / "Bangalorenorth" / "Banglorenorth" collapse to one.
  const byKey = new Map();
  for (const r of rows) {
    const stateKey = norm(STATE_ALIASES[norm(r[iState])] || r[iState]);
    const districtKey = norm(r[iDistrict]);
    let list;
    try {
      const parsed = JSON.parse(r[iBlocks]);
      list = Array.isArray(parsed) ? parsed : [];
    } catch {
      list = [r[iBlocks]];
    }
    const key = `${stateKey}|${districtKey}`;
    if (!byKey.has(key)) byKey.set(key, new Map());
    const map = byKey.get(key);
    for (const raw of list) putArea(map, cleanArea(raw));
  }

  const localities = loadLocalities();

  // Map to the exact state/district names from india-state-district.
  const pkg = await import('india-state-district');
  const catalog = {};
  let matchedLocality = 0;
  let matchedBlocks = 0;
  let total = 0;
  let totalAreas = 0;
  let fallback = 0;
  for (const s of pkg.getAllStates()) {
    const stateKey = norm(s.name);
    const localityStateKey = LOCALITY_STATE_ALIASES[stateKey] || STATE_ALIASES[stateKey] || stateKey;
    const blockStateKey = STATE_ALIASES[stateKey] || stateKey;
    for (const d of pkg.getDistricts(s.code)) {
      total += 1;
      const districtKey = norm(d);
      const alias = DISTRICT_ALIASES[`${stateKey}|${districtKey}`];
      const postalKey = `${blockStateKey}|${alias || districtKey}`;
      if (alias && !byKey.has(postalKey)) {
        console.warn(`Unmatched block alias: ${stateKey}|${districtKey} -> ${postalKey}`);
      }
      const blockAreas = byKey.get(postalKey) || new Map();

      const locAlias = LOCALITY_DISTRICT_ALIASES[`${stateKey}|${districtKey}`];
      const localityKeys = [...new Set(
        [districtKey, alias, locAlias].filter(Boolean).map((dk) => `${localityStateKey}|${dk}`),
      )];
      const pick = (source) => {
        for (const k of localityKeys) {
          const found = source.get(k);
          if (found && found.size) return found;
        }
        return null;
      };
      let locMap = pick(localities.main);
      let usedBranch = false;
      if (!locMap) {
        locMap = pick(localities.branch);
        usedBranch = !!locMap;
      }

      // Inner-city localities first, then block/taluka names, deduped.
      const seen = new Set();
      const combined = [];
      for (const area of [...(locMap ? locMap.values() : []), ...blockAreas.values()]) {
        const k = norm(area);
        if (seen.has(k)) continue;
        seen.add(k);
        combined.push(area);
      }
      const sorted = combined.sort((a, b) => a.localeCompare(b));
      if (locMap) matchedLocality += 1;
      if (blockAreas.size) matchedBlocks += 1;
      if (sorted.length === 0) {
        // New districts absent from both snapshots: seed with the district
        // itself so the dropdown is never empty; custom entry remains available.
        sorted.push(d);
        fallback += 1;
      }
      catalog[`${stateKey}|${districtKey}`] = sorted.slice(0, MAX_AREAS);
      totalAreas += catalog[`${stateKey}|${districtKey}`].length;
      if (usedBranch) console.log(`Branch-only locality fallback: ${s.name} | ${d}`);
    }
  }

  fs.mkdirSync(path.dirname(OUT), { recursive: true });
  fs.writeFileSync(OUT, JSON.stringify(catalog));
  const bytes = fs.statSync(OUT).size;
  console.log(`Generated ${OUT}`);
  console.log(`Districts: ${matchedLocality}/${total} with localities (india-pincode), ${matchedBlocks}/${total} with blocks`);
  console.log(`Fallback-only districts: ${fallback}`);
  console.log(`Areas: ${totalAreas}, size: ${(bytes / 1024).toFixed(1)} KB`);
}

main().catch((e) => { console.error(e); process.exitCode = 1; });
