# 🚀 Facebook Automation Dashboard — XK System

Hệ thống tự động đăng bài và tạo Campaign Facebook Ads cho Shopee Affiliate.

---

## 📦 Cài đặt (lần đầu)

### Yêu cầu: Python 3.8+

```bash
# 1. Vào thư mục project
cd fb-automation

# 2. Tạo virtual environment (khuyến nghị)
python -m venv venv

# Windows
venv\Scripts\activate

# Mac/Linux
source venv/bin/activate

# 3. Cài thư viện
pip install -r requirements.txt
```

---

## ▶️ Chạy Dashboard

```bash
python app.py
```

Sau đó mở trình duyệt: **http://localhost:5000**

### Lưu token vào database

- Local mặc định dùng SQLite tại `data/fb_automation.db`
- Không commit file database/token lên GitHub (`data/` đã nằm trong `.gitignore`)
- Khi deploy public, nên đặt biến môi trường `APP_PASSWORD` để khóa dashboard
- Nếu dùng Render Free, SQLite có thể mất dữ liệu khi service redeploy/restart; muốn lưu bền nên dùng database hosted như Supabase/Postgres

---

## 🔑 Cách lấy System User Token

1. Vào **Business Manager** → Settings → System Users
2. Chọn System User đã tạo → **Generate New Token**
3. Chọn permissions:
   - `pages_manage_posts` — Đăng bài lên Page
   - `pages_read_engagement` — Đọc thông tin Page
   - `ads_management` — Tạo/quản lý Campaign
   - `business_management` — Quản lý Business
4. Dán token vào ô **System User Token** trên dashboard

---

## ✨ Tính năng

| Tính năng | Mô tả |
|-----------|-------|
| ✍️ Đăng bài text | Đăng text + link Shopee, có thể lên lịch |
| 🖼️ Đăng ảnh | Upload ảnh sản phẩm + caption |
| 🎬 Đăng Reels | Upload 1 hoặc nhiều video MP4/MOV/AVI, tự động thêm link Shopee vào caption |
| 📣 Tạo Campaign | Traffic / Engagement / Video Views |
| 🎯 Ad Set | Targeting Advantage+ hoặc Manual (tuổi, giới tính) |
| 📋 Lịch sử | Log tất cả hoạt động trong phiên |

---

## ⚠️ Lưu ý quan trọng

- **Token bảo mật**: Không chia sẻ token với ai
- **Reels video**: Facebook cần thêm vài phút xử lý sau khi upload
- **Đăng nhiều Reels**: Nhập mỗi link Shopee trên một dòng theo đúng thứ tự video đã chọn; nếu muốn dùng chung một link cho tất cả video thì chỉ nhập 1 dòng
- **Campaign**: Sau khi tạo Campaign + AdSet, cần vào Ads Manager để thêm Creative (hình ảnh/video quảng cáo)
- **Rate limit**: Không đăng quá nhiều bài trong thời gian ngắn để tránh bị Facebook giới hạn

---

## 🏗️ Cấu trúc project

```
fb-automation/
├── app.py              # Backend Flask server
├── requirements.txt    # Thư viện Python
├── README.md           # Hướng dẫn này
├── templates/
│   └── index.html      # Frontend dashboard
├── static/             # CSS/JS tĩnh (nếu cần)
└── uploads/            # Thư mục tạm cho video/ảnh
```
