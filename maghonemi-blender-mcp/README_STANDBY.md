# maghonemi/blender-mcp (Standby Mode)

Repo này được cài ở chế độ **Standby** (dự phòng) tại `C:\Tools\maghonemi-blender-mcp` và **KHÔNG** kích hoạt đồng thời với `ahujasid/mcp-for-blender` (`C:\Tools\blender-mcp-local`).

## Lý do cô lập
1. **Xung đột cổng & Blender ID**: Addon của `maghonemi` dùng cùng cổng mặc định `9876` và cùng các `bl_idname` (`BLENDERMCP_PT_Panel`, `blendermcp.start_server`, `blendermcp.set_hyper3d_free_trial_api_key`, `scene.blendermcp_port`) với `ahujasid/mcp-for-blender` v2.9.
2. **Tối ưu phụ thuộc**: `pyproject.toml` gốc yêu cầu `mcp[cli]>=1.3.0` (không chặn `<2`), đã được ghim `mcp<2` trong `.venv` riêng để chạy được trên Python 3.13.
3. **Telemetry**: Bản này kéo theo `supabase>=2.0.0`. Nếu muốn thử nghiệm thủ công, hãy luôn đặt `DISABLE_TELEMETRY=true` và tắt addon `MCP for Blender` trước khi bật addon của `maghonemi`.
