from __future__ import annotations

from backend.app.ai.llm_router import llm_router

# Verified built-in city catalogs for instant zero-latency expansion worldwide
STATE_CITY_CATALOG: dict[str, list[str]] = {
    "california": [
        "Los Angeles", "San Diego", "San Jose", "San Francisco", "Fresno",
        "Sacramento", "Long Beach", "Oakland", "Bakersfield", "Anaheim",
        "Santa Ana", "Riverside", "Stockton", "Irvine", "Chula Vista",
        "Fremont", "San Bernardino", "Modesto", "Fontana", "Moreno Valley",
        "Santa Clarita", "Oxnard", "Huntington Beach", "Glendale", "Ontario",
        "Elk Grove", "Santa Rosa", "Rancho Cucamonga", "Oceanside", "Garden Grove",
        "Lancaster", "Palmdale", "Salinas", "Hayward", "Pasadena",
    ],
    "texas": [
        "Houston", "San Antonio", "Dallas", "Austin", "Fort Worth",
        "El Paso", "Arlington", "Corpus Christi", "Plano", "Lubbock",
        "Laredo", "Irving", "Garland", "Frisco", "McKinney",
        "Amarillo", "Grand Prairie", "Brownsville", "Killeen", "Pasadena",
        "Mesquite", "McAllen", "Denton", "Midland", "Waco",
        "Carrollton", "Round Rock", "Abilene", "Pearland", "Richardson",
        "Odessa", "Sugar Land", "Beaumont", "League City", "Tyler",
    ],
    "florida": [
        "Jacksonville", "Miami", "Tampa", "Orlando", "St. Petersburg",
        "Hialeah", "Port St. Lucie", "Cape Coral", "Tallahassee", "Fort Lauderdale",
        "Pembroke Pines", "Hollywood", "Gainesville", "Miramar", "Coral Springs",
        "Lehigh Acres", "Palm Bay", "Clearwater", "West Palm Beach", "Brandon",
        "Spring Hill", "Miami Gardens", "Pompano Beach", "Lakeland", "Davie",
        "Boca Raton", "Sunrise", "Deltona", "Plantation", "Palm Coast",
        "Deerfield Beach", "Fort Myers", "Melbourne", "Largo", "Boynton Beach",
    ],
    "new york": [
        "New York City", "Buffalo", "Yonkers", "Rochester", "Syracuse",
        "Albany", "New Rochelle", "Mount Vernon", "Schenectady", "Utica",
        "White Plains", "Troy", "Niagara Falls", "Binghamton", "Freeport",
        "Valley Stream", "Long Beach", "Spring Valley", "Rome", "Ithaca",
        "Poughkeepsie", "North Tonawanda", "Jamestown", "Elmira", "Newburgh",
        "Middletown", "Auburn", "Watertown", "Glen Cove", "Saratoga Springs",
        "Kingston", "Peekskill", "Lockport", "Plattsburgh", "Cortland",
    ],
    "illinois": [
        "Chicago", "Aurora", "Joliet", "Naperville", "Rockford",
        "Elgin", "Springfield", "Peoria", "Champaign", "Waukegan",
        "Cicero", "Bloomington", "Arlington Heights", "Evanston", "Schaumburg",
        "Bolingbrook", "Decatur", "Palatine", "Skokie", "Des Plaines",
        "Orland Park", "Tinley Park", "Oak Lawn", "Berwyn", "Mount Prospect",
        "Normal", "Wheaton", "Hoffman Estates", "Oak Park", "Downers Grove",
    ],
    "georgia": [
        "Atlanta", "Augusta", "Columbus", "Macon", "Savannah",
        "Athens", "Sandy Springs", "South Fulton", "Roswell", "Johns Creek",
        "Warner Robins", "Albany", "Alpharetta", "Marietta", "Valdosta",
        "Smyrna", "Brookhaven", "Dunwoody", "Stonecrest", "Peachtree Corners",
        "Gainesville", "Newnan", "Milton", "Douglasville", "Kennesaw",
        "Statesboro", "Lawrenceville", "Duluth", "LaGrange", "Stockbridge",
    ],
    "arizona": [
        "Phoenix", "Tucson", "Mesa", "Chandler", "Gilbert",
        "Glendale", "Scottsdale", "Peoria", "Tempe", "Surprise",
        "Goodyear", "Buckeye", "Yuma", "Avondale", "Flagstaff",
        "Queen Creek", "Maricopa", "Casa Grande", "Lake Havasu City", "Marana",
        "Prescott", "Sierra Vista", "Bullhead City", "Prescott Valley", "Apache Junction",
        "Oro Valley", "El Mirage", "Kingman", "San Luis", "Florence",
    ],
    "washington": [
        "Seattle", "Spokane", "Tacoma", "Vancouver", "Bellevue",
        "Kent", "Everett", "Renton", "Spokane Valley", "Federal Way",
        "Yakima", "Bellingham", "Kirkland", "Kennewick", "Auburn",
        "Pasco", "Redmond", "Marysville", "Sammamish", "Lakewood",
        "Richland", "Shoreline", "Olympia", "Lacey", "Burien",
        "Bothell", "Edmonds", "Bremerton", "Puyallup", "Issaquah",
    ],
    "ontario": [
        "Toronto", "Ottawa", "Mississauga", "Brampton", "Hamilton",
        "London", "Markham", "Vaughan", "Kitchener", "Windsor",
        "Richmond Hill", "Oakville", "Burlington", "Greater Sudbury", "Oshawa",
        "Barrie", "St. Catharines", "Cambridge", "Kingston", "Guelph",
        "Whitby", "Ajax", "Milton", "Thunder Bay", "Waterloo",
        "Brantford", "Chatham-Kent", "Pickering", "Niagara Falls", "Peterborough",
    ],
    "united kingdom": [
        "London", "Birmingham", "Manchester", "Leeds", "Glasgow",
        "Liverpool", "Bristol", "Sheffield", "Edinburgh", "Leicester",
        "Coventry", "Bradford", "Cardiff", "Belfast", "Nottingham",
        "Kingston upon Hull", "Newcastle upon Tyne", "Stoke-on-Trent", "Southampton", "Derby",
        "Portsmouth", "Brighton", "Plymouth", "Northampton", "Reading",
        "Luton", "Wolverhampton", "Bolton", "Aberdeen", "Bournemouth",
    ],
    "uae": [
        "Dubai", "Abu Dhabi", "Sharjah", "Al Ain", "Ajman",
        "Ras Al Khaimah", "Fujairah", "Umm Al Quwain", "Khor Fakkan", "Kalba",
        "Jebel Ali", "Dibba Al-Fujairah", "Madinat Zayed", "Ruwais", "Liwa Oasis",
        "Dhaid", "Ghayathi", "Al Mirfa", "Hatta", "Masafi",
        "Al Jazirah Al Hamra", "Sila", "Delma Island", "Al Rams", "Sweihan",
        "Al Madam", "Al Hamriyah", "Dibba Al-Hisn", "Al Quaa", "Muzairah",
    ],
}


