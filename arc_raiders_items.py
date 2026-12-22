"""Danh mục item ARC Raiders phục vụ gợi ý tự động (autocomplete) cho bot Discord."""

from typing import Iterable, List, Tuple

# Định dạng tuple: (giá_trị_tìm_kiếm_G2G, nhãn_danh_mục)
WEAPONS: List[str] = [
    # Assault Rifles
    "Arpeggio",
    "Bettina",
    "Kettle",
    "Rattler",
    "Tempest",
    # Battle Rifles
    "Aphelion",
    "Ferro",
    "Renegade",
    # SMGs
    "Bobcat",
    "Canto",
    "Stitcher",
    # Shotguns
    "Dolabra",
    "Il Toro",
    "Vulcano",
    # Pistols & Hand Cannons
    "Anvil",
    "Bantam",
    "Burletta",
    "Hairpin",
    "Venator",
    # LMGs
    "Torrente",
    # Sniper Rifles
    "Jupiter",
    "Osprey",
    # Special / Launchers
    "Equalizer",
    "Hullcracker",
]

ATTACHMENTS: List[str] = [
    # Muzzles
    "Compensator I",
    "Compensator II",
    "Compensator III",
    "Muzzle Brake I",
    "Muzzle Brake II",
    "Muzzle Brake III",
    "Extended Barrel I",
    "Extended Barrel II",
    "Extended Barrel III",
    "Silencer I",
    "Silencer II",
    "Silencer III",
    "Shotgun Choke I",
    "Shotgun Choke II",
    "Shotgun Choke III",
    "Shotgun Silencer",
    # Underbarrel Grips
    "Vertical Grip I",
    "Vertical Grip II",
    "Vertical Grip III",
    "Angled Grip I",
    "Angled Grip II",
    "Angled Grip III",
    "Horizontal Grip",
    # Magazines
    "Extended Light Mag I",
    "Extended Light Mag II",
    "Extended Light Mag III",
    "Extended Medium Mag I",
    "Extended Medium Mag II",
    "Extended Medium Mag III",
    "Extended Shotgun Mag I",
    "Extended Shotgun Mag II",
    "Extended Shotgun Mag III",
    # Stocks
    "Stable Stock I",
    "Stable Stock II",
    "Stable Stock III",
    "Lightweight Stock",
    "Padded Stock",
    # Exotic / Special Mods
    "Kinetic Converter",
    "Anvil Splitter",
]

GEAR_AND_AUGMENTS: List[str] = [
    # Shields
    "Light Shield",
    "Medium Shield",
    "Heavy Shield",
    "Shield Recharger",
    "Surge Shield Recharger",
    # Augments
    "Combat Mk.1",
    "Combat Mk.2",
    "Combat Mk.3 Aggressive",
    "Combat Mk.3 Flanking",
    "Looting Mk.1",
    "Looting Mk.2",
    "Looting Mk.3 Survivor",
    "Looting Mk.3 Safekeeper",
    "Tactical Mk.1",
    "Tactical Mk.2",
    "Tactical Mk.3",
]

GRENADES_AND_GADGETS: List[str] = [
    "Blaze Grenade",
    "Seeker Grenade",
    "Lure Grenade",
    "Tagging Grenade",
    "Smoke Grenade",
    "Pulse Mine",
    "Jolt Mine",
    "Gas Mine",
    "Explosive Mine",
    "Snap Hook",
    "Defibrillator",
    "Barricade Kit",
    "Remote Raider Flare",
    "Wolfpack",
]

ITEMS_AND_MATERIALS: List[str] = [
    "Herbal Bandage",
    "Bandage",
    "Light Gun Parts",
    "Medium Gun Parts",
    "Heavy Gun Parts",
    "Complex Gun Parts",
    "Keycard",
    "Blueprint",
]

# Các item phổ biến hiển thị trước khi người dùng chưa gõ gì
FEATURED_ITEMS: List[str] = [
    "Bobcat IV",
    "Bobcat IV full attachment",
    "Tempest IV",
    "Tempest IV full attachment",
    "Vulcano IV",
    "Vulcano IV full attachment",
    "Renegade IV",
    "Renegade IV full attachment",
    "Anvil",
    "Jupiter",
    "Equalizer",
    "Aphelion",
    "Bettina",
    "Hullcracker",
    "Osprey",
    "Venator",
    "Torrente",
    "Silencer III",
    "Kinetic Converter",
    "Anvil Splitter",
    "Heavy Shield",
    "Looting Mk.3 Survivor",
    "Snap Hook",
    "Defibrillator",
    "Blueprint",
]


