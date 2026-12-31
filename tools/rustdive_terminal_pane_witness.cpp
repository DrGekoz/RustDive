// Read-only Windows UI Automation witness for one owned Terminal surface.
// Never logs element names, text, paths or other observations.
#define WIN32_LEAN_AND_MEAN
#include <windows.h>
#include <ole2.h>
#include <uiautomation.h>
#include <d3d11.h>
#include <windows.graphics.capture.interop.h>
#include <windows.graphics.directx.direct3d11.interop.h>
#include <winrt/Windows.Foundation.h>
#include <winrt/Windows.Graphics.Capture.h>
#include <winrt/Windows.Graphics.DirectX.Direct3D11.h>
#include <wrl/client.h>
#include <cerrno>
#include <cstdint>
#include <cstdio>
#include <cstdlib>
#include <cwchar>
#include <limits>
#include <queue>
#include <set>
#include <string>
#include <string_view>

using Microsoft::WRL::ComPtr;

static void mark(const char* stage) {
    static std::set<std::string_view> announced;
    if (!announced.insert(stage).second) return;
    std::printf("RD-STAGE:%s\n", stage);
    std::fflush(stdout);
}

struct Observation {
    bool owner = false, runtime = false, absent = true, focus = false, complete = false;
    bool marker_fragment_seen = false, diagnostic_fragment_seen = false, expected_substring_seen = false;
    bool document_excerpt_exact_line_seen = false, document_excerpt_limit_hit = false;
    int matches = 0, focused_matches = 0;
    int ranges_read = 0, max_range_units = 0;
    int document_ranges_attempted = 0, document_ranges_read = 0;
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

static void read_lines(std::wstring_view lines, std::wstring_view expected, std::wstring_view excluded,
                       bool& positive, bool& absent) {
    while (!lines.empty()) {
        const auto end = lines.find_first_of(L"\r\n");
        auto line = lines.substr(0, end);
        while (!line.empty() && line.back() == L' ') line.remove_suffix(1);
        positive |= (line == expected);
        absent &= (line != excluded);
        if (end == std::wstring_view::npos) break;
        lines.remove_prefix(end + 1);
    }
}

// Diagnostic only: a hit in this excerpt may be offscreen. Never feed it to positive or absent.
static void inspect_document_excerpt(IUIAutomationTextPattern* text, std::wstring_view expected,
                                     std::wstring_view excluded, Observation& result) {
    if (result.document_ranges_attempted >= 4) return;
    ++result.document_ranges_attempted;
    mark("document-excerpt-started");
    ComPtr<IUIAutomationTextRange> document;
    if (FAILED(text->get_DocumentRange(&document)) || !document) return;
    Text raw;
    if (FAILED(document->GetText(4097, &raw.value)) || !raw.value) return;
    ++result.document_ranges_read;
    mark("document-excerpt-read");
    const auto units = SysStringLen(raw.value);
    if (units > 4096) {
        result.document_excerpt_limit_hit = true;
        return;
    }
    bool offscreen_absent = true;
    read_lines({raw.value, static_cast<size_t>(units)}, expected, excluded,
               result.document_excerpt_exact_line_seen, offscreen_absent);
}

static bool read_ranges(IUIAutomationElement* element, std::wstring_view expected,
                        std::wstring_view excluded, bool& positive, Observation& result) {
    ComPtr<IUIAutomationTextPattern> text;
    const HRESULT pattern = element->GetCurrentPatternAs(UIA_TextPatternId, IID_PPV_ARGS(&text));
    if (pattern == UIA_E_NOTSUPPORTED || pattern == E_NOINTERFACE) return true;
    if (FAILED(pattern)) return false;
    if (!text) return true;
    mark("text-pattern-bound");
    ComPtr<IUIAutomationTextRangeArray> ranges;
    int count = 0;
    if (FAILED(text->GetVisibleRanges(&ranges)) || !ranges ||
        FAILED(ranges->get_Length(&count)) || count < 0 || count > 32) return false;
    mark("visible-ranges-read");
    for (int i = 0; i < count; ++i) {
        ComPtr<IUIAutomationTextRange> range;
        if (FAILED(ranges->GetElement(i, &range)) || !range) return false;
        mark(i == 0 ? "first-range-bound" : "next-range-bound");
        Text raw;
        if (FAILED(range->GetText(4097, &raw.value)) || !raw.value || SysStringLen(raw.value) > 4096) return false;
        const auto units = static_cast<int>(SysStringLen(raw.value));
        ++result.ranges_read;
        if (units > result.max_range_units) result.max_range_units = units;
        const std::wstring_view visible{raw.value, static_cast<size_t>(units)};
        const auto separator = expected.find(L' ');
        if (separator != std::wstring_view::npos) {
            result.marker_fragment_seen |= visible.find(expected.substr(0, separator)) != std::wstring_view::npos;
            result.diagnostic_fragment_seen |= visible.find(expected.substr(separator + 1)) != std::wstring_view::npos;
        }
        result.expected_substring_seen |= visible.find(expected) != std::wstring_view::npos;
        read_lines(visible, expected, excluded, positive, result.absent);
    }
    if (count) mark("bounded-text-read");
    if (!positive) inspect_document_excerpt(text.Get(), expected, excluded, result);
    return true;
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
    mark("bounded-owned-tree");
    std::queue<ComPtr<IUIAutomationElement>> pending;
    pending.push(root);
    int discovered = 1;
    while (!pending.empty()) {
        auto element = pending.front();
        pending.pop();
        if (GetForegroundWindow() != hwnd || FAILED(element->get_CurrentProcessId(&owner))) return;
        if (static_cast<DWORD>(owner) != pid) continue;
        if (FAILED(element->get_CurrentIsPassword(&password))) return;
        if (password) continue; // Do not walk through a protected ancestor.
        ComPtr<IUIAutomationElement> child;
        if (FAILED(walker->GetFirstChildElement(element.Get(), &child))) return;
        while (child) {
            if (++discovered > 96) return;
            pending.push(child);
            ComPtr<IUIAutomationElement> next;
            if (FAILED(walker->GetNextSiblingElement(child.Get(), &next))) return;
            child = next;
        }
        if (FAILED(element->get_CurrentIsOffscreen(&hidden))) return;
        if (hidden) continue;
        bool positive = false;
        if (!read_ranges(element.Get(), expected, excluded, positive, out)) return;
        if (positive) {
            ++out.matches;
            same = FALSE;
            if (FAILED(automation->CompareElements(active.Get(), element.Get(), &same))) return;
            if (same) ++out.focused_matches;
        }
    }
    ComPtr<IUIAutomationElement> fresh;
    same = FALSE;
    if (GetForegroundWindow() != hwnd || FAILED(automation->GetFocusedElement(&fresh)) || !fresh ||
        FAILED(automation->CompareElements(active.Get(), fresh.Get(), &same)) || !same) return;
    out.focus = out.focused_matches == 1;
    out.complete = true;
}

static const char* flag(bool value) { return value ? "true" : "false"; }

static bool owns_foreground_terminal(HWND hwnd, DWORD pid, const std::wstring& title) {
    DWORD actual = 0, affinity = 0;
    wchar_t kind[96]{}, caption[256]{};
    return GetForegroundWindow() == hwnd && IsWindowVisible(hwnd) && !IsIconic(hwnd) &&
           GetWindowThreadProcessId(hwnd, &actual) && actual == pid &&
           GetClassNameW(hwnd, kind, 96) && std::wstring_view(kind) == L"CASCADIA_HOSTING_WINDOW_CLASS" &&
           GetWindowTextW(hwnd, caption, 256) && std::wstring_view(caption).find(title) != std::wstring_view::npos &&
           GetWindowDisplayAffinity(hwnd, &affinity) && affinity == WDA_NONE;
}

struct Paint {
    bool bound_before = false, captured = false, bound_after = false, positive = false, negative = false;
    void scan(const void* data, size_t width, size_t height, size_t row_pitch) {
        const auto* first = static_cast<const unsigned char*>(data);
        for (size_t y = 0; y < height; ++y) {
            const auto* row = first + y * row_pitch;
            int matching = 0, control = 0;
            for (size_t x = 0; x < width; ++x) {
                const auto* pixel = row + x * 4;
                const bool want = pixel[0] == 239 && pixel[1] == 17 && pixel[2] == 252;
                const bool avoid = pixel[0] == 243 && pixel[1] == 221 && pixel[2] == 19;
                matching = want ? matching + 1 : 0;
                control = avoid ? control + 1 : 0;
                positive |= matching >= 32;
                negative |= control >= 32;
            }
        }
    }
};

static void wgc_paint(HWND hwnd, DWORD pid, const std::wstring& title, Paint& result) {
    using namespace winrt::Windows::Graphics::Capture;
    using namespace winrt::Windows::Graphics::DirectX;
    using Windows::Graphics::DirectX::Direct3D11::IDirect3DDxgiInterfaceAccess;
    if (!GraphicsCaptureSession::IsSupported()) return;
    winrt::com_ptr<ID3D11Device> gpu;
    winrt::com_ptr<ID3D11DeviceContext> context;
    winrt::check_hresult(D3D11CreateDevice(nullptr, D3D_DRIVER_TYPE_HARDWARE, nullptr,
        D3D11_CREATE_DEVICE_BGRA_SUPPORT, nullptr, 0, D3D11_SDK_VERSION, gpu.put(), nullptr, context.put()));
    winrt::com_ptr<::IInspectable> bridge;
    winrt::check_hresult(CreateDirect3D11DeviceFromDXGIDevice(gpu.as<IDXGIDevice>().get(), bridge.put()));
    auto device = bridge.as<Direct3D11::IDirect3DDevice>();
    auto factory = winrt::get_activation_factory<GraphicsCaptureItem, IGraphicsCaptureItemInterop>();
    GraphicsCaptureItem item{nullptr};
    if (!owns_foreground_terminal(hwnd, pid, title)) return;
    winrt::check_hresult(factory->CreateForWindow(hwnd, winrt::guid_of<IGraphicsCaptureItem>(), winrt::put_abi(item)));
    const auto size = item.Size();
    if (size.Width <= 0 || size.Width > 4096 || size.Height <= 0 || size.Height > 2160) return;
    auto pool = Direct3D11CaptureFramePool::CreateFreeThreaded(device, DirectXPixelFormat::B8G8R8A8UIntNormalized, 2, size);
    auto session = pool.CreateCaptureSession(item);
    session.IsCursorCaptureEnabled(false);
    session.StartCapture();
    const auto expires = GetTickCount64() + 2100;
    for (; GetTickCount64() < expires && owns_foreground_terminal(hwnd, pid, title); Sleep(16)) {
        auto frame = pool.TryGetNextFrame();
        if (!frame) continue;
        const auto current = frame.ContentSize();
        if (current.Width != size.Width || current.Height != size.Height) break;
        auto interop = frame.Surface().as<IDirect3DDxgiInterfaceAccess>();
        winrt::com_ptr<ID3D11Texture2D> source;
        winrt::check_hresult(interop->GetInterface(__uuidof(ID3D11Texture2D), source.put_void()));
        D3D11_TEXTURE2D_DESC desc{};
        source->GetDesc(&desc);
        if (desc.Width != static_cast<UINT>(size.Width) || desc.Height != static_cast<UINT>(size.Height) ||
            desc.Format != DXGI_FORMAT_B8G8R8A8_UNORM || desc.ArraySize != 1 || desc.MipLevels != 1 ||
            desc.SampleDesc.Count != 1 || (desc.MiscFlags & (0x1000 | 0x80000))) break;
        desc.Usage = D3D11_USAGE_STAGING;
        desc.MiscFlags = desc.BindFlags = 0;
        desc.CPUAccessFlags = D3D11_CPU_ACCESS_READ;
        winrt::com_ptr<ID3D11Texture2D> staging;
        winrt::check_hresult(gpu->CreateTexture2D(&desc, nullptr, staging.put()));
        if (!owns_foreground_terminal(hwnd, pid, title)) break;
        context->CopyResource(staging.get(), source.get());
        D3D11_MAPPED_SUBRESOURCE map{};
        winrt::check_hresult(context->Map(staging.get(), 0, D3D11_MAP_READ, 0, &map));
        result.bound_after = owns_foreground_terminal(hwnd, pid, title);
        if (result.bound_after && map.pData && map.RowPitch >= 4 * desc.Width) {
            result.captured = true;
            result.scan(map.pData, desc.Width, desc.Height, map.RowPitch);
        }
        context->Unmap(staging.get(), 0);
        break;
    }
    session.Close();
    pool.Close();
}

// An independent renderer diagnostic, never an authorization or readable-text result.
// Capture only the test HWND. Do not fall back to the screen, and never retain pixels.
static int inspect_paint(HWND hwnd, DWORD pid, std::wstring_view expected, bool wgc) {
    const auto prefix = std::wstring_view(L"RUSTDIVE-TEXT-");
    if (expected.size() <= prefix.size() + 24 || expected.substr(0, prefix.size()) != prefix) return 2;
    auto nonce = expected.substr(prefix.size(), 24);
    if (nonce.find_first_not_of(L"0123456789abcdef") != std::wstring_view::npos ||
        expected[prefix.size() + nonce.size()] != L' ') return 2;
    const std::wstring title = std::wstring(L"RUSTDIVE-TAB-") + std::wstring(nonce);
    Paint result;
    result.bound_before = owns_foreground_terminal(hwnd, pid, title);
    if (wgc && result.bound_before) {
        const HRESULT initialized = RoInitialize(RO_INIT_MULTITHREADED);
        if (SUCCEEDED(initialized)) {
            try { wgc_paint(hwnd, pid, title, result); } catch (const winrt::hresult_error&) {}
            RoUninitialize();
        }
    }
    RECT bounds{};
    if (!wgc && result.bound_before && GetClientRect(hwnd, &bounds) && bounds.right > 0 && bounds.right <= 4096 &&
        bounds.bottom > 0 && bounds.bottom <= 2160) {
        HDC memory = CreateCompatibleDC(nullptr);
        if (memory) {
            BITMAPINFO bitmap{};
            bitmap.bmiHeader.biSize = sizeof(BITMAPINFOHEADER);
            bitmap.bmiHeader.biWidth = bounds.right;
            bitmap.bmiHeader.biHeight = -bounds.bottom;
            bitmap.bmiHeader.biPlanes = 1;
            bitmap.bmiHeader.biBitCount = 32;
            bitmap.bmiHeader.biCompression = BI_RGB;
            void* bits = nullptr;
            HBITMAP dib = CreateDIBSection(memory, &bitmap, DIB_RGB_COLORS, &bits, nullptr, 0);
            if (dib) {
                HGDIOBJ old = SelectObject(memory, dib);
                if (old && old != HGDI_ERROR && bits) {
                    const auto width = static_cast<size_t>(bounds.right);
                    const auto height = static_cast<size_t>(bounds.bottom);
                    auto* pixels = static_cast<std::uint32_t*>(bits);
                    SecureZeroMemory(bits, width * height * sizeof(*pixels));
                    result.captured = PrintWindow(hwnd, memory, PW_CLIENTONLY | 2 /* PW_RENDERFULLCONTENT */) != FALSE;
                    GdiFlush();
                    result.bound_after = owns_foreground_terminal(hwnd, pid, title);
                    if (result.captured && result.bound_after) {
                        result.scan(pixels, width, height, width * 4);
                    }
                    SecureZeroMemory(bits, width * height * sizeof(*pixels));
                }
                if (old && old != HGDI_ERROR) SelectObject(memory, old);
                DeleteObject(dib);
            }
            DeleteDC(memory);
        }
    }
    std::printf("{\"bound_before\":%s,\"%s\":%s,\"bound_after\":%s,"
                "\"positive_color\":%s,\"negative_color\":%s}\n",
                flag(result.bound_before), wgc ? "wgc_frame" : "print_window", flag(result.captured),
                flag(result.bound_after), flag(result.positive), flag(result.negative));
    return 0;
}

static unsigned long long unsigned_arg(const wchar_t* s) {
    if (s[0] < L'0' || s[0] > L'9') return 0;
    wchar_t* end = nullptr;
    errno = 0;
    const auto value = std::wcstoull(s, &end, 10);
    return errno || !end || *end ? 0 : value;
}

int wmain(int argc, wchar_t** argv) {
    const bool wgc = argc == 6 && std::wstring_view(argv[5]) == L"--wgc";
    const bool paint = argc == 6 && std::wstring_view(argv[5]) == L"--paint";
    if (argc != 5 && !paint && !wgc) return 2;
    auto handle = unsigned_arg(argv[1]);
    auto pid = unsigned_arg(argv[2]);
    std::wstring_view positive(argv[3]), negative(argv[4]);
    if (!handle || handle > (std::numeric_limits<UINT_PTR>::max)() || !pid ||
        pid > (std::numeric_limits<DWORD>::max)() || positive.empty() || negative.empty() ||
        positive.size() > 100 || negative.size() > 100 || positive == negative) return 2;
    if (paint || wgc) return inspect_paint(reinterpret_cast<HWND>(static_cast<UINT_PTR>(handle)),
                                           static_cast<DWORD>(pid), positive, wgc);
    mark("witness-started");
    const HRESULT initialized = CoInitializeEx(nullptr, COINIT_MULTITHREADED);
    Observation r;
    if (SUCCEEDED(initialized)) {
        observe(reinterpret_cast<HWND>(static_cast<UINT_PTR>(handle)), static_cast<DWORD>(pid), positive, negative, r);
        CoUninitialize();
    }
    mark("witness-finished");
    std::printf("{\"owner_matches\":%s,\"matches\":%d,\"focused_matches\":%d,\"runtime_id_present\":%s,"
                "\"exact_text_matches\":%s,\"exact_pane_input_surface\":%s,\"complete\":%s,"
                "\"marker_fragment_seen\":%s,\"diagnostic_fragment_seen\":%s,\"expected_substring_seen\":%s,"
                "\"ranges_read\":%d,\"max_range_units\":%d,\"document_ranges_read\":%d,"
                "\"document_excerpt_exact_line_seen\":%s,\"document_excerpt_limit_hit\":%s}\n",
                flag(r.owner), r.matches, r.focused_matches, flag(r.runtime),
                flag(r.matches == 1 && r.absent), flag(r.focus), flag(r.complete),
                flag(r.marker_fragment_seen), flag(r.diagnostic_fragment_seen), flag(r.expected_substring_seen),
                r.ranges_read, r.max_range_units, r.document_ranges_read,
                flag(r.document_excerpt_exact_line_seen), flag(r.document_excerpt_limit_hit));
    return 0;
}
