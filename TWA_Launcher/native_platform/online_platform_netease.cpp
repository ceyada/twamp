/*
 * Total War: Arena — 100% NetEase-Free Platform & Built-in Voice Chat Plugin
 * (`online_platform_netease.Release.dll`, 32-bit x86 MSVC)
 *
 * Completely removes ALL NetEase SDK dependencies (`npl-base.dll`, `npl-sdk.dll`,
 * `npl-common.dll`, `npl-net.dll`) and restores full native in-game Voice Chat
 * (`I_ONLINE_VOICE_SYSTEM` via Windows `winmm.lib` + G.711 u-law + UDP Voice Relay)!
 *
 * Features:
 *   - 100% ABI-compatible 20-slot `IOnlinePlatform` + 16-slot `IOnlineVoiceSystem` + 5-slot `IOnlineOverlay`
 *   - Disables NetEase Chinese chat censorship (`is_filter_word_supported() == false`)
 *   - Real 16 kHz mono G.711 u-law microphone capture (`waveIn`) + multi-speaker audio mixer (`waveOut`)
 *   - Push-to-Talk, Voice Activation, Mic Gain, Playback Volume, Mute Playback, Per-Player Mute, Mic Test Loopback
 *   - Real-time member join/leave & active speaker icon updates pumped safely on `game.dll` main thread (`update()`)
 *   - Static CRT (`/MT`) — zero extra redistributables required!
 */

#define WIN32_LEAN_AND_MEAN
#define NOMINMAX
#include <winsock2.h>
#include <ws2tcpip.h>
#include <windows.h>
#include <mmsystem.h>

#include <atomic>
#include <cmath>
#include <cstdint>
#include <cstdio>
#include <cstdlib>
#include <cstring>
#include <deque>
#include <map>
#include <mutex>
#include <set>
#include <string>
#include <thread>
#include <vector>

#pragma comment(lib, "ws2_32.lib")
#pragma comment(lib, "winmm.lib")

// ---------------------------------------------------------------------------
// Exact 16-byte Speaker / Member Entry Layout (verified @ 0x10001695 & 0x10c05cbc)
// ---------------------------------------------------------------------------
#pragma pack(push, 1)
struct VoiceSpeakerEntry {
    uint64_t user_id;
    uint32_t volume;
    uint32_t reserved;
};
static_assert(sizeof(VoiceSpeakerEntry) == 16, "VoiceSpeakerEntry must be 16 bytes");

struct VoicePacketHeader {
    char magic[4];     // "TWAV"
    uint8_t op;
    uint32_t room_id;
    uint64_t user_id;
};
static_assert(sizeof(VoicePacketHeader) == 17, "VoicePacketHeader must be 17 bytes");
#pragma pack(pop)

enum VoiceOp : uint8_t {
    OP_JOIN = 0x01,
    OP_LEAVE = 0x02,
    OP_AUDIO = 0x03,
    OP_PING = 0x04,
    OP_GET_MEMBERS = 0x05,
    OP_GET_SPEAKERS = 0x06,
    OP_JOIN_ACK = 0x81,
    OP_MEMBER_LEFT = 0x82,
    OP_MEMBERS = 0x83,
    OP_SPEAKERS = 0x84,
};

// ---------------------------------------------------------------------------
// Exact `game.dll` Voice Listener Interface (`0x11445890`, __thiscall)
// ---------------------------------------------------------------------------
class IOnlineVoiceListener {
public:
    virtual ~IOnlineVoiceListener() = default;                                                                         // +0x00
    virtual void on_session_create(int err, int session_id, int code, int extra) = 0;                                  // +0x04 (ret 0x10)
    virtual void on_session_destroy(int err, int session_id) = 0;                                                      // +0x08 (ret 0x08)
    virtual void on_session_join(int err, int session_id, int a2, int a3, uint64_t user_id) = 0;                       // +0x0c (ret 0x18)
    virtual void on_session_leave(int err, int session_id, uint64_t user_id) = 0;                                      // +0x10 (ret 0x10)
    virtual void on_capture_start(int err, int session_id) = 0;                                                        // +0x14 (ret 0x08)
    virtual void on_capture_stop(int err, int session_id) = 0;                                                         // +0x18 (ret 0x08)
    virtual void on_ignore_voice(int err, int session_id, uint64_t user_id, bool ignored) = 0;                         // +0x1c (ret 0x14)
    virtual void on_mute_playback(int err, int session_id) = 0;                                                        // +0x20 (ret 0x08)
    virtual void on_get_speaker_list(int err, int session_id, uint32_t count, const VoiceSpeakerEntry* entries) = 0;   // +0x24 (ret 0x10)
    virtual void on_get_member_list(int err, int session_id, uint32_t count, const VoiceSpeakerEntry* entries) = 0;    // +0x28 (ret 0x10)
};

// ---------------------------------------------------------------------------
// Exact `I_ONLINE_VOICE_SYSTEM` Interface (16 slots, verified @ 0x10003208)
// ---------------------------------------------------------------------------
class IOnlineVoiceSystem {
public:
    virtual void register_listener(IOnlineVoiceListener* listener) = 0;                      // [ 0] +0x00
    virtual void unregister_listener(IOnlineVoiceListener* listener) = 0;                    // [ 1] +0x04
    virtual long create_session(const char* name, const char* password) = 0;                 // [ 2] +0x08
    virtual bool destroy_session(int session_id) = 0;                                        // [ 3] +0x0c
    virtual bool login_session(int session_id) = 0;                                          // [ 4] +0x10
    virtual bool logout_session(int session_id) = 0;                                         // [ 5] +0x14
    virtual bool start_capture(int session_id) = 0;                                          // [ 6] +0x18
    virtual bool stop_capture(int session_id) = 0;                                           // [ 7] +0x1c
    virtual bool set_record_vol(int vol) = 0;                                                // [ 8] +0x20
    virtual bool set_playback_vol(int session_id, unsigned int vol) = 0;                     // [ 9] +0x24
    virtual bool ignore_voice(int session_id, uint64_t user_id, bool ignore) = 0;            // [10] +0x28
    virtual bool mute_playback(int session_id, bool mute) = 0;                               // [11] +0x2c
    virtual bool get_speaking_list(int session_id) = 0;                                      // [12] +0x30
    virtual bool get_member_list(int session_id) = 0;                                        // [13] +0x34
    virtual bool test_mic(int session_id, bool enable) = 0;                                  // [14] +0x38
    virtual void reserved_slot() = 0;                                                        // [15] +0x3c
};

// ---------------------------------------------------------------------------
// Exact `I_ONLINE_OVERLAY` Interface (5 slots, verified @ 0x10003184)
// ---------------------------------------------------------------------------
class IOnlineOverlay {
public:
    virtual void register_listener(void* listener) = 0;    // [0] +0x00
    virtual void unregister_listener(void* listener) = 0;  // [1] +0x04
    virtual void show_overlay(int mode) = 0;               // [2] +0x08
    virtual void hide_overlay() = 0;                       // [3] +0x0c
    virtual ~IOnlineOverlay() = default;                   // [4] +0x10
};

