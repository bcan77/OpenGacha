#define WIN32_LEAN_AND_MEAN
#include <windows.h>
#include <shellapi.h>
#include <shlobj.h>
#include <atomic>
#include <cstdint>
#include <cstdio>
#include <cstring>
#include <cwchar>
#include <functional>
#include <string>
#include <vector>

namespace {

constexpr char kMagic[8] = {'O', 'Z', 'W', 'I', 'N', 'Z', 'I', 'P'};
constexpr int kResPayloadZip = 101;
constexpr int kResPayloadVer = 102;

constexpr UINT WM_SETUP_LOG = WM_APP + 10;
constexpr UINT WM_SETUP_PROGRESS = WM_APP + 11;
constexpr UINT WM_SETUP_DONE = WM_APP + 12;

constexpr int kCtrlBtnLog = 1001;
constexpr int kCtrlBtnCancel = 1002;
constexpr int kCtrlEditLog = 1003;

constexpr int kWinW = 560;
constexpr int kWinHCompact = 248;
constexpr int kWinHExpanded = 412;

#pragma pack(push, 1)
struct PayloadFooter {
    uint64_t offset;
    uint64_t size;
    char version[32];
    char magic[8];
};
#pragma pack(pop)

struct ProgressMsg {
    int pct;
    std::wstring phase;
    std::wstring detail;
};

static bool FileExistsW(const std::wstring& path) {
    DWORD attr = GetFileAttributesW(path.c_str());
    return attr != INVALID_FILE_ATTRIBUTES && !(attr & FILE_ATTRIBUTE_DIRECTORY);
}

static bool DirExistsW(const std::wstring& path) {
    DWORD attr = GetFileAttributesW(path.c_str());
    return attr != INVALID_FILE_ATTRIBUTES && (attr & FILE_ATTRIBUTE_DIRECTORY);
}

static bool EnsureDirTreeW(const std::wstring& path) {
    if (path.empty()) return false;
    if (DirExistsW(path)) return true;
    std::wstring acc;
    for (size_t i = 0; i < path.size(); ++i) {
        wchar_t c = path[i];
        acc.push_back(c);
        if ((c == L'\\' || c == L'/') && acc.size() > 3) {
            CreateDirectoryW(acc.c_str(), nullptr);
        }
    }
    CreateDirectoryW(path.c_str(), nullptr);
    return DirExistsW(path);
}

static std::wstring GetEnvW(const wchar_t* name) {
    DWORD len = GetEnvironmentVariableW(name, nullptr, 0);
    if (len == 0) return L"";
    std::wstring val(len, L'\0');
    GetEnvironmentVariableW(name, &val[0], len);
    while (!val.empty() && val.back() == L'\0') val.pop_back();
    return val;
}

static std::wstring GetExePathW() {
    std::wstring buf(32768, L'\0');
    DWORD n = GetModuleFileNameW(nullptr, &buf[0], static_cast<DWORD>(buf.size()));
    buf.resize(n);
    return buf;
}

static std::wstring Utf8ToWide(const std::string& s) {
    if (s.empty()) return L"";
    int needed = MultiByteToWideChar(CP_UTF8, 0, s.c_str(), static_cast<int>(s.size()), nullptr, 0);
    if (needed <= 0) return L"";
    std::wstring out(needed, L'\0');
    MultiByteToWideChar(CP_UTF8, 0, s.c_str(), static_cast<int>(s.size()), &out[0], needed);
    return out;
}

static std::string WideToUtf8(const std::wstring& w) {
    if (w.empty()) return "";
    int needed = WideCharToMultiByte(CP_UTF8, 0, w.c_str(), static_cast<int>(w.size()), nullptr, 0, nullptr, nullptr);
    if (needed <= 0) return "";
    std::string out(needed, '\0');
    WideCharToMultiByte(CP_UTF8, 0, w.c_str(), static_cast<int>(w.size()), &out[0], needed, nullptr, nullptr);
    return out;
}

static std::wstring QuoteArgW(const std::wstring& arg) {
    if (!arg.empty() && arg.find_first_of(L" \t\"") == std::wstring::npos) {
        return arg;
    }
    std::wstring out;
    out.push_back(L'"');
    size_t backslashes = 0;
    for (wchar_t c : arg) {
        if (c == L'\\') {
            ++backslashes;
            continue;
        }
        if (c == L'"') {
            out.append(backslashes * 2 + 1, L'\\');
            out.push_back(L'"');
            backslashes = 0;
            continue;
        }
        if (backslashes > 0) {
            out.append(backslashes, L'\\');
            backslashes = 0;
        }
        out.push_back(c);
    }
    if (backslashes > 0) {
        out.append(backslashes * 2, L'\\');
    }
    out.push_back(L'"');
    return out;
}

static std::wstring SystemExePathW(const wchar_t* rel_path) {
    wchar_t sys_dir[32768] = {0};
    UINT n = GetSystemDirectoryW(sys_dir, static_cast<UINT>(sizeof(sys_dir) / sizeof(sys_dir[0])));
    if (n == 0 || n >= sizeof(sys_dir) / sizeof(sys_dir[0])) {
        return rel_path;
    }
    std::wstring out(sys_dir, n);
    out.push_back(L'\\');
    out += rel_path;
    return out;
}

static std::wstring CmdExeW() {
    std::wstring cmd = SystemExePathW(L"cmd.exe");
    return FileExistsW(cmd) ? cmd : L"cmd.exe";
}

static std::wstring PowerShellExeW() {
    std::wstring ps = SystemExePathW(L"WindowsPowerShell\\v1.0\\powershell.exe");
    return FileExistsW(ps) ? ps : L"powershell.exe";
}

static void EnableHighDpiAwareness() {
    HMODULE u32 = GetModuleHandleW(L"user32.dll");
    if (u32) {
        using SetDpiCtxFn = BOOL(WINAPI*)(HANDLE);
        FARPROC proc = GetProcAddress(u32, "SetProcessDpiAwarenessContext");
        SetDpiCtxFn fn = nullptr;
        std::memcpy(&fn, &proc, sizeof(fn));
        if (fn) {
            if (fn(reinterpret_cast<HANDLE>(static_cast<LONG_PTR>(-4)))) return;
            if (fn(reinterpret_cast<HANDLE>(static_cast<LONG_PTR>(-3)))) return;
        }
    }
    SetProcessDPIAware();
}

static void EnableDarkTitleBar(HWND hwnd) {
    HMODULE dwm = LoadLibraryW(L"dwmapi.dll");
    if (!dwm) return;
    using DwmSetAttrFn = HRESULT(WINAPI*)(HWND, DWORD, LPCVOID, DWORD);
    FARPROC proc = GetProcAddress(dwm, "DwmSetWindowAttribute");
    DwmSetAttrFn fn = nullptr;
    std::memcpy(&fn, &proc, sizeof(fn));
    if (fn) {
        BOOL dark = TRUE;
        // DWMWA_USE_IMMERSIVE_DARK_MODE = 20 (Win10 2004+ / Win11), 19 (older Win10)
        if (FAILED(fn(hwnd, 20, &dark, sizeof(dark)))) {
            fn(hwnd, 19, &dark, sizeof(dark));
        }
    }
    FreeLibrary(dwm);
}

static bool RunProcessWaitW(const std::wstring& cmdline, const std::wstring& cwd, DWORD flags, DWORD* out_exit = nullptr) {
    STARTUPINFOW si{};
    si.cb = sizeof(si);
    PROCESS_INFORMATION pi{};
    std::vector<wchar_t> mutable_cmd(cmdline.begin(), cmdline.end());
    mutable_cmd.push_back(L'\0');
    BOOL ok = CreateProcessW(
        nullptr,
        mutable_cmd.data(),
        nullptr,
        nullptr,
        FALSE,
        flags,
        nullptr,
        cwd.empty() ? nullptr : cwd.c_str(),
        &si,
        &pi
    );
    if (!ok) return false;
    WaitForSingleObject(pi.hProcess, INFINITE);
    DWORD code = 1;
    GetExitCodeProcess(pi.hProcess, &code);
    CloseHandle(pi.hThread);
    CloseHandle(pi.hProcess);
    if (out_exit) *out_exit = code;
    return true;
}

static bool RunCmdWaitW(const std::wstring& inner, const std::wstring& cwd, DWORD flags, DWORD* out_exit = nullptr) {
    std::wstring cmdline = QuoteArgW(CmdExeW()) + L" /d /s /c \"" + inner + L"\"";
    return RunProcessWaitW(cmdline, cwd, flags, out_exit);
}

static void KillProcessTree(HANDLE hProc, DWORD pid) {
    std::wstring tk = SystemExePathW(L"taskkill.exe");
    if (FileExistsW(tk)) {
        DWORD ignore_rc = 0;
        std::wstring cmd = QuoteArgW(tk) + L" /T /F /PID " + std::to_wstring(pid);
        RunProcessWaitW(cmd, L"", CREATE_NO_WINDOW, &ignore_rc);
    }
    TerminateProcess(hProc, 1223);
}

static bool RunCmdPipedHiddenW(
    const std::wstring& inner,
    const std::wstring& cwd,
    const std::function<void(const std::string&)>& on_line,
    const std::atomic<bool>* cancel_flag,
    DWORD* out_exit
) {
    SECURITY_ATTRIBUTES sa{};
    sa.nLength = sizeof(sa);
    sa.bInheritHandle = TRUE;

    HANDLE hRead = nullptr;
    HANDLE hWrite = nullptr;
    if (!CreatePipe(&hRead, &hWrite, &sa, 0)) {
        return false;
    }
    SetHandleInformation(hRead, HANDLE_FLAG_INHERIT, 0);

    HANDLE hNullIn = CreateFileW(L"NUL", GENERIC_READ, FILE_SHARE_READ | FILE_SHARE_WRITE, &sa, OPEN_EXISTING, FILE_ATTRIBUTE_NORMAL, nullptr);

    STARTUPINFOW si{};
    si.cb = sizeof(si);
    si.dwFlags = STARTF_USESTDHANDLES | STARTF_USESHOWWINDOW;
    si.wShowWindow = SW_HIDE;
    si.hStdOutput = hWrite;
    si.hStdError = hWrite;
    si.hStdInput = (hNullIn != INVALID_HANDLE_VALUE) ? hNullIn : nullptr;

    std::wstring cmdline = QuoteArgW(CmdExeW()) + L" /d /s /c \"" + inner + L"\"";
    std::vector<wchar_t> mutable_cmd(cmdline.begin(), cmdline.end());
    mutable_cmd.push_back(L'\0');

    PROCESS_INFORMATION pi{};
    BOOL ok = CreateProcessW(
        nullptr,
        mutable_cmd.data(),
        nullptr,
        nullptr,
        TRUE,
        CREATE_NO_WINDOW,
        nullptr,
        cwd.empty() ? nullptr : cwd.c_str(),
        &si,
        &pi
    );

    CloseHandle(hWrite);
    if (hNullIn != INVALID_HANDLE_VALUE) CloseHandle(hNullIn);

    if (!ok) {
        CloseHandle(hRead);
        return false;
    }

    std::string pending;
    char buf[4096];
    bool cancelled = false;

    auto flush_lines = [&](bool flush_all) {
        size_t pos = 0;
        while (pos < pending.size()) {
            size_t nl = pending.find_first_of("\r\n", pos);
            if (nl == std::string::npos) break;
            std::string line = pending.substr(pos, nl - pos);
            while (nl < pending.size() && (pending[nl] == '\r' || pending[nl] == '\n')) ++nl;
            pos = nl;
            if (!line.empty() && on_line) on_line(line);
        }
        if (pos > 0) pending.erase(0, pos);
        if (flush_all && !pending.empty()) {
            if (on_line) on_line(pending);
            pending.clear();
        }
    };

    for (;;) {
        if (cancel_flag && cancel_flag->load() && !cancelled) {
            cancelled = true;
            KillProcessTree(pi.hProcess, pi.dwProcessId);
        }
        DWORD avail = 0;
        if (PeekNamedPipe(hRead, nullptr, 0, nullptr, &avail, nullptr) && avail > 0) {
            DWORD nr = 0;
            DWORD to_read = (avail > sizeof(buf)) ? static_cast<DWORD>(sizeof(buf)) : avail;
            if (ReadFile(hRead, buf, to_read, &nr, nullptr) && nr > 0) {
                pending.append(buf, nr);
                flush_lines(false);
                continue;
            }
        }
        DWORD wr = WaitForSingleObject(pi.hProcess, 30);
        if (wr == WAIT_OBJECT_0) {
            // Drain remaining buffered output
            for (;;) {
                avail = 0;
                if (!PeekNamedPipe(hRead, nullptr, 0, nullptr, &avail, nullptr) || avail == 0) break;
                DWORD nr = 0;
                DWORD to_read = (avail > sizeof(buf)) ? static_cast<DWORD>(sizeof(buf)) : avail;
                if (!ReadFile(hRead, buf, to_read, &nr, nullptr) || nr == 0) break;
                pending.append(buf, nr);
                flush_lines(false);
            }
            flush_lines(true);
            break;
        }
    }

    DWORD code = cancelled ? 1223u : 1u;
    if (!cancelled) GetExitCodeProcess(pi.hProcess, &code);
    CloseHandle(hRead);
    CloseHandle(pi.hThread);
    CloseHandle(pi.hProcess);
    if (out_exit) *out_exit = code;
    return true;
}

static bool CoreFilesPresentW(const std::wstring& app_dir) {
    return (FileExistsW(app_dir + L"\\opengacha.py") || FileExistsW(app_dir + L"\\openzenless.py")) &&
           FileExistsW(app_dir + L"\\opengacha\\__init__.py") &&
           FileExistsW(app_dir + L"\\openhkrpg\\__init__.py") &&
           FileExistsW(app_dir + L"\\run.bat") &&
           FileExistsW(app_dir + L"\\requirements.txt");
}

static void WriteMarkerW(const std::wstring& path, const char* content = "ok\n") {
    HANDLE hMark = CreateFileW(path.c_str(), GENERIC_WRITE, 0, nullptr, CREATE_ALWAYS, FILE_ATTRIBUTE_NORMAL, nullptr);
    if (hMark != INVALID_HANDLE_VALUE) {
        DWORD nw = 0;
        WriteFile(hMark, content, static_cast<DWORD>(std::strlen(content)), &nw, nullptr);
        CloseHandle(hMark);
    }
}

static std::wstring ReadLogTailW(const std::wstring& log_path, size_t max_bytes = 1800) {
    HANDLE h = CreateFileW(log_path.c_str(), GENERIC_READ, FILE_SHARE_READ | FILE_SHARE_WRITE, nullptr, OPEN_EXISTING, FILE_ATTRIBUTE_NORMAL, nullptr);
    if (h == INVALID_HANDLE_VALUE) return L"";
    LARGE_INTEGER sz{};
    if (!GetFileSizeEx(h, &sz) || sz.QuadPart <= 0) {
        CloseHandle(h);
        return L"";
    }
    DWORD to_read = static_cast<DWORD>(sz.QuadPart > static_cast<LONGLONG>(max_bytes) ? max_bytes : sz.QuadPart);
    LARGE_INTEGER seek{};
    seek.QuadPart = sz.QuadPart - to_read;
    SetFilePointerEx(h, seek, nullptr, FILE_BEGIN);
    std::string buf(to_read, '\0');
    DWORD nr = 0;
    BOOL ok = ReadFile(h, &buf[0], to_read, &nr, nullptr);
    CloseHandle(h);
    if (!ok || nr == 0) return L"";
    buf.resize(nr);
    return Utf8ToWide(buf);
}

static void LogLineW(const std::wstring& log_path, const std::string& line) {
    HANDLE h = CreateFileW(log_path.c_str(), FILE_APPEND_DATA, FILE_SHARE_READ | FILE_SHARE_WRITE, nullptr, OPEN_ALWAYS, FILE_ATTRIBUTE_NORMAL, nullptr);
    if (h == INVALID_HANDLE_VALUE) return;
    std::string msg = line + "\r\n";
    DWORD nw = 0;
    WriteFile(h, msg.data(), static_cast<DWORD>(msg.size()), &nw, nullptr);
    CloseHandle(h);
}

static std::string JsonEscape(const std::string& s) {
    std::string out;
    out.reserve(s.size() + 16);
    for (unsigned char c : s) {
        switch (c) {
            case '"': out += "\\\""; break;
            case '\\': out += "\\\\"; break;
            case '\b': out += "\\b"; break;
            case '\f': out += "\\f"; break;
            case '\n': out += "\\n"; break;
            case '\r': out += "\\r"; break;
            case '\t': out += "\\t"; break;
            default:
                if (c < 0x20) {
                    char buf[8];
                    std::snprintf(buf, sizeof(buf), "\\u%04x", c);
                    out += buf;
                } else {
                    out += static_cast<char>(c);
                }
        }
    }
    return out;
}

static void WriteLauncherCrashReportW(
    const std::wstring& data_dir,
    const std::wstring& app_ver,
    const std::wstring& title,
    const std::wstring& message,
    const std::wstring& details
) {
    std::wstring dir = data_dir + L"\\crash_reports";
    EnsureDirTreeW(dir);
    SYSTEMTIME st{};
    GetSystemTime(&st);
    wchar_t stamp[32];
    swprintf(stamp, 32, L"%04u%02u%02u_%02u%02u%02uZ", st.wYear, st.wMonth, st.wDay, st.wHour, st.wMinute, st.wSecond);
    wchar_t iso[32];
    swprintf(iso, 32, L"%04u-%02u-%02u %02u:%02u:%02u UTC", st.wYear, st.wMonth, st.wDay, st.wHour, st.wMinute, st.wSecond);
    std::wstring id = std::wstring(stamp) + L"_launcher" + std::to_wstring(GetCurrentProcessId());
    std::wstring md_path = dir + L"\\report_" + id + L".md";
    std::wstring json_path = dir + L"\\report_" + id + L".json";

    std::string id_u = WideToUtf8(id);
    std::string iso_u = WideToUtf8(iso);
    std::string title_u = WideToUtf8(title);
    std::string msg_u = WideToUtf8(message);
    std::string det_u = WideToUtf8(details);
    std::string ver_u = WideToUtf8(app_ver);
    std::string md_path_u = WideToUtf8(md_path);
    std::string json_path_u = WideToUtf8(json_path);

    std::string md =
        "## " + title_u + "\n\n"
        "**Context:** `launcher`  \n"
        "**Report ID:** `" + id_u + "`  \n"
        "**Timestamp (UTC):** `" + iso_u + "`\n\n"
        "### Summary\n\n```text\n" + msg_u + "\n```\n\n"
        "### Traceback / Details\n\n```text\n" + det_u + "\n```\n";

    std::string json =
        "{\n"
        "  \"id\": \"" + JsonEscape(id_u) + "\",\n"
        "  \"timestamp\": \"" + JsonEscape(iso_u) + "\",\n"
        "  \"fingerprint\": \"launcher0000\",\n"
        "  \"context\": \"launcher\",\n"
        "  \"title\": \"" + JsonEscape(title_u) + "\",\n"
        "  \"message\": \"" + JsonEscape(msg_u) + "\",\n"
        "  \"traceback\": \"" + JsonEscape(det_u) + "\",\n"
        "  \"diagnostics\": {\"app_version\": \"v" + JsonEscape(ver_u) + "\", \"platform\": \"Windows\", \"arch\": \"unknown\"},\n"
        "  \"breadcrumbs\": [],\n"
        "  \"deduplicated\": false,\n"
        "  \"md_path\": \"" + JsonEscape(md_path_u) + "\",\n"
        "  \"json_path\": \"" + JsonEscape(json_path_u) + "\",\n"
        "  \"markdown\": \"" + JsonEscape(md) + "\"\n"
        "}\n";

    HANDLE hMd = CreateFileW(md_path.c_str(), GENERIC_WRITE, 0, nullptr, CREATE_ALWAYS, FILE_ATTRIBUTE_NORMAL, nullptr);
    if (hMd != INVALID_HANDLE_VALUE) {
        DWORD nw = 0;
        WriteFile(hMd, md.data(), static_cast<DWORD>(md.size()), &nw, nullptr);
        CloseHandle(hMd);
    }
    HANDLE hJson = CreateFileW(json_path.c_str(), GENERIC_WRITE, 0, nullptr, CREATE_ALWAYS, FILE_ATTRIBUTE_NORMAL, nullptr);
    if (hJson != INVALID_HANDLE_VALUE) {
        DWORD nw = 0;
        WriteFile(hJson, json.data(), static_cast<DWORD>(json.size()), &nw, nullptr);
        CloseHandle(hJson);
    }
    LogLineW(data_dir + L"\\launch.log", "[launcher] Crash report saved: " + md_path_u);
}

static bool IsVmOrSoftwareDisplayW() {
    if (GetSystemMetrics(SM_REMOTESESSION) != 0) return true;
    static const wchar_t* const kVmTokens[] = {
        L"microsoft basic", L"basic display", L"basic render", L"standard vga", L"svga",
        L"vmware", L"virtualbox", L"vbox", L"qxl", L"virtio", L"parallels", L"hyper-v",
        L"hyperv", L"bochs", L"red hat", L"citrix", L"remote", L"rdp", L"llvmpipe",
        L"softpipe", L"swiftshader", L"qemu", L"kvm", L"xen", L"parsec", L"teamviewer",
        L"anydesk", L"splashtop", L"virtual display", L"indirect display"
    };
    static const wchar_t* const kHwGpuTokens[] = {
        L"nvidia", L"geforce", L"rtx", L"gtx", L"quadro", L"tesla",
        L"amd", L"radeon", L"intel(r)", L"intel iris", L"intel uhd", L"intel hd", L"intel arc"
    };
    bool saw_vm = false;
    bool saw_hw_gpu = false;
    DISPLAY_DEVICEW dd{};
    dd.cb = sizeof(dd);
    for (DWORD i = 0; EnumDisplayDevicesW(nullptr, i, &dd, 0); ++i) {
        if (!(dd.StateFlags & DISPLAY_DEVICE_ACTIVE)) continue;
        std::wstring s(dd.DeviceString);
        for (wchar_t& ch : s) {
            if (ch >= L'A' && ch <= L'Z') ch = static_cast<wchar_t>(ch + 32);
        }
        bool is_vm = false;
        for (const wchar_t* tok : kVmTokens) {
            if (s.find(tok) != std::wstring::npos) {
                is_vm = true;
                break;
            }
        }
        if (is_vm) {
            saw_vm = true;
        } else {
            for (const wchar_t* tok : kHwGpuTokens) {
                if (s.find(tok) != std::wstring::npos) {
                    saw_hw_gpu = true;
                    break;
                }
            }
        }
    }
    return saw_vm && !saw_hw_gpu;
}

static std::wstring FormatErrorHintW(DWORD code) {
    if (code == 0xC0000135u || code == 0xC000007Bu) {
        return L"\nHint: Missing Visual C++ 2015-2022 x64 Redistributable or corrupt DLLs.";
    }
    if (code == 0xC0000005u || code == 0xC0000409u) {
        return L"\nHint: Native crash (often GPU/OpenGL driver in VMs). Try launching with --safe-gl.";
    }
    return L"";
}

static bool ExtractZipArchiveW(const std::wstring& tmp_zip, const std::wstring& out_app_dir) {
    SetEnvironmentVariableW(L"OZ_ZIP", tmp_zip.c_str());
    SetEnvironmentVariableW(L"OZ_DST", out_app_dir.c_str());

    DWORD exit_code = 1;
    std::wstring tar_sys = SystemExePathW(L"tar.exe");
    std::wstring tar_bin = FileExistsW(tar_sys) ? QuoteArgW(tar_sys) : L"tar.exe";
    std::wstring tar_cmd = tar_bin + L" -xf " + QuoteArgW(tmp_zip) + L" -C " + QuoteArgW(out_app_dir);
    bool extracted = RunProcessWaitW(tar_cmd, out_app_dir, CREATE_NO_WINDOW, &exit_code) &&
                     exit_code == 0 && CoreFilesPresentW(out_app_dir);

    if (!extracted) {
        // Fallback 1: .NET ZipFile via env vars (no execution policy bypass flags)
        std::wstring ps_dotnet =
            QuoteArgW(PowerShellExeW()) + L" -NoProfile -Command "
            L"\"$ErrorActionPreference='Stop'; $ProgressPreference='SilentlyContinue'; "
            L"Add-Type -AssemblyName System.IO.Compression.FileSystem; "
            L"$z=[System.IO.Compression.ZipFile]::OpenRead($env:OZ_ZIP); "
            L"try { foreach($e in $z.Entries) { "
            L"$dest=[System.IO.Path]::GetFullPath([System.IO.Path]::Combine($env:OZ_DST, $e.FullName)); "
            L"$root=[System.IO.Path]::GetFullPath($env:OZ_DST).TrimEnd('\\') + '\\'; "
            L"if (-not $dest.StartsWith($root, [System.StringComparison]::OrdinalIgnoreCase)) { continue }; "
            L"if ([string]::IsNullOrEmpty($e.Name)) { [System.IO.Directory]::CreateDirectory($dest) | Out-Null; continue }; "
            L"[System.IO.Directory]::CreateDirectory([System.IO.Path]::GetDirectoryName($dest)) | Out-Null; "
            L"[System.IO.Compression.ZipFileExtensions]::ExtractToFile($e, $dest, $true) "
            L"} } finally { $z.Dispose() }\"";
        extracted = RunProcessWaitW(ps_dotnet, out_app_dir, CREATE_NO_WINDOW, &exit_code) &&
                    exit_code == 0 && CoreFilesPresentW(out_app_dir);
    }

    if (!extracted) {
        // Fallback 2: PowerShell Expand-Archive with -LiteralPath via env vars
        std::wstring ps_expand =
            QuoteArgW(PowerShellExeW()) + L" -NoProfile -Command "
            L"\"$ProgressPreference='SilentlyContinue'; "
            L"Expand-Archive -Force -LiteralPath $env:OZ_ZIP -DestinationPath $env:OZ_DST\"";
        extracted = RunProcessWaitW(ps_expand, out_app_dir, CREATE_NO_WINDOW, &exit_code) &&
                    exit_code == 0 && CoreFilesPresentW(out_app_dir);
    }

    SetEnvironmentVariableW(L"OZ_ZIP", nullptr);
    SetEnvironmentVariableW(L"OZ_DST", nullptr);
    return extracted;
}

static bool HasEmbeddedResourcePayload() {
    return FindResourceW(nullptr, MAKEINTRESOURCEW(kResPayloadZip), RT_RCDATA) != nullptr;
}

static std::wstring ReadEmbeddedVersionW() {
    HRSRC hVer = FindResourceW(nullptr, MAKEINTRESOURCEW(kResPayloadVer), RT_RCDATA);
    if (!hVer) return L"";
    DWORD sz = SizeofResource(nullptr, hVer);
    HGLOBAL hMem = LoadResource(nullptr, hVer);
    if (!hMem || sz == 0) return L"";
    const char* ptr = static_cast<const char*>(LockResource(hMem));
    if (!ptr) return L"";
    std::string raw(ptr, strnlen(ptr, sz));
    while (!raw.empty() && (raw.back() == '\r' || raw.back() == '\n' || raw.back() == ' ')) raw.pop_back();
    return Utf8ToWide(raw);
}

static bool PeekVersionFromPayload(const std::wstring& exe_path, std::wstring& out_ver) {
    out_ver = ReadEmbeddedVersionW();
    if (!out_ver.empty()) return true;

    HANDLE hIn = CreateFileW(exe_path.c_str(), GENERIC_READ, FILE_SHARE_READ, nullptr, OPEN_EXISTING, FILE_ATTRIBUTE_NORMAL, nullptr);
    if (hIn == INVALID_HANDLE_VALUE) return false;
    LARGE_INTEGER fsize{};
    if (!GetFileSizeEx(hIn, &fsize) || fsize.QuadPart < static_cast<LONGLONG>(sizeof(PayloadFooter))) {
        CloseHandle(hIn);
        return false;
    }

    // Account for Authenticode certificate table (IMAGE_DIRECTORY_ENTRY_SECURITY) at EOF.
    LONGLONG payload_end = fsize.QuadPart;
    IMAGE_DOS_HEADER dos{};
    DWORD nr = 0;
    if (ReadFile(hIn, &dos, sizeof(dos), &nr, nullptr) && nr == sizeof(dos) && dos.e_magic == IMAGE_DOS_SIGNATURE) {
        LARGE_INTEGER nt_pos{};
        nt_pos.QuadPart = dos.e_lfanew;
        DWORD pe_sig = 0;
        IMAGE_FILE_HEADER fh{};
        if (SetFilePointerEx(hIn, nt_pos, nullptr, FILE_BEGIN) &&
            ReadFile(hIn, &pe_sig, sizeof(pe_sig), &nr, nullptr) && nr == sizeof(pe_sig) &&
            pe_sig == IMAGE_NT_SIGNATURE &&
            ReadFile(hIn, &fh, sizeof(fh), &nr, nullptr) && nr == sizeof(fh)) {
            WORD opt_magic = 0;
            if (ReadFile(hIn, &opt_magic, sizeof(opt_magic), &nr, nullptr) && nr == sizeof(opt_magic)) {
                LARGE_INTEGER back{};
                back.QuadPart = -static_cast<LONGLONG>(sizeof(opt_magic));
                SetFilePointerEx(hIn, back, nullptr, FILE_CURRENT);
                IMAGE_DATA_DIRECTORY sec_dir{};
                if (opt_magic == IMAGE_NT_OPTIONAL_HDR64_MAGIC) {
                    IMAGE_OPTIONAL_HEADER64 oh{};
                    if (ReadFile(hIn, &oh, sizeof(oh), &nr, nullptr) && nr == sizeof(oh)) {
                        sec_dir = oh.DataDirectory[IMAGE_DIRECTORY_ENTRY_SECURITY];
                    }
                } else if (opt_magic == IMAGE_NT_OPTIONAL_HDR32_MAGIC) {
                    IMAGE_OPTIONAL_HEADER32 oh{};
                    if (ReadFile(hIn, &oh, sizeof(oh), &nr, nullptr) && nr == sizeof(oh)) {
                        sec_dir = oh.DataDirectory[IMAGE_DIRECTORY_ENTRY_SECURITY];
                    }
                }
                if (sec_dir.VirtualAddress > 0 && sec_dir.Size > 0 &&
                    static_cast<LONGLONG>(sec_dir.VirtualAddress) < fsize.QuadPart) {
                    payload_end = static_cast<LONGLONG>(sec_dir.VirtualAddress);
                }
            }
        }
    }

    if (payload_end < static_cast<LONGLONG>(sizeof(PayloadFooter))) {
        CloseHandle(hIn);
        return false;
    }
    LARGE_INTEGER seek_pos{};
    seek_pos.QuadPart = payload_end - static_cast<LONGLONG>(sizeof(PayloadFooter));
    PayloadFooter footer{};
    if (SetFilePointerEx(hIn, seek_pos, nullptr, FILE_BEGIN) &&
        ReadFile(hIn, &footer, sizeof(footer), &nr, nullptr) &&
        nr == sizeof(footer) &&
        std::memcmp(footer.magic, kMagic, sizeof(kMagic)) == 0) {
        std::string ver_ascii(footer.version, strnlen(footer.version, sizeof(footer.version)));
        out_ver = Utf8ToWide(ver_ascii.empty() ? "dev" : ver_ascii);
        CloseHandle(hIn);
        return true;
    }
    CloseHandle(hIn);
    return false;
}

static bool IsPayloadReadyW(const std::wstring& app_base_dir, const std::wstring& app_ver, std::wstring& out_app_dir) {
    if (app_ver.empty()) return false;
    out_app_dir = app_base_dir + L"\\app\\" + app_ver;
    std::wstring ok_marker = out_app_dir + L"\\.oz_extracted_ok";
    std::wstring legacy_marker = out_app_dir + L"\\.ready";
    return (FileExistsW(ok_marker) || FileExistsW(legacy_marker)) && CoreFilesPresentW(out_app_dir);
}

static bool ExtractResourcePayloadW(
    const std::wstring& app_base_dir,
    bool force_repair,
    std::wstring& out_app_dir,
    std::wstring& out_version
) {
    HRSRC hZip = FindResourceW(nullptr, MAKEINTRESOURCEW(kResPayloadZip), RT_RCDATA);
    if (!hZip) return false;
    DWORD zip_size = SizeofResource(nullptr, hZip);
    HGLOBAL hMem = LoadResource(nullptr, hZip);
    if (!hMem || zip_size == 0) return false;
    const void* zip_data = LockResource(hMem);
    if (!zip_data) return false;

    std::wstring ver = ReadEmbeddedVersionW();
    if (ver.empty()) ver = L"dev";
    out_version = ver;
    out_app_dir = app_base_dir + L"\\app\\" + out_version;
    std::wstring legacy_marker = out_app_dir + L"\\.ready";
    std::wstring ok_marker = out_app_dir + L"\\.oz_extracted_ok";
    if (!force_repair && (FileExistsW(ok_marker) || FileExistsW(legacy_marker)) && CoreFilesPresentW(out_app_dir)) {
        return true;
    }
    if (force_repair) {
        DeleteFileW(ok_marker.c_str());
        DeleteFileW(legacy_marker.c_str());
    }
    EnsureDirTreeW(out_app_dir);

    std::wstring temp_dir = GetEnvW(L"TEMP");
    if (temp_dir.empty()) temp_dir = app_base_dir;
    std::wstring tmp_zip = temp_dir + L"\\og_payload_" + std::to_wstring(GetCurrentProcessId()) + L".zip";

    HANDLE hOut = CreateFileW(tmp_zip.c_str(), GENERIC_WRITE, 0, nullptr, CREATE_ALWAYS, FILE_ATTRIBUTE_NORMAL, nullptr);
    if (hOut == INVALID_HANDLE_VALUE) return false;
    const char* cur = static_cast<const char*>(zip_data);
    DWORD rem = zip_size;
    bool write_ok = true;
    while (rem > 0) {
        DWORD chunk = (rem > 262144u) ? 262144u : rem;
        DWORD nw = 0;
        if (!WriteFile(hOut, cur, chunk, &nw, nullptr) || nw != chunk) {
            write_ok = false;
            break;
        }
        cur += nw;
        rem -= nw;
    }
    CloseHandle(hOut);
    if (!write_ok) {
        DeleteFileW(tmp_zip.c_str());
        return false;
    }
    bool extracted = ExtractZipArchiveW(tmp_zip, out_app_dir);
    DeleteFileW(tmp_zip.c_str());
    if (!extracted) return false;

    WriteMarkerW(ok_marker, "ok\n");
    WriteMarkerW(legacy_marker, "ok\n");
    return true;
}

static bool ReadFooterAndExtractZip(
    const std::wstring& exe_path,
    const std::wstring& app_base_dir,
    bool force_repair,
    std::wstring& out_app_dir,
    std::wstring& out_version
) {
    // Prefer Authenticode-safe RT_RCDATA resource payload when embedded.
    if (HasEmbeddedResourcePayload()) {
        return ExtractResourcePayloadW(app_base_dir, force_repair, out_app_dir, out_version);
    }

    HANDLE hIn = CreateFileW(exe_path.c_str(), GENERIC_READ, FILE_SHARE_READ, nullptr, OPEN_EXISTING, FILE_ATTRIBUTE_NORMAL, nullptr);
    if (hIn == INVALID_HANDLE_VALUE) return false;

    LARGE_INTEGER fsize{};
    if (!GetFileSizeEx(hIn, &fsize) || fsize.QuadPart < static_cast<LONGLONG>(sizeof(PayloadFooter))) {
        CloseHandle(hIn);
        return false;
    }

    // Account for Authenticode certificate table (IMAGE_DIRECTORY_ENTRY_SECURITY) at EOF.
    LONGLONG payload_end = fsize.QuadPart;
    IMAGE_DOS_HEADER dos{};
    DWORD nread = 0;
    if (ReadFile(hIn, &dos, sizeof(dos), &nread, nullptr) && nread == sizeof(dos) && dos.e_magic == IMAGE_DOS_SIGNATURE) {
        LARGE_INTEGER nt_pos{};
        nt_pos.QuadPart = dos.e_lfanew;
        DWORD pe_sig = 0;
        IMAGE_FILE_HEADER fh{};
        if (SetFilePointerEx(hIn, nt_pos, nullptr, FILE_BEGIN) &&
            ReadFile(hIn, &pe_sig, sizeof(pe_sig), &nread, nullptr) && nread == sizeof(pe_sig) &&
            pe_sig == IMAGE_NT_SIGNATURE &&
            ReadFile(hIn, &fh, sizeof(fh), &nread, nullptr) && nread == sizeof(fh)) {
            WORD opt_magic = 0;
            if (ReadFile(hIn, &opt_magic, sizeof(opt_magic), &nread, nullptr) && nread == sizeof(opt_magic)) {
                LARGE_INTEGER back{};
                back.QuadPart = -static_cast<LONGLONG>(sizeof(opt_magic));
                SetFilePointerEx(hIn, back, nullptr, FILE_CURRENT);
                IMAGE_DATA_DIRECTORY sec_dir{};
                if (opt_magic == IMAGE_NT_OPTIONAL_HDR64_MAGIC) {
                    IMAGE_OPTIONAL_HEADER64 oh{};
                    if (ReadFile(hIn, &oh, sizeof(oh), &nread, nullptr) && nread == sizeof(oh)) {
                        sec_dir = oh.DataDirectory[IMAGE_DIRECTORY_ENTRY_SECURITY];
                    }
                } else if (opt_magic == IMAGE_NT_OPTIONAL_HDR32_MAGIC) {
                    IMAGE_OPTIONAL_HEADER32 oh{};
                    if (ReadFile(hIn, &oh, sizeof(oh), &nread, nullptr) && nread == sizeof(oh)) {
                        sec_dir = oh.DataDirectory[IMAGE_DIRECTORY_ENTRY_SECURITY];
                    }
                }
                if (sec_dir.VirtualAddress > 0 && sec_dir.Size > 0 &&
                    static_cast<LONGLONG>(sec_dir.VirtualAddress) < fsize.QuadPart) {
                    payload_end = static_cast<LONGLONG>(sec_dir.VirtualAddress);
                }
            }
        }
    }

    if (payload_end < static_cast<LONGLONG>(sizeof(PayloadFooter))) {
        CloseHandle(hIn);
        return false;
    }

    LARGE_INTEGER seek_pos{};
    seek_pos.QuadPart = payload_end - static_cast<LONGLONG>(sizeof(PayloadFooter));
    PayloadFooter footer{};
    if (!SetFilePointerEx(hIn, seek_pos, nullptr, FILE_BEGIN) ||
        !ReadFile(hIn, &footer, sizeof(footer), &nread, nullptr) ||
        nread != sizeof(footer) ||
        std::memcmp(footer.magic, kMagic, sizeof(kMagic)) != 0) {
        CloseHandle(hIn);
        return false;
    }

    std::string ver_ascii(footer.version, strnlen(footer.version, sizeof(footer.version)));
    if (ver_ascii.empty()) ver_ascii = "dev";
    out_version = Utf8ToWide(ver_ascii);

    out_app_dir = app_base_dir + L"\\app\\" + out_version;
    std::wstring legacy_marker = out_app_dir + L"\\.ready";
    std::wstring ok_marker = out_app_dir + L"\\.oz_extracted_ok";
    if (!force_repair && (FileExistsW(ok_marker) || FileExistsW(legacy_marker)) && CoreFilesPresentW(out_app_dir)) {
        CloseHandle(hIn);
        return true;
    }
    if (force_repair) {
        DeleteFileW(ok_marker.c_str());
        DeleteFileW(legacy_marker.c_str());
    }
    EnsureDirTreeW(out_app_dir);

    std::wstring temp_dir = GetEnvW(L"TEMP");
    if (temp_dir.empty()) temp_dir = app_base_dir;
    std::wstring tmp_zip = temp_dir + L"\\og_payload_" + std::to_wstring(GetCurrentProcessId()) + L".zip";

    HANDLE hOut = CreateFileW(tmp_zip.c_str(), GENERIC_WRITE, 0, nullptr, CREATE_ALWAYS, FILE_ATTRIBUTE_NORMAL, nullptr);
    if (hOut == INVALID_HANDLE_VALUE) {
        CloseHandle(hIn);
        return false;
    }

    LARGE_INTEGER p_off{};
    p_off.QuadPart = static_cast<LONGLONG>(footer.offset);
    if (!SetFilePointerEx(hIn, p_off, nullptr, FILE_BEGIN)) {
        CloseHandle(hOut);
        CloseHandle(hIn);
        DeleteFileW(tmp_zip.c_str());
        return false;
    }

    std::vector<char> buf(262144);
    uint64_t remaining = footer.size;
    bool copy_ok = true;
    while (remaining > 0) {
        DWORD to_read = static_cast<DWORD>(remaining > buf.size() ? buf.size() : remaining);
        DWORD nr = 0;
        if (!ReadFile(hIn, buf.data(), to_read, &nr, nullptr) || nr == 0) {
            copy_ok = false;
            break;
        }
        DWORD nw = 0;
        if (!WriteFile(hOut, buf.data(), nr, &nw, nullptr) || nw != nr) {
            copy_ok = false;
            break;
        }
        remaining -= nr;
    }
    CloseHandle(hOut);
    CloseHandle(hIn);
    if (!copy_ok) {
        DeleteFileW(tmp_zip.c_str());
        return false;
    }

    bool extracted = ExtractZipArchiveW(tmp_zip, out_app_dir);
    DeleteFileW(tmp_zip.c_str());
    if (!extracted) return false;

    WriteMarkerW(ok_marker, "ok\n");
    WriteMarkerW(legacy_marker, "ok\n");
    return true;
}

static bool ProbeVenvHealthW(const std::wstring& venv_py, const std::wstring& app_dir) {
    if (!FileExistsW(venv_py)) return false;
    std::wstring probe_cmd =
        QuoteArgW(venv_py) +
        L" -c \"import sys, PySide6, PIL, numpy, OpenGL, pygltflib; __import__('zstandard') if sys.version_info < (3, 14) else __import__('compression.zstd')\"";
    DWORD exit_code = 1;
    return RunProcessWaitW(probe_cmd, app_dir, CREATE_NO_WINDOW, &exit_code) && exit_code == 0;
}

static bool IsEqI(const std::wstring& a, const wchar_t* b) {
    return _wcsicmp(a.c_str(), b) == 0;
}

static bool LaunchGuiAndCheckStartupW(
    const std::wstring& exe,
    const std::wstring& main_py,
    const std::wstring& app_dir,
    const std::wstring& launch_log,
    bool hidden,
    bool& out_crashed_fast,
    DWORD& out_exit_code
) {
    out_crashed_fast = false;
    out_exit_code = 0;
    SECURITY_ATTRIBUTES sa{};
    sa.nLength = sizeof(sa);
    sa.bInheritHandle = TRUE;
    HANDLE hLog = CreateFileW(
        launch_log.c_str(),
        FILE_APPEND_DATA,
        FILE_SHARE_READ | FILE_SHARE_WRITE,
        &sa,
        OPEN_ALWAYS,
        FILE_ATTRIBUTE_NORMAL,
        nullptr
    );

    STARTUPINFOW si{};
    si.cb = sizeof(si);
    BOOL inherit_handles = FALSE;
    if (hLog != INVALID_HANDLE_VALUE) {
        si.dwFlags |= STARTF_USESTDHANDLES;
        si.hStdOutput = hLog;
        si.hStdError = hLog;
        si.hStdInput = GetStdHandle(STD_INPUT_HANDLE);
        inherit_handles = TRUE;
    }

    PROCESS_INFORMATION pi{};
    std::wstring gui_cmd = QuoteArgW(exe) + L" " + QuoteArgW(main_py) + L" gui";
    std::vector<wchar_t> mutable_cmd(gui_cmd.begin(), gui_cmd.end());
    mutable_cmd.push_back(L'\0');
    DWORD flags = hidden ? CREATE_NO_WINDOW : 0;
    BOOL ok = CreateProcessW(nullptr, mutable_cmd.data(), nullptr, nullptr, inherit_handles, flags, nullptr, app_dir.c_str(), &si, &pi);
    if (hLog != INVALID_HANDLE_VALUE) CloseHandle(hLog);
    if (!ok) return false;
    DWORD wait_res = WaitForSingleObject(pi.hProcess, 4000);
    if (wait_res == WAIT_OBJECT_0) {
        DWORD code = 0;
        GetExitCodeProcess(pi.hProcess, &code);
        CloseHandle(pi.hThread);
        CloseHandle(pi.hProcess);
        out_exit_code = code;
        out_crashed_fast = (code != 0);
        return !out_crashed_fast;
    }
    CloseHandle(pi.hThread);
    CloseHandle(pi.hProcess);
    return true;
}

// ---------------------------------------------------------------------------
// Native Endfield Win32 Setup Window (zero terminal on first run!)
// ---------------------------------------------------------------------------
struct SetupContext {
    std::wstring exe_path;
    std::wstring data_dir;
    std::wstring launch_log;
    std::wstring setup_log;
    std::wstring app_dir;
    std::wstring app_ver;
    std::wstring venv_dir;
    std::wstring venv_py;
    std::wstring venv_pyw;
    std::wstring venv_ready_marker;
    bool flag_repair = false;
    bool payload_ok = false;
    bool venv_ok = false;
    bool cancelled = false;
    DWORD setup_rc = 0;
    std::wstring error_msg;
    std::atomic<bool> cancel_flag{false};
    HWND hwnd = nullptr;
};

class SetupWindow {
public:
    explicit SetupWindow(SetupContext* ctx) : ctx_(ctx) {}

