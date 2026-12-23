// ELINK Box LAN Sync Client for trimmed BoBo OS on SiFli SF32LB57 (X7 Pro).
//
// Strictly OFFLINE BY DEFAULT:
//   - Never runs on boot, wake, tab switch, or any timer.
//   - Only executes when explicitly triggered by the user (Me tab / Home refresh
//     / msh `elink_sync`).
//   - Acquires a temporary NetworkStartup::WifiLease + Transfer for the sync
//     session, then releases it immediately so the radio powers back down.
//   - Uses plain HTTP/1.1 over lwIP TCP sockets to a user-configured LAN sync bridge
//     (configured via `/.epd/box_config.cfg` or `/elink/box_config.txt`, e.g. `192.168.1.10:8790`)
//     — zero TLS RAM overhead and zero hardcoded private addresses.
//   - Reads Bearer token from `/elink/box_token.txt` (fallback `/.epd/x7_box_token.txt`).
//     Never prints, logs, or stores the token in plaintext messages.
#include <Logging.h>
#include <bobo/os.h>
#include <bobo/storage.h>
#include <finsh.h>
#include <rtthread.h>

#include "lwip_sockets.h"
#include "NetworkStartup.h"
#include "CrossPointSettings.h"
#include <TrustedTime.h>
#include <sys/time.h>

#include <atomic>
#include <cstdio>
#include <cstdlib>
#include <cstring>
#include <string>

extern "C" rt_thread_t bobo_thread_create_psram(const char* name, void (*entry)(void*), void* arg,
                                                rt_uint32_t stackBytes, rt_uint8_t prio, rt_uint32_t tick);

