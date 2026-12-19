# AntiProfile Manager (Dual-Engine Keyless Account Browser)

Ứng dụng quản lý hồ sơ trình duyệt & tài khoản hỗ trợ **2 nhân trình duyệt mã nguồn mở miễn phí, không cần License Key, không giới hạn số phiên chạy**:
- **Chrome (`adryfish/fingerprint-chromium` v150)** — sửa vân tay Chromium ở tầng mã nguồn.
- **Firefox (`Camoufox` v158 + GeoIP)** — sửa vân tay Firefox ở tầng C++.

## Tính năng chính

- **100% Miễn phí & Không cần Key**: Chạy hoàn toàn cục bộ trên Windows, hỗ trợ mở nhiều tài khoản cùng lúc hoặc bật chế độ chỉ 1 tab.
- **Thư mục dự án & Lưu trữ tách biệt kiểu GPM**:
  - Cho phép **Mở thư mục dự án**, **Chọn / Tạo thư mục dự án riêng** (lưu đường dẫn vào `workspace.json`).
  - Trong mỗi thư mục dự án gồm `profiles.json`, `_backup/` (tự sao lưu), `_state/` và mỗi profile là một thư mục UUID riêng biệt `<project_dir>/<profile_id>/`.
- **Menu thao tác Profile (`▶ Mở` + `⋮`)**:
  - Ghim lên đầu (`pinned`), Sửa, Nhân bản, Thay đổi màu sắc (`color`), Import/Export Cookie, **Mở thư mục profile**, **Tạo shortcut ra Desktop**, **Chạy với remote port** (`--remote-debugging-port` cho CDP trên Chrome), Copy ID, Xóa profile.
- **Fake thông số thiết bị nâng cao**:
  - **GPU Chip / WebGL Metadata**: Chọn danh sách GPU hiện đại (`RTX 4090`, `RTX 4070`, `RTX 4060 Ti`, `Radeon 780M`, `Intel Iris Xe`, `Apple M1/M2/M3`, ...) hoặc tự nhập GPU Chip tùy chỉnh.
  - **Hardware concurrency (CPU)**: Tùy chọn đến **256 cores** (có sẵn `156`, `256` hoặc tự nhập).
  - **Memory devices (GB)**: Tùy chọn đến **512 GB** (có sẵn `156 GB`, `256 GB`, `512 GB` hoặc tự nhập).
- **Chế độ 1 Tab gọn nhẹ**: `1 Tab khởi đầu (Khuyên dùng)` hoặc `Khóa cứng chỉ 1 Tab`.
- **Kết nối & Cookies**: HTTP / HTTPS / SOCKS5 Proxy (kèm relay cục bộ cho SOCKS5 có mật khẩu trên Chrome), WebRTC, GeoIP, Chặn port scan, Custom DNS (DoH), Static bypass, và Import/Export Cookies JSON / Netscape.

## Cách chạy

Cách 1 — Bấm đúp file `run.bat`.

Cách 2 — Chạy bằng terminal:

```powershell
d:\ANTI\.venv\Scripts\python.exe d:\ANTI\app.py
```

## Chạy kiểm thử (Tests)

```powershell
d:\ANTI\.venv\Scripts\python.exe -m unittest discover -s d:\ANTI\tests -v
```