// ---------------------------------------------------------------------------
// Exact `I_ONLINE_PLATFORM` Interface (20 slots, verified @ 0x1000319c)
// ---------------------------------------------------------------------------
class IOnlinePlatform {
public:
    virtual int get_platform_type() const = 0;                                            // [ 0] +0x00
    virtual bool init() = 0;                                                              // [ 1] +0x04
    virtual void deinit() = 0;                                                            // [ 2] +0x08
    virtual void update() = 0;                                                            // [ 3] +0x0c
    virtual bool authenticate() = 0;                                                      // [ 4] +0x10
    virtual bool is_get_immediate_token_supported() = 0;                                  // [ 5] +0x14
    virtual bool is_filter_word_supported() = 0;                                          // [ 6] +0x18
    virtual void get_platform_user_id(char* out_buf, int buf_len) = 0;                    // [ 7] +0x1c
    virtual bool is_another_platform_game_instance_running() const = 0;                   // [ 8] +0x20
    virtual bool highlight_other_platform_game_instance() const = 0;                      // [ 9] +0x24
    virtual bool open_game_page() const = 0;                                              // [10] +0x28
    virtual bool update_game_install() const = 0;                                         // [11] +0x2c
    virtual void* get_login_session_wgc() = 0;                                            // [12] +0x30
    virtual void get_app_id(char* out_buf, int buf_len) const = 0;                        // [13] +0x34
    virtual void get_beta_branch(char* out_buf, int buf_len) const = 0;                   // [14] +0x38
    virtual void get_token(void (__cdecl* cb)(const char*, void*), void* userdata) = 0;   // [15] +0x3c
    virtual const char* get_immediate_token() = 0;                                        // [16] +0x40
    virtual IOnlineVoiceSystem* get_voice_system() = 0;                                   // [17] +0x44
    virtual IOnlineOverlay* get_overlay_interface() = 0;                                  // [18] +0x48
    virtual bool filter_word(const char* in_str, char* out_str, unsigned int len) = 0;    // [19] +0x4c
};

// ---------------------------------------------------------------------------
// ITU-T G.711 u-law Codec (16 kHz mono -> 16 KB/s, zero dependencies!)
// ---------------------------------------------------------------------------
static uint8_t pcm16_to_ulaw(int16_t sample) {
    const int BIAS = 0x84;
    const int CLIP = 32635;
    int sign = (sample >> 8) & 0x80;
    int mag = sign ? -sample : sample;
    if (mag > CLIP) mag = CLIP;
    mag += BIAS;
    int exp = 7;
    for (int mask = 0x4000; (mag & mask) == 0 && exp > 0; mask >>= 1) {
        --exp;
    }
    int mantissa = (mag >> (exp + 3)) & 0x0F;
    return static_cast<uint8_t>(~(sign | (exp << 4) | mantissa));
}

static int16_t ulaw_to_pcm16(uint8_t uval) {
    uval = static_cast<uint8_t>(~uval);
    int t = ((uval & 0x0F) << 3) + 0x84;
    t <<= (uval & 0x70) >> 4;
    int val = (uval & 0x80) ? (0x84 - t) : (t - 0x84);
    if (val > 32767) val = 32767;
    if (val < -32768) val = -32768;
    return static_cast<int16_t>(val);
}

static int32_t fnv1a_room_id(const char* name, const char* password) {
    uint32_t h = 2166136261u;
    auto mix = [&](const char* s) {
        if (!s) return;
        for (const unsigned char* p = reinterpret_cast<const unsigned char*>(s); *p; ++p) {
            h ^= *p;
            h *= 16777619u;
        }
    };
    mix(name);
    h ^= ':';
    h *= 16777619u;
    mix(password);
    int32_t id = static_cast<int32_t>(h & 0x7FFFFFFFu);
    return id == 0 ? 1 : id;
}

// ---------------------------------------------------------------------------
// Config / Identity Discovery (`stack_config.json`, env, `+auth`, `User.script.txt`)
// ---------------------------------------------------------------------------
struct PlatformRuntimeConfig {
    std::string server_host = "127.0.0.1";
    uint16_t voice_udp_port = 55565;
    std::string session_token = "twa_10001_local";
    uint64_t user_id = 10001;
};

static uint64_t extract_uid_from_token(const std::string& tok) {
    // Handles "twa_<uid>_<hex>", "<uid>:<tok>", or pure numeric "<uid>"
    if (tok.rfind("twa_", 0) == 0) {
        size_t p2 = tok.find('_', 4);
        std::string sub = (p2 != std::string::npos) ? tok.substr(4, p2 - 4) : tok.substr(4);
        uint64_t v = _strtoui64(sub.c_str(), nullptr, 10);
        if (v > 0) return v;
    }
    size_t colon = tok.find(':');
    if (colon != std::string::npos) {
        uint64_t v = _strtoui64(tok.substr(0, colon).c_str(), nullptr, 10);
        if (v > 0) return v;
    }
    if (!tok.empty() && tok[0] >= '0' && tok[0] <= '9') {
        uint64_t v = _strtoui64(tok.c_str(), nullptr, 10);
        if (v > 0) return v;
    }
    return 0;
}

static std::string extract_json_string(const std::string& json, const char* key) {
    std::string pat = std::string("\"") + key + "\"";
    size_t pos = json.find(pat);
    if (pos == std::string::npos) return "";
    pos = json.find(':', pos + pat.size());
    if (pos == std::string::npos) return "";
    size_t q1 = json.find('"', pos + 1);
    if (q1 == std::string::npos) return "";
    size_t q2 = json.find('"', q1 + 1);
    if (q2 == std::string::npos) return "";
    return json.substr(q1 + 1, q2 - q1 - 1);
}

static int extract_json_int(const std::string& json, const char* key, int fallback) {
    std::string pat = std::string("\"") + key + "\"";
    size_t pos = json.find(pat);
    if (pos == std::string::npos) return fallback;
    pos = json.find(':', pos + pat.size());
    if (pos == std::string::npos) return fallback;
    const char* p = json.c_str() + pos + 1;
    while (*p == ' ' || *p == '\t' || *p == '\r' || *p == '\n') ++p;
    if (*p >= '0' && *p <= '9') {
        int v = atoi(p);
        if (v > 0) return v;
    }
    return fallback;
}

static PlatformRuntimeConfig load_runtime_config() {
    PlatformRuntimeConfig cfg;

    // 1. Read stack_config.json next to Arena.exe
    char exe_path[MAX_PATH] = {};
    GetModuleFileNameA(nullptr, exe_path, MAX_PATH);
    std::string dir(exe_path);
    size_t sl = dir.find_last_of("\\/");
    if (sl != std::string::npos) dir = dir.substr(0, sl);

    auto try_read_stack = [&](const std::string& path) {
        FILE* f = nullptr;
        if (fopen_s(&f, path.c_str(), "rb") == 0 && f) {
            fseek(f, 0, SEEK_END);
            long sz = ftell(f);
            fseek(f, 0, SEEK_SET);
            if (sz > 0 && sz < 65536) {
                std::string buf(static_cast<size_t>(sz), '\0');
                fread(&buf[0], 1, static_cast<size_t>(sz), f);
                std::string dom = extract_json_string(buf, "config_domain");
                if (!dom.empty()) {
                    size_t c = dom.find(':');
                    cfg.server_host = (c != std::string::npos) ? dom.substr(0, c) : dom;
                }
                int vp = extract_json_int(buf, "voice_udp_port", 0);
                if (vp > 0 && vp <= 65535) cfg.voice_udp_port = static_cast<uint16_t>(vp);
            }
            fclose(f);
        }
    };
    try_read_stack(dir + "\\stack_config.json");
    try_read_stack("stack_config.json");

    // 2. Override server host from TWA_SERVER_URL if set
    char env_buf[512] = {};
    if (GetEnvironmentVariableA("TWA_SERVER_URL", env_buf, sizeof(env_buf)) > 0) {
        std::string url(env_buf);
        size_t sch = url.find("://");
        if (sch != std::string::npos) url = url.substr(sch + 3);
        size_t slash = url.find('/');
        if (slash != std::string::npos) url = url.substr(0, slash);
        size_t colon = url.find(':');
        std::string h = (colon != std::string::npos) ? url.substr(0, colon) : url;
        if (!h.empty()) cfg.server_host = h;
    }

    // 3. Session token from TWA_SESSION_TOKEN or `+auth <tok>` command line
    if (GetEnvironmentVariableA("TWA_SESSION_TOKEN", env_buf, sizeof(env_buf)) > 0) {
        cfg.session_token = env_buf;
    } else {
        const char* cmd = GetCommandLineA();
        if (cmd) {
            std::string cl(cmd);
            size_t ap = cl.find("+auth");
            if (ap != std::string::npos) {
                size_t s = cl.find_first_not_of(" \t\"", ap + 5);
                if (s != std::string::npos) {
                    size_t e = cl.find_first_of(" \t\"", s);
                    cfg.session_token = (e != std::string::npos) ? cl.substr(s, e - s) : cl.substr(s);
                }
            }
        }
    }

    uint64_t parsed_uid = extract_uid_from_token(cfg.session_token);
    if (parsed_uid > 0) cfg.user_id = parsed_uid;

    return cfg;
}