namespace {

constexpr const char* kDefaultHost = "";
constexpr int kDefaultPort = 8790;
constexpr const char* kConfigPaths[] = {"/.epd/box_config.cfg", "/elink/box_config.txt"};
constexpr const char* kTokenPaths[] = {"/.epd/x7_box_token.tok", "/.epd/x7_box_token.txt", "/elink/box_token.txt"};
constexpr const char* kTodayTmp = "/elink/today.json.tmp";
constexpr const char* kTodayPath = "/elink/today.json";
constexpr const char* kOutboxPath = "/elink/ops_outbox.jsonl";

constexpr uint32_t kWifiWaitMs = 30000;
constexpr int kIoTimeoutMs = 6000;
constexpr size_t kMaxResponseBytes = 512 * 1024;
constexpr size_t kMaxOutboxBytes = 64 * 1024;

std::atomic<bool> g_busy{false};
struct rt_mutex g_statusLock;
bool g_statusLockReady = false;
char g_status[96] = "默认离线";
int g_lastTodos = -1;
bool g_cacheProbed = false;

void ensureLock() {
  if (!g_statusLockReady) {
    rt_mutex_init(&g_statusLock, "elks", RT_IPC_FLAG_PRIO);
    g_statusLockReady = true;
  }
}

void setStatus(const char* msg) {
  ensureLock();
  rt_mutex_take(&g_statusLock, RT_WAITING_FOREVER);
  snprintf(g_status, sizeof(g_status), "%s", msg ? msg : "");
  rt_mutex_release(&g_statusLock);
  LOG_INF("ELINK", "%s", g_status);
}

void trimLine(std::string& s) {
  while (!s.empty() && (s.back() == '\r' || s.back() == '\n' || s.back() == ' ' || s.back() == '\t')) s.pop_back();
  size_t i = 0;
  while (i < s.size() && (s[i] == ' ' || s[i] == '\t')) ++i;
  if (i) s.erase(0, i);
}

bool readSmallFile(const char* path, std::string& out, size_t maxBytes) {
  out.clear();
  bobo::storage::File f;
  if (!bobo::storage::openFileForRead("ELINK", path, f)) return false;
  char buf[512];
  while (out.size() < maxBytes) {
    const size_t want = (maxBytes - out.size() < sizeof(buf)) ? (maxBytes - out.size()) : sizeof(buf);
    const int n = f.read(buf, want);
    if (n <= 0) break;
    out.append(buf, static_cast<size_t>(n));
  }
  f.close();
  return !out.empty();
}

void loadConfig(std::string& host, int& port) {
  host = kDefaultHost;
  port = kDefaultPort;
  std::string text;
  bool loaded = false;
  for (const char* p : kConfigPaths) {
    if (readSmallFile(p, text, 512)) { loaded = true; break; }
  }
  if (!loaded) return;
  size_t pos = 0;
  while (pos < text.size()) {
    size_t nl = text.find('\n', pos);
    std::string line = text.substr(pos, nl == std::string::npos ? std::string::npos : nl - pos);
    trimLine(line);
    if (line.rfind("host=", 0) == 0 && line.size() > 5) host = line.substr(5);
    if (line.rfind("port=", 0) == 0 && line.size() > 5) {
      const int p = atoi(line.c_str() + 5);
      if (p > 0 && p < 65536) port = p;
    }
    if (nl == std::string::npos) break;
    pos = nl + 1;
  }
}

bool loadToken(std::string& token) {
  for (const char* p : kTokenPaths) {
    if (readSmallFile(p, token, 256)) {
      trimLine(token);
      if (!token.empty()) return true;
    }
  }
  token.clear();
  return false;
}

int connectTcp(const std::string& host, int port) {
  struct addrinfo hints {};
  hints.ai_family = AF_INET;
  hints.ai_socktype = SOCK_STREAM;
  char portStr[12];
  snprintf(portStr, sizeof(portStr), "%d", port);
  struct addrinfo* res = nullptr;
  if (lwip_getaddrinfo(host.c_str(), portStr, &hints, &res) != 0 || !res) return -1;
  int fd = lwip_socket(res->ai_family, res->ai_socktype, res->ai_protocol);
  if (fd < 0) {
    lwip_freeaddrinfo(res);
    return -1;
  }
  struct timeval tv {};
  tv.tv_sec = kIoTimeoutMs / 1000;
  tv.tv_usec = (kIoTimeoutMs % 1000) * 1000;
  lwip_setsockopt(fd, SOL_SOCKET, SO_RCVTIMEO, &tv, sizeof(tv));
  lwip_setsockopt(fd, SOL_SOCKET, SO_SNDTIMEO, &tv, sizeof(tv));
  const int rc = lwip_connect(fd, res->ai_addr, res->ai_addrlen);
  lwip_freeaddrinfo(res);
  if (rc != 0) {
    lwip_close(fd);
    return -1;
  }
  return fd;
}

bool sendAll(int fd, const char* data, size_t len) {
  size_t off = 0;
  while (off < len) {
    const int n = lwip_send(fd, data + off, len - off, 0);
    if (n <= 0) return false;
    off += static_cast<size_t>(n);
  }
  return true;
}

// Plain HTTP/1.1 GET/POST (Connection: close). Returns HTTP status code, or -1 on transport error.
int httpRequest(const std::string& host, int port, const char* method, const char* path,
                const std::string& token, const std::string& body, std::string& outBody) {
  outBody.clear();
  const int fd = connectTcp(host, port);
  if (fd < 0) return -1;

  char hdr[512];
  int hlen = 0;
  if (!body.empty()) {
    hlen = snprintf(hdr, sizeof(hdr),
                    "%s %s HTTP/1.1\r\nHost: %s:%d\r\nAuthorization: Bearer %s\r\n"
                    "Content-Type: application/json\r\nContent-Length: %u\r\nConnection: close\r\n\r\n",
                    method, path, host.c_str(), port, token.c_str(), static_cast<unsigned>(body.size()));
  } else {
    hlen = snprintf(hdr, sizeof(hdr),
                    "%s %s HTTP/1.1\r\nHost: %s:%d\r\nAuthorization: Bearer %s\r\nConnection: close\r\n\r\n",
                    method, path, host.c_str(), port, token.c_str());
  }
  if (hlen <= 0 || hlen >= static_cast<int>(sizeof(hdr)) || !sendAll(fd, hdr, static_cast<size_t>(hlen)) ||
      (!body.empty() && !sendAll(fd, body.data(), body.size()))) {
    lwip_close(fd);
    return -1;
  }

  std::string raw;
  char buf[1024];
  while (raw.size() < kMaxResponseBytes) {
    const int n = lwip_recv(fd, buf, sizeof(buf), 0);
    if (n <= 0) break;
    raw.append(buf, static_cast<size_t>(n));
  }
  lwip_close(fd);

  const size_t sep = raw.find("\r\n\r\n");
  if (sep == std::string::npos) return -1;
  const size_t sp1 = raw.find(' ');
  if (sp1 == std::string::npos || sp1 > sep) return -1;
  const int status = atoi(raw.c_str() + sp1 + 1);
  outBody = raw.substr(sep + 4);
  const size_t len = raw.find("Content-Length:");
  if (len >= sep || strtoul(raw.c_str()+len+15, nullptr, 10) != outBody.size()) return -1;
  return status > 0 ? status : -1;
}

bool writeFileAtomic(const char* tmpPath, const char* finalPath, const std::string& content) {
  bobo::storage::ensureDirectoryExists("/elink");
  bobo::storage::File f;
  if (!bobo::storage::openFileForWrite("ELINK", tmpPath, f)) return false;
  size_t off = 0;
  bool ok = true;
  while (off < content.size()) {
    const size_t n = f.write(content.data() + off, content.size() - off);
    if (n == 0) {
      ok = false;
      break;
    }
    off += n;
  }
  ok = f.close() && ok;
  if (!ok) {
    bobo::storage::remove(tmpPath);
    return false;
  }
  return bobo::storage::replaceFile(tmpPath, finalPath);
}

int countNonEmptyLines(const std::string& text) {
  int lines = 0;
  size_t pos = 0;
  while (pos < text.size()) {
    size_t nl = text.find('\n', pos);
    size_t end = (nl == std::string::npos) ? text.size() : nl;
    if (end > pos) ++lines;
    if (nl == std::string::npos) break;
    pos = nl + 1;
  }
  return lines;
}

int countCourses(const std::string& text) {
  int count = 0;
  size_t pos = 0;
  while ((pos = text.find("\"title\"", pos)) != std::string::npos) {
    ++count;
    pos += 7;
  }
  if (count > 0) return count;
  // Fallback for plain-text bullet lists (e.g. "· Course Name\n...")
  return countNonEmptyLines(text);
}

struct WifiAutoOffGuard {
  NetworkStartup::WifiLease& lease;
  bool active = false;
  ~WifiAutoOffGuard() {
    if (active) {
      lease.release();
      NetworkStartup::shutdown();
    }
  }
};

constexpr const char* kReading = "/elink/decks/reading.tsv";

bool snapshot(const char* path, std::string& out, size_t cap) {
  if (!bobo::storage::exists(path)) return true;
  bobo::storage::File f;
  if (!bobo::storage::openFileForRead("ELINK", path, f)) return false;
  const auto n = f.fileSize64();
  f.close();
  return n <= cap && (!n || (readSmallFile(path, out, cap) && out.size() == n && out.back() == '\n'));
}

void syncWorker(void*) {
  struct Finish {
    rt_tick_t start = rt_tick_get();
    ~Finish() {
      rt_kprintf("ELINK_TIMING total_ms=%u\n", unsigned((rt_tick_get()-start)*1000/RT_TICK_PER_SECOND));
      g_busy.store(false);
    }
  } finish;
  std::string host;
  int port = kDefaultPort;
  std::string token;

  if (!bobo::storage::ready()) {
    setStatus("TF 卡未就绪，无法同步");
    return;
  }
  loadConfig(host, port);
  if (host.empty()) {
    setStatus("未配置主机 (/.epd/box_config.cfg)");
    return;
  }
  if (!loadToken(token)) {
    setStatus("缺少 /.epd/x7_box_token.tok");
    return;
  }

  setStatus("正在连接 Wi-Fi...");
  // Explicit user-triggered sync: allow one transient Wi-Fi session even if Power Saver is ON,
  // then WifiAutoOffGuard hard-kills the radio immediately on scope exit.
  NetworkStartup::allowWhileAwake();
  NetworkStartup::WifiLease wifi(true, true);
  WifiAutoOffGuard autoOff{wifi, true};
  if (!wifi.wait(kWifiWaitMs)) {
    setStatus("Wi-Fi 未连接");
    return;
  }
  NetworkStartup::Transfer transfer;

  char msg[96];
  snprintf(msg, sizeof(msg), "正在连接 %s:%d...", host.c_str(), port);
  setStatus(msg);

  const auto connected = rt_tick_get();
  std::string outbox, ielts, reading, cards;
  if (!snapshot(kOutboxPath, outbox, kMaxOutboxBytes) ||
      !snapshot("/elink/decks/ielts_3661.fsrs", ielts, 256*1024) ||
      !snapshot("/elink/decks/reading.fsrs", reading, 256*1024) ||
      !snapshot(kReading, cards, 2*1024*1024)) {
    setStatus("同步文件损坏或过大，已保留");
    return;
  }
  unsigned hash = 2166136261u;
  for (unsigned char c : cards) hash = (hash ^ c)*16777619u;
  char prefix[96];
  snprintf(prefix, sizeof(prefix), "X7S1 %u %u %u %u\n", unsigned(cards.size()), hash,
           unsigned(outbox.size()), unsigned(ielts.size()));
  std::string body = prefix;
  body += outbox;
  body += ielts;
  body += reading;
  std::string resp;
  const auto sent = rt_tick_get();
  const int st = httpRequest(host, port, "POST", "/v1/x7/study", token, body, resp);
  rt_kprintf("ELINK_TIMING wifi_ms=%u storage_ms=%u http_ms=%u status=%d\n",
             unsigned((connected-finish.start)*1000/RT_TICK_PER_SECOND),
             unsigned((sent-connected)*1000/RT_TICK_PER_SECOND),
             unsigned((rt_tick_get()-sent)*1000/RT_TICK_PER_SECOND), st);
  const size_t split = resp.find('\n');
  const size_t end = resp.find('\n', split + 1);
  if (st != 200 || split == std::string::npos || end == std::string::npos ||
      resp.find("\"server_epoch\"") >= split || resp.back() != '\n') {
    snprintf(msg, sizeof(msg), "同步失败 HTTP %d，队列保留", st);
    setStatus(msg);
    return;
  }
  // Sync exact wall clock + RTC immediately from Box's server_epoch (zero extra network wait!).
  {
    const size_t ep = resp.find("\"server_epoch\"");
    if (ep != std::string::npos) {
      const size_t colon = resp.find(':', ep + 14);
      if (colon != std::string::npos) {
        const long long epoch = strtoll(resp.c_str() + colon + 1, nullptr, 10);
        if (epoch > 1700000000LL && epoch < 2500000000LL) {
          struct timeval tv {};
          tv.tv_sec = static_cast<time_t>(epoch);
          tv.tv_usec = 0;
          settimeofday(&tv, nullptr);
          trustedtime::seed(epoch);
          if (!SETTINGS.clockHasBeenSynced) {
            SETTINGS.clockHasBeenSynced = 1;
            SETTINGS.saveToFile();
          }
          LOG_INF("ELINK", "Clock synced from Box: epoch=%lld", epoch);
        }
      }
    }
  }

  const size_t delta = resp.size() - end - 1;
  if (delta) {
    cards.append(resp, end+1, delta);
    bobo::storage::ensureDirectoryExists("/elink/decks");
    if (cards.size() > 2*1024*1024 || !writeFileAtomic("/elink/decks/reading.tmp", kReading, cards)) {
      setStatus("划词写入失败，队列保留");
      return;
    }
  }
  const bool pending = resp.find("\"pending\":true") < split;
  resp = resp.substr(split+1, end-split-1);
  const int todos = countCourses(resp);
  if (!writeFileAtomic(kTodayTmp, kTodayPath, resp)) {
    setStatus("写入待办失败");
    return;
  }

  if (!outbox.empty() && !bobo::storage::remove(kOutboxPath)) {
    setStatus("已收件，队列清理失败");
    return;
  }
  g_lastTodos = todos;
  snprintf(msg, sizeof(msg), pending ? "已同步 · %d 待办 · 待制卡" : "已同步 · %d 待办", todos);
  setStatus(msg);
}

}  // namespace

