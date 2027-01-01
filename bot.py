import asyncio
import ast
import base64
import difflib
import io
import json
import operator
import os
import re
from pathlib import Path
from typing import Literal, Optional
from urllib.parse import quote

import aiohttp
import discord
from discord import app_commands
from discord.ext import commands, tasks
from dotenv import load_dotenv
from PIL import Image, ImageDraw, ImageFont

from arc_raiders_items import suggest_items
from g2g_client import G2GOffer, search_arc_raiders_items

load_dotenv()

WATCHLIST_FILE = Path("watchlist.json")
ORDERS_FILE = Path("orders.json")
LEADERBOARD_FILE = Path("leaderboard.json")
BXH_BOARD_FILE = Path("bxh_board.json")
HISTORY_FILE = Path("order_history.json")
PENDING_FILE = Path("pending_payout.json")
CASHOUT_HISTORY_FILE = Path("cashout_history.json")
BANK_PROFILES_FILE = Path("bank_profiles.json")
STOCK_FILE = Path("stock.json")
STOCK_PRICES_FILE = Path("stock_prices.json")
PAYPAL_USD_TO_VND_RATE = 25268.597  # Tỷ giá quy đổi PayPal (1 USD = 25,268.597 VND)
PAYPAL_BANK_FEE_VND = 60000         # Phí rút cố định từ PayPal về ngân hàng VN
DEFAULT_WATCHLIST = [
    "Bobcat IV",
    "Bobcat IV full kitted",
    "Tempest IV",
    "Tempest full attachment",
    "Vulcano IV",
    "Vulcano full",
]


ASSETS_DIR = Path("assets")
ICONS_DIR = ASSETS_DIR / "icons"
WEAPON_IMAGES = {
    "bobcat": ASSETS_DIR / "bobcat.jpg",
    "tempest": ASSETS_DIR / "tempest.jpg",
    "vulcano": ASSETS_DIR / "vulcano.jpg",
    "renegade": ASSETS_DIR / "renegade.jpg",
    "godcat": ASSETS_DIR / "bobcat.jpg",
}

CURRENCIES = ["USD", "VND"]

FEATURED_WEAPONS: dict[str, dict[str, object]] = {
    "bobcat": {
        "label": "Bobcat",
        "base_query": "Bobcat IV",
        "full_queries": [
            "Bobcat IV full attachment",
            "Bobcat full attachment",
            "Bobcat IV full kitted",
            "Bobcat full",
        ],
    },
    "tempest": {
        "label": "Tempest",
        "base_query": "Tempest IV",
        "full_queries": [
            "Tempest IV full attachment",
            "Tempest full attachment",
            "Tempest IV full kitted",
            "Tempest full",
        ],
    },
    "vulcano": {
        "label": "Vulcano",
        "base_query": "Vulcano IV",
        "full_queries": [
            "Vulcano IV full attachment",
            "Vulcano full attachment",
            "Vulcano IV full kitted",
            "Vulcano full",
        ],
    },
    "renegade": {
        "label": "Renegade",
        "base_query": "Renegade IV",
        "full_queries": [
            "Renegade IV full attachment",
            "Renegade full attachment",
            "Renegade IV full kitted",
            "Renegade full",
        ],
    },
}

VIEW_MODES: dict[str, str] = {
    "overview": "Tổng quan",
    "cheapest": "Rẻ nhất",
    "full_kit": "Full Kit",
    "recommended": "Đề xuất",
}


def iter_icon_files() -> dict[str, Path]:
    icons: dict[str, Path] = {}
    if ICONS_DIR.exists():
        for path in sorted(ICONS_DIR.glob("*.png")):
            icons[path.stem.lower()] = path
    for name, path in WEAPON_IMAGES.items():
        if name not in icons and path.exists():
            icons[name] = path
    return icons


def get_weapon_emoji(guild: Optional[discord.Guild], text: str) -> str:
    lowered = text.lower()
    norm_text = re.sub(r"[^a-z0-9]+", " ", lowered).strip()
    # Ưu tiên Application Emoji khớp cụ thể nhất (dài nhất trước)
    best_match = ""
    best_len = 0
    for name, emoji_str in bot.weapon_emojis.items():
        if name in lowered and len(name) > best_len:
            best_match = emoji_str
            best_len = len(name)
    if best_match:
        return f"{best_match} "
    # Kiểm tra khớp kèm bậc số La Mã (vd: 'Silencer III' -> 'silencer_03')
    roman_to_num = {"i": "01", "ii": "02", "iii": "03", "iv": "04", "v": "05"}
    tokens = norm_text.split()
    converted = [roman_to_num.get(t, t.zfill(2) if t.isdigit() and len(t) == 1 else t) for t in tokens]
    for name, emoji_str in bot.weapon_emojis.items():
        n_tokens = set(name.split("_"))
        if len(converted) >= 2 and all(any(t == nt or (len(t) >= 4 and difflib.SequenceMatcher(None, t, nt).ratio() >= 0.8) for nt in n_tokens) for t in converted):
            return f"{emoji_str} "
    # Fallback về custom emoji trong server nếu có
    if guild:
        for name in iter_icon_files():
            if name in lowered:
                emoji = discord.utils.get(guild.emojis, name=name)
                if emoji:
                    return f"{emoji} "
    return ""


def get_local_weapon_image(query: str) -> Optional[Path]:
    q = query.lower()
    for key, path in WEAPON_IMAGES.items():
        if key in q and path.exists():
            return path
    return None


def load_watch_config() -> dict:
    if WATCHLIST_FILE.exists():
        try:
            data = json.loads(WATCHLIST_FILE.read_text(encoding="utf-8"))
            data.setdefault("view_weapon", "all")
            data.setdefault("view_mode", "overview")
            data.setdefault("currency", "USD")
            if str(data.get("currency", "USD")).upper() not in CURRENCIES:
                data["currency"] = "USD"
            data.setdefault("interval_minutes", 5)
            data.setdefault("items", list(DEFAULT_WATCHLIST))
            return data
        except Exception:
            pass
    return {
        "channel_id": None,
        "message_id": None,
        "interval_minutes": 5,
        "currency": "USD",
        "view_weapon": "all",
        "view_mode": "overview",
        "items": list(DEFAULT_WATCHLIST),
    }


def save_watch_config(config: dict) -> None:
    WATCHLIST_FILE.write_text(
        json.dumps(config, indent=2, ensure_ascii=False),
        encoding="utf-8",
    )


def load_orders() -> dict:
    if ORDERS_FILE.exists():
        try:
            return json.loads(ORDERS_FILE.read_text(encoding="utf-8"))
        except Exception:
            pass
    return {}


def save_orders(orders: dict) -> None:
    ORDERS_FILE.write_text(
        json.dumps(orders, indent=2, ensure_ascii=False),
        encoding="utf-8",
    )


def load_leaderboard() -> dict:
    if LEADERBOARD_FILE.exists():
        try:
            return json.loads(LEADERBOARD_FILE.read_text(encoding="utf-8"))
        except Exception:
            pass
    return {}


def save_leaderboard(lb: dict) -> None:
    LEADERBOARD_FILE.write_text(
        json.dumps(lb, indent=2, ensure_ascii=False),
        encoding="utf-8",
    )


def load_bxh_board() -> dict:
    if BXH_BOARD_FILE.exists():
        try:
            return json.loads(BXH_BOARD_FILE.read_text(encoding="utf-8"))
        except Exception:
            pass
    return {}


def save_bxh_board(board: dict) -> None:
    BXH_BOARD_FILE.write_text(
        json.dumps(board, indent=2, ensure_ascii=False),
        encoding="utf-8",
    )


def load_history() -> list:
    if HISTORY_FILE.exists():
        try:
            return json.loads(HISTORY_FILE.read_text(encoding="utf-8"))
        except Exception:
            pass
    return []


def save_history(history: list) -> None:
    HISTORY_FILE.write_text(
        json.dumps(history, indent=2, ensure_ascii=False),
        encoding="utf-8",
    )


def load_pending() -> dict:
    if PENDING_FILE.exists():
        try:
            return json.loads(PENDING_FILE.read_text(encoding="utf-8"))
        except Exception:
            pass
    return {}


def save_pending(pending: dict) -> None:
    PENDING_FILE.write_text(
        json.dumps(pending, indent=2, ensure_ascii=False),
        encoding="utf-8",
    )


def load_cashout_history() -> list:
    if CASHOUT_HISTORY_FILE.exists():
        try:
            return json.loads(CASHOUT_HISTORY_FILE.read_text(encoding="utf-8"))
        except Exception:
            pass
    return []


def save_cashout_history(history: list) -> None:
    CASHOUT_HISTORY_FILE.write_text(
        json.dumps(history, indent=2, ensure_ascii=False),
        encoding="utf-8",
    )


def build_pending_embed(g_key: str) -> discord.Embed:
    pending = load_pending().get(g_key)
    now_ts = int(discord.utils.utcnow().timestamp())
    if not pending or float(pending.get("gross", 0)) <= 0:
        embed = discord.Embed(
            title=" Tiền Đang Đợi Chuyển Về",
            description="Hiện không có khoản tiền nào đang đợi chuyển về.\nCập nhật: " + f"<t:{now_ts}:R>",
            color=discord.Color.purple(),
        )
        if BXH_BG_IMAGE.exists():
            embed.set_image(url="attachment://bxh_bg.jpg")
        embed.set_footer(text="Tự động cập nhật khi /bxh_reset hoặc /da_nhan_tien")
        return embed

    p_gross = float(pending["gross"])
    p_net = float(pending["net"])
    p_net_vnd = round(p_net * PAYPAL_USD_TO_VND_RATE)
    p_bank_vnd = max(0, p_net_vnd - PAYPAL_BANK_FEE_VND)
    sellers: dict = pending.get("sellers", {})
    active_sellers = {k: v for k, v in sellers.items() if float(v) > 0}
    num_sellers = len(active_sellers)
    bank_fee_each = round(PAYPAL_BANK_FEE_VND / num_sellers) if num_sellers > 0 else 0

    lines = [
        f"💵 **Rút G2G:** `{p_gross:,.2f}$` → **PayPal:** `{p_net:,.2f}$` (`≈ {p_net_vnd:,}đ`)",
        f" **Về Bank:** **`{p_bank_vnd:,}đ`** *(đã trừ `{PAYPAL_BANK_FEE_VND:,}đ` phí bank)*",
        f" **Cập nhật:** <t:{now_ts}:R>",
    ]
    if active_sellers and p_gross > 0:
        lines.append("\n**Chia từng người:**")
        for seller, s_val in sorted(active_sellers.items(), key=lambda x: x[1], reverse=True):
            s_gross = float(s_val)
            s_net = round(p_net * (s_gross / p_gross), 2)
            s_paypal_vnd = round(s_net * PAYPAL_USD_TO_VND_RATE)
            s_bank_vnd = max(0, s_paypal_vnd - bank_fee_each)
            lines.append(f"• {seller}: `{s_gross:,.2f}$` → **`{s_bank_vnd:,}đ`**")

    embed = discord.Embed(
        title=" Tiền Đang Đợi Chuyển Về",
        description="\n".join(lines),
        color=discord.Color.purple(),
    )
    if BXH_BG_IMAGE.exists():
        embed.set_image(url="attachment://bxh_bg.jpg")
    embed.set_footer(text="Dùng /da_nhan_tien khi tiền đã về PayPal")
    return embed


async def refresh_pending_board(g_key: str) -> None:
    boards = load_bxh_board()
    info = boards.get(f"{g_key}_pending")
    if not info:
        return
    channel_id = info.get("channel_id")
    message_id = info.get("message_id")
    if not channel_id:
        return
    channel = bot.get_channel(channel_id)
    if channel is None:
        try:
            channel = await bot.fetch_channel(channel_id)
        except Exception:
            return
    embed = build_pending_embed(g_key)
    if message_id:
        try:
            msg = await channel.fetch_message(message_id)
            if BXH_BG_IMAGE.exists():
                await msg.edit(embed=embed, attachments=[discord.File(BXH_BG_IMAGE, filename="bxh_bg.jpg")])
            else:
                await msg.edit(embed=embed)
            return
        except Exception:
            pass
    if BXH_BG_IMAGE.exists():
        sent = await channel.send(embed=embed, file=discord.File(BXH_BG_IMAGE, filename="bxh_bg.jpg"))
    else:
        sent = await channel.send(embed=embed)
    boards[f"{g_key}_pending"] = {"channel_id": channel_id, "message_id": sent.id}
    save_bxh_board(boards)


ARC_ASSETS_PAGES = [
    "https://teralix42.github.io/ArcRaidersAssets/items/",
    "https://teralix42.github.io/ArcRaidersAssets/weapons/",
]
ARC_ASSETS_BASE_URL = "https://teralix42.github.io/ArcRaidersAssets/"
ITEM_IMAGE_CACHE: dict[str, str] = {}


ARC_GITHUB_TREE_URL = "https://api.github.com/repos/Teralix42/ArcRaidersAssets/git/trees/main?recursive=1"
ARC_GITHUB_RAW_BASE = "https://raw.githubusercontent.com/Teralix42/ArcRaidersAssets/main/"


def _humanize_asset_stem(stem: str) -> str:
    s = re.sub(r"^(T_UI_Icon_|T_Icon_|UI_Icon_|Icon_)", "", stem, flags=re.I)
    s = re.sub(r"([a-z0-9])([A-Z])", r"\1 \2", s)
    s = re.sub(r"[_\-]+", " ", s)
    return re.sub(r"\s+", " ", s).strip().lower()


async def load_arc_raiders_images(session: aiohttp.ClientSession) -> None:
    # 1) Nạp từ trang web GitHub Pages (tên chuẩn hiển thị)
    for page_url in ARC_ASSETS_PAGES:
        try:
            async with session.get(page_url, timeout=aiohttp.ClientTimeout(total=15)) as resp:
                if resp.status != 200:
                    continue
                html = await resp.text()
        except Exception:
            continue

        matches = re.findall(r'<img\s+[^>]*src="([^"]+)"[^>]*alt="ARC Raiders ([^"]+)"', html, re.I)
        for src, name in matches:
            clean_src = src[3:] if src.startswith("../") else src.lstrip("./")
            ITEM_IMAGE_CACHE[name.strip().lower()] = f"{ARC_ASSETS_BASE_URL}{clean_src}"

    # 2) Nạp thêm toàn bộ ~799 PNG trong Images/Items/ từ GitHub repo tree API
    try:
        async with session.get(
            ARC_GITHUB_TREE_URL,
            headers={"User-Agent": "G2GBot/1.0"},
            timeout=aiohttp.ClientTimeout(total=15),
        ) as resp:
            if resp.status == 200:
                tree_data = await resp.json()
                added = 0
                for entry in tree_data.get("tree", []) or []:
                    path = entry.get("path", "")
                    if not path.startswith("Images/Items/") or not path.lower().endswith(".png"):
                        continue
                    stem = Path(path).stem
                    key = _humanize_asset_stem(stem)
                    if not key or key in ITEM_IMAGE_CACHE:
                        continue
                    ITEM_IMAGE_CACHE[key] = f"{ARC_GITHUB_RAW_BASE}{quote(path, safe='/')}"
                    added += 1
                print(f"[Assets] Đã nạp {len(ITEM_IMAGE_CACHE)} icon từ ArcRaidersAssets (+{added} từ GitHub Images/Items).")
    except Exception as exc:
        print(f"[Assets] Lỗi nạp GitHub tree: {exc}")


_TIER_TOKEN_MAP = {
    "i": "01", "1": "01", "01": "01",
    "ii": "02", "2": "02", "02": "02",
    "iii": "03", "3": "03", "03": "03",
    "iv": "04", "4": "04", "04": "04",
    "v": "05", "5": "05", "05": "05",
}


def find_item_image_url(query: str) -> Optional[str]:
    q = re.sub(r"[^a-z0-9]+", " ", query.strip().lower()).strip()
    if not q or not ITEM_IMAGE_CACHE:
        return None
    if q in ITEM_IMAGE_CACHE:
        return ITEM_IMAGE_CACHE[q]

    q_tokens = q.split()
    q_tier: Optional[str] = None
    q_words: list[str] = []
    for tok in q_tokens:
        if tok in _TIER_TOKEN_MAP and q_tier is None:
            q_tier = _TIER_TOKEN_MAP[tok]
        elif len(tok) >= 2:
            q_words.append(tok)

    if not q_words and not q_tier:
        return None

    best_url: Optional[str] = None
    best_score = 0.0

    for name, url in ITEM_IMAGE_CACHE.items():
        n_tokens = re.sub(r"[^a-z0-9]+", " ", name.lower()).split()
        n_tier: Optional[str] = None
        for nt in n_tokens:
            if nt in _TIER_TOKEN_MAP:
                n_tier = _TIER_TOKEN_MAP[nt]

        # Chấm điểm khớp từng từ (có hỗ trợ gõ nhầm nhẹ như 'sliencer' ~ 'silencer')
        word_score = 0.0
        for qw in q_words:
            if qw in n_tokens:
                word_score += 2.0
            elif any(qw in nt for nt in n_tokens):
                word_score += 1.5
            else:
                best_ratio = max((difflib.SequenceMatcher(None, qw, nt).ratio() for nt in n_tokens), default=0.0)
                if best_ratio >= 0.78:
                    word_score += best_ratio * 1.6

        if q_words and word_score < 1.2:
            continue

        score = word_score
        # Ưu tiên đúng bậc (I/II/III/IV/V <-> 01/02/03/04/05)
        if q_tier:
            if n_tier == q_tier:
                score += 3.0
            elif n_tier is not None:
                score -= 1.5
        # Phạt nhẹ nếu query không có 'shotgun' nhưng tên asset có 'shotgun'
        if "shotgun" not in q_words and "shotgun" in n_tokens:
            score -= 0.8
        # Ưu tiên tên ngắn gọn, khớp sát hơn khi điểm bằng nhau
        score -= len(n_tokens) * 0.01

        if score > best_score:
            best_score = score
            best_url = url

    return best_url