// ---------------------------------------------------------------------------
// Clean No-Op Overlay (`ONLINE_OVERLAY_DEFAULT` replacement)
// ---------------------------------------------------------------------------
class OpenOverlay final : public IOnlineOverlay {
public:
    void register_listener(void*) override {}
    void unregister_listener(void*) override {}
    void show_overlay(int) override {}
    void hide_overlay() override {}
};

// ---------------------------------------------------------------------------
// Native Windows Voice Chat Engine (`IOnlineVoiceSystem` implementation)
// ---------------------------------------------------------------------------
class OpenVoiceSystem final : public IOnlineVoiceSystem {
    static constexpr int SAMPLE_RATE = 16000;
    static constexpr int FRAME_SAMPLES = 320; // 20 ms @ 16 kHz
    static constexpr int NUM_CAPTURE_BUFS = 4;
    static constexpr int NUM_PLAY_BUFS = 4;

    struct QueuedEvent {
        enum Kind {
            EV_CREATE,
            EV_DESTROY,
            EV_JOIN,
            EV_LEAVE,
            EV_CAP_START,
            EV_CAP_STOP,
            EV_IGNORE,
            EV_MUTE_PLAY,
            EV_SPEAKERS,
            EV_MEMBERS,
        } kind;
        int err = 0;
        int session_id = 0;
        uint64_t user_id = 0;
        bool flag = false;
        std::vector<VoiceSpeakerEntry> list;
    };

    PlatformRuntimeConfig cfg_;
    std::mutex listener_mtx_;
    IOnlineVoiceListener* listener_ = nullptr;

    std::mutex event_mtx_;
    std::deque<QueuedEvent> events_;

    std::mutex state_mtx_;
    std::atomic<int> active_session_id_{0};
    std::atomic<bool> logged_in_{false};
    std::atomic<bool> capturing_{false};
    std::atomic<bool> mic_test_{false};
    std::atomic<bool> playback_muted_{false};
    std::atomic<int> record_vol_{85};         // 0..100
    std::atomic<unsigned int> play_vol_{85};  // 0..100
    std::atomic<uint32_t> tx_seq_{0};
    std::atomic<uint64_t> last_local_speak_ms_{0};
    std::atomic<uint32_t> last_local_vol_{0};
    std::set<uint64_t> ignored_users_;
    std::set<uint64_t> known_members_;
    std::map<uint64_t, uint32_t> active_speakers_;

    // Multi-speaker playback jitter queues (per remote user_id -> queued 320-sample PCM frames)
    std::mutex mix_mtx_;
    std::map<uint64_t, std::deque<std::vector<int16_t>>> speaker_queues_;

    // Networking & Threads
    SOCKET sock_ = INVALID_SOCKET;
    sockaddr_in srv_addr_ = {};
    bool srv_addr_valid_ = false;
    std::atomic<bool> net_running_{false};
    std::thread net_thread_;

    // Audio Capture (waveIn via CALLBACK_EVENT — 100% deadlock-free!) & Playback (waveOut)
    std::mutex wave_in_mtx_;
    std::atomic<bool> cap_running_{false};
    std::thread cap_thread_;
    HANDLE h_cap_evt_ = nullptr;
    HWAVEIN h_wave_in_ = nullptr;
    WAVEHDR in_hdrs_[NUM_CAPTURE_BUFS] = {};
    int16_t in_bufs_[NUM_CAPTURE_BUFS][FRAME_SAMPLES] = {};

    HWAVEOUT h_wave_out_ = nullptr;
    WAVEHDR out_hdrs_[NUM_PLAY_BUFS] = {};
    int16_t out_bufs_[NUM_PLAY_BUFS][FRAME_SAMPLES] = {};
    std::atomic<bool> play_running_{false};
    std::thread play_thread_;

    void enqueue(QueuedEvent&& ev) {
        std::lock_guard<std::mutex> lk(event_mtx_);
        if (events_.size() < 256) {
            events_.push_back(std::move(ev));
        }
    }

    bool resolve_server_addr() {
        addrinfo hints = {};
        hints.ai_family = AF_INET;
        hints.ai_socktype = SOCK_DGRAM;
        char port_str[16];
        _snprintf_s(port_str, sizeof(port_str), _TRUNCATE, "%u", static_cast<unsigned>(cfg_.voice_udp_port));
        addrinfo* res = nullptr;
        if (getaddrinfo(cfg_.server_host.c_str(), port_str, &hints, &res) == 0 && res) {
            memcpy(&srv_addr_, res->ai_addr, sizeof(sockaddr_in));
            freeaddrinfo(res);
            srv_addr_valid_ = true;
            return true;
        }
        return false;
    }

    void send_ctrl(uint8_t op, int session_id) {
        if (sock_ == INVALID_SOCKET || !srv_addr_valid_ || session_id <= 0) return;
        VoicePacketHeader hdr;
        memcpy(hdr.magic, "TWAV", 4);
        hdr.op = op;
        hdr.room_id = static_cast<uint32_t>(session_id);
        hdr.user_id = cfg_.user_id;
        sendto(sock_, reinterpret_cast<const char*>(&hdr), sizeof(hdr), 0,
               reinterpret_cast<const sockaddr*>(&srv_addr_), sizeof(srv_addr_));
    }

    void send_audio_frame(int session_id, uint16_t rms_vol, const uint8_t* ulaw, size_t len) {
        if (sock_ == INVALID_SOCKET || !srv_addr_valid_ || session_id <= 0) return;
        uint8_t pkt[sizeof(VoicePacketHeader) + 6 + FRAME_SAMPLES];
        if (len > FRAME_SAMPLES) len = FRAME_SAMPLES;
        VoicePacketHeader* hdr = reinterpret_cast<VoicePacketHeader*>(pkt);
        memcpy(hdr->magic, "TWAV", 4);
        hdr->op = OP_AUDIO;
        hdr->room_id = static_cast<uint32_t>(session_id);
        hdr->user_id = cfg_.user_id;
        uint32_t seq = ++tx_seq_;
        memcpy(pkt + sizeof(VoicePacketHeader), &seq, 4);
        memcpy(pkt + sizeof(VoicePacketHeader) + 4, &rms_vol, 2);
        memcpy(pkt + sizeof(VoicePacketHeader) + 6, ulaw, len);
        sendto(sock_, reinterpret_cast<const char*>(pkt),
               static_cast<int>(sizeof(VoicePacketHeader) + 6 + len), 0,
               reinterpret_cast<const sockaddr*>(&srv_addr_), sizeof(srv_addr_));
    }

