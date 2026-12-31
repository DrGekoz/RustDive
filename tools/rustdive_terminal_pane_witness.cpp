// Read-only Windows UI Automation witness for one owned Terminal surface.
// Never logs element names, text, paths or other observations.
#define WIN32_LEAN_AND_MEAN
#include <windows.h>
#include <ole2.h>
#include <uiautomation.h>
#include <wrl/client.h>
#include <cerrno>
#include <cstdio>
#include <cstdlib>
#include <cwchar>
#include <limits>
#include <string_view>

using Microsoft::WRL::ComPtr;

static void mark(const char* stage) {
    std::printf("RD-STAGE:%s\n", stage);
    std::fflush(stdout);
}

struct Observation {
    bool owner = false, runtime = false, positive = false, absent = true, focus = false, complete = false;
};

struct RuntimeId {
    SAFEARRAY* value = nullptr;
    ~RuntimeId() { if (value) SafeArrayDestroy(value); }
    bool present() const {
        LONG lower = 0, upper = -1;
        return value && SafeArrayGetDim(value) == 1 && SUCCEEDED(SafeArrayGetLBound(value, 1, &lower)) &&
               SUCCEEDED(SafeArrayGetUBound(value, 1, &upper)) && upper >= lower;
    }
};

struct Text {
    BSTR value = nullptr;
    ~Text() { SysFreeString(value); }
};

static void read_lines(std::wstring_view lines, std::wstring_view expected, std::wstring_view excluded, Observation& out) {
    while (!lines.empty()) {
        const auto end = lines.find_first_of(L"\r\n");
        auto line = lines.substr(0, end);
        while (!line.empty() && line.back() == L' ') line.remove_suffix(1);
        out.positive |= (line == expected);
        out.absent &= (line != excluded);
        if (end == std::wstring_view::npos) break;
        lines.remove_prefix(end + 1);
    }
}

static void observe(HWND hwnd, DWORD pid, std::wstring_view expected, std::wstring_view excluded, Observation& out) {
    DWORD actual = 0;
    if (GetForegroundWindow() != hwnd || !GetWindowThreadProcessId(hwnd, &actual) || actual != pid) return;
    ComPtr<IUIAutomation> automation;
    if (FAILED(CoCreateInstance(CLSID_CUIAutomation, nullptr, CLSCTX_INPROC_SERVER, IID_PPV_ARGS(&automation)))) return;
    mark("native-uia-started");
    ComPtr<IUIAutomationElement> root, active;
    int owner = 0;
    UIA_HWND handle = nullptr;
    if (FAILED(automation->ElementFromHandle(hwnd, &root)) || !root ||
        FAILED(root->get_CurrentProcessId(&owner)) || static_cast<DWORD>(owner) != pid ||
        FAILED(root->get_CurrentNativeWindowHandle(&handle)) || handle != hwnd) return;
    out.owner = true;
    mark("root-bound");
    if (FAILED(automation->GetFocusedElement(&active)) || !active ||
        FAILED(active->get_CurrentProcessId(&owner)) || static_cast<DWORD>(owner) != pid) return;
    BOOL enabled = FALSE, hidden = TRUE, password = TRUE, focused = FALSE;
    if (FAILED(active->get_CurrentIsEnabled(&enabled)) || !enabled ||
        FAILED(active->get_CurrentIsOffscreen(&hidden)) || hidden ||
        FAILED(active->get_CurrentIsPassword(&password)) || password ||
        FAILED(active->get_CurrentHasKeyboardFocus(&focused)) || !focused) return;
    mark("focused-element-read");
    ComPtr<IUIAutomationTreeWalker> walker;
    if (FAILED(automation->get_RawViewWalker(&walker)) || !walker) return;
    ComPtr<IUIAutomationElement> node = active;
    BOOL same = FALSE;
    for (int depth = 0; depth < 24 && node && !same; ++depth) {
        if (FAILED(automation->CompareElements(root.Get(), node.Get(), &same))) return;
        if (same) break;
        ComPtr<IUIAutomationElement> parent;
        if (FAILED(walker->GetParentElement(node.Get(), &parent))) return;
        node = parent;
    }
    if (!same || GetForegroundWindow() != hwnd) return;
    mark("focused-descendant-bound");
    RuntimeId id;
    if (FAILED(active->GetRuntimeId(&id.value)) || !id.present()) return;
    out.runtime = true;
    ComPtr<IUIAutomationTextPattern> text;
    if (FAILED(active->GetCurrentPatternAs(UIA_TextPatternId, IID_PPV_ARGS(&text))) || !text) return;
    mark("text-pattern-bound");
    ComPtr<IUIAutomationTextRangeArray> ranges;
    int count = 0;
    if (FAILED(text->GetVisibleRanges(&ranges)) || !ranges ||
        FAILED(ranges->get_Length(&count)) || count <= 0 || count > 32) return;
    mark("visible-ranges-read");
    for (int i = 0; i < count; ++i) {
        ComPtr<IUIAutomationTextRange> range;
        if (FAILED(ranges->GetElement(i, &range)) || !range) return;
        mark(i == 0 ? "first-range-bound" : "next-range-bound");
        Text raw;
        if (FAILED(range->GetText(4097, &raw.value)) || !raw.value || SysStringLen(raw.value) > 4096) return;
        read_lines({raw.value, SysStringLen(raw.value)}, expected, excluded, out);
    }
    mark("bounded-text-read");
    ComPtr<IUIAutomationElement> fresh;
    same = FALSE;
    if (GetForegroundWindow() != hwnd || FAILED(automation->GetFocusedElement(&fresh)) || !fresh ||
        FAILED(automation->CompareElements(active.Get(), fresh.Get(), &same)) || !same) return;
    out.focus = true;
    out.complete = true;
}

static const char* flag(bool value) { return value ? "true" : "false"; }

static unsigned long long unsigned_arg(const wchar_t* s) {
    if (s[0] < L'0' || s[0] > L'9') return 0;
    wchar_t* end = nullptr;
    errno = 0;
    const auto value = std::wcstoull(s, &end, 10);
    return errno || !end || *end ? 0 : value;
}

int wmain(int argc, wchar_t** argv) {
    if (argc != 5) return 2;
    auto handle = unsigned_arg(argv[1]);
    auto pid = unsigned_arg(argv[2]);
    std::wstring_view positive(argv[3]), negative(argv[4]);
    if (!handle || handle > (std::numeric_limits<UINT_PTR>::max)() || !pid ||
        pid > (std::numeric_limits<DWORD>::max)() || positive.empty() || negative.empty() ||
        positive.size() > 100 || negative.size() > 100 || positive == negative) return 2;
    mark("witness-started");
    const HRESULT initialized = CoInitializeEx(nullptr, COINIT_MULTITHREADED);
    Observation r;
    if (SUCCEEDED(initialized)) {
        observe(reinterpret_cast<HWND>(static_cast<UINT_PTR>(handle)), static_cast<DWORD>(pid), positive, negative, r);
        CoUninitialize();
    }
    mark("witness-finished");
    std::printf("{\"owner_matches\":%s,\"matches\":%d,\"focused_matches\":%d,\"runtime_id_present\":%s,"
                "\"exact_text_matches\":%s,\"exact_pane_input_surface\":%s,\"complete\":%s}\n",
                flag(r.owner), int(r.positive), int(r.positive && r.focus), flag(r.runtime),
                flag(r.positive && r.absent), flag(r.focus), flag(r.complete));
    return 0;
}