class G2GBot(commands.Bot):
    def __init__(self) -> None:
        intents = discord.Intents.default()
        super().__init__(command_prefix="!", intents=intents)
        self.http_session: Optional[aiohttp.ClientSession] = None
        self.weapon_emojis: dict[str, str] = {}

    async def sync_weapon_emojis(self) -> None:
        icon_files = iter_icon_files()
        if not icon_files:
            return
        try:
            existing = await self.fetch_application_emojis()
        except Exception as exc:
            print(f"[Emoji] Không thể tải application emojis: {exc}")
            return

        by_name = {emoji.name.lower(): emoji for emoji in existing}
        for name, path in icon_files.items():
            emoji = by_name.get(name)
            if emoji is None:
                try:
                    emoji = await self.create_application_emoji(
                        name=name,
                        image=path.read_bytes(),
                    )
                    print(f"[Emoji] Đã upload icon '{name}' từ {path}")
                except Exception as exc:
                    print(f"[Emoji] Lỗi upload icon '{name}': {exc}")
                    continue
            self.weapon_emojis[name] = str(emoji)

        if self.weapon_emojis:
            print(
                f"[Emoji] Sẵn sàng {len(self.weapon_emojis)} icon: "
                + ", ".join(sorted(self.weapon_emojis))
            )

    async def ensure_item_emoji(self, item_name: str) -> str:
        """Tự động tải ảnh từ ArcRaidersAssets (GitHub) và upload thành Application Emoji nếu chưa có."""
        lowered = item_name.strip().lower()
        if not lowered:
            return ""
        # 1) Đã có sẵn icon local / đã cache
        for name, emoji_str in self.weapon_emojis.items():
            if name in lowered:
                return f"{emoji_str} "

        # 2) Tìm URL từ ArcRaidersAssets
        img_url = find_item_image_url(item_name)
        if not img_url:
            return ""

        # Lấy tên gốc từ ITEM_IMAGE_CACHE khớp với URL để đặt tên emoji chuẩn
        matched_key = next((k for k, v in ITEM_IMAGE_CACHE.items() if v == img_url), lowered)
        emoji_name = re.sub(r"[^a-z0-9_]+", "_", matched_key.lower()).strip("_")[:32]
        if len(emoji_name) < 2:
            return ""

        if emoji_name in self.weapon_emojis:
            return f"{self.weapon_emojis[emoji_name]} "

        # Kiểm tra xem Discord đã có emoji này từ lần chạy trước chưa
        try:
            existing = await self.fetch_application_emojis()
            for e in existing:
                if e.name.lower() == emoji_name:
                    self.weapon_emojis[emoji_name] = str(e)
                    return f"{e} "
        except Exception:
            pass

        # 3) Tải ảnh & thu nhỏ về PNG <=128x128 để upload làm Application Emoji
        session = self.http_session
        owns = session is None
        if owns:
            session = aiohttp.ClientSession()
        try:
            async with session.get(img_url, timeout=aiohttp.ClientTimeout(total=12)) as resp:
                if resp.status != 200:
                    return ""
                raw_bytes = await resp.read()
            img = Image.open(io.BytesIO(raw_bytes)).convert("RGBA")
            img.thumbnail((128, 128), Image.Resampling.LANCZOS)
            buf = io.BytesIO()
            img.save(buf, format="PNG", optimize=True)
            png_bytes = buf.getvalue()
            if len(png_bytes) > 250 * 1024:
                return ""
            emoji = await self.create_application_emoji(name=emoji_name, image=png_bytes)
            self.weapon_emojis[emoji_name] = str(emoji)
            print(f"[Emoji] Tự động thêm icon '{emoji_name}' từ ArcRaidersAssets")
            return f"{emoji} "
        except Exception as exc:
            print(f"[Emoji] Không thể tự thêm icon '{emoji_name}': {exc}")
            return ""
        finally:
            if owns and session:
                await session.close()

    async def setup_hook(self) -> None:
        self.http_session = aiohttp.ClientSession()
        await load_arc_raiders_images(self.http_session)
        await self.sync_weapon_emojis()
        self.add_view(PriceMenuView(load_watch_config()))
        await self.tree.sync()

    async def close(self) -> None:
        if self.http_session and not self.http_session.closed:
            await self.http_session.close()
        await super().close()


bot = G2GBot()


def build_offers_embed(
    query: str,
    offers: list[G2GOffer],
    currency: str,
    sort_label: str,
) -> discord.Embed:
    embed = discord.Embed(
        title=f"ARC Raiders (G2G) — {query}",
        description=f"Sắp xếp: **{sort_label}** | Tiền tệ: **{currency.upper()}**",
        color=discord.Color.orange(),
    )

    for idx, offer in enumerate(offers, start=1):
        value = (
            f"Giá: **{offer.display_price} {offer.currency}** / unit\n"
            f"Kho: `{offer.available_qty}` (Tối thiểu: `{offer.min_qty}`) | Giao: `{offer.delivery_speed}`\n"
            f"[Xem trên G2G]({offer.url})"
        )
        embed.add_field(
            name=f"{idx}. {offer.title[:240]}",
            value=value,
            inline=False,
        )

    if offers and offers[0].image_url:
        embed.set_thumbnail(url=offers[0].image_url)
    embed.set_footer(text="Dữ liệu lấy trực tiếp từ G2G (arc-raiders-items)")
    return embed


async def handle_search(
    interaction: discord.Interaction,
    item: str,
    currency: str,
    sort: str,
    limit: int,
) -> None:
    await interaction.response.defer(thinking=True)
    try:
        offers = await search_arc_raiders_items(
            query=item,
            currency=currency,
            sort=sort,
            page_size=limit,
            session=bot.http_session,
        )
    except aiohttp.ClientError as exc:
        await interaction.followup.send(
            f"Không thể kết nối tới G2G: `{exc}`",
            ephemeral=True,
        )
        return
    except Exception as exc:
        await interaction.followup.send(
            f"Đã xảy ra lỗi khi tra cứu: `{exc}`",
            ephemeral=True,
        )
        return

    if not offers:
        await interaction.followup.send(
            f"Không tìm thấy item nào khớp với **{item}** trên G2G (ARC Raiders Items)."
        )
        return

    sort_label = "Giá thấp nhất" if sort == "lowest_price" else "Đề xuất"
    embed = build_offers_embed(item, offers, currency, sort_label)
    asset_url = find_item_image_url(item)
    if asset_url:
        embed.set_thumbnail(url=asset_url)
        await interaction.followup.send(embed=embed)
    else:
        local_img = get_local_weapon_image(item)
        if local_img:
            file = discord.File(local_img, filename=local_img.name)
            embed.set_thumbnail(url=f"attachment://{local_img.name}")
            await interaction.followup.send(embed=embed, file=file)
        else:
            await interaction.followup.send(embed=embed)


@bot.event
async def on_ready() -> None:
    print(f"Logged in as {bot.user} (ID: {bot.user.id})")
    config = load_watch_config()
    if config.get("channel_id") and not auto_update_prices.is_running():
        auto_update_prices.change_interval(minutes=max(1, int(config.get("interval_minutes", 5))))
        auto_update_prices.start()


def parse_partial_emoji(emoji_str: str) -> Optional[discord.PartialEmoji]:
    cleaned = emoji_str.strip()
    if not cleaned:
        return None
    try:
        return discord.PartialEmoji.from_str(cleaned)
    except Exception:
        return None


def get_weapon_partial_emoji(
    guild: Optional[discord.Guild],
    weapon_key: str,
) -> Optional[discord.PartialEmoji]:
    raw = get_weapon_emoji(guild, weapon_key).strip()
    return parse_partial_emoji(raw) if raw else None


def format_offer_compact(label: str, offer: Optional[G2GOffer], fallback_note: str = "Chưa có offer") -> str:
    if not offer:
        return f"**{label}:** _{fallback_note}_"
    return (
        f"**{label}:** **{offer.display_price} {offer.currency}** "
        f"(Kho: `{offer.available_qty}`, Min: `{offer.min_qty}`) • [Xem]({offer.url})"
    )


async def fetch_full_kit_offers(
    weapon_key: str,
    currency: str,
    page_size: int = 5,
) -> tuple[list[G2GOffer], str]:
    info = FEATURED_WEAPONS[weapon_key]
    queries: list[str] = list(info["full_queries"])  # type: ignore[arg-type]
    last_query = queries[0]
    for query in queries:
        last_query = query
        offers = await search_arc_raiders_items(
            query=query,
            currency=currency,
            sort="lowest_price",
            page_size=page_size,
            session=bot.http_session,
        )
        if offers:
            return offers, query
    return [], last_query


async def fetch_weapon_mode(
    weapon_key: str,
    mode: str,
    currency: str,
    limit: int = 5,
) -> tuple[list[G2GOffer], str]:
    info = FEATURED_WEAPONS[weapon_key]
    base_query: str = info["base_query"]  # type: ignore[assignment]
    if mode == "full_kit":
        return await fetch_full_kit_offers(weapon_key, currency, page_size=limit)
    sort = "recommended" if mode == "recommended" else "lowest_price"
    offers = await search_arc_raiders_items(
        query=base_query,
        currency=currency,
        sort=sort,
        page_size=limit,
        session=bot.http_session,
    )
    return offers, base_query


class WeaponSelect(discord.ui.Select):
    def __init__(self, selected_weapon: str, guild: Optional[discord.Guild] = None) -> None:
        options = [
            discord.SelectOption(
                label="Tất cả (4 súng)",
                value="all",
                description="Xem bảng giá gộp Bobcat, Tempest, Vulcano, Renegade",
                emoji="📋",
                default=(selected_weapon == "all"),
            )
        ]
        for key, info in FEATURED_WEAPONS.items():
            label: str = info["label"]  # type: ignore[assignment]
            options.append(
                discord.SelectOption(
                    label=label,
                    value=key,
                    description=f"Xem chi tiết giá {label} (Rẻ nhất / Full Kit / Đề xuất)",
                    emoji=get_weapon_partial_emoji(guild, key),
                    default=(selected_weapon == key),
                )
            )
        super().__init__(
            placeholder="Chọn loại súng muốn xem...",
            min_values=1,
            max_values=1,
            options=options,
            custom_id="price_menu:weapon",
            row=0,
        )

    async def callback(self, interaction: discord.Interaction) -> None:
        await update_dashboard_from_interaction(interaction, new_weapon=self.values[0])


class ModeButton(discord.ui.Button):
    def __init__(self, mode_key: str, label: str, active: bool) -> None:
        super().__init__(
            label=label,
            style=discord.ButtonStyle.primary if active else discord.ButtonStyle.secondary,
            custom_id=f"price_menu:mode:{mode_key}",
            row=1,
        )
        self.mode_key = mode_key

    async def callback(self, interaction: discord.Interaction) -> None:
        await update_dashboard_from_interaction(interaction, new_mode=self.mode_key)


class RefreshButton(discord.ui.Button):
    def __init__(self) -> None:
        super().__init__(
            label="Làm mới",
            emoji="🔄",
            style=discord.ButtonStyle.success,
            custom_id="price_menu:refresh",
            row=2,
        )

    async def callback(self, interaction: discord.Interaction) -> None:
        await update_dashboard_from_interaction(interaction)


class CurrencyButton(discord.ui.Button):
    def __init__(self, currency: str) -> None:
        super().__init__(
            label=f"Tiền tệ: {currency.upper()}",
            emoji="💱",
            style=discord.ButtonStyle.secondary,
            custom_id="price_menu:currency",
            row=2,
        )

    async def callback(self, interaction: discord.Interaction) -> None:
        config = load_watch_config()
        current = config.get("currency", "USD").upper()
        next_idx = (CURRENCIES.index(current) + 1) % len(CURRENCIES) if current in CURRENCIES else 0
        await update_dashboard_from_interaction(interaction, new_currency=CURRENCIES[next_idx])


class PriceMenuView(discord.ui.View):
    def __init__(self, config: dict, guild: Optional[discord.Guild] = None) -> None:
        super().__init__(timeout=None)
        selected_weapon = config.get("view_weapon", "all")
        if selected_weapon != "all" and selected_weapon not in FEATURED_WEAPONS:
            selected_weapon = "all"
        selected_mode = config.get("view_mode", "overview")
        if selected_mode not in VIEW_MODES:
            selected_mode = "overview"
        currency = config.get("currency", "USD").upper()

        self.add_item(WeaponSelect(selected_weapon, guild))
        for mode_key, label in VIEW_MODES.items():
            self.add_item(ModeButton(mode_key, label, active=(mode_key == selected_mode)))
        self.add_item(RefreshButton())
        self.add_item(CurrencyButton(currency))


async def build_dashboard_payload(
    config: dict,
    guild: Optional[discord.Guild] = None,
) -> tuple[discord.Embed, PriceMenuView, list[discord.File]]:
    currency = config.get("currency", "USD").upper()
    interval = config.get("interval_minutes", 5)
    weapon_key = config.get("view_weapon", "all")
    if weapon_key != "all" and weapon_key not in FEATURED_WEAPONS:
        weapon_key = "all"
    mode = config.get("view_mode", "overview")
    if mode not in VIEW_MODES:
        mode = "overview"
    mode_label = VIEW_MODES[mode]

    view = PriceMenuView(config, guild)
    files: list[discord.File] = []

    if weapon_key == "all":
        embed = discord.Embed(
            title=f"Bảng Giá ARC Raiders (G2G) — {mode_label}",
            description=(
                f"Tự động cập nhật mỗi **{interval} phút** | Tiền tệ: **{currency}**\n"
                "Dùng menu và nút bên dưới để chọn súng hoặc kiểu giá muốn xem."
            ),
            color=discord.Color.green(),
            timestamp=discord.utils.utcnow(),
        )

        async def load_one(key: str) -> tuple[str, list[G2GOffer], list[G2GOffer], Optional[str]]:
            try:
                if mode == "overview":
                    (base_offers, _), (full_offers, _) = await asyncio.gather(
                        fetch_weapon_mode(key, "cheapest", currency, limit=1),
                        fetch_weapon_mode(key, "full_kit", currency, limit=1),
                    )
                    return key, base_offers, full_offers, None
                offers, _ = await fetch_weapon_mode(key, mode, currency, limit=1)
                return key, offers, [], None
            except Exception as exc:
                return key, [], [], str(exc)

        results = await asyncio.gather(*(load_one(k) for k in FEATURED_WEAPONS))
        for key, primary_offers, full_offers, err in results:
            label: str = FEATURED_WEAPONS[key]["label"]  # type: ignore[assignment]
            emoji_prefix = get_weapon_emoji(guild, key)
            field_name = f"{emoji_prefix}{label} IV"[:256]
            if err:
                value = f"Lỗi tra cứu: `{err}`"
            elif mode == "overview":
                base_top = primary_offers[0] if primary_offers else None
                full_top = full_offers[0] if full_offers else None
                value = "\n".join([
                    format_offer_compact("Rẻ nhất", base_top),
                    format_offer_compact("Full Kit", full_top),
                ])
            else:
                top = primary_offers[0] if primary_offers else None
                value = format_offer_compact(mode_label, top)
            embed.add_field(name=field_name, value=value, inline=False)
    else:
        info = FEATURED_WEAPONS[weapon_key]
        label = info["label"]  # type: ignore[assignment]
        embed = discord.Embed(
            title=f"Giá {label} (G2G) — {mode_label}",
            description=(
                f"Tự động cập nhật mỗi **{interval} phút** | Tiền tệ: **{currency}**\n"
                "Chọn `Tất cả (4 súng)` trong menu để quay về bảng tổng quan."
            ),
            color=discord.Color.orange(),
            timestamp=discord.utils.utcnow(),
        )

        local_img = get_local_weapon_image(weapon_key)
        if local_img:
            files.append(discord.File(local_img, filename=local_img.name))
            embed.set_thumbnail(url=f"attachment://{local_img.name}")

        emoji_prefix = get_weapon_emoji(guild, weapon_key)
        try:
            if mode == "overview":
                (base_offers, base_q), (full_offers, full_q) = await asyncio.gather(
                    fetch_weapon_mode(weapon_key, "cheapest", currency, limit=3),
                    fetch_weapon_mode(weapon_key, "full_kit", currency, limit=3),
                )
                base_lines = [
                    f"{i}. **{o.display_price} {o.currency}** | Kho: `{o.available_qty}` (Min: `{o.min_qty}`) — [{o.title[:50]}]({o.url})"
                    for i, o in enumerate(base_offers, start=1)
                ]
                full_lines = [
                    f"{i}. **{o.display_price} {o.currency}** | Kho: `{o.available_qty}` (Min: `{o.min_qty}`) — [{o.title[:50]}]({o.url})"
                    for i, o in enumerate(full_offers, start=1)
                ]
                embed.add_field(
                    name=f"{emoji_prefix}Rẻ nhất ({base_q})"[:256],
                    value="\n".join(base_lines) if base_lines else "_Không tìm thấy offer nào._",
                    inline=False,
                )
                embed.add_field(
                    name=f"{emoji_prefix}Full Kit ({full_q})"[:256],
                    value="\n".join(full_lines) if full_lines else "_Không tìm thấy offer nào._",
                    inline=False,
                )
            else:
                offers, used_query = await fetch_weapon_mode(weapon_key, mode, currency, limit=5)
                if not offers:
                    embed.add_field(
                        name=f"{emoji_prefix}{label} — {mode_label}"[:256],
                        value=f"Không tìm thấy offer nào cho `{used_query}`.",
                        inline=False,
                    )
                else:
                    for idx, offer in enumerate(offers, start=1):
                        embed.add_field(
                            name=f"{idx}. {offer.title[:240]}",
                            value=(
                                f"Giá: **{offer.display_price} {offer.currency}** / unit | "
                                f"Kho: `{offer.available_qty}` (Min: `{offer.min_qty}`) | Giao: `{offer.delivery_speed}`\n"
                                f"[Xem trên G2G]({offer.url})"
                            ),
                            inline=False,
                        )
        except Exception as exc:
            embed.add_field(name="Lỗi tra cứu", value=f"`{exc}`", inline=False)

    embed.set_footer(text="Dữ liệu tự động lấy từ G2G (arc-raiders-items)")
    return embed, view, files