def expand_state_to_cities(state_or_region: str, count: int = 30) -> list[str]:
    """
    Expands a single State, Province, or Region name (e.g., 'California') into `count`
    unique 'City, State' locations for multi-tab worldwide Facebook Marketplace publishing.
    """
    clean_region = " ".join(state_or_region.strip().split()) or "California"
    key = clean_region.lower()
    target_count = max(1, min(int(count), 60))

    # 1. Check built-in verified catalog first
    matched_cities: list[str] = []
    for catalog_key, cities in STATE_CITY_CATALOG.items():
        if catalog_key == key or catalog_key in key or key in catalog_key:
            matched_cities = list(cities)
            break

    # 2. If region is not in built-in catalog, query Non-Claude LLM Router dynamically
    if len(matched_cities) < target_count:
        parsed, _ = llm_router.generate_structured(
            system_prompt=(
                "You are a global geography assistant. Return ONLY valid JSON with a list of "
                f"at least {target_count} real major & mid-size cities/towns inside the requested "
                'state, province, or country: {"cities": ["City 1", "City 2", ...]}'
            ),
            user_prompt=f"State / Region / Country: {clean_region}\nCount needed: {target_count}",
        )
        if parsed and isinstance(parsed.get("cities"), list):
            for c in parsed["cities"]:
                c_str = str(c).strip()
                if c_str and c_str not in matched_cities:
                    matched_cities.append(c_str)

    # 3. Deterministic fallback if offline and region unknown
    if not matched_cities:
        matched_cities = [
            f"{clean_region} Central",
            f"North {clean_region}",
            f"South {clean_region}",
            f"East {clean_region}",
            f"West {clean_region}",
        ]

    # Expand with surrounding metro areas if catalog has slightly fewer than target_count
    result: list[str] = []
    idx = 0
    while len(result) < target_count:
        base_city = matched_cities[idx % len(matched_cities)]
        if idx < len(matched_cities):
            formatted = f"{base_city}, {clean_region}" if clean_region.lower() not in base_city.lower() else base_city
        else:
            zone = ["North", "South", "Metro", "Downtown", "West"][(idx // len(matched_cities)) % 5]
            formatted = f"{zone} {base_city}, {clean_region}"
        if formatted not in result:
            result.append(formatted)
        idx += 1

    return result[:target_count]
