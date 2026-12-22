# G2G ARC Raiders Discord Bot

Bot Discord tra cứu giá item game **ARC Raiders** trực tiếp từ G2G (`arc-raiders-items`).

## Tính năng
- `/price <item> [currency] [limit]`: Tìm các offer có giá thấp nhất cho item.
- `/g2g <item> [sort] [currency] [limit]`: Tìm kiếm với tùy chọn sắp xếp (`lowest_price` hoặc `recommended`).
- Hỗ trợ tiền tệ: `USD`, `VND`, `EUR`, `GBP`.

## Cài đặt & Chạy

1. Tạo virtual environment và cài đặt thư viện:
```powershell
python -m venv .venv
.\.venv\Scripts\Activate.ps1
pip install -r requirements.txt
```

2. Tạo file `.env` từ `.env.example` và điền Discord Bot Token:
```powershell
Copy-Item .env.example .env
```
Mở `.env` và thay `your_discord_bot_token_here` bằng token bot của bạn (lấy từ [Discord Developer Portal](https://discord.com/developers/applications)).

3. Chạy bot:
```powershell
python bot.py
```