    bool Run() {
        WNDCLASSEXW wc{};
        wc.cbSize = sizeof(wc);
        wc.lpfnWndProc = &SetupWindow::WndProc;
        wc.hInstance = GetModuleHandleW(nullptr);
        wc.hCursor = LoadCursorW(nullptr, IDC_ARROW);
        wc.hIcon = LoadIconW(wc.hInstance, MAKEINTRESOURCEW(1));
        wc.hIconSm = wc.hIcon;
        wc.lpszClassName = L"OpenGachaEndfieldSetup";
        RegisterClassExW(&wc);

        int scr_w = GetSystemMetrics(SM_CXSCREEN);
        int scr_h = GetSystemMetrics(SM_CYSCREEN);
        RECT rc{0, 0, kWinW, kWinHCompact};
        DWORD style = WS_OVERLAPPED | WS_CAPTION | WS_SYSMENU | WS_MINIMIZEBOX;
        AdjustWindowRectEx(&rc, style, FALSE, 0);
        int win_w = rc.right - rc.left;
        int win_h = rc.bottom - rc.top;
        int x = (scr_w - win_w) / 2;
        int y = (scr_h - win_h) / 2;

        hwnd_ = CreateWindowExW(
            0,
            wc.lpszClassName,
            L"OpenGacha — First-Run Setup",
            style,
            x, y, win_w, win_h,
            nullptr, nullptr, wc.hInstance, this
        );
        if (!hwnd_) return false;
        ctx_->hwnd = hwnd_;
        EnableDarkTitleBar(hwnd_);

        bg_log_brush_ = CreateSolidBrush(RGB(9, 9, 11));
        font_hdr_ = CreateFontW(-11, 0, 0, 0, FW_BOLD, FALSE, FALSE, FALSE, DEFAULT_CHARSET, 0, 0, CLEARTYPE_QUALITY, FIXED_PITCH, L"Consolas");
        font_phase_ = CreateFontW(-16, 0, 0, 0, FW_BOLD, FALSE, FALSE, FALSE, DEFAULT_CHARSET, 0, 0, CLEARTYPE_QUALITY, DEFAULT_PITCH, L"Segoe UI");
        font_body_ = CreateFontW(-12, 0, 0, 0, FW_NORMAL, FALSE, FALSE, FALSE, DEFAULT_CHARSET, 0, 0, CLEARTYPE_QUALITY, DEFAULT_PITCH, L"Segoe UI");
        font_mono_ = CreateFontW(-11, 0, 0, 0, FW_NORMAL, FALSE, FALSE, FALSE, DEFAULT_CHARSET, 0, 0, CLEARTYPE_QUALITY, FIXED_PITCH, L"Consolas");

        btn_log_ = CreateWindowExW(0, L"BUTTON", L"Show Log", WS_CHILD | WS_VISIBLE | BS_PUSHBUTTON,
                                   22, 198, 96, 30, hwnd_, reinterpret_cast<HMENU>(static_cast<INT_PTR>(kCtrlBtnLog)), wc.hInstance, nullptr);
        btn_cancel_ = CreateWindowExW(0, L"BUTTON", L"Cancel", WS_CHILD | WS_VISIBLE | BS_PUSHBUTTON,
                                      kWinW - 118, 198, 96, 30, hwnd_, reinterpret_cast<HMENU>(static_cast<INT_PTR>(kCtrlBtnCancel)), wc.hInstance, nullptr);
        edit_log_ = CreateWindowExW(WS_EX_CLIENTEDGE, L"EDIT", L"", WS_CHILD | WS_VSCROLL | ES_MULTILINE | ES_READONLY | ES_AUTOVSCROLL,
                                    22, 242, kWinW - 44, 152, hwnd_, reinterpret_cast<HMENU>(static_cast<INT_PTR>(kCtrlEditLog)), wc.hInstance, nullptr);
        SendMessageW(btn_log_, WM_SETFONT, reinterpret_cast<WPARAM>(font_body_), TRUE);
        SendMessageW(btn_cancel_, WM_SETFONT, reinterpret_cast<WPARAM>(font_body_), TRUE);
        SendMessageW(edit_log_, WM_SETFONT, reinterpret_cast<WPARAM>(font_mono_), TRUE);

        ShowWindow(hwnd_, SW_SHOW);
        UpdateWindow(hwnd_);

        worker_ = CreateThread(nullptr, 0, &SetupWindow::WorkerProc, ctx_, 0, nullptr);
        if (!worker_) {
            ctx_->error_msg = L"Failed to start setup worker thread.";
            DestroyWindow(hwnd_);
            CleanupGdi();
            return false;
        }

        MSG msg{};
        while (GetMessageW(&msg, nullptr, 0, 0) > 0) {
            TranslateMessage(&msg);
            DispatchMessageW(&msg);
        }

        WaitForSingleObject(worker_, 5000);
        CloseHandle(worker_);
        worker_ = nullptr;
        CleanupGdi();
        return ctx_->payload_ok && ctx_->venv_ok && !ctx_->cancelled;
    }

private:
    SetupContext* ctx_;
    HWND hwnd_ = nullptr;
    HWND btn_log_ = nullptr;
    HWND btn_cancel_ = nullptr;
    HWND edit_log_ = nullptr;
    HANDLE worker_ = nullptr;
    HBRUSH bg_log_brush_ = nullptr;
    HFONT font_hdr_ = nullptr;
    HFONT font_phase_ = nullptr;
    HFONT font_body_ = nullptr;
    HFONT font_mono_ = nullptr;
    bool expanded_ = false;
    int pct_ = 5;
    std::wstring phase_ = L"PREPARING OPENGACHA";
    std::wstring detail_ = L"Initializing local runtime workspace...";

