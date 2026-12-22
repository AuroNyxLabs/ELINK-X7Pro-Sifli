# ELINK OS · 墨云芯 X7 Pro 思澈 SF32LB57 板级编译仓

[简体中文](#简体中文) | [English](#english) | [上游 BoBo-Sifli 原始说明](README-UPSTREAM.md)

> **墨云芯 X7 Pro（思澈 SF32LB57 · 4.7 英寸 684×1216 E0470A03）板级驱动、深度低功耗电源架构与 A/B 固件构建仓库**
>
> 基于 [BoBo-Sifli](https://github.com/xzgzszrh/BoBo-Sifli) (`v2.5.7`, MPL-2.0) 与 [SiFli-EPD-Platform](https://github.com/OpenSiFli/SiFli-EPD-Platform)。
> 配套共享主固件仓：[AuroNyxLabs/ELINK-X7Pro-Firmware](https://github.com/AuroNyxLabs/ELINK-X7Pro-Firmware)（由 [`app/fwsrc.lock`](app/fwsrc.lock) 精确锁定提交号）。

### 真机实拍 · Real Hardware Showcase

| 日间非对称方块首页 (Day Metro Home) | 夜间反色首页 (Night Mode) | 显示与方块布局设置 (Settings) | 先天八卦待机锁屏 (Bagua Sleep) |
| :---: | :---: | :---: | :---: |
| <img src="https://raw.githubusercontent.com/AuroNyxLabs/ELINK-X7Pro-Firmware/main/docs/images/x7pro-home-day.jpg" width="210" alt="ELINK X7 Pro Day Metro Home" /> | <img src="https://raw.githubusercontent.com/AuroNyxLabs/ELINK-X7Pro-Firmware/main/docs/images/x7pro-home-night.jpg" width="210" alt="ELINK X7 Pro Night Metro Home" /> | <img src="https://raw.githubusercontent.com/AuroNyxLabs/ELINK-X7Pro-Firmware/main/docs/images/x7pro-settings-display.jpg" width="210" alt="ELINK X7 Pro Display & Tile Layout Settings" /> | <img src="https://raw.githubusercontent.com/AuroNyxLabs/ELINK-X7Pro-Firmware/main/docs/images/x7pro-bagua-sleep.jpg" width="240" alt="ELINK X7 Pro Pure Bagua Sleep Screen" /> |

---

## 简体中文

### 一、相对上游 BoBo-Sifli 的核心改进

1. **极致续航与硬件深度休眠（`hal/sifli/power_backend.cpp`、`app/power_sifli.cpp`）**
   - **消除电池冷启动 120 秒满载空转**：将启动串口等待与 `consoleActive()` 严格绑定到真实 USB 连接状态，纯电池冷开机不再白白消耗 2 分钟 100% CPU。
   - **常驻翻页间隙硬件 DEEP 深度休眠**：开启常驻 inter-page `DEEP` 休眠，自动探测 `GPIO1` 触控唤醒并保留安全回退机制。
   - **动态降频与低频采样**：交互后 `900 ms` 自动降至 `48 MHz`（`level=1`），电池 ADC 采样周期从 `10 s` 延长至 `60 s`，空闲主循环休眠等待优化为 `10 s / 20 s`。
   - **X7 Pro 真机实测数据**：静置 6 秒窗口内硬件 DEEP 休眠驻留 **`5841 ms`（`97.35%`）**、`cpu=48 MHz`、`WIFI powered=0`、`SD_WARN_COUNT=0`。

2. **默认彻底离线与零硬编码隐私（`app/SConscript`、`app/net/elink_box_sifli.cpp`）**
   - 编译期启用 `ELINK_TRIMMED_BOBO=1` 并关闭 BoBo 云端设备接口（`BOBO_SIFLI_CLOUD_DEVICE_API=0`）。
   - 可选局域网同步客户端 **不含任何硬编码 IP 或凭据**；需要局域网同步/校时的开发者自行在 TF 卡放置 `/.epd/box_config.cfg`（如 `192.168.1.10:8790`）与 `/.epd/x7_box_token.tok`。同步完成后立即释放租约并硬断 Wi-Fi 电源。

3. **支持 macOS Apple Silicon (ARM64) 与 Linux 编译（`tools/public_build.py`）**
   - 适配官方 `SiFli-SDK v2.5.2` + `arm-none-eabi-gcc 14.2.1`，一条命令产出可刷入 Slot B 的 `app-vXXXX.bin`。

关于 **5–12 块 Windows Phone 自定义方块首页**、**设备端布局编辑器**、`/elink/home_layout.json` 规范与第三方 Lua/ELF 应用固定说明，请参阅主固件仓 [ELINK-X7Pro-Firmware](https://github.com/AuroNyxLabs/ELINK-X7Pro-Firmware)。

### 二、从源码编译（macOS ARM64 / Linux）

1. 克隆并准备依赖（具体固定版本见 [README-UPSTREAM.md](README-UPSTREAM.md)）：
   - 主固件仓：`git clone --recursive https://github.com/AuroNyxLabs/ELINK-X7Pro-Firmware.git BoBo-Firmware`
   - 思澈平台：`SiFli-EPD-Platform @ 74d2dafe859489de1b9962bb636a4079c42a0b2e`（含递归子模块与 `SiFli-SDK v2.5.2`）
   - 两个源码库：`ArduinoJson 7.4.2` 与 `PNGdec 1.1.6`
   - 带 `Pillow 12.2.0` 的 Python 虚拟环境（用于演示图标打包）

2. 执行构建：
   ```bash
   export SIFLI_PLATFORM=/path/to/SiFli-EPD-Platform
   export BOBO_FIRMWARE_REPO=/path/to/BoBo-Firmware
   export BOBO_ARDUINOJSON=/path/to/ArduinoJson-7.4.2
   export BOBO_PNGDEC=/path/to/PNGdec-1.1.6
   export BOBO_ICON_PYTHON=/path/to/icon-venv/bin/python

   source "$SIFLI_PLATFORM/SiFli-SDK/export.sh"

   cd /path/to/BoBo-Sifli
   "$SIFLI_SDK_PYTHON_ENV_PATH/bin/python" tools/public_build.py \
     --version 1995 \
     --work /tmp/elink-x7-build-v1995 \
     --jobs 8
   ```
   产物位置：`/tmp/elink-x7-build-v1995/packaging/app-v1995.bin`（约 `6.36 MiB`，占 `7.75 MiB` A/B 槽位 `78.3%`）。

### 三、真机安全与 A/B 刷机红线

- **刷机前必须先做「双读校验」的 16 MiB 全片 Flash 原厂备份**，确认两次读出 SHA-256 完全一致再动写入。
- **严禁覆盖原厂 Slot A（`0x12040000`）**、`ftab`、`bootloader`、`settings` 与 `ble_store`。
- 第三方固件仅写入 **Slot B（`0x12800000`）** 并通过 `otadata`（`0x12FF0000` / `0x12FF1000`）安全切换；首次启动时 **至少等待 14 秒勿打开串口**（避免 DTR 脉冲提前复位），让 Bootloader 完成 `markValid` 确认；若启动异常，A/B 引导会自动回滚至 Slot A 原厂系统。

### 四、特别致谢

本项目基于优秀的开源生态进行二次开发，衷心感谢以下开源团队与作者的贡献：

- **衷心感谢 [BoBo OS](https://github.com/xzgzszrh/BoBo-Sifli) 开发者（`xzgzszrh` 及各位开源贡献者）**：感谢开源 `BoBo-Sifli` 与 `BoBo-Firmware`，提供了极高质量的 A/B 引导、波形调度、低功耗框架与完整阅读生态。
- **衷心感谢思澈科技（[OpenSiFli](https://github.com/OpenSiFli)）**：感谢开源 [SiFli-SDK](https://github.com/OpenSiFli/SiFli-SDK) 与 [SiFli-EPD-Platform](https://github.com/OpenSiFli/SiFli-EPD-Platform)，赋能社区对 SF32LB57 墨水屏硬件的深度开发。
- **感谢 [CrossPoint Reader](https://github.com/crosspoint-reader/crosspoint-reader)、RT-Thread 与 [FreeInk SDK](https://github.com/Free-Ink/freeink-sdk) 社区的长期贡献。**

---

## English

### Key Improvements Over Upstream BoBo-Sifli

1. **Ultra-Endurance Power Architecture (`hal/sifli/power_backend.cpp`, `app/power_sifli.cpp`)**
   - Eliminated the 120-second 100% CPU cold-boot busy-spin on battery (`consoleActive()` gated on real USB VBUS).
   - Enabled always-on inter-page hardware **DEEP sleep** with automatic `GPIO1` touch-wake probing and safe `LIGHT` fallback.
   - `48 MHz` (`level=1`) idle CPU scaling after a `900 ms` interactive boost window, `60 s` battery ADC sampling cadence, and `10 s / 20 s` idle waits.
   - Measured on real X7 Pro hardware: **`97.35%` hardware DEEP sleep residency at idle**, `WIFI powered=0`, `SD_WARN_COUNT=0`.
2. **Offline-First & Zero Hardcoded Private Data (`app/SConscript`, `app/net/elink_box_sifli.cpp`)**
   - Enables `ELINK_TRIMMED_BOBO=1` and disables cloud device APIs (`BOBO_SIFLI_CLOUD_DEVICE_API=0`).
   - Optional manual LAN HTTP sync contains **zero hardcoded IPs or credentials** — configure your own server via `/.epd/box_config.cfg` and `/.epd/x7_box_token.tok`. Wi-Fi hard-powers off immediately when sync finishes.
3. **macOS Apple Silicon (ARM64) & Linux Build Support (`tools/public_build.py`)**
   - Builds `app-v1995.bin` cleanly with official SiFli-SDK v2.5.2 (`arm-none-eabi-gcc 14.2.1`).

See [AuroNyxLabs/ELINK-X7Pro-Firmware](https://github.com/AuroNyxLabs/ELINK-X7Pro-Firmware) for full documentation on the bounded `5–12` Metro Home, `/elink/home_layout.json` schema, in-device layout editor, and third-party Lua/ELF app pinning.

### Hardware Safety Boundary

- Always take a **double-read SHA-256 verified 16 MiB full Flash backup** before any write.
- **NEVER touch Factory Slot A (`0x12040000`)**, `ftab`, `bootloader`, `settings`, or `ble_store`.
- Flash custom builds only to **Slot B (`0x12800000`)** via A/B `otadata`, and leave serial untouched for ~14 s on first boot so `markValid` completes cleanly.

### Acknowledgements & License

This repository is a derivative open-source build based on upstream community work. Sincere thanks to:

- **[BoBo OS](https://github.com/xzgzszrh/BoBo-Sifli) (`xzgzszrh` and contributors)** for open-sourcing `BoBo-Sifli` and `BoBo-Firmware` (MPL-2.0).
- **SiFli / [OpenSiFli](https://github.com/OpenSiFli)** for open-sourcing `SiFli-SDK` and `SiFli-EPD-Platform`.
- **[CrossPoint Reader](https://github.com/crosspoint-reader/crosspoint-reader)** (MIT), **RT-Thread**, and **[FreeInk SDK](https://github.com/Free-Ink/freeink-sdk)** contributors.

**License & Distribution:**
- BoBo-Sifli & ELINK source code: **MPL-2.0** ([LICENSE](LICENSE)).
- Per upstream [NOTICE.md](NOTICE.md), proprietary vendor Wi-Fi blobs, panel waveforms, and closed binaries are **not redistributed** here; build from source using the official `SiFli-EPD-Platform` checkout.
