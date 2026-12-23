# v2000 最终收尾补充记录（2026-12-23 晚）

v2000 未改固件、未重新烧录（仍为 `v2000 running=B seq=52`，A=v1999 可回滚）。

## 1. Obsidian 同步架构：改写在小盒子（不再依赖 Mac）

- 把 `04 Vocabulary`（雅思 3661 + 阅读划词 + 新 词汇库.base）拷贝进 **盒子自己的 Gilgamesh Vault**
  `/var/lib/elink/obsidian/Gilgamesh/04 Vocabulary`；旧 12 词与旧 base 已备份并替换。
- 新增 `~/elink-dev/study98/vault_sync.py`，由 `study.Study.sync()` 在提交 X7 帧之后调用：
  - 只写 `elink_*` 管理字段；新阅读卡自动建 note。
  - **增量**：只重写 schedule/card 变化的 note（实测：无变化 0 文件/0.01s；1 条 schedule 变化 → 1 个文件 0.01s；首次全量 4.5s）。
  - 状态 `study98/vault_last.json`；异常只打 stderr，不影响 X7 同步响应。
- 现有 `elink-obsidian-headless.service`（`ob sync --continuous --path .../Gilgamesh`）负责把 Vault 同步到 Obsidian Sync：
  日志已见 `Uploading file ...04 Vocabulary/words/雅思/...` 逐条上传、`Fully synced`。
  一次性 3661 个雅思 note 上传于 18:02 完成（约 70 分钟）：state.db server_files 中 `04 Vocabulary/words/雅思/` = 3661，日志 `Fully synced`。之后只有变化 note 才增量写入/上传。
- **已移除** macOS LaunchAgent `com.elink.x7-study-vault`（bootout + plist/脚本移入 build/takeover 目录），不再有 Mac 侧写入/重复同步。
- Mac 本地 `/Users/atlas/Obsidian/Gilgamesh` 是旧本地副本（无 Obsidian Sync 配置），以后以盒子 Vault 为唯一权威。
- X7 仍是只在首页“点击同步”/`elink_sync` 时主动开 Wi-Fi；阅读期间不联网、无后台同步（未改固件）。
- 验证：删除 LaunchAgent 后 X7 同步一轮 → `ELINK_TIMING total_ms=9525`、200、`radio off (off) ... module powered down (0)`；
  bridge 无 `vault sync:` 错误，`vault_last.json` mtime 未变（snapshot 未变，正确跳过）。

## 2. 电量组件

- 日间：阅读页左下角 100 电量胶囊（`fb99_decks.png`），数字 7x12 点阵，与正文/章节名/页码互不遮挡。
- 暗夜：`screenInverted=1`（night_home3 真机截图反转）后进入阅读，日志走非 ink4 分支（`Page render: ... bw_render ...`），
  同一状态栏调用绘制电池；面板在 `displayBuffer()` 内 `invertFrame()`，故这时的 frame dump 仍是翻转前图（与日间同图）。
- 电池是**被动绘制**（只在已有页面渲染时画），没有新增 timer/轮询；空闲连续日志 `UI frame unchanged; refresh skipped`。

## 3. 闪屏 / 刷新 / 续航回归（v1999 ink4 策略）

- 正常翻页（swipe）：`Page render (ink4): prewarm=10ms ink_render=88ms display=438ms bw_fold=19ms`，`Rendered page in 556ms`；
  首屏（冷 prewarm）`prewarm=761→800ms + 95ms + 686ms + 20ms`，`Rendered page 1589ms`。
- 连续快速 4 次滑动：只有 2 次页渲染（backpressure 合并）`Rendered 501/562 ms`，**0 次 AA catch-up**。
- 取消 quick-turn 的 B/W 路径后，每页一次 ink4（1次刷新）；旧路径是 B/W + 700ms 后 AA catch-up（2次刷新）。
  刷新次数没有增加；CPU 渲染耗时 ~90ms 量级；休眠行为未改（无定时器 / AA catch-up 触发）。
- 未做硬件电流表测量。残余残影未量化（保留原 GL16_FAST/周期性 HALF 刷新策略）。
- 结论：未见异常闪屏（AA catch-up 行 0）；快速翻页场景为 1 次刷新/页。

## 4. v2000 稳定性（本轮实际在最终版上执行）

| 项目 | 结果 |
|---|---|
| 正常重启 | `reboot` → `BOBO_PWR boot reset=Software boot_mode=4` → `healthy start` → 打开书页 `page=16`（与重启前一致，`Loaded cache: 763, 16`） |
| 休眠/唤醒 | `bobo_lock 6` → 6000ms 后 `BOBO_WAKE src=test-timer`, `press->visible=682`, `screen=EpubReader`, 回到阅读页 |
| 关机/开机 | `bobo_off 8` → RTC 唤醒 → `BOBO_PWR boot reset=Wake boot_mode=2` → v2000 启动 → 仍 `page=16` |
| 阅读进度 | 上述两次都 `spine=763 offset=3111 page=16` |
| 学习进度 | `ielts_3661.fsrs` 1108 B / 26 条，与 backup98 逐字节一致（脚本正则的第一行误判为 console promise，人工核对首条 `0 2 0 2 0 4.4669 ...` 一致） |
| 同步后 Wi-Fi | `radio off (off) in 25 ms, module powered down (0)` |

## 5. 最终状态

- 固件：v2000（未重新编译/烧录）。A=v1999 B=v2000 seq=52。
- 盒子：study98 bridge（含 vault_sync）运行，`/v1/health` ok；Obsidian Headless active。
- Mac：x7-study-vault LaunchAgent 已卸载删除。
- 测试数据：已清理（reading 卡/排程/Obsidian 测试笔记/测试 EPUB/状态 JSON）；雅思 26 条不变。
- GitHub 更新见提交：BoBo-Firmware main（本轮 docs）；BoBo-Sifli main（tools/x7_study/vault_sync.py + 文档）。