    void CleanupGdi() {
        if (bg_log_brush_) { DeleteObject(bg_log_brush_); bg_log_brush_ = nullptr; }
        if (font_hdr_) { DeleteObject(font_hdr_); font_hdr_ = nullptr; }
        if (font_phase_) { DeleteObject(font_phase_); font_phase_ = nullptr; }
        if (font_body_) { DeleteObject(font_body_); font_body_ = nullptr; }
        if (font_mono_) { DeleteObject(font_mono_); font_mono_ = nullptr; }
    }

    static void PostProgress(HWND hwnd, int pct, const std::wstring& phase, const std::wstring& detail) {
        if (!hwnd) return;
        auto* p = new ProgressMsg{pct, phase, detail};
        PostMessageW(hwnd, WM_SETUP_PROGRESS, 0, reinterpret_cast<LPARAM>(p));
    }

    static void PostLog(HWND hwnd, const std::string& line) {
        if (!hwnd) return;
        auto* w = new std::wstring(Utf8ToWide(line) + L"\r\n");
        PostMessageW(hwnd, WM_SETUP_LOG, 0, reinterpret_cast<LPARAM>(w));
    }

    static DWORD WINAPI WorkerProc(LPVOID param) {
        auto* ctx = static_cast<SetupContext*>(param);
        HWND hwnd = ctx->hwnd;

        size_t sl_inst = ctx->exe_path.find_last_of(L"\\/");
        std::wstring parent_dir = (sl_inst != std::wstring::npos) ? ctx->exe_path.substr(0, sl_inst) : L".";
        if (CoreFilesPresentW(parent_dir)) {
            ctx->app_dir = parent_dir;
            std::wstring emb_ver = ReadEmbeddedVersionW();
            ctx->app_ver = emb_ver.empty() ? L"dev" : emb_ver;
            ctx->payload_ok = true;
            PostProgress(hwnd, 18, L"VERIFYING APPLICATION FILES", L"Using installed OpenGacha directory...");
            LogLineW(ctx->launch_log, "[launcher] Using installed directory inside SetupWindow: " + WideToUtf8(ctx->app_dir));
        } else {
            PostProgress(hwnd, 10, L"EXTRACTING APPLICATION PAYLOAD", L"Unpacking OpenGacha runtime files...");
            LogLineW(ctx->launch_log, "[launcher] Extracting payload inside SetupWindow...");
            ctx->payload_ok = ReadFooterAndExtractZip(ctx->exe_path, ctx->data_dir, ctx->flag_repair, ctx->app_dir, ctx->app_ver);
            if (!ctx->payload_ok) {
                ctx->error_msg = L"Failed to extract embedded OpenGacha runtime payload.";
                PostMessageW(hwnd, WM_SETUP_DONE, 0, 0);
                return 1;
            }
        }
        PostLog(hwnd, "[launcher] Payload ready at " + WideToUtf8(ctx->app_dir));

        ctx->venv_dir = ctx->data_dir + L"\\venv";
        ctx->venv_py = ctx->venv_dir + L"\\Scripts\\python.exe";
        ctx->venv_pyw = ctx->venv_dir + L"\\Scripts\\pythonw.exe";
        ctx->venv_ready_marker = ctx->venv_dir + L"\\.oz_ready_" + ctx->app_ver;
        if (ctx->flag_repair) {
            DeleteFileW(ctx->venv_ready_marker.c_str());
        }

        if (ctx->cancel_flag.load()) {
            ctx->cancelled = true;
            PostMessageW(hwnd, WM_SETUP_DONE, 0, 0);
            return 1;
        }

        // Check if venv is already healthy before downloading anything.
        PostProgress(hwnd, 24, L"VERIFYING PYTHON RUNTIME", L"Checking installed GUI dependencies...");
        bool ok_now = !ctx->flag_repair && FileExistsW(ctx->venv_py) && FileExistsW(ctx->venv_pyw) &&
                      (FileExistsW(ctx->venv_ready_marker) || ProbeVenvHealthW(ctx->venv_py, ctx->app_dir));
        if (ok_now) {
            EnsureDirTreeW(ctx->venv_dir);
            WriteMarkerW(ctx->venv_ready_marker, "ok\n");
            ctx->venv_ok = true;
            PostProgress(hwnd, 100, L"READY", L"Launching OpenGacha...");
            PostMessageW(hwnd, WM_SETUP_DONE, 1, 0);
            return 0;
        }

        PostProgress(hwnd, 32, L"INSTALLING PYTHON & GUI LIBRARIES", L"First run downloads ~250-300 MB. No terminal needed.");
        LogLineW(ctx->launch_log, "[launcher] Running hidden first-time setup via run.bat...");

        int cur_pct = 32;
        std::wstring run_bat = ctx->app_dir + L"\\run.bat";
        std::wstring inner = QuoteArgW(run_bat) +
                             (ctx->flag_repair ? L" --repair --setup-only --no-pause" : L" --setup-only --no-pause");

        DWORD rc = 1;
        auto on_line = [&](const std::string& line) {
            LogLineW(ctx->setup_log, line);
            PostLog(hwnd, line);
            if (line.find("[OpenGacha 1/3]") != std::string::npos) {
                cur_pct = 36;
                PostProgress(hwnd, cur_pct, L"STEP 1/3 — RUNTIME CHECK", Utf8ToWide(line));
            } else if (line.find("[OpenGacha 2/3]") != std::string::npos) {
                cur_pct = 52;
                PostProgress(hwnd, cur_pct, L"STEP 2/3 — CREATING VIRTUALENV", Utf8ToWide(line));
            } else if (line.find("[OpenGacha 3/3]") != std::string::npos) {
                cur_pct = 70;
                PostProgress(hwnd, cur_pct, L"STEP 3/3 — INSTALLING PYSIDE6 & LIBS", L"Downloading & installing GUI packages (1-3 min)...");
            } else if (cur_pct < 92 && (line.find("Downloading") != std::string::npos || line.find("Installing") != std::string::npos)) {
                cur_pct += 2;
                PostProgress(hwnd, cur_pct, L"STEP 3/3 — INSTALLING PYSIDE6 & LIBS", Utf8ToWide(line.substr(0, 88)));
            }
        };

        RunCmdPipedHiddenW(inner, ctx->app_dir, on_line, &ctx->cancel_flag, &rc);
        ctx->setup_rc = rc;
        if (ctx->cancel_flag.load()) {
            ctx->cancelled = true;
            PostMessageW(hwnd, WM_SETUP_DONE, 0, 0);
            return 1;
        }
        if (rc == 0 && ProbeVenvHealthW(ctx->venv_py, ctx->app_dir)) {
            EnsureDirTreeW(ctx->venv_dir);
            WriteMarkerW(ctx->venv_ready_marker, "ok\n");
            ctx->venv_ok = true;
            PostProgress(hwnd, 100, L"SETUP COMPLETE", L"Launching OpenGacha...");
            PostMessageW(hwnd, WM_SETUP_DONE, 1, 0);
            return 0;
        }

        ctx->error_msg = L"Environment setup failed (exit code " + std::to_wstring(rc) + L").";
        PostMessageW(hwnd, WM_SETUP_DONE, 0, 0);
        return 1;
    }

