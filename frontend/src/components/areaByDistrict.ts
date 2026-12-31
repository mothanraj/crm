/** Main areas / neighbourhoods for the Project List AreaSelect.
 *
 * Curated lists lead with well-known localities (all 38 Tamil Nadu districts
 * plus major metros). They are merged with public/areas-catalog.json —
 * generated from the `india-pincode` module's 165k India Post offices
 * (inner-city SO/HO localities) and the India Post block/taluka dataset,
 * covering all 36 states/UTs and 772 districts. AreaSelect also lets admins
 * type a custom area for any district.
 */

const norm = (s: string) => (s || '').toLowerCase().replace(/[^a-z0-9]/g, '');

/** Curated main areas, keyed by "<normalized state>|<normalized district>"
 * using the exact names from `india-state-district`. */
const CURATED_AREAS: Record<string, string[]> = {
  // ── Tamil Nadu: all 38 districts ────────────────────────────────────────
  'tamil nadu|ariyalur': [
    'Ariyalur', 'Jayankondam', 'Andimadam', 'Sendurai', 'Udayarpalayam', 'T. Palani',
  ],
  'tamil nadu|chengalpattu': [
    'Chengalpattu', 'Tambaram', 'Guduvanchery', 'Vandalur', 'Urappakkam',
    'Kelambakkam', 'Thiruporur', 'Madurantakam', 'Mamallapuram', 'Muttukadu',
  ],
  'tamil nadu|chennai': [
    'Adyar', 'Anna Nagar', 'Ashok Nagar', 'Besant Nagar', 'Chromepet',
    'Egmore', 'George Town', 'Guindy', 'K. K. Nagar', 'Kodambakkam',
    'Kolathur', 'Kotturpuram', 'Kovilambakkam', 'Madipakkam', 'Mylapore',
    'Nanganallur', 'Nungambakkam', 'Pallavaram', 'Pammal', 'Perambur',
    'Royapettah', 'Saidapet', 'Santhome', 'Selaiyur', 'Sholinganallur',
    'T. Nagar', 'Teynampet', 'Thiruvanmiyur', 'Triplicane', 'Velachery',
    'Villivakkam', 'Virugambakkam', 'Korattur', 'Madhavaram', 'Manali',
    'Thiruvottiyur', 'Poes Garden', 'Chetpet', 'Nandanam',
  ],
  'tamil nadu|coimbatore': [
    'R. S. Puram', 'Race Course', 'Gandhipuram', 'Saibaba Colony', 'Peelamedu',
    'Singanallur', 'Ganapathy', 'Saravanampatti', 'Koundampalayam', 'Vadavalli',
    'Thudiyalur', 'Podanur', 'Sulur', 'Kurichi', 'Madukkarai',
  ],
  'tamil nadu|cuddalore': [
    'Cuddalore', 'Neyveli', 'Panruti', 'Virudhachalam', 'Chidambaram',
    'Vadalur', 'Kurinjipadi', 'Parangipettai', 'Srimushnam', 'Thittakudi',
  ],
  'tamil nadu|dharmapuri': [
    'Dharmapuri', 'Hogenakkal', 'Adhiyaman Kottai', 'Palacode', 'Pennagaram',
    'Pappireddipatti', 'Harur', 'Karimangalam', 'Nallampalli',
  ],
  'tamil nadu|dindigul': [
    'Dindigul', 'Palani', 'Kodaikanal', 'Oddanchatram', 'Vedasandur',
    'Natham', 'Nilakottai', 'Batlagundu', 'Ayyampalayam', 'Reddiyarchatram',
  ],
  'tamil nadu|erode': [
    'Erode', 'Bhavani', 'Gobichettipalayam', 'Sathyamangalam', 'Perundurai',
    'Anthiyur', 'Kodumudi', 'Nambiyur', 'Vellakovil',
  ],
  'tamil nadu|kallakurichi': [
    'Kallakurichi', 'Chinnasalem', 'Sankarapuram', 'Ulundurpet',
    'Tirukovilur', 'Karunapuram',
  ],
  'tamil nadu|kanchipuram': [
    'Kanchipuram', 'Sriperumbudur', 'Uthiramerur', 'Walajabad', 'Thiruputhoor',
  ],
  'tamil nadu|kanyakumari': [
    'Nagercoil', 'Kanyakumari', 'Thuckalay', 'Colachel', 'Padmanabhapuram',
    'Kuzhithurai', 'Suchindram', 'Vattakottai', 'Muttom', 'Boothapandi',
  ],
  'tamil nadu|karur': [
    'Karur', 'Kulithalai', 'Krishnarayapuram', 'Pallapatti', 'Aravakurichi',
    'Pugalur', 'Thanthonimalai', 'Mayanur',
  ],
  'tamil nadu|krishnagiri': [
    'Krishnagiri', 'Hosur', 'Denkanikottai', 'Pochampalli', 'Uthangarai',
    'Bargur', 'Kelamangalam', 'Thally', 'Shoolagiri', 'Rayakottai',
  ],
  'tamil nadu|madurai': [
    'Madurai', 'Anna Nagar', 'K. K. Nagar', 'Goripalayam', 'Simmakkal',
    'Tallakulam', 'Vandiyur', 'Palanganatham', 'S. S. Colony', 'Othakadai',
    'Melamadai', 'Usilampatti', 'Vadipatti', 'Sholavandan', 'Thirumangalam',
  ],
  'tamil nadu|mayiladuthurai': [
    'Mayiladuthurai', 'Sirkazhi', 'Tharangambadi', 'Kuthalam',
    'Sembanarkoil', 'Vaitheeswarankoil', 'Thirukkadaiyur',
  ],
  'tamil nadu|nagapattinam': [
    'Nagapattinam', 'Sikkal', 'Velankanni', 'Vedaranyam', 'Thirukkuvalai',
    'Kilvelur',
  ],
  'tamil nadu|nilgiris': [
    'Ooty', 'Coonoor', 'Kotagiri', 'Gudalur', 'Wellington', 'Aruvankadu',
    'Ketti', 'Pandalur', 'Kundah',
  ],
  'tamil nadu|namakkal': [
    'Namakkal', 'Tiruchengode', 'Rasipuram', 'Kumarapalayam', 'Paramathi Velur',
    'Erumaipatti', 'Sendamangalam', 'Kolli Hills', 'Mohanur',
  ],
  'tamil nadu|perambalur': [
    'Perambalur', 'Arumbavur', 'Veppanthattai', 'Alathur', 'Pooluvapatti',
  ],
  'tamil nadu|pudukkottai': [
    'Pudukkottai', 'Aranthangi', 'Alangudi', 'Gandarvakottai', 'Illuppur',
    'Thirumayam', 'Avudaiyarkoil', 'Annavasal', 'Manalmelkudi',
  ],
  'tamil nadu|ramanathapuram': [
    'Ramanathapuram', 'Rameswaram', 'Paramakudi', 'Kamuthi', 'Keelakarai',
    'Mandapam', 'Mudukulathur', 'Thiruvadanai', 'Kadaladi',
  ],
  'tamil nadu|ranipet': [
    'Ranipet', 'Walajah', 'Arcot', 'Arakkonam', 'Sholinghur', 'Nemili',
    'Kalavai', 'Kaveripakkam', 'Timiri',
  ],
  'tamil nadu|salem': [
    'Salem', 'Omalur', 'Sankari', 'Edappadi', 'Attur', 'Mettur',
    'Yercaud', 'Valapady', 'Gangavalli', 'Vazhapadi',
  ],
  'tamil nadu|sivaganga': [
    'Sivaganga', 'Karaikudi', 'Manamadurai', 'Devakottai', 'Kalayarkoil',
    'Ilayangudi', 'Thirupathur', 'Singampunari',
  ],
  'tamil nadu|tenkasi': [
    'Tenkasi', 'Sankarankovil', 'Alangulam', 'Kadayanallur', 'Pavoorchatram',
    'Courtallam', 'Shencottai', 'Vasudevanallur', 'Puliyangudi', 'Kadayam',
  ],
  'tamil nadu|thanjavur': [
    'Thanjavur', 'Kumbakonam', 'Pattukkottai', 'Thiruvaiyaru', 'Orathanadu',
    'Peravurani', 'Budalur', 'Adiramapattinam', 'Swamimalai',
  ],
  'tamil nadu|theni': [
    'Theni', 'Periyakulam', 'Bodinayakanur', 'Cumbum', 'Uthamapalayam',
    'Andipatti', 'Chinnamanur', 'Gudalur',
  ],
  'tamil nadu|thoothukudi': [
    'Thoothukudi', 'Tiruchendur', 'Kovilpatti', 'Vilathikulam',
    'Srivaikuntam', 'Sathankulam', 'Ettayapuram', 'Ottapidaram',
  ],
  'tamil nadu|tirupattur': [
    'Tirupattur', 'Vaniyambadi', 'Ambur', 'Jolarpet', 'Natrampalli',
    'Alangayam',
  ],
  'tamil nadu|tiruchirappalli': [
    'Tiruchirappalli', 'Srirangam', 'Lalgudi', 'Manapparai', 'Thuraiyur',
    'Musiri', 'Thuvakudi', 'BHEL Township', 'Pullambadi',
  ],
  'tamil nadu|tirunelveli': [
    'Tirunelveli', 'Palayamkottai', 'Ambasamudram', 'Cheranmahadevi',
    'Vickramasingapuram', 'Papanasam', 'Kallidaikurichi', 'Radhapuram',
    'Valliyur', 'Nanguneri', 'Sattankulam', 'Thisayanvilai',
  ],
  'tamil nadu|tiruvallur': [
    'Tiruvallur', 'Avadi', 'Poonamallee', 'Ponneri', 'Gummidipoondi',
    'Thiruninravur', 'Thirumazhisai', 'Kadambattur', 'R. K. Pet',
    'Uthukottai',
  ],
  'tamil nadu|tiruvarur': [
    'Tiruvarur', 'Mannargudi', 'Needamangalam', 'Thiruthuraipoondi',
    'Kudavasal', 'Valangaiman', 'Koradacheri', 'Nannilam', 'Muthupet',
  ],
  'tamil nadu|tiruvannamalai': [
    'Tiruvannamalai', 'Arani', 'Cheyyar', 'Vandavasi', 'Polur', 'Chengam',
    'Desur', 'Thandrampet', 'Kilpennathur', 'Kalasapakkam',
  ],
  'tamil nadu|tiruppur': [
    'Tiruppur', 'Avinashi', 'Chennimalai', 'Kangayam', 'Dharapuram',
    'Udumalaipettai', 'Palladam', 'Madathukulam', 'Mulanur',
  ],
  'tamil nadu|vellore': [
    'Vellore', 'Katpadi', 'Gudiyatham', 'Bagayam', 'Sathuvachari',
    'Pernambut', 'Anandapuram', 'Kaniyambadi',
  ],
  'tamil nadu|viluppuram': [
    'Viluppuram', 'Tindivanam', 'Gingee', 'Vikravandi', 'Marakkanam',
    'Auroville', 'Olakkur', 'Annamangalam',
  ],
  'tamil nadu|virudhunagar': [
    'Virudhunagar', 'Sivakasi', 'Srivilliputhur', 'Rajapalayam',
    'Aruppukottai', 'Kariapatti', 'Tiruchuli', 'Watrap',
  ],

  // ── Major metro neighbourhoods across other states ────────────────────
  'karnataka|bangalore urban': [
    'Indiranagar', 'Koramangala', 'Jayanagar', 'Malleshwaram', 'Rajajinagar',
    'Whitefield', 'Electronic City', 'H. S. R. Layout', 'B. T. M. Layout',
    'Peenya', 'Yeshwanthpur', 'Hebbal', 'Yelahanka', 'Basavanagudi',
    'Banashankari', 'J. P. Nagar', 'Marathahalli', 'Bellandur',
    'Sarjapur Road', 'Kalyan Nagar', 'Ulsoor', 'M. G. Road', 'Shanti Nagar',
    'Wilson Garden', 'Bommasandra', 'Kengeri', 'Rajarajeshwari Nagar',
    'Seshadripuram', 'Vasanthnagar', 'Frazer Town', 'Anekal',
  ],
  'karnataka|dakshina kannada': [
    'Mangalore', 'Ullal', 'Surathkal', 'Panambur', 'Kadri', 'Hampankatta',
    'Kuloor', 'Bajpe', 'Bantwal', 'Puttur', 'Belthangady', 'Sullia',
    'Moodabidri',
  ],
  'kerala|ernakulam': [
    'Kochi', 'Fort Kochi', 'Mattancherry', 'Kakkanad', 'Edappally',
    'Aluva', 'Kalamassery', 'Vyttila', 'Kaloor', 'Panampilly Nagar',
    'Marine Drive', 'Thrikkakara', 'Perumbavoor', 'Kothamangalam',
    'Muvattupuzha', 'Kodungallur', 'Paravur',
  ],
  'kerala|thiruvananthapuram': [
    'Thiruvananthapuram', 'Kowdiar', 'Vellayambalam', 'Sasthamangalam',
    'Pattom', 'Palayam', 'Vizhinjam', 'Kazhakootam', 'Attingal',
    'Nedumangad', 'Neyyattinkara', 'Varkala',
  ],
  'maharashtra|mumbai city': [
    'Colaba', 'Nariman Point', 'Cuffe Parade', 'Fort', 'Marine Drive',
    'Churchgate', 'Ballard Estate', 'Malabar Hill', 'Walkeshwar', 'Girgaon',
    'Grant Road', 'Byculla', 'Mazgaon', 'Kalbadevi', 'Bhuleshwar',
  ],
  'maharashtra|mumbai suburban': [
    'Andheri', 'Bandra', 'Versova', 'Juhu', 'Powai', 'Borivali', 'Khar',
    'Santacruz', 'Vile Parle', 'Goregaon', 'Malad', 'Kandivali', 'Bhandup',
    'Mulund', 'Ghatkopar', 'Chembur', 'Kurla', 'Oshiwara', 'Lokhandwala',
    'Dadar', 'Matunga', 'Sion',
  ],
  'maharashtra|pune': [
    'Koregaon Park', 'Kalyani Nagar', 'Baner', 'Aundh', 'Wakad',
    'Hinjewadi', 'Shivajinagar', 'Camp', 'Kothrud', 'Warje', 'Swargate',
    'Hadapsar', 'Magarpatta', 'Viman Nagar', 'Yerwada', 'Kharadi',
    'Wagholi', 'Balewadi', 'Pashan',
  ],
  'telangana|hyderabad': [
    'Banjara Hills', 'Jubilee Hills', 'Madhapur', 'Hitech City',
    'Gachibowli', 'Kondapur', 'Kukatpally', 'Miyapur', 'Secunderabad',
    'Begumpet', 'Ameerpet', 'Charminar', 'Abids', 'Himayatnagar',
    'Nampally', 'Somajiguda', 'Dilsukhnagar', 'L. B. Nagar', 'Uppal',
    'Nizampet', 'Bachupally', 'Shamshabad',
  ],
  'west bengal|kolkata': [
    'Park Street', 'Esplanade', 'B. B. D. Bag', 'College Street',
    'Shyambazar', 'Baghbazar', 'Burrabazar', 'Sealdah', 'Maniktala',
    'Ultadanga', 'Salt Lake', 'New Town', 'Behala', 'Tollygunge',
    'Jadavpur', 'Garia', 'Lake Gardens', 'Ballygunge', 'Alipore',
    'Kalighat', 'Bhowanipore', 'Park Circus', 'Garden Reach', 'Kidderpore',
  ],
  'assam|kamrup metropolitan': [
    'Guwahati', 'Dispur', 'Paltan Bazar', 'Fancy Bazar', 'Pan Bazar',
    'Ganeshguri', 'Beltola', 'Lalganesh', 'Maligaon', 'Jalukbari',
    'Bhangagarh', 'Chandmari', 'Uzan Bazar', 'North Guwahati',
  ],
  'gujarat|ahmedabad': [
    'Navrangpura', 'Satellite', 'Prahlad Nagar', 'Paldi', 'Ellisbridge',
    'Maninagar', 'Bopal', 'Gota', 'Vastrapur', 'Thaltej', 'Bodakdev',
    'Vejalpur', 'Nikol', 'Naroda', 'Kankaria', 'Sarkhej',
  ],
  'gujarat|surat': [
    'Adajan', 'Pal', 'Vesu', 'Piplod', 'City Light', 'Athwa', 'Nanpura',
    'Chauty', 'Begumpura', 'Udhna', 'Katargam', 'Varachha', 'Limbayat',
  ],
  'andhra pradesh|visakhapatnam': [
    'Visakhapatnam', 'Gajuwaka', 'Madhurawada', 'Rushikonda', 'Bheemunipatnam',
    'Dwarapudi', 'Anakapalle', 'Pendurthi', 'Gopalapatnam', 'Seethammadhara',
  ],
  'delhi|new delhi': [
    'Connaught Place', 'Chanakyapuri', 'Dhaula Kuan', 'Karol Bagh',
    'Paharganj', 'Rajiv Chowk', 'Mandir Marg', 'Sansad Marg',
  ],
  'delhi|south delhi': [
    'Hauz Khas', 'Saket', 'Greater Kailash', 'Defense Colony', 'Vasant Kunj',
    'Mehrauli', 'Malviya Nagar', 'Lajpat Nagar', 'Khan Market',
    'Green Park', 'Panchsheel Park',
  ],
  'delhi|south west delhi': [
    'Dwarka', 'Janakpuri', 'Vikaspuri', 'Tilak Nagar', 'Najafgarh',
    'Palam', 'Delhi Cantt',
  ],
  'delhi|west delhi': [
    'Rajouri Garden', 'Punjabi Bagh', 'Patel Nagar', 'Naraina',
    'Subhash Nagar', 'Tilak Nagar',
  ],
  'delhi|central delhi': [
    'Chandni Chowk', 'Old Delhi', 'Rouse Avenue', 'Islampur', 'Daryaganj',
    'Turkman Gate', 'Ajmeri Gate',
  ],
  'delhi|east delhi': [
    'Laxmi Nagar', 'Mayur Vihar', 'Preet Vihar', 'Anand Vihar',
    'Karkardooma', 'Shakarpur', 'Vivek Vihar',
  ],
  'delhi|north west delhi': [
    'Rohini', 'Pitampura', 'Narela', 'Badli',
    'Kanjhawala', 'Bawana',
  ],
  'delhi|north delhi': [
    'Model Town', 'Gtb Nagar', 'Kamla Nagar', 'Burari', 'Yamuna Vihar',
    'Wazirabad', 'Majlis Park',
  ],
  'delhi|south east delhi': [
    'Okhla', 'Kalinagar', 'Sarita Vihar', 'Jasola', 'Madanpur Khadar',
    'Tughlakabad', 'Badarpur',
  ],
  'punjab|ludhiana': [
    'Sarabha Nagar', 'Model Town', 'Civil Lines',
    'Golden Gate', 'Ferozepur Road', 'Mall Road', 'Khanna', 'Jagraon',
    'Raikot', 'Samrala',
  ],
  'rajasthan|jaipur': [
    'Pink City', 'C-Scheme', 'Malviya Nagar', 'Vaishali Nagar',
    'Mansarovar', 'Raja Park', 'Bapu Bazar', 'Johari Bazar',
    'Amer', 'Sanganer', 'Jagatpura',
  ],
  'uttar pradesh|lucknow': [
    'Hazratganj', 'Gomti Nagar', 'Alambagh', 'Charbagh', 'Aminabad',
    'Sarojini Nagar', 'Indira Nagar', 'Malihabad', 'Mohanlalganj',
  ],
  'chandigarh|chandigarh': [
    'Sector 17', 'Sector 18', 'Sector 35', 'Sector 43', 'Elante',
    'Rock Garden', 'Sukhna Lake', 'Mohali', 'Panchkula', 'Kalka',
  ],
};