async def update_dashboard_from_interaction(
    interaction: discord.Interaction,
    new_weapon: Optional[str] = None,
    new_mode: Optional[str] = None,
    new_currency: Optional[str] = None,
) -> None:
    await interaction.response.defer()
    config = load_watch_config()
    if new_weapon is not None:
        config["view_weapon"] = new_weapon
    if new_mode is not None:
        config["view_mode"] = new_mode
    if new_currency is not None:
        config["currency"] = new_currency
    if interaction.message:
        config["channel_id"] = interaction.channel_id
        config["message_id"] = interaction.message.id
    save_watch_config(config)

    embed, view, files = await build_dashboard_payload(config, interaction.guild)
    await interaction.edit_original_response(embed=embed, view=view, attachments=files)


async def publish_dashboard(channel: discord.abc.Messageable, config: dict) -> None:
    guild = getattr(channel, "guild", None)
    embed, view, files = await build_dashboard_payload(config, guild)
    message_id = config.get("message_id")
    if message_id:
        try:
            msg = await channel.fetch_message(message_id)
            await msg.edit(embed=embed, view=view, attachments=files)
            return
        except Exception:
            pass

    sent = await channel.send(embed=embed, view=view, files=files)
    config["message_id"] = sent.id
    save_watch_config(config)


@tasks.loop(minutes=5)
async def auto_update_prices() -> None:
    config = load_watch_config()
    channel_id = config.get("channel_id")
    if not channel_id:
        return

    channel = bot.get_channel(channel_id)
    if channel is None:
        try:
            channel = await bot.fetch_channel(channel_id)
        except Exception:
            return

    await publish_dashboard(channel, config)


@auto_update_prices.before_loop
async def before_auto_update() -> None:
    await bot.wait_until_ready()


async def item_autocomplete(
    interaction: discord.Interaction,
    current: str,
) -> list[app_commands.Choice[str]]:
    config = load_watch_config()
    extra_items = config.get("items", [])
    matches = suggest_items(current=current, limit=25, extra_items=extra_items)
    return [
        app_commands.Choice(name=label[:100], value=value[:100])
        for value, label in matches
    ]


async def watchlist_item_autocomplete(
    interaction: discord.Interaction,
    current: str,
) -> list[app_commands.Choice[str]]:
    config = load_watch_config()
    items = config.get("items", [])
    query = (current or "").strip().lower()
    filtered = [
        item for item in items if not query or query in item.lower()
    ]
    return [
        app_commands.Choice(name=item[:100], value=item[:100])
        for item in filtered[:25]
    ]


async def item_autocomplete(
    interaction: discord.Interaction,
    current: str,
) -> list[app_commands.Choice[str]]:
    q = current.strip().lower()
    names = sorted(ITEM_IMAGE_CACHE.keys())
    if q:
        matches = [n for n in names if q in n]
    else:
        matches = names
    return [
        app_commands.Choice(name=n.title()[:100], value=n.title()[:100])
        for n in matches[:25]
    ]


@bot.tree.command(name="price", description="Kiểm tra giá item ARC Raiders rẻ nhất trên G2G")
@app_commands.describe(
    item="Tên item cần tìm (ví dụ: Bobcat, Blueprint, Keycard...)",
    currency="Đơn vị tiền tệ (mặc định: USD)",
    limit="Số lượng kết quả hiển thị (1-10, mặc định: 5)",
)
@app_commands.autocomplete(item=item_autocomplete)
async def price_command(
    interaction: discord.Interaction,
    item: str,
    currency: Literal["USD", "VND"] = "USD",
    limit: app_commands.Range[int, 1, 10] = 5,
) -> None:
    await handle_search(interaction, item, currency, "lowest_price", limit)


@price_command.autocomplete("item")
async def price_item_autocomplete(
    interaction: discord.Interaction,
    current: str,
) -> list[app_commands.Choice[str]]:
    return await item_autocomplete(interaction, current)


@bot.tree.command(name="g2g", description="Tìm kiếm item ARC Raiders trên G2G với tùy chọn sắp xếp")
@app_commands.describe(
    item="Tên item cần tìm",
    sort="Cách sắp xếp kết quả",
    currency="Đơn vị tiền tệ (mặc định: USD)",
    limit="Số lượng kết quả hiển thị (1-10, mặc định: 5)",
)
@app_commands.autocomplete(item=item_autocomplete)
async def g2g_command(
    interaction: discord.Interaction,
    item: str,
    sort: Literal["lowest_price", "recommended"] = "lowest_price",
    currency: Literal["USD", "VND"] = "USD",
    limit: app_commands.Range[int, 1, 10] = 5,
) -> None:
    await handle_search(interaction, item, currency, sort, limit)


@g2g_command.autocomplete("item")
async def g2g_item_autocomplete(
    interaction: discord.Interaction,
    current: str,
) -> list[app_commands.Choice[str]]:
    return await item_autocomplete(interaction, current)


@bot.tree.command(name="watch_start", description="Bật menu bảng giá tự động cập nhật trong kênh này")
@app_commands.describe(
    interval_minutes="Chu kỳ cập nhật (phút, mặc định 5)",
    currency="Đơn vị tiền tệ (mặc định USD)",
)
async def watch_start(
    interaction: discord.Interaction,
    interval_minutes: app_commands.Range[int, 1, 1440] = 5,
    currency: Literal["USD", "VND"] = "USD",
) -> None:
    await interaction.response.defer(ephemeral=True)
    config = load_watch_config()
    config["channel_id"] = interaction.channel_id
    config["message_id"] = None
    config["interval_minutes"] = interval_minutes
    config["currency"] = currency
    config["view_weapon"] = "all"
    config["view_mode"] = "overview"
    save_watch_config(config)

    if interaction.channel:
        await publish_dashboard(interaction.channel, config)

    if auto_update_prices.is_running():
        auto_update_prices.change_interval(minutes=interval_minutes)
        auto_update_prices.restart()
    else:
        auto_update_prices.change_interval(minutes=interval_minutes)
        auto_update_prices.start()

    await interaction.followup.send(
        f"Đã bật menu bảng giá tự động cập nhật mỗi **{interval_minutes} phút** tại kênh này.",
        ephemeral=True,
    )


@bot.tree.command(name="menu", description="Gửi ngay menu chọn súng (tự động cập nhật giá) tại kênh này")
async def menu_command(interaction: discord.Interaction) -> None:
    await watch_start.callback(interaction, interval_minutes=load_watch_config().get("interval_minutes", 5), currency=load_watch_config().get("currency", "USD"))


@bot.tree.command(name="watch_stop", description="Tắt bảng giá tự động cập nhật")
async def watch_stop(interaction: discord.Interaction) -> None:
    config = load_watch_config()
    config["channel_id"] = None
    config["message_id"] = None
    save_watch_config(config)
    if auto_update_prices.is_running():
        auto_update_prices.cancel()
    await interaction.response.send_message("Đã tắt tự động cập nhật bảng giá.", ephemeral=True)


@bot.tree.command(name="watch_add", description="Thêm item vào danh sách tự động cập nhật")
@app_commands.describe(item="Tên item cần theo dõi (ví dụ: Bobcat IV full kitted)")
@app_commands.autocomplete(item=item_autocomplete)
async def watch_add(interaction: discord.Interaction, item: str) -> None:
    config = load_watch_config()
    items = config.get("items", [])
    if item not in items:
        items.append(item)
        config["items"] = items
        save_watch_config(config)
        await interaction.response.send_message(f"Đã thêm **{item}** vào danh sách theo dõi.", ephemeral=True)
    else:
        await interaction.response.send_message(f"**{item}** đã có sẵn trong danh sách.", ephemeral=True)


@bot.tree.command(name="watch_remove", description="Xóa item khỏi danh sách tự động cập nhật")
@app_commands.describe(item="Tên item cần xóa")
@app_commands.autocomplete(item=watchlist_item_autocomplete)
async def watch_remove(interaction: discord.Interaction, item: str) -> None:
    config = load_watch_config()
    items = config.get("items", [])
    if item in items:
        items.remove(item)
        config["items"] = items
        save_watch_config(config)
        await interaction.response.send_message(f"Đã xóa **{item}** khỏi danh sách theo dõi.", ephemeral=True)
    else:
        await interaction.response.send_message(f"Không tìm thấy **{item}** trong danh sách.", ephemeral=True)


_SAFE_OPS = {
    ast.Add: operator.add,
    ast.Sub: operator.sub,
    ast.Mult: operator.mul,
    ast.Div: operator.truediv,
    ast.USub: operator.neg,
    ast.UAdd: operator.pos,
}


def safe_eval_math(expr: str) -> float:
    """Safely evaluate basic arithmetic expressions (+, -, *, /)."""
    node = ast.parse(expr.strip(), mode="eval")

    def _eval(n: ast.AST) -> float:
        if isinstance(n, ast.Expression):
            return _eval(n.body)
        if isinstance(n, ast.Constant) and isinstance(n.value, (int, float)):
            return float(n.value)
        if isinstance(n, ast.BinOp) and type(n.op) in _SAFE_OPS:
            return _SAFE_OPS[type(n.op)](_eval(n.left), _eval(n.right))
        if isinstance(n, ast.UnaryOp) and type(n.op) in _SAFE_OPS:
            return _SAFE_OPS[type(n.op)](_eval(n.operand))
        raise ValueError("Biểu thức không hợp lệ")

    return _eval(node)


@bot.tree.command(name="tinh", description="Tính tổng tiền đơn hàng (hỗ trợ nhiều người, ví dụ: @Bonchum 3.51 + 7.2; @marco 1.98 * 2)")
@app_commands.describe(
    don="Nhập tên/@tag và các số tiền (cách nhau bằng dấu ; nếu có nhiều người)",
)
async def tinh_command(interaction: discord.Interaction, don: str) -> None:
    parts = [p.strip() for p in re.split(r"[;\n]+", don) if p.strip()]
    if not parts:
        await interaction.response.send_message("Bạn chưa nhập đơn hàng cần tính.", ephemeral=True)
        return

    lines: list[str] = []
    grand_total = 0.0

    for part in parts:
        match = re.match(r"^(.*?)\s+([0-9+\-*/().\s]+)$", part)
        if match:
            label = match.group(1).strip()
            expr = match.group(2).strip()
        else:
            label = ""
            expr = part

        try:
            total = safe_eval_math(expr)
        except Exception:
            await interaction.response.send_message(
                f"Không thể tính biểu thức: `{part}`\nVí dụ đúng: `@Bonchum 3.51 + 7.2 + 6.48` hoặc `@marco 1.3 * 5 + 0.36 * 5`",
                ephemeral=True,
            )
            return

        grand_total += total
        total_str = f"{total:.4f}".rstrip("0").rstrip(".")
        if label:
            lines.append(f"{label} {expr} = **{total_str}**")
        else:
            lines.append(f"{expr} = **{total_str}**")

    if len(parts) > 1:
        grand_str = f"{grand_total:.4f}".rstrip("0").rstrip(".")
        lines.append(f"\n**Tổng cộng:** **{grand_str}**")

    await interaction.response.send_message("\n".join(lines))


def build_order_embed(order: dict, gross_total: Optional[float] = None) -> discord.Embed:
    title = order.get("title") or "Bảng Tổng Hợp Đơn Hàng"
    entries: dict = order.get("entries", {})

    embed = discord.Embed(
        title=f"📦 {title}",
        color=discord.Color.blue(),
        timestamp=discord.utils.utcnow(),
    )

    total_items_cost = 0.0
    if not entries:
        embed.description = "Chưa có ai trong đơn. Dùng `/don_them` để thêm người & món hàng."
    else:
        for seller, items in entries.items():
            seller_total = sum(float(i["amount"]) for i in items)
            total_items_cost += seller_total
            lines = [f"• {i['desc']}: `{i['amount']:.2f}$`" for i in items]
            lines.append(f"**Tổng phần {seller}: `{seller_total:.2f}$`**")
            embed.add_field(name=seller, value="\n".join(lines), inline=False)

    summary_lines = [f"💰 **Tổng tiền hàng:** `{total_items_cost:.2f}$`"]

    if gross_total is not None:
        g2g_fee = gross_total * 0.0999
        net_g2g = gross_total - g2g_fee
        diff = net_g2g - total_items_cost

        summary_lines.extend(
            [
                f"🧾 **Tiền tổng khách trả:** `{gross_total:.2f}$`",
                f" **Phí G2G (9.99%):** `-{g2g_fee:.2f}$`",
                f" **Thực nhận trên G2G:** **`{net_g2g:.2f}$`**",
                f" **Chênh lệch (Thực nhận - Tiền hàng):** `{diff:+.2f}$`",
            ]
        )

    embed.add_field(name="Tổng kết", value="\n".join(summary_lines), inline=False)
    embed.set_footer(text="Dùng /don_them để thêm | /don_chot <tiền_tổng> để tính phí")
    return embed


def is_owner(interaction: discord.Interaction) -> bool:
    owner_id = os.getenv("OWNER_ID", "").strip()
    if owner_id:
        return str(interaction.user.id) == owner_id
    if interaction.guild:
        return interaction.guild.owner_id == interaction.user.id
    return False