    // ------------------------------------------------------------------
    // Audio Capture (waveIn CALLBACK_EVENT thread — zero WinMM deadlocks!)
    // ------------------------------------------------------------------
    void process_capture_frame(const int16_t* pcm, size_t count) {
        const bool do_cap = capturing_.load(std::memory_order_relaxed);
        const bool do_test = mic_test_.load(std::memory_order_relaxed);
        const int sid = active_session_id_.load(std::memory_order_relaxed);
        const int rvol = record_vol_.load(std::memory_order_relaxed);
        if ((!do_cap && !do_test) || count == 0) return;
        if (count > FRAME_SAMPLES) count = FRAME_SAMPLES;

        float gain = static_cast<float>(rvol) / 50.0f; // 50 = 1.0x, 100 = 2.0x
        uint8_t ulaw[FRAME_SAMPLES];
        std::vector<int16_t> scaled;
        if (do_test) scaled.resize(count);

        double sum_sq = 0.0;
        for (size_t i = 0; i < count; ++i) {
            int s = static_cast<int>(pcm[i] * gain);
            if (s > 32767) s = 32767;
            if (s < -32768) s = -32768;
            int16_t s16 = static_cast<int16_t>(s);
            sum_sq += static_cast<double>(s16) * static_cast<double>(s16);
            ulaw[i] = pcm16_to_ulaw(s16);
            if (do_test) scaled[i] = s16;
        }
        double rms = std::sqrt(sum_sq / static_cast<double>(count));
        uint16_t vol_level = (rms > 240.0) ? static_cast<uint16_t>(std::min(100.0, (rms / 8000.0) * 100.0)) : 0;

        if (do_test) {
            std::lock_guard<std::mutex> mlk(mix_mtx_);
            auto& q = speaker_queues_[0];
            if (q.size() < 8) q.push_back(std::move(scaled));
        }
        if (do_cap && sid > 0 && vol_level > 0) {
            last_local_speak_ms_.store(GetTickCount64(), std::memory_order_relaxed);
            last_local_vol_.store(vol_level, std::memory_order_relaxed);
            send_audio_frame(sid, vol_level, ulaw, count);
        }
    }

    void capture_loop() {
        WAVEFORMATEX wf = {};
        wf.wFormatTag = WAVE_FORMAT_PCM;
        wf.nChannels = 1;
        wf.nSamplesPerSec = SAMPLE_RATE;
        wf.wBitsPerSample = 16;
        wf.nBlockAlign = 2;
        wf.nAvgBytesPerSec = SAMPLE_RATE * 2;

        if (waveInOpen(&h_wave_in_, WAVE_MAPPER, &wf,
                       reinterpret_cast<DWORD_PTR>(h_cap_evt_), 0, CALLBACK_EVENT) != MMSYSERR_NOERROR) {
            h_wave_in_ = nullptr;
            return;
        }
        for (int i = 0; i < NUM_CAPTURE_BUFS; ++i) {
            memset(&in_hdrs_[i], 0, sizeof(WAVEHDR));
            in_hdrs_[i].lpData = reinterpret_cast<LPSTR>(in_bufs_[i]);
            in_hdrs_[i].dwBufferLength = FRAME_SAMPLES * sizeof(int16_t);
            waveInPrepareHeader(h_wave_in_, &in_hdrs_[i], sizeof(WAVEHDR));
            waveInAddBuffer(h_wave_in_, &in_hdrs_[i], sizeof(WAVEHDR));
        }
        waveInStart(h_wave_in_);

        while (cap_running_.load(std::memory_order_acquire)) {
            WaitForSingleObject(h_cap_evt_, 40);
            if (!cap_running_.load(std::memory_order_acquire)) break;
            for (int i = 0; i < NUM_CAPTURE_BUFS; ++i) {
                if (in_hdrs_[i].dwFlags & WHDR_DONE) {
                    if (in_hdrs_[i].dwBytesRecorded >= 2) {
                        process_capture_frame(reinterpret_cast<const int16_t*>(in_hdrs_[i].lpData),
                                              in_hdrs_[i].dwBytesRecorded / 2);
                    }
                    if (cap_running_.load(std::memory_order_acquire)) {
                        in_hdrs_[i].dwBytesRecorded = 0;
                        waveInAddBuffer(h_wave_in_, &in_hdrs_[i], sizeof(WAVEHDR));
                    }
                }
            }
        }

        waveInReset(h_wave_in_);
        for (int i = 0; i < NUM_CAPTURE_BUFS; ++i) {
            waveInUnprepareHeader(h_wave_in_, &in_hdrs_[i], sizeof(WAVEHDR));
        }
        waveInClose(h_wave_in_);
        h_wave_in_ = nullptr;
    }

    void start_wave_in() {
        std::lock_guard<std::mutex> lk(wave_in_mtx_);
        if (cap_running_.exchange(true)) return;
        if (!h_cap_evt_) h_cap_evt_ = CreateEventA(nullptr, FALSE, FALSE, nullptr);
        cap_thread_ = std::thread([this]() { capture_loop(); });
    }

    void stop_wave_in() {
        std::lock_guard<std::mutex> lk(wave_in_mtx_);
        if (!cap_running_.exchange(false)) return;
        if (h_cap_evt_) SetEvent(h_cap_evt_);
        if (cap_thread_.joinable()) cap_thread_.join();
        if (h_cap_evt_) {
            CloseHandle(h_cap_evt_);
            h_cap_evt_ = nullptr;
        }
    }

    // ------------------------------------------------------------------
    // Audio Playback & Multi-Speaker Mixer Thread (`waveOut`)
    // ------------------------------------------------------------------
    void start_playback() {
        if (play_running_.exchange(true)) return;
        play_thread_ = std::thread([this]() { playback_loop(); });
    }

    void stop_playback() {
        if (!play_running_.exchange(false)) return;
        if (play_thread_.joinable()) play_thread_.join();
    }