const CURATED_BY_KEY = new Map(
  Object.entries(CURATED_AREAS).map(([key, areas]) => [key, areas]),
);

let catalogPromise: Promise<Record<string, string[]>> | null = null;

function loadGeneratedCatalog(): Promise<Record<string, string[]>> {
  if (!catalogPromise) {
    catalogPromise = fetch(`${import.meta.env.BASE_URL}areas-catalog.json`)
      .then((r) => (r.ok ? r.json() : {}))
      .catch(() => ({}));
  }
  return catalogPromise;
}

/** Curated areas available immediately (before the generated catalog loads). */
export function getCuratedAreasForDistrict(state: string, district: string): string[] {
  return CURATED_BY_KEY.get(`${norm(state)}|${norm(district)}`) || [];
}

/** All main areas for a district: curated neighbourhoods first, followed by
 * India Post block/taluka names from the generated all-India catalog.
 * Returns [] only if neither has an entry; the picker still allows custom text. */
export async function getAreasForDistrict(state: string, district: string): Promise<string[]> {
  const key = `${norm(state)}|${norm(district)}`;
  const catalog = await loadGeneratedCatalog();
  const seen = new Set<string>();
  const out: string[] = [];
  for (const area of [...(CURATED_BY_KEY.get(key) || []), ...(catalog[key] || [])]) {
    const k = norm(area);
    if (!k || seen.has(k)) continue;
    seen.add(k);
    out.push(area);
  }
  return out;
}