@bot.tree.command(name="don_chot", description="Chốt đơn nhanh: nhập tiền tổng (chưa tax) + người nhận đơn, tự trừ 9.99% phí G2G và lưu BXH")
@app_commands.describe(
    tien_tong="Tổng tiền đơn hàng chưa trừ tax (USD)",
    nguoi_nhan="Người nhận đơn (1 người: '@Bonchum' | Chia đều: '@Bonchum @marco' | Theo số lượng: '@marco 2 @Bonchum 8')",
    ghi_chu="Tên đơn hoặc ghi chú ngắn (không bắt buộc)",
    vat="% VAT tính trên phí hoa hồng G2G (mặc định 0, ví dụ đơn có VAT 20% thì nhập 20)",
    mon_stock="Tên món trong kho cần tự trừ khi chốt đơn (tùy chọn, tự gợi ý)",
    so_luong_tru="Số lượng trừ cho đơn 1 người (bỏ trống sẽ tự trừ theo số lượng trong nguoi_nhan)",
)
async def don_chot_command(
    interaction: discord.Interaction,
    tien_tong: float,
    nguoi_nhan: str,
    ghi_chu: str = "Đơn G2G",
    vat: float = 0.0,
    mon_stock: Optional[str] = None,
    so_luong_tru: Optional[int] = None,
) -> None:
    if not is_owner(interaction):
        await interaction.response.send_message("Chỉ chủ tài khoản G2G / Admin mới có quyền chốt đơn.", ephemeral=True)
        return

    if tien_tong <= 0:
        await interaction.response.send_message("Tiền tổng phải lớn hơn 0.", ephemeral=True)
        return

    tokens = [t.strip() for t in re.split(r"[\s,;]+", nguoi_nhan.strip()) if t.strip()]
    if not tokens:
        await interaction.response.send_message("Bạn chưa nhập tên người nhận đơn.", ephemeral=True)
        return

    shares: list[tuple[str, float]] = []
    i = 0
    while i < len(tokens):
        seller = tokens[i]
        qty = 1.0
        if i + 1 < len(tokens):
            try:
                qty = float(tokens[i + 1])
                i += 1
            except ValueError:
                pass
        shares.append((seller, qty))
        i += 1

    total_qty = sum(q for _, q in shares)
    if total_qty <= 0:
        await interaction.response.send_message("Tổng số lượng chia phải lớn hơn 0.", ephemeral=True)
        return

    if vat < 0:
        await interaction.response.send_message("Phần trăm VAT không được âm.", ephemeral=True)
        return

    g2g_fee = tien_tong * 0.0999
    vat_fee = g2g_fee * (vat / 100.0) if vat > 0 else 0.0
    net_g2g = tien_tong - g2g_fee - vat_fee

    lb = load_leaderboard()
    g_key = str(interaction.guild_id or "dm")
    guild_lb = lb.setdefault(g_key, {})

    entries: dict = {}
    detail_lines: list[str] = []
    total_qty_str = f"{total_qty:g}"

    for seller, qty in shares:
        amount = round(net_g2g * (qty / total_qty), 2)
        guild_lb[seller] = round(float(guild_lb.get(seller, 0.0)) + amount, 2)
        qty_str = f"{qty:g}"
        desc = f"{ghi_chu} ({qty_str}/{total_qty_str})" if len(shares) > 1 else ghi_chu
        entries.setdefault(seller, []).append({"desc": desc, "amount": amount})
        if len(shares) > 1:
            detail_lines.append(f"• {seller} ({qty_str}/{total_qty_str}): **`{amount:.2f}$`**")
        else:
            detail_lines.append(f"• {seller}: **`{amount:.2f}$`**")

    save_leaderboard(lb)
    await refresh_bxh_board(g_key)

    history = load_history()
    history.append(
        {
            "guild_id": g_key,
            "title": ghi_chu,
            "gross_total": tien_tong,
            "net_g2g": round(net_g2g, 2),
            "timestamp": discord.utils.utcnow().strftime("%d/%m %H:%M"),
            "entries": entries,
        }
    )
    save_history(history[-100:])

    stock_lines: list[str] = []
    if mon_stock and mon_stock.strip():
        stock = load_stock()
        guild_stock: dict = stock.get(g_key, {})
        item_key = resolve_stock_item_key(guild_stock, mon_stock)
        if item_key in guild_stock:
            holders = guild_stock[item_key]
            changed = False
            for seller, qty in shares:
                uid = extract_discord_user_id(seller)
                if not uid:
                    stock_lines.append(f"⚠️ Không xác định được ID từ `{seller}` để trừ stock.")
                    continue
                deduct = so_luong_tru if (so_luong_tru is not None and so_luong_tru > 0 and len(shares) == 1) else max(1, int(round(qty)))
                old_qty = int(holders.get(uid, 0))
                if old_qty <= 0:
                    stock_lines.append(f"⚠️ <@{uid}> không có **{item_key}** trong kho để trừ.")
                    continue
                new_qty = max(0, old_qty - deduct)
                if new_qty == 0:
                    holders.pop(uid, None)
                else:
                    holders[uid] = new_qty
                actual = old_qty - new_qty
                changed = True
                stock_lines.append(f"• <@{uid}>: `-{actual}` (còn **`{new_qty}`**)")
            if changed:
                item_total = sum(int(v) for v in holders.values() if int(v) > 0)
                if item_total == 0:
                    guild_stock.pop(item_key, None)
                save_stock(stock)
                await refresh_stock_board(g_key)
                icon = get_weapon_emoji(interaction.guild, item_key)
                stock_lines.insert(0, f"{icon}**{item_key}** (tổng còn: **`{item_total}`**)")
        else:
            stock_lines.append(f"⚠️ Không tìm thấy món **{item_key}** trong kho.")

    vat_line = f" **VAT ({vat:g}% phí G2G):** `-{vat_fee:.2f}$`\n" if vat > 0 else ""
    stock_section = ("\n\n**📦 Trừ Stock:**\n" + "\n".join(stock_lines)) if stock_lines else ""
    embed = discord.Embed(
        title=f"✅ Đã Chốt Đơn: {ghi_chu}",
        description=(
            f"🧾 **Tiền tổng (chưa tax):** `{tien_tong:.2f}$`\n"
            f" **Phí G2G (9.99%):** `-{g2g_fee:.2f}$`\n"
            f"{vat_line}"
            f" **Thực nhận sau phí:** **`{net_g2g:.2f}$`**\n\n"
            f"**Người hoàn thành:**\n" + "\n".join(detail_lines) + stock_section
        ),
        color=discord.Color.green(),
        timestamp=discord.utils.utcnow(),
    )
    embed.set_footer(text="Đã tự động cộng vào /bxh, lưu /lich_su" + (" và trừ stock" if stock_lines else ""))
    await interaction.response.send_message(embed=embed)


BXH_BG_IMAGE = ASSETS_DIR / "bxh_bg.jpg"


def _load_font(size: int, bold: bool = False) -> ImageFont.FreeTypeFont:
    candidates = (
        ["C:/Windows/Fonts/segoeuib.ttf", "C:/Windows/Fonts/arialbd.ttf"]
        if bold
        else ["C:/Windows/Fonts/segoeui.ttf", "C:/Windows/Fonts/arial.ttf"]
    )
    for path in candidates:
        if Path(path).exists():
            return ImageFont.truetype(path, size)
    return ImageFont.load_default()


def _resolve_seller_name(seller: str, guild: Optional[discord.Guild]) -> str:
    m = re.match(r"^<@!?(\d+)>$", seller.strip())
    if m and guild:
        member = guild.get_member(int(m.group(1)))
        if member:
            return member.display_name
    return seller