    void AppendLog(const std::wstring& txt) {
        if (!edit_log_) return;
        int len = GetWindowTextLengthW(edit_log_);
        if (len > 48000) {
            SetWindowTextW(edit_log_, L"");
            len = 0;
        }
        SendMessageW(edit_log_, EM_SETSEL, len, len);
        SendMessageW(edit_log_, EM_REPLACESEL, FALSE, reinterpret_cast<LPARAM>(txt.c_str()));
        SendMessageW(edit_log_, EM_SCROLLCARET, 0, 0);
    }

    void ToggleLog() {
        expanded_ = !expanded_;
        int target_h = expanded_ ? kWinHExpanded : kWinHCompact;
        SetWindowTextW(btn_log_, expanded_ ? L"Hide Log" : L"Show Log");
        ShowWindow(edit_log_, expanded_ ? SW_SHOW : SW_HIDE);
        RECT rc{0, 0, kWinW, target_h};
        DWORD style = static_cast<DWORD>(GetWindowLongPtrW(hwnd_, GWL_STYLE));
        AdjustWindowRectEx(&rc, style, FALSE, 0);
        SetWindowPos(hwnd_, nullptr, 0, 0, rc.right - rc.left, rc.bottom - rc.top, SWP_NOMOVE | SWP_NOZORDER);
        InvalidateRect(hwnd_, nullptr, FALSE);
    }

