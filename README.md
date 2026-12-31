# Chọn Số Tỉnh Táo

Mỗi ngày tự chọn một bộ số Vietlott **Mega 6/45** hoặc **Power 6/55**, iPhone tự nhắn tin mua, rồi tự dò và báo kết quả. App chỉ có một trang: bộ số sắp mua, kết quả mới nhất và lịch sử vé đã mua.

> Mỗi kỳ quay là ngẫu nhiên. App không dự đoán được số sẽ ra. Hãy chơi cho vui với số tiền nhỏ.

## Cách hoạt động

- `index.html`: toàn bộ app, chạy trên trình duyệt. Vé dán tay vào app chỉ nằm trên máy người dùng.
- `data/draws.json`, `data/meta.json`: kết quả các kỳ quay và jackpot hiện tại.
- `scripts/update.py`: lấy kết quả mới. GitHub Actions (`.github/workflows/update.yml`) chạy nó nhiều lần mỗi ngày, lưu dữ liệu mới và đăng lại app lên GitHub Pages.
- `scripts/pick.py`: mỗi tối, sau khi đủ kết quả, đề xuất cho ngày hôm sau một bộ số ngẫu nhiên ít người chọn và ghi lại kết quả vào `data/picks.json`. iPhone tự gửi tin mua lúc 14:00; nút soạn tin trong app chỉ hiện khi sau giờ đó chưa thấy vé. Chỉ chọn loại có jackpot từ 30 tỷ. `data/today.txt` là nội dung tin nhắn của bộ số hôm nay, hoặc bắt đầu bằng `-` khi hôm nay không có gì để mua.
- `scripts/tickets.py`: vé đã mua do Phím tắt trên iPhone gửi lên, lưu mã hóa trong `data/tickets.enc`. App đã ghép máy (mở một lần link có `#ghep=<mã>`, gửi cùng mã đó cho máy chủ qua `client_payload.pair`) sẽ tự giải mã và hiện các vé này.

Nguồn dữ liệu: bộ dữ liệu [vietvudanh/vietlott-data](https://github.com/vietvudanh/vietlott-data), rồi các trang kết quả (đọc bằng Gemini), rồi Gemini kèm Google Search. Một kỳ mới chỉ được ghi khi nguồn tin cậy có nó hoặc hai nguồn khác nhau khớp đủ ngày và số.

## Cài đặt một lần

1. **Settings → Pages → Source: GitHub Actions.**
2. **Settings → Secrets and variables → Actions → New repository secret**: tên `GEMINI_API_KEY`, giá trị là khóa lấy ở [aistudio.google.com](https://aistudio.google.com).
3. Kết quả vé đã mua được báo qua một kênh ntfy riêng, tên suy ra từ mã ghép máy; xem tên trong app, phần “Khi cần sửa vé hoặc cài lại ntfy” ở cuối trang. Tin Jackpot và bộ số hôm nay đi qua kênh chung; muốn đổi kênh chung thì thêm secret `NTFY_TOPIC`.
4. **Actions → Cập nhật kết quả và đăng app → Run workflow.**

App nằm ở `https://<tên-tài-khoản>.github.io/chon-so-tinh-tao/`. Mở bằng Safari rồi chọn **Chia sẻ → Thêm vào MH chính** để dùng như một app.