extern "C" int elink_box_is_busy(void) { return g_busy.load() ? 1 : 0; }

extern "C" void elink_box_get_status(char* out, size_t cap) {
  if (!out || !cap) return;
  ensureLock();
  if (!g_cacheProbed && bobo::storage::ready()) {
    g_cacheProbed = true;
    if (g_lastTodos < 0 && bobo::storage::exists(kTodayPath)) {
      std::string cached;
      if (readSmallFile(kTodayPath, cached, kMaxResponseBytes)) {
        g_lastTodos = countCourses(cached);
        rt_mutex_take(&g_statusLock, RT_WAITING_FOREVER);
        if (strcmp(g_status, "默认离线") == 0 && g_lastTodos > 0) {
          snprintf(g_status, sizeof(g_status), "离线 · %d 待办", g_lastTodos);
        }
        rt_mutex_release(&g_statusLock);
      }
    }
  }
  rt_mutex_take(&g_statusLock, RT_WAITING_FOREVER);
  snprintf(out, cap, "%s", g_status);
  rt_mutex_release(&g_statusLock);
}

extern "C" int elink_box_start_sync(void) {
  if (g_busy.exchange(true)) return 0;  // already running
  setStatus("准备同步主机...");
  rt_thread_t t = bobo_thread_create_psram("elink_sync", syncWorker, nullptr, 8192, 22, 10);
  if (!t) t = rt_thread_create("elink_sync", syncWorker, nullptr, 8192, 22, 10);
  if (!t) {
    setStatus("同步线程创建失败 (RAM 不足)");
    g_busy.store(false);
    return -1;
  }
  rt_thread_startup(t);
  return 1;
}

static void elink_sync(int, char**) {
  const int rc = elink_box_start_sync();
  char st[96] = {};
  elink_box_get_status(st, sizeof(st));
  rt_kprintf("ELINK_SYNC rc=%d status=%s\n", rc, st);
}
MSH_CMD_EXPORT(elink_sync, manually sync configured LAN server over HTTP);

static void elink_status(int, char**) {
  char st[96] = {};
  elink_box_get_status(st, sizeof(st));
  rt_kprintf("ELINK_STATUS busy=%d todos=%d status=%s\n",
             elink_box_is_busy(), g_lastTodos, st);
}
MSH_CMD_EXPORT(elink_status, show ELINK Box manual sync status);
