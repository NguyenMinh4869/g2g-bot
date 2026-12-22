import json
import os
from pathlib import Path
from typing import Literal, Optional

import aiohttp
import discord
from discord import app_commands
from discord.ext import commands, tasks
from dotenv import load_dotenv

from g2g_client import G2GOffer, search_arc_raiders_items

load_dotenv()

WATCHLIST_FILE = Path("watchlist.json")
DEFAULT_WATCHLIST = [
    "Bobcat IV",
    "Bobcat IV full kitted",
    "Tempest IV",
    "Tempest full attachment",
    "Vulcano IV",
    "Vulcano full",
]


ASSETS_DIR = Path("assets")
WEAPON_IMAGES = {
    "bobcat": ASSETS_DIR / "bobcat.jpg",
    "tempest": ASSETS_DIR / "tempest.jpg",
    "vulcano": ASSETS_DIR / "vulcano.jpg",
    "renegade": ASSETS_DIR / "renegade.jpg",
}


def get_weapon_emoji(guild: Optional[discord.Guild], text: str) -> str:
    if not guild:
        return ""
    lowered = text.lower()
    for name in WEAPON_IMAGES:
        if name in lowered:
            emoji = discord.utils.get(guild.emojis, name=name)
            if emoji:
                return f" {emoji}"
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
            return json.loads(WATCHLIST_FILE.read_text(encoding="utf-8"))
        except Exception:
            pass
    return {
        "channel_id": None,
        "message_id": None,
        "interval_minutes": 5,
        "currency": "USD",
        "items": list(DEFAULT_WATCHLIST),
    }


def save_watch_config(config: dict) -> None:
    WATCHLIST_FILE.write_text(
        json.dumps(config, indent=2, ensure_ascii=False),
        encoding="utf-8",
    )


class G2GBot(commands.Bot):
    def __init__(self) -> None:
        intents = discord.Intents.default()
        super().__init__(command_prefix="!", intents=intents)
        self.http_session: Optional[aiohttp.ClientSession] = None

    async def setup_hook(self) -> None:
        self.http_session = aiohttp.ClientSession()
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


async def build_watchlist_embed(config: dict, guild: Optional[discord.Guild] = None) -> discord.Embed:
    currency = config.get("currency", "USD")
    items = config.get("items", [])
    embed = discord.Embed(
        title="Bảng Giá ARC Raiders (G2G) — Tự động cập nhật",
        description=f"Cập nhật mỗi **{config.get('interval_minutes', 5)} phút** | Tiền tệ: **{currency}**",
        color=discord.Color.green(),
        timestamp=discord.utils.utcnow(),
    )

    first_image_url = None
    for query in items:
        try:
            offers = await search_arc_raiders_items(
                query=query,
                currency=currency,
                sort="lowest_price",
                page_size=1,
                session=bot.http_session,
            )
            if offers:
                top = offers[0]
                if not first_image_url and top.image_url:
                    first_image_url = top.image_url
                value = (
                    f"Rẻ nhất: **{top.display_price} {top.currency}** | "
                    f"Kho: `{top.available_qty}` (Min: `{top.min_qty}`)\n"
                    f"[{top.title[:80]}]({top.url})"
                )
            else:
                value = "Không tìm thấy offer nào."
        except Exception as exc:
            value = f"Lỗi tra cứu: `{exc}`"

        emoji_str = get_weapon_emoji(guild, query)
        embed.add_field(name=f"{query}{emoji_str}", value=value, inline=False)

    if first_image_url:
        embed.set_thumbnail(url=first_image_url)
    embed.set_footer(text="Dữ liệu tự động lấy từ G2G (arc-raiders-items)")
    return embed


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

    embed = await build_watchlist_embed(config, getattr(channel, "guild", None))
    local_img = WEAPON_IMAGES["bobcat"] if WEAPON_IMAGES["bobcat"].exists() else None
    message_id = config.get("message_id")
    if message_id:
        try:
            msg = await channel.fetch_message(message_id)
            if local_img:
                file = discord.File(local_img, filename=local_img.name)
                embed.set_thumbnail(url=f"attachment://{local_img.name}")
                await msg.edit(embed=embed, attachments=[file])
            else:
                await msg.edit(embed=embed)
            return
        except Exception:
            pass

    if local_img:
        file = discord.File(local_img, filename=local_img.name)
        embed.set_thumbnail(url=f"attachment://{local_img.name}")
        sent = await channel.send(embed=embed, file=file)
    else:
        sent = await channel.send(embed=embed)
    config["message_id"] = sent.id
    save_watch_config(config)


@auto_update_prices.before_loop
async def before_auto_update() -> None:
    await bot.wait_until_ready()


@bot.tree.command(name="price", description="Kiểm tra giá item ARC Raiders rẻ nhất trên G2G")
@app_commands.describe(
    item="Tên item cần tìm (ví dụ: Bobcat, Blueprint, Keycard...)",
    currency="Đơn vị tiền tệ (mặc định: USD)",
    limit="Số lượng kết quả hiển thị (1-10, mặc định: 5)",
)
async def price_command(
    interaction: discord.Interaction,
    item: str,
    currency: Literal["USD", "VND", "EUR", "GBP"] = "USD",
    limit: app_commands.Range[int, 1, 10] = 5,
) -> None:
    await handle_search(interaction, item, currency, "lowest_price", limit)


@bot.tree.command(name="g2g", description="Tìm kiếm item ARC Raiders trên G2G với tùy chọn sắp xếp")
@app_commands.describe(
    item="Tên item cần tìm",
    sort="Cách sắp xếp kết quả",
    currency="Đơn vị tiền tệ (mặc định: USD)",
    limit="Số lượng kết quả hiển thị (1-10, mặc định: 5)",
)
async def g2g_command(
    interaction: discord.Interaction,
    item: str,
    sort: Literal["lowest_price", "recommended"] = "lowest_price",
    currency: Literal["USD", "VND", "EUR", "GBP"] = "USD",
    limit: app_commands.Range[int, 1, 10] = 5,
) -> None:
    await handle_search(interaction, item, currency, sort, limit)


@bot.tree.command(name="watch_start", description="Bật bảng giá tự động cập nhật trong kênh này")
@app_commands.describe(
    interval_minutes="Chu kỳ cập nhật (phút, mặc định 5)",
    currency="Đơn vị tiền tệ (mặc định USD)",
)
async def watch_start(
    interaction: discord.Interaction,
    interval_minutes: app_commands.Range[int, 1, 1440] = 5,
    currency: Literal["USD", "VND", "EUR", "GBP"] = "USD",
) -> None:
    await interaction.response.defer(ephemeral=True)
    config = load_watch_config()
    config["channel_id"] = interaction.channel_id
    config["message_id"] = None
    config["interval_minutes"] = interval_minutes
    config["currency"] = currency
    save_watch_config(config)

    if auto_update_prices.is_running():
        auto_update_prices.change_interval(minutes=interval_minutes)
        auto_update_prices.restart()
    else:
        auto_update_prices.change_interval(minutes=interval_minutes)
        auto_update_prices.start()

    await interaction.followup.send(
        f"Đã bật tự động cập nhật bảng giá mỗi **{interval_minutes} phút** tại kênh này.",
        ephemeral=True,
    )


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


def main() -> None:
    token = os.getenv("DISCORD_TOKEN")
    if not token:
        raise RuntimeError("Thiếu DISCORD_TOKEN trong file .env hoặc biến môi trường.")
    bot.run(token)


if __name__ == "__main__":
    main()
