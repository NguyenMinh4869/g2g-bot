from dataclasses import dataclass
from typing import List, Optional
import aiohttp


G2G_SEARCH_URL = "https://sls.g2g.com/offer/search"
ARC_RAIDERS_ITEMS_SEO = "arc-raiders-items"


@dataclass
class G2GOffer:
    offer_id: str
    title: str
    unit_price: float
    display_price: str
    currency: str
    available_qty: int
    min_qty: int
    delivery_speed: str
    url: str
    image_url: Optional[str] = None


async def search_arc_raiders_items(
    query: str,
    currency: str = "USD",
    country: str = "US",
    sort: str = "lowest_price",
    page_size: int = 5,
    session: Optional[aiohttp.ClientSession] = None,
) -> List[G2GOffer]:
    """Search ARC Raiders items on G2G and return parsed offers."""
    params = {
        "seo_term": ARC_RAIDERS_ITEMS_SEO,
        "q": query.strip(),
        "currency": currency.upper(),
        "country": country.upper(),
        "sort": sort,
        "page_size": max(1, min(page_size, 20)),
    }
    headers = {
        "User-Agent": (
            "Mozilla/5.0 (Windows NT 10.0; Win64; x64) "
            "AppleWebKit/537.36 (KHTML, like Gecko) Chrome/120.0.0.0 Safari/537.36"
        ),
        "Accept": "application/json",
    }

    owns_session = session is None
    if owns_session:
        session = aiohttp.ClientSession()

    try:
        async with session.get(
            G2G_SEARCH_URL,
            params=params,
            headers=headers,
            timeout=aiohttp.ClientTimeout(total=15),
        ) as resp:
            resp.raise_for_status()
            data = await resp.json()
    finally:
        if owns_session:
            await session.close()

    results = data.get("payload", {}).get("results", []) or []
    offers: List[G2GOffer] = []
    for item in results:
        offer_id = item.get("offer_id", "")
        if not offer_id:
            continue
        desc_imgs = item.get("description_images") or []
        image_url = desc_imgs[0] if desc_imgs else None
        offers.append(
            G2GOffer(
                offer_id=offer_id,
                title=item.get("title") or "Unknown Item",
                unit_price=float(item.get("unit_price") or 0.0),
                display_price=str(item.get("display_price") or item.get("unit_price") or "0"),
                currency=currency.upper(),
                available_qty=int(item.get("available_qty") or 0),
                min_qty=int(item.get("min_qty") or 1),
                delivery_speed=str(item.get("delivery_speed") or "manual"),
                url=f"https://www.g2g.com/offer/{offer_id}",
                image_url=image_url,
            )
        )
    return offers
