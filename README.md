# My MCP Suite

Kho lưu trữ công khai (Public) chỉ tập hợp mã nguồn, cấu hình và manifest của **13 máy chủ MCP đang hoạt động / đã tối ưu** (tổng cộng **19 thư mục**: gồm Rust gateways, lazy workers đi kèm, MCP Python/Node tối ưu và venv manifests).

> **Kho ETABS / SAFE riêng biệt:** https://github.com/dtbthien222-droid/csi-etabs-mcp (`csi-mcp` v2.3.0 — .NET 10, 43 tools, TCVN 2737:2023).

## Cập nhật nhanh 1-click (`sync-mcp.ps1`)

```powershell
powershell -ExecutionPolicy Bypass -File "D:\MyApps\Suites_Archive\my-mcp-suite\sync-mcp.ps1"
```

- Thêm `-NoPush` để chỉ đồng bộ cục bộ và kiểm tra trước khi push.
- Script tự động lọc thư mục build/môi trường ảo (`.venv`, `.venv.*`, `target`, `node_modules`, ...), bỏ qua binary/media nặng, xuất manifest `requirements.txt` cho `docling-mcp-local` & `notebooklm-mcp-local`, làm sạch `mcp_config.example.json` và ẩn API key trước khi đẩy lên.

## Cấu hình mẫu

- `mcp_config.example.json`: Bản sao cấu hình từ `C:\Users\Th28\.gemini\config\mcp_config.json` đã được làm sạch (mọi biến môi trường chứa `key/token/secret/pass/auth/cookie/cred` được thay bằng `"YOUR_SECRET_HERE"`).

## Danh sách 19 thư mục (13 MCP đang hoạt động / đã tối ưu)

### A. 7 MCP Rust Native / Hybrid Gateways
| # | Thư mục | Nguồn gốc trên máy | Số file | Dung lượng |
|---|---------|--------------------|--------:|-----------:|
| 1 | `adapt-mcp-rs/` | `C:\Tools\adapt-mcp-rs` | 7 | 0.06 MB |
| 2 | `bimwright-mcp-proxy/` | `C:\Tools\bimwright-mcp-proxy` *(chỉ còn `Cargo.lock`; binary đính kèm release)* | 1 | 0.00 MB |
| 3 | `blender-mcp-rs/` | `C:\Tools\blender-mcp-rs` | 5 | 0.05 MB |
| 4 | `office-fast-mcp/` | `C:\Tools\office-fast-mcp` | 8 | 0.11 MB |
| 5 | `reaper-mcp-rs/` | `C:\Tools\reaper-mcp-rs` | 6 | 0.05 MB |
| 6 | `roblox-studio-rs/` | `C:\Tools\roblox-studio-rs` | 4 | 0.05 MB |
| 7 | `windows-mcp-rs/` | `C:\Tools\windows-mcp-rs` | 6 | 0.06 MB |

### B. 5 Paired Lazy Workers (đi kèm Rust Hybrids)
| # | Thư mục | Nguồn gốc trên máy | Số file | Dung lượng |
|---|---------|--------------------|--------:|-----------:|
| 8 | `adapt-mcp/` | `C:\Tools\adapt-mcp` | 11 | 0.38 MB |
| 9 | `blender-mcp-local/` | `C:\Tools\blender-mcp-local` | 6 | 0.41 MB |
| 10 | `reaper-mcp/` | `C:\Tools\reaper-mcp` | 15 | 0.15 MB |
| 11 | `robloxstudio-mcp/` | `C:\Tools\robloxstudio-mcp` | 44 | 1.62 MB |
| 12 | `windows-mcp-local/` | `C:\Tools\windows-mcp-local` | 167 | 2.25 MB |

### C. 5 MCP Python / Node đã tối ưu
| # | Thư mục | Nguồn gốc trên máy | Số file | Dung lượng |
|---|---------|--------------------|--------:|-----------:|
| 13 | `camofox-mcp-local/` | `C:\Tools\camofox-mcp-local` | 2 | 0.02 MB |
| 14 | `docx-mcp-local/` | `C:\Tools\docx-mcp-local` | 65 | 0.61 MB |
| 15 | `MS-Procject-MCP/` | `C:\Tools\MS-Procject-MCP` | 45 | 0.48 MB |
| 16 | `pdf2takeoff/` | `C:\Tools\pdf2takeoff` | 354 | 7.32 MB |
| 17 | `ppt-mcp-local/` | `C:\Tools\ppt-mcp-local` | 268 | 6.14 MB |

### D. 2 MCP môi trường ảo đã tối ưu (xuất `requirements.txt` manifest)
| # | Thư mục | Nguồn gốc trên máy | Số gói Python |
|---|---------|--------------------|--------------:|
| 18 | `docling-mcp-local/` | `C:\Tools\docling-mcp-local` | 65 |
| 19 | `notebooklm-mcp-local/` | `C:\Tools\notebooklm-mcp-local` | 66 |

**Tổng cộng:** 19 thư mục, 1,018 file (19.76 MB).

## Binary release đã biên dịch (GitHub Releases `v1.0.0`)

- `adapt-mcp.exe` (0.64 MB)
- `agent-desktop.exe` (4.28 MB)
- `bimwright-mcp-proxy.exe` (0.32 MB)
- `blender-mcp.exe` (0.52 MB)
- `mcp-excel.exe` (151.97 MB)
- `office-fast-mcp.exe` (5.29 MB)
- `reaper-mcp.exe` (0.58 MB)
- `roblox-studio-mcp.exe` (0.44 MB)
- `windows-mcp.exe` (0.60 MB)

*(Binary `CsiMcp.exe` đã chuyển sang Release `v2.3.0` của [csi-etabs-mcp](https://github.com/dtbthien222-droid/csi-etabs-mcp/releases/tag/v2.3.0).)*

## Ghi chú

- Đã loại bỏ `RevitCortex`, các bản sao/study/legacy không sử dụng (`REVIT_MCP_study`, `rvt-mcp`, `Autocad-MCP`, `ETABS-mcp`, `etabs-mcp-david-mamani`, `eta-mcp`, `eta-mcp-scratch`, `Office-Word-MCP-Server`, `maghonemi-blender-mcp`, `mcp-blender-agent`, `rea-mcp-local`) và tách riêng `csi-mcp`.
- Đã làm sạch khóa bí mật trong `mcp_config.example.json` (file gốc trên máy không bị chỉnh sửa).