    void playback_loop() {
        WAVEFORMATEX wf = {};
        wf.wFormatTag = WAVE_FORMAT_PCM;
        wf.nChannels = 1;
        wf.nSamplesPerSec = SAMPLE_RATE;
        wf.wBitsPerSample = 16;
        wf.nBlockAlign = 2;
        wf.nAvgBytesPerSec = SAMPLE_RATE * 2;

        if (waveOutOpen(&h_wave_out_, WAVE_MAPPER, &wf, 0, 0, CALLBACK_NULL) != MMSYSERR_NOERROR) {
            h_wave_out_ = nullptr;
            return;
        }
        for (int i = 0; i < NUM_PLAY_BUFS; ++i) {
            memset(&out_hdrs_[i], 0, sizeof(WAVEHDR));
            memset(out_bufs_[i], 0, sizeof(out_bufs_[i]));
            out_hdrs_[i].lpData = reinterpret_cast<LPSTR>(out_bufs_[i]);
            out_hdrs_[i].dwBufferLength = FRAME_SAMPLES * sizeof(int16_t);
            waveOutPrepareHeader(h_wave_out_, &out_hdrs_[i], sizeof(WAVEHDR));
            out_hdrs_[i].dwFlags |= WHDR_DONE;
        }

        int cur = 0;
        while (play_running_.load()) {
            WAVEHDR& hdr = out_hdrs_[cur];
            if (!(hdr.dwFlags & WHDR_DONE)) {
                Sleep(5);
                continue;
            }
            const bool muted = playback_muted_.load(std::memory_order_relaxed);
            const float vol_scale = static_cast<float>(play_vol_.load(std::memory_order_relaxed)) / 100.0f;

            int32_t mix[FRAME_SAMPLES] = {};
            bool has_audio = false;
            {
                std::lock_guard<std::mutex> mlk(mix_mtx_);
                for (auto it = speaker_queues_.begin(); it != speaker_queues_.end();) {
                    if (!it->second.empty()) {
                        const auto& frame = it->second.front();
                        size_t n = std::min<size_t>(frame.size(), FRAME_SAMPLES);
                        for (size_t k = 0; k < n; ++k) mix[k] += frame[k];
                        it->second.pop_front();
                        has_audio = true;
                        ++it;
                    } else {
                        it = speaker_queues_.erase(it);
                    }
                }
            }

            if (has_audio && !muted) {
                for (int k = 0; k < FRAME_SAMPLES; ++k) {
                    int s = static_cast<int>(mix[k] * vol_scale);
                    if (s > 32767) s = 32767;
                    if (s < -32768) s = -32768;
                    out_bufs_[cur][k] = static_cast<int16_t>(s);
                }
                waveOutWrite(h_wave_out_, &hdr, sizeof(WAVEHDR));
                cur = (cur + 1) % NUM_PLAY_BUFS;
            } else {
                Sleep(10);
            }
        }

        waveOutReset(h_wave_out_);
        for (int i = 0; i < NUM_PLAY_BUFS; ++i) {
            waveOutUnprepareHeader(h_wave_out_, &out_hdrs_[i], sizeof(WAVEHDR));
        }
        waveOutClose(h_wave_out_);
        h_wave_out_ = nullptr;
    }

    // ------------------------------------------------------------------
    // UDP Network Receiver & Keepalive Thread
    // ------------------------------------------------------------------
    void start_net() {
        if (net_running_.exchange(true)) return;
        if (sock_ == INVALID_SOCKET) {
            sock_ = socket(AF_INET, SOCK_DGRAM, IPPROTO_UDP);
            if (sock_ != INVALID_SOCKET) {
                DWORD tv = 100; // 100 ms recv timeout
                setsockopt(sock_, SOL_SOCKET, SO_RCVTIMEO, reinterpret_cast<const char*>(&tv), sizeof(tv));
            }
        }
        resolve_server_addr();
        net_thread_ = std::thread([this]() { net_loop(); });
    }

    void stop_net() {
        if (!net_running_.exchange(false)) return;
        if (net_thread_.joinable()) net_thread_.join();
        if (sock_ != INVALID_SOCKET) {
            closesocket(sock_);
            sock_ = INVALID_SOCKET;
        }
    }

    void net_loop() {
        uint8_t buf[2048];
        uint64_t last_ping = 0;
        while (net_running_.load()) {
            uint64_t now = GetTickCount64();
            const int sid = active_session_id_.load(std::memory_order_relaxed);
            const bool is_in = logged_in_.load(std::memory_order_relaxed);
            if (is_in && sid > 0 && now - last_ping >= 1500) {
                send_ctrl(OP_PING, sid);
                last_ping = now;
            }

            if (sock_ == INVALID_SOCKET) {
                Sleep(50);
                continue;
            }
            sockaddr_in from = {};
            int from_len = sizeof(from);
            int n = recvfrom(sock_, reinterpret_cast<char*>(buf), sizeof(buf), 0,
                             reinterpret_cast<sockaddr*>(&from), &from_len);
            if (n < 11 || memcmp(buf, "TWAV", 4) != 0) continue;

            uint8_t op = buf[4];
            uint32_t room_id = 0;
            memcpy(&room_id, buf + 5, 4);

            if (op == OP_AUDIO && n >= static_cast<int>(sizeof(VoicePacketHeader) + 6)) {
                uint64_t uid = 0;
                memcpy(&uid, buf + 9, 8);
                if (uid == cfg_.user_id) continue;

                bool skip = playback_muted_.load(std::memory_order_relaxed);
                if (!skip) {
                    std::lock_guard<std::mutex> lk(state_mtx_);
                    skip = (ignored_users_.count(uid) > 0);
                }
                if (skip) continue;

                const uint8_t* ulaw = buf + sizeof(VoicePacketHeader) + 6;
                size_t len = static_cast<size_t>(n) - (sizeof(VoicePacketHeader) + 6);
                if (len > FRAME_SAMPLES) len = FRAME_SAMPLES;
                std::vector<int16_t> pcm(len);
                for (size_t i = 0; i < len; ++i) pcm[i] = ulaw_to_pcm16(ulaw[i]);

                std::lock_guard<std::mutex> mlk(mix_mtx_);
                auto& q = speaker_queues_[uid];
                if (q.size() >= 10) q.pop_front();
                q.push_back(std::move(pcm));
            } else if (op == OP_MEMBERS && n >= 11) {
                uint16_t cnt = 0;
                memcpy(&cnt, buf + 9, 2);
                if (cnt > 32) cnt = 32;
                std::vector<VoiceSpeakerEntry> list;
                std::set<uint64_t> fresh;
                for (uint16_t i = 0; i < cnt && 11 + (i + 1) * 8 <= n; ++i) {
                    uint64_t uid = 0;
                    memcpy(&uid, buf + 11 + i * 8, 8);
                    if (uid == 0) continue;
                    fresh.insert(uid);
                    list.push_back(VoiceSpeakerEntry{uid, 0, 0});
                }
                std::vector<uint64_t> newly_joined;
                {
                    std::lock_guard<std::mutex> lk(state_mtx_);
                    for (uint64_t u : fresh) {
                        if (known_members_.find(u) == known_members_.end()) {
                            newly_joined.push_back(u);
                        }
                    }
                    known_members_ = fresh;
                }
                for (uint64_t u : newly_joined) {
                    QueuedEvent jev;
                    jev.kind = QueuedEvent::EV_JOIN;
                    jev.session_id = static_cast<int>(room_id);
                    jev.user_id = u;
                    enqueue(std::move(jev));
                }
                QueuedEvent mev;
                mev.kind = QueuedEvent::EV_MEMBERS;
                mev.session_id = static_cast<int>(room_id);
                mev.list = std::move(list);
                enqueue(std::move(mev));
            } else if (op == OP_MEMBER_LEFT && n >= static_cast<int>(sizeof(VoicePacketHeader))) {
                uint64_t uid = 0;
                memcpy(&uid, buf + 9, 8);
                {
                    std::lock_guard<std::mutex> lk(state_mtx_);
                    known_members_.erase(uid);
                }
                QueuedEvent lev;
                lev.kind = QueuedEvent::EV_LEAVE;
                lev.session_id = static_cast<int>(room_id);
                lev.user_id = uid;
                enqueue(std::move(lev));
            } else if (op == OP_SPEAKERS && n >= 11) {
                uint16_t cnt = 0;
                memcpy(&cnt, buf + 9, 2);
                if (cnt > 32) cnt = 32;
                std::vector<VoiceSpeakerEntry> list;
                bool saw_local = false;
                for (uint16_t i = 0; i < cnt && 11 + (i + 1) * 12 <= n; ++i) {
                    uint64_t uid = 0;
                    uint32_t vol = 0;
                    memcpy(&uid, buf + 11 + i * 12, 8);
                    memcpy(&vol, buf + 11 + i * 12 + 8, 4);
                    if (uid == cfg_.user_id) saw_local = true;
                    list.push_back(VoiceSpeakerEntry{uid, vol, 0});
                }
                {
                    std::lock_guard<std::mutex> lk(state_mtx_);
                    if (!saw_local && (GetTickCount64() - last_local_speak_ms_) < 450 && last_local_vol_ > 0) {
                        list.push_back(VoiceSpeakerEntry{cfg_.user_id, last_local_vol_, 0});
                    }
                    active_speakers_.clear();
                    for (const auto& e : list) active_speakers_[e.user_id] = e.volume;
                }
                QueuedEvent sev;
                sev.kind = QueuedEvent::EV_SPEAKERS;
                sev.session_id = static_cast<int>(room_id);
                sev.list = std::move(list);
                enqueue(std::move(sev));
            }
        }
    }

public:
    void configure(const PlatformRuntimeConfig& c) { cfg_ = c; }

