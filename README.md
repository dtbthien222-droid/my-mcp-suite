# My MCP Suite

Kho lưu trữ công khai (Public) tập hợp mã nguồn, cấu hình và manifest của **32 máy chủ MCP** (Rust, Python, C#/.NET, Node.js), mỗi MCP nằm trong một thư mục riêng biệt.

## Cập nhật nhanh 1-click (`sync-mcp.ps1`)

```powershell
powershell -ExecutionPolicy Bypass -File "D:\MyApps\Suites_Archive\my-mcp-suite\sync-mcp.ps1"
```

- Thêm `-NoPush` để chỉ đồng bộ cục bộ và kiểm tra trước khi push.
- Script tự động lọc thư mục build/môi trường ảo (`.venv`, `.venv.*`, `target`, `node_modules`, ...), bỏ qua binary/media nặng, xuất manifest `requirements.txt` cho `docling-mcp-local` & `notebooklm-mcp-local`, làm sạch `mcp_config.example.json` và ẩn API key trước khi đẩy lên.

## Cấu hình mẫu

- `mcp_config.example.json`: Bản sao cấu hình từ `C:\Users\Th28\.gemini\config\mcp_config.json` đã được làm sạch (mọi biến môi trường chứa `key/token/secret/pass/auth/cookie/cred` được thay bằng `"YOUR_SECRET_HERE"`).

## Danh sách 32 thư mục MCP

### A. 7 MCP Rust thuần
| # | Thư mục | Nguồn gốc trên máy | Số file | Dung lượng |
|---|---------|--------------------|--------:|-----------:|
| 1 | `adapt-mcp-rs/` | `C:\Tools\adapt-mcp-rs` | 7 | 0.06 MB |
| 2 | `bimwright-mcp-proxy/` | `C:\Tools\bimwright-mcp-proxy` *(chỉ còn `Cargo.lock`; binary đính kèm release)* | 1 | 0.00 MB |
| 3 | `blender-mcp-rs/` | `C:\Tools\blender-mcp-rs` | 5 | 0.05 MB |
| 4 | `office-fast-mcp/` | `C:\Tools\office-fast-mcp` | 8 | 0.11 MB |
| 5 | `reaper-mcp-rs/` | `C:\Tools\reaper-mcp-rs` | 6 | 0.05 MB |
| 6 | `roblox-studio-rs/` | `C:\Tools\roblox-studio-rs` | 4 | 0.05 MB |
| 7 | `windows-mcp-rs/` | `C:\Tools\windows-mcp-rs` | 6 | 0.06 MB |

### B. 23 MCP Python / C# / Node / BIM
| # | Thư mục | Nguồn gốc trên máy | Số file | Dung lượng |
|---|---------|--------------------|--------:|-----------:|
| 8 | `adapt-mcp/` | `C:\Tools\adapt-mcp` | 11 | 0.38 MB |
| 9 | `Autocad-MCP/` | `C:\Tools\Autocad-MCP` | 865 | 20.41 MB |
| 10 | `blender-mcp-local/` | `C:\Tools\blender-mcp-local` | 6 | 0.41 MB |
| 11 | `camofox-mcp-local/` | `C:\Tools\camofox-mcp-local` | 2 | 0.02 MB |
| 12 | `csi-mcp/` | `C:\Tools\csi-mcp` | 60 | 6.48 MB |
| 13 | `docx-mcp-local/` | `C:\Tools\docx-mcp-local` | 65 | 0.61 MB |
| 14 | `ETABS-mcp/` | `C:\Tools\ETABS-mcp` | 28 | 0.25 MB |
| 15 | `etabs-mcp-david-mamani/` | `C:\Tools\etabs-mcp-david-mamani` | 105 | 7.20 MB |
| 16 | `eta-mcp/` | `C:\Tools\eta-mcp` | 1 | 0.07 MB |
| 17 | `eta-mcp-scratch/` | `D:\MyApps\MCP_BIM_Dev\eta-mcp` | 8 | 0.15 MB |
| 18 | `maghonemi-blender-mcp/` | `C:\Tools\maghonemi-blender-mcp` | 121 | 1.43 MB |
| 19 | `mcp-blender-agent/` | `C:\Tools\mcp-blender-agent` | 2 | 0.04 MB |
| 20 | `MS-Procject-MCP/` | `C:\Tools\MS-Procject-MCP` | 45 | 0.48 MB |
| 21 | `Office-Word-MCP-Server/` | `D:\MyApps\MCP_BIM_Dev\Office-Word-MCP-Server` | 38 | 0.40 MB |
| 22 | `pdf2takeoff/` | `C:\Tools\pdf2takeoff` | 354 | 7.32 MB |
| 23 | `ppt-mcp-local/` | `C:\Tools\ppt-mcp-local` | 268 | 6.14 MB |
| 24 | `rea-mcp-local/` | `C:\Tools\rea-mcp-local` | 1,621 | 9.35 MB |
| 25 | `reaper-mcp/` | `C:\Tools\reaper-mcp` | 15 | 0.15 MB |
| 26 | `REVIT_MCP_study/` | `D:\MyApps\MCP_BIM_Dev\REVIT_MCP_study` | 712 | 31.03 MB |
| 27 | `RevitCortex/` | `D:\MyApps\MCP_BIM_Dev\RevitCortex` | 830 | 8.14 MB |
| 28 | `robloxstudio-mcp/` | `C:\Tools\robloxstudio-mcp` | 44 | 1.62 MB |
| 29 | `rvt-mcp/` | `D:\MyApps\MCP_BIM_Dev\rvt-mcp` | 1,089 | 16.62 MB |
| 30 | `windows-mcp-local/` | `C:\Tools\windows-mcp-local` | 167 | 2.25 MB |

### C. 2 MCP môi trường ảo (xuất `requirements.txt` manifest)
| # | Thư mục | Nguồn gốc trên máy | Số gói Python |
|---|---------|--------------------|--------------:|
| 31 | `docling-mcp-local/` | `C:\Tools\docling-mcp-local` | 65 |
| 32 | `notebooklm-mcp-local/` | `C:\Tools\notebooklm-mcp-local` | 66 |

**Tổng cộng:** 32 thư mục MCP, 6,498 file (121.33 MB).

## Binary release đã biên dịch (GitHub Releases `v1.0.0`)

- `adapt-mcp.exe` (0.64 MB)
- `agent-desktop.exe` (4.28 MB)
- `bimwright-mcp-proxy.exe` (0.32 MB)
- `blender-mcp.exe` (0.52 MB)
- `CsiMcp.exe` (0.15 MB)
- `EtaMcp.exe` (0.10 MB)
- `mcp-excel.exe` (151.97 MB)
- `office-fast-mcp.exe` (5.29 MB)
- `reaper-mcp.exe` (0.58 MB)
- `roblox-studio-mcp.exe` (0.44 MB)
- `windows-mcp.exe` (0.60 MB)

## Ghi chú lọc dữ liệu

- Đã tự động bỏ qua `windows-mcp-local/.venv.py313.bak` (~111.17 MB) và `rea-mcp-local/.cache/rea-v1/js-worker/4c9a991e5104b5984441a4c61fe7cbc90886be07aec9e3c8bdf15ae7b4054269.json` (~29.08 MB).
- Đã làm sạch khóa bí mật trong `mcp_config.example.json` (file gốc trên máy không bị chỉnh sửa).