    void Paint(HDC target_dc) {
        RECT client{};
        GetClientRect(hwnd_, &client);
        int w = client.right;
        int h = client.bottom;
        if (w <= 0 || h <= 0) return;

        HDC dc = CreateCompatibleDC(target_dc);
        HBITMAP bmp = CreateCompatibleBitmap(target_dc, w, h);
        HGDIOBJ old_bmp = SelectObject(dc, bmp);

        // Carbon chassis (#0d0d0f)
        HBRUSH bg_canvas = CreateSolidBrush(RGB(13, 13, 15));
        FillRect(dc, &client, bg_canvas);
        DeleteObject(bg_canvas);

        // Top header band (#141417)
        RECT hdr_rc{0, 4, w, 46};
        HBRUSH bg_hdr = CreateSolidBrush(RGB(20, 20, 23));
        FillRect(dc, &hdr_rc, bg_hdr);
        DeleteObject(bg_hdr);

        // Diagonal Endfield caution strip (4px, #f5d800 / #0d0d0f)
        HBRUSH br_yellow = CreateSolidBrush(RGB(245, 216, 0));
        HPEN pen_null = CreatePen(PS_NULL, 0, 0);
        HGDIOBJ old_pen = SelectObject(dc, pen_null);
        HGDIOBJ old_br = SelectObject(dc, br_yellow);
        for (int x = -8; x < w + 8; x += 18) {
            POINT pts[4] = {{x, 4}, {x + 8, 4}, {x + 12, 0}, {x + 4, 0}};
            Polygon(dc, pts, 4);
        }
        SelectObject(dc, old_br);
        SelectObject(dc, old_pen);
        DeleteObject(pen_null);

        // Hairline divider under header
        HPEN pen_border = CreatePen(PS_SOLID, 1, RGB(41, 41, 48));
        old_pen = SelectObject(dc, pen_border);
        MoveToEx(dc, 0, 46, nullptr);
        LineTo(dc, w, 46);
        SelectObject(dc, old_pen);

        // Header text
        SetBkMode(dc, TRANSPARENT);
        HGDIOBJ old_font = SelectObject(dc, font_hdr_);
        RECT idx_box{22, 16, 48, 34};
        FillRect(dc, &idx_box, br_yellow);
        SetTextColor(dc, RGB(13, 13, 15));
        DrawTextW(dc, L"OG", -1, &idx_box, DT_CENTER | DT_VCENTER | DT_SINGLELINE);

        SetTextColor(dc, RGB(242, 242, 238));
        RECT ht_rc{58, 14, w - 120, 36};
        DrawTextW(dc, L"OPENGACHA // RUNTIME SETUP", -1, &ht_rc, DT_LEFT | DT_VCENTER | DT_SINGLELINE);

        SetTextColor(dc, RGB(143, 143, 153));
        RECT hv_rc{w - 130, 14, w - 22, 36};
        DrawTextW(dc, L"NO CONSOLE", -1, &hv_rc, DT_RIGHT | DT_VCENTER | DT_SINGLELINE);

        // Phase heading
        SelectObject(dc, font_phase_);
        SetTextColor(dc, RGB(242, 242, 238));
        RECT ph_rc{22, 68, w - 22, 98};
        DrawTextW(dc, phase_.c_str(), -1, &ph_rc, DT_LEFT | DT_VCENTER | DT_SINGLELINE | DT_END_ELLIPSIS);

        // Detail subtitle
        SelectObject(dc, font_body_);
        SetTextColor(dc, RGB(143, 143, 153));
        RECT dt_rc{22, 100, w - 22, 126};
        DrawTextW(dc, detail_.c_str(), -1, &dt_rc, DT_LEFT | DT_VCENTER | DT_SINGLELINE | DT_END_ELLIPSIS);

        // Sharp 0px progress track
        RECT track{22, 144, w - 22, 166};
        HBRUSH br_void = CreateSolidBrush(RGB(9, 9, 11));
        FillRect(dc, &track, br_void);
        DeleteObject(br_void);
        FrameRect(dc, &track, br_yellow);

        int clamped = (pct_ < 0) ? 0 : (pct_ > 100 ? 100 : pct_);
        int fill_w = ((track.right - track.left - 4) * clamped) / 100;
        if (fill_w > 0) {
            RECT fill_rc{track.left + 2, track.top + 2, track.left + 2 + fill_w, track.bottom - 2};
            FillRect(dc, &fill_rc, br_yellow);
        }

        // Percentage readout below track
        SelectObject(dc, font_hdr_);
        SetTextColor(dc, RGB(245, 216, 0));
        wchar_t pbuf[32];
        swprintf(pbuf, 32, L"%d%% COMPLETE", clamped);
        RECT pc_rc{22, 172, 220, 192};
        DrawTextW(dc, pbuf, -1, &pc_rc, DT_LEFT | DT_VCENTER | DT_SINGLELINE);

        SetTextColor(dc, RGB(94, 94, 104));
        RECT note_rc{220, 172, w - 22, 192};
        DrawTextW(dc, L"LOGS: %LOCALAPPDATA%\\OpenGacha\\setup.log", -1, &note_rc, DT_RIGHT | DT_VCENTER | DT_SINGLELINE);

        SelectObject(dc, old_font);
        DeleteObject(pen_border);
        DeleteObject(br_yellow);

        BitBlt(target_dc, 0, 0, w, h, dc, 0, 0, SRCCOPY);
        SelectObject(dc, old_bmp);
        DeleteObject(bmp);
        DeleteDC(dc);
    }

