# ELINK X7 Pro v1999–v2000 最终验收记录 (2026-12-23)

最终固件：**v2000**（A/B: B=当前运行 6375196 B crc 9c41a94d；A=v1999 6374960 B，可回滚）。
烧录路径：`bobo_ab ota /bobo-m3-test/app-v2000.bin 9c41a94d` → 写入 B → trial boot → `confirmed: v2000 running=B ... seq=52`。
原始出厂镜像与双读校验仍在 `~/Developer/elink-x7-backups/factory-*`；otadata 备份 `build/backup98/before.bin`。

## 本轮改动

- v1999 (BoBo-Firmware d3afc6a)
  - 阅读闪屏根因修复：SiFli ink4 屏上不再为“快速翻页”跳过 16 级文字灰阶。之前页面先以 B/W 显示，停在页面上 ~700ms 后 `AaCatchUp` 又把同一页重绘成灰阶 → 用户看到的“字闪一下”。现在每页始终单次 ink4（预显 ~93ms + 绘制 ~69ms + 显示 ~681ms + fold 19ms），`aaPageOwed_` 恒为 false，不再有 catch-up 重绘；同时取消 ink4 上“翻页过快的慢页提示”B/W 帧。
  - 单词本选择页显示各词本状态：雅思 已学 26/3661 · 待复习 3 · 新词 20；阅读划词 已学 0/1 · 待复习 0 · 新词 1（真机截图 fb99_decks_stats.png）。
  - ScreenshotUtil 行缓冲 68→96 字节，修复 684 宽面板截图必失败 (`Row size 88 exceeds buffer capacity`)。
- v2000 (BoBo-Sifli 5d8d069) 仅加测试用串口注入 `bobo_longtap x y [ms]`（500ms 长按选词是触摸路径，bobo_tap 80ms 够不到）。不影响日常 UI。
- 盒子端 `x7_box_bridge.py`: `collect_today_json` 只读 SQLite 连接加 `timeout=0.5`，避免 kernel 状态写锁让一次 X7 同步额外等 5s。
- Obsidian 自动同步 LaunchAgent：`com.elink.x7-study-vault`（60s），调 tools/x7_study/vault.py；只更新 X7 管理字段（elink_*）。

## 真机端到端（全部经真机 + 截图/数据复核）

1. 长按英文词 quasar（测试 EPUB）→ 弹出 “加入 Anki · 阅读划词”→ 选 → “已保存，回首页同步制卡”→ 确定；
   `cat /sd/elink/ops_outbox.jsonl` = `{"type":"clip","word":"quasar"}`。
2. `elink_sync` → 盒子 study.sync 用有道词典制卡 → 返回且写入 `/sd/elink/decks/reading.tsv`
   （0	quasar	'kweizɑ:(r)	n.	n. (天)类星体...	Which came first, the quasar or the galaxy?	类星体和星系哪一个形成在前呢? ... quasars	quasar）。
   设备上 阅读划词 词本 0→1，卡片显示“新词 #0 / quasar / 音标 / n.”（fb99_reading_card.png）。
3. 点“认识” → 结果页显示释义/例句/“下次复习 · 10 分钟”（fb99_reading_result.png）；
   `/sd/elink/decks/reading.fsrs` = `0 1 1 1 0 3.1730 5.2824 29966924 29966914`（独立于雅思 fsrs）。
4. 再次同步 → 盒子 schedules.reading = `{'0':[1,1,0,3.173,5.2824,29966924,29966914]}` → vault.py 生成
   `04 Vocabulary/words/阅读划词/0001 quasar.md`，字段 elink_status=learning / reviews=1 / due=2026-12-23T16:44:00+08:00。
5. 清理：设备 reading.tsv/cfg/fsrs 删除；服务器 reading 行与 schedules.reading 删除；Obsidian 测试笔记删除；
   设备测试 EPUB 与 /sd/bobo-m3-test 的固件副本删除；雅思 fsrs 与备份 `build/backup98/ielts_3661.fsrs` 一致（1108 B，26 条）。
   正式 3661 张雅思卡、26 条学习记录不受影响。

## IELTS 词库校验（build/takeover-20261223/ielts_validation.json，clean98 与设备 2681071 B 一致）

- 3661 行 × 10 字段，idx ELDX v1/3661 与 TSV 偏移逐字节一致；序号 1..3661。
- 硬校验全过：word/pos 格式、释义非空且含中文、无 control/replacement/部首补充区字符、
  例句 pair 一致、音节词与 word 一致、行 <3071B、**所有非 ASCII 字符在设备 TTF cmap 里（missing 0）**。
- 修复：`㬵`×14（橡㬵/㬵水…）→ 按 Unicode equivalent 修正为 `胶`，同时 normalize 了 CJK Radicals Supplement（⻜/⻋/⻓ 等）与 IPA 安全转写。
- 保留但标记：42 个源词重复（如 core/pole…，内容相同，卡号/进度未动）；2 空音标、7 空例句、63 空词根、29 空记忆
  ——源数据不可靠时留空，不编造。
- gale: `23	gale	/geil/	n.	n. 大风	A gale was blowing from the east.	大风从东面吹来。 ...`（v1998 之前 “n. 大” 是 风 字形缺失导致）。

## 同步性能（v1999/v2000，ELINK_TIMING 原始串口输出）

- 连续 10 次正常同步（scan cache 命中，冷启动后已连接一次的状态）：total ms = 8332,8145,8337,8190,9219,9298,8256,8171,8279,8147；
  **中位数 8267.5 ms，最大 9298 ms，失败 0/10**；wifi 7.96–9.08 s，storage 29–70 ms，http 89–192 ms。
- 冷扫描（>15s 无 scan cache）实测：11932 ms / 12729 ms（含上传划词并制卡）/ 14183 ms（首次扫描 heard-nothing，自动重试后成功）。
  偶尔 SQLite 写锁曾造成 http 5.9s（13968ms 一次），已加 timeout=0.5 修复。
- 同步完成后日志 `radio off ... module powered down (0)`，Wi-Fi 被关闭；`ELINK_TIMING` 显示总时长后 radio 立刻 down。
- 未做硬件电流测量；未验证“续航超过 BoBo OS”。已验证：充电灯/电池组件被动绘制、无周期 timer、阅读时默认关 Wi-Fi。

## 已知限制

- 极少数冷扫描首个 scan 听到 0 AP，会自动再试一次（+~3s，仍 <15s）；已测一次 14.18s。
- 音频：阅读划词新词无离线音频 → 卡片显示“无音频”（可接受）。
- 本次未测：重启/关机/休眠唤醒的逐项自动断言（此前 v1997/v1998 已跑过）；未含硬件功耗仪表。
- 打开 USB 串口时主机 DTR 会复位板子（开发口特性，量产使用无关）；测试脚本因此全程保持同一串口会话。