    void shutdown() {
        const int sid = active_session_id_.exchange(0);
        capturing_.store(false);
        mic_test_.store(false);
        logged_in_.store(false);
        stop_wave_in();
        if (sid > 0) send_ctrl(OP_LEAVE, sid);
        stop_playback();
        stop_net();
    }

    // Called on game main thread from `ONLINE_PLATFORM_NETEASE::update()`
    void pump_callbacks() {
        std::deque<QueuedEvent> batch;
        {
            std::lock_guard<std::mutex> lk(event_mtx_);
            batch.swap(events_);
        }
        if (batch.empty()) return;

        std::lock_guard<std::mutex> llk(listener_mtx_);
        if (!listener_) return;
        for (const auto& ev : batch) {
            switch (ev.kind) {
                case QueuedEvent::EV_CREATE:
                    listener_->on_session_create(ev.err, ev.session_id, 0, 0);
                    break;
                case QueuedEvent::EV_DESTROY:
                    listener_->on_session_destroy(ev.err, ev.session_id);
                    break;
                case QueuedEvent::EV_JOIN:
                    listener_->on_session_join(ev.err, ev.session_id, 0, 0, ev.user_id);
                    break;
                case QueuedEvent::EV_LEAVE:
                    listener_->on_session_leave(ev.err, ev.session_id, ev.user_id);
                    break;
                case QueuedEvent::EV_CAP_START:
                    listener_->on_capture_start(ev.err, ev.session_id);
                    break;
                case QueuedEvent::EV_CAP_STOP:
                    listener_->on_capture_stop(ev.err, ev.session_id);
                    break;
                case QueuedEvent::EV_IGNORE:
                    listener_->on_ignore_voice(ev.err, ev.session_id, ev.user_id, ev.flag);
                    break;
                case QueuedEvent::EV_MUTE_PLAY:
                    listener_->on_mute_playback(ev.err, ev.session_id);
                    break;
                case QueuedEvent::EV_SPEAKERS:
                    listener_->on_get_speaker_list(
                        ev.err, ev.session_id, static_cast<uint32_t>(ev.list.size()),
                        ev.list.empty() ? nullptr : ev.list.data());
                    break;
                case QueuedEvent::EV_MEMBERS:
                    listener_->on_get_member_list(
                        ev.err, ev.session_id, static_cast<uint32_t>(ev.list.size()),
                        ev.list.empty() ? nullptr : ev.list.data());
                    break;
            }
        }
    }

    // ---- IOnlineVoiceSystem (16 slots) ----
    void register_listener(IOnlineVoiceListener* listener) override {
        std::lock_guard<std::mutex> lk(listener_mtx_);
        listener_ = listener;
    }

    void unregister_listener(IOnlineVoiceListener* listener) override {
        std::lock_guard<std::mutex> lk(listener_mtx_);
        if (listener_ == listener) listener_ = nullptr;
    }

    long create_session(const char* name, const char* password) override {
        int32_t sid = fnv1a_room_id(name, password);
        active_session_id_.store(sid);
        QueuedEvent ev;
        ev.kind = QueuedEvent::EV_CREATE;
        ev.err = 0;
        ev.session_id = sid;
        enqueue(std::move(ev));
        return sid;
    }

    bool destroy_session(int session_id) override {
        capturing_.store(false);
        mic_test_.store(false);
        logged_in_.store(false);
        stop_wave_in();
        {
            std::lock_guard<std::mutex> lk(state_mtx_);
            if (active_session_id_.load() == session_id) active_session_id_.store(0);
            known_members_.clear();
            active_speakers_.clear();
        }
        send_ctrl(OP_LEAVE, session_id);
        stop_playback();
        QueuedEvent ev;
        ev.kind = QueuedEvent::EV_DESTROY;
        ev.err = 0;
        ev.session_id = session_id;
        enqueue(std::move(ev));
        return true;
    }

    bool login_session(int session_id) override {
        active_session_id_.store(session_id);
        logged_in_.store(true);
        {
            std::lock_guard<std::mutex> lk(state_mtx_);
            known_members_.clear();
            known_members_.insert(cfg_.user_id);
        }
        start_net();
        start_playback();
        send_ctrl(OP_JOIN, session_id);

        QueuedEvent ev;
        ev.kind = QueuedEvent::EV_JOIN;
        ev.err = 0;
        ev.session_id = session_id;
        ev.user_id = cfg_.user_id;
        enqueue(std::move(ev));
        return true;
    }

    bool logout_session(int session_id) override {
        capturing_.store(false);
        logged_in_.store(false);
        stop_wave_in();
        {
            std::lock_guard<std::mutex> lk(state_mtx_);
            known_members_.clear();
            active_speakers_.clear();
        }
        send_ctrl(OP_LEAVE, session_id);
        stop_playback();

        QueuedEvent ev;
        ev.kind = QueuedEvent::EV_LEAVE;
        ev.err = 0;
        ev.session_id = session_id;
        ev.user_id = cfg_.user_id;
        enqueue(std::move(ev));
        return true;
    }

    bool start_capture(int session_id) override {
        capturing_.store(true);
        start_wave_in();
        QueuedEvent ev;
        ev.kind = QueuedEvent::EV_CAP_START;
        ev.err = 0;
        ev.session_id = session_id;
        enqueue(std::move(ev));
        return true;
    }

    bool stop_capture(int session_id) override {
        capturing_.store(false);
        if (!mic_test_.load()) stop_wave_in();
        QueuedEvent ev;
        ev.kind = QueuedEvent::EV_CAP_STOP;
        ev.err = 0;
        ev.session_id = session_id;
        enqueue(std::move(ev));
        return true;
    }

    bool set_record_vol(int vol) override {
        record_vol_.store((vol < 0) ? 0 : (vol > 100 ? 100 : vol));
        return true;
    }

    bool set_playback_vol(int, unsigned int vol) override {
        play_vol_.store((vol > 100u) ? 100u : vol);
        return true;
    }

    bool ignore_voice(int session_id, uint64_t user_id, bool ignore) override {
        {
            std::lock_guard<std::mutex> lk(state_mtx_);
            if (ignore) ignored_users_.insert(user_id);
            else ignored_users_.erase(user_id);
        }
        QueuedEvent ev;
        ev.kind = QueuedEvent::EV_IGNORE;
        ev.err = 0;
        ev.session_id = session_id;
        ev.user_id = user_id;
        ev.flag = ignore;
        enqueue(std::move(ev));
        return true;
    }