    static LRESULT CALLBACK WndProc(HWND hwnd, UINT msg, WPARAM wp, LPARAM lp) {
        SetupWindow* self = nullptr;
        if (msg == WM_NCCREATE) {
            auto* cs = reinterpret_cast<CREATESTRUCTW*>(lp);
            self = static_cast<SetupWindow*>(cs->lpCreateParams);
            SetWindowLongPtrW(hwnd, GWLP_USERDATA, reinterpret_cast<LONG_PTR>(self));
            self->hwnd_ = hwnd;
        } else {
            self = reinterpret_cast<SetupWindow*>(GetWindowLongPtrW(hwnd, GWLP_USERDATA));
        }

        if (self) {
            switch (msg) {
                case WM_PAINT: {
                    PAINTSTRUCT ps{};
                    HDC hdc = BeginPaint(hwnd, &ps);
                    self->Paint(hdc);
                    EndPaint(hwnd, &ps);
                    return 0;
                }
                case WM_ERASEBKGND:
                    return 1;
                case WM_CTLCOLOREDIT:
                case WM_CTLCOLORSTATIC: {
                    HDC hdc = reinterpret_cast<HDC>(wp);
                    if (reinterpret_cast<HWND>(lp) == self->edit_log_) {
                        SetTextColor(hdc, RGB(201, 201, 210));
                        SetBkColor(hdc, RGB(9, 9, 11));
                        return reinterpret_cast<LRESULT>(self->bg_log_brush_);
                    }
                    break;
                }
                case WM_COMMAND:
                    if (LOWORD(wp) == kCtrlBtnLog) {
                        self->ToggleLog();
                        return 0;
                    }
                    if (LOWORD(wp) == kCtrlBtnCancel) {
                        self->ctx_->cancel_flag.store(true);
                        self->ctx_->cancelled = true;
                        EnableWindow(self->btn_cancel_, FALSE);
                        self->phase_ = L"CANCELLING...";
                        InvalidateRect(hwnd, nullptr, FALSE);
                        return 0;
                    }
                    break;
                case WM_CLOSE:
                    self->ctx_->cancel_flag.store(true);
                    self->ctx_->cancelled = true;
                    return 0;
                case WM_SETUP_LOG: {
                    auto* txt = reinterpret_cast<std::wstring*>(lp);
                    if (txt) {
                        self->AppendLog(*txt);
                        delete txt;
                    }
                    return 0;
                }
                case WM_SETUP_PROGRESS: {
                    auto* p = reinterpret_cast<ProgressMsg*>(lp);
                    if (p) {
                        self->pct_ = p->pct;
                        self->phase_ = p->phase;
                        self->detail_ = p->detail;
                        delete p;
                        InvalidateRect(hwnd, nullptr, FALSE);
                    }
                    return 0;
                }
                case WM_SETUP_DONE:
                    DestroyWindow(hwnd);
                    return 0;
                case WM_DESTROY:
                    PostQuitMessage(0);
                    return 0;
                default:
                    break;
            }
        }
        return DefWindowProcW(hwnd, msg, wp, lp);
    }
};

}  // namespace