def _build_catalog() -> List[Tuple[str, str]]:
    """Tạo danh sách (value, label) đã loại trùng lặp."""
    entries: List[Tuple[str, str]] = []
    seen = set()

    def add(value: str, category: str) -> None:
        key = value.strip().lower()
        if not key or key in seen:
            return
        seen.add(key)
        label = f"{value} ({category})" if category else value
        entries.append((value, label[:100]))

    # Đưa danh sách súng & biến thể thông dụng (IV, full attachment)
    for weapon in WEAPONS:
        add(weapon, "Súng")
        add(f"{weapon} IV", "Súng cấp IV")
        add(f"{weapon} IV full attachment", "Súng full phụ kiện")

    # Phụ kiện
    for att in ATTACHMENTS:
        add(att, "Phụ kiện")

    # Blueprint phổ biến (súng + phụ kiện + bộ phận súng + trang bị)
    for weapon in WEAPONS:
        add(f"{weapon} Blueprint", "Blueprint")
    for bp_name in [
        "Compensator II Blueprint",
        "Compensator III Blueprint",
        "Muzzle Brake II Blueprint",
        "Muzzle Brake III Blueprint",
        "Extended Barrel Blueprint",
        "Silencer I Blueprint",
        "Silencer II Blueprint",
        "Vertical Grip Blueprint",
        "Angled Grip Blueprint",
        "Extended Light Mag Blueprint",
        "Extended Medium Mag Blueprint",
        "Extended Shotgun Mag Blueprint",
        "Stable Stock Blueprint",
        "Light Gun Parts Blueprint",
        "Medium Gun Parts Blueprint",
        "Heavy Gun Parts Blueprint",
        "Complex Gun Parts Blueprint",
        "Kinetic Converter Blueprint",
        "Snap Hook Blueprint",
        "Defibrillator Blueprint",
        "Barricade Kit Blueprint",
        "Combat Mk.3 Aggressive Blueprint",
        "Combat Mk.3 Flanking Blueprint",
        "Looting Mk.3 Survivor Blueprint",
        "Looting Mk.3 Safekeeper Blueprint",
        "Blaze Grenade Blueprint",
        "Seeker Grenade Blueprint",
        "Lure Grenade Blueprint",
        "Tagging Grenade Blueprint",
        "Pulse Mine Blueprint",
        "Jolt Mine Blueprint",
        "Gas Mine Blueprint",
        "Explosive Mine Blueprint",
    ]:
        add(bp_name, "Blueprint")

    # Khiên, Augment, Lựu đạn, Gadget, Vật phẩm & Nguyên liệu
    for gear in GEAR_AND_AUGMENTS:
        add(gear, "Trang bị")
    for gadget in GRENADES_AND_GADGETS:
        add(gadget, "Vật phẩm chiến thuật")
    for mat in ITEMS_AND_MATERIALS:
        add(mat, "Vật phẩm")

    return entries


ITEM_CATALOG: List[Tuple[str, str]] = _build_catalog()
_CATALOG_LOOKUP = {value.lower(): label for value, label in ITEM_CATALOG}


def suggest_items(
    current: str,
    limit: int = 25,
    extra_items: Iterable[str] = (),
) -> List[Tuple[str, str]]:
    """Trả về tối đa `limit` cặp (value, label) khớp với từ khóa `current`."""
    query = (current or "").strip().lower()
    limit = max(1, min(limit, 25))

    # Gộp item tùy chỉnh (ví dụ từ watchlist.json) nếu chưa có trong catalog
    pool: List[Tuple[str, str]] = []
    seen = set()
    for item in extra_items:
        clean = (item or "").strip()
        key = clean.lower()
        if clean and key not in seen:
            seen.add(key)
            pool.append((clean, _CATALOG_LOOKUP.get(key, f"{clean} (Watchlist)")[:100]))
    for value, label in ITEM_CATALOG:
        key = value.lower()
        if key not in seen:
            seen.add(key)
            pool.append((value, label))

    if not query:
        results: List[Tuple[str, str]] = []
        used = set()
        for featured in FEATURED_ITEMS:
            key = featured.lower()
            if key in _CATALOG_LOOKUP and key not in used:
                used.add(key)
                results.append((featured, _CATALOG_LOOKUP[key]))
            if len(results) >= limit:
                return results
        for value, label in pool:
            key = value.lower()
            if key not in used:
                used.add(key)
                results.append((value, label))
            if len(results) >= limit:
                break
        return results

    tokens = query.split()
    scored: List[Tuple[int, int, int, str, str]] = []

    for idx, (value, label) in enumerate(pool):
        v_low = value.lower()
        l_low = label.lower()
        words = v_low.replace(".", " ").split()

        if v_low == query:
            rank = 0
        elif v_low.startswith(query):
            rank = 1
        elif any(w.startswith(query) for w in words):
            rank = 2
        elif all(tok in v_low for tok in tokens):
            rank = 3
        elif query in v_low:
            rank = 4
        elif all(tok in l_low for tok in tokens):
            rank = 5
        else:
            continue

        scored.append((rank, len(value), idx, value, label))

    scored.sort(key=lambda entry: (entry[0], entry[1], entry[2]))
    return [(value, label) for _, _, _, value, label in scored[:limit]]