    bool mute_playback(int session_id, bool mute) override {
        playback_muted_.store(mute);
        QueuedEvent ev;
        ev.kind = QueuedEvent::EV_MUTE_PLAY;
        ev.err = 0;
        ev.session_id = session_id;
        enqueue(std::move(ev));
        return true;
    }

    bool get_speaking_list(int session_id) override {
        send_ctrl(OP_GET_SPEAKERS, session_id);
        QueuedEvent ev;
        ev.kind = QueuedEvent::EV_SPEAKERS;
        ev.err = 0;
        ev.session_id = session_id;
        {
            std::lock_guard<std::mutex> lk(state_mtx_);
            bool saw_local = false;
            for (const auto& kv : active_speakers_) {
                if (kv.first == cfg_.user_id) saw_local = true;
                ev.list.push_back(VoiceSpeakerEntry{kv.first, kv.second, 0});
            }
            const uint32_t lv = last_local_vol_.load();
            if (!saw_local && (GetTickCount64() - last_local_speak_ms_.load()) < 450 && lv > 0) {
                ev.list.push_back(VoiceSpeakerEntry{cfg_.user_id, lv, 0});
            }
        }
        enqueue(std::move(ev));
        return true;
    }

    bool get_member_list(int session_id) override {
        send_ctrl(OP_GET_MEMBERS, session_id);
        QueuedEvent ev;
        ev.kind = QueuedEvent::EV_MEMBERS;
        ev.err = 0;
        ev.session_id = session_id;
        {
            std::lock_guard<std::mutex> lk(state_mtx_);
            for (uint64_t u : known_members_) {
                ev.list.push_back(VoiceSpeakerEntry{u, 0, 0});
            }
        }
        enqueue(std::move(ev));
        return true;
    }

    bool test_mic(int, bool enable) override {
        mic_test_.store(enable);
        if (enable) {
            start_playback();
            start_wave_in();
        } else if (!capturing_.load()) {
            stop_wave_in();
            if (!logged_in_.load()) stop_playback();
        }
        return true;
    }

    void reserved_slot() override {}
};

// ---------------------------------------------------------------------------
// Runtime Fix for CA Build 35732 Classic-Mode AI NULL Dereference (`game.dll`)
// ---------------------------------------------------------------------------
// On non-territory (`classic` / Annihilation) maps, the Territory respawn-zone
// list at `[battle_world + 0x24dc]` is empty. At `game.dll+0x4254ad`, when
// `ebx->count() == 0` (or no matching zone is found at `0x4254d2`), CA sets
// `eax = 0` and immediately executes `movss xmm0, [eax + 0x20]` at `+0x4254df`
// whenever AI bots are present. Redirecting both empty-zone paths to the loop's
// existing skip label `+0x4255db` restores full PvE/PvP AI support on ALL 16
// Classic maps without affecting Territory maps or game.dll's on-disk SHA-256!
static void apply_classic_ai_null_guard() {
    static std::atomic<bool> patched{false};
    if (patched.exchange(true)) return;

    HMODULE hGame = GetModuleHandleA("game.dll");
    if (!hGame) return;

    auto* base = reinterpret_cast<uint8_t*>(hGame);
    uint8_t* pJe = base + 0x4254AD;
    uint8_t* pFallback = base + 0x4254D2;

    const uint8_t origJe[2] = {0x74, 0x2E};
    const uint8_t origFallback[5] = {0x8B, 0x45, 0xE0, 0xEB, 0x08};
    const uint8_t fixJe[2] = {0x74, 0x23};                   // je +0x23 -> +0x4254D2
    const uint8_t fixFallback[5] = {0xE9, 0x04, 0x01, 0x00, 0x00}; // jmp +0x104 -> +0x4255DB

    DWORD oldProt = 0;
    if (!VirtualProtect(pJe, 0x30, PAGE_EXECUTE_READWRITE, &oldProt)) return;
    if (memcmp(pJe, origJe, sizeof(origJe)) == 0 &&
        memcmp(pFallback, origFallback, sizeof(origFallback)) == 0) {
        memcpy(pJe, fixJe, sizeof(fixJe));
        memcpy(pFallback, fixFallback, sizeof(fixFallback));
        FlushInstructionCache(GetCurrentProcess(), pJe, 0x30);
    }
    DWORD dummy = 0;
    VirtualProtect(pJe, 0x30, oldProt, &dummy);
}

// ---------------------------------------------------------------------------
// Runtime Fix for CA Build 35732 `IsComponentType` NULL Dereference (`game.dll+0x182741`)
// ---------------------------------------------------------------------------
// When clicking dynamically-destroyed UI buttons (e.g. `button_claim` on Daily Missions
// right after returning from battle), `export_advice.luac` invokes `IsComponentType(ctx, name)`
// on `ComponentLClickUp`. At `game.dll+0x182721`, `0x108dc530` writes `NULL` into `[ebp-8]`
// if the Lua context holds nil/destroyed component, and `game.dll+0x182741` immediately executes
// `mov eax, [ecx]` (`0xC0000005`). This trampoline safely returns Lua `false` when `ecx == NULL`
// while preserving 100% identical vanilla behavior when `ecx != NULL` and keeping game.dll untouched!
static void apply_is_component_type_null_guard() {
    static std::atomic<bool> patched{false};
    if (patched.exchange(true)) return;

    HMODULE hGame = GetModuleHandleA("game.dll");
    if (!hGame) return;

    auto* base = reinterpret_cast<uint8_t*>(hGame);
    uint8_t* pSite = base + 0x182741;
    const uint8_t origBytes[6] = {0x8B, 0x01, 0x52, 0xFF, 0x50, 0x18}; // mov eax,[ecx]; push edx; call [eax+0x18]

    if (memcmp(pSite, origBytes, sizeof(origBytes)) != 0) return;

    auto* stub = static_cast<uint8_t*>(
        VirtualAlloc(nullptr, 64, MEM_COMMIT | MEM_RESERVE, PAGE_EXECUTE_READWRITE)
    );
    if (!stub) return;

    uint8_t* pResume = base + 0x182747;
    uint8_t* pPushBool = base + 0x2DF1C0;
    uint8_t* pCleanup = base + 0x182766;

    int pos = 0;
    // test ecx, ecx; jz +11 (.null_path)
    stub[pos++] = 0x85; stub[pos++] = 0xC9;
    stub[pos++] = 0x74; stub[pos++] = 0x0B;
    // Non-null fast path: original 6 bytes + jmp pResume
    memcpy(stub + pos, origBytes, sizeof(origBytes));
    pos += 6;
    stub[pos++] = 0xE9;
    int32_t relResume = static_cast<int32_t>(pResume - (stub + pos + 4));
    memcpy(stub + pos, &relResume, 4);
    pos += 4;
    // .null_path (offset 15): push 0; push esi; call pPushBool; add esp, 8; jmp pCleanup
    stub[pos++] = 0x6A; stub[pos++] = 0x00;
    stub[pos++] = 0x56;
    stub[pos++] = 0xE8;
    int32_t relPushBool = static_cast<int32_t>(pPushBool - (stub + pos + 4));
    memcpy(stub + pos, &relPushBool, 4);
    pos += 4;
    stub[pos++] = 0x83; stub[pos++] = 0xC4; stub[pos++] = 0x08;
    stub[pos++] = 0xE9;
    int32_t relCleanup = static_cast<int32_t>(pCleanup - (stub + pos + 4));
    memcpy(stub + pos, &relCleanup, 4);
    pos += 4;

    FlushInstructionCache(GetCurrentProcess(), stub, static_cast<SIZE_T>(pos));

    DWORD oldProt = 0;
    if (!VirtualProtect(pSite, 16, PAGE_EXECUTE_READWRITE, &oldProt)) return;
    pSite[0] = 0xE9;
    int32_t relStub = static_cast<int32_t>(stub - (pSite + 5));
    memcpy(pSite + 1, &relStub, 4);
    pSite[5] = 0x90; // nop
    FlushInstructionCache(GetCurrentProcess(), pSite, 16);
    DWORD dummy = 0;
    VirtualProtect(pSite, 16, oldProt, &dummy);
}