int WINAPI wWinMain(HINSTANCE, HINSTANCE, PWSTR, int) {
    EnableHighDpiAwareness();

    std::wstring exe_path = GetExePathW();
    std::wstring local_app = GetEnvW(L"LOCALAPPDATA");
    if (local_app.empty()) {
        std::wstring up = GetEnvW(L"USERPROFILE");
        local_app = (up.empty() ? L"C:\\Users\\Public" : up) + L"\\AppData\\Local";
    }
    std::wstring og_data = local_app + L"\\OpenGacha";
    std::wstring oz_legacy = local_app + L"\\OpenZenless";
    std::wstring data_dir = (!DirExistsW(og_data) && DirExistsW(oz_legacy)) ? oz_legacy : og_data;
    EnsureDirTreeW(data_dir);

    std::wstring launch_log = data_dir + L"\\launch.log";
    std::wstring setup_log = data_dir + L"\\setup.log";
    SetEnvironmentVariableW(L"OPENGACHA_LAUNCH_LOG", launch_log.c_str());
    SetEnvironmentVariableW(L"OPENZENLESS_LAUNCH_LOG", launch_log.c_str());
    SetEnvironmentVariableW(L"OPENGACHA_LAUNCHER_EXE", exe_path.c_str());
    SetEnvironmentVariableW(L"OPENZENLESS_LAUNCHER_EXE", exe_path.c_str());
    SetEnvironmentVariableW(L"PYTHONUTF8", L"1");
    SetEnvironmentVariableW(L"PYTHONIOENCODING", L"utf-8");
    LogLineW(launch_log, "[launcher] OpenGacha launcher starting...");

    int argc = 0;
    LPWSTR* argv = CommandLineToArgvW(GetCommandLineW(), &argc);
    bool flag_repair = false;
    bool flag_setup_only = false;
    bool flag_console = false;
    bool flag_safe_gl = false;
    bool flag_no_safe_gl = false;
    std::wstring extra_args;
    bool has_subcmd_args = false;

    if (argv != nullptr && argc > 1) {
        for (int i = 1; i < argc; ++i) {
            std::wstring arg = argv[i];
            if (IsEqI(arg, L"--repair")) {
                flag_repair = true;
            } else if (IsEqI(arg, L"--setup-only")) {
                flag_setup_only = true;
            } else if (IsEqI(arg, L"--console")) {
                flag_console = true;
            } else if (IsEqI(arg, L"--safe-gl")) {
                flag_safe_gl = true;
            } else if (IsEqI(arg, L"--no-safe-gl")) {
                flag_no_safe_gl = true;
            } else {
                if (!extra_args.empty()) extra_args += L" ";
                extra_args += QuoteArgW(arg);
                has_subcmd_args = true;
            }
        }
    }
    if (argv) LocalFree(argv);

    if (has_subcmd_args || flag_console || flag_setup_only || flag_repair) {
        AttachConsole(ATTACH_PARENT_PROCESS);
    }

    std::wstring env_safe_og = GetEnvW(L"OPENGACHA_SAFE_GL");
    std::wstring env_safe_oz = GetEnvW(L"OPENZENLESS_SAFE_GL");
    bool env_disable_safe = IsEqI(env_safe_og, L"0") || IsEqI(env_safe_og, L"false") ||
                            IsEqI(env_safe_og, L"no") || IsEqI(env_safe_og, L"off") ||
                            IsEqI(env_safe_oz, L"0") || IsEqI(env_safe_oz, L"false") ||
                            IsEqI(env_safe_oz, L"no") || IsEqI(env_safe_oz, L"off");
    if (flag_no_safe_gl || (env_disable_safe && !flag_safe_gl)) {
        SetEnvironmentVariableW(L"OPENGACHA_SAFE_GL", L"0");
        SetEnvironmentVariableW(L"OPENZENLESS_SAFE_GL", L"0");
        SetEnvironmentVariableW(L"QT_OPENGL", nullptr);
        LogLineW(launch_log, "[launcher] Safe OpenGL explicitly disabled (--no-safe-gl / env=0).");
    } else if (flag_safe_gl || IsVmOrSoftwareDisplayW()) {
        SetEnvironmentVariableW(L"OPENGACHA_SAFE_GL", L"1");
        SetEnvironmentVariableW(L"OPENZENLESS_SAFE_GL", L"1");
        SetEnvironmentVariableW(L"QT_OPENGL", L"software");
        LogLineW(launch_log, "[launcher] Enabling safe software OpenGL mode (VM/RDP/flag).");
    }

    std::wstring app_dir;
    std::wstring app_ver = L"dev";
    std::wstring venv_dir = data_dir + L"\\venv";
    std::wstring venv_py = venv_dir + L"\\Scripts\\python.exe";
    std::wstring venv_pyw = venv_dir + L"\\Scripts\\pythonw.exe";

    // Explicit CLI / setup-only / --console modes preserve terminal behavior.
    if (flag_setup_only || has_subcmd_args || flag_console) {
        size_t sl_cli = exe_path.find_last_of(L"\\/");
        std::wstring parent_dir = (sl_cli != std::wstring::npos) ? exe_path.substr(0, sl_cli) : L".";
        if (CoreFilesPresentW(parent_dir)) {
            app_dir = parent_dir;
            std::wstring emb_ver = ReadEmbeddedVersionW();
            app_ver = emb_ver.empty() ? L"dev" : emb_ver;
        } else if (!ReadFooterAndExtractZip(exe_path, data_dir, flag_repair, app_dir, app_ver)) {
            LogLineW(launch_log, "[launcher] ERROR: Failed to extract embedded payload.");
            WriteLauncherCrashReportW(
                data_dir, app_ver,
                L"Launcher payload extraction failed",
                L"Failed to extract embedded OpenGacha runtime payload.",
                L"Ensure antivirus is not blocking extraction to " + data_dir + L"\\app.\nExecutable: " + exe_path
            );
            MessageBoxW(
                nullptr,
                L"Failed to extract embedded OpenGacha runtime payload.\n"
                L"Ensure antivirus is not blocking extraction to %LOCALAPPDATA%\\OpenGacha.",
                L"OpenGacha Error",
                MB_OK | MB_ICONERROR
            );
            return 1;
        }
        std::wstring run_bat = app_dir + L"\\run.bat";
        std::wstring main_py = FileExistsW(app_dir + L"\\opengacha.py")
                                   ? (app_dir + L"\\opengacha.py")
                                   : (app_dir + L"\\openzenless.py");
        std::wstring venv_ready_marker = venv_dir + L"\\.oz_ready_" + app_ver;
        if (flag_repair) DeleteFileW(venv_ready_marker.c_str());

        if (flag_setup_only) {
            DWORD code = 1;
            std::wstring inner = QuoteArgW(run_bat) + (flag_repair ? L" --repair --setup-only" : L" --setup-only");
            RunCmdWaitW(inner, app_dir, 0, &code);
            if (code == 0 && ProbeVenvHealthW(venv_py, app_dir)) {
                WriteMarkerW(venv_ready_marker, "ok\n");
            } else if (code != 0) {
                WriteLauncherCrashReportW(
                    data_dir, app_ver,
                    L"Launcher setup failed",
                    L"OpenGacha environment setup failed (exit code " + std::to_wstring(code) + L").",
                    ReadLogTailW(setup_log) + L"\n" + ReadLogTailW(launch_log)
                );
            }
            return static_cast<int>(code);
        }
        if (has_subcmd_args) {
            if (!flag_repair && FileExistsW(venv_py)) {
                DWORD code = 0;
                std::wstring cmd = QuoteArgW(venv_py) + L" " + QuoteArgW(main_py) + L" " + extra_args;
                if (RunProcessWaitW(cmd, app_dir, 0, &code)) return static_cast<int>(code);
            }
            DWORD code = 0;
            std::wstring inner = QuoteArgW(run_bat) + (flag_repair ? L" --repair" : L"") + L" " + extra_args;
            RunCmdWaitW(inner, app_dir, 0, &code);
            return static_cast<int>(code);
        }
        // flag_console GUI launch falls through with visible console below.
    }

    // Default GUI launch: check fast path silently (no terminal, no setup window flash!).
    bool fast_ready = false;
    if (!flag_repair && !flag_console) {
        size_t sl_fast = exe_path.find_last_of(L"\\/");
        std::wstring parent_dir = (sl_fast != std::wstring::npos) ? exe_path.substr(0, sl_fast) : L".";
        if (CoreFilesPresentW(parent_dir)) {
            app_dir = parent_dir;
            std::wstring emb_ver = ReadEmbeddedVersionW();
            app_ver = emb_ver.empty() ? L"dev" : emb_ver;
            std::wstring venv_ready_marker = venv_dir + L"\\.oz_ready_" + app_ver;
            if (FileExistsW(venv_py) && FileExistsW(venv_pyw) && FileExistsW(venv_ready_marker)) {
                fast_ready = true;
            }
        } else {
            std::wstring peek_ver;
            if (PeekVersionFromPayload(exe_path, peek_ver) && IsPayloadReadyW(data_dir, peek_ver, app_dir)) {
                app_ver = peek_ver;
                std::wstring venv_ready_marker = venv_dir + L"\\.oz_ready_" + app_ver;
                if (FileExistsW(venv_py) && FileExistsW(venv_pyw) && FileExistsW(venv_ready_marker)) {
                    fast_ready = true;
                }
            }
        }
    }

    bool venv_ok = fast_ready;
    if (!fast_ready && !flag_console) {
        SetupContext ctx{};
        ctx.exe_path = exe_path;
        ctx.data_dir = data_dir;
        ctx.launch_log = launch_log;
        ctx.setup_log = setup_log;
        ctx.flag_repair = flag_repair;
        SetupWindow win(&ctx);
        bool ok = win.Run();
        app_dir = ctx.app_dir;
        app_ver = ctx.app_ver;
        venv_ok = ok && ctx.venv_ok;
        if (ctx.cancelled) return 0;
        if (!ctx.payload_ok) {
            WriteLauncherCrashReportW(
                data_dir, app_ver,
                L"Launcher payload extraction failed",
                ctx.error_msg.empty() ? L"Failed to extract embedded OpenGacha runtime payload." : ctx.error_msg,
                L"Ensure antivirus is not blocking extraction to " + data_dir + L"\\app.\nExecutable: " + exe_path
            );
            MessageBoxW(
                nullptr,
                L"Failed to extract embedded OpenGacha runtime payload.\n"
                L"Ensure antivirus is not blocking extraction to %LOCALAPPDATA%\\OpenGacha.",
                L"OpenGacha Error",
                MB_OK | MB_ICONERROR
            );
            return 1;
        }
        if (!venv_ok) {
            std::wstring setup_tail = ReadLogTailW(setup_log);
            std::wstring launch_tail = ReadLogTailW(launch_log);
            WriteLauncherCrashReportW(
                data_dir, app_ver,
                L"OpenGacha setup failed",
                ctx.error_msg.empty() ? L"OpenGacha environment setup failed." : ctx.error_msg,
                setup_tail + L"\n" + launch_tail
            );
            std::wstring msg =
                (ctx.error_msg.empty() ? L"OpenGacha environment setup failed." : ctx.error_msg) +
                FormatErrorHintW(ctx.setup_rc) +
                L"\n\nSetup log: " + setup_log + L"\nLaunch log: " + launch_log +
                (setup_tail.empty() ? L"" : (L"\n\nLast setup log:\n" + setup_tail));
            MessageBoxW(nullptr, msg.c_str(), L"OpenGacha Setup Error", MB_OK | MB_ICONERROR);
            return static_cast<int>(ctx.setup_rc ? ctx.setup_rc : 1);
        }
    }

    if (flag_console) {
        std::wstring venv_ready_marker = venv_dir + L"\\.oz_ready_" + app_ver;
        if (!flag_repair && FileExistsW(venv_py) && FileExistsW(venv_pyw) && FileExistsW(venv_ready_marker)) {
            venv_ok = true;
        } else if (!flag_repair && ProbeVenvHealthW(venv_py, app_dir)) {
            WriteMarkerW(venv_ready_marker, "ok\n");
            venv_ok = true;
        }
    }

    std::wstring main_py = FileExistsW(app_dir + L"\\opengacha.py")
                               ? (app_dir + L"\\opengacha.py")
                               : (app_dir + L"\\openzenless.py");
    std::wstring run_bat = app_dir + L"\\run.bat";

    if ((FileExistsW(venv_pyw) || FileExistsW(venv_py)) && venv_ok) {
        bool crashed_fast = false;
        DWORD gui_rc = 0;
        bool use_hidden = !flag_console;
        std::wstring launch_exe = (!flag_console && FileExistsW(venv_pyw)) ? venv_pyw : venv_py;
        LogLineW(launch_log, "[launcher] Launching GUI...");
        if (LaunchGuiAndCheckStartupW(launch_exe, main_py, app_dir, launch_log, use_hidden, crashed_fast, gui_rc)) {
            return 0;
        }
        if (crashed_fast && !flag_safe_gl) {
            LogLineW(launch_log, "[launcher] Fast exit detected; retrying with safe software OpenGL...");
            SetEnvironmentVariableW(L"OPENGACHA_SAFE_GL", L"1");
            SetEnvironmentVariableW(L"OPENZENLESS_SAFE_GL", L"1");
            SetEnvironmentVariableW(L"QT_OPENGL", L"software");
            if (LaunchGuiAndCheckStartupW(launch_exe, main_py, app_dir, launch_log, use_hidden, crashed_fast, gui_rc)) {
                return 0;
            }
        }
        if (crashed_fast) {
            LogLineW(launch_log, "[launcher] Startup failed with exit code " + std::to_string(gui_rc));
            std::wstring tail = ReadLogTailW(launch_log);
            std::wstring setup_tail = ReadLogTailW(setup_log);
            std::wstring msg =
                L"OpenGacha failed to start (exit code " + std::to_wstring(gui_rc) + L")." +
                FormatErrorHintW(gui_rc) + L"\n\n"
                L"You can try running with --repair or --console to inspect setup/errors.\n"
                L"Launch log: " + launch_log + L"\n"
                L"Setup log: " + setup_log;
            if (!tail.empty()) {
                msg += L"\n\nLast launch log:\n" + tail;
            } else if (!setup_tail.empty()) {
                msg += L"\n\nLast setup log:\n" + setup_tail;
            }
            WriteLauncherCrashReportW(
                data_dir, app_ver,
                L"OpenGacha failed to start",
                L"OpenGacha failed to start (exit code " + std::to_wstring(gui_rc) + L").",
                tail + L"\n" + setup_tail
            );
            MessageBoxW(nullptr, msg.c_str(), L"OpenGacha Startup Error", MB_OK | MB_ICONERROR);
            return static_cast<int>(gui_rc);
        }
    }

    // Fallback to run.bat (hidden unless --console was explicitly requested)
    LogLineW(launch_log, "[launcher] Falling back to run.bat gui...");
    SetEnvironmentVariableW(L"OPENGACHA_NO_CONSOLE", flag_console ? L"0" : L"1");
    SetEnvironmentVariableW(L"OPENZENLESS_NO_CONSOLE", flag_console ? L"0" : L"1");
    std::wstring fallback_inner = QuoteArgW(run_bat) + (flag_repair ? L" --repair" : L"") + L" gui";
    DWORD code = 0;
    RunCmdWaitW(fallback_inner, app_dir, flag_console ? 0 : CREATE_NO_WINDOW, &code);
    if (code != 0) {
        LogLineW(launch_log, "[launcher] Fallback run.bat exited with code " + std::to_string(code));
        std::wstring tail = ReadLogTailW(launch_log);
        std::wstring setup_tail = ReadLogTailW(setup_log);
        std::wstring msg = L"OpenGacha launcher could not start." + FormatErrorHintW(code) +
                           L"\nLaunch log: " + launch_log + L"\nSetup log: " + setup_log;
        if (!tail.empty()) {
            msg += L"\n\nLast launch log:\n" + tail;
        } else if (!setup_tail.empty()) {
            msg += L"\n\nLast setup log:\n" + setup_tail;
        }
        WriteLauncherCrashReportW(
            data_dir, app_ver,
            L"OpenGacha launcher could not start",
            L"OpenGacha launcher could not start (exit code " + std::to_wstring(code) + L").",
            tail + L"\n" + setup_tail
        );
        MessageBoxW(nullptr, msg.c_str(), L"OpenGacha Launch Error", MB_OK | MB_ICONERROR);
    }
    return static_cast<int>(code);
}
