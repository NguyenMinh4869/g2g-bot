import os
from typing import Literal, Optional

import aiohttp
import discord
from discord import app_commands
from discord.ext import commands
from dotenv import load_dotenv

from g2g_client import G2GOffer, search_arc_raiders_items

load_dotenv()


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
    await interaction.followup.send(embed=embed)


@bot.event
async def on_ready() -> None:
    print(f"Logged in as {bot.user} (ID: {bot.user.id})")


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


def main() -> None:
    token = os.getenv("DISCORD_TOKEN")
    if not token:
        raise RuntimeError("Thiếu DISCORD_TOKEN trong file .env hoặc biến môi trường.")
    bot.run(token)


if __name__ == "__main__":
    main()