// ---------------------------------------------------------------------------
// Runtime Fix for 32-bit Consecutive-Battles D3D `E_OUTOFMEMORY` Crash (`game.dll+0x11554C2`)
// ---------------------------------------------------------------------------
// After several consecutive battles in 32-bit Arena.exe (address space fragmentation near 3.6+ GB),
// Direct3D texture creation (`0x1115A88A` / `0x1115A91B`) can return `E_OUTOFMEMORY` (0x8007000E).
// In `game.dll+0x11554B0`:
//   - `D3DERR_OUTOFVIDEOMEMORY` (0x8876017C) jumps to `0x111554D9`: sets `*out_oom = 1` and returns
//     `false`, letting Warscape's texture streamer evict old textures and fall back cleanly.
//   - `E_OUTOFMEMORY` (0x8007000E) at `+0x11554BD` (`3D 0E 00 07 80 74 10`) jumps to `0x111554D4`,
//     which calls `0x102AEFA0` (`xor eax,eax; mov [eax],eax` — deliberate NULL-deref abort!).
// Redirecting that single jump displacement (`0x10 -> 0x15`, `je 0x111554D9`) routes `E_OUTOFMEMORY`
// through Warscape's own graceful OOM recovery path without modifying on-disk `game.dll`!
static void apply_d3d_oom_recovery_guard() {
    static std::atomic<bool> patched{false};
    if (patched.exchange(true)) return;

    HMODULE hGame = GetModuleHandleA("game.dll");
    if (!hGame) return;

    auto* base = reinterpret_cast<uint8_t*>(hGame);
    uint8_t* pCheck = base + 0x11554BD;
    const uint8_t expected[7] = {0x3D, 0x0E, 0x00, 0x07, 0x80, 0x74, 0x10};
    if (memcmp(pCheck, expected, sizeof(expected)) != 0) return;

    DWORD oldProt = 0;
    if (!VirtualProtect(pCheck, 8, PAGE_EXECUTE_READWRITE, &oldProt)) return;
    pCheck[6] = 0x15; // je 0x111554D9 (graceful OOM eviction/fallback instead of crash at 0x102AEFA0)
    FlushInstructionCache(GetCurrentProcess(), pCheck, 8);
    DWORD dummy = 0;
    VirtualProtect(pCheck, 8, oldProt, &dummy);
}

static void load_twa_mod_plugin() {
    static std::atomic<bool> loaded{false};
    if (loaded.exchange(true)) return;

    char dll_path[MAX_PATH] = {};
    GetModuleFileNameA(nullptr, dll_path, MAX_PATH);
    std::string dir(dll_path);
    size_t sl = dir.find_last_of("\\/");
    std::string full = (sl != std::string::npos) ? (dir.substr(0, sl + 1) + "twa_mod.dll") : "twa_mod.dll";

    HMODULE hMod = LoadLibraryA(full.c_str());
    if (!hMod) hMod = LoadLibraryA("twa_mod.dll");
    if (!hMod) return;
    using TwaInitFn = void (__cdecl*)();
    auto fn = reinterpret_cast<TwaInitFn>(GetProcAddress(hMod, "twa_init"));
    if (fn) fn();
}

// ---------------------------------------------------------------------------
// 100% NetEase-Free Platform Plugin (`ONLINE_PLATFORM_NETEASE` replacement)
// ---------------------------------------------------------------------------
class OpenPlatform final : public IOnlinePlatform {
    bool initialized_ = false;
    bool wsa_started_ = false;
    PlatformRuntimeConfig cfg_;
    OpenVoiceSystem voice_;
    OpenOverlay overlay_;

public:
    int get_platform_type() const override { return 3; } // Preserves TWA HTTP/XMPP/Voice code path!

    bool init() override {
        if (initialized_) return true;
        apply_classic_ai_null_guard();
        apply_is_component_type_null_guard();
        apply_d3d_oom_recovery_guard();
        load_twa_mod_plugin();
        WSADATA wsa = {};
        if (WSAStartup(MAKEWORD(2, 2), &wsa) == 0) wsa_started_ = true;
        cfg_ = load_runtime_config();
        voice_.configure(cfg_);
        initialized_ = true;
        return true;
    }

    void deinit() override {
        if (!initialized_) return;
        voice_.shutdown();
        if (wsa_started_) {
            WSACleanup();
            wsa_started_ = false;
        }
        initialized_ = false;
    }

    void update() override {
        voice_.pump_callbacks();
    }

    bool authenticate() override { return true; }
    bool is_get_immediate_token_supported() override { return false; }
    bool is_filter_word_supported() override { return false; }

    void get_platform_user_id(char* out_buf, int buf_len) override {
        if (!out_buf || buf_len <= 0) return;
        if (!initialized_) cfg_ = load_runtime_config();
        _snprintf_s(out_buf, static_cast<size_t>(buf_len), _TRUNCATE, "%llu",
                    static_cast<unsigned long long>(cfg_.user_id));
    }

    bool is_another_platform_game_instance_running() const override { return false; }
    bool highlight_other_platform_game_instance() const override { return false; }
    bool open_game_page() const override { return false; }
    bool update_game_install() const override { return false; }
    void* get_login_session_wgc() override { return nullptr; }

    void get_app_id(char* out_buf, int buf_len) const override {
        if (out_buf && buf_len > 0) _snprintf_s(out_buf, static_cast<size_t>(buf_len), _TRUNCATE, "67");
    }

    void get_beta_branch(char* out_buf, int buf_len) const override {
        if (out_buf && buf_len > 0) out_buf[0] = '\0';
    }

    void get_token(void (__cdecl* cb)(const char*, void*), void* userdata) override {
        if (!initialized_) cfg_ = load_runtime_config();
        if (cb) cb(cfg_.session_token.c_str(), userdata);
    }

    const char* get_immediate_token() override {
        if (!initialized_) cfg_ = load_runtime_config();
        return cfg_.session_token.c_str();
    }

    IOnlineVoiceSystem* get_voice_system() override { return &voice_; }
    IOnlineOverlay* get_overlay_interface() override { return &overlay_; }

    bool filter_word(const char* in_str, char* out_str, unsigned int len) override {
        if (out_str && len > 0) {
            if (in_str) _snprintf_s(out_str, len, _TRUNCATE, "%s", in_str);
            else out_str[0] = '\0';
        }
        return false;
    }
};

static OpenPlatform g_platform;

extern "C" __declspec(dllexport) IOnlinePlatform* __cdecl get_interface_private() {
    return &g_platform;
}

BOOL APIENTRY DllMain(HMODULE hModule, DWORD reason, LPVOID) {
    if (reason == DLL_PROCESS_ATTACH) {
        DisableThreadLibraryCalls(hModule);
    } else if (reason == DLL_PROCESS_DETACH) {
        g_platform.deinit();
    }
    return TRUE;
}