def render_bxh_image(g_key: str, guild: Optional[discord.Guild] = None) -> Optional[io.BytesIO]:
    if not BXH_BG_IMAGE.exists():
        return None

    lb = load_leaderboard()
    guild_lb: dict = lb.get(g_key, {})
    sorted_sellers = sorted(guild_lb.items(), key=lambda x: x[1], reverse=True)
    grand_total = sum(float(t) for _, t in sorted_sellers)
    history = load_history()
    total_orders = sum(1 for h in history if h.get("guild_id") == g_key)

    base = Image.open(BXH_BG_IMAGE).convert("RGBA")
    w, h = base.size

    # Dark semi-transparent overlay
    overlay = Image.new("RGBA", (w, h), (10, 10, 18, 155))
    img = Image.alpha_composite(base, overlay)
    draw = ImageDraw.Draw(img)

    title_font = _load_font(max(28, w // 22), bold=True)
    sub_font = _load_font(max(18, w // 38), bold=False)
    row_font = _load_font(max(22, w // 30), bold=True)

    pad_x = max(36, w // 18)
    y = max(36, h // 14)

    draw.text((pad_x, y), "Tính tiền bán súng", font=title_font, fill=(255, 215, 100, 255))
    y += int(title_font.size * 1.45)

    draw.text(
        (pad_x, y),
        f"Tổng tiền: {grand_total:,.2f}$   |   Số đơn: {total_orders}",
        font=sub_font,
        fill=(220, 220, 235, 255),
    )
    y += int(sub_font.size * 1.9)

    # Divider line
    draw.line([(pad_x, y), (w - pad_x, y)], fill=(255, 255, 255, 70), width=2)
    y += 22

    if not sorted_sellers:
        draw.text((pad_x, y), "Chưa có dữ liệu. Dùng /don_chot để cập nhật.", font=row_font, fill=(200, 200, 210, 255))
    else:
        rank_colors = [
            (255, 215, 0, 255),    # #1 Gold
            (220, 225, 235, 255),  # #2 Silver
            (235, 160, 95, 255),   # #3 Bronze
        ]
        for idx, (seller, total) in enumerate(sorted_sellers[:10], start=1):
            name = _resolve_seller_name(seller, guild)
            color = rank_colors[idx - 1] if idx <= 3 else (240, 240, 245, 255)
            draw.text((pad_x, y), f"#{idx}  {name}", font=row_font, fill=color)

            amount_text = f"{float(total):,.2f}$"
            bbox = draw.textbbox((0, 0), amount_text, font=row_font)
            text_w = bbox[2] - bbox[0]
            draw.text((w - pad_x - text_w, y), amount_text, font=row_font, fill=color)

            y += int(row_font.size * 1.75)
            if y > h - 50:
                break

    buf = io.BytesIO()
    img.convert("RGB").save(buf, format="PNG")
    buf.seek(0)
    return buf


def build_bxh_embed(g_key: str) -> discord.Embed:
    lb = load_leaderboard()
    guild_lb: dict = lb.get(g_key, {})
    now_ts = int(discord.utils.utcnow().timestamp())
    pending = load_pending().get(g_key)

    pending_line = ""
    if pending and float(pending.get("gross", 0)) > 0:
        p_gross = float(pending["gross"])
        p_net = float(pending["net"])
        pending_line = f" **Đang đợi chuyển về:** `{p_gross:,.2f}$` (Về PayPal: **`{p_net:,.2f}$`**)\n"

    if not guild_lb:
        desc = pending_line + "Chưa có dữ liệu kỳ mới. Dùng `/don_chot` để chốt đơn và cập nhật bảng xếp hạng."
        embed = discord.Embed(
            title="Tính tiền bán súng",
            description=desc,
            color=discord.Color.purple(),
        )
        if BXH_BG_IMAGE.exists():
            embed.set_image(url="attachment://bxh_bg.jpg")
        embed.set_footer(text="Tự động cập nhật khi chốt đơn")
        return embed

    sorted_sellers = sorted(guild_lb.items(), key=lambda x: x[1], reverse=True)
    grand_total = sum(float(t) for _, t in sorted_sellers)

    history = load_history()
    total_orders = sum(1 for h in history if h.get("guild_id") == g_key)

    lines = [
        f"Tổng doanh thu: **`{grand_total:,.2f}$`** | Số đơn: `{total_orders}` | Cập nhật: <t:{now_ts}:R>"
    ]
    if pending_line:
        lines.append(pending_line.strip())
    lines.append("")
    for idx, (seller, total) in enumerate(sorted_sellers[:15], start=1):
        lines.append(f"**#{idx}** {seller} — **`{float(total):,.2f}$`**")

    embed = discord.Embed(
        title="Tính tiền bán súng",
        description="\n".join(lines),
        color=discord.Color.purple(),
    )
    if BXH_BG_IMAGE.exists():
        embed.set_image(url="attachment://bxh_bg.jpg")
    embed.set_footer(text="ARC Raiders G2G • Tự động cập nhật")
    return embed


async def refresh_bxh_board(g_key: str) -> None:
    boards = load_bxh_board()
    info = boards.get(g_key)
    if not info:
        return

    channel_id = info.get("channel_id")
    message_id = info.get("message_id")
    if not channel_id:
        return

    channel = bot.get_channel(channel_id)
    if channel is None:
        try:
            channel = await bot.fetch_channel(channel_id)
        except Exception:
            return

    embed = build_bxh_embed(g_key)
    if message_id:
        try:
            msg = await channel.fetch_message(message_id)
            if BXH_BG_IMAGE.exists():
                await msg.edit(embed=embed, attachments=[discord.File(BXH_BG_IMAGE, filename="bxh_bg.jpg")])
            else:
                await msg.edit(embed=embed)
            return
        except Exception:
            pass

    if BXH_BG_IMAGE.exists():
        sent = await channel.send(embed=embed, file=discord.File(BXH_BG_IMAGE, filename="bxh_bg.jpg"))
    else:
        sent = await channel.send(embed=embed)
    boards[g_key] = {"channel_id": channel_id, "message_id": sent.id}
    save_bxh_board(boards)


@bot.tree.command(name="bxh_start", description="Ghim Bảng Xếp Hạng tự động cập nhật trong kênh này")
async def bxh_start_command(interaction: discord.Interaction) -> None:
    if not is_owner(interaction):
        await interaction.response.send_message("Chỉ chủ server mới có quyền tạo bảng BXH tự động.", ephemeral=True)
        return
    await interaction.response.defer(ephemeral=True)
    g_key = str(interaction.guild_id or "dm")
    embed = build_bxh_embed(g_key)
    if BXH_BG_IMAGE.exists():
        sent = await interaction.channel.send(embed=embed, file=discord.File(BXH_BG_IMAGE, filename="bxh_bg.jpg"))
    else:
        sent = await interaction.channel.send(embed=embed)

    boards = load_bxh_board()
    boards[g_key] = {"channel_id": interaction.channel_id, "message_id": sent.id}
    save_bxh_board(boards)
    await interaction.followup.send("Đã ghim Bảng Xếp Hạng tự động cập nhật tại kênh này.", ephemeral=True)


@bot.tree.command(name="bxh", description="Xem Bảng Xếp Hạng tổng tiền của mọi người")
async def bxh_command(interaction: discord.Interaction) -> None:
    g_key = str(interaction.guild_id or "dm")
    embed = build_bxh_embed(g_key)
    if BXH_BG_IMAGE.exists():
        await interaction.response.send_message(embed=embed, file=discord.File(BXH_BG_IMAGE, filename="bxh_bg.jpg"))
    else:
        await interaction.response.send_message(embed=embed)


@bot.tree.command(name="bxh_reset", description="Reset BXH & Lịch sử đơn (mặc định chuyển tổng tiền sang mục Đang đợi chuyển về)")
@app_commands.describe(
    chuyen_doi_ve="Có chuyển tổng tiền hiện tại sang mục 'Đang đợi chuyển về' không (mặc định: Có)"
)
async def bxh_reset_command(interaction: discord.Interaction, chuyen_doi_ve: bool = True) -> None:
    if not is_owner(interaction):
        await interaction.response.send_message("Chỉ chủ server mới có quyền reset BXH.", ephemeral=True)
        return
    await interaction.response.defer(ephemeral=True)
    g_key = str(interaction.guild_id or "dm")

    lb = load_leaderboard()
    guild_lb = lb.get(g_key, {})
    total_to_withdraw = sum(float(v) for v in guild_lb.values())

    msg_extra = ""
    if chuyen_doi_ve and total_to_withdraw > 0:
        pending = load_pending()
        new_gross = round(total_to_withdraw, 2)
        new_net = round(new_gross - (new_gross * 0.0299 + 0.99), 2)
        new_sellers = {seller: round(float(val), 2) for seller, val in guild_lb.items()}
        pending[g_key] = {"gross": new_gross, "net": max(0.0, new_net), "sellers": new_sellers}
        save_pending(pending)
        msg_extra = f"\n Đã chuyển `{total_to_withdraw:,.2f}$` vào mục **Đang đợi chuyển về** (Về PayPal dự kiến: `{max(0.0, new_net):,.2f}$`)."

    if g_key in lb:
        del lb[g_key]
        save_leaderboard(lb)

    history = load_history()
    new_history = [h for h in history if h.get("guild_id") != g_key]
    save_history(new_history)

    await refresh_bxh_board(g_key)
    await refresh_pending_board(g_key)
    await interaction.followup.send(
        f"Đã reset Bảng Xếp Hạng và Lịch sử đơn hàng của server.{msg_extra}",
        ephemeral=True,
    )


@bot.tree.command(name="da_nhan_tien", description="Xác nhận tiền từ G2G đã về PayPal (xóa mục Đang đợi chuyển về)")
async def da_nhan_tien_command(interaction: discord.Interaction) -> None:
    if not is_owner(interaction):
        await interaction.response.send_message("Chỉ chủ server mới có quyền dùng lệnh này.", ephemeral=True)
        return
    await interaction.response.defer(ephemeral=True)
    g_key = str(interaction.guild_id or "dm")
    pending = load_pending()
    if g_key in pending:
        item = pending[g_key]
        if float(item.get("gross", 0)) > 0:
            ch_list = load_cashout_history()
            ch_list.append(
                {
                    "guild_id": g_key,
                    "gross": item["gross"],
                    "net": item["net"],
                    "sellers": item.get("sellers", {}),
                    "timestamp": discord.utils.utcnow().strftime("%d/%m %H:%M"),
                }
            )
            save_cashout_history(ch_list[-100:])
        del pending[g_key]
        save_pending(pending)
    await refresh_bxh_board(g_key)
    await refresh_pending_board(g_key)
    await interaction.followup.send("Đã xác nhận nhận tiền — đã lưu vào `/lich_su_cashout` và reset bảng đợi.", ephemeral=True)


@bot.tree.command(name="lich_su_cashout", description="Xem lịch sử các lần đã rút tiền về PayPal")
async def lich_su_cashout_command(interaction: discord.Interaction) -> None:
    g_key = str(interaction.guild_id or "dm")
    ch_list = [c for c in load_cashout_history() if c.get("guild_id") == g_key]
    if not ch_list:
        await interaction.response.send_message("Chưa có lịch sử cashout nào.", ephemeral=True)
        return

    lines = []
    total_gross_all = 0.0
    total_net_all = 0.0
    total_bank_all = 0
    for idx, c in enumerate(reversed(ch_list[-10:]), start=1):
        p_gross = float(c.get("gross", 0))
        p_net = float(c.get("net", 0))
        p_net_vnd = round(p_net * PAYPAL_USD_TO_VND_RATE)
        p_bank_vnd = max(0, p_net_vnd - PAYPAL_BANK_FEE_VND)
        total_gross_all += p_gross
        total_net_all += p_net
        total_bank_all += p_bank_vnd

        sellers: dict = c.get("sellers", {})
        active_sellers = {k: v for k, v in sellers.items() if float(v) > 0}
        num_sellers = len(active_sellers)
        bank_fee_each = round(PAYPAL_BANK_FEE_VND / num_sellers) if num_sellers > 0 else 0

        s_lines = []
        if active_sellers and p_gross > 0:
            for s, v in sorted(active_sellers.items(), key=lambda x: x[1], reverse=True):
                s_name = _resolve_seller_name(s, interaction.guild)
                if s_name.startswith("<@") and s_name.endswith(">"):
                    uid_m = re.match(r"^<@!?(\d+)>$", s_name)
                    if uid_m:
                        try:
                            user = await bot.fetch_user(int(uid_m.group(1)))
                            s_name = user.display_name
                        except Exception:
                            pass
                s_gross = float(v)
                s_net = round(p_net * (s_gross / p_gross), 2)
                s_paypal_vnd = round(s_net * PAYPAL_USD_TO_VND_RATE)
                s_bank_vnd = max(0, s_paypal_vnd - bank_fee_each)
                s_lines.append(
                    f"└ **{s_name}**: `{s_gross:,.2f}$` → `{s_net:,.2f}$` → **`{s_bank_vnd:,}đ`**"
                )

        header = (
            f"**#{idx} • {c['timestamp']}**\n"
            f"Rút G2G: `{p_gross:,.2f}$` → PayPal: `{p_net:,.2f}$` → Bank: **`{p_bank_vnd:,}đ`**"
        )
        if s_lines:
            lines.append(header + "\n" + "\n".join(s_lines))
        else:
            lines.append(header)

    embed = discord.Embed(
        title="💳 Lịch Sử Cashout PayPal",
        description="\n\n".join(lines),
        color=discord.Color.teal(),
    )
    embed.set_footer(
        text=f"{len(ch_list)} lần rút • Tổng G2G: {total_gross_all:,.2f}$ • PayPal: {total_net_all:,.2f}$ • Bank: {total_bank_all:,}đ"
    )
    await interaction.response.send_message(embed=embed)


@bot.tree.command(name="doi_tien_start", description="Ghim bảng Tiền Đang Đợi Chuyển Về tự động cập nhật trong kênh này")
async def doi_tien_start_command(interaction: discord.Interaction) -> None:
    if not is_owner(interaction):
        await interaction.response.send_message("Chỉ chủ server mới có quyền tạo bảng này.", ephemeral=True)
        return
    await interaction.response.defer(ephemeral=True)
    g_key = str(interaction.guild_id or "dm")
    embed = build_pending_embed(g_key)
    if BXH_BG_IMAGE.exists():
        sent = await interaction.channel.send(embed=embed, file=discord.File(BXH_BG_IMAGE, filename="bxh_bg.jpg"))
    else:
        sent = await interaction.channel.send(embed=embed)
    boards = load_bxh_board()
    boards[f"{g_key}_pending"] = {"channel_id": interaction.channel_id, "message_id": sent.id}
    save_bxh_board(boards)
    await interaction.followup.send("Đã ghim bảng **Tiền Đang Đợi Chuyển Về** tại kênh này.", ephemeral=True)


@bot.tree.command(name="rut_paypal", description="Tính phí rút tiền từ G2G về PayPal (2.99% + $0.99)")
@app_commands.describe(so_tien="Tổng số tiền muốn rút từ G2G về PayPal (USD)")
async def rut_paypal_command(interaction: discord.Interaction, so_tien: float) -> None:
    if so_tien <= 0:
        await interaction.response.send_message("Số tiền rút phải lớn hơn 0.", ephemeral=True)
        return
    paypal_fee = so_tien * 0.0299 + 0.99
    net_paypal = so_tien - paypal_fee
    embed = discord.Embed(
        title=" Tính Phí Rút Về PayPal",
        description=(
            f" **Số tiền rút:** `{so_tien:.2f}$`\n"
            f" **Phí PayPal (2.99% + $0.99):** `-{paypal_fee:.2f}$`\n"
            f" **Thực nhận về PayPal:** **`{net_paypal:.2f}$`**"
        ),
        color=discord.Color.teal(),
    )
    await interaction.response.send_message(embed=embed)


@bot.tree.command(name="lich_su", description="Xem lịch sử các đơn đã chốt (ai đi đơn nào)")
@app_commands.describe(nguoi_giao="Lọc theo người giao (để trống để xem 10 đơn gần nhất)")
async def lich_su_command(
    interaction: discord.Interaction,
    nguoi_giao: Optional[str] = None,
) -> None:
    history = load_history()
    g_key = str(interaction.guild_id or "dm")
    guild_history = [h for h in history if h.get("guild_id") == g_key]

    if nguoi_giao:
        target = nguoi_giao.strip().lower()
        matched = []
        display_name = _resolve_seller_name(nguoi_giao.strip(), interaction.guild)
        if display_name.startswith("<@") and display_name.endswith(">"):
            uid_m = re.match(r"^<@!?(\d+)>$", display_name)
            if uid_m:
                try:
                    user = await bot.fetch_user(int(uid_m.group(1)))
                    display_name = user.display_name
                except Exception:
                    pass
        for h in reversed(guild_history):
            entries = h.get("entries", {})
            for seller, items in entries.items():
                seller_name = _resolve_seller_name(seller, interaction.guild)
                if target in seller.lower() or target in seller_name.lower():
                    if not seller_name.startswith("<@"):
                        display_name = seller_name
                    total = sum(float(i["amount"]) for i in items)
                    if len(entries) == 1 and h.get("gross_total"):
                        gross_part = float(h["gross_total"])
                    else:
                        gross_part = round(total / 0.9001, 2)
                    desc = ", ".join(i["desc"] for i in items)
                    matched.append(
                        f"**{h['title']}** ({h['timestamp']}) — `{gross_part:g}$` (`{total:g}$`)\n└ {desc}"
                    )
        if not matched:
            await interaction.response.send_message(
                f"Không tìm thấy đơn nào của `{display_name}`.",
                ephemeral=True,
            )
            return
        embed = discord.Embed(
            title=f"📜 Lịch Sử Đơn Của {display_name}",
            description="\n\n".join(matched[:10]),
            color=discord.Color.purple(),
        )
        await interaction.response.send_message(embed=embed)
        return

    if not guild_history:
        await interaction.response.send_message("Chưa có đơn nào được chốt.", ephemeral=True)
        return

    lines = []
    for h in reversed(guild_history[-10:]):
        gross_t = float(h.get("gross_total", 0))
        net_t = float(h.get("net_g2g", round(gross_t * 0.9001, 2)))
        sellers_summary = []
        for seller, items in h.get("entries", {}).items():
            s_total = sum(float(i["amount"]) for i in items)
            sellers_summary.append(f"{seller} (`{s_total:g}$`)")
        lines.append(
            f"**{h['title']}** ({h['timestamp']}) — `{gross_t:g}$` (`{net_t:g}$`)\n"
            f"└ {', '.join(sellers_summary)}"
        )

    embed = discord.Embed(
        title="📜 Lịch Sử 10 Đơn Gần Nhất",
        description="\n\n".join(lines),
        color=discord.Color.purple(),
    )
    await interaction.response.send_message(embed=embed)


async def order_history_autocomplete(
    interaction: discord.Interaction,
    current: str,
) -> list[app_commands.Choice[str]]:
    g_key = str(interaction.guild_id or "dm")
    history = load_history()
    query = (current or "").strip().lower()
    choices: list[app_commands.Choice[str]] = []

    for h in reversed(history):
        if h.get("guild_id") != g_key:
            continue
        ts = str(h.get("timestamp", ""))
        gross = float(h.get("gross_total", 0))
        net = float(h.get("net_g2g", 0))
        sellers = [
            _resolve_seller_name(s, interaction.guild)
            for s in h.get("entries", {}).keys()
        ]
        sellers_text = ", ".join(sellers)
        label = f"{ts} | {gross:.2f}$ (net {net:.2f}$) | {sellers_text}"
        if query and query not in label.lower():
            continue
        value = f"{ts}|{gross}|{net}"
        choices.append(app_commands.Choice(name=label[:100], value=value[:100]))
        if len(choices) >= 25:
            break
    return choices


@bot.tree.command(name="don_xoa", description="Xóa 1 đơn bị sai / hoàn tiền khỏi lịch sử và tự trừ tiền trên BXH")
@app_commands.describe(don="Chọn đơn cần xóa (gõ ngày/giờ, số tiền hoặc tên người giao để lọc)")
@app_commands.autocomplete(don=order_history_autocomplete)
async def don_xoa_command(interaction: discord.Interaction, don: str) -> None:
    if not is_owner(interaction):
        await interaction.response.send_message(
            "Chỉ chủ server mới có quyền xóa đơn khỏi BXH.", ephemeral=True
        )
        return

    await interaction.response.defer(ephemeral=True)
    g_key = str(interaction.guild_id or "dm")
    history = load_history()

    target_idx: Optional[int] = None
    for idx in range(len(history) - 1, -1, -1):
        h = history[idx]
        if h.get("guild_id") != g_key:
            continue
        key = f"{h.get('timestamp', '')}|{float(h.get('gross_total', 0))}|{float(h.get('net_g2g', 0))}"
        if key == don:
            target_idx = idx
            break

    if target_idx is None:
        await interaction.followup.send(
            "Không tìm thấy đơn đã chọn (có thể đã bị xóa trước đó).",
            ephemeral=True,
        )
        return

    removed = history.pop(target_idx)
    save_history(history)

    lb = load_leaderboard()
    guild_lb: dict = lb.get(g_key, {})
    deducted_lines: list[str] = []
    for seller, items in removed.get("entries", {}).items():
        amount = round(sum(float(i["amount"]) for i in items), 2)
        if seller in guild_lb:
            new_val = round(float(guild_lb[seller]) - amount, 2)
            if new_val <= 0:
                del guild_lb[seller]
            else:
                guild_lb[seller] = new_val
        deducted_lines.append(f"• {seller}: `-{amount:,.2f}$`")

    if guild_lb:
        lb[g_key] = guild_lb
    elif g_key in lb:
        del lb[g_key]
    save_leaderboard(lb)

    await refresh_bxh_board(g_key)

    embed = discord.Embed(
        title="🗑️ Đã Xóa Đơn Khỏi BXH",
        description=(
            f"**{removed.get('title', 'Đơn G2G')}** ({removed.get('timestamp', '')})\n"
            f"Tổng gốc: `{float(removed.get('gross_total', 0)):.2f}$` | Thực nhận: `{float(removed.get('net_g2g', 0)):.2f}$`\n\n"
            f"**Đã trừ trên BXH:**\n" + ("\n".join(deducted_lines) if deducted_lines else "Không có")
        ),
        color=discord.Color.red(),
    )
    await interaction.followup.send(embed=embed, ephemeral=True)


@bot.tree.command(name="trade", description="Tính giá thu mua súng tại VN để bán G2G sau khi trừ hết phí (mặc định lãi 40%)")
@app_commands.describe(
    gia_ban_usd="Giá bán 1 khẩu trên G2G (USD, ví dụ: 0.55, 0.8, 0.94, 1.3)",
    bien_loi_nhuan="Biên lợi nhuận mong muốn (%, mặc định: 40)",
    ten_mon="Tên súng / ghi chú (không bắt buộc)",
    so_luong="Số lượng muốn tính tổng (mặc định: 1)",
)
async def trade_command(
    interaction: discord.Interaction,
    gia_ban_usd: float,
    bien_loi_nhuan: app_commands.Range[float, 0.0, 99.0] = 40.0,
    ten_mon: str = "Item ARC Raiders",
    so_luong: app_commands.Range[int, 1, 1000] = 1,
) -> None:
    if gia_ban_usd <= 0:
        await interaction.response.send_message("Giá bán phải lớn hơn 0.", ephemeral=True)
        return

    net_ratio = 0.9001 * 0.9701  # sau phí G2G 9.99% & phí G2G->PayPal 2.99%
    net_usd_1 = gia_ban_usd * net_ratio
    net_vnd_1 = net_usd_1 * PAYPAL_USD_TO_VND_RATE

    max_buy_40 = net_vnd_1 * 0.60
    max_buy_50 = net_vnd_1 * 0.50
    max_buy_custom = net_vnd_1 * (1 - bien_loi_nhuan / 100.0)
    profit_custom = net_vnd_1 - max_buy_custom
    fixed_fee_vnd = PAYPAL_USD_TO_VND_RATE * 1.0 + PAYPAL_BANK_FEE_VND
    breakeven_qty = int(fixed_fee_vnd // profit_custom) + 1 if profit_custom > 0 else 0

    desc_lines = [
        f"🏷️ **Giá bán G2G:** `{gia_ban_usd:,.2f}$` / khẩu",
        f"💸 **Thực nhận sau phí % (12.68%):** `{net_usd_1:,.3f}$` (`≈ {round(net_vnd_1):,}đ`)",
        f"🎯 **Giá thu tối đa (lãi {bien_loi_nhuan:g}%):** **`{round(max_buy_custom):,}đ`** / khẩu *(lãi `{round(profit_custom):,}đ`)*",
    ]
    if breakeven_qty > 0:
        desc_lines.append(
            f"⚖️ **Bắt đầu có lãi:** Từ **`{breakeven_qty}` khẩu** *(bù đủ phí cố định `{round(fixed_fee_vnd):,}đ`/lần rút)*"
        )
    desc_lines.extend(
        [
            "",
            f" **Tham khảo nhanh:**",
            f"• Lãi **40%**: thu tối đa `{round(max_buy_40):,}đ` / khẩu",
            f"• Lãi **50%**: thu tối đa `{round(max_buy_50):,}đ` / khẩu",
        ]
    )

    if so_luong > 1:
        total_net_vnd = net_vnd_1 * so_luong
        total_buy_vnd = max_buy_custom * so_luong
        total_profit_vnd = total_net_vnd - total_buy_vnd
        desc_lines.extend(
            [
                "",
                f"📦 **Tổng cho `{so_luong}` khẩu:**",
                f"• Tổng vốn thu: `{round(total_buy_vnd):,}đ`",
                f"• Tổng thực nhận: `{round(total_net_vnd):,}đ`",
                f"• Tổng lãi ({bien_loi_nhuan:g}%): **`{round(total_profit_vnd):,}đ`**",
            ]
        )

    embed = discord.Embed(
        title=f"🔁 Tính Giá Trade: {ten_mon}",
        description="\n".join(desc_lines),
        color=discord.Color.blue(),
    )
    embed.set_footer(text=f"Tỷ giá PayPal: {PAYPAL_USD_TO_VND_RATE:,.3f}đ/USD • Chưa trừ phí cố định (~85,269đ/lần rút)")
    await interaction.response.send_message(embed=embed)


@bot.tree.command(name="trade_lai", description="Tính vốn, doanh thu, lời/lỗ khi thu mua súng bán G2G (không tính phí bank -60k)")
@app_commands.describe(
    so_luong="Số lượng khẩu súng thu mua",
    ten_sung="Tên khẩu súng (có gợi ý tự động)",
    gia_mua_vnd="Giá thu mua 1 khẩu (VND, ví dụ: 5000, 10000)",
    gia_ban_usd="Giá bán 1 khẩu trên G2G (USD, ví dụ: 0.55, 0.8, 1.2)",
    tru_phi_co_dinh="Trừ phí rút cố định G2G→PayPal $0.99/lần không? (mặc định: Có)",
)
@app_commands.autocomplete(ten_sung=item_autocomplete)
async def trade_lai_command(
    interaction: discord.Interaction,
    so_luong: app_commands.Range[int, 1, 10000],
    ten_sung: str,
    gia_mua_vnd: int,
    gia_ban_usd: float,
    tru_phi_co_dinh: bool = True,
) -> None:
    if gia_mua_vnd <= 0 or gia_ban_usd <= 0:
        await interaction.response.send_message(
            "Giá thu mua và giá bán phải lớn hơn 0.", ephemeral=True
        )
        return

    g2g_fee_rate = 0.0999
    pp_fee_rate = 0.0299
    fixed_fee_usd = 0.99 if tru_phi_co_dinh else 0.0
    net_ratio = (1.0 - g2g_fee_rate) * (1.0 - pp_fee_rate)

    tong_von_vnd = so_luong * gia_mua_vnd
    doanh_thu_usd = so_luong * gia_ban_usd
    sau_phi_g2g_usd = doanh_thu_usd * (1.0 - g2g_fee_rate)
    phi_g2g_usd = doanh_thu_usd - sau_phi_g2g_usd
    phi_pp_pct_usd = sau_phi_g2g_usd * pp_fee_rate
    thuc_nhan_usd = sau_phi_g2g_usd - phi_pp_pct_usd - fixed_fee_usd
    thuc_nhan_vnd = round(thuc_nhan_usd * PAYPAL_USD_TO_VND_RATE)

    loi_nhuan_vnd = thuc_nhan_vnd - tong_von_vnd
    loi_nhuan_1_vnd = loi_nhuan_vnd / so_luong
    roi_pct = (loi_nhuan_vnd / tong_von_vnd) * 100.0

    # Phân tích điểm hòa vốn (không tính -60k bank)
    net_1_vnd = gia_ban_usd * net_ratio * PAYPAL_USD_TO_VND_RATE
    lai_1_chua_fixed_vnd = net_1_vnd - gia_mua_vnd
    hoa_von_ban_usd = (
        ((tong_von_vnd / PAYPAL_USD_TO_VND_RATE) + fixed_fee_usd)
        / (so_luong * net_ratio)
    )

    if loi_nhuan_vnd > 0:
        status_text = f"🟢 **CÓ LỜI: `+{loi_nhuan_vnd:,}đ`** (`+{roi_pct:.1f}%` vốn)"
        color = discord.Color.green()
    elif loi_nhuan_vnd == 0:
        status_text = "🟡 **HÒA VỐN: `0đ`**"
        color = discord.Color.gold()
    else:
        status_text = f"🔴 **LỖ: `{loi_nhuan_vnd:,}đ`** (`{roi_pct:.1f}%` vốn)"
        color = discord.Color.red()

    fixed_line = (
        f"• Phí cố định G2G→PayPal: `-{fixed_fee_usd:.2f}$` (`≈ -{round(fixed_fee_usd * PAYPAL_USD_TO_VND_RATE):,}đ`)\n"
        if tru_phi_co_dinh
        else "• Phí cố định G2G→PayPal: `Không tính`\n"
    )

    lines = [
        f"🔫 **Súng:** `{so_luong}` × **{ten_sung}**",
        f"🛒 **Tổng vốn thu mua:** `{gia_mua_vnd:,}đ` × `{so_luong}` = **`{tong_von_vnd:,}đ`**",
        f"🏷️ **Tổng doanh thu G2G:** `{gia_ban_usd:,.3f}$` × `{so_luong}` = **`{doanh_thu_usd:,.2f}$`**",
        "",
        "**Chi tiết phí (không tính -60k rút bank):**",
        f"• Phí bán G2G (9.99%): `-{phi_g2g_usd:,.2f}$`",
        f"• Phí rút PayPal (2.99%): `-{phi_pp_pct_usd:,.2f}$`",
        fixed_line.rstrip("\n"),
        f"• **Thực nhận về PayPal:** **`{thuc_nhan_usd:,.2f}$`** (`≈ {thuc_nhan_vnd:,}đ`)",
        "",
        status_text,
        f"• Trung bình mỗi khẩu: **`{round(loi_nhuan_1_vnd):+,}đ`** / khẩu",
        "",
        "**Mốc hòa vốn / khi nào có lời:**",
        f"• Giá bán tối thiểu để hòa vốn (lô `{so_luong}` khẩu): **`{hoa_von_ban_usd:,.3f}$`** / khẩu",
    ]

    if lai_1_chua_fixed_vnd > 0:
        if tru_phi_co_dinh:
            fixed_vnd = fixed_fee_usd * PAYPAL_USD_TO_VND_RATE
            min_qty = int(fixed_vnd // lai_1_chua_fixed_vnd) + 1
            lines.append(
                f"• Số lượng tối thiểu để có lời (bù `$0.99`): từ **`{min_qty}` khẩu** *(chênh `{round(lai_1_chua_fixed_vnd):,}đ`/khẩu)*"
            )
        else:
            lines.append(
                f"• Lời ngay từ **`1` khẩu** *(chênh `+{round(lai_1_chua_fixed_vnd):,}đ`/khẩu sau phí %)*"
            )
    else:
        hoa_von_1_usd = (gia_mua_vnd / PAYPAL_USD_TO_VND_RATE) / net_ratio
        lines.append(
            f"• ⚠️ Với giá thu `{gia_mua_vnd:,}đ` và bán `{gia_ban_usd:,.3f}$`, **thu càng nhiều càng lỗ** (cần bán trên `{hoa_von_1_usd:,.3f}$`/khẩu)."
        )

    embed = discord.Embed(
        title=f"📈 Tính Lời/Lỗ Trade: {ten_sung}",
        description="\n".join(lines),
        color=color,
    )
    local_img = get_local_weapon_image(ten_sung)
    embed.set_footer(
        text=f"Tỷ giá PayPal: 1 USD = {PAYPAL_USD_TO_VND_RATE:,.3f} VND • Không tính phí -60,000đ rút bank"
    )
    if local_img:
        file = discord.File(local_img, filename=local_img.name)
        embed.set_thumbnail(url=f"attachment://{local_img.name}")
        await interaction.response.send_message(embed=embed, file=file)
    else:
        await interaction.response.send_message(embed=embed)


def load_bank_profiles() -> dict:
    if BANK_PROFILES_FILE.exists():
        try:
            return json.loads(BANK_PROFILES_FILE.read_text(encoding="utf-8"))
        except Exception:
            pass
    return {}


def save_bank_profiles(profiles: dict) -> None:
    BANK_PROFILES_FILE.write_text(
        json.dumps(profiles, indent=2, ensure_ascii=False),
        encoding="utf-8",
    )


def round_down_1000(amount_vnd: int) -> int:
    return (max(0, int(amount_vnd)) // 1000) * 1000


def extract_discord_user_id(mention: str) -> Optional[str]:
    m = re.match(r"^<@!?(\d+)>$", mention.strip())
    return m.group(1) if m else None


BANK_CODE_ALIASES: dict[str, str] = {
    "VIETINBANK": "ICB",
    "VIETIN": "ICB",
    "CTG": "ICB",
    "VIETCOMBANK": "VCB",
    "TECHCOMBANK": "TCB",
    "MBBANK": "MB",
    "MBB": "MB",
    "AGRIBANK": "VBA",
    "AGRI": "VBA",
    "VPBANK": "VPB",
    "TPBANK": "TPB",
    "SACOMBANK": "STB",
    "HDBANK": "HDB",
    "EXIMBANK": "EIB",
    "SEABANK": "SEAB",
    "LPBANK": "LPB",
    "LIENVIETPOSTBANK": "LPB",
    "LIENVIET": "LPB",
    "NAMABANK": "NAB",
    "BACABANK": "BAB",
    "PVCOMBANK": "PVCB",
    "KIENLONGBANK": "KLB",
    "ABBANK": "ABB",
    "BANVIET": "VCCB",
    "SHINHAN": "SHBVN",
    "SHINHANBANK": "SHBVN",
    "WOORIBANK": "WVN",
    "TIMO": "TIMO",
}


def normalize_bank_code(bank: str) -> str:
    raw = re.sub(r"[\s_\-]+", "", bank.strip().upper())
    return BANK_CODE_ALIASES.get(raw, raw)


def build_vietqr_url(
    bank: str,
    account: str,
    account_name: str = "",
    amount_vnd: int = 0,
    add_info: str = "",
) -> str:
    bank_code = quote(normalize_bank_code(bank))
    acc_no = quote(re.sub(r"\s+", "", account.strip()))
    url = f"https://img.vietqr.io/image/{bank_code}-{acc_no}-compact2.png"
    params = []
    if amount_vnd > 0:
        params.append(f"amount={int(amount_vnd)}")
    if add_info.strip():
        params.append(f"addInfo={quote(add_info.strip())}")
    if account_name.strip():
        params.append(f"accountName={quote(account_name.strip().upper())}")
    if params:
        url += "?" + "&".join(params)
    return url


_VIETQR_BANKS_CACHE: dict[str, int] = {}


async def resolve_vietqr_acq_id(bank: str) -> Optional[int]:
    """Tra mã BIN (acqId) từ danh sách chính thức api.vietqr.io/v2/banks."""
    if not _VIETQR_BANKS_CACHE:
        try:
            async with aiohttp.ClientSession(timeout=aiohttp.ClientTimeout(total=10)) as session:
                async with session.get("https://api.vietqr.io/v2/banks") as resp:
                    if resp.status == 200:
                        payload = await resp.json()
                        for b in payload.get("data", []) or []:
                            bin_str = str(b.get("bin") or "").strip()
                            if not bin_str.isdigit():
                                continue
                            acq_id = int(bin_str)
                            for key in (b.get("code"), b.get("shortName"), b.get("short_name"), bin_str):
                                if key:
                                    norm = re.sub(r"[\s_\-]+", "", str(key).strip().upper())
                                    _VIETQR_BANKS_CACHE[norm] = acq_id
        except Exception as exc:
            print(f"[VietQR] Không lấy được danh sách ngân hàng: {exc}")

    norm_input = normalize_bank_code(bank)
    raw_input = re.sub(r"[\s_\-]+", "", bank.strip().upper())
    return _VIETQR_BANKS_CACHE.get(norm_input) or _VIETQR_BANKS_CACHE.get(raw_input)


async def generate_vietqr_png_file(
    bank: str,
    account: str,
    account_name: str = "",
    amount_vnd: int = 0,
    add_info: str = "",
    filename: str = "vietqr.png",
) -> Optional[discord.File]:
    """Gọi POST api.vietqr.io/v2/generate để lấy ảnh PNG thật (Discord không hiển thị được SVG)."""
    acq_id = await resolve_vietqr_acq_id(bank)
    if not acq_id:
        print(f"[VietQR] Không tìm thấy mã BIN cho ngân hàng: {bank}")
        return None

    body: dict[str, object] = {
        "accountNo": re.sub(r"\s+", "", account.strip()),
        "accountName": account_name.strip().upper() or "NGUOI NHAN",
        "acqId": acq_id,
        "template": "compact2",
    }
    if amount_vnd > 0:
        body["amount"] = int(amount_vnd)
    if add_info.strip():
        body["addInfo"] = add_info.strip()

    headers = {"Content-Type": "application/json", "User-Agent": "Mozilla/5.0 (compatible; G2GBot/1.0)"}
    try:
        async with aiohttp.ClientSession(timeout=aiohttp.ClientTimeout(total=12)) as session:
            async with session.post("https://api.vietqr.io/v2/generate", json=body, headers=headers) as resp:
                data = await resp.json()
                data_url = (data.get("data") or {}).get("qrDataURL") or ""
                if data.get("code") == "00" and data_url.startswith("data:image/png;base64,"):
                    b64 = data_url.split(",", 1)[1]
                    png_bytes = base64.b64decode(b64)
                    return discord.File(io.BytesIO(png_bytes), filename=filename)
                print(f"[VietQR] API trả lỗi: code={data.get('code')} desc={data.get('desc')}")
    except Exception as exc:
        print(f"[VietQR] Lỗi tạo PNG: {exc}")
    return None


async def fetch_qr_file(qr_url: str, filename: str = "vietqr.png") -> Optional[discord.File]:
    if not qr_url:
        return None
    headers = {"User-Agent": "Mozilla/5.0 (compatible; G2GBot/1.0)"}
    try:
        async with aiohttp.ClientSession(timeout=aiohttp.ClientTimeout(total=10)) as session:
            async with session.get(qr_url, headers=headers) as resp:
                if resp.status == 200:
                    data = await resp.read()
                    if data:
                        return discord.File(io.BytesIO(data), filename=filename)
    except Exception:
        pass
    return None


def get_payout_vnd_breakdown(g_key: str) -> tuple[str, list[dict]]:
    """Trả về (nguồn dữ liệu, danh sách tiền VND từng staff).
    Ưu tiên pending_payout.json; nếu trống thì lấy lần cashout gần nhất."""
    source_label = ""
    item = load_pending().get(g_key)
    if item and float(item.get("gross", 0)) > 0:
        source_label = "Tiền Đang Đợi Chuyển Về"
    else:
        ch_list = [c for c in load_cashout_history() if c.get("guild_id") == g_key]
        if ch_list:
            item = ch_list[-1]
            ts = item.get("timestamp", "")
            source_label = f"Lần cashout gần nhất ({ts})" if ts else "Lần cashout gần nhất"
        else:
            return "", []

    p_gross = float(item.get("gross", 0))
    p_net = float(item.get("net", 0))
    sellers: dict = item.get("sellers", {})
    active_sellers = {k: v for k, v in sellers.items() if float(v) > 0}
    if not active_sellers or p_gross <= 0:
        return source_label, []

    num_sellers = len(active_sellers)
    bank_fee_each = round(PAYPAL_BANK_FEE_VND / num_sellers) if num_sellers > 0 else 0
    rows: list[dict] = []
    for seller, s_val in sorted(active_sellers.items(), key=lambda x: x[1], reverse=True):
        s_gross = float(s_val)
        s_net = round(p_net * (s_gross / p_gross), 2)
        s_paypal_vnd = round(s_net * PAYPAL_USD_TO_VND_RATE)
        exact_vnd = max(0, s_paypal_vnd - bank_fee_each)
        pay_vnd = round_down_1000(exact_vnd)
        rows.append(
            {
                "seller": seller,
                "user_id": extract_discord_user_id(seller),
                "gross_usd": s_gross,
                "exact_vnd": exact_vnd,
                "pay_vnd": pay_vnd,
            }
        )
    return source_label, rows


def build_bank_qr_embed(
    title: str,
    seller_display: str,
    profile: Optional[dict],
    pay_vnd: int = 0,
    exact_vnd: Optional[int] = None,
    gross_usd: Optional[float] = None,
    add_info: str = "",
    status_text: str = "",
    footer_text: str = "",
) -> tuple[discord.Embed, Optional[str]]:
    lines: list[str] = []
    if status_text:
        lines.append(status_text)
    lines.append(f"👤 **Người nhận:** {seller_display}")
    if pay_vnd > 0:
        lines.append(f" **Số tiền chuyển:** **`{pay_vnd:,}đ`**")
    if add_info:
        lines.append(f" **Nội dung CK:** `{add_info}`")

    qr_url: Optional[str] = None
    if profile:
        bank = (profile.get("bank") or "").strip()
        account = (profile.get("account") or "").strip()
        account_name = (profile.get("account_name") or "").strip()
        custom_qr = (profile.get("qr_url") or "").strip()
        if bank and account:
            bank_code = normalize_bank_code(bank)
            bank_label = f"{bank.upper()} ({bank_code})" if bank_code != bank.upper() else bank_code
            lines.append(f" **Ngân hàng:** `{bank_label}`")
            lines.append(f" **STK:** `{account}`")
            if account_name:
                lines.append(f" **Chủ TK:** `{account_name.upper()}`")
            qr_url = build_vietqr_url(bank_code, account, account_name, pay_vnd, add_info)
        elif custom_qr:
            lines.append(" **QR:** Sử dụng ảnh QR đã lưu")
            qr_url = custom_qr
    else:
        lines.append(" *Người này chưa lưu thông tin ngân hàng. Dùng `/bank_set` để thêm.*")

    embed = discord.Embed(
        title=title,
        description="\n".join(lines),
        color=discord.Color.green() if status_text.startswith("✅") else discord.Color.teal(),
    )
    if qr_url:
        embed.set_image(url=qr_url)
    if footer_text:
        embed.set_footer(text=footer_text)
    return embed, qr_url


async def prepare_bank_qr_message(
    title: str,
    seller_display: str,
    profile: Optional[dict],
    pay_vnd: int = 0,
    exact_vnd: Optional[int] = None,
    gross_usd: Optional[float] = None,
    add_info: str = "",
    status_text: str = "",
    footer_text: str = "",
) -> tuple[discord.Embed, Optional[discord.File]]:
    embed, qr_url = build_bank_qr_embed(
        title=title,
        seller_display=seller_display,
        profile=profile,
        pay_vnd=pay_vnd,
        exact_vnd=exact_vnd,
        gross_usd=gross_usd,
        add_info=add_info,
        status_text=status_text,
        footer_text=footer_text,
    )
    qr_file: Optional[discord.File] = None
    if profile:
        bank = (profile.get("bank") or "").strip()
        account = (profile.get("account") or "").strip()
        account_name = (profile.get("account_name") or "").strip()
        custom_qr = (profile.get("qr_url") or "").strip()
        if bank and account:
            qr_file = await generate_vietqr_png_file(
                bank=bank,
                account=account,
                account_name=account_name,
                amount_vnd=pay_vnd,
                add_info=add_info,
            )
        elif custom_qr:
            qr_file = await fetch_qr_file(custom_qr)

    if qr_file is not None:
        embed.set_image(url="attachment://vietqr.png")
    elif qr_url and profile and profile.get("bank") and profile.get("account"):
        embed.set_image(url=None)
        embed.add_field(
            name="⚠️ Lưu ý",
            value="Không tạo được ảnh QR lúc này. Kiểm tra lại mã ngân hàng / STK hoặc log console bot.",
            inline=False,
        )
    return embed, qr_file


class PayoutView(discord.ui.View):
    def __init__(self, rows: list[dict], source_label: str, add_info: str, owner_id: int) -> None:
        super().__init__(timeout=900)
        self.rows = rows
        self.source_label = source_label
        self.add_info = add_info
        self.owner_id = owner_id
        self.index = 0
        self.paid: set[int] = set()
        self._sync_buttons()

    def _sync_buttons(self) -> None:
        self.prev_btn.disabled = self.index <= 0
        self.next_btn.disabled = self.index >= len(self.rows) - 1
        if self.index in self.paid:
            self.mark_btn.label = "Đã chuyển ✅ (bỏ đánh dấu)"
            self.mark_btn.style = discord.ButtonStyle.secondary
        else:
            self.mark_btn.label = "Đánh dấu đã chuyển ✅"
            self.mark_btn.style = discord.ButtonStyle.success

    async def current_payload(self) -> tuple[discord.Embed, Optional[discord.File]]:
        row = self.rows[self.index]
        profiles = load_bank_profiles()
        uid = row.get("user_id")
        profile = profiles.get(uid) if uid else None
        is_paid = self.index in self.paid
        status_text = "✅ **Trạng thái:** Đã chuyển khoản" if is_paid else "⏳ **Trạng thái:** Chưa chuyển"
        done_count = len(self.paid)
        total_count = len(self.rows)
        footer = f"{self.source_label} • Người {self.index + 1}/{total_count} • Đã trả: {done_count}/{total_count}"
        return await prepare_bank_qr_message(
            title=f" Trả Tiền ({self.index + 1}/{total_count})",
            seller_display=row["seller"],
            profile=profile,
            pay_vnd=row["pay_vnd"],
            exact_vnd=row["exact_vnd"],
            gross_usd=row["gross_usd"],
            add_info=self.add_info,
            status_text=status_text,
            footer_text=footer,
        )

    @discord.ui.button(label="◀ Trước", style=discord.ButtonStyle.primary)
    async def prev_btn(self, interaction: discord.Interaction, button: discord.ui.Button) -> None:
        if interaction.user.id != self.owner_id:
            await interaction.response.send_message("Chỉ người gọi lệnh mới bấm được.", ephemeral=True)
            return
        await interaction.response.defer()
        if self.index > 0:
            self.index -= 1
        self._sync_buttons()
        embed, qr_file = await self.current_payload()
        attachments = [qr_file] if qr_file is not None else []
        await interaction.edit_original_response(embed=embed, attachments=attachments, view=self)

    @discord.ui.button(label="Đánh dấu đã chuyển ✅", style=discord.ButtonStyle.success)
    async def mark_btn(self, interaction: discord.Interaction, button: discord.ui.Button) -> None:
        if interaction.user.id != self.owner_id:
            await interaction.response.send_message("Chỉ người gọi lệnh mới bấm được.", ephemeral=True)
            return
        await interaction.response.defer()
        if self.index in self.paid:
            self.paid.remove(self.index)
        else:
            self.paid.add(self.index)
        self._sync_buttons()
        embed, qr_file = await self.current_payload()
        attachments = [qr_file] if qr_file is not None else []
        await interaction.edit_original_response(embed=embed, attachments=attachments, view=self)

    @discord.ui.button(label="Tiếp ▶", style=discord.ButtonStyle.primary)
    async def next_btn(self, interaction: discord.Interaction, button: discord.ui.Button) -> None:
        if interaction.user.id != self.owner_id:
            await interaction.response.send_message("Chỉ người gọi lệnh mới bấm được.", ephemeral=True)
            return
        await interaction.response.defer()
        if self.index < len(self.rows) - 1:
            self.index += 1
        self._sync_buttons()
        embed, qr_file = await self.current_payload()
        attachments = [qr_file] if qr_file is not None else []
        await interaction.edit_original_response(embed=embed, attachments=attachments, view=self)


@bot.tree.command(name="bank_set", description="Lưu thông tin ngân hàng / mã QR để nhận tiền (tự tạo VietQR)")
@app_commands.describe(
    ngan_hang="Mã/tên ngân hàng (vd: MB, VCB, TCB, ACB, BIDV, TPB, VPB, ICB, VBA, MOMO...)",
    so_tai_khoan="Số tài khoản ngân hàng",
    ten_chu_tk="Tên chủ tài khoản không dấu (vd: NGUYEN VAN A)",
    qr_anh="Ảnh QR dự phòng (tùy chọn, dùng nếu không nhập ngân hàng/STK)",
    nguoi_dung="Người cần lưu hộ (chỉ Owner/Admin dùng được)",
)
async def bank_set_command(
    interaction: discord.Interaction,
    ngan_hang: str = "",
    so_tai_khoan: str = "",
    ten_chu_tk: str = "",
    qr_anh: Optional[discord.Attachment] = None,
    nguoi_dung: Optional[discord.Member] = None,
) -> None:
    target = nguoi_dung or interaction.user
    if nguoi_dung and nguoi_dung.id != interaction.user.id and not is_owner(interaction):
        await interaction.response.send_message("Chỉ Owner mới có quyền lưu thông tin ngân hàng hộ người khác.", ephemeral=True)
        return

    bank_clean = ngan_hang.strip().upper()
    acc_clean = re.sub(r"\s+", "", so_tai_khoan.strip())
    name_clean = ten_chu_tk.strip().upper()
    qr_url = qr_anh.url if qr_anh else ""

    if not ((bank_clean and acc_clean) or qr_url):
        await interaction.response.send_message(
            "Vui lòng nhập **`ngan_hang` + `so_tai_khoan`** (để tự tạo VietQR) hoặc đính kèm **`qr_anh`**.",
            ephemeral=True,
        )
        return

    profiles = load_bank_profiles()
    profiles[str(target.id)] = {
        "bank": bank_clean,
        "account": acc_clean,
        "account_name": name_clean,
        "qr_url": qr_url,
        "display_name": target.display_name,
    }
    save_bank_profiles(profiles)

    await interaction.response.defer(ephemeral=True)
    embed, qr_file = await prepare_bank_qr_message(
        title="✅ Đã Lưu Thông Tin Ngân Hàng",
        seller_display=target.mention,
        profile=profiles[str(target.id)],
        footer_text="Chỉ mình bạn thấy tin nhắn này • Dùng /bank_qr để xem lại",
    )
    if qr_file is not None:
        await interaction.followup.send(embed=embed, file=qr_file, ephemeral=True)
    else:
        await interaction.followup.send(embed=embed, ephemeral=True)


@bot.tree.command(name="bank_qr", description="Xem thông tin ngân hàng và mã VietQR của bạn hoặc một staff")
@app_commands.describe(
    nguoi_dung="Người cần xem mã QR (bỏ trống để xem của bạn)",
    so_tien_vnd="Số tiền VND muốn điền sẵn (tự làm tròn xuống hàng nghìn)",
    noi_dung="Nội dung chuyển khoản (không bắt buộc)",
)
async def bank_qr_command(
    interaction: discord.Interaction,
    nguoi_dung: Optional[discord.Member] = None,
    so_tien_vnd: int = 0,
    noi_dung: str = "Tra tien G2G",
) -> None:
    target = nguoi_dung or interaction.user
    if nguoi_dung and nguoi_dung.id != interaction.user.id and not is_owner(interaction):
        await interaction.response.send_message("Chỉ Owner mới có quyền xem thông tin ngân hàng của người khác.", ephemeral=True)
        return

    profiles = load_bank_profiles()
    profile = profiles.get(str(target.id))
    if not profile:
        await interaction.response.send_message(
            f"{target.mention} chưa lưu thông tin ngân hàng. Dùng `/bank_set` để thêm.",
            ephemeral=True,
        )
        return

    await interaction.response.defer(ephemeral=True)
    pay_vnd = round_down_1000(so_tien_vnd) if so_tien_vnd > 0 else 0
    embed, qr_file = await prepare_bank_qr_message(
        title="🏦 Mã VietQR Chuyển Khoản",
        seller_display=target.mention,
        profile=profile,
        pay_vnd=pay_vnd,
        exact_vnd=so_tien_vnd if so_tien_vnd > 0 else None,
        add_info=noi_dung if pay_vnd > 0 else "",
        footer_text="Chỉ mình bạn thấy tin nhắn này",
    )
    if qr_file is not None:
        await interaction.followup.send(embed=embed, file=qr_file, ephemeral=True)
    else:
        await interaction.followup.send(embed=embed, ephemeral=True)


@bot.tree.command(name="bank_xoa", description="Xóa thông tin ngân hàng đã lưu")
@app_commands.describe(nguoi_dung="Người cần xóa hộ (chỉ Owner dùng được)")
async def bank_xoa_command(
    interaction: discord.Interaction,
    nguoi_dung: Optional[discord.Member] = None,
) -> None:
    target = nguoi_dung or interaction.user
    if nguoi_dung and nguoi_dung.id != interaction.user.id and not is_owner(interaction):
        await interaction.response.send_message("Chỉ Owner mới có quyền xóa hộ người khác.", ephemeral=True)
        return

    profiles = load_bank_profiles()
    if str(target.id) not in profiles:
        await interaction.response.send_message(f"{target.mention} chưa có thông tin ngân hàng để xóa.", ephemeral=True)
        return

    del profiles[str(target.id)]
    save_bank_profiles(profiles)
    await interaction.response.send_message(f"Đã xóa thông tin ngân hàng của {target.mention}.", ephemeral=True)


@bot.tree.command(name="tra_tien", description="Hiện mã VietQR từng staff từ bảng Tiền Đang Đợi Chuyển Về (làm tròn xuống 1,000đ)")
@app_commands.describe(
    nguoi_nhan="Chỉ hiện 1 staff cụ thể (bỏ trống để duyệt lần lượt tất cả)",
    noi_dung="Nội dung chuyển khoản (mặc định: Tra tien G2G)",
)
async def tra_tien_command(
    interaction: discord.Interaction,
    nguoi_nhan: Optional[discord.Member] = None,
    noi_dung: str = "Tra tien G2G",
) -> None:
    if not is_owner(interaction):
        await interaction.response.send_message("Chỉ Owner mới có quyền dùng lệnh `/tra_tien`.", ephemeral=True)
        return

    g_key = str(interaction.guild_id or "dm")
    source_label, rows = get_payout_vnd_breakdown(g_key)
    if not rows:
        await interaction.response.send_message(
            "Chưa có dữ liệu tiền về trong **Tiền Đang Đợi Chuyển Về** hoặc lịch sử cashout.",
            ephemeral=True,
        )
        return

    if nguoi_nhan is not None:
        target_id = str(nguoi_nhan.id)
        rows = [r for r in rows if r.get("user_id") == target_id]
        if not rows:
            await interaction.response.send_message(
                f"Không tìm thấy {nguoi_nhan.mention} trong `{source_label}`.",
                ephemeral=True,
            )
            return

    await interaction.response.defer(ephemeral=True)
    view = PayoutView(rows=rows, source_label=source_label, add_info=noi_dung, owner_id=interaction.user.id)
    embed, qr_file = await view.current_payload()
    if qr_file is not None:
        await interaction.followup.send(embed=embed, file=qr_file, view=view, ephemeral=True)
    else:
        await interaction.followup.send(embed=embed, view=view, ephemeral=True)


def load_stock() -> dict:
    if STOCK_FILE.exists():
        try:
            return json.loads(STOCK_FILE.read_text(encoding="utf-8"))
        except Exception:
            pass
    return {}


def save_stock(stock: dict) -> None:
    STOCK_FILE.write_text(
        json.dumps(stock, indent=2, ensure_ascii=False),
        encoding="utf-8",
    )


def load_stock_prices() -> dict:
    if STOCK_PRICES_FILE.exists():
        try:
            return json.loads(STOCK_PRICES_FILE.read_text(encoding="utf-8"))
        except Exception:
            pass
    return {}


def save_stock_prices(prices: dict) -> None:
    STOCK_PRICES_FILE.write_text(
        json.dumps(prices, indent=2, ensure_ascii=False),
        encoding="utf-8",
    )


def format_stock_price(price_info: Optional[dict], qty: int = 1) -> str:
    if not price_info:
        return ""
    price = float(price_info.get("price", 0))
    if price <= 0:
        return ""
    currency = (price_info.get("currency") or "USD").upper()
    total = price * qty
    if currency == "VND":
        return f"{round(total):,}đ"
    formatted = f"{total:,.6f}".rstrip("0")
    if formatted.endswith("."):
        formatted += "00"
    elif len(formatted.split(".")[1]) < 2:
        formatted += "0"
    return f"{formatted}$"


def get_stock_bg_path() -> Optional[Path]:
    for name in ("stock_bg.gif", "stock_bg.png", "stock_bg.jpg"):
        p = ASSETS_DIR / name
        if p.exists():
            return p
    return None


def resolve_stock_item_key(guild_stock: dict, raw_name: str) -> str:
    cleaned = re.sub(r"\s+", " ", raw_name.strip())
    lowered = cleaned.lower()
    for existing in guild_stock.keys():
        if existing.lower() == lowered:
            return existing
    return cleaned


def build_stock_embed(
    g_key: str,
    filter_user_id: Optional[str] = None,
    filter_item: Optional[str] = None,
    guild: Optional[discord.Guild] = None,
) -> discord.Embed:
    guild_stock: dict = load_stock().get(g_key, {})
    guild_prices: dict = load_stock_prices().get(g_key, {})
    now_ts = int(discord.utils.utcnow().timestamp())

    title = "📦 Kho Hàng Hiện Có"
    if filter_user_id:
        title = " Kho Hàng Cá Nhân"

    lines: list[str] = []
    if filter_user_id:
        lines.append(f" **Người cầm:** <@{filter_user_id}>")
    lines.append(f" **Cập nhật:** <t:{now_ts}:R>\n")

    matched_items = 0
    total_qty_all = 0
    filter_item_lower = filter_item.strip().lower() if filter_item else None

    for item_name in sorted(guild_stock.keys(), key=lambda x: x.lower()):
        if filter_item_lower and filter_item_lower not in item_name.lower():
            continue
        holders: dict = guild_stock.get(item_name, {})
        active = {uid: int(qty) for uid, qty in holders.items() if int(qty) > 0}
        price_info = guild_prices.get(item_name)
        unit_str = format_stock_price(price_info, 1)
        desc_str = (price_info.get("desc") or "").strip() if isinstance(price_info, dict) else ""
        desc_tag = f" — {desc_str}" if desc_str else ""
        price_tag = f" • Đơn giá: **`{unit_str}`**" if unit_str else ""
        icon = get_weapon_emoji(guild, item_name)

        if filter_user_id:
            qty = active.get(filter_user_id, 0)
            if qty <= 0:
                continue
            matched_items += 1
            total_qty_all += qty
            lines.append(f"**{matched_items}.** {icon}**{item_name}**{desc_tag}{price_tag}\n└ `{qty}`")
        else:
            if not active:
                continue
            item_total = sum(active.values())
            matched_items += 1
            total_qty_all += item_total
            parts = [
                f"<@{uid}>: `{qty}`"
                for uid, qty in sorted(active.items(), key=lambda x: x[1], reverse=True)
            ]
            lines.append(
                f"**{matched_items}.** {icon}**{item_name}**{desc_tag}{price_tag}\n"
                f"└ " + " | ".join(parts) + f" — **Tổng:** **`{item_total}`**"
            )

    if matched_items == 0:
        lines.append("*Hiện chưa có hàng nào trong kho. Dùng `/stock_them` để nhập.*")

    embed = discord.Embed(
        title=title,
        description="\n\n".join(lines[:1] + ["\n\n".join(lines[1:])]) if len(lines) > 1 else "\n".join(lines),
        color=discord.Color.blue(),
    )
    bg_path = get_stock_bg_path()
    if bg_path is not None:
        embed.set_image(url=f"attachment://{bg_path.name}")
    embed.set_footer(
        text=f"{matched_items} loại hàng • Tổng SL: {total_qty_all} • /stock_them | /stock_gia | /stock_chung"
    )
    return embed


async def refresh_stock_board(g_key: str) -> None:
    boards = load_bxh_board()
    info = boards.get(f"{g_key}_stock")
    if not info:
        return
    channel_id = info.get("channel_id")
    message_id = info.get("message_id")
    if not channel_id or not message_id:
        return
    channel = bot.get_channel(channel_id)
    if channel is None:
        try:
            channel = await bot.fetch_channel(channel_id)
        except Exception:
            return
    guild = getattr(channel, "guild", None)
    for item_name in load_stock().get(g_key, {}).keys():
        if not get_weapon_emoji(guild, item_name):
            await bot.ensure_item_emoji(item_name)
    embed = build_stock_embed(g_key, guild=guild)
    bg_path = get_stock_bg_path()
    try:
        msg = await channel.fetch_message(message_id)
        if bg_path is not None:
            await msg.edit(embed=embed, attachments=[discord.File(bg_path, filename=bg_path.name)])
        else:
            await msg.edit(embed=embed)
    except Exception:
        pass


async def stock_item_autocomplete(
    interaction: discord.Interaction,
    current: str,
) -> list[app_commands.Choice[str]]:
    g_key = str(interaction.guild_id or "dm")
    guild_stock: dict = load_stock().get(g_key, {})
    cur = current.strip().lower()
    choices: list[app_commands.Choice[str]] = []
    for name in sorted(guild_stock.keys(), key=lambda x: x.lower()):
        if not cur or cur in name.lower():
            choices.append(app_commands.Choice(name=name[:100], value=name[:100]))
        if len(choices) >= 25:
            break
    return choices


don_chot_command.autocomplete("mon_stock")(stock_item_autocomplete)


@bot.tree.command(name="stock_them", description="Thêm hàng vào kho của bạn (tên món tự nhập tự do)")
@app_commands.describe(
    mon="Tên món hàng (tự nhập mới hoặc chọn từ gợi ý)",
    so_luong="Số lượng muốn cộng thêm (mặc định 1)",
    mo_ta="Mô tả ngắn (tùy chọn, vd: full phụ kiện)",
    gia="Giá đơn vị mỗi khẩu (tùy chọn, sẽ lưu làm giá chung của món)",
    don_vi="Đơn vị tiền của giá (mặc định USD)",
    nguoi_dung="Người cần cộng hộ (chỉ Owner dùng được)",
)
@app_commands.autocomplete(mon=stock_item_autocomplete)
async def stock_them_command(
    interaction: discord.Interaction,
    mon: str,
    so_luong: int = 1,
    mo_ta: Optional[str] = None,
    gia: Optional[float] = None,
    don_vi: Literal["USD", "VND"] = "USD",
    nguoi_dung: Optional[discord.Member] = None,
) -> None:
    if so_luong <= 0:
        await interaction.response.send_message("Số lượng phải lớn hơn 0.", ephemeral=True)
        return
    if gia is not None and gia < 0:
        await interaction.response.send_message("Giá đơn vị không được âm.", ephemeral=True)
        return
    target = nguoi_dung or interaction.user
    if nguoi_dung and nguoi_dung.id != interaction.user.id and not is_owner(interaction):
        await interaction.response.send_message("Chỉ Owner mới có quyền nhập hộ người khác.", ephemeral=True)
        return

    g_key = str(interaction.guild_id or "dm")
    stock = load_stock()
    guild_stock = stock.setdefault(g_key, {})
    item_key = resolve_stock_item_key(guild_stock, mon)
    if not item_key:
        await interaction.response.send_message("Tên món hàng không hợp lệ.", ephemeral=True)
        return

    await interaction.response.defer()

    holders = guild_stock.setdefault(item_key, {})
    uid = str(target.id)
    new_qty = int(holders.get(uid, 0)) + so_luong
    holders[uid] = new_qty
    save_stock(stock)
    await bot.ensure_item_emoji(item_key)

    meta_notes: list[str] = []
    if gia is not None or mo_ta is not None:
        prices = load_stock_prices()
        guild_prices = prices.setdefault(g_key, {})
        meta = dict(guild_prices.get(item_key) or {})
        if gia is not None:
            if gia == 0:
                meta.pop("price", None)
                meta.pop("currency", None)
            else:
                meta["price"] = float(gia)
                meta["currency"] = don_vi
                meta_notes.append(f"đơn giá: **`{format_stock_price(meta, 1)}`**")
        if mo_ta is not None:
            desc_clean = mo_ta.strip()
            if not desc_clean:
                meta.pop("desc", None)
            else:
                meta["desc"] = desc_clean
                meta_notes.append(f"mô tả: *{desc_clean}*")
        if meta:
            guild_prices[item_key] = meta
        else:
            guild_prices.pop(item_key, None)
        save_stock_prices(prices)

    await refresh_stock_board(g_key)

    item_total = sum(int(v) for v in holders.values() if int(v) > 0)
    extra = (" | " + " | ".join(meta_notes)) if meta_notes else ""
    await interaction.followup.send(
        f" {target.mention} đã thêm **`+{so_luong}`** **{item_key}** "
        f"(đang cầm: **`{new_qty}`** | tổng kho: **`{item_total}`**{extra})."
    )


@bot.tree.command(name="stock_gia", description="Đặt hoặc cập nhật giá đơn vị / mô tả cho món hàng trong kho")
@app_commands.describe(
    mon="Tên món hàng",
    gia="Giá mỗi khẩu (nhập 0 để xóa giá, bỏ trống để giữ nguyên)",
    don_vi="Đơn vị tiền (USD hoặc VND, mặc định USD)",
    mo_ta="Mô tả ngắn (vd: full phụ kiện; để '-' để xóa mô tả)",
)
@app_commands.autocomplete(mon=stock_item_autocomplete)
async def stock_gia_command(
    interaction: discord.Interaction,
    mon: str,
    gia: Optional[float] = None,
    don_vi: Literal["USD", "VND"] = "USD",
    mo_ta: Optional[str] = None,
) -> None:
    if gia is not None and gia < 0:
        await interaction.response.send_message("Giá không được âm.", ephemeral=True)
        return
    if gia is None and mo_ta is None:
        await interaction.response.send_message("Nhập ít nhất `gia` hoặc `mo_ta` để cập nhật.", ephemeral=True)
        return
    g_key = str(interaction.guild_id or "dm")
    guild_stock = load_stock().get(g_key, {})
    item_key = resolve_stock_item_key(guild_stock, mon)

    prices = load_stock_prices()
    guild_prices = prices.setdefault(g_key, {})
    meta = dict(guild_prices.get(item_key) or {})
    updates: list[str] = []

    if gia is not None:
        if gia == 0:
            meta.pop("price", None)
            meta.pop("currency", None)
            updates.append("đã xóa giá")
        else:
            meta["price"] = float(gia)
            meta["currency"] = don_vi
            updates.append(f"đơn giá: **`{format_stock_price(meta, 1)}`** / khẩu")

    if mo_ta is not None:
        desc_clean = mo_ta.strip()
        if not desc_clean or desc_clean == "-":
            meta.pop("desc", None)
            updates.append("đã xóa mô tả")
        else:
            meta["desc"] = desc_clean
            updates.append(f"mô tả: *{desc_clean}*")

    if meta:
        guild_prices[item_key] = meta
    else:
        guild_prices.pop(item_key, None)

    await interaction.response.defer()
    save_stock_prices(prices)
    await refresh_stock_board(g_key)
    await interaction.followup.send(
        f" Đã cập nhật **{item_key}**: " + " | ".join(updates) + "."
    )


@bot.tree.command(name="stock_tru", description="Trừ hàng khỏi kho của bạn khi đã giao đơn")
@app_commands.describe(
    mon="Tên món hàng cần trừ",
    so_luong="Số lượng muốn trừ (mặc định 1)",
    nguoi_dung="Người cần trừ hộ (chỉ Owner dùng được)",
)
@app_commands.autocomplete(mon=stock_item_autocomplete)
async def stock_tru_command(
    interaction: discord.Interaction,
    mon: str,
    so_luong: int = 1,
    nguoi_dung: Optional[discord.Member] = None,
) -> None:
    if so_luong <= 0:
        await interaction.response.send_message("Số lượng phải lớn hơn 0.", ephemeral=True)
        return
    target = nguoi_dung or interaction.user
    if nguoi_dung and nguoi_dung.id != interaction.user.id and not is_owner(interaction):
        await interaction.response.send_message("Chỉ Owner mới có quyền trừ hộ người khác.", ephemeral=True)
        return

    g_key = str(interaction.guild_id or "dm")
    stock = load_stock()
    guild_stock = stock.get(g_key, {})
    item_key = resolve_stock_item_key(guild_stock, mon)
    if item_key not in guild_stock:
        await interaction.response.send_message(f"Chưa có món **{item_key}** trong kho.", ephemeral=True)
        return

    holders = guild_stock[item_key]
    uid = str(target.id)
    old_qty = int(holders.get(uid, 0))
    if old_qty <= 0:
        await interaction.response.send_message(f"{target.mention} không có **{item_key}** để trừ.", ephemeral=True)
        return

    new_qty = max(0, old_qty - so_luong)
    if new_qty == 0:
        holders.pop(uid, None)
    else:
        holders[uid] = new_qty

    item_total = sum(int(v) for v in holders.values() if int(v) > 0)
    if item_total == 0:
        guild_stock.pop(item_key, None)

    await interaction.response.defer()
    save_stock(stock)
    await refresh_stock_board(g_key)

    await interaction.followup.send(
        f"➖ {target.mention} đã trừ **`-{so_luong}`** **{item_key}** "
        f"(còn lại: **`{new_qty}`** | tổng kho: **`{item_total}`**)."
    )


@bot.tree.command(name="stock_set", description="Chỉnh lại đúng số lượng thực tế đang cầm (nhập 0 để xóa món)")
@app_commands.describe(
    mon="Tên món hàng",
    so_luong="Số lượng thực tế đang cầm (>= 0)",
    nguoi_dung="Người cần chỉnh hộ (chỉ Owner dùng được)",
)
@app_commands.autocomplete(mon=stock_item_autocomplete)
async def stock_set_command(
    interaction: discord.Interaction,
    mon: str,
    so_luong: int,
    nguoi_dung: Optional[discord.Member] = None,
) -> None:
    if so_luong < 0:
        await interaction.response.send_message("Số lượng không được âm.", ephemeral=True)
        return
    target = nguoi_dung or interaction.user
    if nguoi_dung and nguoi_dung.id != interaction.user.id and not is_owner(interaction):
        await interaction.response.send_message("Chỉ Owner mới có quyền chỉnh hộ người khác.", ephemeral=True)
        return

    g_key = str(interaction.guild_id or "dm")
    stock = load_stock()
    guild_stock = stock.setdefault(g_key, {})
    item_key = resolve_stock_item_key(guild_stock, mon)
    if not item_key:
        await interaction.response.send_message("Tên món hàng không hợp lệ.", ephemeral=True)
        return

    holders = guild_stock.setdefault(item_key, {})
    uid = str(target.id)
    if so_luong == 0:
        holders.pop(uid, None)
    else:
        holders[uid] = so_luong

    item_total = sum(int(v) for v in holders.values() if int(v) > 0)
    if item_total == 0:
        guild_stock.pop(item_key, None)

    await interaction.response.defer()
    save_stock(stock)
    await refresh_stock_board(g_key)

    await interaction.followup.send(
        f"✏️ Đã đặt lại **{item_key}** của {target.mention} = **`{so_luong}`** (tổng kho: **`{item_total}`**)."
    )


@bot.tree.command(name="stock_xem", description="Xem toàn bộ kho hàng hoặc lọc theo người / tên món")
@app_commands.describe(
    nguoi_dung="Chỉ xem hàng của 1 người (không bắt buộc)",
    mon="Lọc theo tên món (không bắt buộc)",
)
@app_commands.autocomplete(mon=stock_item_autocomplete)
async def stock_xem_command(
    interaction: discord.Interaction,
    nguoi_dung: Optional[discord.Member] = None,
    mon: Optional[str] = None,
) -> None:
    g_key = str(interaction.guild_id or "dm")
    await interaction.response.defer()
    for item_name in load_stock().get(g_key, {}).keys():
        if not get_weapon_emoji(interaction.guild, item_name):
            await bot.ensure_item_emoji(item_name)
    embed = build_stock_embed(
        g_key,
        filter_user_id=str(nguoi_dung.id) if nguoi_dung else None,
        filter_item=mon,
        guild=interaction.guild,
    )
    bg_path = get_stock_bg_path()
    if bg_path is not None:
        await interaction.followup.send(embed=embed, file=discord.File(bg_path, filename=bg_path.name))
    else:
        await interaction.followup.send(embed=embed)


@bot.tree.command(name="stock_start", description="Ghim bảng Kho Hàng Hiện Có tự động cập nhật tại kênh này")
async def stock_start_command(interaction: discord.Interaction) -> None:
    if not is_owner(interaction):
        await interaction.response.send_message("Chỉ Owner mới có quyền ghim bảng stock.", ephemeral=True)
        return
    await interaction.response.defer(ephemeral=True)
    g_key = str(interaction.guild_id or "dm")
    for item_name in load_stock().get(g_key, {}).keys():
        if not get_weapon_emoji(interaction.guild, item_name):
            await bot.ensure_item_emoji(item_name)
    embed = build_stock_embed(g_key, guild=interaction.guild)
    bg_path = get_stock_bg_path()
    if bg_path is not None:
        msg = await interaction.channel.send(embed=embed, file=discord.File(bg_path, filename=bg_path.name))
    else:
        msg = await interaction.channel.send(embed=embed)
    boards = load_bxh_board()
    boards[f"{g_key}_stock"] = {"channel_id": interaction.channel_id, "message_id": msg.id}
    save_bxh_board(boards)
    await interaction.followup.send("Đã ghim bảng **Kho Hàng Hiện Có** tại kênh này.", ephemeral=True)


class StockQtyModal(discord.ui.Modal):
    def __init__(self, g_key: str, item_key: str, mode: Literal["add", "sub"], view: "StockJointView") -> None:
        title = f"{'Thêm' if mode == 'add' else 'Trừ'} {item_key}"
        super().__init__(title=title[:45])
        self.g_key = g_key
        self.item_key = item_key
        self.mode = mode
        self.parent_view = view
        self.qty_input = discord.ui.TextInput(
            label="Số lượng",
            placeholder="Nhập số nguyên dương (vd: 5)",
            default="1",
            max_length=6,
        )
        self.add_item(self.qty_input)

    async def on_submit(self, interaction: discord.Interaction) -> None:
        raw = str(self.qty_input.value).strip()
        try:
            qty = int(raw)
        except ValueError:
            await interaction.response.send_message("Số lượng phải là số nguyên.", ephemeral=True)
            return
        if qty <= 0:
            await interaction.response.send_message("Số lượng phải lớn hơn 0.", ephemeral=True)
            return
        await self.parent_view.apply_change(interaction, self.item_key, qty if self.mode == "add" else -qty)


class StockJointView(discord.ui.View):
    def __init__(self, g_key: str, items: list[str], selected: Optional[str] = None) -> None:
        super().__init__(timeout=300)
        self.g_key = g_key
        self.items = items[:25]
        self.selected = selected or (self.items[0] if self.items else None)

        options = [
            discord.SelectOption(label=name[:100], value=name[:100], default=(name == self.selected))
            for name in self.items
        ]
        self.select = discord.ui.Select(
            placeholder="Chọn món hàng muốn bán chung...",
            options=options,
            row=0,
        )
        self.select.callback = self.on_select
        self.add_item(self.select)

    def _sync_defaults(self) -> None:
        for opt in self.select.options:
            opt.default = (opt.value == self.selected)

    async def on_select(self, interaction: discord.Interaction) -> None:
        self.selected = self.select.values[0]
        self._sync_defaults()
        await interaction.response.edit_message(embed=self.build_embed(interaction.guild), view=self)

    def build_embed(self, guild: Optional[discord.Guild] = None) -> discord.Embed:
        guild_stock: dict = load_stock().get(self.g_key, {})
        guild_prices: dict = load_stock_prices().get(self.g_key, {})
        item_key = self.selected or ""
        holders: dict = guild_stock.get(item_key, {})
        active = {uid: int(q) for uid, q in holders.items() if int(q) > 0}
        total = sum(active.values())
        price_info = guild_prices.get(item_key)
        unit_str = format_stock_price(price_info, 1)
        desc_str = (price_info.get("desc") or "").strip() if isinstance(price_info, dict) else ""
        desc_tag = f" — {desc_str}" if desc_str else ""
        price_tag = f" • Đơn giá: **`{unit_str}`**" if unit_str else ""
        icon = get_weapon_emoji(guild, item_key)

        lines = [f"{icon}**{item_key}**{desc_tag}{price_tag}"]
        if not active:
            lines.append("└ *Chưa ai giữ món này.*")

        embed = discord.Embed(
            title="🤝 Bán Chung Hàng Trong Kho",
            description="\n".join(lines),
            color=discord.Color.teal(),
        )
        if active:
            for uid, q in sorted(active.items(), key=lambda x: x[1], reverse=True):
                embed.add_field(name="\u200b", value=f"<@{uid}>: **`{q}`**", inline=True)
            embed.add_field(name="\u200b", value=f"**Tổng:** **`{total}`**", inline=True)
        embed.set_footer(text="Chọn món ở menu trên rồi bấm nút để cộng/trừ vào phần của bạn")
        return embed

    async def apply_change(self, interaction: discord.Interaction, item_key: str, delta: int) -> None:
        stock = load_stock()
        guild_stock = stock.setdefault(self.g_key, {})
        resolved = resolve_stock_item_key(guild_stock, item_key)
        holders = guild_stock.setdefault(resolved, {})
        uid = str(interaction.user.id)
        old_qty = int(holders.get(uid, 0))
        new_qty = max(0, old_qty + delta)

        if new_qty == 0:
            holders.pop(uid, None)
        else:
            holders[uid] = new_qty

        item_total = sum(int(v) for v in holders.values() if int(v) > 0)
        if item_total == 0:
            guild_stock.pop(resolved, None)

        save_stock(stock)
        await refresh_stock_board(self.g_key)
        await interaction.response.edit_message(embed=self.build_embed(interaction.guild), view=self)

    @discord.ui.button(label="+1", style=discord.ButtonStyle.success, row=1)
    async def add_one_btn(self, interaction: discord.Interaction, button: discord.ui.Button) -> None:
        if self.selected:
            await self.apply_change(interaction, self.selected, 1)

    @discord.ui.button(label="-1", style=discord.ButtonStyle.danger, row=1)
    async def sub_one_btn(self, interaction: discord.Interaction, button: discord.ui.Button) -> None:
        if self.selected:
            await self.apply_change(interaction, self.selected, -1)

    @discord.ui.button(label="+ Thêm SL", style=discord.ButtonStyle.primary, row=1)
    async def add_many_btn(self, interaction: discord.Interaction, button: discord.ui.Button) -> None:
        if self.selected:
            await interaction.response.send_modal(StockQtyModal(self.g_key, self.selected, "add", self))

    @discord.ui.button(label="- Trừ SL", style=discord.ButtonStyle.secondary, row=1)
    async def sub_many_btn(self, interaction: discord.Interaction, button: discord.ui.Button) -> None:
        if self.selected:
            await interaction.response.send_modal(StockQtyModal(self.g_key, self.selected, "sub", self))


@bot.tree.command(name="stock_chung", description="Cộng thêm số lượng và người bán chung vào món hàng có sẵn trong kho")
@app_commands.describe(
    mon="Chọn món hàng đã có trong kho (tự gợi ý)",
    so_luong="Số lượng muốn cộng thêm (mặc định 1)",
    nguoi_dung="Người bán chung (bỏ trống để cộng cho chính bạn)",
)
@app_commands.autocomplete(mon=stock_item_autocomplete)
async def stock_chung_command(
    interaction: discord.Interaction,
    mon: str,
    so_luong: int = 1,
    nguoi_dung: Optional[discord.Member] = None,
) -> None:
    if so_luong <= 0:
        await interaction.response.send_message("Số lượng phải lớn hơn 0.", ephemeral=True)
        return

    g_key = str(interaction.guild_id or "dm")
    stock = load_stock()
    guild_stock: dict = stock.get(g_key, {})
    item_key = resolve_stock_item_key(guild_stock, mon)
    if item_key not in guild_stock:
        await interaction.response.send_message(
            f"Chưa có món **{item_key}** trong kho. Dùng `/stock_them` để tạo món trước nhé.",
            ephemeral=True,
        )
        return

    await interaction.response.defer()
    target = nguoi_dung or interaction.user
    holders = guild_stock[item_key]
    uid = str(target.id)
    new_qty = int(holders.get(uid, 0)) + so_luong
    holders[uid] = new_qty
    save_stock(stock)
    await refresh_stock_board(g_key)

    active = {u: int(q) for u, q in holders.items() if int(q) > 0}
    item_total = sum(active.values())
    parts = [
        f"<@{u}>: `{q}`"
        for u, q in sorted(active.items(), key=lambda x: x[1], reverse=True)
    ]
    icon = get_weapon_emoji(interaction.guild, item_key)
    await interaction.followup.send(
        f"🤝 {target.mention} đã thêm **`+{so_luong}`** {icon}**{item_key}**\n"
        f"└ " + " | ".join(parts) + f" — **Tổng:** **`{item_total}`**"
    )


def main() -> None:
    token = os.getenv("DISCORD_TOKEN")
    if not token:
        raise RuntimeError("Thiếu DISCORD_TOKEN trong file .env hoặc biến môi trường.")
    bot.run(token)


if __name__ == "__main__":
    main()
